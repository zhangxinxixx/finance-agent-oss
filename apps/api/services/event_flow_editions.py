"""Read one archived news brief by its source cutoff and batch identity."""

import json
import logging
import math
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from apps.api.services._storage import report_storage_root, storage_artifact_ref
from apps.features.news.gold_flash import reviewed_headlines
from apps.features.news.market_binding import GOLD_BAR_DURATION, GOLD_WINDOW_BARS, GOLD_WINDOW_DURATION, GOLD_WINDOW_SOURCE

logger = logging.getLogger(__name__)


class EventFlowEditionConflict(ValueError):
    pass


def _read_object(path: Path) -> dict | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        logger.warning("Could not read archived event document %s: %s", path, exc)
        return None
    return payload if isinstance(payload, dict) else None


def _brief(path: Path) -> dict | None:
    payload = _read_object(path)
    if payload is None or not isinstance(payload.get("daily_market_brief"), dict):
        return None
    if (payload.get("run_id") not in (None, path.parent.name)
            or payload.get("retrieved_date") not in (None, path.parent.parent.name)):
        raise EventFlowEditionConflict("事件快照的登记身份与所在批次不一致")
    return payload["daily_market_brief"]


def _cutoff(brief: dict | None, field: str = "as_of") -> datetime | None:
    stamp = (brief or {}).get(field)
    if not isinstance(stamp, str):
        return None
    try:
        parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def visible_in_brief(payload: dict | None, brief: dict) -> bool:
    stamp, cutoff = _cutoff(payload), _cutoff(brief)
    return stamp is not None and cutoff is not None and stamp <= cutoff


def reader_headlines(view: dict, project_root: Path) -> dict[str, str]:
    """Exact text only. Translations are display labels, never archived facts or source votes."""
    date, run_id = view.get("date"), view.get("run_id")
    if not date or not run_id:
        return {}
    batch = report_storage_root(project_root) / "features/news" / date / run_id / "gold_flash.json"
    flash = _read_object(batch) if batch.is_file() else None
    labels = reviewed_headlines(project_root)
    if flash and flash.get("run_id") == run_id and visible_in_brief(flash, view):
        recorded = flash.get("headline_translations")
        if isinstance(recorded, dict):
            labels.update(recorded)
    if not labels:
        return {}

    # Never ship unrelated titles from the local catalogue to a reader.
    brief = view.get("brief_summary") or {}
    mainline = brief.get("market_mainline") or {}
    texts = [mainline.get("headline"), mainline.get("summary")]
    for event in view.get("events", []):
        texts.append(event.get("title"))
        texts.extend(item.get("title") for item in event.get("related_news_items") or [])
    for group in ("news_highlights", "watchlist", "risk_points"):
        for item in (brief.get("report_inputs") or {}).get(group) or []:
            texts.append((item.get("what_happened") or item.get("event_name")) if isinstance(item, dict) else item)
    for item in (view.get("report_inputs") or {}).get("actionable_inputs", []):
        texts.extend((item.get("title"), item.get("summary")))
    result = {}
    for text in texts:
        if isinstance(text, str):
            # Daily risk points append the recorded verification and transmission codes.
            title = text if text in labels or text.count(" | ") < 2 else text.rsplit(" | ", 2)[0]
            translated = labels.get(title)
            if isinstance(translated, str) and any("一" <= c <= "鿿" for c in translated):
                result[title] = translated
    return result


def _valid_gold_observation(row: dict, event: dict, cutoff: datetime) -> bool:
    start, end = _cutoff(row, "start"), _cutoff(row, "end")
    published, observed = _cutoff(row, "event_time"), _cutoff(row)
    facts = row.get("fact_ids")
    return (
        row.get("asset") == "XAUUSD" and row.get("bar_timeframe") == "5m" and row.get("source") == GOLD_WINDOW_SOURCE
        and published is not None and published == _cutoff(event, "time")
        and observed is not None and published + GOLD_WINDOW_DURATION <= observed <= cutoff
        and start is not None and start <= published < start + GOLD_BAR_DURATION and end == start + GOLD_WINDOW_DURATION
        and isinstance(facts, list) and all(type(i) is int and i > 0 for i in facts)
        and len(facts) == len(set(facts)) == GOLD_WINDOW_BARS + 1
        and all(type(x) in (int, float) and math.isfinite(x) for x in (row.get("open_price"), row.get("end_price"), row.get("change_pct")))
        and row["open_price"] > 0 and row["end_price"] > 0
    )


def attach_gold_observations(view: dict, project_root: Path) -> None:
    """Join only the displayed event, never a related headline or another edition."""
    date, run_id, cutoff = view.get("date"), view.get("run_id"), _cutoff(view)
    if not date or not run_id or not cutoff:
        return
    path = report_storage_root(project_root) / "features/news" / date / run_id / "market_reactions.json"
    if not path.is_file():
        return
    payload = _read_object(path)
    if not payload or payload.get("run_id") != run_id or payload.get("retrieved_date") != date:
        view["warnings"].append("本批行情记录无法读取或批次不符。")
        return
    rows = payload.get("market_observations", [])
    if not isinstance(rows, list):
        view["warnings"].append("本批行情观测格式无效。")
        return
    events = {item["id"]: item for item in view["events"]}
    for row in rows:
        event = events.get(str(row.get("event_id"))) if isinstance(row, dict) else None
        if not event or (event.get("market_validation") or {}).get("windows"):
            continue
        if not _valid_gold_observation(row, event, cutoff):
            view["warnings"].append(f"事件 {event['id']} 的同期观测未通过核验。")
            continue
        # These prices describe time overlap only. No expected direction,
        # threshold, confirmation or publication decision is inferred here.
        event["market_validation"] = {
            "status": "partial", "pricing_status": "unknown", "as_of": row["as_of"],
            "confirmation_summary": {"observed_count": 1},
            "warnings": ["仅记录同期黄金价格变化，未核验事件方向或因果关系。"],
            "windows": {"30m": {"XAUUSD": {
                "baseline_time": row["start"], "after_time": row["end"], "pct_change": row["change_pct"],
                "baseline_close": row["open_price"], "after_close": row["end_price"],
                "source": row["source"], "timeframe": row["bar_timeframe"], "fact_ids": row["fact_ids"],
            }}},
        }
        event["market_snapshot"] = {
            "primary_window": "30m", "observed_assets": ["XAUUSD"], "missing_assets": row.get("missing_assets", []),
        }


def frozen_gold_context(brief: dict, project_root: Path) -> dict:
    storage = report_storage_root(project_root)
    date, run_id = (brief["_artifact_ref"][key] for key in ("date", "run_id"))
    documents = {
        "gold_mainlines": storage / "features/news" / date / run_id / "gold_event_mainlines.json",
        "gold_macro_overview": storage / "analysis/gold_mainlines" / date / run_id / "gold_macro_overview.json",
    }
    context = {}
    for key, path in documents.items():
        if path.is_file():
            payload = _read_object(path)
            if (payload and payload.get("run_id") == run_id and payload.get("retrieved_date") == date
                    and visible_in_brief(payload, brief)):
                context[key] = payload
    return context


@lru_cache(maxsize=256)
def _indexed_cutoff(path: Path, mtime_ns: int, size: int) -> datetime | None:
    # Cache only the small index entry; a changed file or another archive root has a new key.
    return _cutoff(_brief(path))


def read_daily_market_brief(project_root: Path, *, date: str | None = None, run_id: str | None = None,
                            as_of: datetime | None = None) -> dict | None:
    base = report_storage_root(project_root) / "features" / "news"
    if not base.is_dir():
        return None
    if run_id:
        path = base / date / run_id / "daily_market_brief.json"
        if not path.is_file():
            return None
    else:
        days = [base / date] if date else sorted((d for d in base.iterdir() if d.is_dir()), reverse=True)
        path = None
        for day in days:
            candidates = []
            for candidate in day.glob("*/daily_market_brief.json"):
                stat = candidate.stat()
                cutoff = _indexed_cutoff(candidate, stat.st_mtime_ns, stat.st_size)
                if cutoff is not None and (as_of is None or cutoff <= as_of):
                    candidates.append((cutoff, candidate))
            if candidates:
                _, path = max(candidates)
                break
        if path is None:
            return None
    brief = _brief(path)
    if brief is None:
        return None
    if run_id and as_of is not None and _cutoff(brief) != as_of:
        raise EventFlowEditionConflict("事件快照的截止时间与指定批次不一致")
    brief["_artifact_ref"] = {
        "date": path.parent.parent.name, "run_id": path.parent.name,
        "path": storage_artifact_ref(path, project_root),
    }
    return brief
