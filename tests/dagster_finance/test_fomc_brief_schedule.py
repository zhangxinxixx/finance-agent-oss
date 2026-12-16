from datetime import UTC, date, datetime, timedelta
import json

import httpx
import pytest
from dagster import DefaultScheduleStatus, SkipReason, build_schedule_context, validate_run_config

from apps.collectors.news.base import RawNewsItem
from apps.collectors.news import fomc_calendar
from apps.collectors.news.fomc_announcement_times import collect_announcement_times, confirmed_meetings, parse_monthly_hours
from dagster_finance.definitions import defs
from dagster_finance.schedules.fomc_brief_schedule import fomc_brief_watch


def month_html(day: date, decision="2:00 p.m.", press="2:30 p.m."):
    def row(title, hour, number):
        return (f'<div class="panel-body"><div class="row"><div class="col-xs-2"><p>{hour}</p></div>'
                f'<div class="col-xs-7"><p>{title}</p></div><div class="col-xs-3"><p>{number}</p></div></div></div>')
    return (f'<div class="row-title"><h4>{day:%B %Y}</h4></div>'
            + row("FOMC Minutes", "12:12 p.m.", day.day) + row("FOMC Meeting", decision, day.day)
            + row("<a>FOMC Press Conference</a>", press, day.day))


@pytest.mark.parametrize("day,hour", [(date(2026, 12, 9), 19), (date(2026, 9, 16), 18)])
def test_monthly_rows_are_confirmed_in_eastern_time(day, hour):
    slots = parse_monthly_hours(month_html(day), day)
    assert slots["decision_at"] == f"{day}T{hour}:00:00+00:00"
    assert slots["press_at"] == f"{day}T{hour}:30:00+00:00"
    assert parse_monthly_hours(month_html(day, press="TBA"), day) is None
    assert parse_monthly_hours(month_html(day), day + timedelta(days=1)) is None
    assert parse_monthly_hours(month_html(date(2027, day.month, day.day)), day) is None


def test_confirmed_calendar_registration_and_revision(tmp_path):
    day = datetime.now(UTC).date()
    item = RawNewsItem(source_key="fomc_calendar", source_name="Fed", source_type="official", feed_key="fomc_meetings",
                       title="meeting", url="https://www.federalreserve.gov", domain="federalreserve.gov",
                       published_at=day.isoformat(), fetched_at=day.isoformat(), event_type="fomc_meeting",
                       raw_payload={"end_date": day.isoformat()})
    args = dict(items=[item], storage_root=tmp_path, fetched_at=datetime.now(UTC).isoformat(), annual_raw_ref="raw/year")
    def publish(body, code=200):
        with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(code, text=body))) as c:
            return collect_announcement_times(client=c, **args)
    refs, warnings = publish(month_html(day))
    assert not warnings and (tmp_path / refs[0]["raw_path"]).is_file()
    assert confirmed_meetings(tmp_path, datetime.now(UTC))[0]["meeting_date"] == day.isoformat()
    _, warnings = publish("", code=503)
    assert warnings and confirmed_meetings(tmp_path, datetime.now(UTC))
    _, warnings = publish(month_html(day, press="TBA"))
    assert warnings and not confirmed_meetings(tmp_path, datetime.now(UTC))


def test_regular_annual_ingestion_records_the_verified_monthly_clock(tmp_path, monkeypatch):
    day = date(2026, 12, 9)
    annual = """<div class="panel panel-default"><div class="panel-heading"><h4>
    <a id="2026">2026 FOMC Meetings</a></h4></div><div class="row fomc-meeting">
    <div class="fomc-meeting__month"><strong>December</strong></div>
    <div class="fomc-meeting__date">8-9*</div></div></div>"""
    monkeypatch.setattr(fomc_calendar, "utc_now_iso", lambda: "2026-12-09T05:00:00+00:00")
    def respond(request):
        source = annual if str(request.url) == fomc_calendar.FOMC_CALENDAR_URL else month_html(day)
        return httpx.Response(200, text=source)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = fomc_calendar.collect_fomc_calendar(retrieved_date=day.isoformat(), storage_root=tmp_path, client=client)
    assert result.status == "success"
    assert result.items[0].raw_payload["time_status"] == "unavailable"
    assert result.source_refs[-1]["source_ref"] == "fomc_calendar:clock:2026-12-09"
    assert confirmed_meetings(tmp_path, datetime.now(UTC))[0]["decision_at"] == "2026-12-09T19:00:00+00:00"


def test_schedule_stages_round_to_one_tick_and_keep_utc_identity(monkeypatch, tmp_path):
    day = date(2026, 12, 9)
    slots = parse_monthly_hours(month_html(day), day)
    root = tmp_path / "features/fomc_calendar/announcement_times/2026-12-08"
    root.mkdir(parents=True)
    (root / "180000000000.json").write_text(json.dumps({"observed_at": "2026-12-08T18:00:00+00:00", "meetings": [slots]}))
    monkeypatch.setenv("FINANCE_AGENT_STORAGE_ROOT", str(tmp_path))
    job = defs.get_job_def("fomc_brief_job")
    assert defs.get_schedule_def("fomc_brief_watch").default_status == DefaultScheduleStatus.STOPPED

    for at, stage in [("2026-12-08T19:00:00Z", "preview"), ("2026-12-10T02:00:00+08:00", "final_preview"),
                      ("2026-12-10T02:55:00+08:00", "pricing_lock"),
                      ("2026-12-10T03:00:00+08:00", "statement"), ("2026-12-10T03:05:00+08:00", "statement_check"),
                      ("2026-12-10T03:30:00+08:00", "press_conference"), ("2026-12-10T04:00:00+08:00", "press_check"),
                      ("2026-12-10T05:00:00+08:00", "reaction"), ("2026-12-10T09:30:00+08:00", "transcript_check"),
                      ("2026-12-11T03:30:00+08:00", "final_check")]:
        req = fomc_brief_watch(build_schedule_context(scheduled_execution_time=datetime.fromisoformat(at)))
        assert req.run_key == f"fomc:2026-12-09:{stage}"
        config = req.run_config["ops"]["fomc_brief_op"]["config"]
        assert config["stage"] == stage and config["press_at"] == slots["press_at"]
        validate_run_config(job, req.run_config)
    for at in ("2026-12-08T15:00:00Z", "2026-12-09T19:10:00Z", "2026-12-12T19:00:00Z"):
        assert isinstance(fomc_brief_watch(build_schedule_context(scheduled_execution_time=datetime.fromisoformat(at))), SkipReason)
