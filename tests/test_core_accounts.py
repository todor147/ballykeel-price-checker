"""Pure tests for core/accounts.py (no database, no Flask)."""
from datetime import UTC, datetime, timedelta

import pytest

from ballykeel.core.accounts import (
    LOCK_MINUTES,
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    TEMP_PASSWORD_ALPHABET,
    TEMP_PASSWORD_LENGTH,
    account_status,
    clean_garage_fields,
    generate_temp_password,
    is_locked,
    lock_expiry,
    new_password_errors,
)

NOW = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)


def test_is_locked_boundaries():
    until = (NOW + timedelta(minutes=5)).isoformat()
    assert is_locked(until, NOW) is True
    assert is_locked(until, NOW + timedelta(minutes=5) - timedelta(seconds=1)) is True
    assert is_locked(until, NOW + timedelta(minutes=5)) is False  # open at the exact expiry moment
    assert is_locked(None, NOW) is False and is_locked("", NOW) is False


def test_lock_expiry_is_15_minutes_and_whole_seconds():
    assert LOCK_MINUTES == 15
    assert lock_expiry(NOW.replace(microsecond=999)) == "2026-12-10T12:15:00+00:00"


def test_account_status_order():
    future = (NOW + timedelta(minutes=1)).isoformat()
    assert account_status(1, None, NOW) == "active"
    assert account_status(1, future, NOW) == "locked"
    assert account_status(0, future, NOW) == "disabled"  # disabled beats locked
    assert account_status(None, None, NOW) == "none"  # a garage with no login row
    assert account_status(None, future, NOW) == "none"


def test_new_password_errors():
    ok = "a" * MIN_PASSWORD_LENGTH
    assert new_password_errors("old", ok, ok) == []
    assert new_password_errors("old", "a" * (MIN_PASSWORD_LENGTH - 1), "a" * (MIN_PASSWORD_LENGTH - 1)) == [
        f"The new password must be at least {MIN_PASSWORD_LENGTH} characters."]
    long = "a" * (MAX_PASSWORD_LENGTH + 1)
    assert new_password_errors("old", long, long) == [
        f"The new password must be {MAX_PASSWORD_LENGTH} characters or fewer."]
    assert new_password_errors("old", "a" * MAX_PASSWORD_LENGTH, "a" * MAX_PASSWORD_LENGTH) == []
    assert new_password_errors("old", ok, ok + "x") == ["The two new passwords don't match."]
    assert new_password_errors(ok, ok, ok) == ["The new password must be different from the current one."]


def test_generate_temp_password_length_and_alphabet():
    for _ in range(50):
        pw = generate_temp_password()
        assert len(pw) == TEMP_PASSWORD_LENGTH == 12
        assert set(pw) <= set(TEMP_PASSWORD_ALPHABET)
    assert not set("0O1lI") & set(TEMP_PASSWORD_ALPHABET)
    assert len({generate_temp_password() for _ in range(20)}) > 1


GOOD = {"account_code": " bk-1004 ", "price_level": "gold", "name": " Kerry Kars ", "town": " Tralee ",
        "email": "  Kerry@Garage.TEST "}


def test_clean_garage_fields_cleans_and_accepts():
    out, errors = clean_garage_fields(GOOD, new_account=True)
    assert errors == []
    assert out == {"account_code": "BK-1004", "price_level": "gold", "name": "Kerry Kars",
                   "town": "Tralee", "email": "kerry@garage.test"}


def test_clean_garage_fields_empty_town_is_allowed():
    out, errors = clean_garage_fields({**GOOD, "town": ""}, new_account=True)
    assert errors == [] and out["town"] == ""


def test_clean_garage_fields_edit_ignores_code_and_level():
    out, errors = clean_garage_fields({"name": "A", "town": "", "email": "a@b.ie"}, new_account=False)
    assert errors == [] and "account_code" not in out and "price_level" not in out


@pytest.mark.parametrize("field,value,message", [
    ("account_code", "x", "Account code must be 2 to 20 letters, digits or hyphens, e.g. BK-1004."),
    ("price_level", "platinum", "Choose Bronze, Silver or Gold."),
    ("name", "  ", "Enter the garage name."),
    ("name", "n" * 101, "Garage name must be 100 characters or fewer."),
    ("town", "t" * 61, "Town must be 60 characters or fewer."),
    ("email", "not-an-email", "Enter a valid email address."),
])
def test_clean_garage_fields_messages(field, value, message):
    _out, errors = clean_garage_fields({**GOOD, field: value}, new_account=True)
    assert errors == [message]


def test_dublin_time_handles_empty_values_and_converts_utc():
    from ballykeel.timefmt import dublin_time
    assert dublin_time(None) == "" and dublin_time("") == ""
    assert dublin_time("2026-12-10T18:05:00+00:00") == "10 Dec 2026, 18:05"
    assert dublin_time("2026-07-01T10:00:00+00:00") == "01 Jul 2026, 11:00"  # summer time
