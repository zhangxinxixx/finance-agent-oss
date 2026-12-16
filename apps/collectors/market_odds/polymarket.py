"""Polymarket Gamma public API collector for gold-macro market odds.

Collects primary-source prediction market contracts across five gold-relevant
macro themes (precious metals, crude oil, Fed policy, US macro, Middle East
geopolitics), archives exact raw JSON bytes with SHA-256 provenance, and never
invents quotes when upstream requests fail.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx

POLYMARKET_GAMMA_BASE_URL = "https://gamma-api.polymarket.com"
POLYMARKET_PUBLIC_SEARCH_URL = f"{POLYMARKET_GAMMA_BASE_URL}/public-search"
POLYMARKET_EVENTS_URL = f"{POLYMARKET_GAMMA_BASE_URL}/events"
POLYMARKET_EVENT_WEB_BASE = "https://polymarket.com/event"

_DEFAULT_TIMEOUT = 15.0
_MAX_EVENTS_PER_GROUP = 3
_INTRADAY_NOISE_RE = re.compile(
    r"\b(?:5m|15m|30m|1h|4h|up\s+or\s+down|5:\d{2}\s*[ap]m|\d{1,2}:\d{2}\s*[ap]m)\b",
    re.IGNORECASE,
)
_NON_MARKET_GOLD_NOISE_RE = re.compile(
    r"\b(?:olympic|medal|golden\s+globe|oscar|grammy|goldman|gold\s+cup|fifa|nba|nfl|minecraft|league\s+of\s+legends)\b",
    re.IGNORECASE,
)
_NON_US_MACRO_RE = re.compile(
    r"\b(?:mexico|u\.?k\.?|united\s+kingdom|britain|japan|china|brazil|south\s+africa|canada|eurozone|europe|india|australia|germany|france|korea)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class TopicQuerySpec:
    group_key: str
    queries: tuple[str, ...]
    max_events: int = _MAX_EVENTS_PER_GROUP


DEFAULT_TOPIC_SPECS: tuple[TopicQuerySpec, ...] = (
    TopicQuerySpec(
        group_key="precious_metals",
        queries=("gold", "xauusd", "silver", "xagusd"),
        max_events=3,
    ),
    TopicQuerySpec(
        group_key="oil",
        queries=("WTI", "crude oil"),
        max_events=2,
    ),
    TopicQuerySpec(
        group_key="policy_fed",
        queries=("Fed decision", "Fed rate cuts"),
        max_events=3,
    ),
    TopicQuerySpec(
        group_key="macro_economy",
        queries=("Core CPI", "Core PCE", "US recession", "Unemployment Rate"),
        max_events=3,
    ),
    TopicQuerySpec(
        group_key="geopolitics",
        queries=("Strait of Hormuz", "US-Iran ceasefire", "Israel Iran ceasefire"),
        max_events=3,
    ),
)


@dataclass(frozen=True, slots=True)
class PolymarketCollectionResult:
    snapshot_id: str
    trade_date: str
    collected_at: str
    status: str  # "ok" | "partial" | "failed"
    events: list[dict[str, Any]]
    raw_payload: dict[str, Any]
    raw_bytes: bytes
    raw_sha256: str
    raw_path: str | None = None
    query_stats: dict[str, Any] = field(default_factory=dict)
    errors: list[dict[str, str]] = field(default_factory=list)


def _as_float(value: Any) -> float:
    if isinstance(value, bool) or value is None:
        return 0.0
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return 0.0
    return parsed if parsed == parsed else 0.0


def _event_matches_group(group_key: str, event: dict[str, Any]) -> bool:
    if not isinstance(event, dict):
        return False
    if event.get("closed") is True or event.get("active") is False:
        return False
    title = str(event.get("title") or "").strip()
    slug = str(event.get("slug") or "").strip()
    text = f"{title} {slug}"
    if not title or not slug:
        return False
    if _INTRADAY_NOISE_RE.search(text):
        return False
    markets = event.get("markets")
    if not isinstance(markets, list) or not markets:
        return False
    open_markets = [
        m for m in markets
        if isinstance(m, dict) and m.get("closed") is not True and m.get("active") is not False
    ]
    if not open_markets:
        return False

    lower = text.lower()
    if group_key == "precious_metals":
        if _NON_MARKET_GOLD_NOISE_RE.search(lower):
            return False
        return any(
            token in lower
            for token in ("gold (gc)", "xauusd", "gold (", "gold hit", "silver (si)", "xagusd", "silver hit", "silver (")
        )
    if group_key == "oil":
        return any(token in lower for token in ("wti", "crude oil", "brent", "oil hit"))
    if group_key == "policy_fed":
        if _NON_US_MACRO_RE.search(lower):
            return False
        return (
            ("fed " in lower or "fomc" in lower or "federal reserve" in lower)
            and any(token in lower for token in ("decision", "rate cut", "rate hike", "interest rate", "bps"))
        )
    if group_key == "macro_economy":
        if _NON_US_MACRO_RE.search(lower):
            return False
        if any(token in lower for token in ("core cpi", "core pce", "cpi ", "pce ")):
            return True
        if "recession" in lower and ("us " in lower or "u.s." in lower or lower.startswith("recession")):
            return True
        if "unemployment rate" in lower:
            return True
        return False
    if group_key == "geopolitics":
        return any(
            token in lower
            for token in ("hormuz", "iran", "ceasefire", "middle east")
        )
    return False


def _event_priority_score(group_key: str, event: dict[str, Any]) -> tuple[int, float, float]:
    title = str(event.get("title") or "").lower()
    slug = str(event.get("slug") or "").lower()
    vol24 = _as_float(event.get("volume24hr"))
    liq = _as_float(event.get("liquidity") or event.get("liquidityNum"))
    bonus = 0
    if group_key == "precious_metals":
        if "xauusd" in slug or "gold (gc)" in title:
            bonus += 30
        elif "xagusd" in slug or "silver" in title:
            bonus += 20
        if "week of" in title:
            bonus -= 5
    elif group_key == "oil":
        if "wti" in slug or "wti" in title:
            bonus += 25
        if "all time high" in title:
            bonus += 10
    elif group_key == "policy_fed":
        if "fed decision in" in title:
            bonus += 30
        elif "how many fed rate" in title:
            bonus += 15
    elif group_key == "macro_economy":
        if "core cpi" in title or "core pce" in title:
            bonus += 20
        if "unemployment" in title:
            bonus += 20
        if "us recession" in title and "dem sweep" not in title:
            bonus += 25
        if "dem sweep" in title or "gop" in title:
            bonus -= 30
    elif group_key == "geopolitics":
        if "hormuz" in title and "returns to normal" in title:
            bonus += 25
        if "us-iran" in slug or "israel" in slug and "ceasefire" in title:
            bonus += 20
        if "peak daily ship" in title:
            bonus -= 10
    return (bonus, vol24, liq)


def _fetch_event_detail(client: httpx.Client, slug: str) -> dict[str, Any] | None:
    response = client.get(POLYMARKET_EVENTS_URL, params={"slug": slug})
    response.raise_for_status()
    payload = response.json()
    if isinstance(payload, list) and payload and isinstance(payload[0], dict):
        return payload[0]
    return None


def collect_polymarket_market_odds(
    *,
    storage_root: Path | str | None = None,
    now: datetime | None = None,
    snapshot_id: str | None = None,
    topic_specs: tuple[TopicQuerySpec, ...] = DEFAULT_TOPIC_SPECS,
    client: httpx.Client | None = None,
    timeout: float = _DEFAULT_TIMEOUT,
    persist_raw: bool = True,
) -> PolymarketCollectionResult:
    """Collect active Polymarket gold-macro events and archive raw JSON bytes."""

    clock = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    collected_at = clock.isoformat()
    trade_date = clock.date().isoformat()
    resolved_snapshot_id = snapshot_id or f"pm-{clock.strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:8]}"

    owns_client = client is None
    http = client or httpx.Client(timeout=timeout, follow_redirects=True)
    errors: list[dict[str, str]] = []
    query_stats: dict[str, Any] = {"queries_total": 0, "queries_succeeded": 0, "groups": {}}
    selected_events: list[dict[str, Any]] = []
    global_seen_slugs: set[str] = set()

    try:
        for spec in topic_specs:
            candidates_by_slug: dict[str, dict[str, Any]] = {}
            group_hits = 0
            for query in spec.queries:
                query_stats["queries_total"] += 1
                try:
                    resp = http.get(
                        POLYMARKET_PUBLIC_SEARCH_URL,
                        params={"q": query, "limit_per_type": 8},
                    )
                    resp.raise_for_status()
                    body = resp.json()
                    query_stats["queries_succeeded"] += 1
                except Exception as exc:  # noqa: BLE001
                    errors.append({
                        "group_key": spec.group_key,
                        "query": query,
                        "error": f"{type(exc).__name__}: {exc}",
                    })
                    continue

                raw_events = body.get("events") if isinstance(body, dict) else None
                if not isinstance(raw_events, list):
                    continue
                for event in raw_events:
                    if not _event_matches_group(spec.group_key, event):
                        continue
                    slug = str(event.get("slug") or "").strip()
                    if not slug or slug in global_seen_slugs:
                        continue
                    if slug not in candidates_by_slug:
                        candidates_by_slug[slug] = event
                        group_hits += 1

            ranked = sorted(
                candidates_by_slug.values(),
                key=lambda ev: _event_priority_score(spec.group_key, ev),
                reverse=True,
            )[: spec.max_events]

            enriched_for_group: list[dict[str, Any]] = []
            for event in ranked:
                slug = str(event.get("slug") or "").strip()
                detailed = event
                try:
                    fetched = _fetch_event_detail(http, slug)
                    if fetched is not None:
                        detailed = fetched
                except Exception as exc:  # noqa: BLE001
                    errors.append({
                        "group_key": spec.group_key,
                        "query": f"event:{slug}",
                        "error": f"{type(exc).__name__}: {exc}",
                    })
                global_seen_slugs.add(slug)
                event_copy = dict(detailed)
                event_copy["_topic_group"] = spec.group_key
                event_copy["_event_url"] = f"{POLYMARKET_EVENT_WEB_BASE}/{slug}"
                enriched_for_group.append(event_copy)

            selected_events.extend(enriched_for_group)
            query_stats["groups"][spec.group_key] = {
                "matched_candidates": group_hits,
                "selected_events": len(enriched_for_group),
                "slugs": [str(ev.get("slug") or "") for ev in enriched_for_group],
            }
    finally:
        if owns_client:
            http.close()

    if selected_events and not errors:
        status = "ok"
    elif selected_events:
        status = "partial"
    else:
        status = "failed"

    raw_payload: dict[str, Any] = {
        "schema_version": "polymarket_raw_market_odds.v1",
        "source_kind": "polymarket_primary_odds",
        "platform_id": "polymarket",
        "snapshot_id": resolved_snapshot_id,
        "trade_date": trade_date,
        "collected_at": collected_at,
        "status": status,
        "api_base_url": POLYMARKET_GAMMA_BASE_URL,
        "query_stats": query_stats,
        "errors": errors,
        "events": selected_events,
    }
    raw_bytes = (json.dumps(raw_payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    raw_sha256 = hashlib.sha256(raw_bytes).hexdigest()

    raw_path_str: str | None = None
    if persist_raw and storage_root is not None:
        root = Path(storage_root).expanduser()
        target = root / "raw" / "market_odds" / "polymarket" / trade_date / f"{resolved_snapshot_id}.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".json.tmp")
        tmp.write_bytes(raw_bytes)
        tmp.replace(target)
        raw_path_str = target.as_posix()

    return PolymarketCollectionResult(
        snapshot_id=resolved_snapshot_id,
        trade_date=trade_date,
        collected_at=collected_at,
        status=status,
        events=selected_events,
        raw_payload=raw_payload,
        raw_bytes=raw_bytes,
        raw_sha256=raw_sha256,
        raw_path=raw_path_str,
        query_stats=query_stats,
        errors=errors,
    )
