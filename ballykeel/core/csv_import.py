"""Pure CSV parsing and validation for parts price files.

No Flask and no SQL here. Money is handled as Decimal and returned as
integer cents. File-level problems raise CsvFileError (the whole file is
rejected); row-level problems are collected as SkippedRow and the rest of
the file carries on.
"""
import csv
import io
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import NamedTuple

from ballykeel.core.pricing import format_eur

REQUIRED_COLUMNS = ("part_number", "description", "list_price", "stock")
MAX_DATA_ROWS = 20_000
MAX_PRICE_CENTS = 10_000_000  # EUR 100,000.00 sanity cap
MAX_STOCK = 1_000_000
MAX_DESCRIPTION = 200
PART_NUMBER_RE = re.compile(r"^[A-Z0-9][A-Z0-9._/-]{0,39}$")

# [0-9] rather than \d so other scripts' digits are not accepted.
_PRICE_RE = re.compile(r"^[0-9]+(\.[0-9]{1,2})?$")
_TOO_MANY_DECIMALS_RE = re.compile(r"^[0-9]+\.[0-9]{3,}$")
_STOCK_RE = re.compile(r"^[0-9]+$")
_NEGATIVE_NUMBER_RE = re.compile(r"^-[0-9]+(\.[0-9]+)?$")
_DECIMAL_NUMBER_RE = re.compile(r"^[0-9]+\.[0-9]+$")


class CsvFileError(Exception):
    """The whole file is rejected. The message is shown to staff as is."""


@dataclass(frozen=True)
class PartRow:
    line_no: int
    part_number: str
    description: str
    list_price_cents: int
    stock: int


@dataclass(frozen=True)
class SkippedRow:
    line_no: int
    part_number: str  # "" if blank or unreadable
    reason: str


@dataclass
class ParseResult:
    rows: list[PartRow]
    skipped: list[SkippedRow]  # sorted by line_no
    notes: list[str]  # e.g. "Ignored extra column(s): supplier"
    data_rows: int  # non-blank data rows seen
    blank_rows: int

    @property
    def skipped_part_numbers(self) -> set[str]:
        """Normalised, non-empty part numbers named in skipped rows."""
        return {s.part_number for s in self.skipped if s.part_number}


def normalise_part_number(text: str) -> str:
    return text.strip().upper()


def normalise_header(name: str) -> str:
    """Strip BOM and spaces, lower-case, turn spaces/hyphens into '_'."""
    name = name.replace("\ufeff", "").strip().lower()
    return re.sub(r"[\s-]+", "_", name)


def parse_price(text: str) -> int:
    """Turn a price string into integer cents, or raise ValueError(reason)."""
    original = text.strip()
    s = original
    if s.startswith("€"):  # allow one leading euro sign
        s = s[1:].strip()
    if s == "":
        raise ValueError("list price is missing")
    if s.startswith("-"):
        raise ValueError("list price is negative")
    if "," in s:
        raise ValueError("use plain numbers like 1250.00 (no thousands separators)")
    if not _PRICE_RE.match(s):
        if _TOO_MANY_DECIMALS_RE.match(s):
            raise ValueError("list price has more than 2 decimal places")
        raise ValueError(f"list price '{original}' is not a number")
    cents = int(Decimal(s) * 100)  # exact: at most 2 decimals
    if cents == 0:
        raise ValueError("list price must be more than €0.00")
    if cents > MAX_PRICE_CENTS:
        raise ValueError(f"list price is above {format_eur(MAX_PRICE_CENTS)}")
    return cents


def parse_stock(text: str) -> int:
    """Turn a stock string into a whole number, or raise ValueError(reason)."""
    original = text.strip()
    if original == "":
        raise ValueError("stock is missing")
    if _NEGATIVE_NUMBER_RE.match(original):
        raise ValueError("stock is negative")
    if _DECIMAL_NUMBER_RE.match(original):
        raise ValueError("stock must be a whole number")
    if not _STOCK_RE.match(original):
        raise ValueError(f"stock '{original}' is not a number")
    value = int(original)
    if value > MAX_STOCK:
        raise ValueError(f"stock is above {MAX_STOCK:,}")
    return value


def _decode(data: bytes, notes: list[str]) -> str:
    """File-level checks 1 to 4: empty, xlsx, binary, then decode to text."""
    if not data.strip():
        raise CsvFileError("The file is empty.")
    if data.startswith(b"PK\x03\x04"):
        raise CsvFileError(
            "This is an Excel workbook (.xlsx), not a CSV. "
            "In Excel use File > Save As > CSV UTF-8."
        )
    if b"\x00" in data:
        raise CsvFileError("This doesn't look like a text CSV file.")
    try:
        return data.decode("utf-8-sig")  # utf-8-sig strips the Excel BOM
    except UnicodeDecodeError:
        pass
    # A BOM followed by non-UTF-8 bytes lands here. cp1252 would turn the BOM into the
    # three characters "ï»¿", so cut it off first.
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        text = data.decode("cp1252")
    except UnicodeDecodeError:
        raise CsvFileError("This doesn't look like a text CSV file.") from None
    notes.append("File was not UTF-8; read as Windows-1252.")
    return text


def _quote_error_message(line_no: int) -> str:
    return (
        f"Line {line_no} has a quote mark that is not closed or is in the wrong place. "
        "Check that line in Excel and save again."
    )


def _read_header(reader, notes: list[str]) -> dict[str, int]:
    """Read and check line 1. Returns {normalised column name: index}."""
    try:
        raw_header = next(reader)
    except StopIteration:
        raise CsvFileError("The file is empty.") from None
    except csv.Error:
        raise CsvFileError(_quote_error_message(1)) from None

    if all(h.strip() == "" for h in raw_header):
        # A blank first line gives an empty header; say so rather than "Found: .".
        raise CsvFileError(
            "The first line of the file is empty. The first line should be the "
            "column names: part_number, description, list_price, stock."
        )

    names = [normalise_header(h) for h in raw_header]
    named = [n for n in names if n]  # ignore empty names from trailing commas
    duplicates = sorted({n for n in named if named.count(n) > 1})
    if duplicates:
        raise CsvFileError(f"Duplicate column name(s) in header: {', '.join(duplicates)}.")

    missing = [c for c in REQUIRED_COLUMNS if c not in names]
    if missing:
        message = (
            f"Missing column(s): {', '.join(missing)}. "
            f"Found: {', '.join(named)}. "
            "This doesn't look like a parts price file."
        )
        if len(raw_header) == 1 and ";" in raw_header[0]:
            message += " The file seems to use semicolons; save as CSV with commas."
        raise CsvFileError(message)

    extras = [n for n in named if n not in REQUIRED_COLUMNS]
    if extras:
        notes.append(f"Ignored extra column(s): {', '.join(extras)}")
    return {n: i for i, n in enumerate(names) if n}


def parse_parts_csv(data: bytes) -> ParseResult:
    """Parse and validate a parts CSV. Raises CsvFileError for file-level problems."""
    notes: list[str] = []
    text = _decode(data, notes)
    # strict=True makes the reader raise on a broken quote. Without it an unterminated
    # quote silently swallows every later line into one field, so those rows would
    # vanish unreported (and in replace mode their parts would be deleted).
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    columns = _read_header(reader, notes)
    last_good_line = reader.line_num  # the record that fails starts on the next line
    # Number of fields a row needs, ignoring empty header cells from trailing commas.
    header_len = max(columns.values()) + 1

    # (line_no, part_number, PartRow or None, reason or "")
    entries: list[_Entry] = []
    data_rows = 0
    blank_rows = 0

    try:
        for fields in reader:
            line_no = reader.line_num  # last physical line of this record
            last_good_line = line_no
            if all(f.strip() == "" for f in fields):
                blank_rows += 1
                continue
            data_rows += 1
            if data_rows > MAX_DATA_ROWS:
                raise CsvFileError(f"Too many rows (more than {MAX_DATA_ROWS:,}).")
            entries.append(_validate_row(line_no, fields, columns, header_len))
    except csv.Error:
        raise CsvFileError(_quote_error_message(last_good_line + 1)) from None

    if data_rows == 0:
        raise CsvFileError("The file has a header but no parts.")

    rows, skipped = _resolve_duplicates(entries)
    skipped.sort(key=lambda s: s.line_no)
    rows.sort(key=lambda r: r.line_no)

    if not rows:
        examples = "; ".join(f"line {s.line_no}: {s.reason}" for s in skipped[:3])
        raise CsvFileError(f"No valid rows found, nothing to import. First problems: {examples}")

    return ParseResult(rows=rows, skipped=skipped, notes=notes,
                       data_rows=data_rows, blank_rows=blank_rows)


class _Entry(NamedTuple):
    """One checked row: row is a PartRow, or None when the row is invalid (reason says why)."""
    line_no: int
    pn: str
    row: PartRow | None
    reason: str


def _validate_row(line_no, fields, columns, header_len):
    """Check one row. Returns an _Entry (row is None when the row is invalid)."""
    pn_idx = columns["part_number"]
    # Best-effort part number, so even a bad row can take part in duplicate checks.
    pn = normalise_part_number(fields[pn_idx]) if pn_idx < len(fields) else ""

    # Too few fields, or extra fields that are not empty (Excel leaves empty trailing commas).
    if len(fields) < header_len or any(f.strip() for f in fields[header_len:]):
        return _Entry(line_no, pn, None, f"expected {header_len} columns, found {len(fields)}")

    if pn == "":
        return _Entry(line_no, pn, None, "part number is missing")
    if not PART_NUMBER_RE.match(pn):
        return _Entry(line_no, pn, None, "part number has unexpected characters")

    description = fields[columns["description"]].strip()
    if description == "":
        return _Entry(line_no, pn, None, "description is missing")
    if len(description) > MAX_DESCRIPTION:
        return _Entry(line_no, pn, None, f"description is longer than {MAX_DESCRIPTION} characters")

    try:
        price = parse_price(fields[columns["list_price"]])
        stock = parse_stock(fields[columns["stock"]])
    except ValueError as exc:
        return _Entry(line_no, pn, None, str(exc))

    return _Entry(line_no, pn, PartRow(line_no, pn, description, price, stock), "")


def _resolve_duplicates(entries):
    """Apply the duplicate rules. Returns (rows, skipped)."""
    groups: dict[str, list] = {}
    for entry in entries:
        if entry.pn:  # only rows with a non-blank part number can be duplicates
            groups.setdefault(entry.pn, []).append(entry)

    rows: list[PartRow] = []
    skipped: list[SkippedRow] = []

    for line_no, pn, row, reason in entries:
        group = groups.get(pn) if pn else None
        if not group or len(group) == 1:
            _keep_or_skip(rows, skipped, line_no, pn, row, reason)
            continue

        all_valid = all(e.row is not None for e in group)
        # Compare everything except the line number.
        same = all_valid and len({(e.row.description, e.row.list_price_cents, e.row.stock)
                                  for e in group}) == 1
        first_line = group[0].line_no
        if same:
            if line_no == first_line:
                rows.append(row)
            else:
                skipped.append(SkippedRow(line_no, pn,
                               f"identical duplicate of line {first_line}; imported once"))
        elif row is not None:
            lines = ", ".join(str(e.line_no) for e in group)
            skipped.append(SkippedRow(line_no, pn,
                           f"part number {pn} appears on lines {lines} with different values; "
                           "all copies skipped"))
        else:
            skipped.append(SkippedRow(line_no, pn, reason + " (also a duplicate part number)"))
    return rows, skipped


def _keep_or_skip(rows, skipped, line_no, pn, row, reason):
    if row is not None:
        rows.append(row)
    else:
        skipped.append(SkippedRow(line_no, pn, reason))
