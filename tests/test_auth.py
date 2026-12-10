"""Login, logout, session and header tests."""
import re
import sqlite3
from datetime import UTC, datetime, timedelta
from unittest import mock

import pytest

from ballykeel import cli, create_app, timefmt
from ballykeel.db import get_db, init_db
from ballykeel.web import auth
from conftest import BRONZE_LOGIN, SILVER_LOGIN, STAFF_LOGIN, login, logout


@pytest.mark.parametrize("creds", [STAFF_LOGIN, BRONZE_LOGIN, SILVER_LOGIN])
def test_a1_good_login_goes_home(client, creds):
    """A1: login redirects to /, and / sends each role to its own home."""
    resp = login(client, *creds)
    assert resp.status_code == 302
    assert resp.headers["Location"] == "/"
    home = client.get("/")
    assert home.status_code == 302
    expected = "/staff" if creds == STAFF_LOGIN else "/prices"
    assert home.headers["Location"] == expected


def test_a2_wrong_password_and_unknown_email_look_the_same(client):
    """A2: same status and same message, so emails cannot be guessed."""
    wrong_pw = login(client, "obrien@garage.test", "not-the-password")
    unknown = login(client, "nobody@garage.test", "not-the-password")
    assert wrong_pw.status_code == unknown.status_code == 401
    for resp in (wrong_pw, unknown):
        assert b"Email or password is incorrect." in resp.data


def test_a2_unknown_email_still_checks_a_password_against_the_dummy_hash(client, monkeypatch):
    """A2: the timing defence is real: an unknown email still runs one hash check."""
    calls = []
    real_check = auth.check_password_hash

    def recording_check(hash_value, password):
        calls.append(hash_value)
        return real_check(hash_value, password)
    monkeypatch.setattr(auth, "check_password_hash", recording_check)

    login(client, "nobody@garage.test", "not-the-password")
    with client.application.app_context():
        assert calls == [auth.dummy_hash()]


def test_a3_logout_clears_session(client):
    """A3: after logout, /prices sends us back to the login page."""
    login(client, *SILVER_LOGIN)
    assert client.get("/prices").status_code == 200
    logout(client)
    resp = client.get("/prices")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/login")


def test_a4_login_clears_existing_session_keys(client):
    """A4: anything in the session before login is gone afterwards (no fixation)."""
    with client.session_transaction() as sess:
        sess["planted"] = "attacker-value"
    login(client, *SILVER_LOGIN)
    with client.session_transaction() as sess:
        assert "planted" not in sess
        assert "user_id" in sess


def test_a5_csrf_is_enforced(make_app):
    """A5: POST /login without a token is rejected; with a token it works."""
    app = make_app(WTF_CSRF_ENABLED=True)
    client = app.test_client()
    data = {"email": SILVER_LOGIN[0], "password": SILVER_LOGIN[1]}
    assert client.post("/login", data=data).status_code == 400

    page = client.get("/login").get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    resp = client.post("/login", data={**data, "csrf_token": token})
    assert resp.status_code == 302


def test_a6_security_headers(client):
    """A6: headers on every response, no-store once logged in."""
    resp = client.get("/login")
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert "default-src 'self'" in resp.headers["Content-Security-Policy"]
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert "no-store" not in resp.headers.get("Cache-Control", "")

    login(client, *SILVER_LOGIN)
    prices = client.get("/prices")
    assert prices.headers["Cache-Control"] == "no-store"
    # The same headers are on a logged-in page, not just the login page.
    assert prices.headers["X-Frame-Options"] == "DENY"
    assert "default-src 'self'" in prices.headers["Content-Security-Policy"]
    assert prices.headers["X-Content-Type-Options"] == "nosniff"


def test_seed_users_and_garages_is_all_or_nothing(tmp_path):
    """If one insert fails halfway, no demo user or garage is left behind."""
    app = create_app({"TESTING": True, "DATABASE": str(tmp_path / "t.db"), "SECRET_KEY": "x",
                      "PASSWORD_HASH_METHOD": "pbkdf2:sha256:1000"})
    with app.app_context():
        init_db()
        db = get_db()
        real = cli.users.create_user
        calls = {"n": 0}

        def flaky(*a, **kw):
            calls["n"] += 1
            if calls["n"] == 3:
                raise sqlite3.IntegrityError("boom")
            return real(*a, **kw)

        with mock.patch.object(cli.users, "create_user", flaky):
            with pytest.raises(sqlite3.IntegrityError):
                cli.seed_users_and_garages(db, "pbkdf2:sha256:1000")
        assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM garages").fetchone()[0] == 0


# ---------- A7: lockout ----------

OBRIEN = SILVER_LOGIN[0]
T0 = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def clock(monkeypatch):
    """A movable clock. clock.now = ... changes timefmt.utc_now()."""
    class Clock:
        now = T0
    c = Clock()
    monkeypatch.setattr(timefmt, "utc_now", lambda: c.now)
    return c


def bad(client, n=1, email=OBRIEN):
    for _ in range(n):
        assert login(client, email, "wrong-password").status_code == 401


def row(app, email=OBRIEN):
    with app.app_context():
        return get_db().execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()


def test_a7a_four_wrong_then_right_succeeds(app, client, clock):
    bad(client, 4)
    assert row(app)["failed_logins"] == 4
    assert login(client, *SILVER_LOGIN).status_code == 302
    assert row(app)["failed_logins"] == 0


def test_a7b_five_wrong_locks_for_15_minutes(app, client, clock):
    bad(client, 5)
    r = row(app)
    assert r["locked_until"] == (T0 + timedelta(minutes=15)).isoformat()
    assert r["failed_logins"] == 0
    resp = login(client, *SILVER_LOGIN)
    assert resp.status_code == 401
    assert b"Email or password is incorrect." in resp.data
    with client.session_transaction() as sess:
        assert "user_id" not in sess


def test_a7c_lock_expires_at_exactly_15_minutes(app, client, clock):
    bad(client, 5)
    clock.now = T0 + timedelta(minutes=14, seconds=59)
    assert login(client, *SILVER_LOGIN).status_code == 401
    clock.now = T0 + timedelta(minutes=15)
    assert login(client, *SILVER_LOGIN).status_code == 302
    r = row(app)
    assert r["failed_logins"] == 0 and r["locked_until"] is None


def test_a7d_attempt_while_locked_does_not_extend_lock(app, client, clock):
    bad(client, 5)
    before = row(app)["locked_until"]
    clock.now = T0 + timedelta(minutes=5)
    bad(client, 1)
    r = row(app)
    assert r["locked_until"] == before
    assert r["failed_logins"] == 0


def test_a7e_success_resets_the_counter(app, client, clock):
    bad(client, 4)
    assert login(client, *SILVER_LOGIN).status_code == 302
    client.post("/logout")
    bad(client, 4)
    assert row(app)["locked_until"] is None
    assert login(client, *SILVER_LOGIN).status_code == 302


def test_a7f_locked_login_checks_the_real_hash_once(app, client, clock, monkeypatch):
    bad(client, 5)
    calls = []
    real_check = auth.check_password_hash

    def recording(hash_value, password):
        calls.append(hash_value)
        return real_check(hash_value, password)
    monkeypatch.setattr(auth, "check_password_hash", recording)
    login(client, *SILVER_LOGIN)
    assert calls == [row(app)["password_hash"]]


def test_a7g_login_page_shows_the_lockout_sentence(client):
    assert b"After 5 wrong attempts an account is paused for 15 minutes." in client.get("/login").data


def test_a7h_unknown_emails_write_nothing(app, client, clock):
    with app.app_context():
        before = [tuple(r) for r in get_db().execute("SELECT * FROM users ORDER BY id")]
    bad(client, 7, email="nobody@garage.test")
    with app.app_context():
        after = [tuple(r) for r in get_db().execute("SELECT * FROM users ORDER BY id")]
    assert before == after


def test_login_email_is_trimmed_and_case_insensitive(client):
    assert login(client, "  OBrien@Garage.TEST ", SILVER_LOGIN[1]).status_code == 302


def test_vb4_dummy_hash_uses_the_configured_method(make_app):
    app = make_app(PASSWORD_HASH_METHOD="pbkdf2:sha256:2000")
    with app.app_context():
        first = auth.dummy_hash()
        assert first.startswith("pbkdf2:sha256:2000$")
        assert auth.dummy_hash() == first  # computed once per app


def test_a7f_wrong_password_and_unknown_email_each_check_one_hash(app, client, clock, monkeypatch):
    calls = []
    real_check = auth.check_password_hash

    def recording(hash_value, password):
        calls.append(hash_value)
        return real_check(hash_value, password)
    monkeypatch.setattr(auth, "check_password_hash", recording)
    login(client, OBRIEN, "wrong-password")
    assert calls == [row(app)["password_hash"]]
    calls.clear()
    login(client, "nobody@garage.test", "wrong-password")
    with app.app_context():
        assert calls == [auth.dummy_hash()]


# ---------- session edge cases and the production hash method ----------

def test_a_session_for_a_user_that_no_longer_exists_is_cleared(client):
    with client.session_transaction() as sess:
        sess["user_id"] = 9999
        sess["session_version"] = 0
    resp = client.get("/prices")
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/login")
    with client.session_transaction() as sess:
        assert "user_id" not in sess


def test_anonymous_home_goes_to_login(client):
    resp = client.get("/")
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/login")


def test_create_user_without_a_hash_method_uses_scrypt(app):
    from ballykeel.data import users
    from ballykeel.db import transaction
    with app.app_context():
        db = get_db()
        with transaction(db):
            user_id = users.create_user(db, email="prod@garage.test", password="Some-Long-Password-1",
                                        role="staff", display_name="Prod")
        assert users.get_by_id(db, user_id)["password_hash"].startswith("scrypt:")
