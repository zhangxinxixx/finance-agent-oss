"""Publish the standalone news desk's Chinese reading snapshot."""
from datetime import UTC, datetime, timedelta
from pathlib import Path
import json
import math
import os

from apps.features.news.gold_flash import build_gold_flash_items, flash_source, reviewed_headlines
from apps.features.news.market_binding import GOLD_BAR_DURATION, GOLD_WINDOW_BARS, GOLD_WINDOW_DURATION, GOLD_WINDOW_SOURCE
from apps.runtime.immutable_artifact import immutable_json_item, write_immutable_artifact_bundle
from database.queries.warehouse_read import list_completed_warehouse_candles

_DISCOVERY_SOURCES = ("google_news_rss", "reuters_public_news")


def load_gold_bars(db, *, as_of, start_time, require_loaded_by_cutoff=False):
    bars = list_completed_warehouse_candles(
        db, asset="XAUUSD", timeframe="5m", source=GOLD_WINDOW_SOURCE,
        as_of=as_of, bar_duration=GOLD_BAR_DURATION, start_time=start_time,
        limit=(as_of - start_time) // GOLD_BAR_DURATION, require_loaded_by_cutoff=require_loaded_by_cutoff,
    )
    return {bar.open_time + GOLD_BAR_DURATION: bar for bar in bars}


def gold_window(published_at, bars_by_close):
    """Compare the last completed close before publication with six bars later."""
    published = datetime.fromisoformat(published_at).astimezone(UTC)
    start = published.replace(minute=published.minute // 5 * 5, second=0, microsecond=0)
    bars = [bars_by_close.get(start + i * GOLD_BAR_DURATION) for i in range(GOLD_WINDOW_BARS + 1)]
    if any(bar is None or not math.isfinite(bar.close) or bar.close <= 0 for bar in bars):
        return None
    first, last = bars[0], bars[-1]
    return {
        "start": start.isoformat(), "end": (start + GOLD_WINDOW_DURATION).isoformat(),
        "open_price": first.close, "end_price": last.close,
        "change_pct": round(100 * (last.close / first.close - 1), 4),
        "source": GOLD_WINDOW_SOURCE, "fact_ids": [bar.warehouse_fact_id for bar in bars],
    }


def _failed_discovery_without_articles(raw_items, collectors, as_of: str) -> bool:
    rows = {}
    for row in collectors or []:
        if isinstance(row, dict) and row.get("collector") in _DISCOVERY_SOURCES:
            rows[row["collector"]] = row
    if len(rows) != len(_DISCOVERY_SOURCES):
        return False
    for row in rows.values():
        try:
            collected = int(row.get("collected_items") or 0)
        except (TypeError, ValueError):
            return False
        if row.get("status") not in {"unavailable", "failed"} or collected != 0:
            return False
    cutoff = datetime.fromisoformat(as_of)
    return not any(isinstance(item, dict) and flash_source(item, cutoff=cutoff) for item in raw_items)


def archive_gold_flash(*, raw_items, as_of, run_id, retrieved_date, storage_root, db, collectors, event_candidates=()):
    relative = Path("features/news") / retrieved_date / run_id / "gold_flash.json"
    target = Path(storage_root) / relative
    if target.is_file():
        # Dagster can replay a step with this same identity. Keep its frozen edition.
        return relative.as_posix(), json.loads(target.read_text())["editor_status"]

    # Reuse exact editorial titles once in this batch, including when editing is offline.
    known = reviewed_headlines(Path(__file__).resolve().parents[2])
    translations = {e.evidence_text: known[e.evidence_text] for e in event_candidates if e.evidence_text in known}
    editor_model = None
    if os.getenv("FINANCE_AGENT_NEWS_EDITOR_ENABLED") == "1":
        from apps.worker.gold_flash_editor import EDITOR_MODEL, edit_gold_flash_items

        editor_model = EDITOR_MODEL
        items, editor_status, translated = edit_gold_flash_items(
            raw_items, as_of=as_of, run_id=run_id,
            event_candidates=[e for e in event_candidates if e.evidence_text not in translations],
        )
        translations.update(translated)
    else:
        items, editor_status = [], "disabled"
    if editor_status == "empty" and _failed_discovery_without_articles(raw_items, collectors, as_of):
        # A transport failure has no article to edit. Publishing "empty" would
        # replace the previous sourced edition with a completed no-news batch.
        editor_status = "unavailable"
    if editor_status in {"disabled", "unavailable"}:
        items = build_gold_flash_items(raw_items, as_of=as_of)

    cutoff = datetime.fromisoformat(as_of)
    bars_by_close = {}
    if items and db is not None:
        bars_by_close = load_gold_bars(db, as_of=cutoff, start_time=cutoff - timedelta(hours=25))
    for item in items:
        item["market_window"] = gold_window(item["published_at"], bars_by_close)
    snapshot = {
        "run_id": run_id, "as_of": as_of, "editor_status": editor_status, "editor_model": editor_model, "items": items,
        "sources": [{"name": row["collector"], "status": row["status"]} for row in collectors],
    }
    if translations:
        snapshot["headline_translations"] = translations
    write_immutable_artifact_bundle([immutable_json_item(target, snapshot)], storage_root=storage_root)
    return relative.as_posix(), editor_status
