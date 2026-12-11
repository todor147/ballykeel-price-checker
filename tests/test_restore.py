"""Restore to before an upload (S4-1 to S4-8, docs/PLAN.md part 2 section 4)."""
import re

import pytest

from ballykeel.data import uploads
from ballykeel.data.parts import load_catalogue
from ballykeel.db import get_db
from conftest import GOLD_LOGIN, SAMPLE, SILVER_LOGIN, STAFF_LOGIN, csv_bytes, login, upload

SAMPLE_CSV = (SAMPLE / "parts_sample.csv").read_bytes()
EXTRA_CSV = csv_bytes([("NEW-1", "Another part", 500, 1)])


@pytest.fixture
def staff(client):
    login(client, *STAFF_LOGIN)
    return client


def catalogue(app):
    with app.app_context():
        return load_catalogue(get_db())


def version(app):
    with app.app_context():
        return uploads.current_version(get_db())


def status(app, upload_id):
    with app.app_context():
        return uploads.get_upload(get_db(), upload_id)["status"]


def apply_file(client, app, content, mode="merge"):
    """Upload and confirm a file the way staff do. Returns the upload id."""
    resp = upload(client, content, mode=mode)
    upload_id = int(re.search(r"/staff/uploads/(\d+)$", resp.headers["Location"]).group(1))
    client.post(f"/staff/uploads/{upload_id}/confirm",
                data={"mode": mode, "seen_version": version(app), "ack_warnings": "1"})
    assert status(app, upload_id) == "applied"
    return upload_id


def restore_page(client, upload_id):
    return client.get(f"/staff/uploads/{upload_id}/restore").get_data(as_text=True)


def restore(client, app, upload_id, tick=True, seen_version=None):
    data = {"seen_version": version(app) if seen_version is None else seen_version}
    if tick:
        data["confirm_restore"] = "1"
    return client.post(f"/staff/uploads/{upload_id}/restore", data=data, follow_redirects=True)


def count_of(html, label):
    flat = re.sub(r">\s+<", "><", re.sub(r"\s+", " ", html))
    return int(re.search(rf"<dt>{label}</dt><dd>(\d+)</dd>", flat).group(1))


def test_s4_1_restore_page_changes_nothing_and_shows_the_right_counts(app, staff):
    before = catalogue(app)
    a = apply_file(staff, app, SAMPLE_CSV)  # 2 new, 1 changed
    after_a = catalogue(app)
    version_before = version(app)

    html = restore_page(staff, a)
    assert catalogue(app) == after_a
    assert version(app) == version_before
    assert status(app, a) == "applied"
    assert f"Restore the catalogue to before upload {a}" in html
    assert count_of(html, "Parts now") == 7
    assert count_of(html, "Parts after restore") == 5
    assert count_of(html, "Brought back") == 0
    assert count_of(html, "Changed back") == 1
    assert count_of(html, "Removed") == 2
    assert "These uploads will be marked rolled back" in html
    assert "This can't be undone." in html
    assert 'name="confirm_restore"' in html and "required" in html
    assert f"I want to restore the catalogue to how it was before upload {a}" in html
    assert before != after_a


def test_s4_2_restore_before_an_older_upload_rolls_back_every_later_one(app, staff):
    before = catalogue(app)
    a = apply_file(staff, app, SAMPLE_CSV)
    b = apply_file(staff, app, EXTRA_CSV)
    version_before = version(app)
    assert catalogue(app) != before

    html = restore_page(staff, a)
    assert f"Upload {a}:" in html and f"Upload {b}:" in html

    resp = restore(staff, app, a)
    assert f"Uploads rolled back: {a}, {b}." in resp.get_data(as_text=True)
    assert catalogue(app) == before
    assert status(app, a) == "rolled_back" and status(app, b) == "rolled_back"
    assert status(app, 1) == "applied"  # the seed import came earlier and stays
    assert version(app) == version_before + 1


def test_s4_3_stale_seen_version_is_refused(app, staff):
    a = apply_file(staff, app, SAMPLE_CSV)
    after = catalogue(app)
    resp = restore(staff, app, a, seen_version=version(app) - 1)
    assert "The catalogue changed since you opened this page" in resp.get_data(as_text=True)
    assert catalogue(app) == after
    assert status(app, a) == "applied"


def test_s4_3b_missing_tick_or_bad_version(app, staff):
    a = apply_file(staff, app, SAMPLE_CSV)
    after = catalogue(app)
    resp = restore(staff, app, a, tick=False)
    assert "Tick the box to confirm the restore." in resp.get_data(as_text=True)
    bad = staff.post(f"/staff/uploads/{a}/restore",
                     data={"seen_version": "abc", "confirm_restore": "1"})
    assert bad.status_code == 400
    assert staff.get("/staff/uploads/9999/restore").status_code == 404
    assert catalogue(app) == after and status(app, a) == "applied"


def test_s4_4_double_post_second_says_not_live(app, staff):
    before = catalogue(app)
    a = apply_file(staff, app, SAMPLE_CSV)
    seen = version(app)
    restore(staff, app, a, seen_version=seen)
    version_after = version(app)
    resp = restore(staff, app, a, seen_version=seen)
    assert "is not live" in resp.get_data(as_text=True)
    assert catalogue(app) == before
    assert version(app) == version_after


def test_s4_5_rolled_back_and_pending_uploads_are_refused(app, staff):
    a = apply_file(staff, app, SAMPLE_CSV)
    restore(staff, app, a)
    pending = int(re.search(r"/(\d+)$", upload(staff, EXTRA_CSV).headers["Location"]).group(1))
    before = catalogue(app)
    for upload_id in (a, pending):
        assert "is not live" in restore_page(staff, upload_id)
        assert 'name="confirm_restore"' not in restore_page(staff, upload_id)
        resp = restore(staff, app, upload_id)
        assert "is not live" in resp.get_data(as_text=True)
    assert catalogue(app) == before
    assert status(app, pending) == "pending"


def test_s4_6_restore_makes_an_open_preview_stale(app, staff):
    a = apply_file(staff, app, SAMPLE_CSV)
    pending = int(re.search(r"/(\d+)$", upload(staff, EXTRA_CSV).headers["Location"]).group(1))
    seen = version(app)
    restore(staff, app, a)
    resp = staff.post(f"/staff/uploads/{pending}/confirm",
                      data={"mode": "merge", "seen_version": seen}, follow_redirects=True)
    assert "The catalogue changed since you opened this preview" in resp.get_data(as_text=True)
    assert status(app, pending) == "pending"
    assert "NEW-1" not in catalogue(app)


def test_s4_7_failure_mid_restore_changes_nothing(app, staff, monkeypatch):
    a = apply_file(staff, app, SAMPLE_CSV)
    b = apply_file(staff, app, EXTRA_CSV)
    after = catalogue(app)
    version_before = version(app)

    def boom(db):
        raise RuntimeError("simulated failure after the parts were replaced")
    monkeypatch.setattr(uploads, "_bump_version", boom)
    with app.app_context(), pytest.raises(RuntimeError):
        uploads.restore_before(get_db(), a, seen_version=version_before, user_id=1)
    monkeypatch.undo()

    assert catalogue(app) == after
    assert version(app) == version_before
    assert status(app, a) == "applied" and status(app, b) == "applied"


def test_s4_8_garage_prices_follow_a_restore(app, staff):
    garage = app.test_client()
    login(garage, *SILVER_LOGIN)

    def silver_price():
        return garage.get("/prices?q=FLT-0310").get_data(as_text=True)

    assert "€8.08" in silver_price()  # 9.50 less 15%
    a = apply_file(staff, app, SAMPLE_CSV)  # list price becomes 9.95
    assert "€8.46" in silver_price()
    restore(staff, app, a)
    assert "€8.08" in silver_price()
    assert "€8.46" not in silver_price()


def test_restore_blocker_checks_pruned_before_empty():
    row = {"id": 7, "status": "applied", "snapshot_pruned": 1, "has_snapshot": 0}
    assert "removed to save space" in uploads.restore_blocker(row)
    row = {"id": 1, "status": "applied", "snapshot_pruned": 0, "has_snapshot": 0}
    assert "would leave the catalogue empty" in uploads.restore_blocker(row)
    row = {"id": 2, "status": "applied", "snapshot_pruned": 0, "has_snapshot": 1}
    assert uploads.restore_blocker(row) is None
    row = {"id": 3, "status": "rolled_back", "snapshot_pruned": 1, "has_snapshot": 0}
    assert "is not live" in uploads.restore_blocker(row)


def test_dashboard_links_to_the_restore_page(app, staff):
    a = apply_file(staff, app, SAMPLE_CSV)
    html = staff.get("/staff").get_data(as_text=True)
    assert f'href="/staff/uploads/{a}/restore"' in html
    assert "Undo this upload" in html
    assert 'action="/staff/uploads/' not in html.split("Undo the last upload")[1].split("</section>")[0]


def test_garage_cannot_reach_restore(app):
    c = app.test_client()
    login(c, *GOLD_LOGIN)
    assert c.get("/staff/uploads/1/restore").status_code == 403


def test_lc1_restore_page_header_says_uploaded_by_unless_the_upload_is_applied(app, staff):
    a = apply_file(staff, app, SAMPLE_CSV)
    assert ", applied by " in restore_page(staff, a)
    restore(staff, app, a)
    html = restore_page(staff, a)  # now rolled back
    assert "applied by" not in html
    assert "uploaded by Ballykeel Counter" in html
    pending = int(re.search(r"/(\d+)$", upload(staff, EXTRA_CSV).headers["Location"]).group(1))
    assert "applied by" not in restore_page(staff, pending)
    assert "uploaded by" in restore_page(staff, pending)
