"""Staff changing a garage's price level (L1 to L3 in docs/PLAN.md part 1 section 8)."""
import pytest

from ballykeel.data import garages
from ballykeel.db import get_db
from conftest import BRONZE_LOGIN, STAFF_LOGIN, login

MURPHYS = 1  # Bronze in the seed
OBRIEN = 2  # Silver in the seed


@pytest.fixture
def staff(client):
    login(client, *STAFF_LOGIN)
    return client


def level_of(app, garage_id):
    with app.app_context():
        return get_db().execute(
            "SELECT price_level FROM garages WHERE id = ?", (garage_id,)).fetchone()[0]


def audit_rows(app):
    with app.app_context():
        return get_db().execute("SELECT * FROM level_changes").fetchall()


def set_level(client, garage_id, level, follow=True):
    return client.post(f"/staff/garages/{garage_id}/level", data={"level": level},
                       follow_redirects=follow)


def test_l1_new_level_applies_on_the_garages_next_lookup(app, staff):
    garage = app.test_client()  # a garage already logged in before the change
    login(garage, *BRONZE_LOGIN)
    assert "€43.65" in garage.get("/prices?q=BRK-1042").get_data(as_text=True)

    set_level(staff, MURPHYS, "gold")

    after = garage.get("/prices?q=BRK-1042").get_data(as_text=True)  # same session, no re-login
    assert "€38.80" in after and "€43.65" not in after
    fresh = app.test_client()  # and a brand new login agrees
    login(fresh, *BRONZE_LOGIN)
    assert "€38.80" in fresh.get("/prices?q=BRK-1042").get_data(as_text=True)


def test_l1_flash_message_names_garage_and_levels(staff):
    html = set_level(staff, OBRIEN, "gold").get_data(as_text=True)
    # Jinja escapes the apostrophe in O'Brien as &#39;
    assert "O&#39;Brien Motors moved from Silver to Gold" in html


def test_l2_change_is_written_to_the_audit_list(app, staff):
    set_level(staff, MURPHYS, "gold")
    rows = audit_rows(app)
    assert len(rows) == 1
    row = rows[0]
    assert (row["garage_id"], row["old_level"], row["new_level"]) == (MURPHYS, "bronze", "gold")
    with app.app_context():
        staff_id = get_db().execute(
            "SELECT id FROM users WHERE email = ?", (STAFF_LOGIN[0],)).fetchone()[0]
    assert row["changed_by"] == staff_id
    assert row["changed_at"]  # a timestamp was stored

    html = staff.get("/staff/garages").get_data(as_text=True)
    assert "Recent level changes" in html
    assert "Murphy&#39;s Garage (<span class=\"code\">BK-1001</span>)" in html
    assert "Ballykeel Counter" in html


def test_change_level_returns_the_old_level_or_none(app):
    with app.app_context():
        db = get_db()
        assert garages.change_level(db, MURPHYS, "gold", 1) == "bronze"
        assert garages.change_level(db, MURPHYS, "gold", 1) is None  # already gold


def test_l3_invalid_level_is_400_and_changes_nothing(app, staff):
    resp = set_level(staff, MURPHYS, "platinum", follow=False)
    assert resp.status_code == 400
    assert level_of(app, MURPHYS) == "bronze"
    assert audit_rows(app) == []


def test_l3_unknown_garage_is_404(app, staff):
    assert set_level(staff, 999, "gold", follow=False).status_code == 404
    assert audit_rows(app) == []


def test_l3_same_level_says_no_change_and_writes_no_audit_row(app, staff):
    html = set_level(staff, MURPHYS, "bronze").get_data(as_text=True)
    assert "No change" in html
    assert audit_rows(app) == []


def test_change_level_rejects_an_unknown_level_and_a_missing_garage(app):
    with app.app_context():
        db = get_db()
        with pytest.raises(ValueError, match="Unknown price level"):
            garages.change_level(db, MURPHYS, "platinum", 1)
        with pytest.raises(LookupError, match="No garage with id 999"):
            garages.change_level(db, 999, "gold", 1)
        assert db.execute("SELECT COUNT(*) FROM level_changes").fetchone()[0] == 0


def test_list_garages_is_ordered_by_account_code(app):
    with app.app_context():
        assert [g["account_code"] for g in garages.list_garages(get_db())] == ["BK-1001", "BK-1002", "BK-1003"]
