"""Point-in-time cross-market facts for the reader-facing macro report."""

from datetime import date, datetime, timedelta
from math import isfinite

from sqlalchemy import func, inspect, select

from apps.analysis.gold_policy.cme_options_loader import load_cme_options_published
from database.models.cme_evidence import CmeTotalCheck
from database.models.cme_results import CmeResultInput
from database.models.warehouse import CandleFact
from database.queries.cme_readmodel import read_cme_published_document
from database.queries.warehouse_read import list_completed_warehouse_candles


def _dollar_closes(session, cutoff):
    if not inspect(session.connection()).has_table(CandleFact.__tablename__):
        return {}
    rows = list_completed_warehouse_candles(
        session, asset="DXY", timeframe="1d", source="yahoo_finance_dx_y_nyb",
        as_of=cutoff, bar_duration=timedelta(days=1), start_time=cutoff - timedelta(days=45),
    )
    by_day = {
        row.open_time.date(): row for row in rows
        if row.source_ref.get("quality_status") == "accepted"
        and row.source_ref.get("provider_symbol") == "DX-Y.NYB"
        and row.close is not None and isfinite(row.close) and row.close > 0
    }
    if not by_day:
        return {}
    latest = max(by_day)
    observations = {}
    for role, days in (("close", 0), ("week", 7), ("month", 30)):
        target = latest - timedelta(days=days)
        # Permit the preceding close across weekends/holidays, never bridge a long gap.
        day = max((d for d in by_day if target - timedelta(days=4) <= d <= target), default=None)
        if day is not None:
            row = by_day[day]
            observations[role] = dict(date=day.isoformat(), value=row.close,
                fact_id=row.warehouse_fact_id, version=row.version_sha256, source=row.source,
                source_url=row.source_ref.get("source_url"), raw_path=row.raw_path)
    return observations


def load_options_report_evidence(session, trade_date, cutoff):
    result = load_cme_options_published(trade_date=trade_date, decision_as_of=cutoff, session=session)
    if result.status != "available":
        return {"status": result.status, "reason": result.reason_code}
    payload = result.payload
    bindings = select(CmeResultInput.binding_id).where(
        CmeResultInput.result_id == result.result_id, CmeResultInput.role == "current",
        CmeResultInput.trade_date == date.fromisoformat(payload["trade_date"]),
    )
    checks = dict(session.execute(select(CmeTotalCheck.status, func.count()).where(
        CmeTotalCheck.binding_id.in_(bindings)).group_by(CmeTotalCheck.status)).all())
    if not checks or set(checks) != {"pass"}:
        return {"status": "blocked", "reason": "total_checks_incomplete", "result_id": result.result_id}
    source = payload["data_source"]
    decision = read_cme_published_document(session, kind="decision", trade_date=payload["trade_date"],
                                           published_as_of=cutoff, lookback_days=5)
    levels = []
    decision_id = None
    if decision.status == "available" and decision.structure_result_id == result.result_id:
        decision_id = decision.result_id
        for row in decision.content.get("key_levels", ()):
            if row.get("coordinate_space") == "GC futures":
                levels.append({key: row.get(key) for key in ("role", "strike", "band", "expiry_scope")})
    return dict(status=result.source_status, result_id=result.result_id, decision_id=decision_id,
        observed_on=payload["trade_date"], expiries=list(source["expiries"]),
        product=source["product"], source_url=source["source_url"],
        generated_at=result.generated_at.isoformat(), total_checks=checks["pass"],
        gamma_flip=(payload.get("gex", {}).get("gamma_flip") or {}).get("price"), levels=levels)


def load_report_evidence(session, *, trade_date: date, cutoff: datetime) -> dict:
    return {"cutoff": cutoff.isoformat(), "dollar_closes": _dollar_closes(session, cutoff),
            "cme": load_options_report_evidence(session, trade_date, cutoff)}
