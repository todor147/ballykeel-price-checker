"""User queries. All SQL for the users table lives here."""
from werkzeug.security import generate_password_hash

from ballykeel.core.accounts import MAX_FAILED_LOGINS, lock_expiry
from ballykeel.db import transaction


def get_by_email(db, email: str):
    return db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()


def get_by_id(db, user_id: int):
    return db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def get_session_user(db, user_id: int):
    """User plus their garage (if any). Reloaded every request, so a level change is live at once."""
    return db.execute(
        """SELECT u.id, u.email, u.role, u.display_name, u.garage_id,
                  u.is_active, u.must_change_password, u.session_version,
                  g.name AS garage_name, g.account_code, g.price_level,
                  r.percent AS discount_percent
           FROM users u LEFT JOIN garages g ON g.id = u.garage_id
                        LEFT JOIN discount_rates r ON r.level = g.price_level
           WHERE u.id = ?""",
        (user_id,),
    ).fetchone()


def hash_password(password: str, hash_method=None) -> str:
    # hash_method None means the werkzeug default (scrypt). Tests pass a fast one.
    if hash_method:
        return generate_password_hash(password, method=hash_method)
    return generate_password_hash(password)


def create_user(db, *, email, password, role, display_name, garage_id=None, hash_method=None,
                must_change_password=False) -> int:
    """Add a user row. Runs inside the caller's transaction."""
    cur = db.execute(
        """INSERT INTO users (email, password_hash, role, display_name, garage_id, must_change_password)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (email.strip().lower(), hash_password(password, hash_method), role, display_name, garage_id,
         1 if must_change_password else 0),
    )
    return cur.lastrowid


def record_failed_login(db, user_id: int, now) -> bool:
    """Count one wrong password. On the 5th, lock the account and reset the counter.

    Returns True if this attempt started a lock.
    """
    with transaction(db):
        count = db.execute("SELECT failed_logins FROM users WHERE id = ?", (user_id,)).fetchone()[0] + 1
        if count >= MAX_FAILED_LOGINS:
            db.execute("UPDATE users SET failed_logins = 0, locked_until = ? WHERE id = ?",
                       (lock_expiry(now), user_id))
            return True
        db.execute("UPDATE users SET failed_logins = ? WHERE id = ?", (count, user_id))
        return False


def clear_failed_logins(db, user_id: int) -> None:
    # Single statement, so it needs no transaction.
    db.execute("UPDATE users SET failed_logins = 0, locked_until = NULL WHERE id = ?", (user_id,))


def set_password(db, user_id: int, password: str, *, hash_method=None, must_change: bool) -> None:
    """Store a new password hash, clear any lockout and end every other session.

    Runs inside the caller's transaction. One UPDATE, so no transaction of its own; callers
    that also write an audit row wrap both.
    """
    db.execute(
        """UPDATE users SET password_hash = ?, must_change_password = ?,
                  failed_logins = 0, locked_until = NULL,
                  session_version = session_version + 1
           WHERE id = ?""",
        (hash_password(password, hash_method), 1 if must_change else 0, user_id),
    )
