"""Shared pytest fixtures: a fresh temp database per test, seeded like the demo."""
import io
from pathlib import Path

import pytest

from ballykeel import create_app
from ballykeel.cli import seed_users_and_garages
from ballykeel.core.csv_import import parse_parts_csv
from ballykeel.data import uploads
from ballykeel.db import get_db, init_db
from ballykeel.timefmt import utc_now_iso

SAMPLE = Path(__file__).parents[1] / "sample_data"

STAFF_LOGIN = ("counter@ballykeel.test", "Counter-Demo-2026!")
BRONZE_LOGIN = ("murphys@garage.test", "Bronze-Demo-2026!")
SILVER_LOGIN = ("obrien@garage.test", "Silver-Demo-2026!")
GOLD_LOGIN = ("shannonside@garage.test", "Gold-Demo-2026!")

# (part_number, description, list_price_cents, stock)
TEST_PARTS = [
    ("BRK-1042", "Front brake pads Ford Focus 2015-2018", 4850, 22),
    ("BRK-1043", "Rear brake pads Ford Focus 2015-2018", 3990, 14),
    ("FLT-0310", "Oil filter VW 1.6 TDI", 950, 120),
    ("WPR-2400", "Wiper blade 24 inch", 1420, 0),
    ("EXH-7710", "Exhaust clamp 50mm", 680, 15),
]


def insert_part(db, part_number, description, list_price_cents, stock):
    """Insert one part directly. Tests use this to build bigger catalogues."""
    db.execute(
        "INSERT INTO parts (part_number, description, list_price_cents, stock, updated_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (part_number, description, list_price_cents, stock, utc_now_iso()),
    )


def csv_bytes(parts) -> bytes:
    """Build CSV text from (part_number, description, list_price_cents, stock) tuples."""
    lines = ["part_number,description,list_price,stock"]
    for pn, desc, cents, stock in parts:
        lines.append(f"{pn},{desc},{cents // 100}.{cents % 100:02d},{stock}")
    return ("\n".join(lines) + "\n").encode("utf-8")


def seed_test_catalogue(db, staff_id):
    """Load TEST_PARTS through the real import path (upload #1, applied by the staff user)."""
    parsed = parse_parts_csv(csv_bytes(TEST_PARTS))
    upload_id = uploads.create_pending_upload(
        db, user_id=staff_id, filename="base.csv", mode="merge", parsed=parsed)
    uploads.apply_upload(db, upload_id, mode="merge",
                         seen_version=uploads.current_version(db), user_id=staff_id)


@pytest.fixture
def make_app(tmp_path):
    """Factory so a test can build an app with different config (for example CSRF on)."""
    def _make(**overrides):
        config = {
            "TESTING": True,
            "DATABASE": str(tmp_path / "test.sqlite"),
            "SECRET_KEY": "test",
            "WTF_CSRF_ENABLED": False,
            "PASSWORD_HASH_METHOD": "pbkdf2:sha256:1000",  # fast hashing for tests
            "BACKUP_DIR": str(tmp_path / "backups"),  # never the real home folder
        }
        config.update(overrides)
        app = create_app(config)
        with app.app_context():
            init_db()
            db = get_db()
            staff_id = seed_users_and_garages(db, config["PASSWORD_HASH_METHOD"])
            seed_test_catalogue(db, staff_id)
        return app
    return _make


@pytest.fixture
def app(make_app):
    return make_app()


@pytest.fixture
def client(app):
    return app.test_client()


def login(client, email, password):
    return client.post("/login", data={"email": email, "password": password})


def logout(client):
    return client.post("/logout")


def upload(client, content: bytes, mode="merge", filename="parts.csv"):
    """Post a CSV to the staff upload route."""
    data = {"file": (io.BytesIO(content), filename)}
    if mode is not None:
        data["mode"] = mode
    return client.post("/staff/upload", data=data, content_type="multipart/form-data")
