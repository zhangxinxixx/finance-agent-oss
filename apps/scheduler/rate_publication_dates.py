"""Business dates used by both the yield collector and warehouse freshness check."""

from datetime import date, datetime, time, timedelta

from apps.scheduler.market_hours import NEW_YORK


def treasury_due_date(now: datetime) -> date:
    from pandas.tseries.holiday import GoodFriday, USFederalHolidayCalendar

    day = now.astimezone(NEW_YORK).date() - timedelta(days=1)
    start = day - timedelta(days=14)
    holidays = set(USFederalHolidayCalendar().holidays(start, day).date)
    holidays.update(GoodFriday.dates(str(start), str(day)).date)
    while day.weekday() >= 5 or day in holidays:
        day -= timedelta(days=1)
    return day


def h15_due_date(now: datetime) -> date:
    # Each 16:15 NY H.15 release covers the previous business day's observations.
    local = now.astimezone(NEW_YORK)
    last_release = treasury_due_date(now + timedelta(days=1)) if local.time() >= time(16, 15) else treasury_due_date(now)
    return treasury_due_date(datetime.combine(last_release, time(12), NEW_YORK))
