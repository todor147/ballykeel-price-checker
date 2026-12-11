"""Inc-VAT view of the garage page (V1 to V6 in docs/PLAN.md part 2). BRK-1042 lists at 48.50."""
import re

import pytest

from conftest import BRONZE_LOGIN, GOLD_LOGIN, SILVER_LOGIN, login

# level -> (login, ex VAT price, inc VAT price)
LEVEL_PRICES = {
    "bronze": (BRONZE_LOGIN, "€43.65", "€53.69"),
    "silver": (SILVER_LOGIN, "€41.23", "€50.71"),
    "gold": (GOLD_LOGIN, "€38.80", "€47.72"),
}


def prices(client, qs="q=BRK-1042"):
    return client.get(f"/prices?{qs}").get_data(as_text=True)


def test_v1_default_is_ex_vat(client):
    login(client, *SILVER_LOGIN)
    html = prices(client)
    assert "€41.23" in html and "ex VAT" in html and "Prices ex VAT." in html


def test_v2_inc_vat_silver(client):
    login(client, *SILVER_LOGIN)
    html = prices(client, "q=BRK-1042&vat=inc")
    assert "€50.71" in html
    assert "List €59.66 inc VAT" in html
    assert "include VAT at 23%" in html
    assert "€41.23" not in html and "€48.50" not in html


@pytest.mark.parametrize("level", list(LEVEL_PRICES))
def test_v3_each_level_inc(client, level):
    creds, _ex, inc = LEVEL_PRICES[level]
    login(client, *creds)
    html = prices(client, "q=BRK-1042&vat=inc")
    assert inc in html
    others = [p for lv, (_c, ex2, inc2) in LEVEL_PRICES.items() for p in (ex2, inc2) if p != inc]
    for other in others:
        assert other not in html, other


def test_v4_url_params_cannot_change_inc_price(client):
    login(client, *GOLD_LOGIN)
    html = prices(client, "q=BRK-1042&vat=inc&level=silver&garage_id=1")
    assert "€47.72" in html and "€50.71" not in html and "€53.69" not in html


def test_v5_form_keeps_vat_and_toggle_keeps_query(client):
    login(client, *SILVER_LOGIN)
    html = prices(client, "q=BRK-1042&vat=inc")
    assert '<input type="hidden" name="vat" value="inc">' in html
    hrefs = re.findall(r'<p class="vat-toggle">(.*?)</p>', html, re.S)[0]
    assert "q=BRK-1042" in hrefs and "vat=inc" in hrefs
    assert hrefs.count("q=BRK-1042") == 2
    assert 'name="vat"' not in prices(client)  # no hidden input in ex mode


def test_v6_unknown_vat_value_means_ex_vat(client):
    login(client, *SILVER_LOGIN)
    html = prices(client, "q=BRK-1042&vat=yes")
    assert "€41.23" in html and "inc VAT" not in html.replace("Inc VAT", "")


def test_va4_upper_case_vat_value_means_ex_vat(client):
    login(client, *SILVER_LOGIN)
    html = prices(client, "q=BRK-1042&vat=INC")
    assert "€41.23" in html and "€50.71" not in html and "Prices ex VAT" in html


def test_la3_toggle_omits_an_empty_query(client):
    login(client, *SILVER_LOGIN)
    html = client.get("/prices").get_data(as_text=True)
    toggle = re.findall(r'<p class="vat-toggle">(.*?)</p>', html, re.S)[0]
    assert "q=" not in toggle
    assert 'href="/prices"' in toggle and 'href="/prices?vat=inc"' in toggle
