"""Login, logout, session and header tests."""
import re

import pytest

from ballykeel.web import auth
from conftest import BRONZE_LOGIN, STAFF_LOGIN, SILVER_LOGIN, login, logout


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
    assert calls == [auth.DUMMY_HASH]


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
    assert client.get("/prices").headers["Cache-Control"] == "no-store"


def test_seed_users_and_garages_is_all_or_nothing(tmp_path):
    """If one insert fails halfway, no demo user or garage is left behind."""
    import sqlite3
    from unittest import mock
    from ballykeel import cli
    from ballykeel.db import get_db
    from ballykeel import create_app
    app = create_app({"TESTING": True, "DATABASE": str(tmp_path / "t.db"), "SECRET_KEY": "x",
                      "PASSWORD_HASH_METHOD": "pbkdf2:sha256:1000"})
    with app.app_context():
        from ballykeel.db import init_db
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
            try:
                cli.seed_users_and_garages(db, "pbkdf2:sha256:1000")
            except sqlite3.IntegrityError:
                pass
        assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM garages").fetchone()[0] == 0
