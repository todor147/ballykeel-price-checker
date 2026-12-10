"""SQLite connection handling. The only module that opens the database."""
import os
import sqlite3
from contextlib import contextmanager
from importlib import resources

from flask import current_app, g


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
    app.teardown_appcontext(close_db)
