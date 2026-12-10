"""Ballykeel Motor Factors price checker: Flask app factory."""
import os
import secrets
from datetime import timedelta
from pathlib import Path

from flask import Flask, g
from flask_wtf.csrf import CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix

from ballykeel import db
from ballykeel.core.pricing import format_eur
from ballykeel.timefmt import dublin_time

csrf = CSRFProtect()


def _snapshot_keep_from_env() -> int:
    """BALLYKEEL_SNAPSHOT_KEEP as a whole number, or 20 when it is not set."""
    text = os.environ.get("BALLYKEEL_SNAPSHOT_KEEP") or "20"
    try:
        return int(text)
    except ValueError:
        raise ValueError(f"BALLYKEEL_SNAPSHOT_KEEP must be a whole number, not {text!r}.") from None


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("BALLYKEEL_SECRET_KEY"),
        MAX_CONTENT_LENGTH=2 * 1024 * 1024,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        # Off locally (plain http); set BALLYKEEL_SECURE_COOKIES=1 once served over HTTPS.
        SESSION_COOKIE_SECURE=os.environ.get("BALLYKEEL_SECURE_COOKIES") == "1",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        # None = token lasts as long as the session, so an old preview tab still confirms.
        WTF_CSRF_TIME_LIMIT=None,
        PASSWORD_HASH_METHOD=None,  # None = werkzeug default (scrypt)
        # How many of the latest applied uploads keep a saved copy of the catalogue (for restore).
        SNAPSHOT_KEEP=_snapshot_keep_from_env(),
        BACKUP_DIR=os.environ.get("BALLYKEEL_BACKUP_DIR") or str(Path.home() / "ballykeel-backups"),
    )
    if test_config:
        app.config.update(test_config)
    if int(app.config["SNAPSHOT_KEEP"]) < 1:
        raise ValueError("SNAPSHOT_KEEP must be at least 1.")

    if not app.config["SECRET_KEY"]:
        if not app.config.get("TESTING"):
            app.logger.warning(
                "BALLYKEEL_SECRET_KEY not set; using a random key, sessions reset on restart."
            )
        app.config["SECRET_KEY"] = secrets.token_hex(32)

    if os.environ.get("BALLYKEEL_PROXY_FIX") == "1":
        # Only behind a reverse proxy you control: it trusts X-Forwarded-For, -Proto and -Host.
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    db.init_app(app)
    csrf.init_app(app)
    app.jinja_env.filters["eur"] = format_eur
    app.jinja_env.filters["dublin_time"] = dublin_time

    from ballykeel import cli
    from ballykeel.web import account, auth, errors, garage, staff, staff_garages
    app.register_blueprint(auth.bp)
    app.register_blueprint(garage.bp)
    app.register_blueprint(staff.bp)
    app.register_blueprint(staff_garages.bp)
    app.register_blueprint(account.bp)
    errors.register_error_handlers(app)
    cli.register(app)

    @app.after_request
    def security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        # Everything must come from this site: no inline scripts or styles, no CDNs.
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; form-action 'self'"
        )
        if app.config["SESSION_COOKIE_SECURE"]:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        # After logout the back button must not show cached prices on a shared PC.
        if g.get("user") is not None:
            response.headers["Cache-Control"] = "no-store"
        return response

    return app
