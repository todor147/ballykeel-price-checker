"""Editable discount rates (R1 to R8 in docs/PLAN.md part 2)."""
import sqlite3

import pytest

from ballykeel.core.pricing import DEFAULT_RATES
from ballykeel.data import rates
from ballykeel.db import get_db
from conftest import SILVER_LOGIN, STAFF_LOGIN, login


@pytest.fixture
def staff(client):
    login(client, *STAFF_LOGIN)
    return client


def post_rates(client, bronze="10", silver="15", gold="20", follow=True):
    return client.post("/staff/rates", data={"bronze": bronze, "silver": silver, "gold": gold},
                       follow_redirects=follow)


def current(app):
    with app.app_context():
        return rates.get_rates(get_db())


def audit(app):
    with app.app_context():
        return get_db().execute("SELECT * FROM rate_changes").fetchall()


def test_r1_defaults_after_init(app):
    assert current(app) == DEFAULT_RATES


def test_r2_database_refuses_51(app):
    with app.app_context(), pytest.raises(sqlite3.IntegrityError):
        get_db().execute("UPDATE discount_rates SET percent = 51 WHERE level = 'gold'")


def test_r3_change_is_saved_and_audited(app, staff):
    html = post_rates(staff, silver="17").get_data(as_text=True)
    assert "Discount rates saved. Silver 15% to 17%." in html
    assert current(app)["silver"] == 17
    rows = audit(app)
    assert len(rows) == 1
    row = rows[0]
    with app.app_context():
        staff_id = get_db().execute("SELECT id FROM users WHERE email = ?", (STAFF_LOGIN[0],)).fetchone()[0]
    assert (row["level"], row["old_percent"], row["new_percent"], row["changed_by"]) == ("silver", 15, 17, staff_id)
    assert row["changed_at"]
    page = staff.get("/staff/rates").get_data(as_text=True)
    assert "Recent rate changes" in page and "17%" in page and "Ballykeel Counter" in page


def test_r3_several_changes_are_joined(staff):
    html = post_rates(staff, bronze="11", gold="22").get_data(as_text=True)
    assert "Discount rates saved. Bronze 10% to 11%; Gold 20% to 22%." in html


def test_r4_invalid_is_400_and_changes_nothing(app, staff):
    resp = post_rates(staff, silver="99", follow=False)
    assert resp.status_code == 400
    html = resp.get_data(as_text=True)
    assert "Silver: enter a whole number from 0 to 50." in html
    assert 'value="99"' in html  # posted value is shown again
    assert current(app) == DEFAULT_RATES
    assert audit(app) == []
    resp = post_rates(staff, bronze="20", silver="15", gold="20", follow=False)
    assert resp.status_code == 400
    assert "Silver must be at least Bronze" in resp.get_data(as_text=True)
    assert audit(app) == []


def test_r5_same_values_say_no_change(app, staff):
    assert "No change" in post_rates(staff).get_data(as_text=True)
    assert audit(app) == []


def test_r6_garage_sees_new_rate_on_next_request(app, staff):
    garage = app.test_client()
    login(garage, *SILVER_LOGIN)
    assert "15% off list" in garage.get("/prices?q=BRK-1042").get_data(as_text=True)
    post_rates(staff, silver="17")
    html = garage.get("/prices?q=BRK-1042").get_data(as_text=True)
    assert "17% off list" in html and "€40.26" in html and "€41.23" not in html


def test_r7_garages_page_uses_database_rates(staff):
    post_rates(staff, silver="17")
    html = staff.get("/staff/garages").get_data(as_text=True)
    assert "Silver (17% off)" in html


def test_r8_failed_update_changes_nothing(app):
    with app.app_context():
        db = get_db()
        with pytest.raises(sqlite3.IntegrityError):
            rates.update_rates(db, {"bronze": 11, "silver": 99, "gold": 20}, 1)
        assert rates.get_rates(db) == DEFAULT_RATES
        assert db.execute("SELECT COUNT(*) FROM rate_changes").fetchone()[0] == 0


def test_la2_rates_link_is_current_after_a_validation_error(staff):
    resp = staff.post("/staff/rates", data={"bronze": "x", "silver": "15", "gold": "20"})
    assert resp.status_code == 400
    html = resp.get_data(as_text=True)
    assert 'href="/staff/rates" aria-current="page"' in html
    assert html.count('aria-current="page"') == 1


def test_la2_upload_link_is_current_after_a_failed_upload(staff):
    resp = staff.post("/staff/upload", data={"mode": "merge"})
    html = resp.get_data(as_text=True)
    assert 'href="/staff/upload" aria-current="page"' in html


def test_va4_r3_changed_at_is_iso_utc(app, staff):
    from datetime import datetime, timedelta
    post_rates(staff, silver="17")
    stamp = datetime.fromisoformat(audit(app)[0]["changed_at"])
    assert stamp.utcoffset() == timedelta(0)
