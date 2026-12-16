"""Evidence for the New York close and Friday research editions."""

from __future__ import annotations

import json
import math
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import select

from apps.analysis.snapshots.report_continuity import previous_weekly_context
from apps.features.macro.inflation import SERIES as INFLATION_SERIES
from apps.features.research.gold_period import build_period_evidence
from apps.llm.audit import canonical_sha256
from apps.scheduler.market_hours import xauusd_collection_is_open
from apps.worker.gold_session_evidence import (
    NY,
    bjt,
    calendar,
    headlines,
    morning,
    option_evidence,
    settlement_at,
    spot,
)
from database.models.intraday_plan import IntradayPlanBatch
from database.queries.warehouse_fedwatch import get_fedwatch_warehouse_snapshot
from database.queries.warehouse_read import list_warehouse_macro_observations

PERIODS = {"daily": "gold_close_review", "weekly": "gold_macro_weekly"}
# Local warehouse conventions include scaled balance sheet series, in USD billions.
SERIES = (
    ("treasury_rates", "%", "DGS2 DGS10 DGS30 DFII5 DFII10 DFII30"),
    ("fred", "%", "T10YIE BAMLH0A0HYM2 EFFR SOFR"),
    ("fed_prates", "%", "IORB"),
    ("fred", "十亿美元", "WALCL WRESBAL WTREGEN RRPONTSYD"),
    ("fred", "点", "VIXCLS DTWEXBGS"),
    ("fred", "人", "ICSA"),
    ("fred", "指数点", "CPIAUCSL CPILFESL CPIENGSL CUSR0000SAH1 CUSR0000SASLE PCEPI PCEPILFE PPIFIS"),
    ("fred", "千个", "JTSJOL"),
    ("fred", "美元/桶", "DCOILWTICO DCOILBRENTEU"),
    ("bls_public_api_v2", "千人", "CES0000000001"),
    ("bls_public_api_v2", "美元/小时", "CES0500000003"),
    ("bls_public_api_v2", "%", "LNS11300000 LNS14000000"),
    ("ism_official", "指数点", "ISM_MANUFACTURING ISM_SERVICES ISM_SERVICES_PRICES"),
    ("cnbc", "点", "DXY"),
    ("atlanta_fed_gdpnow", "年化%", "GDP_NOW"),
    ("spdr_gld", "吨", "GLD_gold_holdings_tonnes"),
    ("cftc", "手，期货与期权合并", "COT_GOLD_combined_mm_long COT_GOLD_combined_mm_short COT_GOLD_combined_mm_net"),
)


WEEKLY_SERIES = (
    ("treasury_rates", "%", "DGS3MO DGS5"),
    ("fred", "%", "T5YIE T5YIFR"),
    ("fred", "指数点", "CPIAUCNS CPILFENS CPIUFDSL CUSR0000SACL1E CUSR0000SEHA CUSR0000SEHC"),
    ("ssga_gld", "份", "GLD_shares_outstanding"),
    (
        "cftc",
        "手，仅期货",
        "COT_GOLD_mm_long COT_GOLD_mm_short COT_GOLD_mm_net COT_GOLD_open_interest "
        "COT_GOLD_other_long COT_GOLD_other_short",
    ),
    ("cftc", "手，期货与期权合并", "COT_GOLD_combined_open_interest"),
)


def identity(day: date, cadence: str, *, comparison=False):
    if cadence not in PERIODS or day.weekday() > 4 or (cadence == "weekly" and day.weekday() != 4):
        raise ValueError("choose a trading weekday for daily, Friday for weekly")
    caller = PERIODS[cadence]
    if comparison and cadence != "weekly":
        raise ValueError("only a weekly edition can have a comparison")
    run_id = uuid5(NAMESPACE_URL, f"{caller}/{day}" + ("/comparison-v2" if comparison else ""))
    return caller, run_id, f"{caller}:{run_id}"


def public_notes(path: Path | None, cutoff: datetime):
    """Manual source observations are evidence only. No network calls or executable input."""
    if path is None:
        return []
    rows = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise ValueError("expected a list of source observations")
    for r in rows:
        if not isinstance(r, dict) or set(r) != {"label", "period", "url", "fact", "retrieved_at", "published_bjt"}:
            raise ValueError("source requires date, observation, URL and provenance")
        if not all(isinstance(r[k], str) and r[k].strip() for k in ("label", "period", "url", "fact", "retrieved_at")):
            raise ValueError("empty source field")
        url = urlsplit(r["url"])
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username
            or url.password
            or any(word in str(r).lower() for word in ("金十", "jin10"))
        ):
            raise ValueError("invalid public reference")
        at = datetime.fromisoformat(r["retrieved_at"])
        pub = datetime.fromisoformat(r["published_bjt"]) if r["published_bjt"] is not None else None
        if at.utcoffset() is None or at > cutoff or (pub and (pub.utcoffset() is None or pub > at)):
            raise ValueError("reference outside research cutoff")
    return rows


def observations(db, day, cutoff, *, weekly=False):
    data = {}
    for source, unit, symbols in SERIES + (WEEKLY_SERIES if weekly else ()):
        for symbol in symbols.split():
            monthly = weekly and symbol in INFLATION_SERIES
            rows = list_warehouse_macro_observations(
                db,
                source_key=source,
                symbol=symbol,
                as_of=cutoff,
                end_date=day,
                require_loaded_by_cutoff=True,
                limit=13 if monthly else 8,
            )
            series = []
            for r in sorted(rows, key=lambda r: r.observation_date, reverse=True):
                if (
                    r.value is None
                    or not math.isfinite(r.value)
                    or r.retrieved_at is None
                    or r.retrieved_at > cutoff
                    or not r.version_sha256
                    or not r.source_url
                ):
                    continue
                if not monthly and r.observation_date < day - timedelta(days=7) and len(series) >= 2:
                    break
                url = f"https://fred.stlouisfed.org/series/{symbol}" if source == "fred" else r.source_url
                series.append(
                    dict(
                        date=str(r.observation_date),
                        value=r.value,
                        retrieved_at=bjt(r.retrieved_at),
                        fact=r.warehouse_fact_id,
                        sha256=r.version_sha256,
                        url=url,
                        **({"raw_path": r.raw_path} if monthly else {}),
                    )
                )
            if series:
                data[symbol] = dict(source=source, unit=unit, history=series)
    return data


def policy_pricing(db, cutoff):
    snapshot = get_fedwatch_warehouse_snapshot(db, as_of=cutoff)
    if not snapshot:
        return None
    meetings = sorted({r["meeting_date"] for r in snapshot["rows"] if r["comparison_window"] == "current"})
    return {
        **{k: snapshot[k] for k in ("snapshot_id", "source_url", "collected_at", "as_of", "content_hash")},
        "rows": [
            r
            for r in snapshot["rows"]
            if r["meeting_date"] in meetings[:2]
            and r["comparison_window"] in {"current", "1d", "1w"}
            and r["probability"] > 0
        ],
    }


def weekend_news(db, close, cutoff):
    """Published after the Friday close. Headlines are leads, never market observations."""
    labels = {"fed_rss": "美联储", "reuters_public_news": "路透", "eia_energy": "美国能源信息署"}
    return [
        dict(
            label=labels[row["source"]],
            period="周五收盘后",
            published_bjt=row["published"],
            retrieved_at=row["retrieved"],
            url=row["url"],
            fact=row["title"],
            evidence_kind="headline_only",
            warehouse_fact_id=row["fact"],
        )
        for row in headlines(db, close, cutoff)
        if row["url"]
        and close < datetime.fromisoformat(row["published"]) <= datetime.fromisoformat(row["retrieved"]) <= cutoff
        and not any(word in (row["title"] + row["url"]).lower() for word in ("金十", "jin10"))
    ]


def _prior_decisions(db, day, close):
    batches = db.scalars(
        select(IntradayPlanBatch)
        .where(
            IntradayPlanBatch.asset == "XAUUSD",
            IntradayPlanBatch.strategy_day == day,
            IntradayPlanBatch.as_of <= close,
            IntradayPlanBatch.created_at <= close,
        )
        .order_by(IntradayPlanBatch.as_of)
    )
    return [
        dict(
            batch_id=r.batch_id,
            as_of=bjt(r.as_of),
            registered_at=bjt(r.created_at),
            state=r.decision_card_json["action_now"]["state"],
            direction_filter=r.allowed_direction,
            protection=str(r.h1_protection_price) if r.h1_protection_price is not None else None,
            input_sha256=r.input_manifest_hash,
        )
        for r in batches
    ]


def prepare(db, root, *, day: date, cadence: str, cutoff: datetime, notes=None, comparison=False, refresh=False):
    caller, run_id, report_id = identity(day, cadence, comparison=comparison)
    close = datetime.combine(day, time(17), NY)
    if cutoff.utcoffset() is None or not close <= cutoff <= datetime.now(UTC):
        raise ValueError("cutoff must be an elapsed, timezone-aware post-close instant")
    weekly = cadence == "weekly"
    supplemental = None
    if refresh:
        from apps.collectors.research.weekly_gold import collect_weekly_sources
        from apps.worker.gold_weekly_evidence import ensure_friday_settlement
        from apps.worker.gold_weekly_refresh import missing_sources, refresh_missing

        if not weekly or cutoff.astimezone(NY).date() not in (day, day + timedelta(days=1), day + timedelta(days=2)):
            raise ValueError("live collection only applies to the current reporting weekend")
        supplemental = collect_weekly_sources(root, day)
        try:
            supplemental["cme_collection"] = ensure_friday_settlement(db, root, day)
        except (RuntimeError, ValueError, OSError) as exc:
            supplemental["cme_collection"] = "failed"
            supplemental["gaps"].append(dict(source="CME 公报补采", reason=type(exc).__name__))
        checked = datetime.now(UTC)
        plan = missing_sources(
            observations(db, day, checked, weekly=True), policy_pricing(db, checked), close, supplemental["calendar"]
        )
        supplemental["warehouse_refresh"] = refresh_missing(db, root, plan, str(run_id), supplemental["gaps"], day)
        cutoff = datetime.now(UTC)
    refs = public_notes(notes, cutoff)
    # Pull the exact reference session, including Sunday's open for Monday and the prior Friday for weekly.
    start = datetime.combine(day - timedelta(days=8), time(18), NY)
    session_open = datetime.combine(day - timedelta(days=1), time(18), NY)
    frames = {"5m": start, "15m": session_open, "1h": start, "4h": start - timedelta(days=7)}
    candles = {
        frame: [
            r
            for r in spot(db, cutoff, frame, since)
            if datetime.fromisoformat(r["close_at"]) <= close
            and xauusd_collection_is_open(datetime.fromisoformat(r["open_at"]))
        ]
        for frame, since in frames.items()
    }
    period = build_period_evidence(candles["5m"], day, cadence, cutoff)
    if period["sessions"][-1]["scheduled_1700_close"] is None:
        raise ValueError("missing verified NY 17:00 spot close")
    settlement = settlement_at(db, root, day, cutoff, weekly_close=weekly)
    packet = dict(
        schema="gold_period_review.v2" if weekly else "gold_period_review.v1",
        report_id=report_id,
        run_id=str(run_id),
        trade_date=str(day),
        cadence=cadence,
        report_type=caller,
        research_cutoff=bjt(cutoff),
        market_close=bjt(close),
        historical_replay=False,
        price=period,
        candles=candles,
        observations=observations(db, day, cutoff, weekly=weekly),
        fedwatch=policy_pricing(db, cutoff),
        calendar=calendar(db, root, close, cutoff),
        sources=refs,
        options=None,
    )
    if cadence == "daily":
        packet.update(morning=morning(db, day, cutoff, root), decisions=_prior_decisions(db, day, close))
    elif notes is None:
        packet["sources"] = weekend_news(db, close, cutoff)
    if settlement:
        packet["options"] = option_evidence(root, settlement, cutoff, include_nearby=weekly)
    if weekly:
        from apps.worker.gold_weekly_evidence import add_weekly_evidence

        if comparison:
            packet["comparison_of"] = identity(day, cadence)[2]
        prior_id = identity(day - timedelta(days=7), cadence)[2]
        packet["previous_week"] = previous_weekly_context(db, root, day, cutoff, prior_id)
        add_weekly_evidence(packet, root, day, cutoff, supplemental)
    return packet


def model_input(packet):
    """Keep every fact and input hash in the archive, send the model the observations it can interpret."""
    projected = {k: v for k, v in packet.items() if k not in ("candles", "options")}
    projected["evidence_sha256"] = canonical_sha256(packet)
    # Preserve the date, provider, units and receipt of each point without repeating the same URL and hashes.
    projected["observations"] = {
        symbol: dict(
            source=series["source"],
            unit=series["unit"],
            url=series["history"][0]["url"],
            history=[{k: r[k] for k in ("date", "value", "retrieved_at")} for r in series["history"]],
        )
        for symbol, series in packet["observations"].items()
    }
    projected["bars_bjt"] = {}
    # Show the first and last bars bracketing each timed announcement, plus the last trading day.
    releases = [datetime.fromisoformat(s["published_bjt"]) for s in packet["sources"] if s["published_bjt"]]
    if packet.get("schema") == "gold_period_review.v2":
        releases += [datetime.fromisoformat(e["at"]) for e in packet["calendar"]]
    since = datetime.fromisoformat(packet["price"]["sessions"][-1]["start_at"])
    for frame, rows in packet["candles"].items():
        projected["bars_bjt"][frame] = [
            [r["close_at"][:16], *(round(r[key], 2) for key in ("o", "h", "l", "c"))]
            for r in rows
            if frame != "5m"
            or datetime.fromisoformat(r["close_at"]) >= since
            or any(abs(datetime.fromisoformat(r["close_at"]) - t) <= timedelta(minutes=30) for t in releases)
        ]
    opt = packet["options"]
    if opt:
        projected["options"] = {
            k: v
            for k, v in opt.items()
            if k
            in {
                "stage",
                "trade_date",
                "bulletin",
                "contracts",
                "available_at",
                "model",
                "skew",
                "historical_comparison",
                "sources",
                "spot_basis",
                "active_flow",
                "walls",
                "greek_scope",
                "validation",
            }
        }
        if packet.get("schema") == "gold_period_review.v2":
            for key in (
                "summary",
                "nearby_100_usd",
                "roots",
                "inventory_by_side",
                "params",
                "valuation_coverage",
                "range_method",
            ):
                if key in opt:
                    projected["options"][key] = opt[key]
    return projected
