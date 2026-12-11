"""Self-service account pages: change your own password."""
from flask import Blueprint, current_app, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

from ballykeel.core.accounts import new_password_errors
from ballykeel.data import users
from ballykeel.db import get_db
from ballykeel.web.auth import require_login

bp = Blueprint("account", __name__, url_prefix="/account")

# Guard on the whole blueprint: every account route needs a logged-in user.
bp.before_request(require_login)


def _form(errors=(), status=200):
    return render_template("account/password.html", errors=errors,
                           must_change=bool(g.user["must_change_password"])), status


@bp.route("/password", methods=["GET", "POST"])
def change_password():
    # One endpoint for both methods: the must-change gate allows exactly "account.change_password".
    if request.method != "POST":
        return _form()
    db = get_db()
    current = request.form.get("current_password", "")
    new = request.form.get("new_password", "")
    confirm = request.form.get("confirm_password", "")
    row = users.get_by_id(db, g.user["id"])
    # A wrong current password here is not counted toward the login lockout (the user is already in).
    if not check_password_hash(row["password_hash"], current):
        return _form(["Your current password is not right."], 400)
    errors = new_password_errors(current, new, confirm)
    if errors:
        return _form(errors, 400)
    users.set_password(db, g.user["id"], new, hash_method=current_app.config["PASSWORD_HASH_METHOD"],
                       must_change=False)
    # set_password bumped session_version; start a fresh session for this browser with the new one.
    fresh = users.get_by_id(db, g.user["id"])
    session.clear()
    session["user_id"] = fresh["id"]
    session["session_version"] = fresh["session_version"]
    session.permanent = True
    flash("Your password has been changed.", "success")
    return redirect(url_for("auth.index"))
