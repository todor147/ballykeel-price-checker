"""Login, logout, home redirect, and the role guards the other blueprints use."""
from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash

from ballykeel import timefmt
from ballykeel.core.accounts import is_locked
from ballykeel.data import users
from ballykeel.db import get_db

bp = Blueprint("auth", __name__)

def dummy_hash() -> str:
    """A hash made with the configured method, computed once per app.

    When the email is unknown we still check a password against this, so "no such user"
    takes about as long as "wrong password" and an attacker cannot tell which emails
    exist by timing the response. It must use the same method as real hashes.
    """
    cache = current_app.extensions
    if "dummy_hash" not in cache:
        cache["dummy_hash"] = users.hash_password(
            "not-a-real-password", current_app.config["PASSWORD_HASH_METHOD"])
    return cache["dummy_hash"]

GENERIC_LOGIN_ERROR = "Email or password is incorrect."


# The only pages a user who must change their password may reach.
GATE_ALLOWED_ENDPOINTS = {"account.change_password", "auth.logout", "static"}


@bp.before_app_request
def load_logged_in_user():
    """Runs before every request. Puts the current user (or None) on g.user.

    Ends the session if the user is gone, turned off, or the password changed since the
    session started. Then sends a user who must change their password to the change page.
    """
    user_id = session.get("user_id")
    g.user = None
    if user_id is not None:
        user = users.get_session_user(get_db(), user_id)
        if (user is None or not user["is_active"]
                or session.get("session_version") != user["session_version"]):
            session.clear()
        else:
            g.user = user
    if (g.user is not None and g.user["must_change_password"]
            and request.endpoint not in GATE_ALLOWED_ENDPOINTS):
        return redirect(url_for("account.change_password"))
    return None


def require_login():
    """Blueprint guard: anonymous -> login page."""
    if g.user is None:
        return redirect(url_for("auth.login"))
    return None


def home_url(user) -> str:
    if user is None:
        return url_for("auth.login")
    if user["role"] == "staff":
        return url_for("staff.dashboard")
    return url_for("garage.prices")


def require_role(role: str):
    """Blueprint guard: anonymous -> login page, wrong role -> 403.

    Each protected blueprint registers this with before_request, so every route
    in it is covered automatically and a new route cannot forget the check.
    """
    if g.user is None:
        return redirect(url_for("auth.login"))
    if g.user["role"] != role:
        abort(403)
    return None


@bp.get("/")
def index():
    return redirect(home_url(g.user))


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user is not None:
        return redirect(home_url(g.user))
    if request.method == "GET":
        return render_template("login.html", email="")

    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    db = get_db()
    now = timefmt.utc_now()
    user = users.get_by_email(db, email)
    ok = False
    if user is None:
        check_password_hash(dummy_hash(), password)  # burn the same time, ignore the result
    elif is_locked(user["locked_until"], now):
        # Still run the real check so a locked account takes as long as any other,
        # but ignore the result. The attempt is not counted and the lock is not extended.
        check_password_hash(user["password_hash"], password)
    elif not check_password_hash(user["password_hash"], password):
        users.record_failed_login(db, user["id"], now)
    else:
        ok = bool(user["is_active"])  # right password on a turned-off login still fails
    if not ok:
        # One message for every failure so the page never reveals which emails exist.
        return render_template("login.html", email=email, error=GENERIC_LOGIN_ERROR), 401

    users.clear_failed_logins(db, user["id"])
    # Clear first: any session id an attacker planted before login is thrown away
    # (prevents session fixation). It also rotates the CSRF token.
    session.clear()
    session["user_id"] = user["id"]
    session["session_version"] = user["session_version"]
    session.permanent = True
    # No "next" parameter on purpose, so there is no open redirect to abuse.
    return redirect(url_for("auth.index"))


@bp.post("/logout")
def logout():
    session.clear()
    flash("Logged out.", "info")
    return redirect(url_for("auth.login"))
