"""Discount rate queries. All SQL for discount_rates and rate_changes lives here."""
from ballykeel.core.pricing import LEVELS
from ballykeel.db import transaction
from ballykeel.timefmt import utc_now_iso


def get_rates(db) -> dict[str, int]:
    rows = db.execute("SELECT level, percent FROM discount_rates").fetchall()
    by_level = {r["level"]: r["percent"] for r in rows}
    return {level: by_level[level] for level in LEVELS}


def update_rates(db, new: dict[str, int], staff_user_id: int) -> list[tuple[str, int, int]]:
    """Save changed rates and one audit row per change, all in one transaction.

    Returns (level, old, new) for each level that changed.
    """
    changed = []
    with transaction(db):
        old = get_rates(db)
        for level in LEVELS:
            if old[level] == new[level]:
                continue
            db.execute("UPDATE discount_rates SET percent = ? WHERE level = ?", (new[level], level))
            db.execute(
                """INSERT INTO rate_changes (level, old_percent, new_percent, changed_by, changed_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (level, old[level], new[level], staff_user_id, utc_now_iso()),
            )
            changed.append((level, old[level], new[level]))
    return changed


def recent_rate_changes(db, limit: int = 20):
    return db.execute(
        """SELECT rc.id, rc.level, rc.old_percent, rc.new_percent, rc.changed_at,
                  u.display_name AS staff_name
           FROM rate_changes rc JOIN users u ON u.id = rc.changed_by
           ORDER BY rc.id DESC LIMIT ?""",
        (limit,),
    ).fetchall()
