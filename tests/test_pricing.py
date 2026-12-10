"""Pure tests for core/pricing.py (P1 to P5 in PLAN.md section 8)."""
import pytest

from ballykeel.core.pricing import discount_percent, format_eur, price_for_level

# (list cents, bronze, silver, gold) from PLAN.md section 3
TABLE = [
    (4850, 4365, 4123, 3880),
    (995, 896, 846, 796),
    (11200, 10080, 9520, 8960),
    (1420, 1278, 1207, 1136),
    (26500, 23850, 22525, 21200),
    (3990, 3591, 3392, 3192),
    (1, 1, 1, 1),
    (5, 5, 4, 4),
]


@pytest.mark.parametrize("list_cents,bronze,silver,gold", TABLE)
def test_p1_price_table(list_cents, bronze, silver, gold):
    assert price_for_level(list_cents, "bronze") == bronze
    assert price_for_level(list_cents, "silver") == silver
    assert price_for_level(list_cents, "gold") == gold


def test_p2_float_trap():
    # round(39.90 * 0.85, 2) gives 33.91 with floats; the right answer is 33.92.
    assert price_for_level(3990, "silver") == 3392


def test_p3_half_up_at_exactly_half():
    assert price_for_level(4850, "silver") == 4123  # 4122.5 rounds up
    assert price_for_level(5, "bronze") == 5  # 4.5 rounds up


def test_p4_unknown_level_raises():
    with pytest.raises(ValueError):
        price_for_level(1000, "platinum")
    with pytest.raises(ValueError):
        discount_percent("")


@pytest.mark.parametrize("cents,text", [(1, "€0.01"), (4850, "€48.50"), (485000, "€4,850.00")])
def test_p5_format_eur(cents, text):
    assert format_eur(cents) == text
