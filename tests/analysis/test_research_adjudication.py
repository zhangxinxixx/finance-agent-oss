from copy import deepcopy
from datetime import UTC, datetime

import pytest

from apps.analysis.agents.coordinator import coordinate_agent_outputs
from apps.analysis.agents.cme_options import analyze_cme_options
from apps.analysis.agents.research_adjudication import adjudicate_research
from apps.analysis.agents.research_context import build_research_assessment
from apps.analysis.agents.schemas import AgentBias, AgentOutput, AgentStatus
from apps.analysis.strategy.card import build_strategy_card
from apps.features.research.workflow import build_gold_workflow


def source_ref(source):
    return {"source": source, "source_url": f"https://example.test/{source}", "raw_path": f"raw/{source}.json", "retrieved_at": "2026-09-05T15:00:00+00:00"}


def snapshot(*, real_change=0.01, dollar_change=0.2, trend="bearish"):
    rows = []
    spot_change = {"bearish": -40, "bullish": 40, "neutral": 0}[trend]
    for key, value, delta in (("REAL_10Y", 2.43, real_change), ("DXY", 99.16, dollar_change), ("US02Y", 4.37, 0.03), ("US10Y", 4.78, 0.01), ("XAUUSD_DAILY", 4430, spot_change)):
        rows.append({"symbol": key, "value": value, "change": delta, "status": "fresh", "lineage_status": "verified", "source_refs": [source_ref(key)], "observation_date": "2026-09-04", "previous_date": "2026-09-03"})
    refs = [ref for row in rows for ref in row["source_refs"]] + [source_ref("cme_bulletin"), source_ref("unrelated_oil")]
    ids = {"macro": "macro-test", "options": "options-test", "oil": "oil-test"}
    return {"snapshot_id": "research-test", "trade_date": "2026-09-05", "snapshot_time": "2026-09-05T16:00:00+00:00", "input_snapshot_ids": ids, "source_refs": refs,
            "daily_research": {"schema_version": "daily_research.v1", "passport": rows, "rate_changes_same_window": True, "input_snapshot_ids": ids, "source_refs": refs},
            "technical": {"status": "available", "data": {"price": 4430, "ma20": 4500, "trend": trend, "key_levels": [{"kind": "daily_low", "price": 4350}, {"kind": "daily_high", "price": 4510}]}},
            "options": {"status": "available", "data": {"data_source": {"status": "PRELIM", "report_date": "2026-09-04"}, "intent": {"score": 0.9, "type": "bullish"}, "wall_scores": [{"strike": 4400, "wall_score": 0.9, "wall_type": "put_support"}]}}}


def prior(module, bias):
    return AgentOutput(version="1.0", agent_name=f"{module}_agent", module=module, snapshot_id="research-test", input_snapshot_ids={}, bias=bias, confidence=0.5,
                       key_findings=[], risk_points=[], watchlist=[], invalid_conditions=[], summary="test", source_refs=[], status=AgentStatus.PARTIAL, created_at=datetime(2026, 9, 5, tzinfo=UTC))


def test_risk_and_model_options_do_not_overwrite_independent_rate_and_dollar_evidence():
    data = snapshot()
    before = deepcopy(data)
    result = coordinate_agent_outputs(data, macro_output=prior("macro", "bearish"), options_output=prior("options", "bullish"), risk_output=prior("risk", "mixed"))
    assert result.bias == AgentBias.BEARISH
    assert result.accepted_state_conclusion is None
    assert result.input_payload["daily_research_assessment"]["adjudication"]["dominant_factor_ids"] == ["real_yield", "dollar"]
    assert data == before
    options = analyze_cme_options(data)
    assert options.bias == AgentBias.NEUTRAL
    assert all(item["direction"] == "neutral" for item in options.evidence_items)


def test_direction_and_scenario_react_to_opposite_joint_evidence_and_are_shared_with_card():
    data = snapshot(real_change=-0.04, dollar_change=-0.3, trend="bullish")
    result = coordinate_agent_outputs(data, macro_output=prior("macro", "bearish"), options_output=prior("options", "bearish"), risk_output=prior("risk", "bearish"))
    assessment = result.input_payload["daily_research_assessment"]
    assert result.bias == AgentBias.BULLISH
    assert assessment["scenarios"][0]["name"] == "修复展开"
    card = build_strategy_card(snapshot=data, coordinator_output=result)
    assert card.scenario_summary == assessment["summary"]
    assert any("2Y−3M" in item for item in card.watchlist)
    assert any(assessment["scenarios"][0]["trigger"] in item for item in card.trigger_conditions)


def test_unaligned_dollar_cannot_confirm_rate_direction_or_select_directional_primary_path():
    data = snapshot()
    data["daily_research"]["passport"][1]["previous_date"] = "2026-09-02"
    result = adjudicate_research(data)
    assert result["dominant_factor_ids"] == []
    assert result["candidate_factor_ids"] == ["real_yield"]
    assert result["confidence_basis"]["independent_family_count"] == 2  # Rates and aligned spot only.
    assert result["preferred_scenario"] == "区间消化"
    assert "美元与实际利率同步窗口" in result["missing_confirmations"]


def test_undated_provider_previous_close_is_context_not_aligned_primary_evidence():
    data = snapshot()
    data["daily_research"]["passport"][1].update(change=None, previous_date=None, provider_reported_change=.249, provider_previous_close=98.908)
    result = adjudicate_research(data)
    dollar = next(item for item in result["factors"] if item["factor_id"] == "dollar")
    assert dollar["role"] == "context" and dollar["bias"] == "bearish"
    assert result["dominant_factor_ids"] == []
    assert result["candidate_factor_ids"] == ["real_yield"]
    assert result["preferred_scenario"] == "区间消化"


@pytest.mark.parametrize("spot_update", [
    {"observation_date": "2026-09-05"},
    {"previous_date": "2026-09-02"},
    {"previous_date": "2026-09-04"},
    {"change": None},
    {"status": "unavailable"},
    {"source_refs": [dict(source_ref("XAUUSD_DAILY"), retrieved_at="2026-09-05T17:00:00+00:00")]},
])
def test_unpaired_price_window_cannot_confirm_macro_direction(spot_update):
    data = snapshot()
    next(row for row in data["daily_research"]["passport"] if row["symbol"] == "XAUUSD_DAILY").update(spot_update)
    result = adjudicate_research(data)
    assert result["factor_tilt"] == "bearish"
    assert result["bias"] == "neutral"
    assert result["preferred_scenario"] == "区间消化"
    assert result["dominant_factor_ids"] == []
    assert result["candidate_factor_ids"] == ["real_yield", "dollar"]
    assert result["confidence_basis"]["independent_family_count"] == 2
    assert "候选证据" in result["summary"]
    assert "已确认主因" not in result["summary"]
    assert "现货与宏观缺少同窗确认，需核对比较起点和观察日" in result["missing_confirmations"]


def test_unverified_rate_value_and_duplicate_correlated_curve_do_not_create_votes():
    data = snapshot()
    data["daily_research"]["project_signals"] = {"short_curve": {"status": "available", "summary": "2Y 上行、3M 未降", "source_refs": data["source_refs"]}}
    result = adjudicate_research(data)
    assert result["dominant_factor_ids"] == ["real_yield", "dollar"]
    assert len({factor["family"] for factor in result["factors"] if factor["factor_id"] in {"real_yield", "short_curve_2y_3m"}}) == 1
    data["daily_research"]["passport"][0]["lineage_status"] = "missing_or_future_source"
    data["daily_research"]["passport"][1]["change"] = None
    result = adjudicate_research(data)
    assert result["bias"] == "unavailable"
    assert result["confidence"] == 0
    assert build_research_assessment(data)["scenarios"][0]["name"] == "区间消化"


def test_standalone_paired_dollar_is_candidate_when_rate_provenance_is_missing():
    data = snapshot()
    data["daily_research"]["passport"][0]["source_refs"] = []
    result = adjudicate_research(data)
    assert result["dominant_factor_ids"] == []
    assert result["candidate_factor_ids"] == ["dollar"]
    assert result["confidence_basis"]["independent_family_count"] == 1
    assert "同口径实际利率增量" in result["missing_confirmations"]


def test_single_rate_family_retains_candidate_and_historical_gaps():
    data = snapshot()
    research = data["daily_research"]
    research["passport"] = [row for row in research["passport"] if row["symbol"].startswith("US") or row["symbol"] == "REAL_10Y"]
    research["project_signals"] = {"short_curve": {
        "status": "available", "summary": "已对齐的周窗口显示 2Y 上行、3M 未降。",
        "source_refs": [source_ref("US02Y"), source_ref("US03M")],
    }}
    assessment = build_research_assessment(data)
    result = assessment["adjudication"]
    assert result["dominant_factor_ids"] == result["confirmation_factor_ids"] == []
    assert result["candidate_factor_ids"] == ["real_yield"]
    assert result["confidence_basis"]["independent_family_count"] == 1
    assert result["bias"] == "neutral"
    assert assessment["drivers"] == []
    assert assessment["scenarios"][0]["supporting_factor_ids"] == []
    assert "现货与宏观缺少同窗确认，需核对比较起点和观察日" in assessment["limitations"]
    assert "候选证据" in assessment["summary"]


def test_matching_moving_average_trend_cannot_confirm_an_opposite_spot_move():
    data = snapshot()
    data["daily_research"]["passport"][-1]["change"] = 40
    result = adjudicate_research(data)
    assert result["dominant_factor_ids"] == []
    assert result["candidate_factor_ids"] == ["real_yield", "dollar"]
    assert result["counter_factor_ids"] == ["spot_confirmation"]
    assert result["confidence_basis"]["independent_family_count"] == 2
    assert result["preferred_scenario"] == "区间消化"


def test_aligned_but_conflicting_macro_directions_stay_candidates():
    result = adjudicate_research(snapshot(dollar_change=-0.2))
    assert result["dominant_factor_ids"] == result["confirmation_factor_ids"] == []
    assert result["candidate_factor_ids"] == ["real_yield", "dollar"]
    assert result["bias"] == "mixed"
    assert result["preferred_scenario"] == "区间消化"
    assert "候选证据（分歧）" in result["summary"]


def test_v2_confirmation_uses_official_tips_and_keeps_workflow_paths():
    data = snapshot(real_change=-0.01, dollar_change=-0.2)
    rows = data["daily_research"]["passport"]
    rows.extend([
        dict(rows[0], symbol="REAL10Y", change=0.01, source_refs=[source_ref("DFII10")]),
        dict(rows[1], symbol="BROAD_DOLLAR", change=0.2, source_refs=[source_ref("DTWEXBGS")]),
    ])
    data["gold_workflow"] = build_gold_workflow(data)
    before = deepcopy(data)
    assessment = build_research_assessment(data)
    result = assessment["adjudication"]
    assert result["bias"] == "bearish"
    assert result["dominant_factor_ids"] == ["real_yield", "dollar"]
    assert result["confirmation_factor_ids"] == ["spot_confirmation"]
    factors = {item["factor_id"]: item for item in result["factors"]}
    assert factors["real_yield"]["source_refs"] == [source_ref("DFII10")]
    assert factors["dollar"]["source_refs"] == [source_ref("DTWEXBGS")]
    workflow = before["gold_workflow"]
    projected = workflow.get("scenario_display", {}).get("scenarios") or workflow["scenario_engine"]["scenarios"]
    assert assessment["scenarios"] == [
        {**item, "path": item["price_path"], "invalidated_by": item["invalidation"]} for item in projected
    ]
    assert data == before


def test_no_directional_family_count_for_neutral_levels_or_undated_weekly_changes():
    data = snapshot(real_change=0, dollar_change=0, trend="neutral")
    data["daily_research"]["cot_reports"] = {"combined": {
        "report_date": "2026-09-01", "readiness": "ready", "source_refs": [source_ref("cftc")],
        "managed_money": {"delta": {"net": 100}},
    }}
    result = adjudicate_research(data)
    assert result["confidence_basis"]["independent_family_count"] == 0
    assert result["confidence"] == 0
    assert result["dominant_factor_ids"] == result["candidate_factor_ids"] == result["counter_factor_ids"] == []
    assert next(f for f in result["factors"] if f["factor_id"] == "managed_money")["role"] == "context"


@pytest.mark.parametrize(("daily", "bias"), [(0, "neutral"), (100, "bullish"), (-100, "mixed")])
def test_gld_reports_signed_windows_and_binds_share_sources(daily, bias):
    data = snapshot()
    data["daily_research"]["official_etf"] = {
        "status": "available", "date_alignment": "same_date", "as_of": "2026-09-04",
        "shares_reported_on": "2026-09-04", "shares_previous_reported_on": "2026-09-03",
        "shares_weekly_anchor_date": "2026-08-28", "shares_delta": daily, "shares_weekly_delta": 300,
        "source_refs": [source_ref("ssga_gld"), source_ref("spdr_gld")], "gold_holdings_tonnes_delta": 1,
    }
    before = deepcopy(data)
    assessment = build_research_assessment(data)
    result = assessment["adjudication"]
    factor = next(item for item in result["factors"] if item["factor_id"] == "gld_creation_redemption")
    assert factor["bias"] == bias
    assert factor["source_refs"] == [source_ref("ssga_gld")]
    daily_window, weekly_window = factor["share_change_windows"]
    assert (daily_window["window"], daily_window["start_date"], daily_window["change_shares"]) == ("daily", "2026-09-03", daily)
    assert (weekly_window["window"], weekly_window["start_date"], weekly_window["change_shares"]) == ("weekly", "2026-08-28", 300)
    assert daily_window["end_date"] == weekly_window["end_date"] == "2026-09-04"
    assert f"{daily:+,} 份" in daily_window["summary"]
    assert "+300 份" in weekly_window["summary"]
    assert daily_window["summary"] in assessment["facts"]
    assert weekly_window["summary"] in assessment["facts"]
    assert "赎回" not in str(assessment)
    assert ("gld_creation_redemption" in result["counter_factor_ids"]) == (daily != 0)
    assert result["confidence_basis"]["independent_family_count"] == (4 if daily > 0 else 3)
    assert data == before


def test_gld_weekly_gain_does_not_supply_a_missing_daily_comparison():
    data = snapshot()
    data["daily_research"]["official_etf"] = {
        "status": "partial", "shares_reported_on": "2026-09-04", "shares_delta": 100,
        "shares_weekly_anchor_date": "2026-08-28", "shares_weekly_delta": 300,
        "source_refs": [source_ref("ssga_gld")],
    }
    assessment = build_research_assessment(data)
    result = assessment["adjudication"]
    factor = next(item for item in result["factors"] if item["factor_id"] == "gld_creation_redemption")
    daily, weekly = factor["share_change_windows"]
    assert factor["bias"] == "unavailable"
    assert daily["change_shares"] is None and daily["start_date"] is None
    assert weekly["change_shares"] == 300
    assert daily["summary"] in assessment["limitations"]
    assert weekly["summary"] in assessment["facts"]
    assert result["confidence_basis"]["independent_family_count"] == 3
    assert "gld_creation_redemption" not in result["counter_factor_ids"]


def test_confirmed_drivers_and_counterpoints_resolve_to_their_own_evidence():
    data = snapshot()
    data["daily_research"]["cot_reports"] = {"combined": {
        "report_date": "2026-09-01", "previous_report_date": "2026-08-25",
        "readiness": "ready", "source_refs": [source_ref("cftc")],
        "managed_money": {"delta": {"net": 100, "long": 120, "short": 20}},
        "open_interest": {"delta": 80},
    }}
    fed_ref = {**source_ref("fed_rss"), "url": "https://example.test/fed_rss", "source_type": "official"}
    data["news"] = {"status": "available", "data": {"daily_market_brief": {
        "window_start": "2026-09-04T12:00:00+00:00",
        "candidate_events": [{"source_refs": [source_ref("unrelated_news")]}],
        "report_inputs": {"research_focus": [{
            "evidence_scope": "official_full_text", "event_time": "2026-09-04T12:00:00+00:00",
            "verification_status": "official_confirmed",
            "interpretation": "原文保留两条路径，取决于通胀数据。", "source_refs": [fed_ref],
        }]},
    }}}
    assessment = build_research_assessment(data)
    result = assessment["adjudication"]
    factors = {item["factor_id"]: item for item in result["factors"]}
    assert result["candidate_factor_ids"] == []
    assert result["dominant_factor_ids"] == ["real_yield", "dollar"]
    assert result["confirmation_factor_ids"] == ["spot_confirmation"]
    assert result["counter_factor_ids"] == ["managed_money", "policy_conditions"]
    assert "已确认主因" in result["summary"]
    assert "候选证据" not in result["summary"]
    assert assessment["drivers"] == [factors[key]["rationale"] for key in result["dominant_factor_ids"]]
    assert assessment["counterevidence"] == [factors[key]["rationale"] for key in result["counter_factor_ids"]]
    assert factors["real_yield"]["source_refs"] == [source_ref("REAL_10Y")]
    assert factors["dollar"]["source_refs"] == [source_ref("DXY")]
    assert factors["real_yield"]["input_snapshot_ids"] == {"macro": "macro-test"}
    assert factors["spot_confirmation"]["input_snapshot_ids"] == {}
    assert factors["cme_structure"]["input_snapshot_ids"] == {"options": "options-test"}
    assert factors["managed_money"]["source_refs"] == [source_ref("cftc")]
    assert factors["managed_money"]["comparison_start_dates"] == ["2026-08-25"]
    assert factors["policy_conditions"]["source_refs"] == [fed_ref]
    assert assessment["scenarios"][0]["source_refs"] == [
        *[source_ref(key) for key in ("REAL_10Y", "DXY", "XAUUSD_DAILY", "cftc")], fed_ref,
    ]
    assert result["formal_state_authority"] is False


def official_news(name, published_at, *, retrieved_at="2026-09-05T14:00:00Z"):
    return {
        "event_id": name, "event_time": published_at, "verification_status": "official_confirmed",
        "source_refs": [{
            "source": "fed_rss", "source_type": "official", "url": f"https://example.test/{name}",
            "published_at": published_at, "retrieved_at": retrieved_at,
        }],
    }


@pytest.mark.parametrize("current_policy", [False, True])
def test_brief_without_window_preserves_historical_original_and_report_day_observation(current_policy):
    data = snapshot()
    old = official_news("old-speech", "2026-08-30T05:00:00Z")
    old["source_refs"].append(dict(source_ref("fed_official_article"), source_url=old["source_refs"][0]["url"]))
    # The UTC date is September 4, but the report's Beijing business date is September 5.
    same_day = official_news("same-day-release", "2026-09-04T16:45:00Z")
    data["news"] = {"status": "available", "data": {
        "news_freshness": {"status": "missing"},
        "official_calendar": {"status": "available", "events": [{"event_id": "next-meeting"}]},
        "daily_market_brief": {
            "as_of": "2026-09-05T15:30:00Z", "confirmed_events": [old, same_day],
            "report_inputs": {"research_focus": [
                dict(item, evidence_scope="official_full_text", interpretation="原文保留两条路径。")
                for item in ([old, same_day] if current_policy else [old])
            ]},
        },
    }}
    before = deepcopy(data)
    result = adjudicate_research(data)
    factors = {item["factor_id"]: item for item in result["factors"]}
    news = factors["news_event_context"]
    assert news["comparison_window"] == "brief_context"
    assert news["observation_dates"] == ["2026-08-30T05:00:00+00:00", "2026-09-04T16:45:00+00:00"]
    assert news["source_refs"] == [old["source_refs"][0], same_day["source_refs"][0]]
    assert "本期新发数量待核" in news["rationale"]
    assert "可追溯官方发布 1 条" in news["rationale"]
    assert "历史背景 1 条" in news["rationale"]
    assert "官方日程另列 1 项" in news["rationale"]
    assert "候选报道覆盖缺证" in news["rationale"]
    assert "同窗市场反应缺证" in news["rationale"]
    if current_policy:
        assert factors["policy_conditions"]["source_refs"] == same_day["source_refs"]
        assert result["counter_factor_ids"] == ["policy_conditions"]
    else:
        assert factors["policy_conditions"]["source_refs"] == [old["source_refs"][0]]
        assert factors["policy_conditions"]["rationale"].startswith("政策背景")
        assert result["counter_factor_ids"] == []
    assert data == before


def test_explicit_news_window_requires_publication_and_visibility_and_keeps_news_neutral():
    data = snapshot()
    current = official_news("current", "2026-09-05T09:00:00-04:00")
    old = official_news("old", "2026-09-04T13:00:00Z")
    old["event_time"] = "2026-09-05T13:30:00Z"  # A newer mention does not change the original's publication.
    future = official_news("future", "2026-09-05T16:01:00Z")
    late = official_news("not-yet-seen", "2026-09-05T14:00:00Z", retrieved_at="2026-09-05T15:31:00Z")
    undated = official_news("undated", None)
    candidate = dict(official_news("candidate", "2026-09-05T13:30:00Z"), verification_status="single_source")
    scheduled = official_news("schedule", "2026-09-05T14:00:00Z")
    data["news"] = {"status": "available", "data": {"daily_market_brief": {
        "as_of": "2026-09-05T15:30:00Z", "window_start": "2026-09-05T13:00:00Z",
        "confirmed_events": [current, old, future, late, undated, scheduled], "candidate_events": [candidate],
        "next_7d_calendar": [{"event_id": "schedule"}],
        "report_inputs": {"research_focus": [
            dict(event, evidence_scope="official_full_text", interpretation="原文保留两条路径。")
            for event in (future, late, candidate, undated, old, current)
        ]},
    }}}
    result = adjudicate_research(data)
    factors = {item["factor_id"]: item for item in result["factors"]}
    news = factors["news_event_context"]
    assert news["role"] == "context" and news["bias"] == "neutral"
    assert news["comparison_start_dates"] == ["2026-09-05T13:00:00+00:00"]
    assert news["observation_dates"] == [
        "2026-09-04T13:00:00+00:00", "2026-09-05T13:00:00+00:00", "2026-09-05T13:30:00+00:00",
    ]
    assert news["source_refs"] == [item["source_refs"][0] for item in (current, old, undated, candidate)]
    assert "本期官方确认发布 1 条" in news["rationale"]
    assert "历史背景 1 条" in news["rationale"]
    assert "另有 4 条" in news["rationale"]
    assert factors["policy_conditions"]["source_refs"] == current["source_refs"]
    assert result["counter_factor_ids"] == ["policy_conditions"]
    assert result["dominant_factor_ids"] == ["real_yield", "dollar"]
    assert result["confirmation_factor_ids"] == ["spot_confirmation"]
    assert result["confidence_basis"]["independent_family_count"] == 3
