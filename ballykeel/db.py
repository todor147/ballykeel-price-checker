"""SQLite connection handling. The only module that opens the database."""
import os
import sqlite3
from contextlib import closing, contextmanager
from importlib import resources
from pathlib import Path

import click
from flask import current_app, g

from ballykeel import timefmt

SCHEMA_VERSION = 2  # must equal PRAGMA user_version in schema.sql
REQUIRED_TABLES = {"users", "garages", "parts", "uploads", "catalogue_state", "discount_rates"}


class DatabaseFolderError(click.ClickException, RuntimeError):
    """The database folder is missing. A ClickException so `flask ...` commands print one clean
    `Error:` line and exit 1; a RuntimeError so code and tests that expect one still work."""


def get_db() -> sqlite3.Connection:
    """One connection per request, cached on flask.g."""
    if "db" not in g:
        # isolation_level=None = autocommit. Multi-statement writes use transaction() below.
        db = sqlite3.connect(current_app.config["DATABASE"], isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        # No WAL mode on purpose: it makes -wal/-shm files that OneDrive syncs badly.
        g.db = db
    return g.db


def close_db(exc=None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


@contextmanager
def transaction(db):
    """Run several statements as one all-or-nothing unit."""
    # BEGIN IMMEDIATE takes the write lock now, so two staff cannot interleave.
    db.execute("BEGIN IMMEDIATE")
    try:
        yield db
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise


def init_db() -> None:
    """Drop and recreate every table from schema.sql."""
    db = get_db()
    schema = resources.files("ballykeel").joinpath("schema.sql").read_text(encoding="utf-8")
    db.executescript(schema)


def init_app(app) -> None:
    app.config.setdefault("DATABASE", os.environ.get("BALLYKEEL_DATABASE")
                          or os.path.join(app.instance_path, "ballykeel.sqlite"))
    os.makedirs(app.instance_path, exist_ok=True)
    # Fail at start-up with a clear message, not with a generic 500 on the first request.
    folder = os.path.dirname(os.path.abspath(app.config["DATABASE"]))
    if not os.path.isdir(folder):
        raise DatabaseFolderError(
            f"Database folder does not exist: {folder}. Create it or change BALLYKEEL_DATABASE.")
    app.teardown_appcontext(close_db)


# ---------- backups ----------
# These use the SQLite backup API (a consistent copy even while the app is running).
# Every connection is closed explicitly: Windows keeps a file locked while it is open.

def backup_database(dest_dir: str, suffix: str = "") -> Path:
    """Copy the live database into dest_dir as ballykeel-YYYYMMDD-HHMMSSZ{suffix}.sqlite."""
    folder = Path(dest_dir)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = timefmt.utc_now().strftime("%Y%m%d-%H%M%S")
    dest = folder / f"ballykeel-{stamp}Z{suffix}.sqlite"
    if dest.exists():
        # Never overwrite an earlier backup.
        raise ValueError(f"A backup named {dest.name} already exists. Wait a second and try again.")
    try:
        with closing(sqlite3.connect(dest)) as target:
            get_db().backup(target)
    except BaseException:  # clean up the half-written file, whatever went wrong
        dest.unlink(missing_ok=True)
        raise
    return dest


def _open_read_only(path: str) -> sqlite3.Connection:
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)


def check_backup_file(path: str) -> None:
    """Raise ValueError (a message for the user) unless path is a usable backup of this app."""
    # SQLite opens a 0-byte file as a valid empty database, which would give a confusing
    # "schema 0" message below, so say plainly that the file is empty.
    if os.path.exists(path) and os.path.getsize(path) == 0:
        raise ValueError("That file is empty.")
    try:
        with closing(_open_read_only(path)) as conn:
            result = conn.execute("PRAGMA integrity_check").fetchone()[0]
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    except sqlite3.DatabaseError as exc:
        if "not a database" in str(exc) or "encrypted" in str(exc):
            raise ValueError("That file is not a SQLite database.") from exc
        raise ValueError("That database is damaged (integrity check failed).") from exc
    if result != "ok":
        raise ValueError("That database is damaged (integrity check failed).")
    if version != SCHEMA_VERSION:
        raise ValueError(f"That backup is from a different version of the app (schema {version}, "
                         f"this app needs {SCHEMA_VERSION}).")
    missing = sorted(REQUIRED_TABLES - tables)
    if missing:
        raise ValueError(f"That database is missing tables: {', '.join(missing)}.")


def restore_database(path: str, safety_dir: str) -> Path | None:
    """Replace the live data with a backup. Saves a safety copy of the live data first and
    returns its path, or None when the live database has no data yet (a new machine: nothing
    worth saving, and a copy of an empty file would only be clutter). Stop the app before running this."""
    live = current_app.config["DATABASE"]
    if os.path.exists(live) and os.path.samefile(path, live):
        raise ValueError("That is the live database.")
    check_backup_file(path)
    conn = get_db()
    has_data = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'catalogue_state'").fetchone() is not None
    safety = None
    before = 0  # no live catalogue yet: only the restored version counts
    if has_data:
        safety = backup_database(safety_dir, "-before-restore")
        before = conn.execute("SELECT version FROM catalogue_state WHERE id = 1").fetchone()[0]
    with closing(_open_read_only(path)) as src:
        src.backup(conn)
    # The backup brings its own (possibly older) catalogue version and upload ids. Move the version
    # past both, so a preview or restore page opened before this can never pass the stale check.
    # (Between the copy and this bump the old version is briefly visible; that is fine because the
    # app must be stopped while restoring.)
    with transaction(conn):
        conn.execute("UPDATE catalogue_state SET version = MAX(?, version) + 1 WHERE id = 1", (before,))
    return safety
