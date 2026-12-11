"""Self-service password change (PW1 to PW5 in docs/PLAN.md part 2)."""
import pytest

from ballykeel.db import get_db
from conftest import SILVER_LOGIN, STAFF_LOGIN, login

NEW_PW = "A brand new phrase 42"


def change(client, current, new=NEW_PW, confirm=None):
    return client.post("/account/password", data={
        "current_password": current, "new_password": new,
        "confirm_password": new if confirm is None else confirm})


def user_row(app, email):
    with app.app_context():
        return get_db().execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()


@pytest.mark.parametrize("creds,home", [(SILVER_LOGIN, "/prices"), (STAFF_LOGIN, "/staff")])
def test_pw1_change_works_for_garage_and_staff(app, client, creds, home):
    login(client, *creds)
    resp = change(client, creds[1])
    assert resp.status_code == 302 and resp.headers["Location"] == "/"
    assert "Your password has been changed." in client.get(home).get_data(as_text=True)
    other = app.test_client()
    assert login(other, creds[0], creds[1]).status_code == 401
    assert login(other, creds[0], NEW_PW).status_code == 302


def test_pw2_wrong_current_password(app, client):
    login(client, *SILVER_LOGIN)
    before = user_row(app, SILVER_LOGIN[0])
    resp = change(client, "not-my-password")
    assert resp.status_code == 400
    assert "Your current password is not right." in resp.get_data(as_text=True)
    after = user_row(app, SILVER_LOGIN[0])
    assert after["password_hash"] == before["password_hash"]
    assert after["failed_logins"] == 0  # not counted toward lockout


def test_wrong_current_password_five_times_does_not_lock(app, client):
    login(client, *SILVER_LOGIN)
    for _ in range(6):
        change(client, "not-my-password")
    assert user_row(app, SILVER_LOGIN[0])["locked_until"] is None
    assert client.get("/prices").status_code == 200


@pytest.mark.parametrize("new,confirm,message", [
    ("short", "short", "The new password must be at least 12 characters."),
    ("x" * 129, "x" * 129, "The new password must be 128 characters or fewer."),
    (NEW_PW, "something else entirely", "The two new passwords don't match."),
    (SILVER_LOGIN[1], SILVER_LOGIN[1], "The new password must be different from the current one."),
])
def test_pw3_bad_new_passwords(app, client, new, confirm, message):
    login(client, *SILVER_LOGIN)
    before = user_row(app, SILVER_LOGIN[0])["password_hash"]
    resp = change(client, SILVER_LOGIN[1], new, confirm)
    assert resp.status_code == 400
    assert message.replace("'", "&#39;") in resp.get_data(as_text=True)
    assert user_row(app, SILVER_LOGIN[0])["password_hash"] == before


def test_pw4_other_sessions_end_but_the_changing_one_stays(app, client):
    other = app.test_client()
    login(other, *SILVER_LOGIN)
    login(client, *SILVER_LOGIN)
    assert change(client, SILVER_LOGIN[1]).status_code == 302
    assert client.get("/prices").status_code == 200
    r = other.get("/prices")
    assert r.status_code == 302 and r.headers["Location"].endswith("/login")


def test_pw5_stored_hash_uses_the_configured_method(app, client):
    login(client, *SILVER_LOGIN)
    change(client, SILVER_LOGIN[1])
    assert user_row(app, SILVER_LOGIN[0])["password_hash"].startswith("pbkdf2:sha256:1000")


def test_header_has_change_password_link(client):
    login(client, *SILVER_LOGIN)
    text = client.get("/prices").get_data(as_text=True)
    assert 'href="/account/password"' in text and "Change password" in text
