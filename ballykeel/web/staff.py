"""Staff blueprint: dashboard, upload with preview, confirm, discard, restore, parts, rates."""
from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template,
                   request, url_for)

from ballykeel.core.catalogue_diff import build_warnings, is_big_price_change, removals_for_mode
from ballykeel.core.csv_import import CsvFileError, parse_parts_csv
from ballykeel.core.pricing import LEVEL_LABELS, LEVELS, format_eur, net_price, parse_rates
from ballykeel.data import parts, rates, uploads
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
    rows = uploads.list_uploads(db)
    # Applied uploads either offer a restore link or say they can't be restored.
    restorable = {u["id"]: uploads.restore_blocker(u) is None for u in rows if u["status"] == "applied"}
    return render_template("staff/uploads.html", rows=rows, restorable=restorable)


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

    # One confirm form per mode, so the tick box sits next to the button it belongs to.
    # The mode chosen at upload comes first and is highlighted.
    args = (current_count, upload["data_rows"], upload["skipped_rows"])
    removal_count = len(removals_for_mode(diff, "replace"))
    options = {
        "merge": {
            "mode": "merge", "label": "Merge", "button": "Apply as Merge",
            "outcome": f"Parts not in this file ({removal_count}) stay as they are.",
        },
        "replace": {
            "mode": "replace", "label": "Replace", "button": "Apply as Replace",
            "outcome": f"{removal_count} part{'' if removal_count == 1 else 's'} not in this file will be removed.",
        },
    }
    for opt in options.values():
        opt["warnings"] = build_warnings(diff, opt["mode"], *args)
    order = ["replace", "merge"] if upload["mode"] == "replace" else ["merge", "replace"]
    options = [options[m] for m in order]

    # Top panel: every warning from either mode, replace-only ones labelled.
    merge_warnings = build_warnings(diff, "merge", *args)
    replace_only = [w for w in build_warnings(diff, "replace", *args) if w not in merge_warnings]
    warnings = merge_warnings + ["If you choose Replace: " + w for w in replace_only]

    return render_template(
        "staff/upload_detail.html",
        upload=upload,
        pending=True,
        notes=[n for n in upload["notes"].split("\n") if n],
        diff=diff,
        options=options,
        warnings=warnings,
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
        restore_blocker=uploads.restore_blocker(upload) if upload["status"] == "applied" else None,
    )


# ---------- confirm, discard, restore ----------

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
        return redirect(detail)

    # 3. Apply. apply_upload re-checks everything inside one transaction.
    try:
        result = uploads.apply_upload(db, upload_id, mode=mode, seen_version=seen_version,
                                      user_id=g.user["id"],
                                      keep_snapshots=current_app.config["SNAPSHOT_KEEP"])
    except uploads.StaleCatalogue as exc:  # 4. someone else changed the catalogue
        flash(str(exc), "error")
        return redirect(detail)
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


@bp.get("/uploads/<int:upload_id>/restore")
def restore_page(upload_id):
    db = get_db()
    upload = _get_upload_or_404(upload_id)
    blocker = uploads.restore_blocker(upload)
    if blocker:
        return render_template("staff/restore.html", upload=upload, blocker=blocker)
    # Read the version first; a change while this page is built makes the POST stale.
    seen_version = uploads.current_version(db)
    diff = uploads.restore_preview(db, upload_id)
    parts_now = parts.count_parts(db)
    return render_template(
        "staff/restore.html",
        upload=upload,
        blocker=None,
        seen_version=seen_version,
        parts_now=parts_now,
        parts_after=parts_now + len(diff.added) - len(diff.not_in_file),
        brought_back=len(diff.added),
        changed_back=len(diff.changed),
        removed=len(diff.not_in_file),
        affected=[uploads.get_upload(db, i) for i in uploads.uploads_rolled_back_by(db, upload_id)],
    )


@bp.post("/uploads/<int:upload_id>/restore")
def restore_post(upload_id):
    _get_upload_or_404(upload_id)
    page = url_for("staff.restore_page", upload_id=upload_id)
    try:
        seen_version = int(request.form.get("seen_version", ""))
    except ValueError:
        abort(400)
    if not request.form.get("confirm_restore"):
        flash("Tick the box to confirm the restore.", "error")
        return redirect(page)
    try:
        ids = uploads.restore_before(get_db(), upload_id, seen_version=seen_version,
                                     user_id=g.user["id"])
    except (uploads.StaleCatalogue, uploads.CannotRestore) as exc:
        flash(str(exc), "error")
        return redirect(page)
    flash(f"Catalogue restored to how it was before upload {upload_id}. "
          f"Uploads rolled back: {', '.join(str(i) for i in ids)}.", "success")
    return redirect(url_for("staff.dashboard"))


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
