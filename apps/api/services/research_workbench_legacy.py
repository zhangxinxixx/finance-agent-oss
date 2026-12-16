"""Exact, read-only view of archived candidate research. No new research authority."""

from copy import deepcopy
from datetime import date
from hashlib import sha256
import json
import math
from uuid import UUID

from sqlalchemy import select, text

from apps.api.schemas.research_workbench import (
    FACTOR_REGISTRY,
    ResearchWorkbenchV1,
    WorkbenchFactor,
    WorkbenchFact,
)
from database.models.analysis import AgentOutput, AnalysisSnapshot
from database.models.report import ReportItem
from database.models.task import TaskRun, TaskStatus


SYMBOLS = {
    "real": ("REAL10Y", "REAL_10Y"),
    "usd": ("DXY", "DXY_DAILY_PROXY"),
    "curve": (
        "US03M",
        "US02Y",
        "US05Y",
        "US10Y",
        "US30Y",
        "DGS10",
        "YIELD_SPREAD_10Y_2Y",
        "YIELD_SPREAD_2Y_3M",
        "YIELD_SPREAD_30Y_10Y",
    ),
    "compensation": ("T10YIE", "BREAKEVEN_5Y", "BREAKEVEN_10Y", "FORWARD_5Y5Y"),
    "broad-dollar": ("BROAD_DOLLAR", "DTWEXBGS"),
    "cpi": ("CPI",),
    "inflation-trend": ("PPI", "PPI_ALL_COMMODITIES"),
    "pce": ("PCE",),
    "growth": ("JOLTS", "INITIAL_CLAIMS", "ISM_MANUFACTURING", "ISM_SERVICES", "ISM_SERVICES_PRICES", "GDP_NOW"),
    "oil": ("WTI_SPOT", "BRENT_SPOT", "DIESEL_GULF_SPOT", "GASOLINE_GULF_SPOT"),
    "credit": ("HY_OAS",),
    "funding-price": ("SOFR", "EFFR", "IORB", "SOFR_MINUS_IORB", "EFFR_MINUS_IORB"),
    "funding-quantity": ("RESERVES", "WRESBAL", "WALCL", "TGA", "TGA_WEEKLY_AVERAGE", "ON_RRP_USAGE"),
}
TOPICS = {
    "real": "real_rates",
    "usd": "dollar",
    "curve": "curve_policy",
    "compensation": "growth_inflation",
    "cpi": "growth_inflation",
    "inflation-trend": "growth_inflation",
    "pce": "growth_inflation",
    "growth": "labor",
    "policy": "curve_policy",
    "oil": "oil",
    "credit": "credit",
    "funding-price": "liquidity",
    "funding-quantity": "liquidity",
    "gld": "flows",
    "cftc": "flows",
    "cme": "options",
    "price-response": "technical",
}
CHAINS = {
    "policy_to_gold": "政策、利率与黄金",
    "funds_to_gold": "资金与黄金承接",
    "options_to_price": "期权结构与价格验证",
}


def _hash(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def _texts(value):
    return [x for x in value if isinstance(x, str) and x.strip()] if isinstance(value, list) else []


def _join(value):
    return value if isinstance(value, str) else "\n".join(_texts(value)) or None


def _object(value):
    return value if isinstance(value, dict) else {}


def delivery_table_exists(session):
    if session.get_bind().dialect.name == "sqlite":
        return (
            session.execute(
                text("SELECT 1 FROM sqlite_master WHERE type='table' AND name=:name"),
                {"name": "research_workbench_results"},
            ).scalar()
            is not None
        )
    return (
        session.execute(text("SELECT to_regclass(:name)"), {"name": "research_workbench_results"}).scalar() is not None
    )


def read_legacy_workbench(session, snapshot_id, run_id, now):
    """Return None for unrecognized formats; conflicting recognized records close."""
    from apps.api.services.research_workbench_service import WorkbenchReadError, _iso, _time

    def fail(reason):
        raise WorkbenchReadError(reason)

    snapshot = session.scalar(select(AnalysisSnapshot).where(AnalysisSnapshot.snapshot_id == snapshot_id))
    if snapshot is None or not isinstance(snapshot.payload, dict):
        return None
    payload = snapshot.payload
    daily_research = payload.get("daily_research")
    if not isinstance(daily_research, dict) or not isinstance(daily_research.get("passport"), list):
        return None
    if snapshot.asset != "XAUUSD" or run_id is not None and snapshot.run_id != run_id:
        fail("legacy_snapshot_binding_mismatch")
    if _hash(payload) != snapshot.payload_sha256:
        fail("legacy_snapshot_hash_mismatch")
    for key in ("snapshot_id", "run_id", "asset", "trade_date"):
        if payload.get(key) != _iso(getattr(snapshot, key)):
            fail("legacy_snapshot_identity_mismatch")
    if payload.get("input_snapshot_ids") != snapshot.input_snapshot_ids:
        fail("legacy_input_binding_mismatch")
    for key in ("macro", "options", "positioning", "technical", "news"):
        if payload.get(key) != getattr(snapshot, key):
            fail("legacy_snapshot_module_mismatch")
    cutoff = _time(payload.get("snapshot_time"))
    saved_time = snapshot.snapshot_time
    if saved_time is not None and saved_time.tzinfo is None:
        saved_time = saved_time.replace(tzinfo=now.tzinfo)
    if cutoff is None or cutoff != saved_time or cutoff > now:
        fail("legacy_snapshot_time_invalid")
    try:
        task = session.get(TaskRun, UUID(snapshot.run_id))
    except (ValueError, TypeError):
        fail("legacy_run_invalid")
    if (
        task is None
        or task.trade_date != snapshot.trade_date.isoformat()
        or task.snapshot_id not in (None, snapshot.snapshot_id)
    ):
        fail("legacy_task_binding_mismatch")
    if task.status != TaskStatus.success or snapshot.status not in {"success", "partial"}:
        fail("legacy_research_not_completed")
    agents = list(
        session.scalars(
            select(AgentOutput).where(
                AgentOutput.snapshot_id == snapshot.snapshot_id, AgentOutput.agent_name == "gold_macro_daily_research"
            )
        )
    )
    for row in agents:
        if (
            row.run_id != snapshot.run_id
            or row.asset != snapshot.asset
            or row.trade_date != snapshot.trade_date
            or row.analysis_snapshot_db_id != snapshot.id
            or row.status != "success"
        ):
            fail("legacy_agent_binding_mismatch")
        if not isinstance(row.payload, dict) or _hash(row.payload) != row.payload_sha256:
            fail("legacy_agent_hash_mismatch")
        for key in ("snapshot_id", "agent_name", "module", "version"):
            if row.payload.get(key) != getattr(row, key):
                fail("legacy_agent_payload_identity_mismatch")
        # Execution success and a partial research payload are distinct axes.
        if row.payload.get("status") not in {"success", "partial"}:
            fail("legacy_agent_result_unavailable")
        stamp = _time(row.payload.get("created_at"))
        if stamp is None or stamp > now:
            fail("legacy_agent_time_invalid")
    preferred = [a for a in agents if a.agent_name == "gold_macro_daily_research"]
    if len(preferred) != 1:
        fail("legacy_research_source_ambiguous")
    selected = preferred[0]
    source = selected.payload
    report_id = source.get("report_id")
    report = session.get(ReportItem, report_id) if isinstance(report_id, str) else None
    if (
        report is None
        or report.snapshot_id != snapshot.snapshot_id
        or report.run_id != snapshot.run_id
        or report.trade_date != snapshot.trade_date
        or report.asset not in (None, snapshot.asset)
    ):
        fail("legacy_report_binding_mismatch")
    metadata = _object(report.report_metadata)
    if source.get("output_mode") != "candidate" or source.get("publish_allowed") is not False:
        fail("legacy_candidate_contract_missing")
    if metadata.get("output_mode") != "candidate" or metadata.get("publish_allowed") is not False:
        fail("legacy_report_candidate_mismatch")

    factors = {key: WorkbenchFactor(id=key, label=label, group=group) for key, label, group in FACTOR_REGISTRY}
    symbol_ids = {symbol: factor for factor, symbols in SYMBOLS.items() for symbol in symbols}
    unmapped = []
    passport = daily_research["passport"]

    def add_fact(factor_id, row, path):
        refs = row.get("source_refs") or []
        value = row.get("value")
        valid = (
            type(value) in (int, float)
            and math.isfinite(value)
            and row.get("status") not in {"unavailable", "rejected", "invalid", "failed"}
            and row.get("lineage_status") not in {"rejected", "invalid", "failed"}
        )
        reason = row.get("freshness_note") or (
            "archived_reported_fact_not_current_qualification" if valid else "archived_value_unavailable"
        )
        observed = row.get("observation_date")
        try:
            future = observed is not None and date.fromisoformat(observed) > cutoff.date()
        except (TypeError, ValueError):
            future = False
            valid = False
            reason = "archived_observation_date_unverified"
        for ref in refs:
            if not isinstance(ref, dict):
                continue
            for key in ("retrieved_at", "published_at", "available_at"):
                stamp = _time(ref.get(key))
                future = future or (stamp is not None and stamp > cutoff)
        if future:
            valid, reason = False, "archived_evidence_after_cutoff"
        factors[factor_id].facts.append(
            WorkbenchFact(
                key=str(row.get("symbol") or factor_id),
                label=str(row.get("label") or row.get("symbol") or factor_id),
                value=value if valid else None,
                unit=row.get("unit"),
                observed_date=observed,
                source_id=next(
                    (r.get("source") for r in refs if isinstance(r, dict) and r.get("source")), "archived_research"
                ),
                source_version=next(
                    (
                        r.get("source_version") or r.get("sha256")
                        for r in refs
                        if isinstance(r, dict) and (r.get("source_version") or r.get("sha256"))
                    ),
                    None,
                ),
                quality_status="unknown",
                missing_reason=reason,
                source_path=path,
                source_payload_hash=snapshot.payload_sha256,
                reported_record=deepcopy(row),
            )
        )
        factors[factor_id].status = "partial"

    for index, row in enumerate(passport):
        if not isinstance(row, dict):
            continue
        target = symbol_ids.get(row.get("symbol"))
        if target:
            add_fact(target, row, f"daily_research.passport[{index}]")
        else:
            unmapped.append(deepcopy(row))
    forward = _object(_object(_object(payload.get("gold_workflow")).get("macro_causal")).get("forward_reasoning"))
    observations = _object(forward.get("observations"))
    etf = _object(observations.get("etf"))
    tonnes = _object(_object(etf.get("daily")).get("holdings_tonnes"))
    if etf.get("fund") == "GLD" and tonnes:
        add_fact(
            "gld",
            {
                "symbol": "GLD_HOLDINGS",
                "label": "GLD 黄金持仓",
                "unit": "tonnes",
                "value": tonnes.get("current"),
                "observation_date": tonnes.get("to"),
                "source_refs": etf.get("source_refs", []),
            },
            "gold_workflow.macro_causal.forward_reasoning.observations.etf.daily.holdings_tonnes",
        )

    cot = _object(_object(payload.get("cot")).get("data"))
    managed = _object(cot.get("managed_money_net"))
    if (
        cot.get("schema_version") == "cot_snapshot.v1"
        and managed.get("metric_kind") == "managed_money_net_contracts"
        and managed.get("series_id") == "GOLD_COT"
        and managed.get("unit") == "contracts"
    ):
        add_fact(
            "cftc",
            {
                **deepcopy(managed),
                "symbol": "GOLD_COT_MANAGED_NET",
                "label": "CFTC 管理基金净仓（存档口径）",
                "observation_date": managed.get("report_date"),
            },
            "cot.data.managed_money_net",
        )

    inputs = _object(source.get("input_payload"))
    assessment = _object(inputs.get("daily_research_assessment"))
    synthesis = _object(inputs.get("research_synthesis"))
    analysis = _object(synthesis.get("analysis"))
    if synthesis.get("quality_gate_version") and synthesis.get("quality_eligible") is not True:
        analysis = {}
    counter = list(dict.fromkeys(_texts(assessment.get("counterevidence")) + _texts(analysis.get("counter_evidence"))))
    limitations = list(dict.fromkeys(_texts(assessment.get("limitations")) + _texts(analysis.get("state_limitations"))))
    topics = _object(_object(_object(source.get("research_projection")).get("topic_analysis")).get("modules"))
    for key, topic_key in TOPICS.items():
        topic = _object(topics.get(topic_key))
        if isinstance(topic.get("judgment"), str):
            factors[key].mechanism = "存档分组判断：" + topic["judgment"]
        factors[key].counterevidence = (
            _texts(topic.get("falsification"))
            if isinstance(topic.get("falsification"), list)
            else ([topic["falsification"]] if isinstance(topic.get("falsification"), str) else [])
        )
        factors[key].next_verification = _join(topic.get("pending"))

    def series(symbol, label, unit):
        row = next((r for r in passport if isinstance(r, dict) and r.get("symbol") == symbol), {})
        points = []
        rejected = any(
            f.key == symbol and f.value is None
            for factor in factors.values()
            for f in factor.facts
        )
        if (
            not rejected
            and row.get("status") not in {"unavailable", "rejected", "invalid", "failed"}
            and row.get("lineage_status") not in {"rejected", "invalid", "failed"}
            and type(row.get("value")) in (int, float)
            and math.isfinite(row["value"])
            and row.get("unit") == unit
            and row.get("source_refs")
        ):
            for day_key, value_key in (("previous_date", "previous_value"), ("observation_date", "value")):
                day, value = row.get(day_key), row.get(value_key)
                if isinstance(day, str) and type(value) in (int, float) and math.isfinite(value):
                    try:
                        if date.fromisoformat(day) <= cutoff.date():
                            points.append({"date": day, "value": value})
                    except ValueError:
                        pass
        return {
            "label": label,
            "unit": unit,
            "points": points,
            "continuity": "unproven",
            "source_id": "archived_research",
            "source_version": snapshot.payload_sha256,
            "quality_status": "unknown",
            "missing_reason": "原存档未提供合格序列" if not points else None,
        }

    chains = []
    for row in forward.get("chains") or []:
        if not isinstance(row, dict):
            continue
        chains.append(
            {
                **deepcopy(row),
                "name": CHAINS.get(row.get("id"), str(row.get("id") or "存档传导链")),
                "nodes": [
                    {"label": "事实", "value": "逐环事实状态见原记录", "source_steps": deepcopy(row.get("steps", []))},
                    {"label": "机制", "value": row.get("hypothesis")},
                    {
                        "label": "价格响应",
                        "value": "未证明同窗价格接受" if row.get("causal_effect_identified") is False else None,
                    },
                    {"label": "下一验证", "value": row.get("next_observation")},
                ],
            }
        )
    for factor in factors.values():
        factor.facts.sort(key=lambda fact: fact.value is None)
    narrative = source.get("narrative")
    reasons = ["historical_candidate_reading", "legacy_consumption_unproven", "current_qualification_unproven"]
    if task.snapshot_id is None:
        reasons.append("legacy_task_backlink_missing_explicit_source_bindings_checked")
    from apps.api.services.research_identity import build_research_identity

    research_identity = build_research_identity(
        report_id=report_id,
        run_id=snapshot.run_id,
        snapshot_id=snapshot.snapshot_id,
        trade_date=snapshot.trade_date.isoformat(),
        snapshot=payload,
        now=now,
    )
    return ResearchWorkbenchV1.model_validate(
        {
            "mode": "frozen_research",
            "status": "partial",
            "generated_at": now.isoformat(),
            "identity": {
                "snapshot_id": snapshot.snapshot_id,
                "run_id": snapshot.run_id,
                "content_hash": snapshot.payload_sha256,
                "as_of": cutoff.isoformat(),
                "research_identity": research_identity,
            },
            "factors": list(factors.values()),
            "focus_factor_ids": [key for key in ("real", "usd", "curve", "gld", "oil") if factors[key].facts],
            "sections": {
                "summary": {
                    "title": source.get("summary"),
                    "mechanism": _join(assessment.get("drivers")),
                    "counterevidence": _join(counter),
                    "gap": _join(limitations),
                    "next_verification": _join(analysis.get("convergence_transition")) or _join(source.get("watchlist")),
                    "change": None,
                },
                "causal_chain": chains,
                "counterevidence": counter,
                "reassessment_paths": [
                    {**deepcopy(s), "label": s.get("name"), "condition": s.get("trigger")}
                    for s in assessment.get("scenarios", [])
                    if isinstance(s, dict)
                ],
                "cross_asset_response": {
                    "as_of": cutoff.isoformat(),
                    "window": "存档各自观测日；未证明同窗响应",
                    "series": [
                        series("XAUUSD_DAILY", "黄金存档日频", "USD/oz"),
                        series("US02Y", "2Y 存档收益率", "%"),
                        series("DXY", "美元存档读数", "index"),
                    ],
                },
                "daily_comparison": {
                    "series": [
                        series("XAUUSD_DAILY", "黄金日频资料", "USD/oz"),
                        series("REAL10Y", "实际利率日频资料", "%"),
                    ]
                },
                "saved_assessment": {
                    "watchlist": deepcopy(source.get("watchlist")),
                    **{
                        k: deepcopy(assessment[k])
                        for k in ("facts", "drivers", "limitations", "source_refs")
                        if k in assessment
                    },
                },
            },
            "legacy_source": {
                "snapshot_payload_hash": snapshot.payload_sha256,
                "agents": [
                    {
                        "id": a.id,
                        "agent_name": a.agent_name,
                        "module": a.module,
                        "version": a.version,
                        "payload_hash": a.payload_sha256,
                    }
                    for a in agents
                ],
                "report_id": report_id,
                "snapshot_status": snapshot.status,
                "output_mode": source.get("output_mode"),
                "narrative": {
                    "markdown": narrative,
                    "content_hash": sha256(narrative.encode()).hexdigest(),
                    "source_agent_id": selected.id,
                    "source_payload_hash": selected.payload_sha256,
                }
                if isinstance(narrative, str) and narrative
                else None,
                "unmapped_passport": unmapped,
                "reason_codes": reasons,
            },
            "reason_codes": reasons,
        }
    )
