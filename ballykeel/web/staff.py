"""Staff blueprint: dashboard, upload with preview, confirm, discard, undo, garage levels."""
from flask import (Blueprint, abort, flash, g, redirect, render_template,
                   request, url_for)

from ballykeel.core.catalogue_diff import build_warnings, is_big_price_change, removals_for_mode
from ballykeel.core.csv_import import CsvFileError, parse_parts_csv
from ballykeel.core.pricing import LEVEL_LABELS, LEVELS, format_eur, net_price, parse_rates
from ballykeel.data import garages, parts, rates, uploads
from ballykeel.db import get_db
from ballykeel.web.auth import require_role

bp = Blueprint("staff", __name__, url_prefix="/staff")

# Guard on the whole blueprint: every staff route, present and future, needs the staff role.
bp.before_request(lambda: require_role("staff"))

PREVIEW_ROWS = 200  # each preview table shows at most this many rows
MAX_FILENAME = 200


def _get_upload_or_404(upload_id: int):
    upload = uploads.get_upload(get_db(), upload_id)
    if upload is None:
        abort(404)
    return upload


@bp.get("")
def dashboard():
    db = get_db()
    undo_id = uploads.undoable_upload_id(db)
    return render_template(
        "staff/dashboard.html",
        part_count=parts.count_parts(db),
        last_change=uploads.last_catalogue_change(db),
        pending=uploads.list_uploads(db, limit=10, status="pending"),
        undo_upload=uploads.get_upload(db, undo_id) if undo_id is not None else None,
    )


# ---------- upload ----------

def _upload_form(error=None, mode=None, status=200):
    return render_template("staff/upload.html", error=error, mode=mode), status


@bp.get("/upload")
def upload_form():
    return _upload_form()


@bp.post("/upload")
def upload_post():
    mode = request.form.get("mode", "")
    file = request.files.get("file")
    if file is None or not file.filename:
        return _upload_form("Choose a CSV file to upload.", mode, 400)
    if not file.filename.lower().endswith(".csv"):
        return _upload_form("The file must be a .csv file. In Excel use File > Save As > CSV UTF-8.",
                            mode, 400)
    if mode not in uploads.MODES:
        return _upload_form("Choose Replace or Merge before uploading.", None, 400)
    try:
        parsed = parse_parts_csv(file.read())
    except CsvFileError as exc:
        return _upload_form(str(exc), mode, 400)

    # The filename is only shown on screen (Jinja escapes it); it is never used as a path.
    upload_id = uploads.create_pending_upload(
        get_db(), user_id=g.user["id"], filename=file.filename[:MAX_FILENAME],
        mode=mode, parsed=parsed)
    return redirect(url_for("staff.upload_detail", upload_id=upload_id))


# ---------- history and detail ----------

@bp.get("/uploads")
def upload_history():
    db = get_db()
    return render_template("staff/uploads.html", rows=uploads.list_uploads(db),
                           undo_id=uploads.undoable_upload_id(db))


def _change_rows(changes):
    """Display-ready rows for the 'changed parts' table (first PREVIEW_ROWS only)."""
    out = []
    for c in changes[:PREVIEW_ROWS]:
        old_price, new_price = c.old.list_price_cents, c.new.list_price_cents
        out.append({
            "part_number": c.new.part_number,
            "description_changed": "description" in c.fields,
            "old_description": c.old.description,
            "new_description": c.new.description,
            "price_changed": "list_price" in c.fields,
            "old_price": format_eur(old_price),
            "new_price": format_eur(new_price),
            # Same 50% rule as the warning, so highlighted rows match the warning text.
            "price_big": is_big_price_change(c),
            "stock_changed": "stock" in c.fields,
            "old_stock": c.old.stock,
            "new_stock": c.new.stock,
        })
    return out


def _preview(upload):
    db = get_db()
    # Read the version first; if the catalogue changes while this page is built,
    # confirm will treat it as stale.
    seen_version = uploads.current_version(db)
    upload_id = upload["id"]
    diff = uploads.diff_for_upload(db, upload_id)
    current_count = parts.count_parts(db)

    # The mode radio starts on the mode chosen at upload, unless a redirect carries another.
    mode = request.args.get("mode")
    if mode not in uploads.MODES:
        mode = upload["mode"]

    # Warnings for both modes, so switching the radio never hides one. Warnings that only
    # apply to Replace (the removal count) are labelled so staff know when they matter.
    args = (current_count, upload["data_rows"], upload["skipped_rows"])
    merge_warnings = build_warnings(diff, "merge", *args)
    replace_only = [w for w in build_warnings(diff, "replace", *args) if w not in merge_warnings]
    warnings = merge_warnings + ["If you choose Replace: " + w for w in replace_only]

    return render_template(
        "staff/upload_detail.html",
        upload=upload,
        pending=True,
        notes=[n for n in upload["notes"].split("\n") if n],
        diff=diff,
        mode=mode,
        warnings=warnings,
        removal_count=len(removals_for_mode(diff, "replace")),
        changes=_change_rows(diff.changed),
        skipped=uploads.get_skipped_rows(db, upload_id),
        preview_rows=PREVIEW_ROWS,
        seen_version=seen_version,  # checked again on confirm
    )


@bp.get("/uploads/<int:upload_id>")
def upload_detail(upload_id):
    upload = _get_upload_or_404(upload_id)
    if upload["status"] == "pending":
        return _preview(upload)
    db = get_db()
    return render_template(
        "staff/upload_detail.html",
        upload=upload,
        pending=False,
        notes=[n for n in upload["notes"].split("\n") if n],
        skipped=uploads.get_skipped_rows(db, upload_id),
        preview_rows=PREVIEW_ROWS,
        can_undo=uploads.undoable_upload_id(db) == upload_id,
    )


# ---------- confirm, discard, undo ----------

@bp.post("/uploads/<int:upload_id>/confirm")
def confirm(upload_id):
    db = get_db()
    upload = _get_upload_or_404(upload_id)
    detail = url_for("staff.upload_detail", upload_id=upload_id)

    # 1. Read and check the form fields.
    mode = request.form.get("mode", "")
    if mode not in uploads.MODES:
        abort(400)
    try:
        seen_version = int(request.form.get("seen_version", ""))
    except ValueError:
        abort(400)

    if upload["status"] != "pending":
        flash("This upload was already applied or discarded.", "info")
        return redirect(detail)

    # 2. Work out the warnings for the posted mode. They need the tick box.
    diff = uploads.diff_for_upload(db, upload_id)
    warnings = build_warnings(diff, mode, parts.count_parts(db),
                              upload["data_rows"], upload["skipped_rows"])
    if warnings and not request.form.get("ack_warnings"):
        flash("Read the warnings and tick the box to go ahead, or discard the upload.", "error")
        return redirect(url_for("staff.upload_detail", upload_id=upload_id, mode=mode))

    # 3. Apply. apply_upload re-checks everything inside one transaction.
    try:
        result = uploads.apply_upload(db, upload_id, mode=mode, seen_version=seen_version,
                                      user_id=g.user["id"])
    except uploads.StaleCatalogue as exc:  # 4. someone else changed the catalogue
        flash(str(exc), "error")
        return redirect(url_for("staff.upload_detail", upload_id=upload_id, mode=mode))
    except uploads.UploadNotPending:  # 4. double click, or applied in another tab
        flash("This upload was already applied or discarded.", "info")
        return redirect(detail)

    # 5. Success.
    removed = len(removals_for_mode(result, mode))
    message = (f"Catalogue updated: {len(result.added)} new, {len(result.changed)} changed, "
               f"{removed} removed.")
    # Only promise Undo when it is really available: not if the catalogue was empty before this
    # upload, or if someone else changed it since.
    if uploads.undoable_upload_id(db) == upload_id:
        message += " You can undo this from the dashboard."
    flash(message, "success")
    return redirect(url_for("staff.dashboard"))


@bp.post("/uploads/<int:upload_id>/discard")
def discard(upload_id):
    _get_upload_or_404(upload_id)
    try:
        uploads.discard_upload(get_db(), upload_id, g.user["id"])
    except uploads.UploadNotPending as exc:
        flash(str(exc), "info")
        return redirect(url_for("staff.upload_detail", upload_id=upload_id))
    flash("Upload discarded. The catalogue was not changed.", "success")
    return redirect(url_for("staff.upload_history"))


@bp.post("/uploads/<int:upload_id>/undo")
def undo(upload_id):
    if not request.form.get("confirm_undo"):
        flash("Tick the box to confirm the undo.", "error")
        return redirect(url_for("staff.dashboard"))
    try:
        uploads.rollback_upload(get_db(), upload_id, g.user["id"])
    except uploads.CannotUndo as exc:
        flash(str(exc), "error")
        return redirect(url_for("staff.dashboard"))
    flash(f"Upload {upload_id} undone. The catalogue is back as it was before it.", "success")
    return redirect(url_for("staff.dashboard"))


# ---------- garages and price levels ----------

def _garages_page(status=200):
    db = get_db()
    return render_template(
        "staff/garages.html",
        garages=garages.list_garages(db),
        levels=[(key, LEVEL_LABELS[key], pct) for key, pct in rates.get_rates(db).items()],
        changes=garages.recent_level_changes(db),
    ), status


@bp.get("/garages")
def garages_page():
    return _garages_page()


@bp.post("/garages/<int:garage_id>/level")
def change_garage_level(garage_id):
    level = request.form.get("level", "")
    if level not in LEVELS:
        flash("Choose Bronze, Silver or Gold.", "error")
        return _garages_page(400)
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
    return redirect(url_for("staff.garages_page"))


# ---------- parts search (staff) ----------

@bp.get("/parts")
def parts_page():
    db = get_db()
    q = parts.normalise_query(request.args.get("q", ""))
    current = rates.get_rates(db)
    state = "hint"
    results = []
    more_exist = False
    if len(q) == 1:
        state = "short"
    elif len(q) >= parts.MIN_QUERY_LENGTH:
        rows, more_exist = parts.search_parts(db, q)
        for r in rows:
            stock = r["stock"]
            results.append({
                "part_number": r["part_number"],
                "description": r["description"],
                "stock_text": "Out of stock" if stock == 0 else f"{stock} in stock",
                "list_price": format_eur(r["list_price_cents"]),
                "level_prices": [format_eur(net_price(r["list_price_cents"], current[lv])) for lv in LEVELS],
            })
        state = "results" if results else "none"
    return render_template(
        "staff/parts.html",
        q=q,
        state=state,
        results=results,
        more_exist=more_exist,
        words_ignored=parts.words_ignored(q),
        max_terms=parts.MAX_TERMS,
        search_limit=parts.SEARCH_LIMIT,
        level_headings=[f"{LEVEL_LABELS[lv]} ({current[lv]}%)" for lv in LEVELS],
    )


# ---------- discount rates ----------

def _rates_page(values, errors=(), status=200):
    db = get_db()
    return render_template(
        "staff/rates.html",
        fields=[(lv, LEVEL_LABELS[lv], values[lv]) for lv in LEVELS],
        errors=errors,
        changes=rates.recent_rate_changes(db),
    ), status


@bp.get("/rates")
def rates_page():
    return _rates_page(rates.get_rates(get_db()))


@bp.post("/rates")
def rates_save():
    new, errors = parse_rates(request.form)
    if errors:
        # Show what was typed, not the saved values; nothing has been changed.
        posted = {lv: request.form.get(lv, "") for lv in LEVELS}
        return _rates_page(posted, errors, 400)
    changed = rates.update_rates(get_db(), new, g.user["id"])
    if changed:
        flash("Discount rates saved. " + "; ".join(
            f"{LEVEL_LABELS[lv]} {old}% to {nw}%" for lv, old, nw in changed) + ".", "success")
    else:
        flash("No change", "info")
    return redirect(url_for("staff.rates_page"))
