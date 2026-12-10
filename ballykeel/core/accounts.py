"""Account rules: lockout, password checks, temporary passwords, garage form checks. Pure, no database."""
import re
import secrets
from collections.abc import Mapping
from datetime import datetime, timedelta

from ballykeel.core.pricing import LEVELS

MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128
TEMP_PASSWORD_LENGTH = 12
# No 0/O, 1/l/I, so a password read out over the phone is not misheard.
TEMP_PASSWORD_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"

_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{1,19}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def is_locked(locked_until: str | None, now: datetime) -> bool:
    """True while now is before locked_until. At the exact expiry moment the account is open."""
    if not locked_until:
        return False
    return now < datetime.fromisoformat(locked_until)


def lock_expiry(now: datetime) -> str:
    return (now + timedelta(minutes=LOCK_MINUTES)).replace(microsecond=0).isoformat()


def account_status(is_active, locked_until: str | None, now: datetime) -> str:
    """'none' (no login at all) beats 'disabled' beats 'locked' beats 'active'."""
    if is_active is None:  # a garage with no users row (LEFT JOIN gave NULL)
        return "none"
    if not is_active:
        return "disabled"
    if is_locked(locked_until, now):
        return "locked"
    return "active"


def new_password_errors(current: str, new: str, confirm: str) -> list[str]:
    errors = []
    if len(new) < MIN_PASSWORD_LENGTH:
        errors.append(f"The new password must be at least {MIN_PASSWORD_LENGTH} characters.")
    elif len(new) > MAX_PASSWORD_LENGTH:
        errors.append(f"The new password must be {MAX_PASSWORD_LENGTH} characters or fewer.")
    if new != confirm:
        errors.append("The two new passwords don't match.")
    if new == current:
        errors.append("The new password must be different from the current one.")
    return errors


def generate_temp_password() -> str:
    return "".join(secrets.choice(TEMP_PASSWORD_ALPHABET) for _ in range(TEMP_PASSWORD_LENGTH))


def clean_email(raw: str) -> tuple[str, list[str]]:
    email = raw.strip().lower()
    if len(email) > 254 or not _EMAIL_RE.match(email):
        return email, ["Enter a valid email address."]
    return email, []


def clean_garage_fields(form: Mapping[str, str], *, new_account: bool) -> tuple[dict, list[str]]:
    """Clean the garage form. Returns (cleaned values, error messages).

    new_account=True also checks the account code and price level (they are not editable later).
    """
    errors: list[str] = []
    out: dict = {}
    if new_account:
        code = form.get("account_code", "").strip().upper()
        if not _CODE_RE.match(code):
            errors.append("Account code must be 2 to 20 letters, digits or hyphens, e.g. BK-1004.")
        out["account_code"] = code
        level = form.get("price_level", "")
        if level not in LEVELS:
            errors.append("Choose Bronze, Silver or Gold.")
        out["price_level"] = level
    name = form.get("name", "").strip()
    if not name:
        errors.append("Enter the garage name.")
    elif len(name) > 100:
        errors.append("Garage name must be 100 characters or fewer.")
    out["name"] = name
    town = form.get("town", "").strip()
    if len(town) > 60:
        errors.append("Town must be 60 characters or fewer.")
    out["town"] = town
    email, email_errors = clean_email(form.get("email", ""))
    errors.extend(email_errors)
    out["email"] = email
    return out, errors
