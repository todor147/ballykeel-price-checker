"""Pure pricing rules. No Flask, no SQL, no floats: money is integer cents."""
from decimal import ROUND_HALF_UP, Decimal

# Percent taken off the list price for each trade level.
LEVELS: dict[str, int] = {"bronze": 10, "silver": 15, "gold": 20}
LEVEL_LABELS = {"bronze": "Bronze", "silver": "Silver", "gold": "Gold"}


def discount_percent(level: str) -> int:
    """Return the discount percent for a level, or raise ValueError if unknown."""
    try:
        return LEVELS[level]
    except KeyError:
        raise ValueError(f"Unknown price level: {level!r}") from None


def price_for_level(list_price_cents: int, level: str) -> int:
    """Discount the unit list price, then round half up to the nearest cent."""
    pct = discount_percent(level)
    # Decimal (not float) so 39.90 at 15% off is exactly 33.915 and rounds up.
    net = Decimal(list_price_cents) * (Decimal(100 - pct) / Decimal(100))
    return int(net.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def format_eur(cents: int) -> str:
    """Format integer cents for display: 485000 -> '€4,850.00'."""
    euros, rem = divmod(cents, 100)
    return f"€{euros:,}.{rem:02d}"
