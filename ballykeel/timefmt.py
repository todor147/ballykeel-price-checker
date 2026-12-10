"""Time helpers. Store UTC ISO text in the DB, show Dublin time on screen."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

# Needs the tzdata package on Windows (see requirements.txt).
DUBLIN = ZoneInfo("Europe/Dublin")


def utc_now() -> datetime:
    """Current time as an aware UTC datetime. Tests patch this to move the clock."""
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    """Current time as ISO-8601 UTC text, e.g. 2026-12-10T18:05:00+00:00."""
    return utc_now().replace(microsecond=0).isoformat()


def dublin_time(value: str | None) -> str:
    """Jinja filter: '2026-12-10T18:05:00+00:00' -> '10 Dec 2026, 18:05' in Dublin time."""
    if not value:
        return ""
    local = datetime.fromisoformat(value).astimezone(DUBLIN)
    # %d gives a zero-padded day on every OS; "10 Dec 2026, 18:05" (and "05 Jan" for day 5).
    return local.strftime("%d %b %Y, %H:%M")
