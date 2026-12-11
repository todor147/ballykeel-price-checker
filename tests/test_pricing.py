"""Pure tests for core/pricing.py (P1 to P5 in docs/PLAN.md part 1 section 8, P6 to P9 in docs/PLAN.md part 2)."""
import pytest

from ballykeel.core.pricing import DEFAULT_RATES, add_vat, format_eur, net_price, parse_rates

# (list cents, bronze, silver, gold) from docs/PLAN.md part 1 section 3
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
    assert net_price(list_cents, DEFAULT_RATES["bronze"]) == bronze
    assert net_price(list_cents, DEFAULT_RATES["silver"]) == silver
    assert net_price(list_cents, DEFAULT_RATES["gold"]) == gold


def test_p2_float_trap():
    # round(39.90 * 0.85, 2) gives 33.91 with floats; the right answer is 33.92.
    assert net_price(3990, DEFAULT_RATES["silver"]) == 3392


def test_p3_half_up_at_exactly_half():
    assert net_price(4850, DEFAULT_RATES["silver"]) == 4123  # 4122.5 rounds up
    assert net_price(5, DEFAULT_RATES["bronze"]) == 5  # 4.5 rounds up


def test_p4_percent_out_of_range_raises():
    with pytest.raises(ValueError):
        net_price(1000, 101)
    with pytest.raises(ValueError):
        net_price(1000, -1)


@pytest.mark.parametrize("cents,text", [(1, "€0.01"), (4850, "€48.50"), (485000, "€4,850.00")])
def test_p5_format_eur(cents, text):
    assert format_eur(cents) == text


@pytest.mark.parametrize("net,inc", [(4365, 5369), (4123, 5071), (3880, 4772), (4850, 5966), (1, 1), (5, 6)])
def test_p6_add_vat(net, inc):
    assert add_vat(net) == inc


def test_p7_vat_float_traps():
    # 1.50 * 1.23 = 1.845 and 3.50 * 1.23 = 4.305 are both exact halves that must round up.
    assert add_vat(150) == 185
    assert add_vat(350) == 431


def test_p8_vat_goes_on_the_rounded_net():
    # Rounding once from the list price would give 115; the net is rounded first.
    assert add_vat(net_price(104, 10)) == 116


def form(bronze="10", silver="15", gold="20"):
    return {"bronze": bronze, "silver": silver, "gold": gold}


def test_p9_parse_rates_valid_and_trimmed():
    assert parse_rates(form()) == ({"bronze": 10, "silver": 15, "gold": 20}, [])
    rates, errors = parse_rates(form(silver=" 12 "))
    assert errors == [] and rates["silver"] == 12


@pytest.mark.parametrize("bad", ["", "abc", "12.5", "-1", "51"])
def test_p9_parse_rates_bad_field(bad):
    _rates, errors = parse_rates(form(silver=bad))
    assert errors == ["Silver: enter a whole number from 0 to 50."]


def test_p9_parse_rates_order_and_bounds():
    _rates, errors = parse_rates(form(bronze="20", silver="15", gold="25"))
    assert errors == ["Silver must be at least Bronze, and Gold at least Silver."]
    _rates, errors = parse_rates(form(bronze="10", silver="30", gold="25"))
    assert errors == ["Silver must be at least Bronze, and Gold at least Silver."]
    assert parse_rates(form("12", "12", "12"))[1] == []  # equal is allowed
    assert parse_rates(form("0", "25", "50")) == ({"bronze": 0, "silver": 25, "gold": 50}, [])


@pytest.mark.parametrize("bad", ["\u0661\u0662", "\uff11\uff12", "\u0665"])
def test_p9_parse_rates_refuses_unicode_digits(bad):
    # int() would accept these, so the check must be ASCII only (VA2).
    assert parse_rates(form(silver=bad))[1] == ["Silver: enter a whole number from 0 to 50."]


@pytest.mark.parametrize("field", ["bronze", "gold"])
@pytest.mark.parametrize("bad", ["", "abc", "12.5", "-1", "51"])
def test_p9_parse_rates_bad_bronze_and_gold(field, bad):
    _rates, errors = parse_rates(form(**{field: bad}))
    assert errors == [f"{field.capitalize()}: enter a whole number from 0 to 50."]


def test_net_price_must_stay_decimal_because_a_float_discount_is_wrong_for_1075_at_6():
    """Float trap: 1075 cents at 6% off is exactly 1010.5, which rounds half up to 1011.

    In floating point 1075 * (94 / 100) is 1010.4999999999999, so a float version would round
    down to 1010 and be a cent out. net_price works in Decimal, so it must give 1011.
    """
    assert 1075 * (94 / 100) < 1010.5  # the trap is real on this machine
    assert round(1075 * (94 / 100)) == 1010  # what a float version would answer
    assert net_price(1075, 6) == 1011
