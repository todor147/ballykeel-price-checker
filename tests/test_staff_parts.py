"""Staff parts search with all three level prices (SP1 to SP3 in docs/PLAN.md part 2)."""
from conftest import STAFF_LOGIN, login


def page(client, query, **extra):
    return client.get("/staff/parts", query_string={"q": query, **extra}).get_data(as_text=True)


def test_sp1_shows_list_and_three_level_prices(client):
    login(client, *STAFF_LOGIN)
    html = page(client, "brk1042")
    for text in ("€48.50", "22 in stock", "€43.65", "€41.23", "€38.80",
                 "Bronze (10%)", "Silver (15%)", "Gold (20%)", "All prices ex VAT."):
        assert text in html, text


def test_sp2_headings_and_prices_follow_the_rates(client):
    login(client, *STAFF_LOGIN)
    client.post("/staff/rates", data={"bronze": "10", "silver": "17", "gold": "20"})
    html = page(client, "brk1042")
    assert "Silver (17%)" in html and "€40.26" in html and "€41.23" not in html


def test_sp3_short_and_no_match_states(client):
    login(client, *STAFF_LOGIN)
    assert "Type at least 2 characters" in page(client, "a")
    assert "Search by part number or description" in page(client, "")
    assert "No parts match 'zzzz'" in page(client, "zzzz")


def test_la1_cards_on_phones_and_table_on_wide_screens(client):
    """LA1: both layouts are in the page; the stylesheet hides the table on phones and the cards from 48rem."""
    import re
    from pathlib import Path
    login(client, *STAFF_LOGIN)
    html = page(client, "brk1042")
    assert '<ul class="part-cards">' in html and 'class="table-wrap part-table"' in html
    card = html.split('<ul class="part-cards">')[1].split("</ul>")[0]
    for text in ("BRK-1042", "22 in stock", "List €48.50", "Bronze (10%)", "€43.65", "Gold (20%)", "€38.80"):
        assert text in card, text
    css = (Path(__file__).parents[1] / "ballykeel" / "static" / "css" / "style.css").read_text(encoding="utf-8")
    # Whitespace-tolerant: phones hide the table by default...
    assert re.search(r"\.part-table\s*\{\s*display:\s*none;?\s*\}", css)
    # ...and the 48rem breakpoint swaps them over.
    blocks = [b for b in re.findall(r"@media\s*\(min-width:\s*48rem\)\s*\{(.*?)\n\}", css, re.S)
              if "part-cards" in b]
    assert blocks, "no 48rem rule mentions .part-cards"
    assert re.search(r"\.part-cards\s*\{\s*display:\s*none;?\s*\}", blocks[0])
    assert re.search(r"\.part-table\s*\{\s*display:\s*block;?\s*\}", blocks[0])


def test_va4_vat_note_and_escaping_on_staff_parts(app, client):
    from ballykeel.db import get_db
    from conftest import insert_part
    with app.app_context():
        insert_part(get_db(), "XSS-1", "<b>bold</b> & co", 100, 1)
    login(client, *STAFF_LOGIN)
    html = page(client, "xss")
    assert "&lt;b&gt;bold&lt;/b&gt; &amp; co" in html and "<b>bold</b>" not in html
    assert "No parts match '&lt;script&gt;'" in page(client, "<script>")
