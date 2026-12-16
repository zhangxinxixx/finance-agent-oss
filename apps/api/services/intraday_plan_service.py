"""Project committed intraday decisions. Only the manual journal command writes."""

import math
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.analysis.strategy.intraday_v1.clock_and_day import is_quiet_hours, resolve_strategy_day
from apps.analysis.strategy.intraday_v1.execution_math import DEFAULT_RULES, evaluate_live_quote_against_setup
from apps.analysis.strategy.intraday_v1.handoff_and_position import playbook_confirmation_steps
from apps.analysis.strategy.intraday_v1.pa_analysis import build_pa_analysis
from apps.output.intraday_pa import read_verified_pa
from apps.analysis.strategy.intraday_v1.playbooks import Opportunity
from apps.api.schemas.intraday_plan import (
    IntradayAblationReportResponse,
    IntradayPlanByDayResponse,
    IntradayPlanLatestResponse,
    LiveQuoteProjection,
    ManualJournalRequest,
    ManualJournalResponse,
)
from apps.api.services._storage import report_storage_root
from apps.api.services.page_data_boundary import project_intraday_payload
from apps.features.market_data.canonical_candles import select_canonical_xauusd_rows
from apps.features.research.market_session import resolve_market_session
from database.models import IntradaySimulatedPosition, IntradayVisibilitySnapshot, MarketCandle
from database.queries import intraday_plan as repo

FIVE_MINUTES = timedelta(minutes=5)
_SETUP = TypeAdapter(Opportunity)
MISSED = "PATTERN_CONFIRMED_PRICE_MISSED"
PRICE_STATES = {"CANDIDATE_ACTIONABLE", MISSED, "WAITING_FOR_SETUP", "WAITING_FOR_ENTRY_ZONE"}
BATCH_FIELDS = (
    "batch_id sequence_no slot_code as_of macro_bias h4_trend h1_regime h1_protection_price "
    "h1_recovery_price allowed_direction cme_trade_date cme_edition cme_sync_basis "
    "intraday_range_extended input_manifest_hash"
)
OPPORTUNITY_FIELDS = (
    "opportunity_id anchor_zone_id direction role_rank primary_strategy confirmation_strategy lifecycle_status "
    "entry_zone_low entry_zone_high worst_acceptable_price stop_price tp1_price tp2_price estimated_cost_usd "
    "planned_rr_at_mid planned_rr_at_worst confirm_15m_closed_at trigger_5m_closed_at trigger_reference_price "
    "valid_until invalidation_rule_json created_batch_id last_updated_batch_id"
)
POSITION_FIELDS = (
    "position_id opportunity_id strategy_day direction status entry_price opened_at initial_stop_price "
    "current_stop_price tp1_price tp2_price tp1_hit_at remaining_weight realized_r manual_fill_json"
)


def _utc(value: datetime) -> datetime:
    # SQLite drops offsets on UTC database timestamps.
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _fields(row, names: str) -> dict:
    data = {}
    for name in names.split():
        value = getattr(row, name)
        if isinstance(value, datetime):
            value = _utc(value)
        elif isinstance(value, Decimal):
            value = float(value)
        data[name] = value
    return project_intraday_payload(data)


def _read_quote(db, asset, now, session_closed):
    bar = db.scalar(
        select(MarketCandle)
        .where(
            MarketCandle.asset == asset,
            MarketCandle.timeframe == "5m",
            MarketCandle.source.in_(("twelvedata_xauusd_5m", "canonical_xauusd_5m")),
            MarketCandle.open_time <= now - FIVE_MINUTES,
            MarketCandle.created_at <= now,
            MarketCandle.updated_at <= now,
        )
        .order_by(MarketCandle.open_time.desc(), MarketCandle.source)
        .limit(1)
    )
    quote = LiveQuoteProjection(price_status="DATA_SUSPENDED")
    if bar is None:
        return quote, "quote_missing"
    if not select_canonical_xauusd_rows([bar]) or not math.isfinite(bar.close) or bar.close <= 0:
        return quote, "quote_invalid"
    quote.latest_spot_price = bar.close
    quote.latest_spot_closed_at = _utc(bar.open_time) + FIVE_MINUTES
    quote.source = bar.source
    if not session_closed and now - quote.latest_spot_closed_at > timedelta(minutes=15):
        return quote, "quote_stale"
    return quote, None


def _live_setup(book, row, batch_at, now):
    """Project a later committed ledger checkpoint onto the current card only."""
    checkpoint = row.invalidation_rule_json if row is not None else {}
    if "setup" not in checkpoint:
        return row
    observed = datetime.fromisoformat(checkpoint["observed_at"])
    if observed > now:
        return None
    raw = checkpoint["setup"]
    setup = _SETUP.validate_python(raw)
    if observed > batch_at:
        book.update(
            lifecycle_status=setup.lifecycle_status,
            confirmation_strategy=setup.confirmation_strategy,
            confirm_15m_closed_at=raw["confirm_15m_closed_at"],
            trigger_5m_closed_at=raw["trigger_5m_closed_at"],
        )
        book.update(playbook_confirmation_steps(setup.confirmation_strategy or setup.primary_strategy))
        terms = (
            "entry_zone_low", "entry_zone_high", "worst_acceptable_price", "stop_price", "tp1_price", "tp2_price",
            "planned_rr_at_mid", "planned_rr_at_worst",
        )
        book["execution_numbers"].update({key: raw[key] for key in terms})
        book["invalidation_and_expiry"]["stop_price"] = raw["stop_price"]
    return setup


def _project_playbook(book, opportunity, quote, now, gate):
    status = gate or "WAITING_FOR_SETUP"
    evaluation = None
    if opportunity is not None and gate is None:
        expiry = book.get("invalidation_and_expiry", {}).get("valid_until")
        valid_until = _utc(opportunity.valid_until)
        if expiry:
            valid_until = min(valid_until, datetime.fromisoformat(expiry))
        confirmed = (
            opportunity.lifecycle_status in {"TRIGGERED", MISSED}
            and opportunity.confirm_15m_closed_at is not None
            and opportunity.trigger_5m_closed_at is not None
            and _utc(opportunity.confirm_15m_closed_at) + FIVE_MINUTES
            <= _utc(opportunity.trigger_5m_closed_at)
            <= quote.latest_spot_closed_at
            and now < valid_until
        )
        evaluation = evaluate_live_quote_against_setup(
            opportunity.direction.lower(),
            opportunity.entry_zone_low,
            opportunity.entry_zone_high,
            opportunity.worst_acceptable_price,
            opportunity.stop_price,
            opportunity.tp1_price,
            Decimal(str(quote.latest_spot_price)),
            confirmed,
            replace(DEFAULT_RULES, estimated_cost_usd_per_oz=opportunity.estimated_cost_usd),
        )
        status = evaluation.price_status
        if confirmed and opportunity.lifecycle_status == MISSED:
            status = MISSED  # The ledger has already settled this opportunity.
    rr = float(round(evaluation.live_rr, 2)) if evaluation and evaluation.live_rr is not None else None
    book.setdefault("execution_numbers", {}).update(
        live_spot_price=quote.latest_spot_price,
        live_quote_at=quote.latest_spot_closed_at,
        live_rr=rr,
        live_rr_at_latest_spot=rr,
        stop_distance_usd=float(evaluation.stop_distance_usd) if evaluation else None,
        priority_2r=evaluation.priority_2r if evaluation else None,
    )
    book["price_status"] = status
    return status, rr


def _frozen_card(batch, proofs):
    card = project_intraday_payload(batch.decision_card_json)
    if "pa_analysis" not in card:
        cutoff = _utc(batch.as_of)
        invalid_archive = False
        if proofs:
            try:
                archive = read_verified_pa(report_storage_root(), batch.batch_id, cutoff, batch.input_manifest_hash, proofs)
            except (ValueError, KeyError, TypeError, OSError):
                archive, invalid_archive = None, True
            if archive is not None:
                card["pa_analysis"] = project_intraday_payload(archive)
                return card
        judgment = {
            "h4_trend": batch.h4_trend, "h1_regime": batch.h1_regime,
            "h1_protection_level": batch.h1_protection_price, "h1_recovery_level": batch.h1_recovery_price,
            **(card.get("current_judgment") or {}),
        }
        card["pa_analysis"] = project_intraday_payload(build_pa_analysis(
            batch_id=batch.batch_id, cutoff=cutoff, judgment=judgment,
            books=card.get("playbooks", []), option_map=batch.option_map_json, proofs=proofs,
        ))
        if invalid_archive:
            for frame in card["pa_analysis"]["timeframes"]:
                frame["missing_reason"] = "本批归档图表未通过读取或完整性核验。"
    return card


def _project_card(batch, card, opportunities, positions, consumed, quote, now, reason, session_closed):
    action = card.setdefault("action_now", {})
    frozen_state = action.get("state", "DATA_SUSPENDED")
    if reason and not session_closed:
        gate = "DATA_SUSPENDED"
    elif positions:
        gate = "POSITION_MANAGEMENT"
    elif session_closed:
        gate = "SESSION_CLOSED_OR_QUIET"
    elif frozen_state == "POSITION_MANAGEMENT":
        gate = "WAITING_FOR_SETUP"  # The simulated position has since closed.
    elif frozen_state not in PRICE_STATES:
        gate = frozen_state
    else:
        gate = None
    by_id = {row.opportunity_id: row for row in opportunities}
    if positions:
        # Preserve derived position-management fields recorded in the frozen card.
        position = positions[0]
        original = card.get("active_position") or {}
        card["active_position"] = {
            **(original if original.get("position_id") == position.position_id else {}),
            **_fields(position, POSITION_FIELDS),
        }
        owner = by_id.get(position.opportunity_id)
        saved = owner.invalidation_rule_json.get("position", {}) if owner is not None else {}
        if saved.get("position_id") == position.position_id:
            card["active_position"]["initial_r_usd"] = saved["initial_r_usd"]
    else:
        card["active_position"] = None

    results = []
    for book in card.get("playbooks", []):
        key = book["opportunity_id"]
        # A confirmed playbook explicitly held back by the frozen decision can
        # have a non-price restriction (direction, strategy or consumed entry).
        held = book.get("lifecycle_status") == "TRIGGERED" and book.get("price_status") == "WAITING_FOR_SETUP"
        book_gate = gate or ("WAITING_FOR_SETUP" if held or key in consumed else None)
        setup = _live_setup(book, by_id.get(key), _utc(batch.as_of), now)
        status, rr = _project_playbook(book, setup, quote, now, book_gate)
        results.append((status, rr, key))

    # Either of the two frozen playbooks can be the actionable one.
    priority = {"CANDIDATE_ACTIONABLE": 0, MISSED: 1, "WAITING_FOR_ENTRY_ZONE": 2}
    results.sort(key=lambda item: priority.get(item[0], 3))
    status, rr, key = results[0] if results else (gate or "WAITING_FOR_SETUP", None, None)
    quote.price_status, quote.live_rr_at_latest_spot, quote.opportunity_id = status, rr, key
    action.update(
        state="WAITING_FOR_SETUP" if status == "WAITING_FOR_ENTRY_ZONE" else status, is_trade_instruction=False
    )
    if action["state"] == MISSED:
        action["label"] = "形态成立，价格已错过"
    elif action["state"] != frozen_state:
        action.pop("label", None)
    return card


def get_intraday_plan_latest(db: Session, *, asset: str = "XAUUSD", now: datetime | None = None):
    now = _utc(now or datetime.now(UTC))
    cost = {"estimated_cost_usd_per_oz": float(DEFAULT_RULES.estimated_cost_usd_per_oz)}
    with db.no_autoflush:
        batch = repo.get_latest_intraday_plan_batch(db, asset)
        if batch is None:
            reason = "intraday_plan_batch_missing"
            return IntradayPlanLatestResponse(
                asset=asset,
                status="empty",
                reason_code=reason,
                cost_assumption=cost,
                decision_card={
                    "action_now": {"state": "DATA_SUSPENDED", "is_trade_instruction": False},
                    "playbooks": [],
                    "active_position": None,
                },
                live_quote_projection=LiveQuoteProjection(price_status="DATA_SUSPENDED"),
                data_quality={"status": "unavailable", "reason_code": reason},
            )
        day = batch.strategy_day
        timeline = repo.list_intraday_plan_batches_by_day(db, asset, day)
        opportunities = repo.list_intraday_opportunities_by_day(db, asset, day)
        positions = repo.get_open_intraday_positions(db, asset)
        consumed = set(
            db.scalars(
                select(IntradaySimulatedPosition.opportunity_id).where(
                    IntradaySimulatedPosition.asset == asset,
                    IntradaySimulatedPosition.strategy_day == day,
                )
            )
        )
        session_closed = is_quiet_hours(now) or resolve_market_session(now.isoformat())["state"] in {
            "CLOSED",
            "MAINTENANCE",
        }
        quote, reason = _read_quote(db, asset, now, session_closed)
        if not reason and (day != resolve_strategy_day(now) or _utc(batch.as_of) > now):
            reason = "batch_outside_current_session"
        proofs = {}
        if "pa_analysis" not in batch.decision_card_json:
            snapshot = IntradayVisibilitySnapshot
            proofs = db.scalar(select(snapshot.market_bars_hash_json).where(
                snapshot.asset == asset, snapshot.strategy_day == day, snapshot.batch_id == batch.batch_id,
                snapshot.as_of == batch.as_of, snapshot.visibility_kind == "BATCH",
                snapshot.input_manifest_hash == batch.input_manifest_hash,
            )) or {}
        card = _project_card(batch, _frozen_card(batch, proofs), opportunities, positions, consumed,
                             quote, now, reason, session_closed)
        lead = next((row for row in opportunities if row.opportunity_id == quote.opportunity_id), None)
        if lead is not None:
            cost["estimated_cost_usd_per_oz"] = float(lead.estimated_cost_usd)
        return IntradayPlanLatestResponse(
            asset=asset,
            strategy_day=day,
            status="partial" if reason else "available",
            reason_code=reason,
            cost_assumption=cost,
            decision_card=card,
            option_price_map=project_intraday_payload(batch.option_map_json),
            current_batch={
                **_fields(batch, BATCH_FIELDS),
                "day_timeline": [_fields(row, "batch_id sequence_no slot_code as_of") for row in timeline],
            },
            live_quote_projection=quote,
            data_quality={"status": "partial" if reason else "available", "reason_code": reason, "checked_at": now},
        )


def get_intraday_plan_by_day(db: Session, *, asset: str = "XAUUSD", strategy_day: date):
    with db.no_autoflush:
        batches = repo.list_intraday_plan_batches_by_day(db, asset, strategy_day)
        opportunities = repo.list_intraday_opportunities_by_day(db, asset, strategy_day)
        positions = db.scalars(
            select(IntradaySimulatedPosition)
            .where(
                IntradaySimulatedPosition.asset == asset,
                IntradaySimulatedPosition.strategy_day == strategy_day,
            )
            .order_by(IntradaySimulatedPosition.opened_at, IntradaySimulatedPosition.position_id)
        )
        snapshots = repo.list_visibility_snapshots_by_day(db, asset, strategy_day)
        proofs = {
            (s.batch_id, s.as_of, s.input_manifest_hash): s.market_bars_hash_json
            for s in snapshots if s.visibility_kind == "BATCH"
        }
        return IntradayPlanByDayResponse(
            asset=asset,
            strategy_day=strategy_day,
            batches=[
                {
                    **_fields(row, BATCH_FIELDS),
                    "decision_card": _frozen_card(row, proofs.get((row.batch_id, row.as_of, row.input_manifest_hash), {})),
                    "option_price_map": project_intraday_payload(row.option_map_json),
                    "previous_settlement": project_intraday_payload(row.previous_settlement_json),
                }
                for row in batches
            ],
            opportunities=[_fields(row, OPPORTUNITY_FIELDS) for row in opportunities],
            positions=[_fields(row, POSITION_FIELDS) for row in positions],
            visibility_summary=[
                _fields(
                    row,
                    "snapshot_key batch_id opportunity_id as_of visibility_kind "
                    "macro_visibility_json cme_visibility_json market_bars_hash_json "
                    "input_manifest_hash",
                )
                for row in snapshots
            ],
        )


def get_intraday_ablation_report(*, asset: str = "XAUUSD", days: int = 20, storage_root: Path | None = None):
    if asset != "XAUUSD" or days < 1:
        raise ValueError("invalid ablation scope")
    root = (storage_root or report_storage_root()).resolve()
    report = (root / "outputs" / "intraday_plan" / asset / "ablation" / f"{days}d" / "latest.json").resolve()
    unavailable = IntradayAblationReportResponse(
        asset=asset,
        days=days,
        status="unavailable",
        reason="ablation_report_invalid",
        experiments=[],
    )
    if not report.is_relative_to(root):
        return unavailable
    try:
        summary = IntradayAblationReportResponse.model_validate_json(report.read_bytes())
    except FileNotFoundError:
        unavailable.reason = "ablation_report_not_generated"
        return unavailable
    except ValidationError:
        return unavailable
    if summary.asset != asset or summary.days != days or (summary.status == "available" and not summary.experiments):
        return unavailable
    return IntradayAblationReportResponse.model_validate(project_intraday_payload(summary))


def record_manual_journal_entry(db: Session, *, opportunity_id: str, payload: ManualJournalRequest):
    position_id = db.scalar(
        select(IntradaySimulatedPosition.position_id).where(
            IntradaySimulatedPosition.opportunity_id == opportunity_id,
        )
    )
    if position_id is None:
        return None
    entry = payload.model_dump(mode="json", exclude={"opportunity_id"})
    position = repo.update_manual_fill_journal(db, position_id, entry)
    if position is None:
        return None
    response = ManualJournalResponse(
        position_id=position.position_id, opportunity_id=opportunity_id, **project_intraday_payload(entry)
    )
    db.commit()
    return response
