"""Pure pricing rules. No Flask, no SQL, no floats: money is integer cents."""
import re
from collections.abc import Mapping
from decimal import ROUND_HALF_UP, Decimal

LEVELS = ("bronze", "silver", "gold")
LEVEL_LABELS = {"bronze": "Bronze", "silver": "Silver", "gold": "Gold"}
# Must equal the seed rows in schema.sql. The live rates are in the discount_rates table.
DEFAULT_RATES = {"bronze": 10, "silver": 15, "gold": 20}
MIN_RATE, MAX_RATE = 0, 50
VAT_PERCENT = 23  # Irish standard rate

_WHOLE_NUMBER = re.compile(r"^[0-9]{1,2}$")


def _round_half_up(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def net_price(list_price_cents: int, percent_off: int) -> int:
    """Discount the unit list price, then round half up to the nearest cent."""
    if not 0 <= percent_off <= 100:
        raise ValueError(f"Percent off must be 0 to 100, got {percent_off!r}")
    # Decimal (not float) so 39.90 at 15% off is exactly 33.915 and rounds up.
    return _round_half_up(Decimal(list_price_cents) * (Decimal(100 - percent_off) / Decimal(100)))


def add_vat(net_cents: int, vat_percent: int = VAT_PERCENT) -> int:
    """Add VAT to an already rounded net price, rounding half up to the cent again."""
    return _round_half_up(Decimal(net_cents) * (Decimal(100 + vat_percent) / Decimal(100)))


def parse_rates(form: Mapping[str, str]) -> tuple[dict[str, int], list[str]]:
    """Read the three rate fields from a form. Returns (rates, error messages)."""
    rates: dict[str, int] = {}
    errors: list[str] = []
    for level in LEVELS:
        raw = (form.get(level) or "").strip()
        if _WHOLE_NUMBER.match(raw) and MIN_RATE <= int(raw) <= MAX_RATE:
            rates[level] = int(raw)
        else:
            errors.append(f"{LEVEL_LABELS[level]}: enter a whole number from {MIN_RATE} to {MAX_RATE}.")
    if errors:
        return rates, errors
    if not rates["bronze"] <= rates["silver"] <= rates["gold"]:
        errors.append("Silver must be at least Bronze, and Gold at least Silver.")
    return rates, errors


def format_eur(cents: int) -> str:
    """Format integer cents for display: 485000 -> '€4,850.00'."""
    euros, rem = divmod(cents, 100)
    return f"€{euros:,}.{rem:02d}"
