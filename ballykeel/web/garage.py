"""Garage blueprint: the price lookup page.

There is exactly one route and it takes no ids. Who the garage is, and which price
level applies, come only from g.user (the login), never from the URL or form.
"""
from flask import Blueprint, g, render_template, request

from ballykeel.core.pricing import LEVEL_LABELS, discount_percent, format_eur, price_for_level
from ballykeel.data import parts, uploads
from ballykeel.db import get_db
from ballykeel.web.auth import require_role

bp = Blueprint("garage", __name__)

# Guard on the whole blueprint: any route added here later is protected automatically.
bp.before_request(lambda: require_role("garage"))


def _result(row, level: str) -> dict:
    """Turn a database row into display-ready strings so the template does no maths."""
    stock = row["stock"]
    return {
        "part_number": row["part_number"],
        "description": row["description"],
        "your_price": format_eur(price_for_level(row["list_price_cents"], level)),
        "list_price": format_eur(row["list_price_cents"]),
        "stock_text": "Out of stock" if stock == 0 else f"{stock} in stock",
        "stock_class": "stock-out" if stock == 0 else "stock-in",
    }


@bp.get("/prices")
def prices():
    # Only "q" is read. Anything else in the URL (garage_id, level, ...) is ignored.
    q = parts.normalise_query(request.args.get("q", ""))
    level = g.user["price_level"]
    last_change = uploads.last_catalogue_change(get_db())

    state = "hint"
    results = []
    more_exist = False
    if len(q) == 1:
        state = "short"
    elif len(q) >= parts.MIN_QUERY_LENGTH:
        rows, more_exist = parts.search_parts(get_db(), q)
        results = [_result(r, level) for r in rows]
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
        discount=discount_percent(level),
        updated_at=last_change["when"] if last_change else None,
    )
