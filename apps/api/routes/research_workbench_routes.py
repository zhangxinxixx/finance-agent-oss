"""Read-only gold workspace and research workbench routes."""
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session

from apps.api.routes.llm_audit_routes import require_audit_reader
from apps.api.schemas.research_workbench import (
    MacroDailyModelDraft, ResearchWorkbenchV1, ResearchWorkbenchVersionsV1, ResearchWorkbenchFulltextV1,
)
from apps.api.services.research_workbench_service import WorkbenchReadError, get_research_workbench
from apps.api.services.research_workbench_delivery import (
    get_research_workbench_versions, get_research_workbench_fulltext,
)
from database.models.engine import get_db

router = APIRouter()


@router.get(
    "/api/gold/workspace/revisions/{task_id}", response_class=Response,
    dependencies=[Depends(require_audit_reader)],
)
def macro_daily_revision_copy(task_id: UUID, request: Request, db: Session = Depends(get_db)):
    from apps.api.services.dashboard_research_service import get_macro_daily_model_draft, get_macro_daily_revision_copy

    accepts = {part.split(";")[0].strip() for part in request.headers.get("accept", "").lower().split(",")
               if not any(param.strip() in {"q=0", "q=0.0", "q=0.00", "q=0.000"} for param in part.split(";")[1:])}
    if "application/pdf" not in accepts or "text/html" in accepts or "application/xhtml+xml" in accepts:
        if not get_macro_daily_model_draft(db, task_id, metadata_only=True):
            raise HTTPException(status_code=404, detail="研究原稿不可用")
        return RedirectResponse(f"/reports/drafts/{task_id}", headers={"Cache-Control": "private, no-store"})

    copy = get_macro_daily_revision_copy(db, task_id)
    if copy is None:
        raise HTTPException(status_code=404, detail="校订稿不可用")
    return Response(content=copy, media_type="application/pdf", headers={
        "Content-Disposition": 'inline; filename="gold-weekend-review.pdf"',
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    })


@router.get(
    "/api/gold/workspace/drafts/{task_id}", response_model=MacroDailyModelDraft,
    dependencies=[Depends(require_audit_reader)],
)
def macro_daily_model_draft(task_id: UUID, response: Response, db: Session = Depends(get_db)):
    from apps.api.services.dashboard_research_service import get_macro_daily_model_draft

    draft = get_macro_daily_model_draft(db, task_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="研究原稿不可用")
    response.headers["Cache-Control"] = "private, no-store"
    return draft


@router.get("/api/gold/workspace/options")
def api_gold_workspace_options():
    """CME structure projection. Does not reread macro, quotes, or research."""
    from apps.api.services.gold_workspace_service import get_gold_workspace_options

    return get_gold_workspace_options()


@router.get("/api/gold/workspace")
def api_gold_workspace(
    include_options: bool = True,
    refresh: bool = Query(False, description="Each request already reads current storage. Refresh does not trigger collection."),
    include_topics: bool = True,
    include_commentary: bool = True,
):
    """黄金核心工作台；行情观测和注册研究分别标注截止。"""
    from apps.api.services.gold_workspace_service import get_gold_workspace

    return get_gold_workspace(include_options=include_options, include_topics=include_topics,
                              include_commentary=include_commentary)


@router.get("/api/research/workbench", response_model=ResearchWorkbenchV1)
def research_workbench(
    mode: Literal["observation", "frozen_research"] = "observation",
    snapshot_id: str | None = Query(None, min_length=1, max_length=255),
    run_id: str | None = Query(None, min_length=1, max_length=255),
    result_id: str | None = Query(None, min_length=1, max_length=36),
    view_id: str | None = Query(None, min_length=1, max_length=128),
    db: Session = Depends(get_db),
):
    try:
        return get_research_workbench(db, mode=mode, snapshot_id=snapshot_id, run_id=run_id,
                                      result_id=result_id, view_id=view_id)
    except WorkbenchReadError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"reason": exc.reason}) from None


@router.get("/api/research/workbench/versions", response_model=ResearchWorkbenchVersionsV1)
def research_workbench_versions(
    limit: int = Query(30, ge=1, le=50),
    snapshot_id: str | None = Query(None, min_length=1, max_length=255),
    db: Session = Depends(get_db),
):
    try:
        return get_research_workbench_versions(db, snapshot_id=snapshot_id, limit=limit)
    except WorkbenchReadError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"reason": exc.reason}) from None


@router.get("/api/research/workbench/fulltext", response_model=ResearchWorkbenchFulltextV1)
def research_workbench_fulltext(
    result_id: str = Query(..., min_length=1, max_length=36),
    view_id: str = Query(..., min_length=1, max_length=128),
    snapshot_id: str | None = Query(None, min_length=1, max_length=255),
    run_id: str | None = Query(None, min_length=1, max_length=255),
    db: Session = Depends(get_db),
):
    try:
        return get_research_workbench_fulltext(db, result_id=result_id, view_id=view_id,
                                              snapshot_id=snapshot_id, run_id=run_id)
    except WorkbenchReadError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"reason": exc.reason}) from None
