"""Immutable saved research delivery, separate from mutable AgentOutput rows."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, CheckConstraint, Date, ForeignKey, Index, String, UniqueConstraint, event
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from database.models.analysis import JSONB_COMPAT, AnalysisSnapshot
from database.models.cme_evidence import EvidenceUTCDateTime


class ResearchWorkbenchResultBase(DeclarativeBase):
    pass


class ResearchWorkbenchResult(ResearchWorkbenchResultBase):
    __tablename__ = "research_workbench_results"
    __table_args__ = (
        UniqueConstraint("snapshot_id", "run_id", name="uq_research_workbench_snapshot_run"),
        CheckConstraint("schema_version = 'research_workbench_result.v1'", name="ck_research_workbench_schema"),
        CheckConstraint("status IN ('ready','partial','blocked')", name="ck_research_workbench_status"),
        CheckConstraint("execution_allowed = false", name="ck_research_workbench_execution"),
        CheckConstraint(
            "length(content_hash)=64 AND length(snapshot_content_hash)=64", name="ck_research_workbench_hashes"
        ),
        Index("ix_research_workbench_asset_produced", "asset", "produced_at", "result_id"),
    )

    result_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    schema_version: Mapped[str] = mapped_column(String(64), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(String(255), nullable=False)
    run_id: Mapped[str] = mapped_column(String(255), nullable=False)
    snapshot_db_id: Mapped[str] = mapped_column(ForeignKey(AnalysisSnapshot.id, ondelete="RESTRICT"), nullable=False)
    snapshot_content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    asset: Mapped[str] = mapped_column(String(32), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    producer_version: Mapped[str] = mapped_column(String(128), nullable=False)
    produced_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime(), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB_COMPAT, nullable=False)
    source_bindings: Mapped[list] = mapped_column(JSONB_COMPAT, nullable=False)
    execution_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


@event.listens_for(ResearchWorkbenchResult, "before_update")
@event.listens_for(ResearchWorkbenchResult, "before_delete")
def _immutable(*_args):
    raise ValueError("research_workbench_result_immutable")
