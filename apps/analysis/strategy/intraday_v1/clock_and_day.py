"""Explicit strategy-day, slot and scheduled event clocks."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .models import utc

BEIJING = ZoneInfo("Asia/Shanghai")
CHICAGO = ZoneInfo("America/Chicago")
ONE_DAY = timedelta(days=1)
PRE_WARNING = timedelta(minutes=30)
POST_EVAL = timedelta(minutes=15)


def resolve_strategy_day(at: datetime) -> date:
    return (utc(at).astimezone(BEIJING) - timedelta(hours=7)).date()


def quiet_hours_cutoff_utc(strategy_day: date) -> datetime:
    return datetime.combine(strategy_day + ONE_DAY, time(2), BEIJING).astimezone(UTC)


def is_quiet_hours(at: datetime) -> bool:
    return 2 <= utc(at).astimezone(BEIJING).hour < 7


def resolve_slot_schedule_utc(strategy_day: date) -> dict[str, datetime]:
    return {
        "ASIA_OPEN": datetime.combine(strategy_day, time(8, 30), BEIJING).astimezone(UTC),
        "EUROPE_PRE": datetime.combine(strategy_day, time(0, 25), CHICAGO).astimezone(UTC),
        "NY_PRE": datetime.combine(strategy_day, time(20), BEIJING).astimezone(UTC),
        "NY_MORNING_REVIEW": datetime.combine(strategy_day, time(10, 25), CHICAGO).astimezone(UTC),
    }


@dataclass(frozen=True)
class EventWindow:
    event_at: datetime
    available_at: datetime

    @property
    def pause_start(self) -> datetime:
        return self.event_at - PRE_WARNING

    @property
    def post_eval_at(self) -> datetime:
        return self.event_at + POST_EVAL


@dataclass(frozen=True)
class EventWindowState:
    as_of: datetime
    valid_until: datetime
    phase: str
    slot_code: str | None
    event: EventWindow | None
    windows: tuple[EventWindow, ...]

    @property
    def new_entry_paused(self) -> bool:
        return self.phase == "EVENT_PAUSE_WINDOW"

    def expiry_for(self, created_at: datetime) -> datetime:
        """First applicable event pause or the quiet-hours cutoff for the originating day."""
        ends = [quiet_hours_cutoff_utc(resolve_strategy_day(created_at))]
        ends.extend(
            max(window.pause_start, window.available_at)
            for window in self.windows
            if max(created_at, window.available_at) < window.post_eval_at
        )
        return min(ends)


def evaluate_event_window(as_of: datetime, major_events: Sequence[Mapping[str, Any]]) -> EventWindowState:
    """Read prefiltered major events with event_time and optional availability."""
    cutoff = utc(as_of)
    windows = []
    for row in major_events:
        available = utc(row["available_at"]) if row.get("available_at") is not None else None
        if available is not None and available > cutoff:
            continue
        event_at = utc(row.get("event_time") or row["scheduled_at"])
        # An undated calendar snapshot attests that its schedule was known at pre-warning.
        windows.append(EventWindow(event_at, available if available is not None else event_at - PRE_WARNING))
    ordered = tuple(sorted(set(windows), key=lambda window: (window.event_at, window.available_at)))
    active = next((window for window in ordered if window.pause_start <= cutoff < window.post_eval_at), None)
    day = resolve_strategy_day(cutoff)
    completed = next(
        (
            window
            for window in reversed(ordered)
            if window.post_eval_at <= cutoff and resolve_strategy_day(window.event_at) == day
        ),
        None,
    )
    upcoming = next((window for window in ordered if cutoff < window.pause_start), None)
    phase = "EVENT_PAUSE_WINDOW" if active else "EVENT_POST_EVAL" if completed else "NORMAL"
    slot = "EVENT_PRE_WARNING" if active else "EVENT_POST_EVAL" if completed else None
    state = EventWindowState(cutoff, quiet_hours_cutoff_utc(day), phase, slot, active or completed or upcoming, ordered)
    return replace(state, valid_until=state.expiry_for(cutoff))


def is_5m_trigger_causally_after_15m(bar_5m_open_at: datetime, confirm_15m_close_at: datetime) -> bool:
    return utc(bar_5m_open_at) >= utc(confirm_15m_close_at)
