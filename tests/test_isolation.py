"""Garages see only their own price, and role and login rules cannot be bypassed."""
import pytest
from markupsafe import escape

from ballykeel.db import get_db
from conftest import (BRONZE_LOGIN, GOLD_LOGIN, SILVER_LOGIN, STAFF_LOGIN,
                      insert_part, login)

# BRK-1042 lists at 48.50. Each level's price for it:
PRICES = {"bronze": "€43.65", "silver": "€41.23", "gold": "€38.80"}
LOGINS = {"bronze": BRONZE_LOGIN, "silver": SILVER_LOGIN, "gold": GOLD_LOGIN}


@pytest.mark.parametrize("level", ["bronze", "silver", "gold"])
def test_i1_each_garage_sees_only_its_own_price(client, level):
    login(client, *LOGINS[level])
    text = client.get("/prices?q=BRK-1042").get_data(as_text=True)
    assert PRICES[level] in text
    for other, price in PRICES.items():
        if other != level:
            assert price not in text


def test_i2_url_parameters_cannot_change_the_price(client):
    login(client, *BRONZE_LOGIN)
    text = client.get("/prices?q=BRK-1042&garage_id=3&level=gold&user_id=4").get_data(as_text=True)
    assert PRICES["bronze"] in text
    assert PRICES["gold"] not in text


def test_i3_garage_routes_take_no_arguments(app):
    garage_rules = [r for r in app.url_map.iter_rules() if r.endpoint.startswith("garage.")]
    assert garage_rules  # the check must not pass just because nothing was found
    for rule in garage_rules:
        assert rule.arguments == set(), rule.rule


def test_i4_page_shows_only_own_garage_name(app, client):
    login(client, *SILVER_LOGIN)
    text = client.get("/prices?q=BRK").get_data(as_text=True)
    with app.app_context():
        names = [r["name"] for r in get_db().execute("SELECT name FROM garages")]
    assert len(names) == 3
    for name in names:
        # Jinja escapes the apostrophe (markupsafe does the same), so look for both spellings.
        found = name in text or str(escape(name)) in text
        assert found == (name == "O'Brien Motors"), name


def staff_requests():
    """(method, path) pairs from the plan."""
    return [
        ("GET", "/staff"), ("GET", "/staff/upload"), ("GET", "/staff/uploads"),
        ("GET", "/staff/uploads/1"), ("GET", "/staff/garages"),
        ("POST", "/staff/upload"), ("POST", "/staff/uploads/1/confirm"),
        ("GET", "/staff/uploads/1/restore"), ("POST", "/staff/uploads/1/restore"), ("POST", "/staff/garages/1/level"),
        ("GET", "/staff/parts"), ("GET", "/staff/rates"), ("POST", "/staff/rates"),
        ("GET", "/staff/garages/new"), ("POST", "/staff/garages/new"),
        ("GET", "/staff/garages/1"), ("POST", "/staff/garages/1/details"),
        ("POST", "/staff/garages/1/disable"), ("POST", "/staff/garages/1/enable"),
        ("POST", "/staff/garages/1/unlock"), ("POST", "/staff/garages/1/reset-password"),
    ]


@pytest.mark.parametrize("method,path", staff_requests())
def test_i5_garage_gets_403_on_staff_urls(app, client, method, path):
    # Guard against the test passing for a URL that does not exist (a 404 is not a 403).
    app.url_map.bind("localhost").match(path, method=method)
    login(client, *BRONZE_LOGIN)
    resp = client.open(path, method=method, data={"level": "gold", "bronze": "50", "silver": "50", "gold": "50"})
    assert resp.status_code == 403
    if path == "/staff/rates":
        with app.app_context():
            rows = get_db().execute("SELECT level, percent FROM discount_rates").fetchall()
        assert {r["level"]: r["percent"] for r in rows} == {"bronze": 10, "silver": 15, "gold": 20}
    if path.startswith("/staff/garages/") and method == "POST":
        with app.app_context():
            n_users = get_db().execute("SELECT COUNT(*) FROM users").fetchone()[0]
            n_garages = get_db().execute("SELECT COUNT(*) FROM garages").fetchone()[0]
            u = get_db().execute("SELECT is_active, must_change_password, password_hash FROM users WHERE id = 2").fetchone()
            events = get_db().execute("SELECT COUNT(*) FROM account_events").fetchone()[0]
        assert (n_users, n_garages, events) == (4, 3, 0)
        assert u["is_active"] == 1 and u["must_change_password"] == 0
    if path == "/staff/uploads/1/restore" and method == "POST":
        with app.app_context():
            status = get_db().execute("SELECT status FROM uploads WHERE id = 1").fetchone()[0]
            n_parts = get_db().execute("SELECT COUNT(*) FROM parts").fetchone()[0]
        assert (status, n_parts) == ("applied", 5)
    if path == "/staff/garages/1/level":
        with app.app_context():
            level = get_db().execute("SELECT price_level FROM garages WHERE id = 1").fetchone()[0]
        assert level == "bronze"


def test_i6_staff_gets_403_on_prices(client):
    login(client, *STAFF_LOGIN)
    assert client.get("/prices").status_code == 403


def test_i7_every_route_needs_login(app, client):
    """Walks the real url_map, so routes added later are covered without editing this test."""
    checked = 0
    adapter = app.url_map.bind("localhost")
    for rule in app.url_map.iter_rules():
        if rule.endpoint == "static" or rule.endpoint.startswith("auth."):
            continue
        methods = rule.methods - {"HEAD", "OPTIONS"}
        _domain, path = rule.build({arg: 1 for arg in rule.arguments})
        for method in sorted(methods):
            resp = client.open(path, method=method)
            assert resp.status_code == 302, (method, path)
            assert resp.headers["Location"].endswith("/login"), (method, path)
            checked += 1
    assert checked >= 1


def test_i8_descriptions_are_escaped(app, client):
    with app.app_context():
        insert_part(get_db(), "XSS-1", "<script>alert(1)</script>", 1000, 5)
    login(client, *SILVER_LOGIN)
    text = client.get("/prices?q=XSS-1").get_data(as_text=True)
    assert "&lt;script&gt;" in text
    assert "<script>alert(1)" not in text
