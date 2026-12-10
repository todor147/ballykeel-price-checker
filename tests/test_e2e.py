"""One long journey through the whole app, the way staff and garages would use it.

CSRF is switched on, the data comes from the real `seed-demo` command, and every step goes
through the web routes or the command line, not straight into the database (except where a step
says it breaks the data on purpose).
"""
import io
import re

from ballykeel import create_app
from ballykeel.core.csv_import import parse_parts_csv
from ballykeel.db import get_db
from conftest import BRONZE_LOGIN, GOLD_LOGIN, SAMPLE, SILVER_LOGIN, STAFF_LOGIN


class Browser:
    """A test client that remembers the CSRF token from the last page it showed."""

    def __init__(self, app):
        self.client = app.test_client()
        self.token = None

    def _remember(self, resp):
        match = re.search(r'name="csrf_token" value="([^"]+)"', resp.get_data(as_text=True))
        if match:
            self.token = match.group(1)
        return resp

    def get(self, path, follow=False):
        return self._remember(self.client.get(path, follow_redirects=follow))

    def post(self, path, data=None, follow=True, files=None):
        data = {**(data or {}), "csrf_token": self.token}
        if files:
            data.update(files)
            return self._remember(self.client.post(path, data=data, follow_redirects=follow,
                                                   content_type="multipart/form-data"))
        return self._remember(self.client.post(path, data=data, follow_redirects=follow))

    def login(self, email, password, follow=False):
        self.get("/login")
        return self.post("/login", {"email": email, "password": password}, follow=follow)

    def text(self, path):
        return self.get(path, follow=True).get_data(as_text=True)


def body(resp):
    return resp.get_data(as_text=True)


def seen_version(html):
    return re.search(r'name="seen_version" value="(\d+)"', html).group(1)


def upload_file(browser, name, mode):
    """Upload a sample file and return the new upload's id."""
    browser.get("/staff/upload")
    data = (SAMPLE / name).read_bytes()
    resp = browser.post("/staff/upload", {"mode": mode}, follow=False, files={"file": (io.BytesIO(data), name)})
    assert resp.status_code == 302, body(resp)
    return int(resp.headers["Location"].rsplit("/", 1)[1])


def confirm(browser, upload_id, mode, ack=False):
    page = browser.text(f"/staff/uploads/{upload_id}")
    data = {"mode": mode, "seen_version": seen_version(page)}
    if ack:
        data["ack_warnings"] = "1"
    return browser.post(f"/staff/uploads/{upload_id}/confirm", data)


def temp_password(resp):
    return re.search(r"<code>([^<]+)</code>", body(resp)).group(1)


def catalogue_rows(app):
    with app.app_context():
        rows = get_db().execute("SELECT part_number, description, list_price_cents, stock "
                                "FROM parts ORDER BY part_number").fetchall()
    return [tuple(r) for r in rows]


def test_full_journey(tmp_path):
    app = create_app({
        "TESTING": True, "SECRET_KEY": "e2e", "WTF_CSRF_ENABLED": True, "SNAPSHOT_KEEP": 2,
        "DATABASE": str(tmp_path / "e2e.sqlite"), "BACKUP_DIR": str(tmp_path / "backups"),
        "PASSWORD_HASH_METHOD": "pbkdf2:sha256:1000",
    })
    runner = app.test_cli_runner()
    seeded = runner.invoke(args=["seed-demo", "--yes"])
    assert seeded.exit_code == 0, seeded.output
    seed_rows = catalogue_rows(app)
    assert len(seed_rows) == 35

    # 1. Staff log in; the dashboard shows 35 parts.
    staff = Browser(app)
    assert staff.login(*STAFF_LOGIN).status_code == 302
    assert "35 parts in the catalogue." in staff.text("/staff")

    # 2. Rates: Silver to 17.
    resp = staff.post("/staff/rates", {"bronze": "10", "silver": "17", "gold": "20"})
    assert "Discount rates saved. Silver 15% to 17%." in body(resp)

    # 3. The staff parts page shows the three level prices (BRK-1042 lists at 48.50).
    html = staff.text("/staff/parts?q=brk1042")
    assert "€43.65" in html and "€40.26" in html and "€38.80" in html

    # 4. Create Kerry Kars (Gold) and capture the temporary password.
    resp = staff.post("/staff/garages/new", {"account_code": "BK-1004", "name": "Kerry Kars", "town": "Tralee",
                                              "price_level": "gold", "email": "kerry@garage.test"})
    assert resp.status_code == 200
    kerry_temp = temp_password(resp)
    assert len(kerry_temp) == 12

    # 5. Upload parts_sample.csv as merge and apply it with the merge form.
    sample_id = upload_file(staff, "parts_sample.csv", "merge")
    resp = confirm(staff, sample_id, "merge")
    assert "Catalogue updated: 0 new, 3 changed, 0 removed." in body(resp)

    # 6. Upload parts_suspicious_update.csv as replace: refused without the tick, applied with it.
    suspicious_id = upload_file(staff, "parts_suspicious_update.csv", "replace")
    refused = confirm(staff, suspicious_id, "replace", ack=False)
    assert "tick the box" in body(refused)
    assert len(catalogue_rows(app)) == 35
    applied = confirm(staff, suspicious_id, "replace", ack=True)
    assert "Catalogue updated" in body(applied)
    assert len(catalogue_rows(app)) == 8

    # 7. Each garage sees only its own price for BRK-1042, now listed at 4,850.00, ex and inc VAT.
    prices = {"bronze": ("€4,365.00", "€5,368.95"), "silver": ("€4,025.50", "€4,951.37"),
              "gold": ("€3,880.00", "€4,772.40")}
    logins = {"bronze": BRONZE_LOGIN, "silver": SILVER_LOGIN, "gold": GOLD_LOGIN}
    sessions = {}
    for level, creds in logins.items():
        garage = Browser(app)
        garage.login(*creds)
        sessions[level] = garage
        ex, inc = garage.text("/prices?q=brk1042"), garage.text("/prices?q=brk1042&vat=inc")
        assert prices[level][0] in ex and prices[level][1] in inc
        for other, (other_ex, other_inc) in prices.items():
            if other != level:
                assert other_ex not in ex + inc and other_inc not in ex + inc

    # 8. Kerry logs in with the temporary password, is gated, changes it, and sees Gold prices.
    kerry = Browser(app)
    kerry.login("kerry@garage.test", kerry_temp)
    gate = kerry.get("/prices")
    assert gate.status_code == 302 and gate.headers["Location"].endswith("/account/password")
    kerry.get("/account/password")  # a page with a fresh token for the form
    kerry_new = "Kerry-New-Password-1"
    resp = kerry.post("/account/password", {"current_password": kerry_temp, "new_password": kerry_new,
                                            "confirm_password": kerry_new})
    assert "Your password has been changed." in body(resp)
    assert "€3,880.00" in kerry.text("/prices?q=brk1042")

    # 9. O'Brien fails 5 times and is locked; the right password is refused; staff unlock; O'Brien gets in.
    obrien = Browser(app)
    for _ in range(5):
        assert obrien.login(SILVER_LOGIN[0], "wrong-password-here").status_code == 401
    assert obrien.login(*SILVER_LOGIN).status_code == 401
    staff.get("/staff/garages/2")
    assert "can log in again" in body(staff.post("/staff/garages/2/unlock"))
    assert obrien.login(*SILVER_LOGIN).status_code == 302

    # 10. Staff disable Murphy while he is logged in; his next request lands on the login page.
    murphy = sessions["bronze"]
    assert murphy.get("/prices").status_code == 200
    staff.get("/staff/garages/1")
    assert "Login turned off" in body(staff.post("/staff/garages/1/disable"))
    gone = murphy.get("/prices")
    assert gone.status_code == 302 and gone.headers["Location"].endswith("/login")
    assert "Login turned on" in body(staff.post("/staff/garages/1/enable"))

    # 11. Staff reset Shannonside: the old session ends, and the temporary password leads to the change page.
    shannonside = sessions["gold"]
    assert shannonside.get("/prices").status_code == 200
    staff.get("/staff/garages/3")
    reset = staff.post("/staff/garages/3/reset-password", {"confirm_reset": "1"})
    shannon_temp = temp_password(reset)
    old = shannonside.get("/prices")
    assert old.status_code == 302 and old.headers["Location"].endswith("/login")
    fresh = Browser(app)
    fresh.login(GOLD_LOGIN[0], shannon_temp)
    assert fresh.get("/prices").headers["Location"].endswith("/account/password")

    # 12. Upload 1 (the seed) lost its saved copy; restoring to before the sample upload rolls back 2 uploads.
    assert "removed to save space" in staff.text("/staff/uploads/1/restore")
    page = staff.text(f"/staff/uploads/{sample_id}/restore")
    resp = staff.post(f"/staff/uploads/{sample_id}/restore",
                      {"seen_version": seen_version(page), "confirm_restore": "1"})
    assert f"Uploads rolled back: {sample_id}, {suspicious_id}." in body(resp)
    expected = [(r.part_number, r.description, r.list_price_cents, r.stock)
                for r in parse_parts_csv((SAMPLE / "parts_catalogue.csv").read_bytes()).rows]
    assert catalogue_rows(app) == sorted(expected)
    assert catalogue_rows(app) == seed_rows

    # 13. A restore page opened before another change is refused when it is posted.
    third = upload_file(staff, "parts_sample.csv", "merge")
    confirm(staff, third, "merge")
    stale_page = staff.text(f"/staff/uploads/{third}/restore")
    stale_version = seen_version(stale_page)
    other = staff.post("/staff/upload", {"mode": "merge"}, follow=False, files={
        "file": (io.BytesIO(b"part_number,description,list_price,stock\nNEW-1,Another part,5.00,1\n"), "one.csv")})
    confirm(staff, int(other.headers["Location"].rsplit("/", 1)[1]), "merge")
    before = catalogue_rows(app)
    resp = staff.post(f"/staff/uploads/{third}/restore", {"seen_version": stale_version, "confirm_restore": "1"})
    assert "The catalogue changed since you opened this page." in body(resp)
    assert catalogue_rows(app) == before and any(r[0] == "NEW-1" for r in before)

    # 14. Back up, delete the parts behind the app's back, restore from the backup.
    made = runner.invoke(args=["backup-db"])
    assert made.exit_code == 0, made.output
    backup = made.output.split("Backup written to ", 1)[1].strip()
    with app.app_context():
        get_db().execute("DELETE FROM parts")
    assert catalogue_rows(app) == []
    restored = runner.invoke(args=["restore-db", backup, "--yes"])
    assert restored.exit_code == 0, restored.output
    assert catalogue_rows(app) == before

    # 15. Log out; the price pages need a login again.
    staff.get("/staff")
    assert staff.post("/logout", follow=False).status_code == 302
    after = staff.get("/prices")
    assert after.status_code == 302 and after.headers["Location"].endswith("/login")
