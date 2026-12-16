"""Read committed domain facts and one exact frozen research, without builders.

Registered source inputs prove a domain binding, not final model consumption.
This reader deliberately never supplies ``consumed_version`` or proven
consumption from matching values, publication aliases, or legacy Gold impact.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import logging
from uuid import UUID
from urllib.parse import quote

from pydantic import ValidationError
from sqlalchemy import Connection, create_engine, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from apps.api.schemas.research_evidence import ResearchEvidenceBinding, ResearchEvidenceProjectionV1
from apps.api.schemas.research_workbench import (
    FACTOR_REGISTRY, ResearchWorkbenchV1, WorkbenchFact, WorkbenchFactor,
    WorkbenchIdentity, WorkbenchSections,
)
from apps.api.services.research_evidence import project_research_evidence
from apps.api.services.research_identity import build_research_identity
from apps.api.services.flow_read_model_service import FlowReadError, get_latest_flow_view
from database.models.analysis import AnalysisSnapshot
from database.models.calendar_results import CalendarEvent, CalendarResult, CalendarSourceBinding
from database.models.engine import engine
from database.models.flow_results import FlowResult, FlowResultInput
from database.models.task import TaskRun, TaskStatus
from database.models.warehouse import DateDimension, MacroFact, MetricDimension, SourceDimension
from database.queries.flow_results import get_flow_result
from database.queries.macro_results import _input_hash_row, canonical_hash, load_macro_result
from database.queries.calendar_results import get_latest_calendar_read_model
from database.queries.macro_serving import MacroServingError, read_macro_publication
from database.queries.technical_results import (
    TechnicalResultConflict, load_technical_result, read_technical_publication,
)

logger = logging.getLogger(__name__)


class WorkbenchReadError(ValueError):
    def __init__(self, reason: str, status_code: int = 409):
        self.reason = reason
        self.status_code = status_code
        super().__init__(reason)


def _canonical(value):
    return isinstance(value, str) and bool(value) and value == value.strip()


def _time(value):
    if value is None:
        return None
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace("Z", "+00:00"))
        # SQLite DateTime on existing tables can strip UTC. Callers must not
        # use this helper to promote naive *payload* times to aware times.
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    except (ValueError, TypeError, AttributeError):
        return None


def _iso(value):
    return value.isoformat() if isinstance(value, (date, datetime)) else value


@contextmanager
def _reader(db):
    """Never borrow the caller's connection, including a StaticPool connection.

    Private SQLite memory stores cannot supply a separate committed view.
    Reject them instead of seeing/rolling back another Session's transaction.
    File-backed SQLite uses a fresh pool even if the caller uses StaticPool.
    """
    bind = db.get_bind() if db is not None else engine
    source_engine = bind.engine if isinstance(bind, Connection) else bind
    isolated_engine = None
    if source_engine.dialect.name == "sqlite":
        database = source_engine.url.database
        if not database or database == ":memory:" or database.startswith("file:") or source_engine.url.query.get("mode") == "memory":
            raise WorkbenchReadError("committed_reader_unavailable", 503)
        readonly_url = source_engine.url.set(database=f"file:{quote(database, safe='/')}", query={"mode": "ro", "uri": "true"})
        isolated_engine = create_engine(readonly_url, poolclass=NullPool)
        source_engine = isolated_engine
    try:
        with Session(source_engine, autoflush=False, expire_on_commit=False) as session:
            yield session
    finally:
        if isolated_engine is not None:
            isolated_engine.dispose()


# Saved member outputs only. There is no subtraction, spread, score, or
# direction computation here. In particular REAL_10Y is an Estimated series.
_INDICATORS = {
    "real": ("REAL10Y", "REAL_10Y"),
    "usd": ("DXY",),
    "curve": ("US03M", "US02Y", "US05Y", "US10Y", "US30Y", "YIELD_SPREAD_10Y_2Y", "YIELD_SPREAD_2Y_3M", "YIELD_SPREAD_30Y_10Y"),
    "compensation": ("BREAKEVEN_5Y", "BREAKEVEN_10Y", "FORWARD_5Y5Y", "T10YIE"),
    "broad-dollar": ("BROAD_DOLLAR",),
    "oil": ("WTI_SPOT", "BRENT_SPOT", "DIESEL_GULF_SPOT", "GASOLINE_GULF_SPOT"),
    "credit": ("HY_OAS",),
    "funding-price": ("SOFR", "EFFR", "IORB", "SOFR_MINUS_IORB", "EFFR_MINUS_IORB", "ON_RRP_AWARD_RATE"),
    "funding-quantity": ("WALCL", "TGA", "TGA_WEEKLY_AVERAGE", "ON_RRP_USAGE", "RESERVES"),
}


def _pit_gap(cutoff, *, times=(), dates=()):
    stamps = [_time(value) for value in times]
    days = [value if isinstance(value, date) else date.fromisoformat(value) for value in dates if value is not None]
    if cutoff is not None and (any(stamp is not None and stamp > cutoff for stamp in stamps) or any(day > cutoff.date() for day in days)):
        return "input_after_as_of"
    if cutoff is None or any(stamp is None for stamp in stamps):
        return "input_pit_unverified"
    return None


def _source_fact(session, ref, *, cutoff):
    raw = session.get(MacroFact, ref["macro_fact_id"])
    if raw is None or raw.version_sha256 != ref["version_sha256"] or raw.source_record_id != ref["source_record_id"]:
        raise WorkbenchReadError("domain_input_identity_mismatch")
    day = session.get(DateDimension, raw.date_key)
    metric = session.get(MetricDimension, raw.metric_id)
    source = session.get(SourceDimension, metric.source_id) if metric is not None else None
    if day is None or day.date != ref["observation_date"] or metric is None or metric.symbol != ref["metric_symbol"] or source is None or source.source_key != ref["source_key"]:
        raise WorkbenchReadError("domain_input_identity_mismatch")
    reason = _pit_gap(cutoff, times=[raw.retrieved_at] + ([raw.as_of] if raw.as_of is not None else []), dates=[ref["observation_date"]])
    value = getattr(raw, ref.get("value_field", "value"))
    return WorkbenchFact(
        key=f'{ref["metric_symbol"]}:{ref["role"]}:{ref["macro_fact_id"]}',
        label=ref["metric_symbol"], value=float(value) if value is not None else None,
        unit=raw.unit, observed_date=_iso(ref["observation_date"]),
        source_id=ref["source_key"], source_version=raw.version_sha256,
        quality_status=raw.quality_status or "unknown",
        missing_reason=reason or ("value_missing" if value is None else None),
    )


def _macro(session, result_id, factors, *, cutoff=None):
    typed = load_macro_result(session, result_id)
    if typed is None:
        return False
    header = typed["header"]
    inputs = [_input_hash_row(r) for r in sorted(typed["inputs"], key=lambda r: (r["output_kind"], r["output_key"], r["role"], r["ordinal"]))]
    content = {key: typed[key] for key in ("indicators", "inflation", "growth", "conclusion", "compatibility")}
    content["compatibility"] = {key: value["payload"] for key, value in typed["compatibility"].items()}
    content["inputs"] = inputs
    hash_header = {key: value for key, value in header.items() if key not in {"result_id", "identity_hash", "content_hash", "computed_at", "persisted_at"}}
    if canonical_hash(inputs) != header["input_set_hash"] or canonical_hash({"header": hash_header, "payload": content}) != header["content_hash"]:
        raise WorkbenchReadError("macro_result_hash_mismatch")
    if header["asset"] != "XAUUSD":
        raise WorkbenchReadError("domain_asset_mismatch")
    cutoff = cutoff or _time(header["analysis_cutoff"])
    for factor_id, symbols in _INDICATORS.items():
        for symbol in symbols:
            output = typed["indicators"].get(symbol)
            if output is None:
                continue
            refs = [r for r in typed["inputs"] if r["output_kind"] == "indicator" and r["output_key"] == symbol and r["role"] in {"current", "component"}]
            members = [_source_fact(session, r, cutoff=cutoff) for r in refs]
            direct = len(members) == 1 and refs[0]["role"] == "current"
            label = output.get("label") or symbol
            if symbol == "REAL_10Y":
                label = "Estimated 10Y 实际利率（已存 US10Y - T10YIE）"
            elif symbol == "REAL10Y":
                label = "官方 10Y TIPS 实际利率（DFII10）"
            reason = _pit_gap(cutoff, times=[header["input_known_at"]], dates=[output.get("date")]) or next((m.missing_reason for m in members if m.missing_reason), None)
            if any(m.quality_status not in {"pass", "passed", "accepted"} for m in members):
                reason = reason or "input_quality_not_passed"
            if not refs:
                reason = "input_binding_missing"
            if output.get("value") is None:
                reason = reason or "value_missing"
            factors[factor_id].facts.append(WorkbenchFact(
                key=symbol, label=label,
                value=float(output["value"]) if output.get("value") is not None else None,
                unit=output.get("unit"), observed_date=_iso(output.get("date")),
                source_id=members[0].source_id if direct else f"macro_result:{result_id}",
                source_version=members[0].source_version if direct else header["content_hash"],
                quality_status=members[0].quality_status if direct else header["quality_status"], missing_reason=reason,
            ))
            if not direct:
                factors[factor_id].facts.extend(members)
    # Inflation/growth expose the exact dated source revisions, including prior
    # revisions. No CPI surprise or next PCE release is inferred from a level.
    for kind, factor_id in (("inflation", "inflation-trend"), ("growth", "growth")):
        seen = set()
        for ref in typed["inputs"]:
            if ref["output_kind"] != kind:
                continue
            fact = _source_fact(session, ref, cutoff=cutoff)
            if fact.key not in seen:
                factors[factor_id].facts.append(fact)
                seen.add(fact.key)
    return True


def _flow_input_fact(session, ref, *, cutoff):
    # Binding and source quality are separate axes. Read the exact DWD
    # revision's stored quality; a binding claim can never supply it.
    source_ref = ref.source_ref if isinstance(ref.source_ref, dict) else {}
    fact = WorkbenchFact(key=ref.input_key, label=f"输入引用：{ref.input_key}", kind="input_reference",
        value=float(ref.selected_value) if ref.selected_value is not None else None,
        observed_date=_iso(ref.observed_date), source_id=source_ref.get("source"),
        source_version=ref.version_sha256, missing_reason="input_binding_unproven")
    if ref.macro_fact_id is not None:
        raw = session.get(MacroFact, ref.macro_fact_id)
        metric = session.get(MetricDimension, raw.metric_id) if raw is not None else None
        source = session.get(SourceDimension, metric.source_id) if metric is not None else None
        day = session.get(DateDimension, raw.date_key) if raw is not None else None
        if raw is None or metric is None or source is None or day is None:
            raise WorkbenchReadError("domain_input_identity_mismatch")
        saved = _source_fact(session, {"macro_fact_id": ref.macro_fact_id,
            "version_sha256": ref.version_sha256,
            # FlowResultInput proves lineage via macro_fact_id + version_sha256; source_record_id is optional on stored rows
            # (matching database/queries/flow_results.py), so enforce it when present without rejecting null optional ids.
            "source_record_id": ref.source_record_id if ref.source_record_id is not None else raw.source_record_id,
            "observation_date": ref.observed_date or day.date,
            "metric_symbol": source_ref.get("symbol", metric.symbol),
            "source_key": source_ref.get("source", source.source_key),
            "role": ref.role, "value_field": ref.value_field}, cutoff=cutoff)
        fact.source_id = saved.source_id
        fact.quality_status = saved.quality_status
        fact.missing_reason = saved.missing_reason
    fact.missing_reason = _pit_gap(cutoff, times=[ref.retrieved_at] + ([ref.source_as_of] if ref.source_as_of is not None else []), dates=[ref.observed_date, ref.report_date]) or fact.missing_reason
    if ref.binding_status != "proven":
        fact.missing_reason = fact.missing_reason or "input_binding_unproven"
    if fact.quality_status not in {"pass", "passed", "accepted"}:
        fact.missing_reason = fact.missing_reason or "input_quality_not_passed"
    return fact


def _flow(session, result_id, factors, *, cutoff=None, expected_kind=None, expected_report=None):
    row = session.get(FlowResult, result_id)
    if row is None:
        return False
    if row.asset != "XAUUSD" or (expected_kind and row.flow_kind != expected_kind) or (expected_report and row.report_type != expected_report):
        raise WorkbenchReadError("flow_identity_mismatch")
    view = get_flow_result(session, result_id)
    if view is None:
        return False
    refs = list(session.scalars(select(FlowResultInput).where(FlowResultInput.result_id == result_id).order_by(FlowResultInput.ordinal)))
    members = [_flow_input_fact(session, ref, cutoff=cutoff) for ref in refs]
    if row.flow_kind == "official_etf":
        data = view["official_etf"]
        if data.get("ticker") != "GLD":
            return False
        values = [("gold_holdings_tonnes", "GLD 黄金持仓", data.get("gold_holdings_tonnes"), "tonnes", data.get("gold_holdings_tonnes_reported_on"))]
        target = factors["gld"]
    else:
        data = view["cot"]
        if row.report_type not in {"futures_only", "combined"}:
            raise WorkbenchReadError("cot_report_type_invalid")
        values = [(f"{row.report_type}:managed_money:net", f"管理基金净仓（{row.report_type}）", data.get("managed_money", {}).get("latest", {}).get("net"), "contracts", data.get("report_date"))]
        target = factors["cftc"]
    reason = _pit_gap(cutoff, times=[row.input_known_at], dates=[row.observation_date, row.report_date]) or next((m.missing_reason for m in members if m.missing_reason), None)
    if not refs or any(ref.binding_status != "proven" for ref in refs):
        reason = reason or "input_binding_unproven"
    quality = data.get("quality_status") or "unknown"
    if quality not in {"pass", "passed", "accepted"}:
        reason = reason or "input_quality_not_passed"
    for key, label, value, unit, observed in values:
        target.facts.append(WorkbenchFact(
            key=key, label=label, value=value, unit=unit, observed_date=observed,
            source_id=f"flow_result:{result_id}", source_version=row.content_hash,
            quality_status=quality,
            missing_reason=_pit_gap(cutoff, dates=[observed]) or reason or ("value_missing" if value is None else None),
        ))
    # Each exact revision remains separately identifiable; no report-type or
    # participant aggregation, and no source version borrowed from another row.
    target.facts.extend(members)
    return True


def _technical(session, result_id, factors, *, cutoff=None):
    view = load_technical_result(session, result_id)
    if view is None:
        return False
    if view["asset"] != "XAUUSD" or view["timeframe"] != "1d":
        raise WorkbenchReadError("technical_identity_mismatch")
    reason = _pit_gap(cutoff, times=[view["input_known_at"], view["observation_time"]] + [r[key] for r in view["inputs"] for key in ("closed_at", "available_at")])
    for key in ("close", "rsi14", "atr14", "structure_status"):
        value = view["technical"].get(key)
        if value is None:
            continue
        factors["price-response"].facts.append(WorkbenchFact(
            key=key, label=f"{view['source']['source_key']} 1d {key}", value=value,
            observed_at=view["observation_time"],
            source_id=f"technical_result:{result_id}", source_version=view["data_version"]["content_hash"],
            quality_status=view["quality_status"], missing_reason=reason,
        ))
    return True


def _observation(session, factors, reasons, *, cutoff):
    publication = read_macro_publication(session, channel="market", asset="XAUUSD")
    if publication is not None and publication.status == "ready" and publication.result_id:
        _macro(session, publication.result_id, factors, cutoff=cutoff)
    else:
        reasons.append("macro_publication_unavailable")
    for kind, report in (("official_etf", None), ("cot", "futures_only"), ("cot", "combined")):
        current = get_latest_flow_view(session, flow_kind=kind, report_type=report, as_of=cutoff)
        if current.get("result_id"):
            _flow(session, current["result_id"], factors, cutoff=cutoff, expected_kind=kind, expected_report=report)
        else:
            reasons.append(f"{kind}{'_' + report if report else ''}_{current['reason']}")
    technical = read_technical_publication(session, channel="market", asset="XAUUSD", timeframe="1d")
    if technical is not None and technical.status == "ready" and technical.result_id:
        _technical(session, technical.result_id, factors, cutoff=cutoff)
    else:
        reasons.append("technical_publication_unavailable")
    calendar = get_latest_calendar_read_model(session, now=cutoff)
    if calendar.get("result_id"):
        _calendar(session, calendar["result_id"], factors, cutoff=cutoff)
    else:
        reasons.append("calendar_publication_unavailable")
    reasons.append("independent_observations_not_same_research")


def _calendar(session, result_id, factors, *, cutoff=None):
    row = session.get(CalendarResult, result_id)
    if row is None:
        return False
    bindings = list(session.scalars(select(CalendarSourceBinding).where(CalendarSourceBinding.result_id == result_id)))
    events = list(session.scalars(select(CalendarEvent).where(CalendarEvent.result_id == result_id).order_by(CalendarEvent.start_date, CalendarEvent.event_id)))
    if len(events) != row.event_count or len(bindings) != row.source_binding_count:
        raise WorkbenchReadError("calendar_children_mismatch")
    mapping = {"pce_release": "pce", "inflation_release": "cpi", "fomc_meeting": "policy"}
    for saved in events:
        factor_id = mapping.get(saved.event_type)
        if factor_id is None:
            continue
        refs = [ref for ref in bindings if ref.event_id == saved.id]
        for ref in refs:
            reason = "schedule_only_no_release_surprise_or_policy_pricing"
            reason = _pit_gap(cutoff, times=[ref.retrieved_at]) or reason
            factors[factor_id].facts.append(WorkbenchFact(
                key=f"calendar:{saved.event_id}:{ref.source_ref}", label=f"已存日历：{saved.title}",
                value=saved.start_date.isoformat(), source_id=ref.source_key, source_version=ref.version_sha256,
                quality_status=saved.verification_status, missing_reason=reason,
            ))
    return True


def _frozen(session, snapshot_id, run_id):
    row = session.scalar(select(AnalysisSnapshot).where(AnalysisSnapshot.snapshot_id == snapshot_id))
    if row is None:
        return None
    if row.asset != "XAUUSD" or run_id is not None and row.run_id != run_id:
        raise WorkbenchReadError("snapshot_binding_mismatch")
    try:
        task = session.get(TaskRun, UUID(row.run_id))
    except (ValueError, TypeError, AttributeError):
        raise WorkbenchReadError("snapshot_run_invalid") from None
    if task is None or task.snapshot_id != row.snapshot_id or task.trade_date != row.trade_date.isoformat():
        raise WorkbenchReadError("snapshot_run_mismatch")
    payload = row.payload
    if not isinstance(payload, dict) or sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest() != row.payload_sha256:
        raise WorkbenchReadError("snapshot_payload_hash_mismatch")
    if payload.get("input_snapshot_ids") != row.input_snapshot_ids:
        raise WorkbenchReadError("snapshot_input_binding_mismatch")
    if not isinstance(row.input_snapshot_ids, dict):
        raise WorkbenchReadError("snapshot_input_binding_invalid")
    payload_time = _time(payload.get("snapshot_time"))
    db_time = row.snapshot_time
    if db_time is not None and db_time.tzinfo is None:
        db_time = db_time.replace(tzinfo=timezone.utc)
    if payload_time is not None and payload_time != db_time:
        raise WorkbenchReadError("snapshot_time_mismatch")
    for field in ("snapshot_id", "run_id", "asset", "trade_date"):
        if field in payload and payload[field] != _iso(getattr(row, field)):
            raise WorkbenchReadError("snapshot_payload_identity_mismatch")
    for field in ("macro", "options", "positioning", "technical", "news"):
        if payload.get(field) != getattr(row, field):
            raise WorkbenchReadError("snapshot_module_mismatch")
    return row


def _evidence(payload, identity, now, reasons):
    saved = payload.get("research_evidence")
    projection = payload.get("research_evidence_projection")
    if saved is None and projection is None:
        reasons.append("research_evidence_not_saved")
        return None
    # These axes must come from the selected snapshot metadata, never from
    # the collection being checked against itself.
    selected = {key: identity.get(key) for key in ("run_id", "snapshot_id", "rule_version", "scope", "as_of", "valid_until")}
    selected["research_version"] = identity.get("research_version")
    raw_binding = saved.get("binding") if isinstance(saved, dict) else projection.get("selected_identity") if isinstance(projection, dict) else None
    if isinstance(raw_binding, dict) and any(raw_binding.get(key) != identity.get(key) for key in ("run_id", "snapshot_id")):
        raise WorkbenchReadError("research_evidence_binding_mismatch")
    previous = None
    if saved is None:
        try:
            previous = ResearchEvidenceProjectionV1.model_validate(projection)
        except ValidationError:
            reasons.append("saved_evidence_projection_invalid")
            return None
        try:
            selected_binding = ResearchEvidenceBinding.model_validate(selected)
        except ValidationError:
            reasons.append("selected_evidence_identity_incomplete")
            return None
        if previous.selected_identity is not None and previous.selected_identity != selected_binding:
            raise WorkbenchReadError("research_evidence_binding_mismatch")
        if previous.status != "available" or previous.selected_identity is None:
            reasons.append("saved_evidence_projection_unavailable")
            return ResearchEvidenceProjectionV1(status="unavailable", binding_status="unavailable", selected_identity=selected_binding, reason_codes=["saved_evidence_projection_unavailable"])
        # Convert the saved audit fields back into the existing pure contract
        # solely for stricter time/dependency checks. Never revive blocked rows.
        saved = {
            "schema_version": "research_evidence.v1", "binding": previous.selected_identity.model_dump(),
            "status": previous.collection_status or "unknown", "evidence": [e.model_dump() for e in previous.evidence],
            "conclusions": [{
                "conclusion_id": c.conclusion_id, "judgment": c.judgment,
                "quality_status": c.quality_status, "raw_quality_status": c.raw_quality_status,
                "eligibility": c.stored_eligibility, "validity_status": c.validity_status,
                "dependencies": [d.model_dump() for d in c.dependencies], "impact_label": c.stored_impact_label,
                "impact_horizon": c.impact_horizon, "impact_mechanism": c.impact_mechanism,
                "price_response": c.price_response, "counterevidence": c.counterevidence,
                "next_verification": c.next_verification,
            } for c in previous.conclusions],
        }
    projected = ResearchEvidenceProjectionV1.model_validate(project_research_evidence(saved, selected_identity=selected, evaluation_at=now))
    if projected.status == "mismatched":
        raise WorkbenchReadError("research_evidence_binding_mismatch")
    if previous is not None:
        old = {c.conclusion_id: c for c in previous.conclusions}
        for conclusion in projected.conclusions:
            prior = old[conclusion.conclusion_id]
            if not prior.display_eligible:
                conclusion.display_eligible = False
                conclusion.effective_impact_label = "unavailable"
                conclusion.block_reason_codes = list(dict.fromkeys(prior.block_reason_codes + conclusion.block_reason_codes))
    reasons.extend(projected.reason_codes)
    return projected


def _saved_research(row, factors, response, now, *, completed, view=None):
    payload = row.payload if view is None else {
        "snapshot_time": row.payload.get("snapshot_time"),
        "research_identity": view["research_identity"],
        "research_evidence": view["research_evidence"],
        "research_workbench": view,
    }
    # A typed envelope uses DB identity plus only explicitly saved metadata.
    envelope = dict(payload, snapshot_id=row.snapshot_id, run_id=row.run_id, trade_date=row.trade_date.isoformat())
    identity = build_research_identity(report_id=None, run_id=row.run_id, snapshot_id=row.snapshot_id,
        trade_date=row.trade_date.isoformat(), snapshot=envelope, now=now)
    # build_research_identity intentionally leaves these missing unless produced.
    # A future producer may persist a full existing ResearchIdentityV1 contract.
    if payload.get("research_identity") is not None:
        from apps.api.schemas.research_identity import ResearchIdentityV1
        try:
            saved_identity = ResearchIdentityV1.model_validate(payload["research_identity"])
        except ValidationError:
            raise WorkbenchReadError("saved_research_identity_invalid") from None
        if saved_identity.snapshot_id != row.snapshot_id or saved_identity.run_id != row.run_id or saved_identity.trade_date != row.trade_date.isoformat() or saved_identity.binding.status != "matched" or _time(saved_identity.as_of) != _time(payload.get("snapshot_time")):
            raise WorkbenchReadError("saved_research_identity_mismatch")
        identity = saved_identity.model_dump(mode="json")
        # A saved identity alone is still not a final model input receipt.
        identity["consumed_version"] = None
        identity["missing_reasons"]["consumed_version"] = "final_model_consumption_unproven"
    response.identity = WorkbenchIdentity(snapshot_id=row.snapshot_id, run_id=row.run_id,
        content_hash=row.payload_sha256, as_of=identity.get("as_of"),
        research_identity=identity if view is None or view["research_identity"] is not None else None)
    if view is not None and view["research_identity"] is None:
        response.reason_codes.append("research_identity_not_saved")
        response.reason_codes.append("research_evidence_unqualified")
    else:
        response.evidence_projection = _evidence(payload, identity, now, response.reason_codes)
    if not completed:
        response.reason_codes.append("research_not_completed")
        if response.evidence_projection is not None:
            for conclusion in response.evidence_projection.conclusions:
                conclusion.display_eligible = False
                conclusion.effective_impact_label = "unavailable"
                conclusion.block_reason_codes = list(dict.fromkeys(conclusion.block_reason_codes + ["research_not_completed"]))
    stored = payload.get("research_workbench")
    if not isinstance(stored, dict):
        response.reason_codes.append("workbench_structures_not_saved")
        return
    focus = stored.get("focus_factor_ids", [])
    if isinstance(focus, list):
        response.focus_factor_ids = list(dict.fromkeys(item for item in focus if isinstance(item, str) and item in factors))
    try:
        response.sections = WorkbenchSections.model_validate(stored.get("sections", {}))
    except ValidationError:
        response.reason_codes.append("saved_sections_invalid")
    mappings = stored.get("factor_conclusion_ids", {})
    projection = response.evidence_projection
    if projection is None or projection.status != "available" or not isinstance(mappings, dict):
        return
    conclusions = {c.conclusion_id: c for c in projection.conclusions}
    for factor_id, conclusion_id in mappings.items():
        if factor_id not in factors or not isinstance(conclusion_id, str) or conclusion_id not in conclusions:
            continue
        saved = conclusions[conclusion_id]
        target = factors[factor_id]
        target.conclusion_id = conclusion_id
        if saved.display_eligible and saved.effective_impact_label in {"bullish", "bearish", "mixed"}:
            target.impact_label = saved.effective_impact_label
        target.impact_horizon = saved.impact_horizon
        target.mechanism = saved.impact_mechanism
        target.price_response = saved.price_response
        target.counterevidence = saved.counterevidence
        target.next_verification = saved.next_verification


def get_research_workbench(db=None, *, mode="observation", snapshot_id=None, run_id=None,
                           result_id=None, view_id=None):
    """One independent committed read; no files, models, writes or latest fill."""
    from apps.api.services.research_workbench_delivery import (
        delivery_metadata, readable_snapshot, select_result, validate_ids,
    )
    from database.queries.research_workbench_results import ResearchWorkbenchResultError

    validate_ids(snapshot_id=snapshot_id, run_id=run_id, result_id=result_id, view_id=view_id)
    if mode not in {"observation", "frozen_research"}:
        raise WorkbenchReadError("invalid_parameters", 422)
    if (mode == "frozen_research" and snapshot_id is None and result_id is None
            or mode == "observation" and any(v is not None for v in (snapshot_id, run_id, result_id, view_id))):
        raise WorkbenchReadError("invalid_mode_identity_parameters", 422)
    now = datetime.now(timezone.utc)
    factors = {key: WorkbenchFactor(id=key, label=label, group=group) for key, label, group in FACTOR_REGISTRY}
    response = ResearchWorkbenchV1(mode=mode, status="unavailable", generated_at=now.isoformat(), factors=list(factors.values()))
    try:
        with _reader(db) as session:
            if mode == "observation":
                _observation(session, factors, response.reason_codes, cutoff=now)
            else:
                from apps.api.services.research_workbench_legacy import delivery_table_exists, read_legacy_workbench

                legacy_selection = result_id is None and view_id is None
                if legacy_selection and not delivery_table_exists(session):
                    legacy = read_legacy_workbench(session, snapshot_id, run_id, now)
                    if legacy is not None:
                        return legacy
                    raise WorkbenchReadError("research_delivery_schema_unavailable", 503)
                delivery, view = select_result(session, result_id=result_id, view_id=view_id,
                                               snapshot_id=snapshot_id, run_id=run_id)
                if delivery is None and (result_id is not None or view_id is not None):
                    if result_id is None:
                        # Still reject an asserted snapshot/run mismatch when
                        # the caller requested an absent explicit view.
                        _frozen(session, snapshot_id, run_id)
                    response.reason_codes.append("research_delivery_not_found")
                    return response
                if delivery is not None:
                    row, reasons = readable_snapshot(session, delivery, now)
                    if reasons:
                        response.reason_codes.extend(reasons)
                        return response
                else:
                    if legacy_selection:
                        legacy = read_legacy_workbench(session, snapshot_id, run_id, now)
                        if legacy is not None:
                            return legacy
                    row = _frozen(session, snapshot_id, run_id)
                if row is None:
                    response.reason_codes.append("snapshot_not_found")
                    return response
                cutoff = _time(row.payload.get("snapshot_time"))
                if cutoff is None:
                    response.reason_codes.append("snapshot_as_of_unverified")
                else:
                    refs = row.input_snapshot_ids or {}
                    for key, reader in (("macro_result", _macro), ("technical_result", _technical), ("calendar_result", _calendar), ("official_etf_result", _flow), ("cot_futures_only_result", _flow), ("cot_combined_result", _flow)):
                        domain_result_id = refs.get(key)
                        if domain_result_id is None:
                            response.reason_codes.append(f"{key}_reference_missing")
                            continue
                        if not _canonical(domain_result_id):
                            raise WorkbenchReadError("domain_result_reference_invalid")
                        kwargs = {"cutoff": cutoff}
                        if reader is _flow:
                            kwargs.update(expected_kind="official_etf" if key == "official_etf_result" else "cot", expected_report=None if key == "official_etf_result" else "futures_only" if key == "cot_futures_only_result" else "combined")
                        if not reader(session, domain_result_id, factors, **kwargs):
                            response.reason_codes.append(f"{key}_not_found")
                task = session.get(TaskRun, UUID(row.run_id))
                _saved_research(row, factors, response, now,
                    completed=row.status == "success" and task.status == TaskStatus.success, view=view)
                if delivery is not None:
                    response.identity.result_id = delivery.result_id
                    response.identity.view_id = view["view_id"]
                    response.delivery = delivery_metadata(delivery, view)
                    response.reason_codes.extend(delivery.payload["reason_codes"])
    except SQLAlchemyError:
        logger.warning("research workbench database read failed")
        raise WorkbenchReadError("database_unavailable", 503) from None
    except ResearchWorkbenchResultError as exc:
        raise WorkbenchReadError(exc.reason) from None
    except MacroServingError as exc:
        raise WorkbenchReadError(exc.reason, 503 if exc.reason in {"schema_not_ready", "database_unavailable"} else 409) from None
    except TechnicalResultConflict:
        raise WorkbenchReadError("technical_result_hash_mismatch") from None
    except FlowReadError as exc:
        raise WorkbenchReadError(exc.reason, exc.status_code) from None
    except ValidationError:
        raise WorkbenchReadError("stored_workbench_contract_invalid") from None
    for factor in factors.values():
        if factor.facts:
            # Sparse domains and point observations do not establish a complete
            # composite factor or a same-window causal/price-response judgment.
            factor.status = "partial"
            if mode == "frozen_research":
                factor.consumption_status = "mirror"
        else:
            response.reason_codes.append(f"factor_{factor.id}_facts_unavailable")
            if factor.impact_label != "unknown":
                factor.status = "partial"
    stored_sections = response.sections.model_dump()
    has_saved_content = any(
        any(value is not None and value != "" for value in section.values())
        if isinstance(section, dict) else bool(section)
        for section in stored_sections.values()
    )
    response.status = "partial" if any(f.facts for f in factors.values()) or response.evidence_projection is not None or has_saved_content else "unavailable"
    response.reason_codes = list(dict.fromkeys(response.reason_codes + ["final_model_consumption_unproven", "not_formal_gold_authority"]))
    return response
