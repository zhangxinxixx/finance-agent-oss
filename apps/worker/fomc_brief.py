"""Publish research for a confirmed Fed meeting with a frozen pre-decision baseline."""
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from uuid import UUID

from apps.api.services.fedwatch_read_model_service import get_latest_fedwatch_factor_view
from apps.api.services.macro_service import MacroReadError, get_market_macro_latest
from apps.collectors.macro.fomc_release import collect_fomc_release
from apps.features.macro.fomc_brief import build_fomc_brief
from apps.features.macro.fomc_editions import latest_fomc_brief
from apps.runtime.immutable_artifact import immutable_json_item, write_immutable_artifact_bundle
from apps.worker.fedwatch import fedwatch_settings, refresh_fedwatch
from apps.worker.gold_flash_snapshot import gold_window
from database.queries.warehouse_read import list_completed_warehouse_candles

_BAR = timedelta(minutes=5)
_CANDLE_SOURCE = "twelvedata_xauusd_5m"
_INDICATORS = {
    "US02Y": "美国 2 年期国债", "US10Y": "美国 10 年期国债", "REAL10Y": "美国 10 年期实际收益率",
    "BREAKEVEN_10Y": "10 年期盈亏平衡通胀率", "DXY": "美元指数", "BROAD_DOLLAR": "广义美元指数",
}


def _market(session, cutoff, decision_at, press_at):
    observations, warnings = [], []
    try:
        macro = get_market_macro_latest(db=session) or {}
    except MacroReadError as exc:
        macro = {}
        warnings.append(f"宏观发布不可用（{exc}）")
    if macro and (not macro.get("computed_at") or datetime.fromisoformat(macro["computed_at"]) > cutoff):
        macro = {}
        warnings.append("宏观版本尚未在本次截止时点生成。")

    def add(key, label, value, unit, observed_at, source, **metadata):
        if isinstance(value, (float, int)) and observed_at:
            observations.append(dict(key=key, label=label, value=value, unit=unit, observed_at=observed_at,
                                     source=source, **metadata))

    for key, label in _INDICATORS.items():
        row = macro.get("indicators", {}).get(key) or {}
        refs = row.get("source_refs") or []
        if refs:
            add(key, label, row.get("value"), row.get("unit"), row.get("date"), refs[0].get("source"),
                source_url=refs[0].get("source_url"), fact_id=refs[0].get("source_record_id"),
                daily_change=row.get("daily_change"), previous_date=row.get("previous_date"))
    infl = (macro.get("inflation") or {}).get("series", {})
    for key, series, label in [("CORE_PCE_MOM","core_pce","美国核心 PCE 环比（季调）"),
                               ("CORE_CPI_MOM","core_cpi","美国核心 CPI 环比（季调）")]:
        row = infl.get(series) or {}
        if row.get("status") == "available":
            add(key, label, row.get("mom_pct"), "%", row.get("observation_date"), row.get("symbol"),
                source_url=f"https://fred.stlouisfed.org/series/{row['symbol']}")
    employment = macro.get("employment") or {}
    metrics = employment.get("metrics") or {}
    payroll = metrics.get("CES0000000001") or {}
    add("PAYROLLS", "美国新增非农就业（发布值）", employment.get("new_jobs_thousands"), "千人",
        employment.get("release_date"), "BLS", source_url="https://www.bls.gov/news.release/empsit.nr0.htm",
        reference_period=payroll.get("current_month"), vintage_status=employment.get("vintage_status"))
    gdp = (macro.get("growth") or {}).get("metrics", {}).get("GDP_NOW") or {}
    add("GDP_NOW", "亚特兰大联储 GDPNow 预测", gdp.get("value"), "%（季环比年率）", gdp.get("observation_date"),
        "Atlanta Fed", reference_period=gdp.get("reference_period"),
        source_url="https://www.atlantafed.org/cqer/research/gdpnow")
    # Query within the window for this edition; never cross a missing bar or substitute futures for spot.
    start = min(cutoff - timedelta(hours=4), decision_at - _BAR)
    bars = list_completed_warehouse_candles(
        session, asset="XAUUSD", timeframe="5m", source=_CANDLE_SOURCE, as_of=cutoff,
        bar_duration=_BAR, start_time=start, limit=800,
    )
    closed = {bar.open_time + _BAR: bar for bar in bars}
    if closed:
        stamp = max(closed)
        bar = closed[stamp]
        add("XAUUSD", "现货黄金 · 最近完整 5 分钟收盘", bar.close, "美元/盎司", stamp.isoformat(),
            bar.source, fact_id=bar.warehouse_fact_id)
    windows = []
    for label, anchor in [("决议发布后 30 分钟", decision_at), ("记者会开始后 30 分钟", press_at)]:
        sample = gold_window(anchor.isoformat(), closed) if cutoff >= anchor + timedelta(minutes=30) else None
        status = "available" if sample else ("pending" if cutoff < anchor + timedelta(minutes=30) else "unavailable")
        windows.append({"label": label, "anchor": anchor.isoformat(), "status": status, **(sample or {})})
    observed_keys = {row["key"] for row in observations}
    missing = [label for key, label in _INDICATORS.items() if key not in observed_keys]
    if "XAUUSD" not in observed_keys:
        missing.append("现货黄金 5 分钟收盘")
    if missing:
        warnings.append("缺少可核验观测：" + "、".join(missing))
    return {"observations": observations, "windows": windows, "macro_result_id": macro.get("result_id"), "warnings": warnings}


def publish_fomc_brief(*, session, storage_root: Path, meeting_date, decision_at, press_at,
                       calendar_url: str, run_id: str, stage: str):
    run_id = str(UUID(run_id))
    path = storage_root / "features/fomc_briefs" / meeting_date.isoformat() / f"{run_id}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    started = datetime.now(UTC)
    if started < decision_at:
        # Reuse the ingestion job's rate limit and its persisted source clocks.
        refresh_fedwatch(session, storage_root=storage_root, run_id=run_id, event_window=True)
        session.commit()
    official = collect_fomc_release(meeting_date=meeting_date, decision_at=decision_at, press_at=press_at,
                                    as_of=datetime.now(UTC), storage_root=storage_root)
    cutoff = datetime.now(UTC)
    fedwatch = get_latest_fedwatch_factor_view(session, as_of=cutoff.isoformat(),
        allowed_staleness_seconds=fedwatch_settings(event_window=True)["allowed_staleness_seconds"])
    frozen = latest_fomc_brief(storage_root, decision_at, meeting_date=meeting_date, premeeting=True) if cutoff >= decision_at else None
    doc = build_fomc_brief(meeting_date=meeting_date.isoformat(), decision_at=decision_at.isoformat(),
        press_at=press_at.isoformat(), as_of=cutoff.isoformat(), fedwatch=fedwatch, official=official,
        market=_market(session, cutoff, decision_at, press_at), premeeting=frozen)
    attempt = fedwatch.get("latest_attempt") if cutoff < decision_at else None
    if attempt and isinstance(attempt.get("collected_at"), datetime):
        attempt = {**attempt, "collected_at": attempt["collected_at"].isoformat()}
    doc.update(run_id=run_id, stage=stage, calendar_url=calendar_url, premeeting_run_id=(frozen or {}).get("run_id"),
               latest_fedwatch_attempt=attempt)
    write_immutable_artifact_bundle([immutable_json_item(path, doc)], storage_root=storage_root)
    return doc
