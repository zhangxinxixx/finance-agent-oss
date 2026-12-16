"""Local XAUUSD collection policy, separate from provider API availability.

Use the conservative New York trading week (Sunday 18:00 to Friday 17:00)
and the daily 17:00-18:00 maintenance break. Twelve Data's composite API can
serve weekend indicative prices; that does not enable weekend collection.
This recurring policy is not an instrument-specific holiday calendar.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo("America/New_York")


def xauusd_collection_is_open(at: datetime) -> bool:
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("collection clock must include a timezone")
    local = at.astimezone(NEW_YORK)
    weekday = local.weekday()
    if weekday == 5 or (weekday == 6 and local.hour < 18):
        return False
    if weekday == 4 and local.hour >= 17:
        return False
    return not 17 <= local.hour < 18
