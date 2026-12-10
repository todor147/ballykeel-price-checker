"""Garage login management for staff. Every write and its audit row share one transaction."""
import sqlite3

from ballykeel import timefmt
from ballykeel.core.accounts import is_locked
from ballykeel.data import users
from ballykeel.db import transaction


class AccountError(Exception):
    """A rule was broken (duplicate code, duplicate email, unknown garage). The message is user-facing."""


def list_garage_accounts(db):
    return db.execute(
        """SELECT g.id, g.account_code, g.name, g.town, g.price_level,
                  u.id AS user_id, u.email, u.is_active, u.must_change_password,
                  u.failed_logins, u.locked_until
           FROM garages g LEFT JOIN users u ON u.garage_id = g.id
           ORDER BY g.account_code"""
    ).fetchall()


def get_garage_account(db, garage_id: int):
    return db.execute(
        """SELECT g.id, g.account_code, g.name, g.town, g.price_level,
                  u.id AS user_id, u.email, u.is_active, u.must_change_password,
                  u.failed_logins, u.locked_until
           FROM garages g LEFT JOIN users u ON u.garage_id = g.id
           WHERE g.id = ?""",
        (garage_id,),
    ).fetchone()


def _event(db, user_id, action, details, staff_id):
    """Write one audit row. Runs inside the caller's transaction."""
    db.execute(
        "INSERT INTO account_events (user_id, action, details, done_by, done_at) VALUES (?, ?, ?, ?, ?)",
        (user_id, action, details, staff_id, timefmt.utc_now_iso()),
    )


def _require_account(db, garage_id):
    acct = get_garage_account(db, garage_id)
    if acct is None or acct["user_id"] is None:
        raise AccountError("No such garage.")
    return acct


def _email_taken(db, email, except_user_id=None) -> bool:
    row = db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
    return row is not None and row["id"] != except_user_id


def _duplicate_error(exc: sqlite3.IntegrityError, account_code=None, email=None) -> AccountError | None:
    """Turn a real users.email or garages.account_code uniqueness failure (a race past the
    pre-checks) into the user-facing message. Any other IntegrityError returns None: the caller
    re-raises it, because it is not a duplicate and must not be reported as one."""
    text = str(exc)
    if "UNIQUE constraint failed: garages.account_code" in text and account_code:
        return AccountError(f"Account code {account_code} is already used.")
    if "UNIQUE constraint failed: users.email" in text and email:
        return AccountError(f"Email {email} is already used by another login.")
    return None


def create_garage_account(db, *, account_code, name, town, price_level, email, password,
                          hash_method, staff_id) -> int:
    """Create a garage and its one login (must change password at first login). Returns the garage id."""
    try:
        return _create_garage_account(db, account_code, name, town, price_level, email, password,
                                      hash_method, staff_id)
    except sqlite3.IntegrityError as exc:  # the transaction has already rolled back
        error = _duplicate_error(exc, account_code, email)
        if error is None:
            raise
        raise error from exc


def _create_garage_account(db, account_code, name, town, price_level, email, password,
                           hash_method, staff_id) -> int:
    with transaction(db):
        if db.execute("SELECT 1 FROM garages WHERE account_code = ?", (account_code,)).fetchone():
            raise AccountError(f"Account code {account_code} is already used.")
        if _email_taken(db, email):
            raise AccountError(f"Email {email} is already used by another login.")
        cur = db.execute(
            "INSERT INTO garages (account_code, name, town, price_level) VALUES (?, ?, ?, ?)",
            (account_code, name, town, price_level))
        garage_id = cur.lastrowid
        user_id = users.create_user(
            db, email=email, password=password, role="garage", display_name=name,
            garage_id=garage_id, hash_method=hash_method, must_change_password=True)
        _event(db, user_id, "created", f"{account_code} {name}", staff_id)
    return garage_id


def update_garage_details(db, garage_id, *, name, town, email, staff_id) -> list[str]:
    """Edit name, town and login email. Returns a list of change descriptions (empty = no change)."""
    try:
        return _update_garage_details(db, garage_id, name, town, email, staff_id)
    except sqlite3.IntegrityError as exc:  # the transaction has already rolled back
        error = _duplicate_error(exc, email=email)
        if error is None:
            raise
        raise error from exc


def _update_garage_details(db, garage_id, name, town, email, staff_id) -> list[str]:
    with transaction(db):
        acct = _require_account(db, garage_id)
        changes = []
        if name != acct["name"]:
            changes.append(f"name {acct['name']} -> {name}")
        if town != acct["town"]:
            changes.append(f"town {acct['town']} -> {town}")
        if email != acct["email"]:
            if _email_taken(db, email, except_user_id=acct["user_id"]):
                raise AccountError(f"Email {email} is already used by another login.")
            changes.append(f"email {acct['email']} -> {email}")
        if not changes:
            return []
        db.execute("UPDATE garages SET name = ?, town = ? WHERE id = ?", (name, town, garage_id))
        db.execute("UPDATE users SET email = ?, display_name = ? WHERE id = ?",
                   (email, name, acct["user_id"]))
        _event(db, acct["user_id"], "details_changed", "; ".join(changes), staff_id)
    return changes


def set_login_active(db, garage_id, active: bool, staff_id) -> bool:
    """Turn a login on or off. Returns False if it was already in that state."""
    with transaction(db):
        acct = _require_account(db, garage_id)
        if bool(acct["is_active"]) == active:
            return False
        # Turning a login off also bumps session_version, so a quick off-then-on can't leave the
        # garage's old session alive.
        db.execute("UPDATE users SET is_active = ?, session_version = session_version + ? WHERE id = ?",
                   (1 if active else 0, 0 if active else 1, acct["user_id"]))
        _event(db, acct["user_id"], "enabled" if active else "disabled", "", staff_id)
    return True


def unlock_login(db, garage_id, staff_id) -> bool:
    """Clear a lock and the failed-attempt counter. Returns False if there was nothing to clear."""
    with transaction(db):
        acct = _require_account(db, garage_id)
        locked = is_locked(acct["locked_until"], timefmt.utc_now())
        if not locked and acct["failed_logins"] == 0:
            return False
        db.execute("UPDATE users SET failed_logins = 0, locked_until = NULL WHERE id = ?", (acct["user_id"],))
        _event(db, acct["user_id"], "unlocked", "", staff_id)
    return True


def reset_login_password(db, garage_id, password, hash_method, staff_id) -> None:
    """Set a temporary password. The password itself is never written to the audit row."""
    with transaction(db):
        acct = _require_account(db, garage_id)
        users.set_password(db, acct["user_id"], password, hash_method=hash_method, must_change=True)
        _event(db, acct["user_id"], "password_reset", "", staff_id)


def recent_account_events(db, garage_id, limit: int = 20):
    return db.execute(
        """SELECT e.id, e.action, e.details, e.done_at, s.display_name AS staff_name
           FROM account_events e
           JOIN users u ON u.id = e.user_id
           JOIN users s ON s.id = e.done_by
           WHERE u.garage_id = ?
           ORDER BY e.id DESC LIMIT ?""",
        (garage_id, limit),
    ).fetchall()
