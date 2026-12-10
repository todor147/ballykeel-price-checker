"""Staff parts search with all three level prices (SP1 to SP3 in PLAN_V2.md)."""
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
