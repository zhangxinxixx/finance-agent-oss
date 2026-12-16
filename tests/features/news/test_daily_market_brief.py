from __future__ import annotations

from pathlib import Path

import pytest

from apps.collectors.news.base import RawNewsItem
from apps.features.news.daily_market_brief import archive_daily_market_brief, build_daily_market_brief
from apps.features.news.event_candidates import build_event_candidates
from apps.features.news.impact_classifier import build_impact_assessments
from apps.features.news.source_attribution import republication_count, verification_profile


def _item(
    *,
    source_key: str,
    source_type: str,
    title: str,
    event_type: str,
    published_at: str,
    verification_status: str = "single_source",
) -> RawNewsItem:
    host = f"{source_key.replace('_', '-')}.example.com"
    return RawNewsItem(
        source_key=source_key,
        source_name=source_key,
        source_type=source_type,
        feed_key="fixture",
        title=title,
        url=f"https://{host}/{event_type}",
        domain=host,
        published_at=published_at,
        fetched_at="2026-06-10T01:00:00+00:00",
        summary=title,
        source_country="US",
        source_language="en",
        event_type=event_type,
        verification_status=verification_status,
        duplicate_key=f"news:{source_key}:{event_type}:{published_at}",
    )


def _market_reaction(event_id: str) -> dict[str, object]:
    return {
        "event_id": event_id,
        "status": "available",
        "baseline_time": "2026-06-10T08:14:00+00:00",
        "market_snapshot": {
            "event_time": "2026-06-10T08:15:00+00:00",
            "requested_assets": ["XAUUSD", "DXY", "US10Y", "WTI", "USDJPY"],
            "observed_assets": ["DXY", "WTI"],
            "missing_assets": ["XAUUSD", "US10Y", "USDJPY"],
            "primary_window": "30m",
            "assets": [],
        },
        "pricing_status": "partially_priced",
        "confirmation_summary": {"confirmed_count": 2, "contradicted_count": 0, "observed_count": 3},
        "warnings": [],
        "windows": {
            "30m": {
                "WTI": {
                    "pct_change": 0.88,
                    "change_bp": None,
                    "direction": "up",
                    "threshold_hit": True,
                    "expected_direction": "up",
                },
                "DXY": {
                    "pct_change": 0.14,
                    "change_bp": None,
                    "direction": "up",
                    "threshold_hit": True,
                    "expected_direction": "up",
                },
            }
        },
    }


@pytest.mark.parametrize(
    ("members", "verification", "origin_count", "primary_count", "reprint_count"),
    [
        (["reprint"], "unverified", 1, None, 1),
        (["reprint", "other_reprint"], "unverified", 1, None, 2),
        (["reprint", "other_origin_reprint"], "unverified", 2, None, 2),
        (["wire", "reprint"], "single_source", 1, 1, 1),
        (["wire", "reprint", "independent"], "multi_source", 2, 2, 1),
        (["linked_discovery"], "unverified", 1, None, None),
        (["linked_discovery", "wire"], "single_source", 1, 1, None),
    ],
)
def test_daily_brief_freezes_original_publisher_across_redistribution(
    members, verification, origin_count, primary_count, reprint_count
):
    stamp = "2026-06-10T08:15:00+00:00"
    source = _item(
        source_key="reuters_public_news", source_type="wire", title="Hormuz traffic slows",
        event_type="hormuz_risk", published_at=stamp,
    ).to_dict()
    original_url = "https://www.reuters.com/world/hormuz"
    source.update(url=original_url, domain="reuters.com")
    reprint = _item(
        source_key="google_news_rss", source_type="aggregator", title="Update on Hormuz tanker traffic",
        event_type="hormuz_risk", published_at=stamp,
    ).to_dict()
    reprint.update(url="https://outlet.example/syndicated", domain="outlet.example",
                   raw_payload={"original_url": original_url, "is_republication": True})
    other_reprint = {**reprint, "url": "https://other-outlet.example/syndicated", "duplicate_key": "reprint:2"}
    linked_discovery = {
        **reprint,
        "url": "https://news.google.com/rss/articles/1",
        "raw_payload": {"original_url": original_url, "publisher_url": "https://www.reuters.com/"},
    }
    independent = _item(
        source_key="independent_wire", source_type="wire", title="Other correspondent reports tanker delays",
        event_type="hormuz_risk", published_at=stamp,
    ).to_dict()
    independent.update(url="https://independent.example/hormuz", domain="independent.example")
    other_origin_reprint = {
        **other_reprint,
        "raw_payload": {"original_url": independent["url"], "is_republication": True},
    }
    records = {
        "wire": source, "reprint": reprint, "other_reprint": other_reprint,
        "other_origin_reprint": other_origin_reprint, "independent": independent,
        "linked_discovery": linked_discovery,
    }
    bundle = build_event_candidates([records[key] for key in members], as_of=stamp)
    brief = build_daily_market_brief(event_bundle=bundle, impact_assessments=[], market_reactions=[], as_of=stamp)
    event, = brief.candidate_events
    assert bundle.event_candidates[0].data_quality["independent_source_count"] == primary_count
    assert event["verification_status"] == verification
    assert event["independent_origin_count"] == origin_count
    refs = event["source_refs"]
    assert len(refs) == len(members)
    assert republication_count(refs) == reprint_count
    assert verification_profile(refs)["status"] == verification
    assert bool(bundle.top_market_events) == (verification == "multi_source")
    expected_links = [records[key]["raw_payload"]["original_url"] for key in members
                      if records[key]["source_key"] == "google_news_rss"]
    assert sorted(ref["original_url"] for ref in refs if ref["source"] == "google_news_rss") == sorted(expected_links)


def test_daily_brief_keeps_unresolved_discovery_references_without_source_votes():
    stamp = "2026-06-10T08:15:00+00:00"
    lead = _item(source_key="reuters_public_news", source_type="wire_public_candidate", title="Hormuz traffic slows",
                 event_type="hormuz_risk", published_at=stamp).to_dict()
    records = [
        {**lead, "url": f"https://news.google.com/rss/articles/{index}", "duplicate_key": f"lead:{index}",
         "domain": "reuters.com", "raw_payload": {"publisher_url": "https://www.reuters.com/"}}
        for index in range(27)
    ]
    bundle = build_event_candidates(records, as_of=stamp)
    brief = build_daily_market_brief(event_bundle=bundle, impact_assessments=[], market_reactions=[], as_of=stamp)
    event, = brief.candidate_events
    assert event["verification_status"] == "unverified"
    assert event["independent_origin_count"] is None
    assert len(event["source_refs"]) == 27
    assert republication_count(event["source_refs"]) is None
    assert bundle.top_market_events == []


def test_daily_market_brief_separates_confirmed_calendar_from_candidate_risks() -> None:
    bundle = build_event_candidates(
        [
            _item(
                source_key="bls_calendar",
                source_type="official",
                title="Consumer Price Index",
                event_type="inflation_release",
                published_at="2026-06-11T12:30:00+00:00",
                verification_status="official_confirmed",
            ),
            _item(
                source_key="gdelt_news",
                source_type="aggregator",
                title="Iran warns over Strait of Hormuz shipping",
                event_type="hormuz_risk",
                published_at="2026-06-10T08:15:00+00:00",
            ),
            _item(
                source_key="reuters_public_news",
                source_type="wire_public_candidate",
                title="Iran warns over Strait of Hormuz shipping",
                event_type="middle_east_escalation",
                published_at="2026-06-10T08:15:00+00:00",
            ),
            _item(
                source_key="jin10_report_events",
                source_type="supplemental",
                title="Jin10 report says gold ETF money is waiting for catalysts",
                event_type="gold_fund_flow",
                published_at="2026-06-10T00:00:00+00:00",
            ),
        ],
        as_of="2026-06-10T10:00:00+00:00",
    )
    assessments = build_impact_assessments(bundle.event_candidates, as_of="2026-06-10T10:00:00+00:00")
    hormuz_event = next(event for event in bundle.event_candidates if event.event_type == "hormuz_risk")

    brief = build_daily_market_brief(
        event_bundle=bundle,
        impact_assessments=assessments,
        market_reactions=[_market_reaction(hormuz_event.event_id)],
        as_of="2026-06-10T10:00:00+00:00",
    )
    data = brief.to_dict()

    assert data["next_7d_calendar"][0]["event_name"] == "Consumer Price Index"
    assert data["next_7d_calendar"][0]["expected_impact_path"] == "scheduled_macro_release_to_rates"
    assert data["confirmed_events"][0]["verification_status"] == "official_confirmed"
    assert data["confirmed_events"][0]["source_status"] == "official_confirmed"

    assert any(event["event_type"] == "hormuz_risk" for event in data["candidate_events"])
    assert any(risk["event_id"] == hormuz_event.event_id for risk in data["unconfirmed_risks"])
    assert all(event["verification_status"] != "official_confirmed" for event in data["candidate_events"])
    assert any(event["source_status"] == "multi_source_unofficial" for event in data["candidate_events"] if event["event_type"] == "hormuz_risk")
    assert any(event["source_status"] == "needs_verification" for event in data["candidate_events"] if event["event_type"] == "gold_fund_flow")

    watchlist_ids = {item["event_id"] for item in data["report_inputs"]["watchlist"]}
    jin10_event = next(event for event in bundle.event_candidates if event.event_type == "gold_fund_flow")
    assert jin10_event.event_id in watchlist_ids
    assert jin10_event.event_id not in {event["event_id"] for event in data["confirmed_events"]}

    assert data["asset_reactions"][0]["asset"] == "WTI"
    assert data["asset_reactions"][0]["pricing_status"] == "partially_priced"
    hormuz_brief = next(item for item in data["candidate_events"] if item["event_id"] == hormuz_event.event_id)
    assert hormuz_brief["market_validation"]["market_snapshot"]["requested_assets"] == [
        "XAUUSD",
        "DXY",
        "US10Y",
        "WTI",
        "USDJPY",
    ]
    assert any(item["event_id"] == hormuz_event.event_id for item in data["report_inputs"]["news_highlights"])
    assert data["data_quality"]["event_candidate_count"] == len(bundle.event_candidates)


def test_daily_market_brief_report_inputs_do_not_repeat_same_events() -> None:
    bundle = build_event_candidates(
        [
            _item(
                source_key="reuters_public_news",
                source_type="wire_public_candidate",
                title="Iran says Strait of Hormuz shipping risk remains elevated",
                event_type="hormuz_risk",
                published_at="2026-06-10T08:15:00+00:00",
            ),
            _item(
                source_key="google_news_rss",
                source_type="aggregator",
                title="Oil markets watch Hormuz disruption risk",
                event_type="middle_east_escalation",
                published_at="2026-06-10T09:15:00+00:00",
            ),
            _item(
                source_key="jin10_report_events",
                source_type="supplemental",
                title="Jin10 report says gold ETF money is waiting for catalysts",
                event_type="gold_fund_flow",
                published_at="2026-06-10T00:00:00+00:00",
            ),
        ],
        as_of="2026-06-10T10:00:00+00:00",
    )
    brief = build_daily_market_brief(
        event_bundle=bundle,
        impact_assessments=build_impact_assessments(bundle.event_candidates, as_of="2026-06-10T10:00:00+00:00"),
        market_reactions=[],
        as_of="2026-06-10T10:00:00+00:00",
    )

    inputs = brief.to_dict()["report_inputs"]
    highlighted_ids = {item["event_id"] for item in inputs["news_highlights"]}
    watchlist_ids = {item["event_id"] for item in inputs["watchlist"]}
    risk_points = inputs["risk_points"]

    assert highlighted_ids
    assert highlighted_ids.isdisjoint(watchlist_ids)
    assert len(risk_points) == len(set(risk_points))


def test_daily_market_brief_merges_positioning_and_technical_level_report_inputs() -> None:
    bundle = build_event_candidates([], as_of="2026-06-10T10:00:00+00:00")

    brief = build_daily_market_brief(
        event_bundle=bundle,
        impact_assessments=[],
        market_reactions=[],
        as_of="2026-06-10T10:00:00+00:00",
        report_input_artifacts=[
            {
                "source_key": "jin10_positioning",
                "items": [
                    {
                        "asset": "XAUUSD",
                        "direction": "bullish",
                        "strike_or_level": "3350",
                        "position_change": "increase",
                        "verification_status": "single_source",
                        "provider_role": "supplemental_source",
                        "source_refs": [{"source_ref": "jin10:274:223700"}],
                    }
                ],
                "source_refs": [{"source_ref": "jin10_positioning:2026-06-10/223700"}],
            },
            {
                "source_key": "jin10_technical_levels",
                "items": [
                    {
                        "symbol": "XAUUSD",
                        "level_type": "VAH",
                        "price": 3378.5,
                        "verification_status": "single_source",
                        "provider_role": "supplemental_source",
                        "source_refs": [{"source_ref": "jin10:301:223701"}],
                    }
                ],
                "source_refs": [{"source_ref": "jin10_technical_levels:2026-06-10/223701"}],
            },
        ],
    )

    data = brief.to_dict()

    assert data["report_inputs"]["positioning"][0]["asset"] == "XAUUSD"
    assert data["report_inputs"]["positioning"][0]["provider_role"] == "supplemental_source"
    assert data["report_inputs"]["technical_levels"][0]["level_type"] == "VAH"
    assert data["report_inputs"]["technical_levels"][0]["verification_status"] == "single_source"
    assert data["data_quality"]["positioning_input_count"] == 1
    assert data["data_quality"]["technical_level_input_count"] == 1
    assert {"jin10_positioning:2026-06-10/223700", "jin10_technical_levels:2026-06-10/223701"} <= {
        ref["source_ref"] for ref in data["source_refs"]
    }


def test_daily_market_brief_routes_external_odds_by_contract_not_source_key_name() -> None:
    bundle = build_event_candidates([], as_of="2026-07-03T14:00:00+08:00")
    brief = build_daily_market_brief(
        event_bundle=bundle,
        impact_assessments=[],
        market_reactions=[],
        as_of="2026-07-03T14:00:00+08:00",
        report_input_artifacts=[{
            "source_key": "opaque_artifact_key",
            "source_kind": "jin10_external_market_odds",
            "article_id": "223555",
            "published_at": "2026-07-03T14:00:00+08:00",
            "source_verification_status": "single_source",
            "extraction_status": "accepted",
            "items": [{"item_id": "odds-1", "asset": "XAUUSD", "probability": 0.94}],
            "source_refs": [{"source_ref": "jin10:223555"}],
        }],
    )
    observation = brief.to_dict()["report_inputs"]["market_observations"][0]
    assert observation["observation_type"] == "external_market_odds"
    assert observation["source_kind"] == "jin10_external_market_odds"
    assert observation["influence_policy"]["can_change_macro_regime"] is False
    assert observation["influence_policy"]["can_set_strategy_direction"] is False
    assert observation["influence_policy"]["can_block_readiness"] is False


def test_daily_market_brief_merges_market_observation_report_inputs() -> None:
    bundle = build_event_candidates([], as_of="2026-06-10T10:00:00+00:00")

    brief = build_daily_market_brief(
        event_bundle=bundle,
        impact_assessments=[],
        market_reactions=[],
        as_of="2026-06-10T10:00:00+00:00",
        report_input_artifacts=[
            {
                "source_key": "jin10_market_observation",
                "items": [
                    {
                        "topic": "market_odds",
                        "summary": "市场赔率表显示降息概率上行，风险偏好边际改善。",
                        "verification_status": "single_source",
                        "provider_role": "supplemental_source",
                        "source_refs": [{"source_ref": "jin10:458:224000"}],
                    }
                ],
                "source_refs": [{"source_ref": "jin10_market_observation:2026-06-10/224000"}],
            }
        ],
    )

    data = brief.to_dict()

    assert data["report_inputs"]["market_observations"][0]["topic"] == "market_odds"
    assert data["report_inputs"]["market_observations"][0]["provider_role"] == "supplemental_source"
    assert data["data_quality"]["market_observation_input_count"] == 1
    assert {"jin10_market_observation:2026-06-10/224000", "jin10:458:224000"} <= {
        ref["source_ref"] for ref in data["source_refs"]
    }


def test_archive_daily_market_brief_writes_feature_artifact(tmp_path: Path) -> None:
    bundle = build_event_candidates(
        [
            _item(
                source_key="bls_calendar",
                source_type="official",
                title="Consumer Price Index",
                event_type="inflation_release",
                published_at="2026-06-11T12:30:00+00:00",
                verification_status="official_confirmed",
            )
        ],
        as_of="2026-06-10T01:00:00+00:00",
    )
    brief = build_daily_market_brief(
        event_bundle=bundle,
        impact_assessments=build_impact_assessments(bundle.event_candidates, as_of="2026-06-10T01:00:00+00:00"),
        market_reactions=[],
        as_of="2026-06-10T01:00:00+00:00",
    )

    artifact_path = archive_daily_market_brief(
        storage_root=tmp_path,
        retrieved_date="2026-06-10",
        run_id="run-001",
        brief=brief,
    )

    assert artifact_path == "features/news/2026-06-10/run-001/daily_market_brief.json"
    assert (tmp_path / artifact_path).exists()
    assert '"daily_market_brief"' in (tmp_path / artifact_path).read_text(encoding="utf-8")
