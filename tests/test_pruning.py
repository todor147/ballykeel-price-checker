"""Snapshot pruning (PR1 to PR5, docs/PLAN.md part 2 section 4)."""
import re

import pytest

from ballykeel import create_app
from ballykeel.data import uploads
from ballykeel.data.parts import load_catalogue
from ballykeel.db import get_db
from conftest import STAFF_LOGIN, csv_bytes, login, upload


def apply_file(client, app, content):
    resp = upload(client, content, mode="merge")
    upload_id = int(re.search(r"/(\d+)$", resp.headers["Location"]).group(1))
    with app.app_context():
        seen = uploads.current_version(get_db())
    client.post(f"/staff/uploads/{upload_id}/confirm", data={"mode": "merge", "seen_version": seen})
    return upload_id


def snapshot_rows(app, upload_id):
    with app.app_context():
        return get_db().execute("SELECT COUNT(*) FROM part_snapshots WHERE upload_id = ?",
                                (upload_id,)).fetchone()[0]


def pruned_flag(app, upload_id):
    with app.app_context():
        return get_db().execute("SELECT snapshot_pruned FROM uploads WHERE id = ?",
                                (upload_id,)).fetchone()[0]


def new_part(n):
    return csv_bytes([(f"NEW-{n}", f"New part {n}", 100 * n, n)])


def catalogue(app):
    with app.app_context():
        return load_catalogue(get_db())


def test_pr1_oldest_upload_loses_its_copy_and_cannot_be_restored(make_app):
    app = make_app(SNAPSHOT_KEEP=2)
    client = app.test_client()
    login(client, *STAFF_LOGIN)
    ids = [apply_file(client, app, new_part(n)) for n in (1, 2, 3)]
    oldest, middle, newest = ids
    assert snapshot_rows(app, oldest) == 0 and pruned_flag(app, oldest) == 1
    assert snapshot_rows(app, middle) > 0 and pruned_flag(app, middle) == 0
    assert snapshot_rows(app, newest) > 0 and pruned_flag(app, newest) == 0

    before = catalogue(app)
    html = client.get(f"/staff/uploads/{oldest}/restore").get_data(as_text=True)
    assert "removed to save space" in html
    assert 'name="confirm_restore"' not in html
    with app.app_context():
        seen = uploads.current_version(get_db())
    resp = client.post(f"/staff/uploads/{oldest}/restore",
                       data={"seen_version": seen, "confirm_restore": "1"}, follow_redirects=True)
    assert "removed to save space" in resp.get_data(as_text=True)
    assert catalogue(app) == before
    # History says so too.
    assert "Can't restore" in client.get("/staff/uploads").get_data(as_text=True)


def test_pr2_the_just_applied_upload_keeps_its_copy_with_keep_one(make_app):
    app = make_app(SNAPSHOT_KEEP=1)
    client = app.test_client()
    login(client, *STAFF_LOGIN)
    before = catalogue(app)
    upload_id = apply_file(client, app, new_part(1))
    assert snapshot_rows(app, upload_id) > 0 and pruned_flag(app, upload_id) == 0
    with app.app_context():
        assert uploads.undoable_upload_id(get_db()) == upload_id
    with app.app_context():
        seen = uploads.current_version(get_db())
    client.post(f"/staff/uploads/{upload_id}/restore", data={"seen_version": seen, "confirm_restore": "1"})
    assert catalogue(app) == before


def test_pr3_a_failing_prune_rolls_back_the_whole_apply(app, monkeypatch):
    client = app.test_client()
    login(client, *STAFF_LOGIN)
    before = catalogue(app)
    resp = upload(client, new_part(1), mode="merge")
    upload_id = int(re.search(r"/(\d+)$", resp.headers["Location"]).group(1))
    with app.app_context():
        version_before = uploads.current_version(get_db())

    def boom(db, keep):
        raise RuntimeError("simulated failure while pruning")
    monkeypatch.setattr(uploads, "_prune_snapshots", boom)
    with app.app_context(), pytest.raises(RuntimeError):
        uploads.apply_upload(get_db(), upload_id, mode="merge", seen_version=version_before, user_id=1)
    monkeypatch.undo()

    assert catalogue(app) == before
    with app.app_context():
        assert uploads.current_version(get_db()) == version_before
        assert uploads.get_upload(get_db(), upload_id)["status"] == "pending"
    assert snapshot_rows(app, upload_id) == 0


def test_pr4_cli_prune_snapshots(app):
    client = app.test_client()
    login(client, *STAFF_LOGIN)
    ids = [apply_file(client, app, new_part(n)) for n in (1, 2)]  # applied: 1 (seed), 2, 3
    assert snapshot_rows(app, ids[0]) > 0

    result = app.test_cli_runner().invoke(args=["prune-snapshots", "--keep", "1"])
    assert result.exit_code == 0, result.output
    assert "Saved copies kept for the latest 1 applied uploads. Removed 2." in result.output
    assert snapshot_rows(app, ids[0]) == 0 and pruned_flag(app, ids[0]) == 1
    assert snapshot_rows(app, ids[1]) > 0 and pruned_flag(app, ids[1]) == 0

    again = app.test_cli_runner().invoke(args=["prune-snapshots", "--keep", "1"])
    assert "Removed 0." in again.output
    bad = app.test_cli_runner().invoke(args=["prune-snapshots", "--keep", "0"])
    assert bad.exit_code != 0


def test_pr5_snapshot_keep_below_one_is_refused(tmp_path):
    with pytest.raises(ValueError):
        create_app({"TESTING": True, "DATABASE": str(tmp_path / "x.sqlite"),
                    "SECRET_KEY": "t", "SNAPSHOT_KEEP": 0})
