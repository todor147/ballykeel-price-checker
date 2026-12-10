"""Garage blueprint: the price lookup page.

There is exactly one route and it takes no ids. Who the garage is, and which price
level applies, come only from g.user (the login), never from the URL or form.
"""
from flask import Blueprint, g, render_template, request

from ballykeel.core.pricing import LEVEL_LABELS, VAT_PERCENT, add_vat, format_eur, net_price
from ballykeel.data import parts, uploads
from ballykeel.db import get_db
from ballykeel.web.auth import require_role

bp = Blueprint("garage", __name__)

# Guard on the whole blueprint: any route added here later is protected automatically.
bp.before_request(lambda: require_role("garage"))


def _result(row, percent: int, inc_vat: bool) -> dict:
    """Turn a database row into display-ready strings so the template does no maths."""
    stock = row["stock"]
    net = net_price(row["list_price_cents"], percent)
    list_cents = row["list_price_cents"]
    if inc_vat:
        # VAT goes on the rounded net unit price, and on the list price too, so both columns agree.
        net, list_cents = add_vat(net), add_vat(list_cents)
    return {
        "part_number": row["part_number"],
        "description": row["description"],
        "your_price": format_eur(net),
        "list_price": format_eur(list_cents),
        "stock_text": "Out of stock" if stock == 0 else f"{stock} in stock",
        "stock_class": "stock-out" if stock == 0 else "stock-in",
    }


@bp.get("/prices")
def prices():
    # Only "q" and "vat" are read. Anything else in the URL (garage_id, level, ...) is ignored.
    q = parts.normalise_query(request.args.get("q", ""))
    inc_vat = request.args.get("vat") == "inc"  # any other value means ex VAT
    level = g.user["price_level"]
    percent = g.user["discount_percent"]
    last_change = uploads.last_catalogue_change(get_db())

    state = "hint"
    results = []
    more_exist = False
    if len(q) == 1:
        state = "short"
    elif len(q) >= parts.MIN_QUERY_LENGTH:
        rows, more_exist = parts.search_parts(get_db(), q)
        results = [_result(r, percent, inc_vat) for r in rows]
        state = "results" if results else "none"

    return render_template(
        "garage/prices.html",
        q=q,
        state=state,
        results=results,
        more_exist=more_exist,
        words_ignored=parts.words_ignored(q),
        max_terms=parts.MAX_TERMS,
        search_limit=parts.SEARCH_LIMIT,
        level_label=LEVEL_LABELS[level],
        discount=percent,
        inc_vat=inc_vat,
        vat_percent=VAT_PERCENT,
        updated_at=last_change["when"] if last_change else None,
    )
