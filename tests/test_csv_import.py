"""Pure tests for core/csv_import.py (C1 to C11 in docs/PLAN.md part 1 section 8)."""
from pathlib import Path

import pytest

from ballykeel.core import csv_import
from ballykeel.core.csv_import import (
    CsvFileError,
    parse_parts_csv,
    parse_price,
    parse_stock,
)

SAMPLE = Path(__file__).parents[1] / "sample_data"
HEADER = "part_number,description,list_price,stock\n"


def parse(text: str):
    return parse_parts_csv(text.encode("utf-8"))


def test_c1_sample_file():
    result = parse_parts_csv((SAMPLE / "parts_sample.csv").read_bytes())
    got = [(r.part_number, r.list_price_cents, r.stock) for r in result.rows]
    assert got == [
        ("FLT-0310", 995, 140),
        ("BAT-0075", 11200, 6),
        ("WPR-2400", 1420, 0),
        ("CLT-5531", 26500, 3),
    ]
    assert [s.line_no for s in result.skipped] == [2, 7, 8]
    by_line = {s.line_no: s for s in result.skipped}
    assert by_line[2].part_number == "BRK-1042"
    assert "appears on lines 2, 8 with different values" in by_line[2].reason
    assert by_line[7].part_number == "EXH-7710"
    assert by_line[7].reason == "list price is missing"
    assert "appears on lines 2, 8" in by_line[8].reason
    assert result.data_rows == 7
    assert result.blank_rows == 0
    assert result.skipped_part_numbers == {"BRK-1042", "EXH-7710"}


def test_c2_bom_and_messy_headers():
    text = "\ufeffPart Number, Description ,LIST_PRICE,Stock\nabc-1,Thing,1.50,2\n"
    result = parse_parts_csv(text.encode("utf-8"))  # BOM is the 3 bytes EF BB BF
    assert [(r.part_number, r.list_price_cents) for r in result.rows] == [("ABC-1", 150)]


def test_c3_cp1252_file_has_note():
    data = (HEADER + "A-1,Price is €5 each,5.00,1\n").encode("cp1252")
    result = parse_parts_csv(data)
    assert result.rows[0].description == "Price is €5 each"
    assert "File was not UTF-8; read as Windows-1252." in result.notes


# (line number, reason substring) for each bad-row class in parts_bad_rows.csv
BAD_ROW_CASES = [
    (3, "part number is missing"),
    (4, "list price 'TBC' is not a number"),
    (5, "list price is negative"),
    (6, "list price must be more than"),
    (7, "more than 2 decimal places"),
    (8, "stock is negative"),
    (9, "stock must be a whole number"),
    (10, "stock 'lots' is not a number"),
    (11, "expected 4 columns, found 3"),
    (12, "expected 4 columns, found 5"),
    (13, "description is missing"),
    (16, "identical duplicate of line 15"),
    (17, "no thousands separators"),
    (19, "part number has unexpected characters"),
]


@pytest.fixture(scope="module")
def bad_rows_result():
    return parse_parts_csv((SAMPLE / "parts_bad_rows.csv").read_bytes())


@pytest.mark.parametrize("line_no,reason", BAD_ROW_CASES)
def test_c4_bad_row_classes(bad_rows_result, line_no, reason):
    by_line = {s.line_no: s for s in bad_rows_result.skipped}
    assert line_no in by_line
    assert reason in by_line[line_no].reason


def test_c4_bad_rows_totals(bad_rows_result):
    r = bad_rows_result
    assert [(x.part_number, x.list_price_cents) for x in r.rows] == [
        ("GOOD-001", 1000),
        ("OK-012", 1250),  # leading euro sign and spaces accepted
        ("DUP-013", 800),
    ]
    assert len(r.skipped) == 14
    assert r.blank_rows == 1
    assert r.data_rows == 17


def test_c5_identical_duplicates_import_once():
    result = parse(HEADER + "A-1,Thing,1.00,1\nA-1,Thing,1.00,1\nA-1,Thing,1.00,1\n")
    assert len(result.rows) == 1 and result.rows[0].line_no == 2
    assert [s.line_no for s in result.skipped] == [3, 4]
    assert all("identical duplicate of line 2; imported once" in s.reason for s in result.skipped)


def test_c6_conflicting_duplicates_skip_all():
    result = parse(HEADER + "A-1,Thing,1.00,1\nA-1,Thing,2.00,1\nB-2,Other,3.00,1\n")
    assert [r.part_number for r in result.rows] == ["B-2"]
    assert [s.line_no for s in result.skipped] == [2, 3]
    assert all("appears on lines 2, 3 with different values" in s.reason for s in result.skipped)


def test_c6_valid_and_invalid_copy_skip_both():
    result = parse(HEADER + "A-1,Thing,1.00,1\nA-1,Thing,TBC,1\nB-2,Other,3.00,1\n")
    assert [r.part_number for r in result.rows] == ["B-2"]
    by_line = {s.line_no: s.reason for s in result.skipped}
    assert "appears on lines 2, 3 with different values" in by_line[2]
    assert by_line[3] == "list price 'TBC' is not a number (also a duplicate part number)"


def test_c7_blank_row_ignored_and_trailing_empty_field_ok():
    result = parse(HEADER + "A-1,Thing,1.00,1,\n\nB-2,Other,3.00,1,,\n")
    assert [r.part_number for r in result.rows] == ["A-1", "B-2"]
    assert result.blank_rows == 1
    assert result.skipped == []
    assert result.data_rows == 2


def test_c8_column_order_and_extra_column():
    text = "stock,supplier,list_price,part_number,description\n5,Acme,2.50,a-1,Thing\n"
    result = parse(text)
    r = result.rows[0]
    assert (r.part_number, r.description, r.list_price_cents, r.stock) == ("A-1", "Thing", 250, 5)
    assert "Ignored extra column(s): supplier" in result.notes


def test_c9_empty_bytes():
    with pytest.raises(CsvFileError, match="empty"):
        parse_parts_csv(b"")


def test_c9_header_only():
    with pytest.raises(CsvFileError, match="header but no parts"):
        parse(HEADER)


def test_c9_wrong_headers():
    with pytest.raises(CsvFileError) as exc:
        parse_parts_csv((SAMPLE / "parts_wrong_file.csv").read_bytes())
    msg = str(exc.value)
    assert "Missing column(s): part_number, description, list_price, stock" in msg
    assert "account_code" in msg
    assert "doesn't look like a parts price file" in msg


def test_c9_xlsx_magic_bytes():
    with pytest.raises(CsvFileError, match="Excel workbook"):
        parse_parts_csv(b"PK\x03\x04rest of a zip file")


def test_c9_nul_bytes():
    with pytest.raises(CsvFileError, match="text CSV"):
        parse_parts_csv(b"part_number,description\x00,list_price,stock\n")


def test_c9_duplicate_header():
    with pytest.raises(CsvFileError, match="Duplicate column"):
        parse("part_number,description,list_price,stock,Stock\nA-1,T,1.00,1,2\n")


def test_c9_semicolon_hint():
    with pytest.raises(CsvFileError, match="semicolons"):
        parse("part_number;description;list_price;stock\nA-1;T;1.00;1\n")


def test_c9_all_rows_invalid():
    with pytest.raises(CsvFileError, match="No valid rows found, nothing to import"):
        parse(HEADER + "A-1,Thing,TBC,1\nB-2,Other,1.00,lots\n")


def test_c9_too_many_rows(monkeypatch):
    monkeypatch.setattr(csv_import, "MAX_DATA_ROWS", 3)
    rows = "".join(f"A-{i},Thing,1.00,1\n" for i in range(4))
    with pytest.raises(CsvFileError, match="Too many rows"):
        parse(HEADER + rows)
    # exactly at the limit is fine
    assert len(parse(HEADER + rows[: -len("A-3,Thing,1.00,1\n")]).rows) == 3


def test_c10_quoted_comma_and_newline_keep_line_numbers():
    text = HEADER + 'A-1,"Brake pads, front\nand rear",1.00,1\nB-2,Other,TBC,1\n'
    result = parse(text)
    assert result.rows[0].description == "Brake pads, front\nand rear"
    # The quoted record spans lines 2-3, so the next row is on line 4.
    assert [s.line_no for s in result.skipped] == [4]


def test_c11_lowercase_part_numbers_uppercased():
    result = parse(HEADER + "brk-1042,Thing,1.00,1\n")
    assert result.rows[0].part_number == "BRK-1042"


# Extra direct checks of the small parsers
@pytest.mark.parametrize("text,cents", [("48.50", 4850), ("€12.50", 1250), (" € 7 ", 700), ("0.01", 1)])
def test_parse_price_ok(text, cents):
    assert parse_price(text) == cents


@pytest.mark.parametrize("text,reason", [
    ("", "missing"), ("-1", "negative"), ("1,250.00", "thousands"), ("12.345", "more than 2"),
    ("TBC", "not a number"), ("0", "more than €0.00"), ("100000.01", "above €100,000.00"),
])
def test_parse_price_bad(text, reason):
    with pytest.raises(ValueError, match=reason):
        parse_price(text)


@pytest.mark.parametrize("text,reason", [
    ("", "missing"), ("-3", "negative"), ("2.5", "whole number"), ("lots", "not a number"),
    ("1000001", "above"),
])
def test_parse_stock_bad(text, reason):
    with pytest.raises(ValueError, match=reason):
        parse_stock(text)


def test_parse_stock_ok():
    assert parse_stock(" 0 ") == 0
    assert parse_stock("1000000") == 1_000_000


def test_csv_d1_unterminated_quote_rejects_whole_file():
    # Without strict mode the open quote swallows the two good rows below it.
    text = HEADER + 'A-1,"unterminated,1.00,2\nB-2,Good part,2.00,3\nC-3,Another,3.00,4\n'
    with pytest.raises(CsvFileError) as exc:
        parse(text)
    assert "Line 2 has a quote mark" in str(exc.value)


def test_csv_d1_quote_in_wrong_place_rejected_with_line_number():
    text = HEADER + 'A-1,Fine,1.00,2\nB-2,"abc"def,2.00,3\n'
    with pytest.raises(CsvFileError) as exc:
        parse(text)
    assert "Line 3 has a quote mark" in str(exc.value)


def test_csv_d1_inch_mark_in_middle_of_field_still_parses():
    result = parse(HEADER + 'WPR-2400,Wiper blade 24" inch,14.20,0\n')
    assert result.rows[0].description == 'Wiper blade 24" inch'
    assert result.rows[0].list_price_cents == 1420


def test_csv_d2_bom_then_non_utf8_bytes_has_clean_header():
    data = b"\xef\xbb\xbf" + "part_number,description,list_price,stock\nA-1,Caf\xe9 part,\x801.00,2\n".encode("latin-1")
    result = parse_parts_csv(data)  # header must not read as "ï»¿part_number"
    assert result.rows[0].part_number == "A-1"
    assert any("Windows-1252" in n for n in result.notes)


def test_csv_d3_blank_first_line_gives_clear_message():
    with pytest.raises(CsvFileError) as exc:
        parse("\n" + HEADER + "A-1,Part,1.00,1\n")
    assert "The first line of the file is empty" in str(exc.value)


# ---- coverage gaps (batch D) ----

def test_csv_cp1252_decode_failure_is_a_clear_message():
    # 0x81 is not defined in Windows-1252, and the file is not valid UTF-8 either.
    with pytest.raises(CsvFileError, match="doesn't look like a text CSV file"):
        parse_parts_csv(HEADER.encode("utf-8") + b"ABC-1,Part \x81,1.00,1\n")


def test_csv_bom_only_file_is_empty():
    with pytest.raises(CsvFileError, match="The file is empty."):
        parse_parts_csv(b"\xef\xbb\xbf")


def test_csv_unclosed_quote_in_the_header_names_line_1():
    with pytest.raises(CsvFileError, match="Line 1 has a quote mark"):
        parse('part_number,"description,list_price,stock\nABC-1,Thing,1.00,1\n')


@pytest.mark.parametrize("length,accepted", [(200, True), (201, False)])
def test_csv_description_length_limit(length, accepted):
    result = parse(HEADER + f"ABC-1,{'x' * length},1.00,1\n" + "ABC-2,Fine,2.00,1\n")
    assert [r.part_number for r in result.rows] == (["ABC-1", "ABC-2"] if accepted else ["ABC-2"])
    if not accepted:
        assert result.skipped[0].reason == "description is longer than 200 characters"

