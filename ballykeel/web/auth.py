"""Login, logout, home redirect, and the role guards the other blueprints use."""
from flask import (Blueprint, abort, flash, g, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from ballykeel.data import users
from ballykeel.db import get_db

bp = Blueprint("auth", __name__)

# Computed once at import. When the email is unknown we still check a password
# against this, so "no such user" takes about as long as "wrong password" and
# an attacker cannot tell which emails exist by timing the response.
DUMMY_HASH = generate_password_hash("not-a-real-password")

GENERIC_LOGIN_ERROR = "Email or password is incorrect."


@bp.before_app_request
def load_logged_in_user():
    """Runs before every request. Puts the current user (or None) on g.user."""
    user_id = session.get("user_id")
    g.user = None
    if user_id is not None:
        g.user = users.get_session_user(get_db(), user_id)
        if g.user is None:
            # The id in the cookie no longer matches a user, so drop the stale session.
            session.clear()


def home_url(user) -> str:
    if user is None:
        return url_for("auth.login")
    if user["role"] == "staff":
        return "/staff"  # the staff blueprint arrives in a later step
    return url_for("garage.prices")


def require_login():
    """Blueprint guard: send anonymous visitors to the login page."""
    if g.user is None:
        return redirect(url_for("auth.login"))
    return None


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
    user = users.get_by_email(get_db(), email)
    if user is None:
        check_password_hash(DUMMY_HASH, password)  # burn the same time, ignore the result
        ok = False
    else:
        ok = check_password_hash(user["password_hash"], password)
    if not ok:
        # One message for both cases so the page never reveals which emails exist.
        return render_template("login.html", email=email, error=GENERIC_LOGIN_ERROR), 401

    # Clear first: any session id an attacker planted before login is thrown away
    # (prevents session fixation). It also rotates the CSRF token.
    session.clear()
    session["user_id"] = user["id"]
    session.permanent = True
    # No "next" parameter on purpose, so there is no open redirect to abuse.
    return redirect(url_for("auth.index"))


@bp.post("/logout")
def logout():
    session.clear()
    flash("Logged out.", "info")
    return redirect(url_for("auth.login"))
