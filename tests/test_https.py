"""HTTPS readiness (H1 to H4, docs/PLAN.md part 2 section 5): HSTS, secure cookies, ProxyFix, waitress."""
from werkzeug.middleware.proxy_fix import ProxyFix

from conftest import STAFF_LOGIN, login


def test_h1_no_hsts_by_default(client):
    response = client.get("/login")
    assert "Strict-Transport-Security" not in response.headers


def test_h2_secure_cookies_add_hsts_and_the_secure_flag(make_app):
    client = make_app(SESSION_COOKIE_SECURE=True).test_client()
    assert client.get("/login").headers["Strict-Transport-Security"] == "max-age=31536000"
    response = login(client, *STAFF_LOGIN)
    cookies = response.headers.getlist("Set-Cookie")
    assert cookies and all("Secure" in cookie for cookie in cookies)


def test_h3_proxy_fix_only_with_the_flag(make_app, monkeypatch):
    monkeypatch.delenv("BALLYKEEL_PROXY_FIX", raising=False)
    assert not isinstance(make_app().wsgi_app, ProxyFix)
    monkeypatch.setenv("BALLYKEEL_PROXY_FIX", "1")
    assert isinstance(make_app().wsgi_app, ProxyFix)
    monkeypatch.setenv("BALLYKEEL_PROXY_FIX", "yes")  # only the exact value 1 turns it on
    assert not isinstance(make_app().wsgi_app, ProxyFix)


def test_h3b_proxy_fix_makes_forwarded_headers_count(make_app, monkeypatch):
    monkeypatch.setenv("BALLYKEEL_PROXY_FIX", "1")
    app = make_app()

    @app.get("/_whoami")
    def whoami():
        from flask import request
        return f"{request.scheme} {request.host} {request.remote_addr}"

    response = app.test_client().get(
        "/_whoami", headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "prices.example.ie",
                             "X-Forwarded-For": "203.0.113.9"})
    assert response.get_data(as_text=True) == "https prices.example.ie 203.0.113.9"


def test_h4_waitress_is_installed():
    import waitress

    assert callable(waitress.serve)
