"""Event flow routes extracted from the main FastAPI entrypoint."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AwareDatetime
from sqlalchemy.orm import Session

from apps.api.schemas.event_flow import EventFlowActionRequest, EventFlowActionResponse, EventFlowBriefLinkRequest
from apps.api.services import event_flow_action_service
from apps.api.services.page_calendar_read_model_service import get_calendar_summary
from database.models.engine import get_db

router = APIRouter()


def _event_view(
    archive_date: Annotated[date | None, Query(alias="date")] = None,
    run_id: Annotated[str | None, Query(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$", max_length=128)] = None,
    as_of: AwareDatetime | None = None,
) -> dict:
    from apps.api.services.event_flow_editions import EventFlowEditionConflict
    from apps.api.services.event_flow_service import build_event_flow_edition, build_event_flow_overview

    if archive_date is None:
        if run_id or as_of:
            raise HTTPException(422, "按批次或截止时间查询需要同时提供归档日期")
        return build_event_flow_overview()
    try:
        view = build_event_flow_edition(archive_date.isoformat(), run_id=run_id, as_of=as_of)
    except EventFlowEditionConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    if view is None:
        raise HTTPException(404, "指定日期或批次的事件快照不可用")
    return view


EventView = Annotated[dict, Depends(_event_view)]


@router.get("/api/events/flow/overview")
def api_event_flow_overview(
    overview: EventView, include_report_inputs: bool = False, view: Literal["full", "compact", "summary"] = "full",
):
    """同一批次的完整归档、事件列表或首页摘要。"""
    from apps.api.services.event_flow_editions import reader_headlines
    from apps.api.services.event_flow_service import _PROJECT_ROOT, build_event_flow_report_inputs

    result = overview.copy()
    if view == "summary":
        fields = ("date", "run_id", "as_of", "status", "source", "updated_at", "brief_summary", "warnings")
        result = {key: overview.get(key) for key in fields}
    elif view == "compact" and overview.get("events"):
        # Rows already carry their matched mainlines. Keep the standalone
        # documents when their links are the only timeline available.
        result.pop("gold_macro_overview", None)
        result.pop("gold_mainlines", None)
    if include_report_inputs:
        inputs = build_event_flow_report_inputs(overview)
        result["report_inputs"] = {"actionable_inputs": inputs["actionable_inputs"]} if view == "compact" else inputs
    if view != "full" and (titles := reader_headlines(result, _PROJECT_ROOT)):
        result["headline_translations"] = titles
    return result


@router.get("/api/events/gold-briefs")
def api_gold_briefs():
    """最近 24 小时黄金快讯的已发布中文快照。"""
    from apps.api.services.gold_flash_service import get_gold_flash

    from apps.api.services._storage import report_storage_root
    from apps.features.macro.fomc_editions import latest_fomc_brief

    root, now = report_storage_root(), datetime.now(UTC)
    brief = latest_fomc_brief(root, now)
    # The live desk spans the meeting and the final next-day transcript check.
    if brief and now.date() > date.fromisoformat(brief["meeting_date"]) + timedelta(days=1):
        brief = None
    return {**get_gold_flash(root=root, now=now), "fomc": brief}


@router.get("/api/events/fomc-briefs/{meeting_date}")
def api_fomc_brief(meeting_date: date):
    """Return the dated research edition even after the event leaves the live desk."""
    from apps.api.services._storage import report_storage_root
    from apps.features.macro.fomc_editions import latest_fomc_brief

    brief = latest_fomc_brief(report_storage_root(), datetime.now(UTC), meeting_date=meeting_date)
    if brief is None:
        raise HTTPException(status_code=404, detail="尚无这次会议的专题")
    return brief


@router.get("/api/events/briefs")
def api_event_flow_briefs():
    """返回事件流当日快讯 / 金十文章只读 read model。"""
    from apps.api.services.event_flow_service import build_event_flow_briefs

    return build_event_flow_briefs()


@router.get("/api/events")
def api_event_flow_events():
    """返回事件流事件列表只读 read model。"""
    from apps.api.services.event_flow_service import build_event_flow_events

    return build_event_flow_events()


@router.get("/api/events/calendar-summary")
def api_event_calendar_summary():
    """Return the DWS/ADS economic-calendar projection used by pages."""
    return get_calendar_summary()


@router.get("/api/events/report-inputs")
def api_event_flow_report_inputs(overview: EventView):
    """返回事件流报告输入只读 read model。"""
    from apps.api.services.event_flow_service import build_event_flow_report_inputs

    return build_event_flow_report_inputs(overview)


@router.get("/api/events/{event_id}")
def api_event_flow_event_detail(event_id: str, overview: EventView):
    """返回单条事件详情 read model。"""
    from apps.api.services.event_flow_service import build_event_flow_event_detail

    data = build_event_flow_event_detail(event_id, overview=overview)
    if data is None:
        raise HTTPException(status_code=404, detail="Event not found")
    return data


@router.get("/api/events/{event_id}/impact")
def api_event_flow_event_impact(event_id: str, overview: EventView):
    """返回单条事件影响分析 read model。"""
    from apps.api.services.event_flow_service import build_event_flow_impact

    data = build_event_flow_impact(event_id, overview=overview)
    if data is None:
        raise HTTPException(status_code=404, detail="Event not found")
    return data


@router.get("/api/events/{event_id}/market-reaction")
def api_event_flow_event_market_reaction(event_id: str, overview: EventView):
    """返回单条事件行情反应 read model。"""
    from apps.api.services.event_flow_service import build_event_flow_market_reaction

    data = build_event_flow_market_reaction(event_id, overview=overview)
    if data is None:
        raise HTTPException(status_code=404, detail="Event not found")
    return data


@router.post("/api/events/briefs/{brief_id}/link", response_model=EventFlowActionResponse)
def api_event_flow_brief_link(
    brief_id: str,
    body: EventFlowBriefLinkRequest,
    db: Session = Depends(get_db),
) -> EventFlowActionResponse:
    """登记 brief -> event 归并请求。"""
    return event_flow_action_service.register_brief_link(db, brief_id, body)


@router.post("/api/events/briefs/{brief_id}/ignore", response_model=EventFlowActionResponse)
def api_event_flow_brief_ignore(
    brief_id: str,
    body: EventFlowActionRequest,
    db: Session = Depends(get_db),
) -> EventFlowActionResponse:
    """登记 brief 忽略请求。"""
    return event_flow_action_service.register_brief_ignore(db, brief_id, body)


@router.post("/api/events/report-inputs/{input_id}/include", response_model=EventFlowActionResponse)
def api_event_flow_report_input_include(
    input_id: str,
    body: EventFlowActionRequest,
    db: Session = Depends(get_db),
) -> EventFlowActionResponse:
    """登记 report input 纳入请求。"""
    return event_flow_action_service.register_report_input_include(db, input_id, body)


@router.post("/api/events/report-inputs/{input_id}/exclude", response_model=EventFlowActionResponse)
def api_event_flow_report_input_exclude(
    input_id: str,
    body: EventFlowActionRequest,
    db: Session = Depends(get_db),
) -> EventFlowActionResponse:
    """登记 report input 排除请求。"""
    return event_flow_action_service.register_report_input_exclude(db, input_id, body)


@router.post("/api/events/{event_id}/review", response_model=EventFlowActionResponse)
def api_event_flow_event_review(
    event_id: str,
    body: EventFlowActionRequest,
    db: Session = Depends(get_db),
) -> EventFlowActionResponse:
    """登记单事件人工复核请求。"""
    return event_flow_action_service.register_event_review(db, event_id, body)
