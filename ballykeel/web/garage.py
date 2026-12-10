"""Garage blueprint. Placeholder for step 4; the real /prices page arrives in step 5."""
from flask import Blueprint

from ballykeel.web.auth import require_role

bp = Blueprint("garage", __name__)
bp.before_request(lambda: require_role("garage"))


@bp.get("/prices")
def prices():
    return "Prices coming soon."
