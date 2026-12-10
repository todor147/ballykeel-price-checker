"""Backup and restore commands (B1 to B5, PLAN_V2.md section 4)."""
import hashlib
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from ballykeel.db import get_db


def parts_in(path):
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute("SELECT COUNT(*) FROM parts").fetchone()[0]


def live_parts(app):
    with app.app_context():
        return get_db().execute("SELECT COUNT(*) FROM parts").fetchone()[0]


def make_backup(app, folder):
    result = app.test_cli_runner().invoke(args=["backup-db", "--dir", str(folder)])
    assert result.exit_code == 0, result.output
    assert "Backup written to " in result.output
    return result.output.split("Backup written to ", 1)[1].strip()


def test_b1_backup_file_has_the_data_and_schema_version(app, tmp_path):
    path = make_backup(app, tmp_path / "bk")
    assert parts_in(path) == 5
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2


def test_b1b_default_folder_is_the_backup_dir_setting(app, tmp_path):
    result = app.test_cli_runner().invoke(args=["backup-db"])
    assert result.exit_code == 0, result.output
    assert str(tmp_path / "backups") in result.output


def test_b2_restore_brings_deleted_parts_back_and_keeps_a_safety_copy(app, tmp_path):
    path = make_backup(app, tmp_path / "bk")
    with app.app_context():
        get_db().execute("DELETE FROM parts")
    assert live_parts(app) == 0

    result = app.test_cli_runner().invoke(args=["restore-db", path, "--yes"])
    assert result.exit_code == 0, result.output
    assert live_parts(app) == 5
    assert "Restored from" in result.output and "The previous data was saved to" in result.output
    safety = list((tmp_path / "backups").glob("*-before-restore.sqlite"))
    assert len(safety) == 1
    assert parts_in(safety[0]) == 0  # the safety copy holds the data as it was before the restore


def test_b3_declining_the_prompt_changes_nothing(app, tmp_path):
    path = make_backup(app, tmp_path / "bk")
    with app.app_context():
        get_db().execute("DELETE FROM parts")
    result = app.test_cli_runner().invoke(args=["restore-db", path], input="n\n")
    assert result.exit_code != 0
    assert "This replaces all data with the backup. Continue?" in result.output
    assert live_parts(app) == 0
    assert not (tmp_path / "backups").exists()


def test_b4_bad_files_are_refused(app, tmp_path):
    runner = app.test_cli_runner()
    text = tmp_path / "notes.txt"
    text.write_text("this is not a database, just some text " * 20)
    old = tmp_path / "old.sqlite"
    with closing(sqlite3.connect(old)) as conn:
        conn.execute("CREATE TABLE users (id INTEGER)")
        conn.execute("PRAGMA user_version = 1")
        conn.commit()
    odd = tmp_path / "odd.sqlite"
    with closing(sqlite3.connect(odd)) as conn:
        conn.execute("CREATE TABLE users (id INTEGER)")
        conn.execute("PRAGMA user_version = 2")
        conn.commit()

    cases = [
        (text, "That file is not a SQLite database."),
        (old, "That backup is from a different version of the app (schema 1, this app needs 2)."),
        (odd, "That database is missing tables:"),
        (app.config["DATABASE"], "That is the live database."),
    ]
    for path, message in cases:
        result = runner.invoke(args=["restore-db", str(path), "--yes"])
        assert result.exit_code != 0, path
        assert message in result.output, (path, result.output)
    assert live_parts(app) == 5
    assert not (tmp_path / "backups").exists()  # no safety copy for a refused restore


def test_b5_same_second_backup_is_refused_not_overwritten(app, tmp_path, monkeypatch):
    fixed = datetime(2026, 3, 1, 9, 30, 0, tzinfo=timezone.utc)
    monkeypatch.setattr("ballykeel.timefmt.utc_now", lambda: fixed)
    folder = tmp_path / "bk"
    first = make_backup(app, folder)
    digest = hashlib.sha256(open(first, "rb").read()).hexdigest()
    assert first.endswith("ballykeel-20260301-093000Z.sqlite")

    result = app.test_cli_runner().invoke(args=["backup-db", "--dir", str(folder)])
    assert result.exit_code != 0
    assert "already exists" in result.output
    assert hashlib.sha256(open(first, "rb").read()).hexdigest() == digest
    assert len(list(folder.iterdir())) == 1
