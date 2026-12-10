"""Search rules and the states of the garage price page."""
from ballykeel.data import parts
from ballykeel.db import get_db
from conftest import SILVER_LOGIN, insert_part, login


def part_numbers(app, query):
    with app.app_context():
        rows, _more = parts.search_parts(get_db(), query)
    return [r["part_number"] for r in rows]


def page(client, query):
    login(client, *SILVER_LOGIN)
    return client.get("/prices", query_string={"q": query}).get_data(as_text=True)


def test_s1_partial_and_case_insensitive_part_number(app):
    assert part_numbers(app, "brk-10") == ["BRK-1042", "BRK-1043"]


def test_s2_description_words_are_anded(app):
    assert part_numbers(app, "brake focus rear") == ["BRK-1043"]


def test_s3_exact_part_number_sorts_first(app):
    with app.app_context():
        db = get_db()
        # "ABC-BRK-1042" would sort before "BRK-1042" alphabetically, so only the
        # exact-match rule can put BRK-1042 first.
        insert_part(db, "ABC-BRK-1042", "Odd part", 100, 1)
        insert_part(db, "BRK-10420", "Another odd part", 100, 1)
    result = part_numbers(app, "BRK-1042")
    assert result[0] == "BRK-1042"
    assert result[1] == "BRK-10420"  # starts with the query, so second
    assert result[2] == "ABC-BRK-1042"


def test_s4_percent_and_underscore_are_literal(app):
    assert part_numbers(app, "%%") == []
    assert part_numbers(app, "BRK_1042") == []  # _ must not match the hyphen
    with app.app_context():
        insert_part(get_db(), "PCT-1", "Sale 50% off", 100, 1)
    assert part_numbers(app, "50%") == ["PCT-1"]


def test_s5_short_and_empty_queries(client):
    assert "Type at least 2 characters" in page(client, "a")
    html = page(client, "")
    assert "Search by part number or description" in html
    assert "Type at least 2 characters" not in html


def test_s6_no_results_message_escapes_the_query(client):
    html = page(client, "zz<b>")
    assert "Phone the counter if you need help." in html
    assert "No parts match 'zz&lt;b&gt;'" in html
    assert "zz<b>" not in html


def test_s7_results_are_limited_to_50(app, client):
    with app.app_context():
        db = get_db()
        for i in range(60):
            insert_part(db, f"LMP-{i:03d}", "Bulb", 100, 1)
    html = page(client, "LMP-")
    assert html.count('<li class="result">') == 50
    assert "Showing the first 50 results. Add more words to narrow it down." in html


def test_s8_stock_text(client):
    html = page(client, "BRK-1042")
    assert "22 in stock" in html
    html = page(client, "WPR-2400")
    assert "Out of stock" in html


def test_s9_page_says_when_words_are_ignored(app, client):
    five = page(client, "brake pads front ford focus")
    six = page(client, "brake pads front ford focus extra")
    assert "Only the first 5 words were used." not in five
    assert "Only the first 5 words were used." in six
    # The notice also shows when nothing matches.
    none = page(client, "zzz yyy xxx www vvv uuu")
    assert "No parts match" in none
    assert "Only the first 5 words were used." in none
    assert parts.words_ignored("a b c d e f") is True
    assert parts.words_ignored("a b c d e") is False


def test_s10_part_number_search_ignores_punctuation_and_spaces(app):
    for query in ("brk1042", "brk.1042", "brk/1042", "BRK 1042"):
        assert part_numbers(app, query)[0] == "BRK-1042", query


def test_s10b_squashed_order_exact_then_prefix_then_rest(app):
    with app.app_context():
        db = get_db()
        insert_part(db, "ABC-BRK-1042", "Odd part", 100, 1)
        insert_part(db, "BRK-10420", "Another odd part", 100, 1)
    assert part_numbers(app, "brk1042")[:3] == ["BRK-1042", "BRK-10420", "ABC-BRK-1042"]


def test_s10c_descriptions_are_matched_as_typed(app):
    assert part_numbers(app, "frontbrake") == []


def test_s10d_only_separators_finds_nothing(app):
    assert part_numbers(app, "--") == []


def test_va1_trailing_separator_does_not_squash_to_one_letter(app):
    # "b-" squashes to "b", which would match every part number containing B.
    with app.app_context():
        insert_part(get_db(), "XB-5", "Thing", 100, 1)
        insert_part(get_db(), "ABC-7", "Has b- inside", 100, 1)
    assert sorted(part_numbers(app, "b-")) == ["ABC-7", "XB-5"]  # only literal "b-" matches

def test_va3_escape_happens_after_squash(app):
    with app.app_context():
        db = get_db()
        for pn in ("AB_C-1", "PCT%-9", "ABXC1"):
            insert_part(db, pn, "Odd", 100, 1)
    assert part_numbers(app, "ab_c1") == ["AB_C-1"]
    assert part_numbers(app, "_c1") == ["AB_C-1"]
    assert part_numbers(app, "pct%9") == ["PCT%-9"]
    assert "ABXC1" not in part_numbers(app, "a_c1")


def test_s5_a_one_character_query_shows_no_results_list(client):
    html = page(client, "a")
    assert "Type at least 2 characters" in html
    assert '<ol class="results">' not in html and "No parts match" not in html


def test_search_parts_below_the_minimum_returns_nothing(app):
    with app.app_context():
        assert parts.search_parts(get_db(), "a") == ([], False)
        assert parts.search_parts(get_db(), "  ") == ([], False)


def test_wildcard_characters_in_the_query_keep_exact_and_prefix_matches_first(app):
    """The ORDER BY prefix pattern is escaped too: "_" and "%" are literal, not wildcards."""
    with app.app_context():
        db = get_db()
        insert_part(db, "AB_1", "Underscore part", 100, 1)
        insert_part(db, "ABX1", "Would match an unescaped underscore", 100, 1)
        insert_part(db, "ZZ-AB_1", "Contains it, does not start with it", 100, 1)
        insert_part(db, "AB%7", "Percent part", 100, 1)
        insert_part(db, "ABQ7", "Would match an unescaped percent", 100, 1)
        insert_part(db, "AB%70", "Percent prefix", 100, 1)
        insert_part(db, "ZZ-AB%7", "Contains it, does not start with it", 100, 1)
    assert part_numbers(app, "ab_1") == ["AB_1", "ZZ-AB_1"]  # exact first, the wildcard look-alike is excluded
    assert part_numbers(app, "ab%7") == ["AB%7", "AB%70", "ZZ-AB%7"]  # exact, then prefix, then the rest
    with app.app_context():
        insert_part(get_db(), "AB_10", "Underscore prefix", 100, 1)
    assert part_numbers(app, "ab_1") == ["AB_1", "AB_10", "ZZ-AB_1"]
