"""Pure comparison of an incoming parts file against the current catalogue.

No Flask and no SQL. The diff is the same for both upload modes; only the
list of removals differs (see removals_for_mode).
"""
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from ballykeel.core.pricing import format_eur

REMOVAL_WARN_FRACTION = 0.20
PRICE_CHANGE_WARN_FRACTION = 0.50
SKIPPED_WARN_FRACTION = 0.50
MAX_PRICE_EXAMPLES = 5


@dataclass(frozen=True)
class Part:
    part_number: str
    description: str
    list_price_cents: int
    stock: int


@dataclass(frozen=True)
class PartChange:
    old: Part
    new: Part
    fields: tuple[str, ...]  # subset of ("description", "list_price", "stock")


@dataclass
class CatalogueDiff:
    added: list[Part]
    changed: list[PartChange]
    unchanged_count: int
    not_in_file: list[Part]  # would be removed in replace mode
    kept_because_skipped: list[Part]  # absent from valid rows but named in a skipped row


def compute_diff(current: dict[str, Part], incoming: list[Part],
                 skipped_part_numbers: set[str]) -> CatalogueDiff:
    """Compare incoming parts with the current catalogue (keyed by part number)."""
    added: list[Part] = []
    changed: list[PartChange] = []
    unchanged_count = 0
    incoming_numbers = set()

    for new in incoming:
        incoming_numbers.add(new.part_number)
        old = current.get(new.part_number)
        if old is None:
            added.append(new)
            continue
        fields = []
        if old.description != new.description:
            fields.append("description")
        if old.list_price_cents != new.list_price_cents:
            fields.append("list_price")
        if old.stock != new.stock:
            fields.append("stock")
        if fields:
            changed.append(PartChange(old=old, new=new, fields=tuple(fields)))
        else:
            unchanged_count += 1

    not_in_file: list[Part] = []
    kept_because_skipped: list[Part] = []
    for part_number in sorted(current):
        if part_number in incoming_numbers:
            continue
        # A part named in a skipped row is kept so one typo can't delete it.
        if part_number in skipped_part_numbers:
            kept_because_skipped.append(current[part_number])
        else:
            not_in_file.append(current[part_number])

    return CatalogueDiff(added, changed, unchanged_count, not_in_file, kept_because_skipped)


def removals_for_mode(diff: CatalogueDiff, mode: str) -> list[Part]:
    """Replace removes parts not in the file; merge removes nothing."""
    return list(diff.not_in_file) if mode == "replace" else []


def is_big_price_change(change: PartChange) -> bool:
    """True when the price moved by more than 50% of the old price."""
    old_price = change.old.list_price_cents
    new_price = change.new.list_price_cents
    return old_price > 0 and abs(new_price - old_price) / old_price > PRICE_CHANGE_WARN_FRACTION


def build_warnings(diff: CatalogueDiff, mode: str, current_count: int,
                   data_rows: int, skipped_count: int) -> list[str]:
    """Plain-English warnings that staff must acknowledge before confirming."""
    warnings: list[str] = []

    removals = removals_for_mode(diff, mode)
    if current_count > 0 and len(removals) / current_count > REMOVAL_WARN_FRACTION:
        # Half up (round() would give 20 for 41 of 200, which is 20.5).
        pct = int((Decimal(len(removals) * 100) / Decimal(current_count)).to_integral_value(ROUND_HALF_UP))
        warnings.append(f"This will remove {len(removals)} of {current_count} parts ({pct}%).")

    big = [c for c in diff.changed if is_big_price_change(c)]
    if big:
        examples = ", ".join(
            f"{c.new.part_number} {format_eur(c.old.list_price_cents)} -> "
            f"{format_eur(c.new.list_price_cents)}"
            for c in big[:MAX_PRICE_EXAMPLES]
        )
        noun = "part changes" if len(big) == 1 else "parts change"
        warnings.append(f"{len(big)} {noun} price by more than 50%, e.g. {examples}")

    if data_rows > 0 and skipped_count / data_rows > SKIPPED_WARN_FRACTION:
        warnings.append("More than half the rows in this file were skipped.")

    return warnings
