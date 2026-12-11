"""Staff garage accounts: list, price levels, new garage, manage a login."""
from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for

from ballykeel import timefmt
from ballykeel.core.accounts import account_status, clean_garage_fields, generate_temp_password, is_locked
from ballykeel.core.pricing import LEVEL_LABELS, LEVELS
from ballykeel.data import accounts, garages, rates
from ballykeel.db import get_db
from ballykeel.web.auth import require_role

bp = Blueprint("staff_garages", __name__, url_prefix="/staff/garages")

# Guard on the whole blueprint: every route here needs the staff role.
bp.before_request(lambda: require_role("staff"))

EVENT_LABELS = {
    "created": "Login created",
    "details_changed": "Details changed",
    "disabled": "Login turned off",
    "enabled": "Login turned on",
    "unlocked": "Unlocked",
    "password_reset": "Password reset",
}


def _levels(db):
    return [(key, LEVEL_LABELS[key], pct) for key, pct in rates.get_rates(db).items()]


def _row(acct, now):
    """Add display fields (status text, lock flag) to an account row."""
    row = dict(acct)
    row["status"] = account_status(acct["is_active"], acct["locked_until"], now)
    row["locked"] = is_locked(acct["locked_until"], now)
    return row


def _list_page(status=200):
    db = get_db()
    now = timefmt.utc_now()
    return render_template(
        "staff/garages.html",
        garages=[_row(a, now) for a in accounts.list_garage_accounts(db)],
        levels=_levels(db),
        changes=garages.recent_level_changes(db),
    ), status


def _get_account_or_404(garage_id):
    acct = accounts.get_garage_account(get_db(), garage_id)
    if acct is None or acct["user_id"] is None:
        abort(404)
    return acct


@bp.get("")
def garages_page():
    return _list_page()


@bp.post("/<int:garage_id>/level")
def change_garage_level(garage_id):
    level = request.form.get("level", "")
    if level not in LEVELS:
        flash("Choose Bronze, Silver or Gold.", "error")
        return _list_page(400)
    garage = garages.get_garage(get_db(), garage_id)
    if garage is None:
        abort(404)
    # change_level writes the new level and the audit row together in one transaction.
    # It returns the level the garage had before, or None if nothing changed.
    old_level = garages.change_level(get_db(), garage_id, level, g.user["id"])
    if old_level is not None:
        flash(f"{garage['name']} moved from {LEVEL_LABELS[old_level]} to {LEVEL_LABELS[level]}",
              "success")
    else:
        flash("No change", "info")
    return redirect(url_for("staff_garages.garages_page"))


# ---------- new garage ----------

def _new_page(values, errors=(), status=200):
    return render_template("staff/garage_new.html", values=values, errors=errors,
                           levels=_levels(get_db())), status


@bp.route("/new", methods=["GET", "POST"])
def garage_new():
    if request.method != "POST":
        return _new_page({})
    values, errors = clean_garage_fields(request.form, new_account=True)
    if errors:
        return _new_page(values, errors, 400)
    password = generate_temp_password()
    try:
        accounts.create_garage_account(
            get_db(), account_code=values["account_code"], name=values["name"], town=values["town"],
            price_level=values["price_level"], email=values["email"], password=password,
            hash_method=current_app.config["PASSWORD_HASH_METHOD"], staff_id=g.user["id"])
    except accounts.AccountError as exc:
        return _new_page(values, [str(exc)], 400)
    # The password is shown only in this response: not flashed, not kept in the session or the DB.
    return render_template("staff/temp_password.html", email=values["email"], name=values["name"],
                           password=password, heading="Garage added")


# ---------- manage one garage ----------

def _manage_page(garage_id, values=None, errors=(), status=200):
    db = get_db()
    acct = _get_account_or_404(garage_id)
    row = _row(acct, timefmt.utc_now())
    if values is None:
        values = {"name": acct["name"], "town": acct["town"], "email": acct["email"]}
    return render_template(
        "staff/garage_manage.html", acct=row, values=values, errors=errors,
        show_unlock=row["locked"] or acct["failed_logins"] > 0,
        events=accounts.recent_account_events(db, garage_id), event_labels=EVENT_LABELS,
    ), status


@bp.get("/<int:garage_id>")
def garage_manage(garage_id):
    return _manage_page(garage_id)


@bp.post("/<int:garage_id>/details")
def garage_details(garage_id):
    _get_account_or_404(garage_id)
    values, errors = clean_garage_fields(request.form, new_account=False)
    if errors:
        return _manage_page(garage_id, values, errors, 400)
    try:
        changes = accounts.update_garage_details(
            get_db(), garage_id, name=values["name"], town=values["town"], email=values["email"],
            staff_id=g.user["id"])
    except accounts.AccountError as exc:
        return _manage_page(garage_id, values, [str(exc)], 400)
    if changes:
        flash(f"Details saved for {values['name']}.", "success")
    else:
        flash("No change", "info")
    return redirect(url_for("staff_garages.garage_manage", garage_id=garage_id))


@bp.post("/<int:garage_id>/disable")
def garage_disable(garage_id):
    acct = _get_account_or_404(garage_id)
    if accounts.set_login_active(get_db(), garage_id, False, g.user["id"]):
        flash(f"Login turned off for {acct['name']}. They are logged out on their next click.", "success")
    else:
        flash("No change", "info")
    return redirect(url_for("staff_garages.garage_manage", garage_id=garage_id))


@bp.post("/<int:garage_id>/enable")
def garage_enable(garage_id):
    acct = _get_account_or_404(garage_id)
    if accounts.set_login_active(get_db(), garage_id, True, g.user["id"]):
        flash(f"Login turned on for {acct['name']}.", "success")
    else:
        flash("No change", "info")
    return redirect(url_for("staff_garages.garage_manage", garage_id=garage_id))


@bp.post("/<int:garage_id>/unlock")
def garage_unlock(garage_id):
    acct = _get_account_or_404(garage_id)
    if accounts.unlock_login(get_db(), garage_id, g.user["id"]):
        flash(f"{acct['name']} can log in again.", "success")
    else:
        flash("This account was not locked.", "info")
    return redirect(url_for("staff_garages.garage_manage", garage_id=garage_id))


@bp.post("/<int:garage_id>/reset-password")
def garage_reset_password(garage_id):
    acct = _get_account_or_404(garage_id)
    if not request.form.get("confirm_reset"):
        flash("Tick the box to confirm the reset.", "error")
        return redirect(url_for("staff_garages.garage_manage", garage_id=garage_id))
    password = generate_temp_password()
    accounts.reset_login_password(get_db(), garage_id, password,
                                  current_app.config["PASSWORD_HASH_METHOD"], g.user["id"])
    return render_template("staff/temp_password.html", email=acct["email"], name=acct["name"],
                           password=password, heading="Password reset")
