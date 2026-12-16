"""P1-08: Event Flow Read Model 测试。"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from apps.api.main import app
from apps.api.services.event_flow_service import build_event_flow_briefs
from apps.api.services.event_flow_service import build_event_flow_event_detail
from apps.api.services.event_flow_service import build_event_flow_events
from apps.api.services.event_flow_service import build_event_flow_impact
from apps.api.services.event_flow_service import build_event_flow_market_reaction
from apps.api.services.event_flow_service import build_event_flow_overview
from apps.api.services.event_flow_service import build_event_flow_report_inputs
from apps.api.services.event_flow_service import _normalize_flashes
from apps.api.services.event_flow_service import _build_event_flow_relations
from tests.fixtures.news.replay import materialize_news_replay

client = TestClient(app)


@pytest.fixture(autouse=True)
def _isolated_event_flow_project_root(tmp_path, monkeypatch):
    monkeypatch.setattr("apps.api.services.event_flow_service._PROJECT_ROOT", tmp_path)
    return tmp_path


def test_build_overview_returns_required_keys():
    result = build_event_flow_overview()
    required = {
        "status",
        "source",
        "updated_at",
        "events",
        "flash_count",
        "calendar_count",
        "event_impact_summary",
        "brief_summary",
        "daily_analysis_triggers",
        "daily_analysis_followups",
        "article_briefs",
        "source_refs",
        "warnings",
    }
    assert required.issubset(result.keys()), f"Missing keys: {required - set(result.keys())}"


def test_build_overview_includes_agent_event_impact(monkeypatch):
    monkeypatch.setattr(
        "apps.api.services.event_flow_service.build_event_impact_agent_summary",
        lambda: {
            "agent_name": "event_impact",
            "summary": "事件冲击偏谨慎。",
            "events": [{"id": "event-1", "title": "CPI"}],
        },
    )

    result = build_event_flow_overview()

    assert result["event_impact_summary"]["summary"] == "事件冲击偏谨慎。"
    assert result["event_impact_summary"]["events"][0]["id"] == "event-1"


def test_build_overview_status_is_valid():
    result = build_event_flow_overview()
    assert result["status"] in ("available", "partial", "unavailable")


def test_build_overview_events_is_list():
    result = build_event_flow_overview()
    assert isinstance(result["events"], list)


def test_build_overview_consumes_latest_daily_market_brief(tmp_path, monkeypatch):
    replay = materialize_news_replay(
        tmp_path,
        scenario="manual_news_p011_live",
        include_features=True,
        include_collectors=False,
        include_outputs=False,
    )

    result = build_event_flow_overview()
    artifact_path = replay["brief_path"].relative_to(tmp_path).as_posix()
    primary_event = next(
        event for event in result["events"] if event["id"] == result["brief_summary"]["market_mainline"]["primary_event_id"]
    )

    assert result["status"] == "partial"
    assert result["source"] == "daily_market_brief"
    # The old fixture stores only the feed key and a reference ID, no article.
    assert primary_event["recorded_verification_status"] == "official_confirmed"
    assert primary_event["kind"] == "candidate_event"
    assert primary_event["verification_status"] == "unverified"
    assert primary_event["independent_source_count"] is None
    assert primary_event["event_type"] == "fomc_statement"
    assert primary_event["pricing"] == "partially_priced"
    assert primary_event["id"] == result["brief_summary"]["market_mainline"]["primary_event_id"]
    assert result["source_refs"][0]["source_ref"] == f"daily_market_brief:{replay['feature_date']}/{replay['feature_run_id']}"
    assert result["brief_summary"]["artifact_ref"]["path"] == artifact_path
    assert result["brief_summary"]["market_mainline"]["summary"].startswith("Kevin Warsh takes oath of office")
    assert result["brief_summary"]["counts"]["confirmed_event_count"] == 0
    assert result["brief_summary"]["counts"]["candidate_event_count"] >= 1
    assert result["brief_summary"]["data_quality"]["event_candidate_count"] >= 1


def test_build_overview_dedupes_same_mainline_events_at_source(tmp_path):
    brief_path = tmp_path / "storage" / "features" / "news" / "2026-06-21" / "run-news" / "daily_market_brief.json"
    brief_path.parent.mkdir(parents=True, exist_ok=True)
    brief_path.write_text(
        json.dumps(
            {
                "daily_market_brief": {
                    "as_of": "2026-06-21T12:00:00+00:00",
                    "market_mainline": {
                        "primary_event_id": "confirmed:hormuz",
                        "headline": "Hormuz risk is still repricing oil and gold.",
                    },
                    "candidate_events": [
                        {
                            "event_id": "candidate:hormuz",
                            "event_time": "2026-06-21T09:00:00+00:00",
                            "what_happened": "Iran says Hormuz reopening still depends on ceasefire implementation.",
                            "event_type": "hormuz_risk",
                            "risk_level": "medium",
                            "affected_assets": ["XAUUSD", "WTI"],
                            "source_refs": [{"source_ref": "jin10:flash:candidate", "label": "Jin10 candidate"}],
                        }
                    ],
                    "confirmed_events": [
                        {
                            "event_id": "confirmed:hormuz",
                            "event_time": "2026-06-21T10:00:00+00:00",
                            "what_happened": "Hormuz risk remains unresolved after ceasefire headlines.",
                            "event_type": "hormuz_risk",
                            "risk_level": "high",
                            "affected_assets": ["XAUUSD", "WTI"],
                            "verification_status": "official_confirmed",
                            "source_refs": [{"source_ref": "official:hormuz:confirmed", "label": "Authority statement",
                                             "source_type": "official", "url": "https://authority.example/statement"}],
                        }
                    ],
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    result = build_event_flow_overview()

    assert len(result["events"]) == 1
    event = result["events"][0]
    assert event["id"] == "confirmed:hormuz"
    assert event["kind"] == "confirmed_event"
    assert event["risk_level"] == "high"
    assert event["duplicate_count"] == 2
    assert event["related_event_ids"] == ["confirmed:hormuz", "candidate:hormuz"]
    assert {ref["source_ref"] for ref in event["source_refs"]} == {"official:hormuz:confirmed"}
    assert result["brief_summary"]["counts"]["confirmed_event_count"] == 1
    assert result["brief_summary"]["market_mainline"]["primary_event_id"] == "confirmed:hormuz"


def test_build_overview_never_calls_translation_model_on_read(tmp_path, monkeypatch):
    brief_path = tmp_path / "storage" / "features" / "news" / "2026-06-12" / "run-news" / "daily_market_brief.json"
    brief_path.parent.mkdir(parents=True, exist_ok=True)
    brief_path.write_text(
        json.dumps(
            {
                "daily_market_brief": {
                    "as_of": "2026-06-12T12:00:00+00:00",
                    "market_mainline": {
                        "headline": "The market is repricing Fed policy after inflation surprises and energy volatility.",
                        "summary": (
                            "The market is repricing Fed policy after inflation surprises and energy volatility. "
                            "Gold is finding support from haven demand, but higher yields are still capping rebounds."
                        ),
                    },
                    "report_inputs": {
                        "news_highlights": [
                            (
                                "The market is repricing Fed policy after inflation surprises and energy volatility. "
                                "Gold is finding support from haven demand, but higher yields are still capping rebounds."
                            )
                        ]
                    },
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("EVENT_FLOW_TRANSLATION_PROVIDER", "mimo")
    monkeypatch.setenv("EVENT_FLOW_TRANSLATION_MODEL", "mimo-v2.5")

    def fake_chat_sync(**kwargs):
        raise AssertionError("event-flow GET must not call a translation model")

    monkeypatch.setattr("apps.llm.gateway.chat_sync", fake_chat_sync)

    overview = build_event_flow_overview()
    report_inputs = build_event_flow_report_inputs()

    assert overview["brief_summary"]["market_mainline"]["summary"].startswith("The market is repricing Fed policy")
    assert overview["brief_summary"]["report_inputs"]["news_highlights"][0].startswith("The market is repricing Fed policy")
    assert report_inputs["actionable_inputs"][0]["summary"].startswith("The market is repricing Fed policy")


def test_repeated_overview_reads_do_not_attempt_configured_translation(tmp_path, monkeypatch):
    brief_path = tmp_path / "storage" / "features" / "news" / "2026-06-12" / "run-news" / "daily_market_brief.json"
    brief_path.parent.mkdir(parents=True, exist_ok=True)
    brief_path.write_text(
        json.dumps(
            {
                "daily_market_brief": {
                    "as_of": "2026-06-12T12:00:00+00:00",
                    "market_mainline": {
                        "summary": (
                            "The market is repricing Fed policy after inflation surprises and energy volatility. "
                            "Gold is finding support from haven demand, but higher yields are still capping rebounds."
                        ),
                    },
                    "report_inputs": {
                        "news_highlights": [
                            (
                                "The market is repricing Fed policy after inflation surprises and energy volatility. "
                                "Gold is finding support from haven demand, but higher yields are still capping rebounds."
                            )
                        ],
                        "watchlist": [
                            (
                                "The market is repricing Fed policy after inflation surprises and energy volatility. "
                                "Gold is finding support from haven demand, but higher yields are still capping rebounds."
                            )
                        ],
                    },
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("EVENT_FLOW_TRANSLATION_PROVIDER", "mimo")
    monkeypatch.setenv("EVENT_FLOW_TRANSLATION_MODEL", "mimo-v2.5")

    calls = {"count": 0}

    def fake_chat_sync(**kwargs):
        calls["count"] += 1
        raise RuntimeError("Error code: 429 - Too many requests")

    monkeypatch.setattr("apps.llm.gateway.chat_sync", fake_chat_sync)

    overview = build_event_flow_overview()
    report_inputs = build_event_flow_report_inputs()

    assert calls["count"] == 0
    assert overview["brief_summary"]["market_mainline"]["summary"].startswith("The market is repricing Fed policy")
    assert report_inputs["actionable_inputs"][0]["summary"].startswith("The market is repricing Fed policy")


def test_build_overview_passes_through_brief_event_market_context(tmp_path):
    brief_path = tmp_path / "storage" / "features" / "news" / "2026-06-12" / "run-news" / "daily_market_brief.json"
    brief_path.parent.mkdir(parents=True, exist_ok=True)
    brief_path.write_text(
        json.dumps(
            {
                "daily_market_brief": {
                    "as_of": "2026-06-12T12:00:00+00:00",
                    "confirmed_events": [
                        {
                            "event_id": "evt:market-context",
                            "event_time": "2026-06-12T11:00:00+00:00",
                            "what_happened": "Fed speaker leaned hawkish.",
                            "pricing_status": "partially_priced",
                            "affected_assets": ["XAUUSD", "DXY"],
                            "impact_path": ["rates", "dollar", "gold"],
                            "gold_impact": "bearish",
                            "silver_impact": "bearish",
                            "dollar_impact": "bullish",
                            "yield_impact": "bullish",
                            "oil_impact": "neutral",
                            "market_validation": {
                                "status": "validated",
                                "market_snapshot": {"XAUUSD": {"move_pct": -0.4}, "DXY": {"move_pct": 0.2}},
                            },
                            "source_refs": [{"source_ref": "jin10:flash:1", "label": "Jin10 flash"}],
                        }
                    ],
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    result = build_event_flow_overview()

    event = result["events"][0]
    assert event["affected_assets"] == ["XAUUSD", "DXY"]
    assert event["impact_path"] == ["rates", "dollar", "gold"]
    assert event["gold_impact"] == "bearish"
    assert event["silver_impact"] == "bearish"
    assert event["dollar_impact"] == "bullish"
    assert event["yield_impact"] == "bullish"
    assert event["oil_impact"] == "neutral"
    assert event["market_validation"]["status"] == "validated"
    assert event["market_snapshot"] == {"XAUUSD": {"move_pct": -0.4}, "DXY": {"move_pct": 0.2}}
    assert event.get("source_refs", []) == []


def test_build_overview_keeps_candidate_events_when_confirmed_events_exceed_limit(tmp_path):
    brief_path = tmp_path / "storage" / "features" / "news" / "2026-06-12" / "run-news" / "daily_market_brief.json"
    brief_path.parent.mkdir(parents=True, exist_ok=True)
    brief_path.write_text(
        json.dumps(
            {
                "daily_market_brief": {
                    "as_of": "2026-06-12T12:00:00+00:00",
                    "confirmed_events": [
                        {
                            "event_id": f"confirmed:{index}",
                            "event_time": f"2026-06-12T10:{index:02d}:00+00:00",
                            "what_happened": f"Confirmed event {index}",
                        }
                        for index in range(55)
                    ],
                    "candidate_events": [
                        {
                            "event_id": "candidate:market-validation",
                            "event_time": "2026-06-12T11:30:00+00:00",
                            "what_happened": "Candidate event with market validation.",
                            "market_validation": {"status": "candidate_validated"},
                        }
                    ],
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    result = build_event_flow_overview()

    assert len(result["events"]) == 50
    assert result["events"][0]["id"] == "candidate:market-validation"
    assert any(event["id"] == "candidate:market-validation" for event in result["events"])


def test_build_overview_includes_latest_daily_analysis_triggers(tmp_path):
    path = tmp_path / "storage" / "features" / "news" / "2026-06-11" / "run-news" / "daily_analysis_triggers.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "as_of": "2026-06-11T12:00:00+00:00",
                "rule_version": "jin10-daily-analysis-trigger-v1",
                "trigger_count": 1,
                "triggers": [
                    {
                        "trigger_id": "trigger:jin10_daily_analysis:test",
                        "trigger_type": "jin10_daily_analysis",
                        "priority": "high",
                        "source_key": "jin10_feishu",
                        "source_title": "黄金日报需跟进",
                        "suggested_actions": ["run_jin10_daily_analysis"],
                    }
                ],
                "data_quality": {"trigger_count": 1},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    result = build_event_flow_overview()

    assert result["status"] == "partial"
    assert result["source"] == "daily_analysis_triggers"
    assert result["daily_analysis_triggers"]["trigger_count"] == 1
    assert result["daily_analysis_triggers"]["priority_counts"] == {"high": 1}
    assert result["daily_analysis_followups"]["queue_count"] == 1
    assert result["daily_analysis_followups"]["followups"][0]["action"] == "run_jin10_daily_analysis"
    assert result["source_refs"][0]["source_ref"] == "daily_analysis_triggers:2026-06-11/run-news"


def test_build_overview_prefers_newer_triggers_over_stale_daily_market_brief(tmp_path):
    brief_path = tmp_path / "storage" / "features" / "news" / "2026-06-11" / "run-old" / "daily_market_brief.json"
    brief_path.parent.mkdir(parents=True, exist_ok=True)
    brief_path.write_text(
        json.dumps(
            {
                "daily_market_brief": {
                    "as_of": "2026-06-11T07:16:00+00:00",
                    "candidate_events": [
                        {
                            "event_id": "old:event",
                            "event_time": "2026-06-11T07:00:00+00:00",
                            "what_happened": "Old brief event",
                        }
                    ],
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    trigger_path = tmp_path / "storage" / "features" / "news" / "2026-06-12" / "run-new" / "daily_analysis_triggers.json"
    trigger_path.parent.mkdir(parents=True, exist_ok=True)
    trigger_path.write_text(
        json.dumps(
            {
                "as_of": "2026-06-12T10:07:33+00:00",
                "rule_version": "jin10-daily-analysis-trigger-v2",
                "trigger_count": 1,
                "triggers": [
                    {
                        "trigger_id": "trigger:hormuz",
                        "source_event_id": "event:hormuz",
                        "source_title": "霍尔木兹风险升温，黄金和油价进入再定价。",
                        "evidence_text": "霍尔木兹风险升温，黄金和油价进入再定价。",
                        "event_type": "hormuz_risk",
                        "priority": "high",
                        "status": "queued",
                        "source_key": "jin10_feishu",
                        "asset_tags": ["XAUUSD", "WTI", "DXY"],
                        "impact_path": "geo_risk_to_oil_to_inflation",
                        "gold_impact": "mixed",
                        "data_quality": {"verification_status": "single_source"},
                        "source_refs": [{"source_ref": "jin10_feishu:test", "label": "Jin10 Feishu"}],
                    }
                ],
                "data_quality": {"trigger_count": 1},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    result = build_event_flow_overview()

    assert result["source"] == "daily_analysis_triggers"
    assert result["updated_at"] == "2026-06-12T10:07:33+00:00"
    assert result["events"][0]["id"] == "trigger:hormuz"
    assert result["events"][0]["kind"] == "daily_analysis_trigger"
    assert result["events"][0]["title"] == "霍尔木兹风险升温，黄金和油价进入再定价。"
    assert result["events"][0]["affected_assets"] == ["XAUUSD", "WTI", "DXY"]
    assert result["events"][0]["verification_status"] == "single_source"
    assert result["source_refs"][0]["source_ref"] == "daily_analysis_triggers:2026-06-12/run-new"


def test_build_overview_ignores_latest_jin10_article_briefs(tmp_path):
    path = tmp_path / "storage" / "features" / "news" / "2026-06-11" / "run-news" / "jin10_article_briefs.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "as_of": "2026-06-11T12:00:00+00:00",
                "rule_version": "jin10-article-briefs-v1",
                "brief_count": 1,
                "briefs": [
                    {
                        "brief_id": "jin10_brief:test",
                        "article_class": "gold_macro_market_reference",
                        "display_bucket": "重点分析",
                        "headline": "能源推升通胀数据，美联储已难兑现宽松。",
                        "asset_tags": ["XAUUSD", "DXY"],
                        "topic_tags": ["gold", "inflation"],
                        "suggested_actions": ["show_in_news_flash", "queue_daily_analysis"],
                    }
                ],
                "data_quality": {"display_bucket_counts": {"重点分析": 1}},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    result = build_event_flow_overview()

    assert result["status"] == "unavailable"
    assert result["source"] == "unavailable"
    assert result["article_briefs"] is None
    assert result["daily_analysis_followups"]["queue_count"] == 1
    assert result["daily_analysis_followups"]["followups"][0]["action"] == "queue_daily_analysis"
    assert result["source_refs"] == []


def test_build_overview_appends_trigger_source_ref_after_brief_refs(tmp_path):
    replay = materialize_news_replay(
        tmp_path,
        scenario="manual_news_p011_live",
        include_features=True,
        include_collectors=False,
        include_outputs=False,
    )
    trigger_path = tmp_path / "storage" / "features" / "news" / replay["feature_date"] / replay["feature_run_id"] / "daily_analysis_triggers.json"
    trigger_path.write_text(
        json.dumps(
            {
                "as_of": f"{replay['feature_date']}T12:00:00+00:00",
                "rule_version": "jin10-daily-analysis-trigger-v1",
                "trigger_count": 1,
                "triggers": [{"trigger_id": "trigger:test", "priority": "high", "source_key": "jin10_feishu"}],
                "data_quality": {"trigger_count": 1},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    result = build_event_flow_overview()

    assert result["source"] == "daily_market_brief"
    assert result["source_refs"][0]["source_ref"] == f"daily_market_brief:{replay['feature_date']}/{replay['feature_run_id']}"
    assert any(
        ref["source_ref"] == f"daily_analysis_triggers:{replay['feature_date']}/{replay['feature_run_id']}"
        for ref in result["source_refs"][1:]
    )


def test_build_overview_source_refs_are_valid():
    result = build_event_flow_overview()
    for ref in result["source_refs"]:
        assert isinstance(ref, dict)
        assert "source_ref" in ref
        assert "label" in ref
        assert "status" in ref


def test_build_event_flow_briefs_read_model(tmp_path):
    path = tmp_path / "storage" / "features" / "news" / "2026-06-12" / "run-news" / "jin10_article_briefs.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "date": "2026-06-12",
                "run_id": "run-news",
                "as_of": "2026-06-12T10:00:00+00:00",
                "status": "available",
                "artifact_path": "storage/features/news/2026-06-12/run-news/jin10_article_briefs.json",
                "brief_count": 1,
                "briefs": [
                    {
                        "brief_id": "brief:gold",
                        "headline": "黄金日报需要跟进",
                        "display_bucket": "重点分析",
                        "article_class": "gold_macro_market_reference",
                        "access_status": "readable",
                        "asset_tags": ["XAUUSD"],
                        "topic_tags": ["gold"],
                        "source_refs": [{"source_ref": "jin10:article:1", "label": "Jin10"}],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    result = build_event_flow_briefs()

    assert result["status"] == "unavailable"
    assert result["source"] == "unavailable"
    assert result["brief_count"] == 0
    assert result["briefs"] == []
    assert result["source_refs"] == []


def test_build_event_flow_events_and_detail_from_overview(tmp_path):
    brief_path = tmp_path / "storage" / "features" / "news" / "2026-06-12" / "run-news" / "daily_market_brief.json"
    brief_path.parent.mkdir(parents=True, exist_ok=True)
    brief_path.write_text(
        json.dumps(
            {
                "daily_market_brief": {
                    "as_of": "2026-06-12T12:00:00+00:00",
                    "confirmed_events": [
                        {
                            "event_id": "evt:detail",
                            "event_time": "2026-06-12T11:00:00+00:00",
                            "what_happened": "Fed speaker leaned hawkish.",
                            "pricing_status": "partially_priced",
                            "affected_assets": ["XAUUSD", "DXY"],
                            "impact_path": ["rates", "dollar", "gold"],
                            "gold_impact": "bearish",
                            "market_validation": {
                                "status": "validated",
                                "market_snapshot": {"XAUUSD": {"move_pct": -0.4}},
                            },
                            "source_refs": [
                                {
                                    "source_ref": "jin10_feishu:oc_jin10:om_1",
                                    "source": "jin10_feishu",
                                    "source_type": "supplemental",
                                    "title": "美联储鹰派表态带动美元和收益率上行",
                                    "url": "https://xnews.jin10.com/details/1",
                                    "domain": "xnews.jin10.com",
                                    "published_at": "2026-06-12T10:58:00+00:00",
                                    "raw_path": "raw/news/jin10_feishu/2026-06-12/messages-page-1.json",
                                    "parsed_path": "parsed/news/jin10_feishu/2026-06-12/messages.json",
                                },
                                {
                                    "source_ref": "reuters_public_news:fed:1",
                                    "source": "reuters_public_news",
                                    "title": "Fed speaker leaned hawkish",
                                    "summary": "官员讲话强化高利率预期，美元和美债收益率同步走强。",
                                    "importance": "high",
                                    "classification_confidence": 0.93,
                                    "url": "https://news.google.com/rss/articles/reuters-fed",
                                    "published_at": "2026-06-12T11:00:00+00:00",
                                },
                            ],
                        }
                    ],
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    events = build_event_flow_events()
    detail = build_event_flow_event_detail("evt:detail")
    impact = build_event_flow_impact("evt:detail")
    market_reaction = build_event_flow_market_reaction("evt:detail")

    assert events["status"] == "partial"
    assert events["event_count"] == 1
    assert events["events"][0]["id"] == "evt:detail"
    assert detail["event"]["id"] == "evt:detail"
    assert detail["source_refs"][0]["source_ref"] == "reuters_public_news:fed:1"
    assert [item["source_label"] for item in detail["event"]["related_news_items"]] == ["路透快讯"]
    assert detail["event"]["related_news_items"][0]["summary"] == "官员讲话强化高利率预期，美元和美债收益率同步走强。"
    assert detail["event"]["related_news_items"][0]["importance"] == "high"
    assert detail["event"]["related_news_items"][0]["confidence"] == 0.93
    assert detail["relations"]["relation_mode"] == "explicit"
    assert [item["evidence_id"] for item in detail["relations"]["evidence"]] == [
        "reuters_public_news:fed:1",
    ]
    assert detail["relations"]["reports"] == []
    assert detail["relations"]["analysis_snapshots"] == []
    assert set(detail["relations"]["missing_relation_kinds"]) == {"reports", "analysis_snapshots"}
    assert impact["impact_path"] == ["rates", "dollar", "gold"]
    assert impact["gold_impact"] == "bearish"
    assert market_reaction["status"] == "validated"
    assert market_reaction["market_snapshot"] == {"XAUUSD": {"move_pct": -0.4}}


def test_event_reads_separate_frozen_origins_topic_references_and_republications(monkeypatch):
    wire = {
        "source_ref": "news:wire:1", "source": "reuters_public_news", "source_type": "wire_public_candidate",
        "url": "https://www.reuters.com/world/report", "publisher": "Reuters",
        "publisher_url": "https://www.reuters.com",
    }
    reprint = {
        "source_ref": "news:reprint:2", "source": "google_news_rss", "source_type": "aggregator",
        "url": "https://newspaper.example/a", "publisher_url": "https://newspaper.example",
        "original_url": "https://www.reuters.com/world/report", "is_republication": True,
    }
    official = {
        "source_ref": "news:official:3", "source_type": "official",
        "url": "https://www.federalreserve.gov/newsevents/pressreleases/example.htm",
    }
    brief = {
        "as_of": "2026-12-11T12:00:00+00:00",
        "market_mainline": {"primary_event_id": "event:primary"},
        "candidate_events": [
            {"event_id": "event:primary", "event_type": "risk", "source_refs": [wire, reprint, wire],
             "verification_status": "single_source", "market_validation": {
                 "confirmation_summary": {"observed_count": 0}, "windows": {},
             }, "market_snapshot": {"observed_assets": [], "assets": []}},
            {"event_id": "event:same-topic", "event_type": "risk", "source_refs": [official]},
            {"event_id": "event:confirmed", "event_type": "policy", "source_refs": [wire, official]},
            {"event_id": "event:unknown", "event_type": "legacy", "source_refs": [{"source_ref": "legacy:1"}]},
        ],
    }
    monkeypatch.setattr("apps.api.services.event_flow_service._load_latest_daily_market_brief", lambda: brief)
    response = client.get("/api/events/flow/overview")
    assert response.status_code == 200
    events = {event["id"]: event for event in response.json()["events"]}
    primary = events["event:primary"]
    assert primary["independent_source_count"] == 1
    assert primary["reference_count"] == 3
    assert primary["republication_count"] == 1
    assert primary["verification_status"] == "single_source"
    assert primary["market_validation"]["status"] == "unavailable"
    reaction = client.get("/api/events/event:primary/market-reaction").json()
    assert reaction["status"] == "unavailable"
    assert reaction["warnings"]
    assert events["event:confirmed"]["independent_source_count"] == 2
    assert events["event:confirmed"]["republication_count"] is None
    assert events["event:unknown"]["independent_source_count"] is None
    assert events["event:unknown"]["reference_count"] == 1
    detail = client.get("/api/events/event:primary").json()["event"]
    assert detail == primary
    items = {item["source_ref"]: item for item in detail["related_news_items"]}
    assert items["news:wire:1"]["publisher"] == "Reuters"
    assert items["news:wire:1"]["original_url"] is None
    assert items["news:reprint:2"]["original_url"] == reprint["original_url"]
    assert items["news:reprint:2"]["source_event_id"] == "event:primary"
    assert items["news:official:3"]["source_event_id"] == "event:same-topic"


def test_discovery_only_archive_is_rechecked_in_every_projection_without_mutation(monkeypatch):
    refs = [
        {
            "source_ref": f"wire:{index}", "source_type": "wire_public_candidate",
            "url": f"https://news.google.com/rss/articles/{index}",
            "publisher_url": "https://www.reuters.com", "discovery_method": "google_news_rss_site_filter",
        }
        for index in range(27)
    ]
    candidate = {
        "event_id": "event:discovery", "event_type": "risk", "what_happened": "未核实的线索",
        "verification_status": "single_source", "source_refs": refs, "independent_origin_count": 1,
        "data_quality": {"verification_status": "single_source"},
    }
    brief = {
        "market_mainline": {"primary_event_id": candidate["event_id"], "verification_status": "single_source"},
        "candidate_events": [candidate], "unconfirmed_risks": [candidate],
        "report_inputs": {"watchlist": [candidate]},
    }
    link = {
        "event_id": candidate["event_id"], "verification_status": "multi_source",
        "verification_chain": {"source_refs": refs, "status": "multi_source", "has_multi_source": True,
                               "independent_source_count": 2, "has_official_source": True},
    }
    frozen = json.dumps([brief, link])
    monkeypatch.setattr("apps.api.services.event_flow_service._load_latest_daily_market_brief", lambda: brief)
    monkeypatch.setattr("apps.api.services.event_flow_service.get_gold_mainlines_latest", lambda **kwargs: {
        "status": "partial", "gold_mainlines": {"event_links": [link]},
    })
    view = client.get("/api/events/flow/overview").json()
    [event] = view["events"]
    assert event["verification_status"] == "unverified"
    assert event["recorded_verification_status"] == "single_source"
    assert event["independent_source_count"] is None
    assert event["reference_count"] == 27 and event["republication_count"] is None
    assert event.get("duplicate_count", 1) == 1
    assert view["brief_summary"]["market_mainline"]["verification_status"] == "unverified"
    assert view["gold_mainlines"]["event_links"][0]["verification_status"] == "unverified"
    chain = event["verification_chain"]
    assert chain["status"] == "unverified" and chain["independent_source_count"] is None
    assert not chain["has_multi_source"] and not chain["has_official_source"]
    inputs = client.get("/api/events/report-inputs").json()
    [item] = inputs["report_inputs"]["watchlist"]
    assert item["independent_origin_count"] is None
    assert item["data_quality"]["verification_status"] == "unverified"
    assert inputs["actionable_inputs"][0]["verification_status"] == "unverified"
    for suffix in ("", "/impact", "/market-reaction"):
        detail = client.get("/api/events/event:discovery" + suffix).json()
        assert detail.get("event", detail)["verification_status"] == "unverified"
    assert json.dumps([brief, link]) == frozen


@pytest.mark.parametrize("discovery", [True, False])
def test_original_named_in_reprint_or_discovery_is_not_a_vote(monkeypatch, discovery):
    ref = {
        "url": "https://news.google.com/rss/articles/a" if discovery else "https://syndicated.example/a",
        "source_type": "wire_public_candidate", "original_url": "https://www.reuters.com/world/report",
        "is_republication": None if discovery else True,
    }
    link = {"event_id": "risk", "verification_status": "official_confirmed", "source_refs": [ref],
            "independent_origin_count": 1}
    brief = {"confirmed_events": [link], "market_mainline": {"primary_event_id": "risk"},
             "report_inputs": {"watchlist": [link]}}
    monkeypatch.setattr("apps.api.services.event_flow_service._load_latest_daily_market_brief", lambda: brief)
    data = build_event_flow_overview()
    [event] = data["events"]
    assert event["independent_source_count"] is None
    assert event["reference_count"] == 1
    assert event["republication_count"] == (None if discovery else 1)
    assert event["verification_status"] == "unverified"
    assert event["kind"] == "candidate_event"
    assert data["brief_summary"]["counts"]["confirmed_event_count"] == 0
    assert data["brief_summary"]["report_inputs"]["watchlist"][0]["independent_origin_count"] == 1


def test_stored_multi_source_must_still_meet_trust_requirement(monkeypatch):
    refs = [{"url": f"https://{domain}.example/market", "source_type": "aggregator"} for domain in ("a", "b")]
    lead = {"event_id": "weak", "verification_status": "multi_source", "source_refs": refs}
    brief = {"candidate_events": [lead], "market_mainline": {"primary_event_id": "weak", "verification_status": "multi_source"}}
    monkeypatch.setattr("apps.api.services.event_flow_service._load_latest_daily_market_brief", lambda: brief)
    monkeypatch.setattr("apps.api.services.event_flow_service.get_gold_mainlines_latest", lambda **kwargs: {
        "gold_mainlines": {"event_links": [{**lead, "verification_chain": {
            "status": "multi_source", "has_multi_source": True, "required_status": "not_required",
        }}]},
    })
    data = build_event_flow_overview()
    [event] = data["events"]
    assert event["verification_status"] == "single_source"
    assert event["independent_source_count"] == 2
    assert data["brief_summary"]["market_mainline"]["verification_status"] == "single_source"
    chain = event["verification_chain"]
    assert chain["status"] == "single_source" and not chain["has_multi_source"]
    assert chain["reason"] == "cross_domain_but_low_trust_only"
    assert chain["required_status"] == "needs_multi_source"


def test_timeline_limits_groups_and_never_borrows_a_related_events_reaction(monkeypatch):
    rows = [
        {"event_id": f"wire:{i}", "event_type": "oil", "verification_status": "single_source",
         "source_refs": [{"source_ref": str(i), "url": f"https://news.google.com/rss/articles/{i}",
                          "source_type": "wire_public_candidate"}]}
        for i in range(51)
    ]
    rows[1].update(market_validation={"status": "validated"}, market_snapshot={"XAUUSD": {"move_pct": 1}},
                   impact_path=["oil", "gold"])
    official = {"event_id": "fed:1", "event_type": "fed", "verification_status": "official_confirmed",
                "source_refs": [{"url": "https://www.federalreserve.gov/newsevents/pressreleases/test.htm",
                                 "source_type": "official"}]}
    brief = {"candidate_events": rows, "unconfirmed_risks": rows, "confirmed_events": [official],
             "market_mainline": {"primary_event_id": "wire:0"}}
    monkeypatch.setattr("apps.api.services.event_flow_service._load_latest_daily_market_brief", lambda: brief)
    view = build_event_flow_overview()
    events = {event["id"]: event for event in view["events"]}
    assert set(events) == {"wire:0", "fed:1"}
    assert events["fed:1"]["verification_status"] == "official_confirmed"
    lead = events["wire:0"]
    assert lead["reference_count"] == lead["duplicate_count"] == 51
    assert lead["independent_source_count"] is None and lead["verification_status"] == "unverified"
    assert build_event_flow_market_reaction("wire:0", overview=view)["status"] == "unavailable"
    assert build_event_flow_impact("wire:0", overview=view)["impact_path"] is None


def test_event_flow_relations_mark_heuristic_briefs_and_preserve_explicit_ids():
    relations = _build_event_flow_relations(
        {
            "id": "evt:1",
            "source_refs": [{"source_ref": "evidence:1", "snapshot_id": "snap:1"}],
            "report_ids": ["report:1"],
            "analysis_snapshot_ids": ["snap:2"],
        },
        article_briefs=[
            {
                "brief_id": "brief:1",
                "relation_basis": ["affected_asset_overlap"],
                "source_refs": [{"source_ref": "article:1"}],
            }
        ],
    )

    assert relations["relation_mode"] == "explicit_with_heuristic_fallback"
    assert relations["evidence"][0]["relation_mode"] == "explicit"
    assert relations["reports"] == [
        {"relation_mode": "explicit", "relation_type": "event_report", "report_id": "report:1"}
    ]
    assert {item["snapshot_id"] for item in relations["analysis_snapshots"]} == {"snap:1", "snap:2"}
    assert relations["article_briefs"][0]["relation_mode"] == "heuristic"


def test_event_routes_pin_archived_batch_and_use_source_cutoff_for_latest(tmp_path, monkeypatch):
    archive = tmp_path / "separate-volume"
    day = "2026-12-11"
    event_id = "event:same-id"
    early = "2026-12-11T05:05:14.655630+00:00"
    late = "2026-12-11T16:05:55.839052+00:00"

    def store(root, batch, cutoff, title):
        path = root / "features" / "news" / day / batch / "daily_market_brief.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({
            "retrieved_date": day, "run_id": batch, "daily_market_brief": {
                "as_of": cutoff, "candidate_events": [{"event_id": event_id, "what_happened": title}],
            },
        }), encoding="utf-8")
        return path

    store(tmp_path / "storage", "workspace-only", late, "其他运行库")
    old_file = store(archive, "z-old", early, "早版")
    store(archive, "a-new", late, "晚版")
    original = old_file.read_bytes()
    monkeypatch.setenv("FINANCE_AGENT_STORAGE_ROOT", str(archive))
    default = client.get("/api/events/flow/overview").json()
    assert (default["run_id"], default["as_of"], default["events"][0]["title"]) == ("a-new", late, "晚版")
    by_cutoff = client.get("/api/events/flow/overview", params={"date": day, "as_of": early}).json()
    assert by_cutoff["run_id"] == "z-old"

    pinned = {"date": day, "run_id": "z-old", "as_of": early}
    for route in ("flow/overview", "event%3Asame-id", "event%3Asame-id/impact",
                  "event%3Asame-id/market-reaction", "report-inputs"):
        response = client.get("/api/events/" + route, params=pinned)
        assert response.status_code == 200
        assert {key: response.json()[key] for key in pinned} == pinned
    detail = client.get("/api/events/event%3Asame-id", params=pinned).json()
    assert detail["event"]["title"] == "早版"
    assert client.get("/api/events/event%3Asame-id/impact", params=pinned).json()["event_impact_summary"] is None
    assert old_file.read_bytes() == original
    assert client.get("/api/events/flow/overview", params={**pinned, "as_of": late}).status_code == 409
    for view in ("compact", "summary"):
        url = f"/api/events/flow/overview?view={view}"
        data = client.get(url, params=pinned).json()
        assert {key: data[key] for key in pinned} == pinned
        assert client.get(url, params={**pinned, "as_of": late}).status_code == 409
    assert client.get("/api/events/event%3Asame-id", params={**pinned, "run_id": "missing"}).status_code == 404
    assert client.get("/api/events/flow/overview", params={"run_id": "z-old"}).status_code == 422


def test_build_overview_attaches_gold_mainlines_and_enriches_matching_events(tmp_path):
    brief_path = tmp_path / "storage" / "features" / "news" / "2026-06-12" / "run-news" / "daily_market_brief.json"
    brief_path.parent.mkdir(parents=True, exist_ok=True)
    brief_path.write_text(
        json.dumps(
            {
                "daily_market_brief": {
                    "as_of": "2026-06-12T12:00:00+00:00",
                    "confirmed_events": [
                        {
                            "event_id": "evt:hormuz",
                            "event_time": "2026-06-12T11:00:00+00:00",
                            "what_happened": "Hormuz shipping risk lifted oil and gold volatility.",
                            "event_type": "hormuz_risk",
                            "pricing_status": "unpriced",
                            "affected_assets": ["XAUUSD", "WTI"],
                            "source_refs": [{"source_ref": "reuters:hormuz", "source": "reuters_public_news"}],
                        }
                    ],
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    gold_feature_dir = tmp_path / "storage" / "features" / "news" / "2026-06-12" / "run-gold"
    gold_analysis_dir = tmp_path / "storage" / "analysis" / "gold_mainlines" / "2026-06-12" / "run-gold"
    gold_feature_dir.mkdir(parents=True, exist_ok=True)
    gold_analysis_dir.mkdir(parents=True, exist_ok=True)
    gold_feature_path = gold_feature_dir / "gold_event_mainlines.json"
    gold_feature_path.write_text(
        json.dumps(
            {
                "schema_version": "gold-event-mainlines-v1",
                "asset": "XAUUSD",
                "as_of": "2026-06-12T12:00:00+00:00",
                "status": "partial",
                "mainlines": [
                    {"mainline_id": "geopolitical_war_risk", "rank": 1, "event_ids": ["evt:hormuz"]}
                ],
                "event_links": [
                    {
                        "event_id": "evt:hormuz",
                        "mainline_ids": ["geopolitical_war_risk", "oil_prices", "real_rates_usd"],
                        "primary_mainline": "geopolitical_war_risk",
                        "transmission_path_ids": ["geopolitics_to_oil_to_rates", "haven_bid"],
                        "direction_by_asset": {"XAUUSD": "mixed", "WTI": "bullish"},
                        "pricing_status": "unpriced",
                        "verification_status": "single_source",
                        "bullish_drivers": ["safe_haven_bid"],
                        "bearish_drivers": ["oil_inflation_rate_pressure"],
                        "dominant_driver": "oil_inflation_rate_pressure",
                        "verification_needed": ["multi_source_confirmation_needed", "oil_price_reaction_needed"],
                        "verification_chain": {
                            "status": "single_source",
                            "required_status": "needs_multi_source",
                            "source_count": 1,
                            "official_source_count": 0,
                            "independent_source_count": 1,
                            "has_official_source": False,
                            "has_multi_source": False,
                            "missing_confirmations": ["multi_source_confirmation_needed", "oil_price_reaction_needed"],
                            "source_refs": [{"source_ref": "reuters:hormuz", "source": "reuters_public_news"}],
                        },
                        "changed_dominant_theme": True,
                        "source_refs": [{"source_ref": "reuters:hormuz", "source": "reuters_public_news"}],
                    }
                ],
                "dominant_forces": ["geopolitical_war_risk"],
                "source_refs": [{"source_ref": "reuters:hormuz", "source": "reuters_public_news"}],
                "warnings": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (gold_analysis_dir / "gold_macro_overview.json").write_text(
        json.dumps(
            {
                "schema_version": "gold-macro-overview-v1",
                "retrieved_date": "2026-06-12",
                "run_id": "run-gold",
                "input_snapshot_ids": {
                    "gold_event_mainlines": "features/news/2026-06-12/run-gold/gold_event_mainlines.json"
                },
                "status": "partial",
                "asset": "XAUUSD",
                "as_of": "2026-06-12T12:00:00+00:00",
                "phase": "weak_repair_watch",
                "dominant_mainline": "geopolitical_war_risk",
                "net_bias": "mixed",
                "risk_score": 72,
                "one_line_conclusion": "地缘战争风险是当前主导因素。",
                "theme_rankings": [
                    {"mainline_id": "geopolitical_war_risk", "rank": 1, "score": 88.0}
                ],
                "driver_conflict": None,
                "war_oil_rate_chain": {"path_id": "geopolitics_to_oil_to_rates"},
                "verification_matrix": [
                    {
                        "id": "verify-oil",
                        "status": "pending",
                        "mainline_id": "oil_prices",
                        "required_source": "oil_price",
                    }
                ],
                "key_events": ["evt:hormuz"],
                "source_refs": [{"source_ref": "reuters:hormuz", "source": "reuters_public_news"}],
                "artifact_refs": [],
                "warnings": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    overview = build_event_flow_overview()
    event = overview["events"][0]

    assert overview["gold_macro_overview"]["dominant_mainline"] == "geopolitical_war_risk"
    assert overview["gold_mainlines"]["event_links"][0]["event_id"] == "evt:hormuz"
    assert event["mainline_ids"] == ["geopolitical_war_risk", "oil_prices", "real_rates_usd"]
    assert event["primary_mainline"] == "geopolitical_war_risk"
    assert event["transmission_path_ids"] == ["geopolitics_to_oil_to_rates", "haven_bid"]
    assert event["bullish_drivers"] == ["safe_haven_bid"]
    assert event["bearish_drivers"] == ["oil_inflation_rate_pressure"]
    assert event["dominant_driver"] == "oil_inflation_rate_pressure"
    assert event["verification_needed"] == ["multi_source_confirmation_needed", "oil_price_reaction_needed"]
    assert event["verification_chain"]["required_status"] == "needs_multi_source"
    assert event["verification_chain"]["missing_confirmations"] == ["multi_source_confirmation_needed", "oil_price_reaction_needed"]
    assert event["changed_dominant_theme"] is True

    url = "/api/events/flow/overview"
    full = client.get(url, params={"include_report_inputs": True}).json()
    assert full["gold_mainlines"]["event_links"][0]["event_id"] == event["id"]
    assert full["gold_macro_overview"]["dominant_mainline"] == event["primary_mainline"]
    assert "raw_path" not in full["events"][0]["related_news_items"][0]
    compact = client.get(url, params={"view": "compact", "include_report_inputs": True}).json()
    assert "gold_macro_overview" not in compact and "gold_mainlines" not in compact
    assert compact["events"] == full["events"]
    assert compact["source_refs"] == full["source_refs"]
    assert compact["report_inputs"] == {"actionable_inputs": full["report_inputs"]["actionable_inputs"]}
    summary = client.get(url, params={"view": "summary"}).json()
    assert "events" not in summary and "gold_mainlines" not in summary
    for key in ("status", "source", "updated_at", "brief_summary", "warnings"):
        assert summary[key] == full[key]


def test_compact_keeps_standalone_mainline_timeline(monkeypatch):
    snapshot = {
        "status": "partial", "events": [], "gold_macro_overview": {"as_of": "2026-12-11T00:00:00Z"},
        "gold_mainlines": {"event_links": [{"event_id": "standalone"}]},
    }
    monkeypatch.setattr("apps.api.services.event_flow_service.build_event_flow_overview", lambda: snapshot)
    assert client.get("/api/events/flow/overview?view=compact").json() == snapshot


def test_build_event_flow_detail_returns_none_for_missing_event():
    assert build_event_flow_event_detail("missing:event") is None
    assert build_event_flow_impact("missing:event") is None
    assert build_event_flow_market_reaction("missing:event") is None


def test_market_reaction_does_not_borrow_the_brief_pricing_label():
    validation = {"status": "partial", "windows": {"30m": {"XAUUSD": {"pct_change": 0.0}}}}
    overview = {"events": [{"id": "x", "pricing": "priced", "market_validation": validation}]}
    assert build_event_flow_impact("x", overview=overview)["pricing_status"] == "priced"
    assert build_event_flow_market_reaction("x", overview=overview)["pricing_status"] is None
    validation["pricing_status"] = "unpriced"
    assert build_event_flow_market_reaction("x", overview=overview)["pricing_status"] == "unpriced"


def test_observation_is_pinned_read_only_and_cannot_confirm_or_reprice(tmp_path):
    day, batch = "2026-12-11", "observations"
    folder = tmp_path / "storage" / "features" / "news" / day / batch
    folder.mkdir(parents=True)
    cutoff = "2026-12-11T12:00:00Z"
    stamp = "2026-12-11T11:21:00Z"
    identity = {"run_id": batch, "retrieved_date": day}
    event = {
        "event_id": "gold-item", "event_time": stamp, "what_happened": "市场线索",
        "pricing_status": "partially_priced", "verification_status": "unverified",
        "market_validation": {"status": "unavailable", "windows": {}},
    }
    brief = {"as_of": cutoff, "candidate_events": [event]}
    row = {
        "event_id": "gold-item", "event_time": stamp, "as_of": cutoff, "asset": "XAUUSD",
        "source": "twelvedata_xauusd_5m", "bar_timeframe": "5m", "fact_ids": list(range(1, 8)),
        "start": "2026-12-11T11:20:00Z", "end": "2026-12-11T11:50:00Z",
        "open_price": 3000.0, "end_price": 3000.0, "change_pct": 0.0, "missing_assets": ["DXY"],
    }
    brief_path = folder / "daily_market_brief.json"
    obs_path = folder / "market_reactions.json"
    brief_path.write_text(json.dumps({**identity, "daily_market_brief": brief}))
    params = {"date": day, "run_id": batch, "as_of": cutoff}
    route = "/api/events/gold-item/market-reaction"

    def read(observation, **overrides):
        obs_path.write_text(json.dumps({**identity, "market_observations": [observation], **overrides}))
        return client.get(route, params=params).json()

    result = read(row)
    assert result["status"] == "partial" and result["pricing_status"] == "unknown"
    assert result["verification_status"] == "unverified"
    assert result["market_snapshot"]["missing_assets"] == ["DXY"]
    assert result["market_validation"]["confirmation_summary"] == {"observed_count": 1}
    value = result["market_validation"]["windows"]["30m"]["XAUUSD"]
    assert value["fact_ids"] == row["fact_ids"] and value["pct_change"] == 0.0
    assert "threshold_hit" not in value
    assert client.get("/api/events/gold-item/impact", params=params).json()["pricing_status"] == "partially_priced"
    for query in ({}, {**params, "view": "compact"}):
        item = client.get("/api/events/flow/overview", params=query).json()["events"][0]
        assert item["market_validation"] == result["market_validation"]

    assert read(row, run_id="other")["status"] == "unavailable"
    for invalid in (
        {"event_id": "other"}, {"event_time": "2026-12-11T11:22:00Z"}, {"source": "other"},
        {"as_of": "2026-12-11T12:00:01Z"}, {"as_of": "2026-12-11T11:50:00Z"},
        {"fact_ids": [1] * 7}, {"change_pct": None}, {"start": "2026-12-11T11:25:00Z"},
    ):
        assert read({**row, **invalid})["status"] == "unavailable", invalid

    original = {"status": "available", "pricing_status": "unpriced", "windows": {"5m": {"DXY": {"pct_change": 0.1}}}}
    event["market_validation"] = original
    brief_path.write_text(json.dumps({**identity, "daily_market_brief": brief}))
    assert read(row)["market_validation"] == original


def test_build_event_flow_report_inputs_from_brief_summary(tmp_path):
    brief_path = tmp_path / "storage" / "features" / "news" / "2026-06-12" / "run-news" / "daily_market_brief.json"
    brief_path.parent.mkdir(parents=True, exist_ok=True)
    brief_path.write_text(
        json.dumps(
            {
                "daily_market_brief": {
                    "as_of": "2026-06-12T12:00:00+00:00",
                    "report_inputs": {
                        "news_highlights": ["Fed hawkish"],
                        "watchlist": ["DXY"],
                        "risk_points": ["single source"],
                    },
                    "source_refs": [{"source_ref": "fed:rss", "label": "Fed RSS"}],
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    result = build_event_flow_report_inputs()

    assert result["status"] == "partial"
    assert result["report_inputs"]["news_highlights"] == ["Fed hawkish"]
    assert result["source_refs"][0]["source_ref"] == "daily_market_brief:2026-06-12/run-news"
    assert [item["group"] for item in result["actionable_inputs"]] == ["新闻重点", "观察清单", "风险提示"]
    assert result["actionable_inputs"][0]["input_id"].startswith("summary:news_highlights:")
    assert result["actionable_inputs"][0]["title"] == "Fed hawkish"


def test_build_event_flow_report_inputs_exposes_positioning_and_technical_levels(tmp_path):
    brief_path = tmp_path / "storage" / "features" / "news" / "2026-06-12" / "run-news" / "daily_market_brief.json"
    brief_path.parent.mkdir(parents=True, exist_ok=True)
    brief_path.write_text(
        json.dumps(
            {
                "daily_market_brief": {
                    "as_of": "2026-06-12T12:00:00+00:00",
                    "report_inputs": {
                        "news_highlights": [
                            {
                                "summary": "Fed repricing",
                                "price": 3378.5,
                            }
                        ],
                        "watchlist": [],
                        "risk_points": [],
                        "positioning": [
                            {
                                "asset": "XAUUSD",
                                "direction": "bullish",
                                "strike_or_level": "3350",
                                "position_change": "increase",
                                "evidence_text": "XAUUSD 在 3350 上方看涨期权新增",
                                "data_quality": {"verification_status": "single_source"},
                                "provider_role": "supplemental_source",
                                "source_refs": [{"source_ref": "jin10:274:223700"}],
                            }
                        ],
                        "technical_levels": [
                            {
                                "symbol": "XAUUSD",
                                "level_type": "VAH",
                                "price": 3378.5,
                                "evidence_text": "VAH 3378.5",
                                "data_quality": {"verification_status": "single_source"},
                                "provider_role": "supplemental_source",
                                "source_refs": [{"source_ref": "jin10:301:223701"}],
                            }
                        ],
                    },
                    "source_refs": [{"source_ref": "daily_market_brief:fixture"}],
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    result = build_event_flow_report_inputs()

    assert result["report_inputs"]["positioning"][0]["asset"] == "XAUUSD"
    groups = {item["group"] for item in result["actionable_inputs"]}
    assert {"持仓报告", "点位报告"} <= groups
    news = next(item for item in result["actionable_inputs"] if item["group"] == "新闻重点")
    assert news["title"] == "Fed repricing"
    positioning = next(item for item in result["actionable_inputs"] if item["group"] == "持仓报告")
    technical = next(item for item in result["actionable_inputs"] if item["group"] == "点位报告")
    assert positioning["verification_status"] == "single_source"
    assert positioning["source_refs"][0]["source_ref"] == "jin10:274:223700"
    assert "3350" in positioning["title"]
    assert technical["verification_status"] == "single_source"
    assert technical["source_refs"][0]["source_ref"] == "jin10:301:223701"
    assert "VAH" in technical["title"]


def test_api_event_flow_split_read_models(tmp_path):
    brief_path = tmp_path / "storage" / "features" / "news" / "2026-06-12" / "run-news" / "daily_market_brief.json"
    brief_path.parent.mkdir(parents=True, exist_ok=True)
    brief_path.write_text(
        json.dumps(
            {
                "daily_market_brief": {
                    "as_of": "2026-06-12T12:00:00+00:00",
                    "report_inputs": {
                        "news_highlights": ["Fed hawkish"],
                        "watchlist": ["DXY"],
                    },
                    "confirmed_events": [
                        {
                            "event_id": "evt:detail",
                            "event_time": "2026-06-12T11:00:00+00:00",
                            "what_happened": "Fed speaker leaned hawkish.",
                            "pricing_status": "partially_priced",
                            "affected_assets": ["XAUUSD", "DXY"],
                            "impact_path": ["rates", "dollar", "gold"],
                            "gold_impact": "bearish",
                            "market_validation": {
                                "status": "validated",
                                "market_snapshot": {"XAUUSD": {"move_pct": -0.4}},
                            },
                            "source_refs": [
                                {
                                    "source_ref": "jin10_feishu:oc_jin10:om_1",
                                    "source": "jin10_feishu",
                                    "source_type": "supplemental",
                                    "title": "美联储鹰派表态带动美元和收益率上行",
                                    "url": "https://xnews.jin10.com/details/1",
                                    "domain": "xnews.jin10.com",
                                    "published_at": "2026-06-12T10:58:00+00:00",
                                    "raw_path": "raw/news/jin10_feishu/2026-06-12/messages-page-1.json",
                                    "parsed_path": "parsed/news/jin10_feishu/2026-06-12/messages.json",
                                },
                                {
                                    "source_ref": "reuters_public_news:fed:1",
                                    "source": "reuters_public_news",
                                    "title": "Fed speaker leaned hawkish",
                                    "summary": "官员讲话强化高利率预期，美元和美债收益率同步走强。",
                                    "importance": "high",
                                    "classification_confidence": 0.93,
                                    "url": "https://news.google.com/rss/articles/reuters-fed",
                                    "published_at": "2026-06-12T11:00:00+00:00",
                                },
                            ],
                        }
                    ],
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    article_path = tmp_path / "storage" / "features" / "news" / "2026-06-12" / "run-news" / "jin10_article_briefs.json"
    article_path.write_text(
        json.dumps(
            {
                "date": "2026-06-12",
                "run_id": "run-news",
                "as_of": "2026-06-12T12:00:00+00:00",
                "status": "available",
                "artifact_path": "storage/features/news/2026-06-12/run-news/jin10_article_briefs.json",
                "brief_count": 1,
                "briefs": [
                    {
                        "brief_id": "brief:gold",
                        "headline": "黄金日报需要跟进",
                        "display_bucket": "重点分析",
                        "article_class": "gold_macro_market_reference",
                        "access_status": "readable",
                        "asset_tags": ["XAUUSD"],
                        "topic_tags": ["gold"],
                        "source_refs": [{"source_ref": "jin10:article:1", "label": "Jin10"}],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    briefs_resp = client.get("/api/events/briefs")
    events_resp = client.get("/api/events")
    detail_resp = client.get("/api/events/evt:detail")
    impact_resp = client.get("/api/events/evt:detail/impact")
    reaction_resp = client.get("/api/events/evt:detail/market-reaction")
    inputs_resp = client.get("/api/events/report-inputs")

    assert briefs_resp.status_code == 200
    assert briefs_resp.json()["brief_count"] == 0
    assert events_resp.status_code == 200
    assert events_resp.json()["event_count"] == 1
    event = events_resp.json()["events"][0]
    assert [item["source_label"] for item in event["related_news_items"]] == ["路透快讯"]
    assert event["related_news_items"][0]["evaluation_role"] == "event_evidence"
    assert event["related_news_items"][0]["summary"] == "官员讲话强化高利率预期，美元和美债收益率同步走强。"
    assert event["related_news_items"][0]["importance"] == "high"
    assert event["related_news_items"][0]["confidence"] == 0.93
    assert detail_resp.status_code == 200
    assert detail_resp.json()["event"]["id"] == "evt:detail"
    assert detail_resp.json()["event"]["related_news_items"][0]["source"] == "reuters_public_news"
    assert impact_resp.status_code == 200
    assert impact_resp.json()["impact_path"] == ["rates", "dollar", "gold"]
    assert reaction_resp.status_code == 200
    assert reaction_resp.json()["market_snapshot"] == {"XAUUSD": {"move_pct": -0.4}}
    assert inputs_resp.status_code == 200
    assert inputs_resp.json()["report_inputs"]["news_highlights"] == ["Fed hawkish"]
    assert inputs_resp.json()["actionable_inputs"][0]["title"] == "Fed hawkish"


def test_api_event_flow_split_routes_404_for_missing_event():
    detail_resp = client.get("/api/events/missing:event")
    impact_resp = client.get("/api/events/missing:event/impact")
    reaction_resp = client.get("/api/events/missing:event/market-reaction")

    assert detail_resp.status_code == 404
    assert impact_resp.status_code == 404
    assert reaction_resp.status_code == 404


def test_build_overview_when_no_data_shows_warning():
    result = build_event_flow_overview()
    if result["events"] == []:
        assert len(result["warnings"]) > 0
        assert any("mock" in w.lower() or "不可用" in w for w in result["warnings"])


def test_normalized_flash_without_source_id_uses_stable_content_id():
    events = _normalize_flashes([{"content": "Fed CPI shock", "time": "2026-05-29T00:00:00Z"}])

    assert events[0]["id"] == "flash:95f3962a5ee9"


@pytest.mark.integration
def test_api_event_flow_overview_200():
    """Smoke: /api/events/flow/overview returns 200."""
    import os
    import urllib.request
    import json

    for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
        os.environ.pop(k, None)

    try:
        resp = urllib.request.urlopen("http://localhost:8000/api/events/flow/overview", timeout=5)
    except Exception:
        pytest.skip("API not running on localhost:8000")

    assert resp.status == 200
    data = json.loads(resp.read())
    assert "events" in data
    assert "flash_count" in data
    assert "calendar_count" in data
    assert "daily_analysis_triggers" in data
    assert "daily_analysis_followups" in data


def test_december_trigger_batch_does_not_inherit_july_flash(monkeypatch):
    from apps.api.services import event_flow_service as flow

    monkeypatch.setattr(flow, "jin10_disabled", lambda: False)
    monkeypatch.setattr(flow, "_load_key_flash_items", lambda: (
        [{"time": "2026-07-24T11:30:46+08:00", "title": "历史快讯"}], "2026-07-24T11:52:00+08:00",
    ))
    batch = {"date": "2026-12-09", "run_id": "december", "triggers": [], "trigger_count": 0}
    assert flow._merge_key_flash_triggers(batch) == batch


def test_event_reader_uses_processed_chinese_without_changing_source_or_affecting_trust(tmp_path, monkeypatch):
    from datetime import datetime
    from types import SimpleNamespace

    from apps.api.services.gold_flash_service import get_gold_flash
    from apps.features.news.daily_market_brief import archive_daily_market_brief, build_daily_market_brief
    from apps.features.news.event_candidates import build_event_candidates
    from apps.worker.gold_flash_snapshot import archive_gold_flash

    as_of, day = "2026-12-11T12:00:00+00:00", "2026-12-11"
    source = "Gold may fall if US yields rise"
    translated = "若美债收益率上升，黄金可能下跌"
    independent = "Fed publishes minutes"
    raw_items = [
        {"source_key": "reuters_public_news", "domain": "reuters.com", "title": title,
         "url": f"https://www.reuters.com/news/{i}", "published_at": "2026-12-11T11:00:00+00:00"}
        for i, title in enumerate([source, independent])
    ]
    bundle = build_event_candidates(raw_items, as_of=as_of)
    brief = build_daily_market_brief(event_bundle=bundle, as_of=as_of, impact_assessments=[], market_reactions=[])
    storage = tmp_path / "storage"
    identity = dict(storage_root=storage, retrieved_date=day, run_id="language")
    original = archive_daily_market_brief(**identity, brief=brief)
    frozen = (storage / original).read_bytes()
    calls = []

    def edit(material, *, headlines, **kwargs):
        calls.append(headlines)
        assert list(headlines.values()) == [source]
        response = {"items": [], "headline_translations": {"H1": translated}}
        return SimpleNamespace(content=json.dumps(response), audit_id="offline")

    monkeypatch.setattr("apps.worker.gold_flash_editor._compile_batch", edit)
    monkeypatch.setenv("FINANCE_AGENT_NEWS_EDITOR_ENABLED", "1")
    monkeypatch.setattr("apps.worker.gold_flash_snapshot.reviewed_headlines",
                        lambda root: {independent: "美联储公布会议纪要", "Unrelated news": "无关消息"})
    path, _ = archive_gold_flash(**identity, as_of=as_of, db=None, collectors=[],
                                 raw_items=[item.to_dict() for item in bundle.raw_news_items],
                                 event_candidates=bundle.event_candidates)
    flash = json.loads((storage / path).read_text())
    assert flash["headline_translations"] == {source: translated, independent: "美联储公布会议纪要"}
    assert "headline_translations" not in get_gold_flash(root=storage, now=datetime.fromisoformat(as_of))
    url = "/api/events/flow/overview"
    params = dict(date=day, run_id="language", as_of=as_of)
    full = client.get(url, params=params).json()
    assert "headline_translations" not in full
    assert source in [event["title"] for event in full["events"]]
    compact = client.get(url, params={**params, "view": "compact", "include_report_inputs": True}).json()
    assert compact["headline_translations"][source] == translated
    assert compact["events"] == full["events"]
    assert (storage / original).read_bytes() == frozen
    for overrides in ({"run_id": "different"}, {"as_of": "2026-12-11T12:00:01Z"}):
        (storage / path).write_text(json.dumps({**flash, **overrides}))
        other = client.get(url, params={**params, "view": "compact"}).json()
        assert "headline_translations" not in other
    assert len(calls) == 1
