"""Point-in-time orchestration of the six XAUUSD V1 research slots."""

from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal

from pydantic import TypeAdapter
from sqlalchemy import func, inspect as sa_inspect, select
from sqlalchemy.orm import Session

from apps.analysis.strategy.intraday_v1.clock_and_day import (
    evaluate_event_window,
    is_quiet_hours,
    resolve_slot_schedule_utc,
    resolve_strategy_day,
)
from apps.analysis.strategy.intraday_v1.direction_arbiter import (
    analyze_h1_structure,
    analyze_h4_structure,
    arbitrate_direction,
)
from apps.analysis.strategy.intraday_v1.execution_math import atr14_from_closed_bars, evaluate_intraday_range_extension
from apps.analysis.strategy.intraday_v1.handoff_and_position import build_decision_card_projection
from apps.analysis.strategy.intraday_v1.models import M5, M15, S1_WICK_BODY_RULE, candle_body_edge, closed_bars, spot_swing_levels, utc
from apps.analysis.strategy.intraday_v1.pa_analysis import build_pa_analysis
from apps.analysis.strategy.intraday_v1.playbooks import PlaybookEvaluation, evaluate_playbooks, mapped_option_levels
from apps.analysis.strategy.intraday_v11.models import fingerprint
from apps.features.options.spot_option_map import build_spot_option_price_map
from apps.features.research.level_lifecycle import evaluate_level_interactions
from apps.features.research.market_session import resolve_market_session
from apps.worker.pipelines.intraday_candidate_monitor import (
    PERIODS,
    advance_ledger,
    db_utc,
    frozen_direction,
    lock_strategy_day,
    persist_opportunity,
    read_spot_bars,
    spot_source,
    visible_bars,
)
from database.models.analysis import AgentOutput
from database.models.cme_publication import CmePublicationEvent, CmePublicationVisibility
from database.models.cme_results import CmeResultVersion
from database.models.intraday_plan import IntradayPlanBatch, IntradayVisibilitySnapshot
from database.models.macro_results import MacroResult
from database.models.macro_serving import MacroPublication
from database.models.warehouse_research_market import ResearchMarketBar, ResearchMarketBatch, ResearchMarketChartSeries
from database.queries.cme_readmodel import read_cme_published_document
from database.queries.intraday_plan import (
    list_intraday_plan_batches_by_day,
    record_intraday_visibility_snapshot,
    upsert_intraday_plan_batch,
)
from database.queries.macro_serving import read_macro_document
from database.queries.warehouse_read import list_warehouse_macro_observations

SLOTS = {"ASIA_OPEN", "EUROPE_PRE", "NY_PRE", "NY_MORNING_REVIEW", "EVENT_PRE_WARNING", "EVENT_POST_EVAL"}
ENTRY_FRAMES = ("5m", "15m", "1h")
JSON_OBJECT = TypeAdapter(dict)


def read_daily_macro(db, asset, cutoff):
    tips = list_warehouse_macro_observations(db, symbol="DFII10", as_of=cutoff, limit=1)
    result = {
        "macro_bias": "CONFLICTED",
        "status": "baseline_unavailable",
        "dominant_driver": None,
        "revision_triggers": [],
        "real_yield_daily": None,
    }
    if tips:
        row = tips[0]
        result["real_yield_daily"] = dict(
            symbol=row.symbol,
            source=row.source_key,
            observation_date=row.observation_date,
            value=row.value,
            available_at=row.retrieved_at,
            version=row.version_sha256,
        )
    publication = db.scalar(
        select(MacroPublication)
        .where(
            MacroPublication.channel == "market",
            MacroPublication.asset == asset,
            MacroPublication.requested_at <= cutoff,
            MacroPublication.analysis_cutoff <= cutoff,
        )
        .order_by(
            MacroPublication.trade_date.desc(), MacroPublication.requested_at.desc(), MacroPublication.event_seq.desc()
        )
        .limit(1)
    )
    def _extract_driver(summary_text: str | None) -> str | None:
        if not summary_text:
            return None
        lines = []
        for raw_line in summary_text.splitlines():
            cleaned = raw_line.replace("**", "").strip()
            if not cleaned or cleaned.startswith("#") or cleaned.startswith("|") or cleaned.startswith("---"):
                continue
            lines.append(cleaned)
        if not lines:
            return None
        first = lines[0]
        if len(first) <= 140:
            return first
        # Prefer ending cleanly at a Chinese sentence boundary when truncating.
        cut = first[:140]
        for sep in ("。", "；", ";"):
            idx = cut.rfind(sep)
            if idx >= 45:
                return cut[: idx + 1]
        return cut

    def _clean_triggers(items) -> list[str]:
        skip_tokens = (
            "缺失",
            "前置失效条件",
            "前置风险",
            "prior invalid",
            "prior risk",
            "[MODEL]",
            "unavailable",
            "is missing",
            "not available",
            "status is",
        )
        cleaned = []
        seen = set()
        for x in items:
            if not isinstance(x, str):
                continue
            text = x.strip()
            if not text or text in seen:
                continue
            lower = text.lower()
            if any(tok.lower() in lower for tok in skip_tokens):
                continue
            seen.add(text)
            cleaned.append(text)
            if len(cleaned) >= 4:
                break
        return cleaned

    def _research_fallback(doc_body: dict | None = None):
        if not result["real_yield_daily"]:
            return None
        bind = db.get_bind()
        if bind is None or not sa_inspect(bind).has_table(AgentOutput.__tablename__):
            return None
        candidates = db.scalars(
            select(AgentOutput)
            .where(
                AgentOutput.asset == asset,
                AgentOutput.status.in_(("success", "partial")),
                AgentOutput.agent_name.in_(
                    ("coordinator_agent", "fallback_synthesis_agent", "report_observation_projection")
                ),
                AgentOutput.created_at <= cutoff,
            )
            .order_by(AgentOutput.trade_date.desc(), AgentOutput.created_at.desc())
            .limit(12)
        ).all()
        if not candidates:
            return None
        # Prefer coordinator_agent on the latest trade_date before falling back to secondary agents.
        latest_day = candidates[0].trade_date
        same_day = [r for r in candidates if r.trade_date == latest_day]
        priority = {"coordinator_agent": 0, "fallback_synthesis_agent": 1, "report_observation_projection": 2}
        row = min(same_day, key=lambda r: priority.get(r.agent_name, 9))
        mapped = {
            "bullish": "BULLISH",
            "偏多": "BULLISH",
            "中性偏多": "BULLISH",
            "bearish": "BEARISH",
            "偏空": "BEARISH",
            "中性偏空": "BEARISH",
            "neutral": "NEUTRAL",
            "中性": "NEUTRAL",
        }.get(str(row.bias or "").strip().lower(), "CONFLICTED")
        if mapped == "CONFLICTED":
            return None
        driver = _extract_driver(row.summary)
        payload = row.payload if isinstance(row.payload, dict) else {}
        triggers = _clean_triggers(
            [
                *(payload.get("review_triggers") or []),
                *(payload.get("invalidation_conditions") or []),
                *(payload.get("key_risks") or []),
            ]
        )
        if not triggers and isinstance(doc_body, dict):
            triggers = _clean_triggers(
                [*(doc_body.get("trigger_upgrade") or []), *(doc_body.get("trigger_downgrade") or [])]
            )
        return {
            **result,
            "macro_bias": mapped,
            "status": "research_baseline_aligned",
            "result_id": row.snapshot_id,
            "available_at": db_utc(row.created_at),
            "dominant_driver": driver,
            "revision_triggers": triggers,
        }

    if not publication or publication.status != "ready":
        return _research_fallback() or result
    record = db.get(MacroResult, publication.result_id)
    if (
        not record
        or not record.publishable
        or max(record.input_known_at, record.persisted_at, record.computed_at) > cutoff
    ):
        doc_body = None
        if record is not None:
            maybe_doc = read_macro_document(db, result_id=record.result_id, document_kind="conclusion")
            if maybe_doc is not None and maybe_doc.generated_at <= cutoff:
                doc_body = maybe_doc.body
        return _research_fallback(doc_body) or result
    doc = read_macro_document(db, result_id=record.result_id, document_kind="conclusion")
    if not doc or doc.generated_at > cutoff:
        return _research_fallback() or result
    body = doc.body
    bias = {"偏多": "BULLISH", "中性偏多": "BULLISH", "中性": "NEUTRAL", "偏空": "BEARISH", "中性偏空": "BEARISH"}.get(
        body["bias"], "CONFLICTED"
    )
    if body.get("missing_inputs") or body.get("market_phase") == "unavailable":
        fallback = _research_fallback(body)
        if fallback is not None:
            return fallback
        bias = "CONFLICTED"
    return {
        **result,
        "macro_bias": bias,
        "status": "available",
        "result_id": record.result_id,
        "available_at": max(publication.requested_at, record.persisted_at, doc.generated_at),
        "dominant_driver": body["reasoning"],
        "revision_triggers": [*body["trigger_upgrade"], *body["trigger_downgrade"]],
    }


def read_event_reaction(db, event_bar, cutoff):
    """Exact same-window TradingView intraday candles, including original observation clocks."""
    series, bar = ResearchMarketChartSeries, ResearchMarketBar
    end, start = event_bar["close_at"], event_bar["open_at"]
    query = (
        select(series, bar, ResearchMarketBatch.retrieved_at)
        .join(bar, bar.series_id == series.id)
        .join(ResearchMarketBatch, ResearchMarketBatch.id == series.batch_id)
        .where(
            series.ticker.in_(("TVC:DXY", "TVC:US02Y", "TVC:US10Y")),
            series.resolution_seconds == 900,
            series.status == "available",
            series.retrieved_at.between(end, cutoff),
            ResearchMarketBatch.retrieved_at <= cutoff,
            bar.bar_time == start,
        )
        .order_by(series.retrieved_at, series.id)
    )
    return {
        s.ticker.split(":")[1]: dict(
            open=b.open,
            close=b.close,
            open_at=start,
            close_at=end,
            available_at=max(s.retrieved_at, batch_at),
            source=s.ticker,
        )
        for s, b, batch_at in db.execute(query)
        if s.delay_seconds is not None and end + timedelta(seconds=s.delay_seconds) <= s.retrieved_at
    }


def event_macro(baseline, reaction, event_bar, cutoff):
    start, end = event_bar["open_at"], event_bar["close_at"]
    visible = {
        symbol: row
        for symbol, row in reaction.items()
        if symbol in {"DXY", "US10Y", "US02Y"}
        and utc(row["open_at"]) == start
        and utc(row["close_at"]) == end
        and end <= utc(row["available_at"]) <= cutoff
    }
    yields = {key: row for key, row in visible.items() if key.startswith("US")}
    gold = {key: event_bar[key] for key in ("open_at", "close_at", "available_at", "open", "close")}

    def change(row):
        return Decimal(str(row["close"])) - Decimal(str(row["open"]))

    bias, status = "CONFLICTED", "reaction_incomplete"
    if "DXY" in visible and yields:
        votes = [change(gold), -change(visible["DXY"]), *(-change(row) for row in yields.values())]
        bias = "BULLISH" if min(votes) > 0 else "BEARISH" if max(votes) < 0 else "CONFLICTED"
        status = "assessed"
    return {
        **baseline,
        "mode": "event_reassessment",
        "status": status,
        "macro_bias": bias,
        "dominant_driver": "美国数据公布后黄金、美元与名义美债的首根 15m 反应",
        "dxy_intraday": visible.get("DXY"),
        "nominal_yield_intraday": yields,
        "missing_intraday_series": sorted({"DXY", "US02Y", "US10Y"} - visible.keys()),
        "xauusd_intraday": gold,
    }


def read_options(db, cutoff):
    doc = read_cme_published_document(db, kind="decision", published_as_of=cutoff)
    if doc.status != "available":
        return {"status": "unavailable", "reason": doc.reason}, None
    current = dict(doc.content)
    # Do not backdate tradable mapped levels to the report's settlement time.
    receipt = db.scalar(
        select(func.max(CmePublicationVisibility.observed_committed_at))
        .join(CmePublicationEvent, CmePublicationEvent.id == CmePublicationVisibility.event_id)
        .where(CmePublicationEvent.result_id == doc.result_id, CmePublicationVisibility.observed_committed_at <= cutoff)
    )
    first_seen = max(doc.generated_at, receipt or cutoff)
    if first_seen < cutoff:
        proof = read_cme_published_document(db, kind="decision", trade_date=doc.trade_date, published_as_of=first_seen)
        if proof.status != "available" or proof.content_hash != doc.content_hash:
            first_seen = cutoff
    current["published_at"] = first_seen
    previous = None
    if current["data_quality"]["cme_status"] == "FINAL":
        first_final = db.scalar(
            select(func.min(CmePublicationEvent.published_at))
            .join(CmeResultVersion, CmeResultVersion.id == CmePublicationEvent.result_id)
            .where(
                CmeResultVersion.trade_date == doc.trade_date,
                CmeResultVersion.product_code == "OG",
                CmeResultVersion.result_kind == "cme_options_decision",
                CmeResultVersion.lookback_days == 5,
                CmeResultVersion.source_phase == "FINAL",
                CmePublicationEvent.action == "publish",
                CmePublicationEvent.published_at <= cutoff,
            )
        )
        if first_final is not None:
            pre = read_cme_published_document(
                db, kind="decision", trade_date=doc.trade_date, published_as_of=first_final - timedelta(microseconds=1)
            )
            if pre.status == "available":
                previous = pre.content
    return current, previous


def _daily_levels(daily_bars):
    if not daily_bars:
        return []
    last = daily_bars[-1]
    return [
        dict(
            level_id=f"1d-{side}-{last['close_at'].date()}",
            zone_low=last[side], zone_high=last[side], published_at=last["available_at"], initial_role=role,
            s1_body_edge=candle_body_edge(side, last["open"], last["close"]),
            s1_candle_close_at=last["close_at"],
        )
        for side, role in (("low", "support"), ("high", "resistance"))
    ]


def spot_levels(bars, cutoff):
    return spot_swing_levels(bars, cutoff) + _daily_levels(bars["1d"])


def batch_key(asset, slot, at):
    return f"{asset}/{slot}/{utc(at).isoformat()}"


def event_confirmation_bar(bars, event_at, cutoff):
    return next((b for b in bars if b["open_at"] <= event_at < b["close_at"] <= cutoff), None)


def _fresh_entry_frames(last_closes, cutoff):
    return all(
        last_closes.get(frame) is not None and timedelta(0) <= cutoff - utc(last_closes[frame]) <= PERIODS[frame]
        for frame in ENTRY_FRAMES
    )


def review_idle_intraday_plan(db, latest, cutoff, bar_reader, major_events):
    """Under the monitor's day lock, freeze a material PA update in the current regular slot."""
    from apps.event_sla.sla_orchestrator import official_intraday_events, read_intraday_major_events

    day, asset = latest.strategy_day, latest.asset
    previous_at = db_utc(latest.as_of)
    slots = resolve_slot_schedule_utc(day)
    active_slot = max(((at, code) for code, at in slots.items() if at <= cutoff), default=None)
    if (
        cutoff <= previous_at or is_quiet_hours(cutoff) or active_slot is None
        or previous_at < active_slot[0] or latest.slot_code not in {active_slot[1], "EVENT_POST_EVAL"}
        or not resolve_market_session(cutoff.isoformat())["new_intraday_confirmation_allowed"]
    ):
        return None

    seal = db.scalars(select(IntradayVisibilitySnapshot).where(
        IntradayVisibilitySnapshot.batch_id == latest.batch_id,
        IntradayVisibilitySnapshot.visibility_kind == "BATCH",
    )).one()
    if seal.input_manifest_hash != latest.input_manifest_hash:
        raise ValueError("intraday review parent manifest mismatch")
    proofs = seal.market_bars_hash_json
    sealed_closes = {frame: proof.get("last_close_at") for frame, proof in proofs.items()}
    # Older manifests can prove a nonempty series without recording its last close.
    recovering = any(
        proofs[frame]["count"] == 0
        or (sealed_closes[frame] and previous_at - utc(sealed_closes[frame]) > PERIODS[frame])
        for frame in ENTRY_FRAMES
    )
    if not recovering and all(
        sealed_closes.get(frame) and utc(sealed_closes[frame]) + PERIODS[frame] > cutoff for frame in ("1h", "4h")
    ):
        return None
    higher = ("1h", "4h")
    bars = visible_bars(bar_reader(db, asset, cutoff, higher), cutoff, higher)
    if any(not bars[frame] or cutoff - bars[frame][-1]["close_at"] > PERIODS[frame] for frame in higher):
        return None
    levels = spot_swing_levels(bars, cutoff)
    frozen_map = latest.option_map_json
    stored_levels = [
        level
        for partition in ("active_levels", "traversed_levels")
        for level in frozen_map["level_interactions"][partition]
    ]
    old_ids = {level["level_id"] for level in stored_levels}
    notes = ["5m、15m 和 1h 行情已恢复，按当前已收盘 K 线重新评估。"] if recovering else []
    for level in levels:
        key = level["level_id"]
        if key not in old_ids and level["published_at"] > previous_at:
            role = "支撑" if level["initial_role"] == "support" else "阻力"
            notes.append(f"{key.split('-')[0]} 新确认{role} {level['zone_low']:.2f}")
    if not notes:
        return None
    remaining = ("5m", "15m", "1d")
    bars.update(visible_bars(bar_reader(db, asset, cutoff, remaining), cutoff, remaining))
    closes = {frame: series[-1]["close_at"] for frame, series in bars.items() if series}
    if not _fresh_entry_frames(closes, cutoff) or closes["15m"] <= previous_at:
        return None
    levels.extend(_daily_levels(bars["1d"]))

    macro = dict(seal.macro_visibility_json)
    known_events = macro.pop("major_events", [])
    current_events = read_intraday_major_events(db, cutoff) if major_events is None else major_events
    events = official_intraday_events([*known_events, *current_events], cutoff)
    # Deduplicate the schedule already frozen with the plan and its current publication.
    earliest = {}
    for event in sorted(events, key=lambda e: e["available_at"]):
        earliest.setdefault((event["event_time"], event["title"]), event)
    events = list(earliest.values())
    window = evaluate_event_window(cutoff, events)
    if window.new_entry_paused or (window.phase == "EVENT_POST_EVAL" and previous_at < window.event.post_eval_at):
        return None

    # Keep the option/event coordinates and publication times sealed by the parent.
    for level in stored_levels:
        if level["level_id"].startswith(("cme-", "event-")):
            fields = ("level_id", "zone_low", "zone_high", "initial_role", "published_at", "reference_price")
            levels.append({key: level[key] for key in fields if key in level})
    slot_code = active_slot[1]
    return _freeze_batch(
        db, asset=asset, slot_code=slot_code, batch_id=batch_key(asset, slot_code, cutoff),
        prior=list_intraday_plan_batches_by_day(db, asset, day), window=window, events=events, bars=bars,
        macro=macro, cme=seal.cme_visibility_json, option_map=dict(frozen_map), levels=levels, new_evidence=notes,
    )


def _macro_for_slot(db, asset, slot_code, cutoff, prior, post_bar, daily_macro_reader, reaction_reader):
    if slot_code == "ASIA_OPEN":
        macro = {**daily_macro_reader(db, asset, cutoff), "mode": "daily_baseline", "nominal_yield_intraday": None}
    else:
        baseline = next((b for b in reversed(prior) if b.slot_code in {"ASIA_OPEN", "EVENT_POST_EVAL"}), None)
        previous_macro = (
            db.scalar(
                select(IntradayVisibilitySnapshot.macro_visibility_json).where(
                    IntradayVisibilitySnapshot.batch_id == baseline.batch_id,
                    IntradayVisibilitySnapshot.visibility_kind == "BATCH",
                )
            )
            if baseline
            else None
        )
        if not previous_macro or previous_macro.get("status") in {"baseline_unavailable", "morning_baseline_missing"}:
            recovered = daily_macro_reader(db, asset, cutoff)
            if recovered.get("status") not in {"baseline_unavailable", "morning_baseline_missing"}:
                macro = {
                    **recovered,
                    "mode": "daily_baseline_recovered",
                    "inherited_from": baseline.batch_id if baseline else None,
                    "nominal_yield_intraday": None,
                }
            else:
                macro = {
                    **(
                        previous_macro
                        or {
                            "macro_bias": "CONFLICTED",
                            "real_yield_daily": None,
                            "status": "morning_baseline_missing",
                            "nominal_yield_intraday": None,
                        }
                    ),
                    "mode": "inherited",
                    "inherited_from": baseline.batch_id if baseline else None,
                }
        else:
            macro = {
                **previous_macro,
                "mode": "inherited",
                "inherited_from": baseline.batch_id if baseline else None,
            }
        if post_bar:
            macro = event_macro(macro, reaction_reader(db, post_bar, cutoff), post_bar, cutoff)
    return macro


def run_intraday_plan_batch(
    db: Session,
    *,
    asset: str = "XAUUSD",
    slot_code: str,
    as_of: datetime,
    major_events=None,
    bar_reader=read_spot_bars,
    daily_macro_reader=read_daily_macro,
    reaction_reader=read_event_reaction,
    options_reader=read_options,
    level_reader=spot_levels,
) -> IntradayPlanBatch:
    """Stage one immutable batch and all its ledger writes. The caller commits or rolls back."""
    from apps.event_sla.sla_orchestrator import official_intraday_events, read_intraday_major_events

    if slot_code not in SLOTS:
        raise ValueError(f"unknown intraday slot {slot_code}")
    cutoff = utc(as_of)
    day = resolve_strategy_day(cutoff)
    lock_strategy_day(db, asset, day)
    prior = list_intraday_plan_batches_by_day(db, asset, day)
    for batch in prior:
        if batch.slot_code == slot_code and db_utc(batch.as_of) == cutoff:
            return batch
    events = (
        read_intraday_major_events(db, cutoff)
        if major_events is None
        else official_intraday_events(major_events, cutoff)
    )
    window = evaluate_event_window(cutoff, events)
    event_slot = slot_code.startswith("EVENT_")
    if event_slot and window.slot_code != slot_code:
        raise ValueError("slot is outside its official event window")
    batch_id = batch_key(asset, slot_code, window.event.event_at if event_slot else cutoff)
    existing = next((row for row in prior if row.batch_id == batch_id), None)
    if existing:
        return existing
    if prior and db_utc(prior[-1].as_of) > cutoff:
        raise ValueError("cannot apply an older batch to the current ledger")
    bars = visible_bars(bar_reader(db, asset, cutoff, PERIODS), cutoff, PERIODS)
    post_bar = None
    if slot_code == "EVENT_POST_EVAL":
        post_bar = event_confirmation_bar(bars["15m"], window.event.event_at, cutoff)
        if post_bar is None:
            raise EventBarPending("awaiting the closed 15m event candle")
    macro = _macro_for_slot(db, asset, slot_code, cutoff, prior, post_bar, daily_macro_reader, reaction_reader)

    current, previous = options_reader(db, cutoff)
    option_map = build_spot_option_price_map(current, bars["5m"], cutoff, previous)
    levels = list(level_reader(bars, cutoff))
    if option_map["sync_basis"]["status"] == "mapped":
        spot_available = next(b["available_at"] for b in bars["5m"] if b["close_at"] == option_map["spot_quote_at"])
        published = max(utc(current["published_at"]), spot_available, option_map["gc_quote_at"])
        levels.extend(mapped_option_levels(option_map, published))
    cme = {
        "edition": option_map["edition"],
        "trade_date": option_map["bulletin_trade_date"],
        "published_at": (current or {}).get("published_at"),
        "reason": (current or {}).get("reason"),
        "decision_hash": fingerprint(current),
        "prior_decision_hash": fingerprint(previous) if previous else None,
        "sync_basis": option_map["sync_basis"],
    }
    return _freeze_batch(
        db, asset=asset, slot_code=slot_code, batch_id=batch_id, prior=prior, window=window, events=events,
        bars=bars, macro=macro, cme=cme, option_map=option_map, levels=levels, post_bar=post_bar,
    )


def _freeze_batch(
    db, *, asset, slot_code, batch_id, prior, window, events, bars, macro, cme, option_map, levels,
    post_bar=None, new_evidence=(),
):
    cutoff = window.as_of
    day = resolve_strategy_day(cutoff)
    latest = prior[-1] if prior else None
    day_bars = [b for b in bars["5m"] if resolve_strategy_day(b["open_at"]) == day]
    day_high = max((b["high"] for b in day_bars), default=None)
    day_low = min((b["low"] for b in day_bars), default=None)
    event_slot = slot_code.startswith("EVENT_")
    if event_slot:
        event_at = window.event.event_at
        pre = [b for b in day_bars if b["close_at"] <= event_at]
        warning = next((b for b in prior if b.batch_id == batch_key(asset, "EVENT_PRE_WARNING", event_at)), None)
        event_info = dict(
            event_at=event_at,
            pause_start=window.event.pause_start,
            post_eval_at=window.event.post_eval_at,
            pre_event_high=max((b["high"] for b in pre), default=None),
            pre_event_low=min((b["low"] for b in pre), default=None),
        )
        if warning:
            frozen = warning.decision_card_json["what_changed"]["event"]
            for name, role in (("pre_event_high", "resistance"), ("pre_event_low", "support")):
                if frozen[name] is not None:
                    levels.append(
                        dict(
                            level_id=f"event-{event_at.isoformat()}-{role}",
                            zone_low=frozen[name],
                            zone_high=frozen[name],
                            initial_role=role,
                            published_at=db_utc(warning.as_of),
                        )
                    )
    interactions = evaluate_level_interactions(levels, bars["15m"], cutoff)
    if new_evidence:
        # A rolling bar window can lose the candle that already crossed a
        # frozen obstacle. Preserve its last proven state in that case.
        spent = {row["level_id"]: row for row in latest.option_map_json["level_interactions"]["traversed_levels"]}
        active = []
        for level in interactions["active_levels"]:
            if level["level_id"] in spent:
                interactions["traversed_levels"].append(spent[level["level_id"]])
            else:
                active.append(level)
        interactions["active_levels"] = active
    option_map["level_interactions"] = interactions
    h1 = analyze_h1_structure(bars["1h"], bars["15m"], cutoff)
    h4 = analyze_h4_structure(bars["4h"], cutoff)
    quote = bars["5m"][-1] if bars["5m"] and cutoff - bars["5m"][-1]["close_at"] <= M5 else None
    spot = quote["close"] if quote else None
    decision = arbitrate_direction(macro["macro_bias"], h4, h1, spot)
    daily_atr = atr14_from_closed_bars(closed_bars(bars["1d"], cutoff, PERIODS["1d"]))
    extended, multiple = evaluate_intraday_range_extension(day_high, day_low, daily_atr)
    # Settle already-published entries under the decision then in force.
    prior_direction = frozen_direction(latest) if latest else decision
    settled, positions, rows, _ = advance_ledger(
        db,
        asset=asset,
        day=day,
        batch_id=batch_id,
        bars=bars,
        window=window,
        h1=h1,
        decision=prior_direction,
        h4=h4,
        intraday_range_extended=extended,
    )
    if decision.cancel_untriggered_directions:
        updates = []
        for setup in settled.opportunities:
            if setup.direction in decision.cancel_untriggered_directions and setup.lifecycle_status in {
                "WAITING_15M",
                "ARMED_WAITING_5M",
            }:
                setup = replace(setup, lifecycle_status="CANCELLED_H1_BROKEN", audit_note="MACRO_H1_CONFLICT")
                persist_opportunity(db, asset, setup, batch_id, cutoff, rows[setup.opportunity_id])
            updates.append(setup)
        settled = replace(settled, opportunities=tuple(updates))
    plays = PlaybookEvaluation((), ())
    last_closes = {frame: series[-1]["close_at"] for frame, series in bars.items() if series}
    # A late SLA run can report the original release, but cannot publish a
    # different 15m candle as that release's first confirmation.
    first_event_bar = post_bar is None or post_bar == bars["15m"][-1]
    if _fresh_entry_frames(last_closes, cutoff) and first_event_bar and not window.new_entry_paused:
        plays = evaluate_playbooks(
            day,
            decision,
            bars["15m"],
            bars["5m"],
            interactions,
            cutoff,
            h4_state=h4,
            event_window=window,
            previous_opportunities=settled.opportunities,
            atr14_15m=atr14_from_closed_bars(closed_bars(bars["15m"], cutoff, M15)),
            intraday_range_extended=extended,
        )
    for setup in plays.candidates:
        persist_opportunity(db, asset, setup, batch_id, cutoff, rows.get(setup.opportunity_id))
    card = build_decision_card_projection(
        cutoff,
        decision,
        h4,
        h1,
        plays,
        window,
        previous_settlement=settled,
        positions=positions,
        live_spot_price=spot,
        live_quote_at=quote["close_at"] if quote else None,
        dominant_driver=macro.get("dominant_driver"),
        revision_triggers=macro.get("revision_triggers", []),
        new_evidence=new_evidence,
        traversed_levels=[row["level_id"] for row in interactions["traversed_levels"]],
        intraday_range_extended=extended,
    )
    card["current_judgment"].update(
        strategies=decision.strategies, directions=decision.directions, s1_new_entry_rule=S1_WICK_BODY_RULE,
    )
    card["what_changed"].update(day_high=day_high, day_low=day_low, range_atr_multiple=multiple)
    if new_evidence:
        card["what_changed"]["review_of_batch_id"] = latest.batch_id
    if event_slot:
        card["what_changed"]["event"] = event_info
    card = JSON_OBJECT.dump_python(card, mode="json")
    carried_positions = [
        row.invalidation_rule_json["position"] for row in rows.values() if "position" in row.invalidation_rule_json
    ]
    previous_summary = {
        "opportunities": card["what_changed"]["previous_settlement"],
        "positions": [
            {k: p[k] for k in ("position_id", "status", "remaining_weight", "realized_r")} for p in carried_positions
        ],
    }
    card["what_changed"]["positions"] = previous_summary["positions"]
    hashes = {
        frame: {
            "source": spot_source(frame),
            "count": len(items),
            "sha256": fingerprint(items),
            "last_close_at": items[-1]["close_at"] if items else None,
            "last_available_at": items[-1]["available_at"] if items else None,
        }
        for frame, items in bars.items()
    }
    card["pa_analysis"] = build_pa_analysis(
        batch_id=batch_id, cutoff=cutoff, judgment=card["current_judgment"], books=card["playbooks"],
        option_map=option_map, proofs=hashes, bars=bars,
    )
    evidence = JSON_OBJECT.dump_python(
        dict(
            macro=macro,
            cme=cme,
            bars=hashes,
            events=events,
            levels=levels,
            spec="intraday_plan.spec.v1.0",
            s1_new_entry_rule=S1_WICK_BODY_RULE,
            prior_batch=latest.batch_id if latest else None,
            prior_manifest=latest.input_manifest_hash if latest else None,
            previous_settlement=previous_summary,
        ),
        mode="json",
    )
    if new_evidence:
        evidence["review"] = {"parent_batch_id": latest.batch_id, "new_evidence": list(new_evidence)}
    manifest = fingerprint(evidence)
    trade_date = option_map["bulletin_trade_date"]
    batch = upsert_intraday_plan_batch(
        db,
        asset=asset,
        strategy_day=day,
        batch_id=batch_id,
        sequence_no=len(prior) + 1,
        slot_code=slot_code,
        as_of=cutoff,
        macro_bias=decision.macro_bias,
        h4_trend=h4.h4_trend,
        h1_regime=h1.h1_regime,
        h1_protection_price=h1.h1_protection_level,
        h1_recovery_price=decision.h1_recovery_level,
        allowed_direction=decision.allowed_direction,
        cme_trade_date=date.fromisoformat(str(trade_date)) if trade_date else None,
        cme_edition=option_map["edition"],
        cme_sync_basis=option_map["sync_basis"]["basis_usd"],
        intraday_range_extended=extended,
        previous_settlement_json=previous_summary,
        option_map_json=JSON_OBJECT.dump_python(option_map, mode="json"),
        decision_card_json=card,
        input_manifest_hash=manifest,
    )
    record_intraday_visibility_snapshot(
        db,
        asset=asset,
        strategy_day=day,
        batch_id=batch_id,
        snapshot_key=fingerprint(batch_id),
        as_of=cutoff,
        visibility_kind="BATCH",
        input_manifest_hash=manifest,
        macro_visibility_json={**evidence["macro"], "major_events": evidence["events"]},
        cme_visibility_json=evidence["cme"],
        market_bars_hash_json=evidence["bars"],
    )
    return batch


class EventBarPending(ValueError):
    """The event clock elapsed, but its confirming candle has not committed."""
