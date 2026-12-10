"""Upload queries and the apply / restore logic. All SQL for uploads lives here.

Life of an upload: create_pending_upload (staged, catalogue untouched) then either
apply_upload, discard_upload, or nothing. Applying saves a copy of the catalogue as it was
before; restore_before puts that copy back (and marks that upload and every later applied
one as rolled back). Only the latest SNAPSHOT_KEEP applied uploads keep their copy.
"""
from ballykeel.core.catalogue_diff import CatalogueDiff, Part, compute_diff, removals_for_mode
from ballykeel.core.csv_import import ParseResult
from ballykeel.data.parts import load_catalogue
from ballykeel.db import transaction
from ballykeel.timefmt import utc_now_iso

MODES = ("replace", "merge")


class UploadError(Exception):
    """Base class. The message is shown to staff as is."""


class UploadNotPending(UploadError):
    pass


class StaleCatalogue(UploadError):
    pass


class CannotRestore(UploadError):
    pass


def current_version(db) -> int:
    return db.execute("SELECT version FROM catalogue_state WHERE id = 1").fetchone()[0]


def _bump_version(db) -> int:
    """Add 1 to the catalogue version and return it. Runs inside the caller's transaction."""
    db.execute("UPDATE catalogue_state SET version = version + 1 WHERE id = 1")
    return current_version(db)


def create_pending_upload(db, *, user_id: int, filename: str, mode: str,
                          parsed: ParseResult) -> int:
    """Store a parsed file as a pending upload. The parts table is not touched."""
    if mode not in MODES:
        raise ValueError(f"Unknown mode: {mode!r}")
    # Three tables are written, so they go in together or not at all.
    with transaction(db):
        cur = db.execute(
            """INSERT INTO uploads (filename, mode, status, uploaded_by, uploaded_at,
                                    data_rows, valid_rows, skipped_rows, blank_rows, notes)
               VALUES (?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?)""",
            (filename, mode, user_id, utc_now_iso(), parsed.data_rows, len(parsed.rows),
             len(parsed.skipped), parsed.blank_rows, "\n".join(parsed.notes)),
        )
        upload_id = cur.lastrowid
        for r in parsed.rows:
            db.execute(
                """INSERT INTO upload_rows (upload_id, line_no, part_number, description,
                                            list_price_cents, stock)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (upload_id, r.line_no, r.part_number, r.description, r.list_price_cents, r.stock),
            )
        for s in parsed.skipped:
            db.execute(
                "INSERT INTO upload_skipped_rows (upload_id, line_no, part_number, reason) "
                "VALUES (?, ?, ?, ?)",
                (upload_id, s.line_no, s.part_number, s.reason),
            )
    return upload_id


# One SELECT shared by get_upload and list_uploads: the upload plus the names of the people.
_UPLOAD_SELECT = """
    SELECT up.*,
           u1.display_name AS uploaded_by_name,
           u2.display_name AS applied_by_name,
           u3.display_name AS rolled_back_by_name,
           u4.display_name AS discarded_by_name,
           EXISTS(SELECT 1 FROM part_snapshots ps WHERE ps.upload_id = up.id) AS has_snapshot
    FROM uploads up
    JOIN users u1 ON u1.id = up.uploaded_by
    LEFT JOIN users u2 ON u2.id = up.applied_by
    LEFT JOIN users u3 ON u3.id = up.rolled_back_by
    LEFT JOIN users u4 ON u4.id = up.discarded_by
"""


def get_upload(db, upload_id: int):
    return db.execute(_UPLOAD_SELECT + " WHERE up.id = ?", (upload_id,)).fetchone()


def list_uploads(db, limit: int = 50, status: str | None = None):
    if status is None:
        return db.execute(_UPLOAD_SELECT + " ORDER BY up.id DESC LIMIT ?", (limit,)).fetchall()
    return db.execute(_UPLOAD_SELECT + " WHERE up.status = ? ORDER BY up.id DESC LIMIT ?",
                      (status, limit)).fetchall()


def get_staged_parts(db, upload_id: int) -> list[Part]:
    rows = db.execute(
        """SELECT part_number, description, list_price_cents, stock
           FROM upload_rows WHERE upload_id = ? ORDER BY line_no""",
        (upload_id,),
    ).fetchall()
    return [Part(r["part_number"], r["description"], r["list_price_cents"], r["stock"])
            for r in rows]


def get_skipped_rows(db, upload_id: int):
    return db.execute(
        "SELECT line_no, part_number, reason FROM upload_skipped_rows "
        "WHERE upload_id = ? ORDER BY line_no",
        (upload_id,),
    ).fetchall()


def staged_skipped_part_numbers(db, upload_id: int) -> set[str]:
    rows = db.execute(
        "SELECT DISTINCT part_number FROM upload_skipped_rows "
        "WHERE upload_id = ? AND part_number != ''",
        (upload_id,),
    ).fetchall()
    return {r["part_number"] for r in rows}


def diff_for_upload(db, upload_id: int) -> CatalogueDiff:
    """Compare a staged upload with the catalogue as it is right now."""
    return compute_diff(load_catalogue(db), get_staged_parts(db, upload_id),
                        staged_skipped_part_numbers(db, upload_id))


def apply_upload(db, upload_id: int, *, mode: str, seen_version: int,
                 user_id: int, keep_snapshots: int = 20) -> CatalogueDiff:
    """Make a pending upload live. Everything happens in one transaction."""
    if mode not in MODES:
        raise ValueError(f"Unknown mode: {mode!r}")
    with transaction(db):
        now = utc_now_iso()
        # 1. The status check is INSIDE the transaction. BEGIN IMMEDIATE holds the write
        # lock, so if two clicks arrive together the second waits, then sees "applied"
        # here and stops. Checking before BEGIN would leave a gap where both pass.
        upload = db.execute("SELECT status FROM uploads WHERE id = ?", (upload_id,)).fetchone()
        if upload is None or upload["status"] != "pending":
            raise UploadNotPending("This upload was already applied or discarded.")

        # 2. seen_version is the catalogue version the staff member looked at in the
        # preview. If anything changed since (another apply or a restore), what they
        # confirmed is no longer what would happen, so make them look again.
        if current_version(db) != seen_version:
            raise StaleCatalogue(
                "The catalogue changed since you opened this preview. Please review it again."
            )

        # 3. Work the diff out again from the live data rather than trusting the preview.
        diff = diff_for_upload(db, upload_id)

        # 4. Snapshot BEFORE the upsert: this copy of the whole catalogue is what restore puts back.
        db.execute(
            """INSERT INTO part_snapshots (upload_id, part_number, description,
                                           list_price_cents, stock, updated_at)
               SELECT ?, part_number, description, list_price_cents, stock, updated_at
               FROM parts""",
            (upload_id,),
        )

        # 5. Insert new parts and update changed ones. Unchanged parts are left alone so
        # they keep their old updated_at.
        new_parts = list(diff.added) + [c.new for c in diff.changed]
        for p in new_parts:
            db.execute(
                """INSERT INTO parts (part_number, description, list_price_cents, stock, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(part_number) DO UPDATE SET
                     description = excluded.description,
                     list_price_cents = excluded.list_price_cents,
                     stock = excluded.stock,
                     updated_at = excluded.updated_at""",
                (p.part_number, p.description, p.list_price_cents, p.stock, now),
            )

        # 6. Replace mode deletes parts missing from the file. kept_because_skipped is not
        # in not_in_file, so a part named in a bad row survives (one typo must not delete it).
        removals = removals_for_mode(diff, mode)
        for p in removals:
            db.execute("DELETE FROM parts WHERE part_number = ?", (p.part_number,))

        # 7. New catalogue version, so any other open preview becomes stale.
        version_after = _bump_version(db)

        # 8. Mark applied. "AND status = 'pending'" plus the rowcount check is a second guard.
        cur = db.execute(
            """UPDATE uploads SET status = 'applied', mode = ?, applied_by = ?, applied_at = ?,
                      added_count = ?, changed_count = ?, removed_count = ?, version_after = ?
               WHERE id = ? AND status = 'pending'""",
            (mode, user_id, now, len(diff.added), len(diff.changed), len(removals),
             version_after, upload_id),
        )
        if cur.rowcount != 1:  # pragma: no cover - race-only guard: the status check above holds the write lock
            raise UploadNotPending("This upload was already applied or discarded.")

        # 9. Last step, AFTER the upload is marked applied, so "the latest N applied uploads"
        # includes this one and it always keeps its own snapshot.
        _prune_snapshots(db, keep_snapshots)
    return diff


def discard_upload(db, upload_id: int, user_id: int) -> None:
    with transaction(db):
        now = utc_now_iso()
        cur = db.execute(
            "UPDATE uploads SET status = 'discarded', discarded_by = ?, discarded_at = ? "
            "WHERE id = ? AND status = 'pending'",
            (user_id, now, upload_id),
        )
        if cur.rowcount != 1:
            raise UploadNotPending("This upload was already applied or discarded.")


def restore_blocker(upload) -> str | None:
    """Why the catalogue can't be restored to before this upload, or None if it can.

    The pruned check comes first: a pruned upload also has no snapshot rows, but the honest
    reason is that the copy was removed. "Empty" only means the catalogue was empty before
    the upload (the seed import), where restoring would delete every part.
    """
    n = upload["id"]
    if upload["status"] != "applied":
        return (f"Upload {n} is not live (it was never applied, or it was already rolled back), "
                "so the catalogue can't be restored to before it.")
    if upload["snapshot_pruned"]:
        return (f"The saved copy of the catalogue from before upload {n} was removed to save space, "
                "so it can't be restored.")
    if not upload["has_snapshot"]:
        return (f"Restoring to before upload {n} would leave the catalogue empty, so it can't be "
                "restored. Upload a corrected file instead.")
    return None


def get_snapshot_parts(db, upload_id: int) -> list[Part]:
    rows = db.execute(
        """SELECT part_number, description, list_price_cents, stock
           FROM part_snapshots WHERE upload_id = ? ORDER BY part_number""",
        (upload_id,),
    ).fetchall()
    return [Part(r["part_number"], r["description"], r["list_price_cents"], r["stock"])
            for r in rows]


def restore_preview(db, upload_id: int) -> CatalogueDiff:
    """What a restore would do: added = brought back, changed = changed back, not_in_file = removed."""
    return compute_diff(load_catalogue(db), get_snapshot_parts(db, upload_id), set())


def uploads_rolled_back_by(db, upload_id: int) -> list[int]:
    """Ids of the applied uploads a restore to before upload_id would mark rolled back
    (that upload and every applied one after it), oldest first."""
    target = db.execute("SELECT version_after FROM uploads WHERE id = ?", (upload_id,)).fetchone()
    if target is None or target["version_after"] is None:
        return []
    rows = db.execute(
        "SELECT id FROM uploads WHERE status = 'applied' AND version_after >= ? "
        "ORDER BY version_after", (target["version_after"],)).fetchall()
    return [r["id"] for r in rows]


def restore_before(db, upload_id: int, *, seen_version: int, user_id: int) -> list[int]:
    """Put the catalogue back as it was before upload_id. Returns the ids marked rolled back.

    Everything is re-read inside the transaction (BEGIN IMMEDIATE), not trusted from the page.
    """
    with transaction(db):
        now = utc_now_iso()
        upload = get_upload(db, upload_id)
        if upload is None:
            raise CannotRestore("That upload does not exist.")
        blocker = restore_blocker(upload)
        if blocker:
            raise CannotRestore(blocker)
        if current_version(db) != seen_version:
            raise StaleCatalogue("The catalogue changed since you opened this page. Please check it again.")
        ids = uploads_rolled_back_by(db, upload_id)
        db.execute("DELETE FROM parts")
        db.execute(
            """INSERT INTO parts (part_number, description, list_price_cents, stock, updated_at)
               SELECT part_number, description, list_price_cents, stock, updated_at
               FROM part_snapshots WHERE upload_id = ?""",
            (upload_id,),
        )
        _bump_version(db)  # a restore is a catalogue change too, so open previews go stale
        # >= : the target and every later applied upload (their changes are gone from the catalogue).
        db.execute(
            "UPDATE uploads SET status = 'rolled_back', rolled_back_by = ?, rolled_back_at = ? "
            "WHERE status = 'applied' AND version_after >= ?",
            (user_id, now, upload["version_after"]),
        )
    return ids


def undoable_upload_id(db) -> int | None:
    """The latest applied upload, if nothing changed after it and it can be restored; else None."""
    row = db.execute(
        "SELECT id, version_after FROM uploads WHERE status = 'applied' "
        "ORDER BY version_after DESC LIMIT 1"
    ).fetchone()
    if row is None or row["version_after"] != current_version(db):
        return None
    if restore_blocker(get_upload(db, row["id"])) is not None:
        return None
    return row["id"]


def _prune_snapshots(db, keep: int) -> int:
    """Drop saved copies for all but the latest `keep` applied uploads. Runs inside the
    caller's transaction: apply_upload (or prune_snapshots) supplies it. Returns how many uploads were marked."""
    cur = db.execute(
        "UPDATE uploads SET snapshot_pruned = 1 "
        "WHERE snapshot_pruned = 0 AND status IN ('applied', 'rolled_back') "
        "AND id NOT IN (SELECT id FROM uploads WHERE status = 'applied' "
        "ORDER BY version_after DESC LIMIT ?)", (keep,))
    db.execute(
        "DELETE FROM part_snapshots WHERE upload_id NOT IN "
        "(SELECT id FROM uploads WHERE status = 'applied' ORDER BY version_after DESC LIMIT ?)",
        (keep,))
    return cur.rowcount


def prune_snapshots(db, keep: int) -> int:
    with transaction(db):
        return _prune_snapshots(db, keep)


def last_catalogue_change(db):
    """Latest apply or undo as a dict (kind, when, who, filename, id), or None.

    A rolled back upload counts from its rollback time (COALESCE picks rolled_back_at), otherwise
    from its apply time. Ties within one second between different uploads fall back to the
    higher id, which is good enough for a display line.
    """
    row = db.execute(
        _UPLOAD_SELECT + " WHERE up.status IN ('applied', 'rolled_back') "
        "ORDER BY COALESCE(up.rolled_back_at, up.applied_at) DESC, up.id DESC LIMIT 1"
    ).fetchone()
    if row is None:
        return None
    if row["rolled_back_at"] is not None:
        return {"kind": "rolled back", "when": row["rolled_back_at"],
                "who": row["rolled_back_by_name"], "filename": row["filename"], "id": row["id"]}
    return {"kind": "applied", "when": row["applied_at"],
            "who": row["applied_by_name"], "filename": row["filename"], "id": row["id"]}
