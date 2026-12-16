"""End-to-end unit and integration tests for Polymarket market-odds pipeline."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from apps.analysis.agents.market_odds import analyze_market_odds
from apps.analysis.market_odds.thematic_analysis import build_market_odds_thematic_analysis
from apps.api.services.report_market_odds_service import (
    list_report_market_odds_history,
    load_latest_report_market_odds_view,
    load_report_market_odds_view,
)
from apps.collectors.market_odds.polymarket import (
    PolymarketCollectionResult,
    _event_matches_group,
)
from apps.features.market_odds.polymarket_evidence import (
    TraditionalMarketReference,
    build_polymarket_odds_snapshot,
)
from apps.worker.market_odds import refresh_polymarket_market_odds
from apps.worker.market_odds_evidence import load_market_odds_research_context


def _sample_raw_payload(collected_at: str = "2026-12-14T08:00:00+00:00") -> dict[str, Any]:
    return {
        "schema_version": "polymarket_raw_market_odds.v1",
        "source_kind": "polymarket_primary_odds",
        "platform_id": "polymarket",
        "snapshot_id": "pm-20261214T080000Z-test0001",
        "trade_date": "2026-12-14",
        "collected_at": collected_at,
        "status": "ok",
        "api_base_url": "https://gamma-api.polymarket.com",
        "query_stats": {"queries_total": 3, "queries_succeeded": 3},
        "errors": [],
        "events": [
            {
                "_topic_group": "precious_metals",
                "_event_url": "https://polymarket.com/event/what-price-will-xauusd-hit-in-december-2026",
                "id": "ev-gold",
                "slug": "what-price-will-xauusd-hit-in-december-2026",
                "title": "What will Gold (XAUUSD) hit in December 2026?",
                "description": "Resolves YES if XAUUSD spot hits target before Dec 31, 2026 11:59 PM ET.",
                "endDate": "2027-01-01T04:59:59Z",
                "negRisk": False,
                "active": True,
                "closed": False,
                "markets": [
                    {
                        "id": "m-gold-up-3900",
                        "groupItemTitle": "↑ $3,900",
                        "question": "Will Gold (XAUUSD) hit $3,900 in December 2026?",
                        "outcomePrices": '["0.355", "0.645"]',
                        "oneDayPriceChange": -0.14,
                        "oneWeekPriceChange": -0.37,
                        "bestBid": 0.35,
                        "bestAsk": 0.36,
                        "volume24hr": 1500.0,
                        "liquidityNum": 4200.0,
                        "endDate": "2027-01-01T04:59:59Z",
                        "active": True,
                        "closed": False,
                    },
                    {
                        "id": "m-gold-dn-3500",
                        "groupItemTitle": "↓ $3,500",
                        "question": "Will Gold (XAUUSD) dip to $3,500 in December 2026?",
                        "outcomePrices": '["0.285", "0.715"]',
                        "oneDayPriceChange": 0.035,
                        "oneWeekPriceChange": 0.05,
                        "bestBid": 0.27,
                        "bestAsk": 0.30,
                        "volume24hr": 900.0,
                        "liquidityNum": 3100.0,
                        "endDate": "2027-01-01T04:59:59Z",
                        "active": True,
                        "closed": False,
                    },
                    {
                        "id": "m-gold-thin",
                        "groupItemTitle": "↑ $4,800",
                        "question": "Will Gold (XAUUSD) hit $4,800 in December 2026?",
                        "outcomePrices": '["0.02", "0.98"]',
                        "oneDayPriceChange": -0.01,
                        "bestBid": 0.01,
                        "bestAsk": 0.40,
                        "volume24hr": 5.0,
                        "liquidityNum": 50.0,
                        "endDate": "2027-01-01T04:59:59Z",
                        "active": True,
                        "closed": False,
                    },
                ],
            },
            {
                "_topic_group": "oil",
                "_event_url": "https://polymarket.com/event/what-price-will-wti-hit-in-december-2026",
                "id": "ev-oil",
                "slug": "what-price-will-wti-hit-in-december-2026",
                "title": "What will WTI Crude Oil (WTI) hit in December 2026?",
                "description": "Resolves YES if WTI front-month futures touch target.",
                "endDate": "2027-01-01T04:59:59Z",
                "negRisk": False,
                "active": True,
                "closed": False,
                "markets": [
                    {
                        "id": "m-wti-90",
                        "groupItemTitle": "↑ $90",
                        "question": "Will WTI hit $90 in December 2026?",
                        "outcomePrices": '["0.115", "0.885"]',
                        "oneDayPriceChange": -0.29,
                        "bestBid": 0.10,
                        "bestAsk": 0.13,
                        "volume24hr": 2100.0,
                        "liquidityNum": 3500.0,
                        "endDate": "2027-01-01T04:59:59Z",
                        "active": True,
                        "closed": False,
                    },
                ],
            },
            {
                "_topic_group": "policy_fed",
                "_event_url": "https://polymarket.com/event/fed-decision-in-january-20260729233815502",
                "id": "ev-fed",
                "slug": "fed-decision-in-january-20260729233815502",
                "title": "Fed Decision in January?",
                "description": "FOMC decision on Jan 27, 2027.",
                "endDate": "2027-01-28T04:59:00Z",
                "negRisk": True,
                "active": True,
                "closed": False,
                "markets": [
                    {
                        "id": "m-fed-hike25",
                        "groupItemTitle": "25 bps increase",
                        "question": "Will Fed increase interest rates by 25 bps in January?",
                        "outcomePrices": '["0.775", "0.225"]',
                        "oneDayPriceChange": 0.03,
                        "oneWeekPriceChange": 0.23,
                        "bestBid": 0.77,
                        "bestAsk": 0.78,
                        "volume24hr": 151313.0,
                        "liquidityNum": 689622.0,
                        "endDate": "2027-01-28T04:59:00Z",
                        "active": True,
                        "closed": False,
                    },
                    {
                        "id": "m-fed-hold",
                        "groupItemTitle": "No change",
                        "question": "Will Fed leave interest rates unchanged in January?",
                        "outcomePrices": '["0.215", "0.785"]',
                        "oneDayPriceChange": -0.02,
                        "oneWeekPriceChange": -0.20,
                        "bestBid": 0.21,
                        "bestAsk": 0.22,
                        "volume24hr": 146521.0,
                        "liquidityNum": 750236.0,
                        "endDate": "2027-01-28T04:59:00Z",
                        "active": True,
                        "closed": False,
                    },
                ],
            },
        ],
    }


def test_collector_filters_intraday_and_non_us_noise() -> None:
    assert not _event_matches_group(
        "precious_metals",
        {
            "title": "Gold Up or Down - December 14, 5:15AM-5:30AM ET",
            "slug": "xau-updown-15m-1797243300",
            "active": True,
            "closed": False,
            "markets": [{"active": True, "closed": False}],
        },
    )
    assert not _event_matches_group(
        "precious_metals",
        {
            "title": "Who will win the Olympic Gold Medal?",
            "slug": "olympic-gold-medal",
            "active": True,
            "closed": False,
            "markets": [{"active": True, "closed": False}],
        },
    )
    assert not _event_matches_group(
        "macro_economy",
        {
            "title": "November Unemployment Rate - Mexico",
            "slug": "november-unemployment-rate-mexico",
            "active": True,
            "closed": False,
            "markets": [{"active": True, "closed": False}],
        },
    )
    assert _event_matches_group(
        "policy_fed",
        {
            "title": "Fed Decision in January?",
            "slug": "fed-decision-in-january-20260729233815502",
            "active": True,
            "closed": False,
            "markets": [{"active": True, "closed": False}],
        },
    )


def test_build_polymarket_snapshot_and_thematic_analysis() -> None:
    payload = _sample_raw_payload()
    raw_bytes = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    refs = [
        TraditionalMarketReference(
            key="XAUUSD",
            label="现货黄金 XAUUSD",
            asset="XAUUSD",
            value=3812.5,
            unit="USD/oz",
            change_text="日变动 -0.35%",
            observed_at="2026-12-14T07:00:00+00:00",
            source="twelvedata",
            status="available",
        ),
        TraditionalMarketReference(
            key="FEDWATCH",
            label="CME FedWatch (2027-01-27)",
            asset="FEDWATCH",
            value="加息 80.4% / 维持 19.6%",
            observed_at="2026-12-14T07:30:00+00:00",
            source="cme_fedwatch",
            status="available",
        ),
    ]
    snapshot = build_polymarket_odds_snapshot(
        payload,
        raw_bytes=raw_bytes,
        raw_path="storage/raw/market_odds/polymarket/2026-12-14/pm-test.json",
        generated_at="2026-12-14T08:01:00+00:00",
        traditional_references=refs,
    )

    assert snapshot.extraction_status == "accepted"
    assert snapshot.event_count == 3
    by_id = {item.item_id: item for item in snapshot.items}
    assert by_id["pm:m-gold-up-3900"].horizon_end == "2026-12-31"
    assert by_id["pm:m-gold-up-3900"].change_24h == -14.0
    assert by_id["pm:m-gold-up-3900"].extraction_status == "accepted"
    assert by_id["pm:m-fed-hike25"].horizon_end == "2027-01-27"
    assert by_id["pm:m-fed-hike25"].predicate == "hike_25bp"
    assert by_id["pm:m-gold-thin"].extraction_status == "needs_review"
    assert "low_liquidity" in by_id["pm:m-gold-thin"].validation_flags
    assert "wide_bid_ask_spread" in by_id["pm:m-gold-thin"].validation_flags

    analysis = build_market_odds_thematic_analysis(snapshot, generated_at="2026-12-14T08:01:00+00:00")
    assert analysis["quality_audit"]["status"] == "accepted"
    assert "原油极端高价预期退潮" in analysis["headline"]
    assert len(analysis["domain_cards"]) == 3
    assert "现货黄金 XAUUSD" in analysis["gold_analysis"]


def test_worker_refresh_idempotency_api_and_research_cutoff(tmp_path: Path) -> None:
    payload = _sample_raw_payload("2026-12-14T08:00:00+00:00")
    raw_bytes = (json.dumps(payload, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    raw_sha = hashlib.sha256(raw_bytes).hexdigest()

    def fake_collector(*, storage_root: Path, now: datetime, persist_raw: bool = True) -> PolymarketCollectionResult:
        raw_path = storage_root / "raw" / "market_odds" / "polymarket" / "2026-12-14" / f"{payload['snapshot_id']}.json"
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path.write_bytes(raw_bytes)
        return PolymarketCollectionResult(
            snapshot_id=payload["snapshot_id"],
            trade_date="2026-12-14",
            collected_at=payload["collected_at"],
            status="ok",
            events=payload["events"],
            raw_payload=payload,
            raw_bytes=raw_bytes,
            raw_sha256=raw_sha,
            raw_path=raw_path.as_posix(),
        )

    now = datetime(2026, 12, 14, 8, 5, tzinfo=UTC)
    dry = refresh_polymarket_market_odds(None, storage_root=tmp_path, now=now, collector=fake_collector, dry_run=True)
    assert dry["status"] == "dry_run"
    assert dry["due"] is True
    assert dry["written"] == []

    first = refresh_polymarket_market_odds(None, storage_root=tmp_path, now=now, collector=fake_collector)
    assert first["status"] == "ok"
    assert first["accepted_item_count"] == 5
    assert first["headline"]

    second = refresh_polymarket_market_odds(
        None,
        storage_root=tmp_path,
        now=datetime(2026, 12, 14, 8, 30, tzinfo=UTC),
        collector=fake_collector,
    )
    assert second["status"] == "skipped"
    assert second["reason"] == "poll_interval_not_due"

    # API read layer returns primary Polymarket snapshot cleanly
    view = load_latest_report_market_odds_view(storage_root=tmp_path)
    assert view is not None
    assert view.source_kind == "polymarket_primary_odds"
    assert view.extraction_status == "accepted"
    assert view.headline == first["headline"]
    assert len(view.domain_cards) == 3
    assert view.analysis_context.source == "accepted_agent_analysis"
    assert view.analysis_context.quality_status == "accepted"
    assert view.quality_summary["analysis_eligible_items"] >= 5

    history = list_report_market_odds_history(storage_root=tmp_path)
    assert history.count == 1
    assert history.items[0].source_kind == "polymarket_primary_odds"

    exact = load_report_market_odds_view(
        storage_root=tmp_path,
        trade_date="2026-12-14",
        article_id=payload["snapshot_id"],
    )
    assert exact is not None
    assert exact.article_id == payload["snapshot_id"]

    # Point-in-time cutoff check for gold research context
    too_early = load_market_odds_research_context(
        storage_root=tmp_path,
        cutoff=datetime(2026, 12, 14, 7, 0, tzinfo=UTC),
    )
    assert too_early["status"] == "unavailable"

    valid_ctx = load_market_odds_research_context(
        storage_root=tmp_path,
        cutoff=datetime(2026, 12, 14, 9, 0, tzinfo=UTC),
    )
    assert valid_ctx["status"] == "available"
    assert valid_ctx["headline"] == first["headline"]

    # MarketOdds agent consumes supplemental external_polymarket without exceeding 0.65 cap
    agent_out = analyze_market_odds(
        {
            "snapshot_id": "snap-1",
            "market_odds": {
                "status": "partial",
                "aggregate_signal": "neutral",
                "events": [],
                "external_polymarket": valid_ctx,
            },
        },
        created_at=now,
    )
    assert agent_out.confidence <= 0.65
    assert any("Polymarket" in line for line in agent_out.key_findings)
