"""Upload, preview, confirm, discard and undo (U1 to U13 in docs/PLAN.md part 1 section 8)."""
import io
import re
import sqlite3

import pytest

from ballykeel.core.catalogue_diff import build_warnings
from ballykeel.data import uploads
from ballykeel.data.parts import load_catalogue
from ballykeel.db import get_db, transaction
from conftest import SAMPLE, STAFF_LOGIN, csv_bytes, login, upload

SAMPLE_CSV = (SAMPLE / "parts_sample.csv").read_bytes()


@pytest.fixture
def staff(client):
    login(client, *STAFF_LOGIN)
    return client


# ---- small helpers so each test reads as a story ----

def catalogue(app):
    with app.app_context():
        return load_catalogue(get_db())


def version(app):
    with app.app_context():
        return uploads.current_version(get_db())


def status(app, upload_id):
    with app.app_context():
        return uploads.get_upload(get_db(), upload_id)["status"]


def upload_count(app):
    with app.app_context():
        return get_db().execute("SELECT COUNT(*) FROM uploads").fetchone()[0]


def stage(client, content=SAMPLE_CSV, mode="merge"):
    """Upload a file and return the new upload id (from the redirect)."""
    resp = upload(client, content, mode=mode)
    assert resp.status_code == 302, resp.get_data(as_text=True)
    return int(re.search(r"/staff/uploads/(\d+)$", resp.headers["Location"]).group(1))


def confirm(client, app, upload_id, mode="merge", ack=False, seen_version=None, follow=True):
    data = {"mode": mode,
            "seen_version": version(app) if seen_version is None else seen_version}
    if ack:
        data["ack_warnings"] = "1"
    return client.post(f"/staff/uploads/{upload_id}/confirm", data=data, follow_redirects=follow)


def undo(client, app, upload_id, tick=True):
    """Undo through the one real path: open the restore page, then post what it holds.

    When the page has no form (the restore is refused) the current version is posted, which
    is what someone bypassing the hidden form would do."""
    page = client.get(f"/staff/uploads/{upload_id}/restore").get_data(as_text=True)
    m = re.search(r'name="seen_version" value="(\d+)"', page)
    data = {"seen_version": m.group(1) if m else str(version(app))}
    if tick:
        data["confirm_restore"] = "1"
    return client.post(f"/staff/uploads/{upload_id}/restore", data=data, follow_redirects=True)


def text_of(resp):
    return resp.get_data(as_text=True)


def flatten(html):
    """Collapse whitespace between tags so table cells can be matched as one string."""
    return re.sub(r">\s+<", "><", re.sub(r"\s+", " ", html))


def count_in(html, label):
    """Read a summary number such as <dt>New</dt><dd>2</dd> out of the preview page."""
    flat = flatten(html)
    return int(re.search(rf"<dt>{label}</dt><dd>(\d+)</dd>", flat).group(1))


def test_u1_preview_does_not_modify_the_database(app, staff):
    before = catalogue(app)
    version_before = version(app)
    upload_id = stage(staff)
    html = text_of(staff.get(f"/staff/uploads/{upload_id}"))

    assert catalogue(app) == before
    assert version(app) == version_before
    assert status(app, upload_id) == "pending"
    # The skipped lines and their reasons are on the page.
    flat = flatten(html)
    assert '<td class="num">2</td><td class="pn">BRK-1042</td><td>part number BRK-1042 appears on lines 2, 8' in flat
    assert '<td class="num">7</td><td class="pn">EXH-7710</td><td>list price is missing</td>' in flat
    assert '<td class="num">8</td><td class="pn">BRK-1042</td>' in flat


def test_u2_merge_adds_and_changes_but_removes_nothing(app, staff):
    version_before = version(app)
    upload_id = stage(staff, mode="merge")
    resp = confirm(staff, app, upload_id, "merge")
    assert "Catalogue updated: 2 new, 1 changed, 0 removed." in text_of(resp)

    now = catalogue(app)
    assert now["BAT-0075"].list_price_cents == 11200
    assert (now["FLT-0310"].list_price_cents, now["FLT-0310"].stock) == (995, 140)
    assert {"BRK-1042", "BRK-1043", "EXH-7710", "WPR-2400"} <= set(now)  # nothing removed
    assert version(app) == version_before + 1
    assert status(app, upload_id) == "applied"


def test_u3_replace_removes_missing_but_keeps_parts_named_in_skipped_rows(app, staff):
    upload_id = stage(staff, mode="replace")
    confirm(staff, app, upload_id, "replace")
    now = catalogue(app)
    assert "BRK-1043" not in now  # not in the file, not named in a skipped row
    assert "BRK-1042" in now and "EXH-7710" in now  # named in skipped rows, so kept
    assert "BAT-0075" in now and "CLT-5531" in now


def test_u4_mode_can_be_changed_on_the_preview(app, staff):
    upload_id = stage(staff, mode="merge")  # chosen as merge at upload...
    confirm(staff, app, upload_id, "replace")  # ...confirmed as replace
    assert "BRK-1043" not in catalogue(app)
    with app.app_context():
        assert uploads.get_upload(get_db(), upload_id)["mode"] == "replace"


def test_u5_undo_restores_exactly_and_only_once(app, staff):
    before = catalogue(app)
    upload_id = stage(staff, mode="replace")
    confirm(staff, app, upload_id, "replace")
    assert catalogue(app) != before

    resp = undo(staff, app, upload_id)
    assert f"Catalogue restored to how it was before upload {upload_id}." in text_of(resp)
    assert catalogue(app) == before
    assert status(app, upload_id) == "rolled_back"

    # A second restore is refused and changes nothing.
    again = undo(staff, app, upload_id)
    assert "can&#39;t be restored" in text_of(again)
    assert catalogue(app) == before


def test_u5_undo_needs_the_tick_box(app, staff):
    upload_id = stage(staff)
    confirm(staff, app, upload_id)
    after = catalogue(app)
    resp = undo(staff, app, upload_id, tick=False)
    assert "Tick the box" in text_of(resp)
    assert catalogue(app) == after
    assert status(app, upload_id) == "applied"


def test_u5_seed_import_cannot_be_undone(app, staff):
    """Upload 1 starts from an empty catalogue, so its snapshot is empty. Undoing it would
    delete every part, so the app must refuse and hide the Undo button."""
    before = catalogue(app)
    version_before = version(app)
    with app.app_context():
        assert uploads.undoable_upload_id(get_db()) is None

    # No page offers an undo or restore link for it.
    for page in ("/staff", "/staff/uploads", "/staff/uploads/1"):
        html = text_of(staff.get(page))
        assert "Undo this upload" not in html
        assert "Restore to before this" not in html

    # Posting the restore directly (bypassing the missing form) is refused too.
    resp = undo(staff, app, 1)
    assert "would leave the catalogue empty" in text_of(resp)
    assert catalogue(app) == before
    assert status(app, 1) == "applied"
    assert version(app) == version_before


def test_u5_confirm_message_offers_undo_only_when_it_is_possible(app, staff):
    upload_id = stage(staff)
    resp = confirm(staff, app, upload_id)
    assert "You can undo this from the dashboard." in text_of(resp)

    # Negative case: the catalogue was empty before this upload, so Undo is not offered.
    with app.app_context():
        with transaction(get_db()) as db:
            db.execute("DELETE FROM parts")
    upload_id = stage(staff)
    resp = confirm(staff, app, upload_id, ack=True)
    assert "Catalogue updated" in text_of(resp)
    assert "You can undo this from the dashboard." not in text_of(resp)


def test_u6_stale_preview_is_rejected(app, staff):
    a = stage(staff)
    seen_by_a = version(app)  # what preview A showed
    b = stage(staff, csv_bytes([("NEW-1", "Another part", 500, 1)]))
    confirm(staff, app, b)
    after_b = catalogue(app)

    resp = confirm(staff, app, a, seen_version=seen_by_a)
    assert "The catalogue changed since you opened this preview" in text_of(resp)
    assert status(app, a) == "pending"
    assert catalogue(app) == after_b


def test_u6d_change_while_preview_is_built_makes_it_stale(app, staff, monkeypatch):
    """The page reads the version before the diff, so a change in between is caught."""
    a = stage(staff)
    real = uploads.diff_for_upload

    def diff_after_another_change(db, upload_id):
        # Another member of staff changes the catalogue while this page is being built.
        with app.app_context():
            other = get_db()
            uploads._bump_version(other)
        return real(db, upload_id)

    monkeypatch.setattr(uploads, "diff_for_upload", diff_after_another_change)
    page = text_of(staff.get(f"/staff/uploads/{a}"))
    seen = int(re.search(r'name="seen_version" value="(\d+)"', page).group(1))
    monkeypatch.undo()

    resp = confirm(staff, app, a, seen_version=seen)
    assert "The catalogue changed since you opened this preview" in text_of(resp)
    assert status(app, a) == "pending"


def test_u6b_undo_makes_an_open_preview_stale(app, staff):
    b = stage(staff)
    confirm(staff, app, b)
    c = stage(staff, csv_bytes([("NEW-1", "Another part", 500, 1)]))
    seen_by_c = version(app)  # what preview C showed, while B was applied
    undo(staff, app, b)
    assert version(app) == seen_by_c + 1  # the undo moved the version on

    resp = confirm(staff, app, c, seen_version=seen_by_c)
    assert "The catalogue changed since you opened this preview" in text_of(resp)
    assert status(app, c) == "pending"
    assert "NEW-1" not in catalogue(app)


def test_u6c_a_failed_apply_changes_nothing(app, staff, monkeypatch):
    before = catalogue(app)
    version_before = version(app)
    upload_id = stage(staff, mode="replace")

    def boom(db):
        raise RuntimeError("simulated failure after the parts were changed")
    # _bump_version runs after the snapshot, upserts and deletes, so the work is half done.
    monkeypatch.setattr(uploads, "_bump_version", boom)
    with app.app_context(), pytest.raises(RuntimeError):
        uploads.apply_upload(get_db(), upload_id, mode="replace",
                             seen_version=version_before, user_id=1)
    monkeypatch.undo()

    assert catalogue(app) == before  # no new parts, no removals
    assert version(app) == version_before
    assert status(app, upload_id) == "pending"
    with app.app_context():
        snapshots = get_db().execute(
            "SELECT COUNT(*) FROM part_snapshots WHERE upload_id = ?", (upload_id,)).fetchone()[0]
    assert snapshots == 0


def test_u7_double_submit_applies_once(app, staff):
    upload_id = stage(staff)
    seen = version(app)
    confirm(staff, app, upload_id, seen_version=seen)
    after_first = catalogue(app)
    version_after_first = version(app)

    resp = confirm(staff, app, upload_id, seen_version=seen)
    assert "already applied" in text_of(resp)
    assert catalogue(app) == after_first
    assert version(app) == version_after_first

    # The real guard sits inside apply_upload, so it also holds if the route check is bypassed.
    with app.app_context(), pytest.raises(uploads.UploadNotPending):
        uploads.apply_upload(get_db(), upload_id, mode="merge",
                             seen_version=version_after_first, user_id=1)


def test_u7b_begin_immediate_blocks_a_second_writer(app):
    """Under a plain BEGIN, two staff confirming at once could both read status 'pending'.
    BEGIN IMMEDIATE takes the write lock at BEGIN, so the second writer waits (here,
    with timeout=0, it fails at once)."""
    a = sqlite3.connect(app.config["DATABASE"], isolation_level=None, timeout=0)
    b = sqlite3.connect(app.config["DATABASE"], isolation_level=None, timeout=0)
    try:
        with transaction(a):
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                with transaction(b):
                    pass
        # The first transaction has finished, so the lock is free again.
        with transaction(b):
            pass
    finally:
        a.close()
        b.close()


def test_u8_warnings_need_the_tick_box(app, staff):
    before = catalogue(app)
    upload_id = stage(staff, (SAMPLE / "parts_suspicious_update.csv").read_bytes(), mode="replace")
    html = text_of(staff.get(f"/staff/uploads/{upload_id}"))
    assert "change price by more than 50%" in html
    assert "I've read the warnings" in html

    resp = confirm(staff, app, upload_id, "replace", ack=False)
    assert "tick the box" in text_of(resp)
    assert status(app, upload_id) == "pending"
    assert catalogue(app) == before

    confirm(staff, app, upload_id, "replace", ack=True)
    assert status(app, upload_id) == "applied"
    assert catalogue(app) != before


def test_u9_exact_counts_for_the_sample_file(app, staff):
    # Hand-worked from the conftest catalogue against parts_sample.csv.
    # Catalogue: BRK-1042 4850/22, BRK-1043 3990/14, FLT-0310 950/120, WPR-2400 1420/0,
    #            EXH-7710 680/15.
    # File rows: 7 data rows. Valid: FLT-0310 995/140, BAT-0075 11200/6, WPR-2400 1420/0,
    #            CLT-5531 26500/3. Skipped (3): line 2 and line 8 (BRK-1042 conflicting
    #            duplicate) and line 7 (EXH-7710 has no price).
    # New:       BAT-0075, CLT-5531                       = 2
    # Changed:   FLT-0310 (price and stock)               = 1
    # Unchanged: WPR-2400 (same price, stock 0)           = 1
    # Not in file: BRK-1043 only. BRK-1042 and EXH-7710 are kept because skipped rows name
    #            them.                                    = 1 (Replace would remove 1)
    # Merge result: 2 added, 1 changed, 0 removed. Replace result: 2, 1, 1.
    upload_id = stage(staff)
    html = text_of(staff.get(f"/staff/uploads/{upload_id}"))
    assert count_in(html, "Rows in file") == 7
    assert count_in(html, "Valid") == 4
    assert count_in(html, "Skipped") == 3
    assert count_in(html, "Blank rows ignored") == 0
    assert count_in(html, "New") == 2
    assert count_in(html, "Changed") == 1
    assert count_in(html, "Unchanged") == 1
    assert count_in(html, "Not in file") == 1
    assert "1 part not in this file will be removed." in html  # Replace outcome
    assert "Parts not in this file (1) stay as they are." in html  # Merge outcome
    assert "2 parts named in skipped rows are kept unchanged in both modes." in html
    # 1 of 5 parts removed is not over 20%, so no warnings: the tick box is not on the page.
    assert 'name="ack_warnings"' not in html

    with app.app_context():
        db = get_db()
        diff = uploads.diff_for_upload(db, upload_id)
        staged = uploads.get_upload(db, upload_id)
        for mode in ("merge", "replace"):
            assert build_warnings(diff, mode, len(catalogue(app)), staged["data_rows"],
                                  staged["skipped_rows"]) == []
    assert [p.part_number for p in diff.not_in_file] == ["BRK-1043"]
    assert [p.part_number for p in diff.kept_because_skipped] == ["BRK-1042", "EXH-7710"]

    confirm(staff, app, upload_id, "replace")
    with app.app_context():
        row = uploads.get_upload(get_db(), upload_id)
    assert (row["added_count"], row["changed_count"], row["removed_count"]) == (2, 1, 1)


def test_u10_file_level_errors_create_no_upload(app, staff):
    before = catalogue(app)
    uploads_before = upload_count(app)
    wrong = (SAMPLE / "parts_wrong_file.csv").read_bytes()

    cases = [
        ("no file", lambda: staff.post("/staff/upload", data={"mode": "merge"}),
         "Choose a CSV file"),
        ("xlsx extension", lambda: upload(staff, SAMPLE_CSV, filename="parts.xlsx"),
         "must be a .csv file"),
        ("wrong headers", lambda: upload(staff, wrong), "Missing column(s)"),
        ("empty file", lambda: upload(staff, b""), "The file is empty."),
        ("missing mode", lambda: upload(staff, SAMPLE_CSV, mode=None), "Choose Replace or Merge"),
    ]
    for name, send, message in cases:
        resp = send()
        assert resp.status_code == 400, name
        assert message in text_of(resp), name
    assert upload_count(app) == uploads_before
    assert catalogue(app) == before


def test_u11_oversized_upload_gets_413(make_app):
    app = make_app(MAX_CONTENT_LENGTH=1024)
    client = app.test_client()
    login(client, *STAFF_LOGIN)
    resp = upload(client, b"x" * 2048)
    assert resp.status_code == 413
    assert "File too large (max 2 MB)." in text_of(resp)


def test_u12_discard_then_confirm_is_refused(app, staff):
    before = catalogue(app)
    upload_id = stage(staff)
    staff.post(f"/staff/uploads/{upload_id}/discard")
    assert status(app, upload_id) == "discarded"

    resp = confirm(staff, app, upload_id)
    assert "already applied or discarded" in text_of(resp)
    assert status(app, upload_id) == "discarded"
    assert catalogue(app) == before


def test_u13_history_lists_uploads_with_uploader_and_counts(app, staff):
    upload_id = stage(staff)
    confirm(staff, app, upload_id)
    html = text_of(staff.get("/staff/uploads"))
    flat = flatten(html)
    assert "Ballykeel Counter" in html
    assert "base.csv" in html and "parts.csv" in html
    # valid 4, skipped 3, then added 2, changed 1, removed 0 (merge).
    cells = ["4", "3", "2", "1", "0"]
    assert "".join(f'<td class="num">{c}</td>' for c in cells) in flat
    assert "Restore to before this" in html  # applied uploads with a saved copy offer a restore


def test_preview_tables_are_capped_at_200_rows(app, staff):
    many = csv_bytes([(f"BULK-{i:04d}", "Bulk part", 100 + i, 1) for i in range(205)])
    upload_id = stage(staff, many)
    html = text_of(staff.get(f"/staff/uploads/{upload_id}"))
    assert count_in(html, "New") == 205
    assert "and 5 more" in html
    assert html.count("BULK-") == 200


def test_unknown_upload_is_404(staff):
    assert staff.get("/staff/uploads/9999").status_code == 404
    assert staff.post("/staff/uploads/9999/discard").status_code == 404


# ---- two confirm forms, one per mode (TF1 to TF3) ----

def form_block(html, mode):
    return re.search(rf'<form id="confirm-{mode}".*?</form>', html, re.S).group(0)


def test_tf1_only_the_form_whose_mode_has_warnings_asks_for_the_tick(app, staff):
    # A 1-row file: Replace would remove all 5 parts (a warning), Merge removes none.
    upload_id = stage(staff, csv_bytes([("NEW-1", "Another part", 500, 1)]), mode="merge")
    html = text_of(staff.get(f"/staff/uploads/{upload_id}"))
    merge, replace = form_block(html, "merge"), form_block(html, "replace")
    assert 'name="ack_warnings"' not in merge
    assert re.search(r'<input type="checkbox" id="ack-replace" name="ack_warnings" value="1" required>', replace)
    assert "If you choose Replace:" in html  # the top panel still lists it, with no box of its own
    assert html.count('name="ack_warnings"') == 1

    # The merge form needs no tick: it applies at once (the old single form showed an unticked box).
    before = catalogue(app)
    resp = confirm(staff, app, upload_id, "merge", ack=False)
    assert "Catalogue updated: 1 new, 0 changed, 0 removed." in text_of(resp)
    assert len(catalogue(app)) == len(before) + 1


def test_tf1b_server_still_checks_the_tick_for_replace(app, staff):
    upload_id = stage(staff, csv_bytes([("NEW-1", "Another part", 500, 1)]), mode="merge")
    before = catalogue(app)
    resp = confirm(staff, app, upload_id, "replace", ack=False)
    assert "tick the box" in text_of(resp)
    assert status(app, upload_id) == "pending"
    assert catalogue(app) == before


def test_tf2_the_mode_chosen_at_upload_comes_first_and_is_highlighted(app, staff):
    for mode, other in (("replace", "merge"), ("merge", "replace")):
        html = text_of(staff.get(f"/staff/uploads/{stage(staff, mode=mode)}"))
        assert html.index(f'id="confirm-{mode}"') < html.index(f'id="confirm-{other}"')
        assert "confirm-chosen" in form_block(html, mode)
        assert "confirm-chosen" not in form_block(html, other)
        assert "(chosen at upload)" in form_block(html, mode)
        assert "?mode=" not in html


def test_tf3_each_form_carries_its_mode_the_version_and_a_csrf_token(make_app):
    app = make_app(WTF_CSRF_ENABLED=True)
    client = app.test_client()
    token = re.search(r'name="csrf_token" value="([^"]+)"', text_of(client.get("/login"))).group(1)
    client.post("/login", data={"email": STAFF_LOGIN[0], "password": STAFF_LOGIN[1], "csrf_token": token})
    page = text_of(client.get("/staff/upload"))
    token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    resp = client.post("/staff/upload", data={"file": (io.BytesIO(SAMPLE_CSV), "p.csv"),
                                              "mode": "merge", "csrf_token": token},
                       content_type="multipart/form-data")
    html = text_of(client.get(resp.headers["Location"]))
    seen = version(app)
    for mode in ("merge", "replace"):
        block = form_block(html, mode)
        assert f'name="mode" value="{mode}"' in block
        assert f'name="seen_version" value="{seen}"' in block
        assert 'name="csrf_token" value="' in block


def test_vc3_top_panel_explains_the_tick_box(app, staff):
    upload_id = stage(staff, csv_bytes([("NEW-1", "Another part", 500, 1)]), mode="merge")
    html = text_of(staff.get(f"/staff/uploads/{upload_id}"))
    assert "You tick a box next to the button you choose" in html


# ---- coverage gaps (batch D): pages, states and guards ----

def db_dump(app):
    with app.app_context():
        return "\n".join(get_db().iterdump())


def bulk(app, n=205, first=0):
    """Put n extra parts into the catalogue directly (BULK-0000 and up)."""
    from conftest import insert_part
    with app.app_context():
        for i in range(first, first + n):
            insert_part(get_db(), f"BULK-{i:04d}", f"Bulk part {i}", 1000 + i, 5)


def test_staff_upload_page_shows_the_form(staff):
    resp = staff.get("/staff/upload")
    assert resp.status_code == 200
    html = text_of(resp)
    assert 'type="file"' in html and 'name="mode"' in html and "csrf_token" in html


def test_discarding_an_applied_upload_is_refused_with_a_message(app, staff):
    upload_id = stage(staff)
    confirm(staff, app, upload_id)
    before = db_dump(app)
    resp = staff.post(f"/staff/uploads/{upload_id}/discard", follow_redirects=True)
    assert "already applied or discarded" in text_of(resp)
    assert resp.request.path == f"/staff/uploads/{upload_id}"
    assert db_dump(app) == before


@pytest.mark.parametrize("data", [
    {"mode": "platinum", "seen_version": "1"},
    {"mode": "", "seen_version": "1"},
    {"seen_version": "1"},
    {"mode": "merge", "seen_version": "abc"},
    {"mode": "merge"},
])
def test_confirm_with_unreadable_fields_is_a_400_and_changes_nothing(app, staff, data):
    upload_id = stage(staff)
    before = db_dump(app)
    resp = staff.post(f"/staff/uploads/{upload_id}/confirm", data=data)
    assert resp.status_code == 400
    assert "Request not understood" in text_of(resp)
    assert db_dump(app) == before


def test_confirm_when_apply_finds_the_upload_no_longer_pending(app, staff, monkeypatch):
    """The pre-check passed but another request got in first: a message, and nothing changes."""
    from ballykeel.web import staff as staff_web

    def lost_the_race(*args, **kwargs):
        raise uploads.UploadNotPending("This upload was already applied or discarded.")
    monkeypatch.setattr(staff_web.uploads, "apply_upload", lost_the_race)
    upload_id = stage(staff)
    before = db_dump(app)
    resp = confirm(staff, app, upload_id)
    assert "This upload was already applied or discarded." in text_of(resp)
    assert db_dump(app) == before


def test_restore_post_with_an_unreadable_version_is_a_400(app, staff):
    upload_id = stage(staff)
    confirm(staff, app, upload_id)
    before = db_dump(app)
    resp = staff.post(f"/staff/uploads/{upload_id}/restore", data={"seen_version": "abc", "confirm_restore": "1"})
    assert resp.status_code == 400
    assert db_dump(app) == before


def test_fresh_database_pages_say_nothing_has_happened_yet(app, staff):
    with app.app_context():
        db = get_db()
        db.execute("DELETE FROM part_snapshots")
        db.execute("DELETE FROM upload_rows")
        db.execute("DELETE FROM uploads")
        assert uploads.last_catalogue_change(db) is None
    assert "No upload has changed the catalogue yet." in text_of(staff.get("/staff"))
    assert "No uploads yet." in text_of(staff.get("/staff/uploads"))
    assert "No level changes yet." in text_of(staff.get("/staff/garages"))
    garage = staff.application.test_client()
    login(garage, "murphys@garage.test", "Bronze-Demo-2026!")
    assert "Prices and stock as of" not in text_of(garage.get("/prices"))


def test_unchanged_file_shows_every_empty_table_message(app, staff):
    from conftest import TEST_PARTS
    upload_id = stage(staff, csv_bytes(TEST_PARTS))
    html = text_of(staff.get(f"/staff/uploads/{upload_id}"))
    for sentence in ("No new parts.", "No changed parts.", "Replace would not remove any parts.",
                     "No rows were skipped."):
        assert sentence in html


def test_tables_say_and_n_more_past_the_display_limit(app, staff):
    bulk(app, 205)
    # Changed: every bulk part gets a new price.
    changed = csv_bytes([(f"BULK-{i:04d}", f"Bulk part {i}", 2000 + i, 5) for i in range(205)])
    html = text_of(staff.get(f"/staff/uploads/{stage(staff, changed)}"))
    assert count_in(html, "Changed") == 205
    assert "and 5 more" in html
    # Skipped and removed: one good row plus 205 bad ones. Replace would remove the 210 other parts.
    lines = ["part_number,description,list_price,stock", "NEW-1,A good part,5.00,1"]
    lines += [f"BAD-{i:04d},A bad row,not a price,1" for i in range(205)]
    html = text_of(staff.get(f"/staff/uploads/{stage(staff, chr(10).join(lines).encode())}"))
    assert count_in(html, "Skipped") == 205
    assert "and 5 more" in html  # skipped table
    assert count_in(html, "Not in file") == 210
    assert "and 10 more" in html  # removed table


def test_replace_outcome_wording_is_plural_or_singular(app, staff):
    from conftest import TEST_PARTS
    plural = text_of(staff.get(f"/staff/uploads/{stage(staff, csv_bytes(TEST_PARTS[:1]), 'replace')}"))
    assert "4 parts not in this file will be removed." in plural
    assert "Parts not in this file (4) stay as they are." in plural
    singular = text_of(staff.get(f"/staff/uploads/{stage(staff, csv_bytes(TEST_PARTS[:4]), 'replace')}"))
    assert "1 part not in this file will be removed." in singular
    assert "1 parts" not in singular


def test_changed_rows_show_old_and_new_and_flag_big_price_moves(app, staff):
    content = csv_bytes([
        ("BRK-1042", "Front brake pads Ford Focus 2015-2018", 9999, 22),    # price up by more than 50%
        ("BRK-1043", "Rear brake pads Ford Focus 2015-2018", 4000, 14),     # price up by 1%
        ("FLT-0310", "Oil filter VW 1.6 TDI diesel", 950, 100),             # description and stock
    ])
    flat = flatten(text_of(staff.get(f"/staff/uploads/{stage(staff, content)}")))
    assert '<span class="old">€48.50</span><span class="new big-change">€99.99</span>' in flat
    assert '<span class="old">€39.90</span><span class="new">€40.00</span>' in flat
    assert ('<span class="old">Oil filter VW 1.6 TDI</span><span class="new">Oil filter VW 1.6 TDI diesel</span>'
            in flat)
    assert '<span class="old">120</span><span class="new">100</span>' in flat


def test_result_block_for_applied_rolled_back_and_discarded_uploads(app, staff):
    applied = stage(staff)
    confirm(staff, app, applied)
    discarded = stage(staff, csv_bytes([("NEW-1", "Another part", 500, 1)]))
    staff.post(f"/staff/uploads/{discarded}/discard")
    html = text_of(staff.get(f"/staff/uploads/{applied}"))
    assert "Applied by Ballykeel Counter" in html and "Rolled back by" not in html
    assert "Restore to before this upload" in html
    assert "Discarded by Ballykeel Counter" in text_of(staff.get(f"/staff/uploads/{discarded}"))

    undo(staff, app, applied)
    html = text_of(staff.get(f"/staff/uploads/{applied}"))
    assert "Rolled back by Ballykeel Counter" in html
    assert "Restore to before this upload" not in html
    assert "Rolled back" in html  # the status cell


def test_applied_upload_that_cannot_be_restored_shows_the_reason(app, staff):
    html = text_of(staff.get("/staff/uploads/1"))  # the seed import: the catalogue was empty before it
    assert "would leave the catalogue empty" in html
    assert "Restore to before this upload" not in html


def test_dashboard_panels(app, staff):
    html = text_of(staff.get("/staff"))
    assert "Last change: upload 1 (base.csv) applied by Ballykeel Counter on" in html
    assert "Uploads waiting for a decision" not in html
    assert "Undo the last upload" not in html  # the seed import can't be restored

    pending = stage(staff)
    applied = stage(staff, csv_bytes([("NEW-1", "Another part", 500, 1)]))
    confirm(staff, app, applied)
    html = text_of(staff.get("/staff"))
    assert "Uploads waiting for a decision" in html
    assert f"Upload {pending}: parts.csv" in html
    assert "Undo the last upload" in html and "Undo this upload" in html
    assert "6 parts in the catalogue." in html

    undo(staff, app, applied)
    assert f"Last change: upload {applied} (parts.csv) rolled back by Ballykeel Counter" in text_of(staff.get("/staff"))


def test_history_offers_review_restore_and_cant_restore(app, staff):
    pending = stage(staff)
    html = text_of(staff.get("/staff/uploads"))
    assert f'<a href="/staff/uploads/{pending}">Review</a>' in html
    assert '<a href="/staff/uploads/1">Can\'t restore</a>' in html
    assert "Restore to before this" not in html


def test_garage_page_footer_and_stock_class(app, client):
    login(client, "murphys@garage.test", "Bronze-Demo-2026!")
    html = text_of(client.get("/prices?q=WPR-2400"))
    assert "Prices and stock as of" in html
    assert "Out of stock" in html and 'class="result-stock stock-out"' in html
    in_stock = text_of(client.get("/prices?q=BRK-1042"))
    assert "22 in stock" in in_stock and 'class="result-stock stock-in"' in in_stock


def test_nav_marks_the_current_page_and_the_role_badge(app, staff):
    pages = {"/staff": "Dashboard", "/staff/upload": "Upload", "/staff/uploads": "History",
             "/staff/garages": "Garages", "/staff/garages/1": "Garages", "/staff/parts": "Parts",
             "/staff/rates": "Rates"}
    for path, label in pages.items():
        html = text_of(staff.get(path))
        assert f'aria-current="page">{label}</a>' in html, path
        assert html.count('aria-current="page"') == 1, path
        assert '<span class="badge badge-staff">Staff</span>' in html
    garage = app.test_client()
    login(garage, "obrien@garage.test", "Silver-Demo-2026!")
    html = text_of(garage.get("/prices"))
    assert '<span class="badge badge-silver">Silver</span>' in html
    assert 'class="staff-nav"' not in html


def test_upload_functions_refuse_an_unknown_mode(app):
    from ballykeel.core.csv_import import parse_parts_csv
    with app.app_context():
        db = get_db()
        parsed = parse_parts_csv(csv_bytes([("NEW-1", "Another part", 500, 1)]))
        with pytest.raises(ValueError, match="Unknown mode"):
            uploads.create_pending_upload(db, user_id=1, filename="x.csv", mode="platinum", parsed=parsed)
        pending = uploads.create_pending_upload(db, user_id=1, filename="x.csv", mode="merge", parsed=parsed)
        with pytest.raises(ValueError, match="Unknown mode"):
            uploads.apply_upload(db, pending, mode="platinum", seen_version=uploads.current_version(db), user_id=1)
        assert uploads.get_upload(db, pending)["status"] == "pending"


def test_restore_helpers_handle_unknown_and_never_applied_uploads(app, staff):
    pending = stage(staff)
    with app.app_context():
        db = get_db()
        assert uploads.uploads_rolled_back_by(db, 9999) == []
        assert uploads.uploads_rolled_back_by(db, pending) == []  # never applied: no version_after
        before = catalogue(app)
        with pytest.raises(uploads.CannotRestore, match="does not exist"):
            uploads.restore_before(db, 9999, seen_version=uploads.current_version(db), user_id=1)
    assert catalogue(app) == before


def test_last_change_line_says_rolled_back(app, staff):
    upload_id = stage(staff)
    confirm(staff, app, upload_id)
    undo(staff, app, upload_id)
    html = text_of(staff.get("/staff"))
    assert f"Last change: upload {upload_id} (parts.csv) rolled back by Ballykeel Counter" in html
    assert "undone by" not in html


def test_a_rolled_back_uploads_snapshot_is_pruned_by_the_next_apply(app, staff):
    first = stage(staff)
    confirm(staff, app, first)
    undo(staff, app, first)
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM part_snapshots WHERE upload_id = ?", (first,)).fetchone()[0] > 0
    second = stage(staff, csv_bytes([("NEW-1", "Another part", 500, 1)]))
    confirm(staff, app, second)
    with app.app_context():
        db = get_db()
        row = db.execute("SELECT status, snapshot_pruned FROM uploads WHERE id = ?", (first,)).fetchone()
        assert (row["status"], row["snapshot_pruned"]) == ("rolled_back", 1)
        assert db.execute("SELECT COUNT(*) FROM part_snapshots WHERE upload_id = ?", (first,)).fetchone()[0] == 0


def test_ld1_text_stat_cards_use_the_smaller_text_class(app, staff):
    upload_id = stage(staff)
    confirm(staff, app, upload_id)
    undo(staff, app, upload_id)
    flat = flatten(text_of(staff.get(f"/staff/uploads/{upload_id}")))
    assert '<dt>Status</dt><dd class="counts-text">Rolled back</dd>' in flat
    assert '<dt>Mode</dt><dd class="counts-text">Merge</dd>' in flat
    assert '<dt>Valid</dt><dd>' in flat  # numbers keep the large size
    from pathlib import Path
    css = (Path(__file__).parents[1] / "ballykeel" / "static" / "css" / "style.css").read_text(encoding="utf-8")
    assert re.search(r"\.counts dd\.counts-text\s*\{[^}]*font-size:\s*1\.1rem", css)
