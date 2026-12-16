"""Confirm announcement hours from the Fed's monthly calendar for scheduled meeting days."""

from calendar import month_name
from datetime import UTC, date, datetime, timedelta
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
import httpx

from apps.collectors.news.base import RawNewsItem, archive_news_payload
from apps.runtime.immutable_artifact import immutable_json_item, write_immutable_artifact_bundle


_ARCHIVE = Path("features/fomc_calendar/announcement_times")
_NEW_YORK = ZoneInfo("America/New_York")


def monthly_url(day: date) -> str:
    return f"https://www.federalreserve.gov/newsevents/{day.year}-{month_name[day.month].lower()}.htm"


def parse_monthly_hours(html: str, day: date) -> dict | None:
    soup = BeautifulSoup(html, "html.parser")
    heading = soup.select_one(".row-title h4")
    if heading is None or heading.get_text(strip=True) != f"{month_name[day.month]} {day.year}":
        return None
    times: dict[str, datetime] = {}
    labels = {"FOMC Meeting": "decision_at", "FOMC Press Conference": "press_at"}
    for row in soup.select(".panel-body > .row"):
        label = row.select_one(".col-xs-7 > p")
        release_day = row.select_one(".col-xs-3 > p")
        clock = row.select_one(".col-xs-2 > p")
        key = labels.get(label.get_text(" ", strip=True)) if label else None
        if not key or release_day is None or release_day.get_text(strip=True) != str(day.day) or clock is None:
            continue
        match = re.fullmatch(r"(\d{1,2}):(\d{2})\s*([ap])\.?m\.?", clock.get_text(strip=True), re.I)
        if not match:
            continue
        hour, minute = int(match[1]), int(match[2])
        if not 1 <= hour <= 12 or minute >= 60 or key in times:
            return None
        hour = hour % 12 + (12 if match[3].lower() == "p" else 0)
        times[key] = datetime(day.year, day.month, day.day, hour, minute, tzinfo=_NEW_YORK).astimezone(UTC)
    if times.keys() != {"decision_at", "press_at"} or times["press_at"] <= times["decision_at"]:
        return None
    return {"meeting_date": day.isoformat(), "calendar_url": monthly_url(day),
            **{name: stamp.isoformat() for name, stamp in times.items()}}


def collect_announcement_times(*, client, items: list[RawNewsItem], storage_root: Path, fetched_at: str,
                               annual_raw_ref: str) -> tuple[list[dict], list[str]]:
    anchor = datetime.fromisoformat(fetched_at).astimezone(_NEW_YORK).date()
    days = sorted({date.fromisoformat(item.raw_payload["end_date"]) for item in items
                   if item.event_type == "fomc_meeting"})
    days = [day for day in days if anchor - timedelta(days=2) <= day <= anchor + timedelta(days=7)]
    refs, warnings, meetings = [], [], []
    for day in days:
        url = monthly_url(day)
        ref = {"source": "fomc_calendar", "source_ref": f"fomc_calendar:clock:{day}",
               "feed_key": "monthly_announcement_times", "source_url": url}
        try:
            response = client.get(url)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            warnings.append(f"FOMC monthly calendar unavailable for {day}: {type(exc).__name__}")
            refs.append({**ref, "status": "unavailable", "reason_code": "monthly_fetch_failed"})
            continue
        observed = datetime.now(UTC)
        raw_path = archive_news_payload(
            storage_root=storage_root, layer="raw", source_key="fomc_calendar", retrieved_date=observed.date().isoformat(),
            name=f"monthly_times_{day}", payload={"url": url, "html": response.text, "fetched_at": observed.isoformat()},
        )
        meeting = parse_monthly_hours(response.text, day)
        if meeting:
            meetings.append({**meeting, "raw_ref": raw_path})
            refs.append({**ref, "status": "available", "raw_path": raw_path})
        else:
            warnings.append(f"FOMC monthly calendar does not confirm both hours for {day}")
            refs.append({**ref, "status": "unavailable", "reason_code": "clock_not_confirmed", "raw_path": raw_path})

    # A failed fetch is no evidence of cancellation. A published calendar lacking
    # the two times *does* revoke the previous clock for that meeting.
    if not any(ref.get("reason_code") == "monthly_fetch_failed" for ref in refs):
        stamp = datetime.now(UTC)
        filename = stamp.strftime("%H%M%S%f.json")
        path = storage_root / _ARCHIVE / stamp.date().isoformat() / filename
        payload = {"observed_at": stamp.isoformat(), "annual_raw_ref": annual_raw_ref, "meetings": meetings}
        write_immutable_artifact_bundle([immutable_json_item(path, payload)], storage_root=storage_root)
    return refs, warnings


def confirmed_meetings(storage_root: Path, at: datetime) -> list[dict]:
    tick = at.astimezone(UTC)
    # Calendar ingestion collects a week ahead and the final check is one day after release.
    for offset in range(10):
        directory = storage_root / _ARCHIVE / (tick.date() - timedelta(days=offset)).isoformat()
        for path in sorted(directory.glob("*.json"), reverse=True):
            snapshot = json.loads(path.read_text(encoding="utf-8"))
            if datetime.fromisoformat(snapshot["observed_at"]) <= tick:
                return snapshot["meetings"]
    return []
