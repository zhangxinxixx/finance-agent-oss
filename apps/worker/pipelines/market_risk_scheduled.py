"""One local research draft per completed US week, independent of the gold weekly review."""

from datetime import UTC, date, datetime, time, timedelta
import json
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.worker.gold_session_evidence import BJT
from apps.worker.pipelines import market_risk_weekly as weekly
from apps.worker.pipelines import policy_liquidity
from database.models.report import ReportItem


def trade_date(scheduled_for: datetime) -> date:
    if scheduled_for.utcoffset() is None:
        raise ValueError("weekly schedule needs an explicit time zone")
    slot = scheduled_for.astimezone(BJT)
    if slot.weekday() != 6 or slot.time() != time(12, 30):
        raise ValueError("expected Sunday 12:30 Asia/Shanghai")
    return slot.date() - timedelta(days=2)


def collect(db: Session, root: Path, day: date, scheduled_for: datetime, dagster_run_id: str):
    # Refresh first, before binding a new Friday edition. Reading a report never enters this path.
    with Session(db.get_bind()) as warehouse:
        policy = policy_liquidity.run(warehouse, root, action="refresh")
    with Session(db.get_bind()) as warehouse:
        packet = weekly.prepare(warehouse, root, root, day, collect=True)
    context = packet.get("policy_liquidity")
    if not context or context["snapshot_id"] != f"policy_liquidity:{policy['version']}":
        raise ValueError("the weekly freeze did not bind this run's policy snapshot")
    packet.update(scheduled_for=scheduled_for.astimezone(BJT).isoformat(), dagster_run_id=dagster_run_id)
    # Missing core values are recoverable on a later attempt, but freezing them would strand this week.
    missing = weekly.study(packet)["quality"]["core_gaps"]
    if missing:
        raise ValueError("missing weekly core input: " + ", ".join(missing))
    return packet


def run_scheduled(db: Session, root: Path, *, scheduled_for: datetime, dagster_run_id: str):
    day = trade_date(scheduled_for)
    root = root.resolve(strict=True)
    if scheduled_for > datetime.now(UTC):
        raise ValueError("weekly slot has not arrived")
    # A verified manually reviewed edition for the same week takes precedence.
    existing = db.scalar(
        select(ReportItem)
        .where(ReportItem.report_type == weekly.KIND, ReportItem.trade_date == day)
        .order_by(ReportItem.created_at.desc(), ReportItem.report_id.desc())
        .limit(1)
    )
    if existing:
        frozen, _ = weekly._paths(root, day, UUID(existing.run_id))
        edition = json.loads(frozen.read_bytes())["edition"]
        if weekly.identity(day, edition)[1] != existing.report_id:
            raise ValueError("registered report does not match the scheduled week")
        return {**weekly.verify(db, root, day, edition), "status": "already_registered"}
    weekly.run(
        db, root, day, action="freeze", prepare_packet=lambda: collect(db, root, day, scheduled_for, dagster_run_id)
    )
    return weekly.run(db, root, day, action="generate")
