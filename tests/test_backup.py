"""Backup and restore commands (B1 to B5, docs/PLAN.md part 2 section 4)."""
import hashlib
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest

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
    fixed = datetime(2026, 3, 1, 9, 30, 0, tzinfo=UTC)
    monkeypatch.setattr("ballykeel.timefmt.utc_now", lambda: fixed)
    folder = tmp_path / "bk"
    first = make_backup(app, folder)
    digest = hashlib.sha256(Path(first).read_bytes()).hexdigest()
    assert first.endswith("ballykeel-20260301-093000Z.sqlite")

    result = app.test_cli_runner().invoke(args=["backup-db", "--dir", str(folder)])
    assert result.exit_code != 0
    assert "already exists" in result.output
    assert hashlib.sha256(Path(first).read_bytes()).hexdigest() == digest
    assert len(list(folder.iterdir())) == 1


# ---- batch C fix round (VC1, VC3) ----

def restore_output(app, path):
    result = app.test_cli_runner().invoke(args=["restore-db", str(path), "--yes"])
    assert result.exit_code != 0
    assert live_parts(app) == 5
    assert not Path(app.config["BACKUP_DIR"]).exists()  # no safety copy for a refused restore
    return result.output


def test_vc1_an_empty_file_says_it_is_empty(app, tmp_path):
    empty = tmp_path / "empty.sqlite"
    empty.write_bytes(b"")
    out = restore_output(app, empty)
    assert "That file is empty." in out
    assert "schema" not in out


def test_vc3_a_damaged_backup_is_refused_as_damaged(app, tmp_path):
    good = make_backup(app, tmp_path / "bk")
    data = bytearray(Path(good).read_bytes())
    broken = tmp_path / "broken.sqlite"
    # Keep the 100-byte header so it still looks like a database, scramble everything after it.
    broken.write_bytes(bytes(data[:100]) + bytes(b ^ 0xFF for b in data[100:]))
    out = restore_output(app, broken)
    assert "damaged" in out


def test_vc3_default_backup_folder_comes_from_the_env_variable(monkeypatch, tmp_path):
    from ballykeel import create_app
    monkeypatch.setenv("BALLYKEEL_BACKUP_DIR", str(tmp_path / "from-env"))
    app = create_app({"TESTING": True, "SECRET_KEY": "x", "DATABASE": str(tmp_path / "d.sqlite")})
    assert app.config["BACKUP_DIR"] == str(tmp_path / "from-env")


def test_vc3_default_backup_folder_falls_back_to_the_home_folder(monkeypatch, tmp_path):
    from ballykeel import create_app
    monkeypatch.delenv("BALLYKEEL_BACKUP_DIR", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    app = create_app({"TESTING": True, "SECRET_KEY": "x", "DATABASE": str(tmp_path / "d.sqlite")})
    assert app.config["BACKUP_DIR"] == str(tmp_path / "ballykeel-backups")


def test_vc3_snapshot_keep_env_is_read_and_a_bad_value_gives_a_clear_error(monkeypatch, tmp_path):
    from ballykeel import create_app
    config = {"TESTING": True, "SECRET_KEY": "x", "DATABASE": str(tmp_path / "d.sqlite")}
    monkeypatch.setenv("BALLYKEEL_SNAPSHOT_KEEP", "7")
    assert create_app(config).config["SNAPSHOT_KEEP"] == 7
    monkeypatch.setenv("BALLYKEEL_SNAPSHOT_KEEP", "lots")
    with pytest.raises(ValueError, match="BALLYKEEL_SNAPSHOT_KEEP must be a whole number"):
        create_app(config)


def test_vc4_restoring_the_live_file_is_refused_before_anything_is_opened(app, monkeypatch):
    """Without the live-database check this hangs (the backup copies the file onto itself).
    So assert it fails fast: no connection to the file and no safety copy may be attempted."""
    from ballykeel import db as db_module

    def must_not_run(*args, **kwargs):
        raise AssertionError("the live database was opened or copied before it was refused")

    monkeypatch.setattr(db_module, "_open_read_only", must_not_run)
    monkeypatch.setattr(db_module, "backup_database", must_not_run)
    with app.app_context():
        with pytest.raises(ValueError, match="That is the live database."):
            db_module.restore_database(app.config["DATABASE"], app.config["BACKUP_DIR"])


# ---- batch D ----

def test_schema_version_matches_what_init_db_sets(app):
    from ballykeel import db as db_module
    with app.app_context():
        assert get_db().execute("PRAGMA user_version").fetchone()[0] == db_module.SCHEMA_VERSION


def test_a_failed_backup_leaves_no_half_written_file(app, tmp_path, monkeypatch):
    from ballykeel import db as db_module

    class Broken:
        def backup(self, target):
            raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(db_module, "get_db", lambda: Broken())
    folder = tmp_path / "bk"
    with app.app_context():
        with pytest.raises(sqlite3.OperationalError, match="disk full"):
            db_module.backup_database(str(folder))
    assert list(folder.iterdir()) == []


def test_a_failed_integrity_check_is_refused_as_damaged(app, tmp_path, monkeypatch):
    from ballykeel import db as db_module
    good = make_backup(app, tmp_path / "bk")

    class Answer:
        def __init__(self, value):
            self.value = value

        def fetchone(self):
            return (self.value,)

        def __iter__(self):
            return iter([])

    class Fake:
        def execute(self, sql):
            return Answer("*** in database main ***" if "integrity_check" in sql else 2)

        def close(self):
            pass

    monkeypatch.setattr(db_module, "_open_read_only", lambda path: Fake())
    with pytest.raises(ValueError, match="damaged"):
        db_module.check_backup_file(good)


def test_restore_db_moves_the_catalogue_version_past_both_versions(app, tmp_path):
    """A preview opened before restore-db must be refused afterwards, even though upload ids come back."""
    import re

    from conftest import STAFF_LOGIN, login, upload
    backup = make_backup(app, tmp_path / "bk")  # catalogue version 1, no upload 2 yet
    client = app.test_client()
    login(client, *STAFF_LOGIN)
    new_file = b"part_number,description,list_price,stock\nNEW-1,Another part,5.00,1\n"
    first = upload(client, new_file)
    page = client.get(first.headers["Location"]).get_data(as_text=True)
    old_version = re.search(r'name="seen_version" value="(\d+)"', page).group(1)

    result = app.test_cli_runner().invoke(args=["restore-db", backup, "--yes"])
    assert result.exit_code == 0, result.output
    with app.app_context():
        # Without the bump this would still be 1, the same number the old preview holds.
        assert get_db().execute("SELECT version FROM catalogue_state").fetchone()[0] == int(old_version) + 1

    again = upload(client, new_file)  # the id of the lost upload is used again
    assert again.headers["Location"] == first.headers["Location"]
    resp = client.post(first.headers["Location"] + "/confirm",
                       data={"mode": "merge", "seen_version": old_version}, follow_redirects=True)
    assert "The catalogue changed since you opened this preview." in resp.get_data(as_text=True)
    assert live_parts(app) == 5


def test_the_version_bump_after_restore_runs_inside_a_transaction(app, tmp_path):
    """The only write after the backup copy must be wrapped in BEGIN IMMEDIATE ... COMMIT."""
    from ballykeel import db as db_module
    backup = make_backup(app, tmp_path / "bk")
    statements = []
    with app.app_context():
        conn = get_db()
        conn.set_trace_callback(statements.append)
        db_module.restore_database(backup, str(tmp_path / "safety"))
        conn.set_trace_callback(None)
    update = next(i for i, text in enumerate(statements) if text.startswith("UPDATE catalogue_state"))
    assert statements[update - 1] == "BEGIN IMMEDIATE"
    assert statements[update + 1] == "COMMIT"


# ---- fix round D2 ----

def fresh_app(tmp_path, name):
    from ballykeel import create_app
    folder = tmp_path / name
    folder.mkdir()
    return create_app({"TESTING": True, "SECRET_KEY": "x", "WTF_CSRF_ENABLED": False,
                       "PASSWORD_HASH_METHOD": "pbkdf2:sha256:1000",
                       "DATABASE": str(folder / "ballykeel.sqlite"), "BACKUP_DIR": str(folder / "backups")})


@pytest.mark.parametrize("existing", ["no file", "empty file"])
def test_restore_into_a_new_machine_works_and_skips_the_safety_copy(tmp_path, existing):
    source = fresh_app(tmp_path, "old-machine")
    assert source.test_cli_runner().invoke(args=["seed-demo", "--yes"]).exit_code == 0
    backup = make_backup(source, tmp_path / "carried")

    target = fresh_app(tmp_path, "new-machine")  # an existing folder, no database yet
    if existing == "empty file":
        Path(target.config["DATABASE"]).write_bytes(b"")
    result = target.test_cli_runner().invoke(args=["restore-db", backup, "--yes"])
    assert result.exit_code == 0, result.output
    assert "There was no existing data to save." in result.output
    assert live_parts(target) == 35
    with target.app_context():
        assert get_db().execute("SELECT version FROM catalogue_state").fetchone()[0] >= 2
    assert not Path(target.config["BACKUP_DIR"]).exists()  # no useless safety copy


def test_restore_version_is_the_larger_of_live_and_backup_plus_one(app, tmp_path):
    """Back up at version 1, move live to 2, open a preview at 2, restore the old backup: version 3."""
    import re

    from conftest import STAFF_LOGIN, login, upload
    backup = make_backup(app, tmp_path / "bk")  # catalogue version 1
    client = app.test_client()
    login(client, *STAFF_LOGIN)

    def seen_version(location):
        page = client.get(location).get_data(as_text=True)
        return re.search(r'name="seen_version" value="(\d+)"', page).group(1)

    one = b"part_number,description,list_price,stock\nNEW-1,Another part,5.00,1\n"
    two = b"part_number,description,list_price,stock\nNEW-2,Third part,6.00,1\n"
    first = upload(client, one).headers["Location"]
    applied = client.post(first + "/confirm", data={"mode": "merge", "seen_version": seen_version(first)})
    assert applied.status_code == 302
    second = upload(client, two).headers["Location"]
    old_preview = seen_version(second)
    assert old_preview == "2"

    result = app.test_cli_runner().invoke(args=["restore-db", backup, "--yes"])
    assert result.exit_code == 0, result.output
    with app.app_context():
        # max(live 2, backup 1) + 1. "version + 1" would give 2, and reading the live version after
        # the copy would also give 2: both would let the old preview through.
        assert get_db().execute("SELECT version FROM catalogue_state").fetchone()[0] == 3

    upload(client, one)  # ids come back: this is upload 2 again...
    again = upload(client, two).headers["Location"]  # ...and the lost upload 3's id is reused
    assert again == second
    resp = client.post(second + "/confirm", data={"mode": "merge", "seen_version": old_preview},
                       follow_redirects=True)
    assert "The catalogue changed since you opened this preview." in resp.get_data(as_text=True)
    assert live_parts(app) == 5
