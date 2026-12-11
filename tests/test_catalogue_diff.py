"""Pure tests for core/catalogue_diff.py (D1 to D4 in docs/PLAN.md part 1 section 8)."""
from ballykeel.core.catalogue_diff import (
    Part,
    build_warnings,
    compute_diff,
    removals_for_mode,
)


def P(pn, desc="Thing", price=1000, stock=5):
    return Part(pn, desc, price, stock)


def catalogue(*parts):
    return {p.part_number: p for p in parts}


def numbers(parts):
    return [p.part_number for p in parts]


def test_d1_classification():
    current = catalogue(P("SAME"), P("PRICE", price=1000), P("STOCK", stock=5),
                        P("DESC", desc="Old"), P("GONE"), P("MANY", price=100, stock=1))
    incoming = [P("SAME"), P("PRICE", price=1200), P("STOCK", stock=0),
                P("DESC", desc="New"), P("NEW"), P("MANY", price=200, stock=2)]
    diff = compute_diff(current, incoming, set())

    assert numbers(diff.added) == ["NEW"]
    assert diff.unchanged_count == 1
    assert numbers(diff.not_in_file) == ["GONE"]
    fields = {c.new.part_number: c.fields for c in diff.changed}
    assert fields == {
        "PRICE": ("list_price",),
        "STOCK": ("stock",),
        "DESC": ("description",),
        "MANY": ("list_price", "stock"),
    }
    price_change = next(c for c in diff.changed if c.new.part_number == "PRICE")
    assert price_change.old.list_price_cents == 1000 and price_change.new.list_price_cents == 1200


def test_d2_skipped_part_is_kept_not_removed():
    current = catalogue(P("A"), P("B"), P("C"))
    diff = compute_diff(current, [P("A")], {"B"})
    assert numbers(diff.kept_because_skipped) == ["B"]
    assert numbers(diff.not_in_file) == ["C"]


def test_d3_removals_for_mode():
    diff = compute_diff(catalogue(P("A"), P("B")), [P("A")], set())
    assert removals_for_mode(diff, "merge") == []
    assert numbers(removals_for_mode(diff, "replace")) == ["B"]


def removal_warnings(removed, total, mode):
    """Build a catalogue of `total` parts where `removed` are missing from the file."""
    current = catalogue(*[P(f"P{i}") for i in range(total)])
    incoming = [P(f"P{i}") for i in range(removed, total)]
    diff = compute_diff(current, incoming, set())
    return build_warnings(diff, mode, total, data_rows=len(incoming), skipped_count=0)


def test_d4_removal_threshold_replace_only():
    assert removal_warnings(20, 100, "replace") == []  # exactly 20% is not over
    assert removal_warnings(19, 100, "replace") == []  # just under
    assert removal_warnings(21, 100, "replace") == ["This will remove 21 of 100 parts (21%)."]
    assert removal_warnings(50, 100, "merge") == []  # merge never removes


def test_d4_price_change_over_50_percent_up_and_down():
    current = catalogue(P("UP", price=4850), P("DOWN", price=10000), P("OK", price=1000))
    incoming = [P("UP", price=485000), P("DOWN", price=4000), P("OK", price=1500)]
    diff = compute_diff(current, incoming, set())
    warnings = build_warnings(diff, "merge", 3, data_rows=3, skipped_count=0)
    assert len(warnings) == 1
    assert warnings[0].startswith("2 parts change price by more than 50%, e.g. ")
    assert "UP €48.50 -> €4,850.00" in warnings[0]
    assert "DOWN €100.00 -> €40.00" in warnings[0]
    assert "OK" not in warnings[0]  # exactly 50% is not over


def test_d4_price_examples_limited_to_five():
    current = catalogue(*[P(f"P{i}", price=100) for i in range(8)])
    incoming = [P(f"P{i}", price=1000) for i in range(8)]
    diff = compute_diff(current, incoming, set())
    (warning,) = build_warnings(diff, "merge", 8, data_rows=8, skipped_count=0)
    assert warning.startswith("8 parts change price by more than 50%")
    assert warning.count("->") == 5


def test_d4_skipped_over_half():
    diff = compute_diff(catalogue(P("A")), [P("A")], set())
    assert build_warnings(diff, "merge", 1, data_rows=10, skipped_count=5) == []
    assert build_warnings(diff, "merge", 1, data_rows=10, skipped_count=6) == [
        "More than half the rows in this file were skipped."
    ]


def test_d4_no_warnings_for_normal_update():
    current = catalogue(P("A", price=1000), P("B", price=2000))
    incoming = [P("A", price=1100), P("B", price=2000, stock=9)]
    diff = compute_diff(current, incoming, set())
    assert build_warnings(diff, "replace", 2, data_rows=2, skipped_count=0) == []


def test_d4_empty_catalogue_has_no_removal_warning():
    diff = compute_diff({}, [P("A"), P("B")], set())
    assert build_warnings(diff, "replace", 0, data_rows=2, skipped_count=0) == []


def test_gd4_removal_percentage_rounds_half_up():
    # 41 of 200 is exactly 20.5%. Python's round() gives 20 (banker's rounding); the page must say 21.
    current = catalogue(*(P(f"P{i:03d}") for i in range(200)))
    diff = compute_diff(current, [P(f"P{i:03d}") for i in range(41, 200)], set())
    assert len(diff.not_in_file) == 41
    assert build_warnings(diff, "replace", 200, data_rows=159, skipped_count=0) == [
        "This will remove 41 of 200 parts (21%)."
    ]
    # 3 of 8 is 37.5%: half up gives 38 (round() would give 38 too, but 5 of 8 = 62.5% gives 62 with round()).
    current = catalogue(*(P(f"Q{i}") for i in range(8)))
    diff = compute_diff(current, [P("Q0"), P("Q1"), P("Q2")], set())
    assert build_warnings(diff, "replace", 8, data_rows=3, skipped_count=0) == [
        "This will remove 5 of 8 parts (63%)."
    ]
