"""Upload queries and the apply / undo logic. All SQL for uploads lives here.

Life of an upload: create_pending_upload (staged, catalogue untouched) then either
apply_upload, discard_upload, or nothing. An applied upload can be undone with
rollback_upload while it is still the latest change to the catalogue.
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


class CannotUndo(UploadError):
    pass


def current_version(db) -> int:
    return db.execute("SELECT version FROM catalogue_state WHERE id = 1").fetchone()[0]


def _bump_version(db) -> int:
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
           u4.display_name AS discarded_by_name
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
                 user_id: int) -> CatalogueDiff:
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
        # preview. If anything changed since (another apply or an undo), what they
        # confirmed is no longer what would happen, so make them look again.
        if current_version(db) != seen_version:
            raise StaleCatalogue(
                "The catalogue changed since you opened this preview. Please review it again."
            )

        # 3. Work the diff out again from the live data rather than trusting the preview.
        diff = diff_for_upload(db, upload_id)

        # 4. Snapshot BEFORE the upsert: this copy of the whole catalogue is what undo restores.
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
        if cur.rowcount != 1:
            raise UploadNotPending("This upload was already applied or discarded.")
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


def _latest_apply_id(db) -> int | None:
    """The latest applied upload if nothing changed after it, else None. Undo also needs a non-empty snapshot."""
    row = db.execute(
        "SELECT id, version_after FROM uploads WHERE status = 'applied' "
        "ORDER BY version_after DESC LIMIT 1"
    ).fetchone()
    if row is None or row["version_after"] != current_version(db):
        return None
    return row["id"]


def _has_snapshot(db, upload_id: int) -> bool:
    """True if this upload saved at least one part before it ran.

    The very first upload (the seed import) starts from an empty catalogue, so its
    snapshot is empty. Restoring an empty snapshot would wipe every part.
    """
    row = db.execute(
        "SELECT 1 FROM part_snapshots WHERE upload_id = ? LIMIT 1", (upload_id,)
    ).fetchone()
    return row is not None


def undoable_upload_id(db) -> int | None:
    """The upload staff may undo now, or None. It must be the latest change and restorable."""
    upload_id = _latest_apply_id(db)
    if upload_id is not None and _has_snapshot(db, upload_id):
        return upload_id
    return None


def last_catalogue_change(db):
    """Latest apply or undo as a dict (kind, when, who, filename, id), or None.

    An undone upload counts from its undo time (COALESCE picks rolled_back_at), otherwise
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
        return {"kind": "undone", "when": row["rolled_back_at"],
                "who": row["rolled_back_by_name"], "filename": row["filename"], "id": row["id"]}
    return {"kind": "applied", "when": row["applied_at"],
            "who": row["applied_by_name"], "filename": row["filename"], "id": row["id"]}


def rollback_upload(db, upload_id: int, user_id: int) -> None:
    """Put the catalogue back as it was before this upload (single step only)."""
    with transaction(db):
        now = utc_now_iso()
        # Only the newest catalogue change can be undone. If anything was applied after it,
        # the snapshot is out of date and restoring it would wipe that later work.
        if upload_id != _latest_apply_id(db):
            raise CannotUndo(
                "This upload can't be undone. Only the latest change to the catalogue can be undone."
            )
        # An empty snapshot means the catalogue was empty before this upload (the seed
        # import). Restoring it would delete every part, so refuse.
        if not _has_snapshot(db, upload_id):
            raise CannotUndo(
                "Undoing this upload would leave the catalogue empty, so it can't be undone. "
                "Upload a corrected file instead."
            )
        db.execute("DELETE FROM parts")
        db.execute(
            """INSERT INTO parts (part_number, description, list_price_cents, stock, updated_at)
               SELECT part_number, description, list_price_cents, stock, updated_at
               FROM part_snapshots WHERE upload_id = ?""",
            (upload_id,),
        )
        _bump_version(db)  # an undo is also a catalogue change, so open previews go stale
        cur = db.execute(
            "UPDATE uploads SET status = 'rolled_back', rolled_back_by = ?, rolled_back_at = ? "
            "WHERE id = ? AND status = 'applied'",
            (user_id, now, upload_id),
        )
        if cur.rowcount != 1:
            raise CannotUndo("This upload can't be undone.")
