"""CSRF protection switched on (the other test modules turn it off for convenience).

Every POST route, including logout, must answer 400 without a token and change nothing.
The route list comes from the real url_map, so a route added later is covered automatically.
"""
import re

import pytest

from ballykeel import create_app
from ballykeel.db import get_db
from conftest import STAFF_LOGIN


@pytest.fixture
def csrf_app(make_app):
    return make_app(WTF_CSRF_ENABLED=True)


def token_from(client, path="/login"):
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def login_with_token(client, email, password):
    return client.post("/login", data={"csrf_token": token_from(client), "email": email,
                                       "password": password})


def dump(app):
    """The whole database as SQL text, to prove a refused request changed nothing."""
    with app.app_context():
        return "\n".join(get_db().iterdump())


def post_rules(app):
    rules = []
    for rule in app.url_map.iter_rules():
        if "POST" in rule.methods:
            _domain, path = rule.build({arg: 1 for arg in rule.arguments})
            rules.append((rule.endpoint, path))
    return sorted(rules)


EXPECTED_POST_ENDPOINTS = {
    "auth.login", "auth.logout", "account.change_password",
    "staff.upload_post", "staff.confirm", "staff.discard", "staff.restore_post", "staff.rates_save",
    "staff_garages.change_garage_level", "staff_garages.garage_new", "staff_garages.garage_details",
    "staff_garages.garage_disable", "staff_garages.garage_enable", "staff_garages.garage_unlock",
    "staff_garages.garage_reset_password",
}


def test_the_route_list_is_what_the_test_expects(csrf_app):
    # If this fails a POST route was added or removed: decide whether it needs a CSRF case here.
    assert {endpoint for endpoint, _ in post_rules(csrf_app)} == EXPECTED_POST_ENDPOINTS


# Read the route list once at import time from a throwaway app (it never opens the database).
ROUTES = post_rules(create_app({"TESTING": True, "DATABASE": "unused.sqlite", "SECRET_KEY": "x"}))


@pytest.mark.parametrize("endpoint,path", ROUTES)
def test_every_post_route_refuses_a_missing_token_and_changes_nothing(csrf_app, endpoint, path):
    client = csrf_app.test_client()
    if endpoint != "auth.login":  # the login form itself is also protected, so try it anonymous
        assert login_with_token(client, *STAFF_LOGIN).status_code == 302
    before = dump(csrf_app)

    response = client.post(path, data={
        "mode": "merge", "seen_version": "1", "confirm_restore": "1", "confirm_reset": "1",
        "ack_warnings": "1", "level": "gold", "bronze": "50", "silver": "50", "gold": "50",
        "email": STAFF_LOGIN[0], "password": STAFF_LOGIN[1],
        "account_code": "BK-9999", "name": "No Token Ltd", "town": "Nowhere", "price_level": "gold",
        "current_password": STAFF_LOGIN[1], "new_password": "A-new-long-password-1",
        "confirm_password": "A-new-long-password-1",
    })

    assert response.status_code == 400, (endpoint, path)
    assert "Form expired" in response.get_data(as_text=True)
    assert dump(csrf_app) == before, (endpoint, path)


def test_a_refused_logout_leaves_the_user_logged_in(csrf_app):
    client = csrf_app.test_client()
    login_with_token(client, *STAFF_LOGIN)
    assert client.post("/logout").status_code == 400
    assert client.get("/staff").status_code == 200


def test_the_same_requests_work_with_a_token(csrf_app):
    client = csrf_app.test_client()
    login_with_token(client, *STAFF_LOGIN)
    token = token_from(client, "/staff/rates")
    response = client.post("/staff/rates", data={"csrf_token": token, "bronze": "11", "silver": "15", "gold": "20"})
    assert response.status_code == 302
    assert client.post("/logout", data={"csrf_token": token_from(client, "/staff")}).status_code == 302


# ---------- HEAD must never run a POST branch (Flask answers HEAD with the GET/POST view) ----------

FORM_BODY = {
    "mode": "merge", "seen_version": "1", "confirm_restore": "1", "confirm_reset": "1",
    "ack_warnings": "1", "level": "gold", "bronze": "50", "silver": "50", "gold": "50",
    "email": STAFF_LOGIN[0], "password": "wrong-password",
    "account_code": "BK-9999", "name": "Head Ltd", "town": "Nowhere", "price_level": "gold",
    "current_password": STAFF_LOGIN[1], "new_password": "A-new-long-password-1",
    "confirm_password": "A-new-long-password-1",
}


@pytest.mark.parametrize("path,logged_in", [("/login", False), ("/account/password", True),
                                            ("/staff/garages/new", True)])
def test_head_gets_the_same_status_as_get(csrf_app, path, logged_in):
    client = csrf_app.test_client()
    if logged_in:
        login_with_token(client, *STAFF_LOGIN)
    assert client.head(path).status_code == client.get(path).status_code == 200


def test_head_login_with_a_body_does_not_count_a_failed_login(csrf_app):
    client = csrf_app.test_client()
    before = dump(csrf_app)
    assert client.head("/login", data={"email": STAFF_LOGIN[0], "password": "wrong-password"}).status_code == 200
    assert dump(csrf_app) == before
    with csrf_app.app_context():
        row = get_db().execute("SELECT failed_logins FROM users WHERE email = ?", (STAFF_LOGIN[0],)).fetchone()
    assert row["failed_logins"] == 0


def test_head_new_garage_with_a_body_creates_nothing(csrf_app):
    client = csrf_app.test_client()
    login_with_token(client, *STAFF_LOGIN)
    with csrf_app.app_context():
        garages = get_db().execute("SELECT COUNT(*) FROM garages").fetchone()[0]
    client.head("/staff/garages/new", data={**FORM_BODY, "email": "head@example.test"})
    with csrf_app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM garages").fetchone()[0] == garages


@pytest.mark.parametrize("endpoint,path", ROUTES)
def test_head_with_a_body_never_changes_the_database(csrf_app, endpoint, path):
    client = csrf_app.test_client()
    if endpoint != "auth.login":
        assert login_with_token(client, *STAFF_LOGIN).status_code == 302
    before = dump(csrf_app)
    client.head(path, data=FORM_BODY)
    assert dump(csrf_app) == before, (endpoint, path)
