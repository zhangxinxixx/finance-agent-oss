"""Reports index, detail, attachments and accepted final-report downloads."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.orm import Session

from apps.api.schemas.common import ArtifactType
from apps.api.schemas.report import ReportAnalysisInputs, ReportArtifact, ReportDetail, ReportsIndex
from apps.api.services.report_service import (
    get_final_report,
    get_final_report_latest,
    get_report_analysis,
    get_report_analysis_inputs,
    get_report_artifact_asset_path,
    get_report_artifacts,
    get_report_detail,
    get_report_evidence,
    get_report_source,
    get_report_visual,
    list_reports_index,
    list_unified_dates,
)
from apps.api.services.dashboard_research_service import project_registered_report
from apps.api.services.gold_workspace_service import build_gold_workspace
from database.queries.report import get_report_detail as get_registered_report
from database.models.engine import get_db

async def _report_read_errors():
    try:
        yield
    except PoolTimeout as exc:
        raise HTTPException(status_code=503, detail="报告服务繁忙，请稍后重试。") from exc


router = APIRouter(dependencies=[Depends(_report_read_errors)])


@router.get("/api/reports/index", response_model=ReportsIndex)
def api_reports_index(
    asset: Annotated[str, Query(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$")] = "XAUUSD",
    *,
    report_type: str | None = None,
    trade_date: date | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    status: str | None = None,
    q: str | None = None,
    today_only: bool = False,
    page: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int | None, Query(ge=1)] = None,
    registered_only: bool = False,
):
    """按交易日、类型、状态或关键词查询报告，日期范围含两端。

    today_only 按上海自然日筛选生成时间，只检查最近日期目录和数据库更新。
    页码从 1 开始。仅提供页码时每页 50 条，每页最多 200 条。
    """
    return list_reports_index(
        asset,
        report_type=report_type,
        trade_date=trade_date.isoformat() if trade_date else None,
        date_from=date_from.isoformat() if date_from else None,
        date_to=date_to.isoformat() if date_to else None,
        status=status,
        q=q,
        today_only=today_only,
        page=page,
        limit=limit,
        registered_only=registered_only,
    )


@router.get("/api/reports/dates")
def api_reports_dates():
    """返回所有可用 trade_date 及其模块覆盖。"""
    return list_unified_dates()


@router.get("/api/reports/{report_id}", response_model=ReportDetail)
def api_report_detail(
    report_id: str, db: Session = Depends(get_db), *, view: Literal["full", "reader"] = "full",
    compact: bool = False,
) -> ReportDetail:
    """返回报告详情。正文页用 view=reader&compact=true，专题研究保留完整冻结输入。"""
    detail = get_report_detail(db, report_id, view=view, compact=compact)
    if detail is None:
        raise HTTPException(status_code=404, detail="Report not found")
    return detail


@router.get("/api/reports/{report_id}/workspace")
def api_report_workspace(report_id: str, db: Session = Depends(get_db)):
    """Open the selected registered research using only its verified historical inputs."""
    detail = get_report_detail(db, report_id, view="artifacts")
    if detail is None or detail.report_id != report_id:
        raise HTTPException(status_code=404, detail="未找到所选报告")
    if (detail.asset != "XAUUSD" or detail.family not in {
            "gold_macro_daily_markdown", "observation_report_markdown", "final_report_markdown",
        } or detail.data_status == "unavailable" or detail.review_status in {"blocked", "rejected"}):
        raise HTTPException(status_code=409, detail="该报告没有可读的同版综合研究")
    item = get_registered_report(db, report_id)
    if item is None:
        raise HTTPException(status_code=404, detail="缺少该版报告登记")
    try:
        research = project_registered_report(db, item)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=409, detail="报告身份或归档材料校验失败") from exc
    if research.get("status") != "available" or research.get("report_id") != report_id:
        raise HTTPException(status_code=409, detail="本版研究输入未通过核验，请查看报告档案")
    workspace = build_gold_workspace(
        macro=research.get("macro"), quotes=None, research={**research, "historical_only": True},
    )
    workspace["read_status"] = {"research": "completed", "macro": "completed" if research.get("macro") else "not_requested",
                                "quotes": "not_requested", "options": "not_requested"}
    return workspace


@router.get("/api/reports/{report_id}/artifacts", response_model=list[ReportArtifact])
def api_report_artifacts(report_id: str, db: Session = Depends(get_db)) -> list[ReportArtifact]:
    artifacts = get_report_artifacts(db, report_id)
    if artifacts is None:
        raise HTTPException(status_code=404, detail="Report not found")
    return artifacts


@router.get("/api/reports/{report_id}/source")
def api_report_source(report_id: str, db: Session = Depends(get_db)):
    payload = get_report_source(db, report_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="Report artifact not found")
    return payload


@router.get("/api/reports/{report_id}/analysis")
def api_report_analysis(report_id: str, db: Session = Depends(get_db)):
    payload = get_report_analysis(db, report_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="Report artifact not found")
    return payload


@router.get("/api/reports/{report_id}/asset/{artifact_type}/{asset_path:path}")
def api_report_artifact_asset(
    report_id: str, artifact_type: ArtifactType, asset_path: str, db: Session = Depends(get_db)
):
    if artifact_type not in {ArtifactType.source_md, ArtifactType.analysis_md, ArtifactType.visual_html}:
        raise HTTPException(status_code=404, detail="Report artifact asset not found")
    path = get_report_artifact_asset_path(db, report_id, artifact_type, asset_path)
    if path is None:
        raise HTTPException(status_code=404, detail="Report artifact asset not found")
    return FileResponse(path)


@router.get("/api/reports/{report_id}/visual")
def api_report_visual(report_id: str, db: Session = Depends(get_db)):
    payload = get_report_visual(db, report_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="Report artifact not found")
    return payload


@router.get("/api/reports/{report_id}/evidence")
def api_report_evidence(report_id: str, db: Session = Depends(get_db)):
    payload = get_report_evidence(db, report_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="Report artifact not found")
    return payload


@router.get("/api/reports/{report_id}/analysis-inputs", response_model=ReportAnalysisInputs)
def api_report_analysis_inputs(report_id: str, db: Session = Depends(get_db)) -> ReportAnalysisInputs:
    payload = get_report_analysis_inputs(db, report_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="Report analysis inputs not found")
    return payload


@router.get("/api/final-report/latest")
def api_final_report_latest():
    """返回最新的 final_report.md 内容。"""
    data = get_final_report_latest()
    if data is None:
        raise HTTPException(status_code=404, detail="Final report not found")
    return data


@router.get("/api/final-report")
def api_final_report(date: str, run_id: str):
    """按日期和 run_id 返回 final_report.md 内容。"""
    data = get_final_report(date=date, run_id=run_id)
    if data is None:
        raise HTTPException(status_code=404, detail="Final report not found")
    return data
