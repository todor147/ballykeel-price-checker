"""Garage queries. All SQL for garages and level_changes lives here."""
from ballykeel.core.pricing import LEVELS
from ballykeel.db import transaction
from ballykeel.timefmt import utc_now_iso


def create_garage(db, *, account_code, name, town, price_level) -> int:
    """Add a garage row. Runs inside the caller's transaction."""
    cur = db.execute(
        "INSERT INTO garages (account_code, name, town, price_level) VALUES (?, ?, ?, ?)",
        (account_code, name, town, price_level),
    )
    return cur.lastrowid


def list_garages(db):
    return db.execute("SELECT * FROM garages ORDER BY account_code").fetchall()


def get_garage(db, garage_id: int):
    return db.execute("SELECT * FROM garages WHERE id = ?", (garage_id,)).fetchone()


def change_level(db, garage_id: int, new_level: str, staff_user_id: int) -> str | None:
    """Set a garage's level and write an audit row.

    Returns the level it had before, or None if the level was already the same.
    """
    if new_level not in LEVELS:
        raise ValueError(f"Unknown price level: {new_level!r}")
    # The read and both writes sit in one transaction so the audit row always matches the change.
    with transaction(db):
        garage = get_garage(db, garage_id)
        if garage is None:
            raise LookupError(f"No garage with id {garage_id}")
        if garage["price_level"] == new_level:
            return None
        db.execute("UPDATE garages SET price_level = ? WHERE id = ?", (new_level, garage_id))
        db.execute(
            """INSERT INTO level_changes (garage_id, old_level, new_level, changed_by, changed_at)
               VALUES (?, ?, ?, ?, ?)""",
            (garage_id, garage["price_level"], new_level, staff_user_id, utc_now_iso()),
        )
    return garage["price_level"]


def recent_level_changes(db, limit: int = 20):
    return db.execute(
        """SELECT lc.id, lc.old_level, lc.new_level, lc.changed_at,
                  g.name AS garage_name, g.account_code, u.display_name AS staff_name
           FROM level_changes lc
           JOIN garages g ON g.id = lc.garage_id
           JOIN users u ON u.id = lc.changed_by
           ORDER BY lc.id DESC LIMIT ?""",
        (limit,),
    ).fetchall()
