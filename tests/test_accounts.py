"""Staff garage accounts screen: create, edit, disable, unlock, reset (C, E, D, U, RS in docs/PLAN.md part 2)."""
import re
import sqlite3

import pytest

from ballykeel.core.accounts import TEMP_PASSWORD_ALPHABET, TEMP_PASSWORD_LENGTH
from ballykeel.db import get_db
from conftest import BRONZE_LOGIN, SILVER_LOGIN, STAFF_LOGIN, login

MURPHYS = 1  # garage id, Bronze, login murphys@garage.test
OBRIEN = 2

NEW = {"account_code": "BK-1004", "name": "Kerry Kars", "town": "Tralee", "price_level": "gold",
       "email": "kerry@garage.test"}


@pytest.fixture
def staff(client):
    login(client, *STAFF_LOGIN)
    return client


def q(app, sql, *args):
    with app.app_context():
        return get_db().execute(sql, args).fetchall()


def temp_password(resp):
    m = re.search(r"<code>([^<]+)</code>", resp.get_data(as_text=True))
    assert m, "no temporary password on the page"
    return m.group(1)


def create(staff, **over):
    return staff.post("/staff/garages/new", data={**NEW, **over})


def events(app):
    return q(app, "SELECT * FROM account_events ORDER BY id")


def counts(app):
    return (q(app, "SELECT COUNT(*) FROM garages")[0][0], q(app, "SELECT COUNT(*) FROM users")[0][0])


# ---------- create ----------

def test_c1_create_garage_shows_temp_password_once(app, staff):
    resp = create(staff)
    assert resp.status_code == 200
    pw = temp_password(resp)
    assert len(pw) == TEMP_PASSWORD_LENGTH and set(pw) <= set(TEMP_PASSWORD_ALPHABET)
    text = resp.get_data(as_text=True)
    assert "Temporary password for kerry@garage.test" in text
    assert "It is shown only once." in text
    page = staff.get("/staff/garages").get_data(as_text=True)
    assert "kerry@garage.test" in page and "Kerry Kars" in page
    assert re.search(r"Active\s*<span class=\"hint\">Must change password</span>", page)
    assert pw not in page
    ev = events(app)
    assert len(ev) == 1 and ev[0]["action"] == "created"
    assert q(app, "SELECT price_level FROM garages WHERE account_code = 'BK-1004'")[0][0] == "gold"


def test_c2_duplicate_code_or_email_is_refused(app, staff):
    before = counts(app)
    r1 = create(staff, account_code="bk-1001", email="fresh@garage.test")
    assert r1.status_code == 400 and "Account code BK-1001 is already used." in r1.get_data(as_text=True)
    r2 = create(staff, email="OBRIEN@garage.test")
    assert r2.status_code == 400
    assert "Email obrien@garage.test is already used by another login." in r2.get_data(as_text=True)
    assert counts(app) == before and events(app) == []


@pytest.mark.parametrize("field,value,message", [
    ("account_code", "B", "Account code must be 2 to 20 letters, digits or hyphens, e.g. BK-1004."),
    ("account_code", "BK 1004", "Account code must be 2 to 20 letters, digits or hyphens, e.g. BK-1004."),
    ("account_code", "-BK1004", "Account code must be 2 to 20 letters, digits or hyphens, e.g. BK-1004."),
    ("account_code", "A" * 21, "Account code must be 2 to 20 letters, digits or hyphens, e.g. BK-1004."),
    ("name", "  ", "Enter the garage name."),
    ("name", "N" * 101, "Garage name must be 100 characters or fewer."),
    ("town", "T" * 61, "Town must be 60 characters or fewer."),
    ("price_level", "platinum", "Choose Bronze, Silver or Gold."),
    ("email", "not-an-email", "Enter a valid email address."),
    ("email", "a@b", "Enter a valid email address."),
    ("email", "a" * 250 + "@b.ie", "Enter a valid email address."),
])
def test_c3_each_invalid_field_message(app, staff, field, value, message):
    before = counts(app)
    resp = create(staff, **{field: value})
    assert resp.status_code == 400
    assert message in resp.get_data(as_text=True)
    assert counts(app) == before


def test_c4_name_is_escaped(app, staff):
    create(staff, name="<b>Bold</b> Motors")
    page = staff.get("/staff/garages").get_data(as_text=True)
    assert "&lt;b&gt;Bold&lt;/b&gt; Motors" in page
    assert "<b>Bold</b>" not in page


def test_c5_second_login_for_a_garage_is_refused_by_the_database(app):
    with app.app_context():
        with pytest.raises(sqlite3.IntegrityError):
            get_db().execute(
                "INSERT INTO users (email, password_hash, role, display_name, garage_id) "
                "VALUES ('second@garage.test', 'x', 'garage', 'Second', ?)", (MURPHYS,))


# ---------- edit ----------

def test_e1_edit_details(app, staff):
    resp = staff.post(f"/staff/garages/{MURPHYS}/details",
                      data={"name": "Murphy Autos", "town": "Cork", "email": "NEW@garage.test"},
                      follow_redirects=True)
    assert "Details saved for Murphy Autos." in resp.get_data(as_text=True)
    ev = events(app)
    assert [e["action"] for e in ev] == ["details_changed"]
    assert "email murphys@garage.test -> new@garage.test" in ev[0]["details"]
    other = app.test_client()
    assert login(other, *BRONZE_LOGIN).status_code == 401
    assert login(other, "new@garage.test", BRONZE_LOGIN[1]).status_code == 302
    assert '<span class="user-name">Murphy Autos</span>' in other.get("/prices").get_data(as_text=True)
    assert q(app, "SELECT display_name FROM users WHERE garage_id = ?", MURPHYS)[0][0] == "Murphy Autos"


def test_e1_no_change_writes_nothing(app, staff):
    resp = staff.post(f"/staff/garages/{MURPHYS}/details",
                      data={"name": "Murphy's Garage", "town": "Mallow", "email": "murphys@garage.test"},
                      follow_redirects=True)
    assert "No change" in resp.get_data(as_text=True)
    assert events(app) == []


def test_e2_duplicate_email_refused(app, staff):
    resp = staff.post(f"/staff/garages/{MURPHYS}/details",
                      data={"name": "Murphy's Garage", "town": "Mallow", "email": "obrien@garage.test"})
    assert resp.status_code == 400
    assert "already used by another login" in resp.get_data(as_text=True)
    assert q(app, "SELECT email FROM users WHERE garage_id = ?", MURPHYS)[0][0] == "murphys@garage.test"


@pytest.mark.parametrize("method,suffix", [
    ("GET", ""), ("POST", "/details"), ("POST", "/disable"), ("POST", "/enable"),
    ("POST", "/unlock"), ("POST", "/reset-password"),
])
def test_e3_unknown_id_is_404(staff, method, suffix):
    resp = staff.open(f"/staff/garages/999{suffix}", method=method,
                      data={"name": "x", "email": "x@y.ie", "confirm_reset": "1"})
    assert resp.status_code == 404


def test_manage_page_shows_status_and_controls(staff):
    text = staff.get(f"/staff/garages/{MURPHYS}").get_data(as_text=True)
    assert "Murphy&#39;s Garage" in text and "Turn login off" in text
    assert 'name="confirm_reset"' in text and "required" in text
    assert "Unlock" not in text  # nothing to unlock


# ---------- disable and enable ----------

def test_d1_disabled_login_fails_with_the_generic_message(app, staff):
    staff.post(f"/staff/garages/{MURPHYS}/disable")
    resp = login(app.test_client(), *BRONZE_LOGIN)
    assert resp.status_code == 401
    assert b"Email or password is incorrect." in resp.data


def test_d2_live_session_ends_on_next_request(app, staff):
    garage = app.test_client()
    login(garage, *BRONZE_LOGIN)
    assert garage.get("/prices").status_code == 200
    resp = staff.post(f"/staff/garages/{MURPHYS}/disable", follow_redirects=True)
    flash = "Login turned off for Murphy&#39;s Garage. They are logged out on their next click."
    assert flash in resp.get_data(as_text=True)
    nxt = garage.get("/prices")
    assert nxt.status_code == 302 and nxt.headers["Location"].endswith("/login")


def test_d3_enable_lets_the_garage_in_again(app, staff):
    staff.post(f"/staff/garages/{MURPHYS}/disable")
    resp = staff.post(f"/staff/garages/{MURPHYS}/enable", follow_redirects=True)
    assert "Login turned on for" in resp.get_data(as_text=True)
    assert login(app.test_client(), *BRONZE_LOGIN).status_code == 302
    assert [e["action"] for e in events(app)] == ["disabled", "enabled"]


def test_disable_page_shows_disabled_status(staff):
    staff.post(f"/staff/garages/{MURPHYS}/disable")
    assert "Disabled" in staff.get("/staff/garages").get_data(as_text=True)


# ---------- unlock ----------

def lock(client, email=SILVER_LOGIN[0]):
    for _ in range(5):
        login(client, email, "wrong-password")


def test_u1_staff_unlock_lets_the_garage_in_at_once(app, staff):
    garage = app.test_client()
    lock(garage)
    assert login(garage, *SILVER_LOGIN).status_code == 401
    page = staff.get("/staff/garages").get_data(as_text=True)
    assert "Locked until" in page
    assert "Unlock" in staff.get(f"/staff/garages/{OBRIEN}").get_data(as_text=True)
    resp = staff.post(f"/staff/garages/{OBRIEN}/unlock", follow_redirects=True)
    assert "can log in again." in resp.get_data(as_text=True)
    assert login(garage, *SILVER_LOGIN).status_code == 302
    assert [e["action"] for e in events(app)] == ["unlocked"]


def test_unlock_when_not_locked(app, staff):
    resp = staff.post(f"/staff/garages/{OBRIEN}/unlock", follow_redirects=True)
    assert "This account was not locked." in resp.get_data(as_text=True)
    assert events(app) == []


# ---------- reset ----------

def reset(staff, garage_id=OBRIEN, tick=True):
    return staff.post(f"/staff/garages/{garage_id}/reset-password",
                      data={"confirm_reset": "1"} if tick else {})


def test_rs1_reset_then_gate_then_change(app, staff):
    resp = reset(staff)
    assert resp.status_code == 200
    pw = temp_password(resp)
    garage = app.test_client()
    assert login(garage, *SILVER_LOGIN).status_code == 401
    assert login(garage, SILVER_LOGIN[0], pw).status_code == 302
    for path in ("/prices", "/", "/staff/garages", "/nonexistent"):
        r = garage.get(path)
        assert r.status_code == 302 and r.headers["Location"].endswith("/account/password"), path
    assert garage.get("/account/password").status_code == 200
    page = garage.get("/account/password").get_data(as_text=True)
    assert "You must choose a new password before you continue." in page
    with garage.get("/static/css/style.css") as static_response:  # closing it releases the file
        assert static_response.status_code == 200
    out = garage.post("/logout")
    assert out.status_code == 302 and out.headers["Location"].endswith("/login")

    login(garage, SILVER_LOGIN[0], pw)
    done = garage.post("/account/password", data={
        "current_password": pw, "new_password": "A brand new phrase 42", "confirm_password": "A brand new phrase 42"})
    assert done.status_code == 302
    assert garage.get("/prices").status_code == 200
    assert q(app, "SELECT must_change_password FROM users WHERE garage_id = ?", OBRIEN)[0][0] == 0


def test_rs2_reset_ends_the_garages_existing_session(app, staff):
    garage = app.test_client()
    login(garage, *SILVER_LOGIN)
    assert garage.get("/prices").status_code == 200
    reset(staff)
    r = garage.get("/prices")
    assert r.status_code == 302 and r.headers["Location"].endswith("/login")


def test_rs3_no_tick_changes_nothing(app, staff):
    before = q(app, "SELECT password_hash, session_version FROM users WHERE garage_id = ?", OBRIEN)[0]
    resp = reset(staff, tick=False)
    assert resp.status_code == 302
    assert "Tick the box to confirm the reset." in staff.get(resp.headers["Location"]).get_data(as_text=True)
    assert q(app, "SELECT password_hash, session_version FROM users WHERE garage_id = ?", OBRIEN)[0] == before
    assert events(app) == []


def test_rs4_temp_password_is_never_stored_flashed_or_in_the_session(app, staff):
    pw = temp_password(reset(staff))
    with app.app_context():
        db = get_db()
        for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
            for row in db.execute(f"SELECT * FROM {table}").fetchall():
                assert not any(pw in str(v) for v in tuple(row)), table
    with staff.session_transaction() as sess:
        assert pw not in str(dict(sess))
        assert "_flashes" not in sess
    assert pw not in staff.get("/staff/garages").get_data(as_text=True)
    ev = events(app)
    assert ev[-1]["action"] == "password_reset" and ev[-1]["details"] == ""


def test_rs5_reset_clears_lockout(app, staff):
    garage = app.test_client()
    lock(garage)
    pw = temp_password(reset(staff))
    r = q(app, "SELECT failed_logins, locked_until, must_change_password FROM users WHERE garage_id = ?", OBRIEN)[0]
    assert r["failed_logins"] == 0 and r["locked_until"] is None and r["must_change_password"] == 1
    assert login(garage, SILVER_LOGIN[0], pw).status_code == 302


def test_temp_password_page_is_no_store(staff):
    assert reset(staff).headers["Cache-Control"] == "no-store"


def test_level_route_still_works_at_the_new_blueprint(app, staff):
    resp = staff.post(f"/staff/garages/{MURPHYS}/level", data={"level": "gold"}, follow_redirects=True)
    assert "moved from Bronze to Gold" in resp.get_data(as_text=True)


# ---------- fix round A/B ----------

def test_vb1_garage_with_no_login_shows_no_login_and_no_none(app, staff):
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO garages (account_code, name, town, price_level) "
                   "VALUES ('BK-9999', 'Ghost Garage', 'Nowhere', 'bronze')")
        gid = db.execute("SELECT id FROM garages WHERE account_code = 'BK-9999'").fetchone()[0]
    page = staff.get("/staff/garages").get_data(as_text=True)
    ghost = page.split("Ghost Garage")[1].split("</li>")[0]
    assert "No login" in ghost and "None" not in ghost and "Disabled" not in ghost
    assert f"/staff/garages/{gid}\"" not in page  # no Manage link that would 404
    assert staff.get(f"/staff/garages/{gid}").status_code == 404


def test_vb2_race_past_the_email_pre_check_is_a_message_not_a_500(app, staff, monkeypatch):
    from ballykeel.data import accounts as data_accounts
    monkeypatch.setattr(data_accounts, "_email_taken", lambda *a, **k: False)
    before = counts(app)
    resp = create(staff, email=BRONZE_LOGIN[0])
    assert resp.status_code == 400
    assert f"Email {BRONZE_LOGIN[0]} is already used by another login." in resp.get_data(as_text=True)
    assert counts(app) == before
    resp = staff.post(f"/staff/garages/{OBRIEN}/details",
                      data={"name": "O'Brien", "town": "x", "email": BRONZE_LOGIN[0]})
    assert resp.status_code == 400
    assert "is already used by another login." in resp.get_data(as_text=True)
    assert q(app, "SELECT email FROM users WHERE garage_id = ?", OBRIEN)[0][0] == SILVER_LOGIN[0]


def test_vb3_repeat_disable_and_enable_say_no_change(app, staff):
    staff.post(f"/staff/garages/{MURPHYS}/disable", follow_redirects=True)  # shows the first flash
    again = staff.post(f"/staff/garages/{MURPHYS}/disable", follow_redirects=True).get_data(as_text=True)
    assert "No change" in again and "Login turned off for" not in again
    staff.post(f"/staff/garages/{MURPHYS}/enable", follow_redirects=True)
    again = staff.post(f"/staff/garages/{MURPHYS}/enable", follow_redirects=True).get_data(as_text=True)
    assert "No change" in again and "Login turned on for" not in again
    assert [e["action"] for e in events(app)] == ["disabled", "enabled"]


def test_lb1_unlock_comes_before_turn_login_off(app, staff):
    lock(app.test_client())
    text = staff.get(f"/staff/garages/{OBRIEN}").get_data(as_text=True)
    assert text.index(">Unlock<") < text.index(">Turn login off<")


def test_vb6_temp_password_page_matches_the_plan_wording(staff):
    text = reset(staff).get_data(as_text=True)
    assert re.search(
        r'<p class="temp-password">Temporary password for obrien@garage.test: <code>[^<]+</code></p>', text)
    assert ("It is shown only once. Give it to O&#39;Brien Motors. "
            "They must choose a new password when they log in.") in text


def test_vb5_empty_town_on_create_and_edit(app, staff):
    assert create(staff, town="").status_code == 200
    assert q(app, "SELECT town FROM garages WHERE account_code = 'BK-1004'")[0][0] == ""
    resp = staff.post(f"/staff/garages/{MURPHYS}/details",
                      data={"name": "Murphy's Garage", "town": "", "email": BRONZE_LOGIN[0]})
    assert resp.status_code == 302
    assert q(app, "SELECT town FROM garages WHERE id = ?", MURPHYS)[0][0] == ""


def test_vb5_unlock_when_failed_logins_but_not_locked(app, staff):
    garage = app.test_client()
    for _ in range(3):
        login(garage, SILVER_LOGIN[0], "wrong-password")
    assert q(app, "SELECT failed_logins FROM users WHERE garage_id = ?", OBRIEN)[0][0] == 3
    assert "Unlock" in staff.get(f"/staff/garages/{OBRIEN}").get_data(as_text=True)
    resp = staff.post(f"/staff/garages/{OBRIEN}/unlock", follow_redirects=True)
    assert "can log in again." in resp.get_data(as_text=True)
    assert q(app, "SELECT failed_logins FROM users WHERE garage_id = ?", OBRIEN)[0][0] == 0
    assert [e["action"] for e in events(app)] == ["unlocked"]


def test_email_change_does_not_end_the_garages_session(app, staff):
    """Decision: the session is tied to the user id, not the email (see docs/BUILD_LOG.md)."""
    garage = app.test_client()
    login(garage, *BRONZE_LOGIN)
    staff.post(f"/staff/garages/{MURPHYS}/details",
               data={"name": "Murphy's Garage", "town": "Cork", "email": "other@garage.test"})
    assert garage.get("/prices").status_code == 200


# ---------- reviewer follow-ups ----------

def test_off_then_on_before_the_next_click_still_ends_the_garages_session(app, staff):
    garage = app.test_client()
    login(garage, *BRONZE_LOGIN)
    assert garage.get("/prices").status_code == 200
    staff.post(f"/staff/garages/{MURPHYS}/disable")
    staff.post(f"/staff/garages/{MURPHYS}/enable")  # back on before the garage clicked anything
    nxt = garage.get("/prices")
    assert nxt.status_code == 302 and nxt.headers["Location"].endswith("/login")
    assert login(garage, *BRONZE_LOGIN).status_code == 302  # and they can log in again


def test_enabling_does_not_end_a_session_that_was_never_turned_off(app, staff):
    # A repeat "enable" is a no-change, and a real enable only follows a disable. Check the counter directly.
    before = q(app, "SELECT session_version FROM users WHERE garage_id = ?", MURPHYS)[0][0]
    staff.post(f"/staff/garages/{MURPHYS}/enable")
    assert q(app, "SELECT session_version FROM users WHERE garage_id = ?", MURPHYS)[0][0] == before


def _integrity_error(app, sql, *args):
    with app.app_context():
        with pytest.raises(sqlite3.IntegrityError) as info:
            get_db().execute(sql, args)
    return info.value


def test_duplicate_error_maps_the_account_code_failure_to_its_message(app):
    from ballykeel.data.accounts import _duplicate_error
    exc = _integrity_error(app, "INSERT INTO garages (account_code, name, town, price_level) "
                                "VALUES ('BK-1001', 'Dup', 't', 'gold')")
    error = _duplicate_error(exc, account_code="BK-1001", email="x@y.test")
    assert str(error) == "Account code BK-1001 is already used."


def test_duplicate_error_maps_the_email_failure_to_its_message(app):
    from ballykeel.data.accounts import _duplicate_error
    exc = _integrity_error(app, "INSERT INTO users (email, password_hash, role, display_name) "
                                "VALUES (?, 'x', 'staff', 'Dup')", STAFF_LOGIN[0])
    assert str(_duplicate_error(exc, account_code="BK-9", email=STAFF_LOGIN[0])) == (
        f"Email {STAFF_LOGIN[0]} is already used by another login.")


def test_another_integrity_error_is_not_reported_as_a_duplicate(app, staff, monkeypatch):
    from ballykeel.data import accounts as data_accounts
    # A second login for the same garage breaks a different unique index (users.garage_id).
    exc = _integrity_error(app, "INSERT INTO users (email, password_hash, role, display_name, garage_id) "
                                "VALUES ('second@garage.test', 'x', 'garage', 'Second', ?)", MURPHYS)
    assert data_accounts._duplicate_error(exc, account_code="BK-1004", email="kerry@garage.test") is None

    def broken(*args, **kwargs):
        raise exc
    monkeypatch.setattr(data_accounts.users, "create_user", broken)
    before = counts(app)
    with app.app_context():
        with pytest.raises(sqlite3.IntegrityError):
            data_accounts.create_garage_account(
                get_db(), account_code="BK-1004", name="Kerry Kars", town="Tralee", price_level="gold",
                email="kerry@garage.test", password="Temp-Pass-1234", hash_method=None, staff_id=1)
    assert counts(app) == before  # rolled back, no half-made garage


def test_a_garage_with_no_town_has_no_trailing_comma(app, staff):
    create(staff, town="")
    html = staff.get("/staff/garages").get_data(as_text=True)
    assert '<span class="code">BK-1004</span></span>' in html
    assert "BK-1004</span>," not in html
    assert '<span class="code">BK-1001</span>, Mallow</span>' in html  # a town still gets its comma
    # The manage page shows code and level, not the town, so nothing there can dangle.
    assert "BK-1004</span>, Gold level." in staff.get("/staff/garages/4").get_data(as_text=True)


def test_rates_page_errors_use_role_alert(staff):
    html = staff.post("/staff/rates", data={"bronze": "x", "silver": "15", "gold": "20"}).get_data(as_text=True)
    assert 'class="flash flash-error" role="alert"' in html
    assert 'flash-error" role="status"' not in html


# ---------- remaining coverage gaps ----------

def test_add_garage_form_page_opens(staff):
    resp = staff.get("/staff/garages/new")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'name="account_code"' in html and 'name="email"' in html and "csrf_token" in html


def test_invalid_details_on_the_manage_page_give_400_and_change_nothing(app, staff):
    sql = "SELECT name, town, email FROM garages g JOIN users u ON u.garage_id = g.id WHERE g.id = ?"
    before = q(app, sql, MURPHYS)
    resp = staff.post(f"/staff/garages/{MURPHYS}/details", data={"name": "", "town": "x", "email": "not-an-email"})
    assert resp.status_code == 400
    html = resp.get_data(as_text=True)
    assert "Enter the garage name." in html and "Enter a valid email address." in html
    assert q(app, sql, MURPHYS) == before
    assert events(app) == []


def test_data_functions_refuse_an_unknown_garage(app):
    from ballykeel.data import accounts as data_accounts
    with app.app_context():
        db = get_db()
        for call in (lambda: data_accounts.set_login_active(db, 999, False, 1),
                     lambda: data_accounts.unlock_login(db, 999, 1),
                     lambda: data_accounts.reset_login_password(db, 999, "Temp-Pass-1234", None, 1),
                     lambda: data_accounts.update_garage_details(db, 999, name="x", town="", email="x@y.test",
                                                                 staff_id=1)):
            with pytest.raises(data_accounts.AccountError, match="No such garage."):
                call()


def test_another_integrity_error_while_editing_details_is_not_reported_as_a_duplicate(app, monkeypatch):
    from ballykeel.data import accounts as data_accounts

    def broken(*args, **kwargs):
        raise sqlite3.IntegrityError("CHECK constraint failed: something else")
    monkeypatch.setattr(data_accounts, "_event", broken)
    with app.app_context():
        with pytest.raises(sqlite3.IntegrityError, match="something else"):
            data_accounts.update_garage_details(get_db(), MURPHYS, name="Renamed", town="Elsewhere",
                                                email=BRONZE_LOGIN[0], staff_id=1)
    assert q(app, "SELECT name FROM garages WHERE id = ?", MURPHYS)[0][0] == "Murphy's Garage"  # rolled back
