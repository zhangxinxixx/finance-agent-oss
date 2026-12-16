from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from apps.analysis.agents.research_synthesis import enrich_research_coordinator
from apps.analysis.agents.schemas import AgentBias, AgentOutput, AgentStatus, DataCategory

def test_context_compaction_preserves_numbers_dates_and_source_urls():
    from copy import deepcopy
    from apps.analysis.agents.research_synthesis import _compact_json

    value = {'price': 4383.12, 'observation_date': '2026-09-10', 'status': 'partial',
             'source_refs': [{'source_url': 'https://fred.stlouisfed.org/series/DFII10', 'raw_path': 'raw/large.json'}],
             'nested': {'value': 2.46, 'method': 'official_TIPS'}}
    before = deepcopy(value)
    compact = _compact_json(value)
    assert value == before
    assert compact['price'] == value['price']
    assert compact['nested'] == value['nested']
    assert compact['observation_date'] == value['observation_date']
    assert compact['status'] == 'partial'
    assert compact['source_urls'] == ['https://fred.stlouisfed.org/series/DFII10']
    assert 'source_refs' not in compact


def _output(*, payload: dict | None = None) -> AgentOutput:
    output = AgentOutput(
        version="1.0",
        agent_name="coordinator_agent",
        module="coordinator",
        snapshot_id="snapshot-v2",
        input_snapshot_ids={"analysis_snapshot": "snapshot-v2"},
        bias=AgentBias.MIXED,
        confidence=0.35,
        key_findings=["规则综合结论"],
        risk_points=["规则风险"],
        watchlist=["后续数据"],
        invalid_conditions=["正式状态链未确认"],
        summary="规则摘要",
        source_refs=[{"source": "fixture", "reference": "fixture:research"}],
        status=AgentStatus.PARTIAL,
        created_at=datetime(2026, 9, 8, tzinfo=timezone.utc),
        data_category=DataCategory.SYSTEM_INFERENCE,
        evidence_items=[
            {
                "factor_id": "real_yield",
                "family": "rates",
                "rationale": "实际利率代理仍是主要机会成本证据",
            },
            {
                "factor_id": "spot_confirmation",
                "family": "price",
                "rationale": "现货结构需要同窗口确认",
            },
        ],
        input_payload=payload
        or {
            "daily_research_assessment": {
                "adjudication": {
                    "factors": [
                        {
                            "factor_id": "real_yield",
                            "family": "rates",
                            "role": "primary",
                            "bias": "bearish",
                            "rationale": "实际利率代理仍是主要机会成本证据",
                        },
                        {
                            "factor_id": "spot_confirmation",
                            "family": "price",
                            "role": "context",
                            "bias": "neutral",
                            "rationale": "现货结构需要同窗口确认",
                        },
                    ]
                }
            }
        },
    )
    from apps.analysis.snapshots.input_validation import prepare_analysis_inputs
    return output.model_copy(update={"input_payload": {**output.input_payload,
        "input_validation": prepare_analysis_inputs(_snapshot())["input_validation"]}})


def _hard_fields(output: AgentOutput) -> dict:
    return {
        "bias": output.bias,
        "confidence": output.confidence,
        "status": output.status,
        "accepted_state_conclusion": output.accepted_state_conclusion,
        "source_refs": output.source_refs,
    }


class _FakeGateway:
    def __init__(self, content: str | None = None, error: Exception | None = None) -> None:
        self.content = content
        self.error = error
        self.calls: list[dict] = []

    def chat_sync(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return {
            "content": self.content,
            "model": "fake-model",
            "provider": "fake-provider",
            "usage": {"total_tokens": 12},
            "latency_ms": 4,
            "audit_id": "audit-fixture",
        }


def _snapshot() -> dict:
    from tests.analysis.test_input_validation import valid_snapshot
    snapshot = valid_snapshot()
    snapshot["gold_workflow"]["evidence_catalog"] = []
    return snapshot


def test_v4_reviewer_downgrades_without_changing_accepted():
    from apps.features.research.macro_causal import QUESTIONS
    snapshot = _snapshot()
    snapshot['gold_workflow']['macro_causal'] = {'schema_version':'gold_macro_causal.v4'}
    response = {'dominant_factor':'利率压力尚需检验', 'counter_evidence':[], 'state_limitations':[],
                'convergence_transition':[], 'evidence_ids':['macro_causal_v4'],
                'macro_answers':{k:'证据不足，保留缺口' for k,_ in QUESTIONS},
                'macro_narrative':{k:'unavailable' for k in ('growth','inflation','labor','fed','treasury','term_premium','fiscal','dollar','liquidity','credit','oil')},
                'dominant_shocks':{'primary':'unavailable','secondary':'unavailable','counter':'unavailable'}}
    calls=[]
    def gateway(**kwargs):
        calls.append(kwargs)
        content = {'checks':[{'id':i,'passed':i!=0,'reason':'test evidence'} for i in range(14)]} if len(calls)==2 else response
        return {'content':json.dumps(content),'audit_id':'v4-test'}
    original=_output()
    result=enrich_research_coordinator(snapshot, original, gateway=gateway)
    assert len(calls)==2
    assert result.confidence == original.confidence*.7
    assert result.accepted_state_conclusion == original.accepted_state_conclusion
    assert result.input_payload['research_synthesis']['macro_review']['status']=='needs_revision'


def _snapshot_with_catalog(*evidence_ids: str) -> dict:
    snapshot = _snapshot()
    snapshot["gold_workflow"]["evidence_catalog"] = [
        {"evidence_id": evidence_id, "family": "research", "rationale": "已校验证据"} for evidence_id in evidence_ids
    ]
    from tests.analysis.test_input_validation import row
    snapshot["daily_research"]["passport"] = [row(symbol=identifier, unit="index") for identifier in evidence_ids]
    return snapshot


@pytest.mark.parametrize("reader", [None, "gold_reader.v3", "gold_reader.v4"])
@pytest.mark.parametrize("trend", ["bullish", "bearish"])
def test_synthesis_keeps_adjudicated_factors_and_scoped_sources_with_full_catalog(reader, trend):
    from apps.analysis.agents.research_context import build_research_assessment
    from apps.analysis.agents.research_synthesis import _build_messages, _build_prompt_payload
    from apps.features.research.workflow import build_gold_workflow
    from tests.analysis.test_research_adjudication import snapshot as evidence_snapshot

    snapshot = evidence_snapshot(trend=trend)
    passport = snapshot["daily_research"]["passport"]
    for row in passport:
        row["unit"] = "fixture"
    passport[0]["symbol"] = "REAL10Y"
    extra_row = passport[-1]
    passport.extend(dict(extra_row, symbol=f"additional-{index}") for index in range(35))
    snapshot["gold_workflow"] = build_gold_workflow(snapshot)
    if reader:
        snapshot["gold_workflow"]["reader_report_version"] = reader
    assessment = build_research_assessment(snapshot)
    output = _output(payload={"daily_research_assessment": assessment}).model_copy(
        update={"snapshot_id": snapshot["snapshot_id"]},
    )
    payload = _build_prompt_payload(snapshot, output)
    catalog = {row["evidence_id"]: row for row in payload["evidence_catalog"]}
    roles = ("candidate", "counterevidence") if trend == "bullish" else ("confirmed_driver", "confirmation")
    for factor_id, role, source in (
        ("real_yield", roles[0], "REAL_10Y"),
        ("dollar", roles[0], "DXY"),
        ("spot_confirmation", roles[1], "XAUUSD_DAILY"),
    ):
        row = catalog[factor_id]
        assert row["adjudication_roles"] == [role]
        assert row["comparison_window"] == "previous_observation"
        assert row["comparison_start_dates"] == ["2026-09-03"]
        assert row["observation_dates"] == ["2026-09-04"]
        assert [payload["source_catalog"][key]["source"] for key in row["source_ids"]] == [source]
    assert catalog["real_yield"]["factor_snapshot_ids"] == {"macro": "macro-test"}
    assert "factor_snapshot_ids" not in catalog["spot_confirmation"]
    assert "区分候选线索 candidate" in _build_messages(payload)[0]["content"]


def test_disabled_marker_does_not_call_gateway_or_change_output() -> None:
    gateway = _FakeGateway(error=RuntimeError("must not be called"))
    output = _output()

    result = enrich_research_coordinator({}, output, gateway)

    assert result == output
    assert gateway.calls == []


def test_multiple_independent_limitations_are_retained_with_a_bounded_output():
    limitations = [
        "正式状态尚未确认",
        "利率窗口早于现货窗口",
        "美元前收日期缺失",
        "资金披露频率不同",
        "融资价格等待更新",
        "期权到期仍需核验",
        "新闻仅摘要的部分保留限制",
        "市场赔率数据不可用",
    ]
    for values, expected in ((limitations, "success"), (limitations + ["额外限制"] * 5, "rule_fallback")):
        content = json.dumps(
            {
                "dominant_factor": "实际利率是主要机会成本",
                "counter_evidence": [],
                "state_limitations": values,
                "convergence_transition": [],
                "evidence_ids": ["real_yield"],
            }
        )
        result = enrich_research_coordinator(_snapshot(), _output(), _FakeGateway(content))
        assert result.input_payload["research_synthesis"]["status"] == expected
        if expected == "success":
            assert result.input_payload["research_synthesis"]["analysis"]["state_limitations"] == limitations


def test_conditional_migration_observations_are_preserved() -> None:
    conditions = [
        "若实际利率与美元继续分化，ETF 单日与周度资金也未统一，且现货仍缺乏完整结构确认，则继续观察区间内消化，而不完成状态迁移。",
        "流动性相关判断需要准备金与财政账户的数量变化、融资利差以及信用价格在较新共同窗口内共同验证；任何单项变化都不足以触发状态迁移。",
    ]
    content = json.dumps(
        {
            "dominant_factor": "实际利率是主要机会成本",
            "counter_evidence": [],
            "state_limitations": [],
            "convergence_transition": conditions,
            "evidence_ids": ["real_yield"],
        }
    )
    result = enrich_research_coordinator(_snapshot(), _output(), _FakeGateway(content))
    assert result.input_payload["research_synthesis"]["status"] == "success"


def test_single_constrained_repair_preserves_hard_fields_and_audits_second_attempt():
    valid = {
        "dominant_factor": "实际利率是主要机会成本",
        "counter_evidence": [],
        "state_limitations": [],
        "convergence_transition": [],
        "evidence_ids": ["real_yield"],
    }
    calls = []

    def gateway(**kwargs):
        calls.append(kwargs)
        value = valid if len(calls) == 2 else {**valid, "evidence_ids": ["unknown"]}
        return {"content": json.dumps(value), "model": "fixture", "provider": "fixture"}

    before = _output()
    result = enrich_research_coordinator(_snapshot(), before, gateway)
    assert len(calls) == 2
    assert calls[1]["audit_context"]["validation_attempt"] == 2
    assert result.input_payload["research_synthesis"]["status"] == "success"
    assert _hard_fields(result) == _hard_fields(before)
    failed = _FakeGateway(json.dumps({**valid, "evidence_ids": ["unknown"]}))
    fallback = enrich_research_coordinator(_snapshot(), before, failed)
    assert len(failed.calls) == 2
    assert fallback.input_payload["research_synthesis"]["status"] == "rule_fallback"


def test_valid_language_layer_preserves_hard_fields_and_uses_default_gateway_config() -> None:
    gateway = _FakeGateway(
        '{"dominant_factor":"实际利率机会成本仍是主导解释",'
        '"counter_evidence":["现货结构尚未与利率窗口对齐"],'
        '"state_limitations":["正式状态依赖已验证前序链"],'
        '"convergence_transition":["等待利率、美元与现货共同确认"],'
        '"evidence_ids":["real_yield","spot_confirmation"]}'
    )
    output = _output()

    result = enrich_research_coordinator(_snapshot(), output, gateway)

    assert _hard_fields(result) == _hard_fields(output)
    assert result.llm_model == "fake-model"
    assert result.input_payload["research_synthesis"]["status"] == "success"
    assert "[MODEL] 主导因素解释：实际利率机会成本仍是主导解释" in result.key_findings
    assert gateway.calls[0]["request_timeout"] == 360
    assert gateway.calls[0]["max_tokens"] == 7800
    assert gateway.calls[0]["max_retries"] == 0
    assert "model" not in gateway.calls[0]
    assert gateway.calls[0]["json_mode"] is True


def test_unknown_evidence_id_falls_back_without_changing_direction() -> None:
    gateway = _FakeGateway(
        '{"dominant_factor":"实际利率是主导解释", "counter_evidence":[], '
        '"state_limitations":[], "convergence_transition":[], '
        '"evidence_ids":["invented_factor"]}'
    )
    output = _output()

    result = enrich_research_coordinator(_snapshot(), output, gateway)

    assert _hard_fields(result) == _hard_fields(output)
    assert result.input_payload["research_synthesis"]["status"] == "rule_fallback"
    assert "rule_fallback" in result.data_quality


def test_unknown_json_field_falls_back_after_one_bounded_repair() -> None:
    content = json.dumps(
        {
            "dominant_factor": "实际利率是主导解释",
            "counter_evidence": [],
            "state_limitations": [],
            "convergence_transition": [],
            "evidence_ids": ["real_yield"],
            "unexpected_field": "不属于研究合成协议",
        },
        ensure_ascii=False,
    )
    gateway = _FakeGateway(content)
    before = _output()
    result = enrich_research_coordinator(_snapshot(), before, gateway)
    assert len(gateway.calls) == 2
    assert result.input_payload["research_synthesis"]["status"] == "rule_fallback"
    assert _hard_fields(result) == _hard_fields(before)


def test_unknown_number_and_independent_model_opinion_are_preserved_with_review_metadata() -> None:
    gateway = _FakeGateway(
        json.dumps(
            {
                "dominant_factor": "我独立判断当前状态 S6 已确认，价格目标 9999 美元仍只是模型假设。",
                "counter_evidence": ["实际利率与美元尚未形成同向确认"],
                "state_limitations": ["候选目标 9999 需要新的市场数据核验"],
                "convergence_transition": ["若现货结构和资金证据共同改善，再重新评估该假设"],
                "evidence_ids": ["real_yield"],
                "independent_assessment": "模型判断可以与系统当前候选状态不同，但不改变正式决策。",
                "module_challenges": ["价格模块的窗口尚未覆盖该独立判断。"],
                "alternative_hypotheses": ["也可能是实际利率压力下的高位再平衡。"],
                "what_would_change_my_mind": ["获得同窗口的价格、美元和资金共振证据。"],
            },
            ensure_ascii=False,
        )
    )
    before = _output()
    result = enrich_research_coordinator(_snapshot(), before, gateway)
    metadata = result.input_payload["research_synthesis"]
    assert metadata["status"] == "success"
    assert metadata["schema_version"] == "research_synthesis.v2"
    assert metadata["proposal_scope"] == "model_inference_not_canonical_decision"
    assert _hard_fields(result) == _hard_fields(before)
    assert metadata["numeric_review"]["status"] == "requires_verification"
    assert any("9999" in mention for mention in metadata["numeric_review"]["unverified_mentions"])
    assert metadata["numeric_review"]["promoted_to_facts"] is False
    assert metadata["analysis"]["independent_assessment"].startswith("模型判断")
    assert metadata["analysis"]["module_challenges"] == ["价格模块的窗口尚未覆盖该独立判断。"]
    assert metadata["analysis"]["alternative_hypotheses"] == ["也可能是实际利率压力下的高位再平衡。"]
    assert metadata["analysis"]["what_would_change_my_mind"] == ["获得同窗口的价格、美元和资金共振证据。"]


def test_valid_catalog_evidence_ids_are_not_limited_by_narrative_list_bound() -> None:
    evidence_ids = ["real_yield", "spot_confirmation", *[f"factor_{index}" for index in range(30)]]
    gateway = _FakeGateway(
        json.dumps(
            {
                "dominant_factor": "实际利率机会成本仍是主导解释",
                "counter_evidence": [],
                "state_limitations": [],
                "convergence_transition": [],
                "evidence_ids": evidence_ids,
            },
            ensure_ascii=False,
        )
    )

    result = enrich_research_coordinator(_snapshot_with_catalog(*evidence_ids), _output(), gateway)

    assert result.input_payload["research_synthesis"]["status"] == "success"
    assert result.input_payload["research_synthesis"]["analysis"]["evidence_ids"] == evidence_ids

    too_many_ids = [f"factor_{index}" for index in range(33)]
    too_many = _FakeGateway(
        json.dumps(
            {
                "dominant_factor": "实际利率机会成本仍是主导解释",
                "counter_evidence": [],
                "state_limitations": [],
                "convergence_transition": [],
                "evidence_ids": too_many_ids,
            },
            ensure_ascii=False,
        )
    )
    rejected = enrich_research_coordinator(_snapshot_with_catalog(*too_many_ids), _output(), too_many)
    assert rejected.input_payload["research_synthesis"]["status"] == "rule_fallback"


def test_state_and_target_hypotheses_are_model_inference_only() -> None:
    before = _output()
    gateway = _FakeGateway(
        json.dumps(
            {
                "dominant_factor": "当前状态 S6 已确认，价格向上",
                "counter_evidence": [],
                "state_limitations": [],
                "convergence_transition": [],
                "evidence_ids": ["real_yield"],
            },
            ensure_ascii=False,
        )
    )

    result = enrich_research_coordinator(_snapshot(), before, gateway)

    assert result.input_payload["research_synthesis"]["status"] == "success"
    assert result.input_payload["research_synthesis"]["proposal_scope"] == "model_inference_not_canonical_decision"
    assert _hard_fields(result) == _hard_fields(before)

    prediction_gateway = _FakeGateway(
        json.dumps(
            {
                "dominant_factor": "价格将上涨",
                "counter_evidence": [],
                "state_limitations": [],
                "convergence_transition": [],
                "evidence_ids": ["real_yield"],
            },
            ensure_ascii=False,
        )
    )
    prediction = enrich_research_coordinator(_snapshot(), before, prediction_gateway)
    assert prediction.input_payload["research_synthesis"]["status"] == "success"
    assert _hard_fields(prediction) == _hard_fields(before)


def test_known_price_target_and_negative_conditional_text_are_model_inference() -> None:
    snapshot = _snapshot_with_catalog("price_structure", "real_yield")
    snapshot["gold_workflow"]["evidence_catalog"][0]["rationale"] = "关键位 4514 已在规则层留痕"
    gateway = _FakeGateway(
        json.dumps(
            {
                "dominant_factor": "价格目标 4514",
                "counter_evidence": [],
                "state_limitations": [],
                "convergence_transition": [],
                "evidence_ids": ["price_structure"],
            },
            ensure_ascii=False,
        )
    )
    result = enrich_research_coordinator(snapshot, _output(), gateway)
    assert result.input_payload["research_synthesis"]["status"] == "success"
    assert result.input_payload["research_synthesis"]["proposal_scope"] == "model_inference_not_canonical_decision"
    assert result.input_payload["research_synthesis"]["analysis"]["dominant_factor"] == "价格目标 4514"

    allowed_gateway = _FakeGateway(
        json.dumps(
            {
                "dominant_factor": "实际利率证据仍是主要解释",
                "counter_evidence": [],
                "state_limitations": ["S6 尚未确认"],
                "convergence_transition": ["若价格与实际利率共同确认，才观察下一状态"],
                "evidence_ids": ["real_yield"],
            },
            ensure_ascii=False,
        )
    )
    allowed = enrich_research_coordinator(_snapshot(), _output(), allowed_gateway)
    assert allowed.input_payload["research_synthesis"]["status"] == "success"


def test_same_clause_condition_prefixes_allow_state_migration_observations() -> None:
    conditions = [
        "若实际利率与美元停止上升，同时价格改善并获得资金回归确认，才观察修复方向的状态迁移。",
        "若实际利率与美元在同一窗口形成压力，价格结构同步转弱并伴随多头继续收缩，才观察压力方向的状态迁移。",
    ]
    for condition in conditions:
        gateway = _FakeGateway(
            json.dumps(
                {
                    "dominant_factor": "实际利率证据仍是主要解释",
                    "counter_evidence": [],
                    "state_limitations": [],
                    "convergence_transition": [condition],
                    "evidence_ids": ["real_yield"],
                },
                ensure_ascii=False,
            )
        )
        result = enrich_research_coordinator(_snapshot(), _output(), gateway)
        assert result.input_payload["research_synthesis"]["status"] == "success"


def test_model_state_opinion_is_retained_even_when_it_disagrees_with_system() -> None:
    claims = [
        "不能确认趋势。当前状态 S6 已确认",
        "当前状态 S6 已确认，但无法预测价格",
    ]
    for claim in claims:
        gateway = _FakeGateway(
            json.dumps(
                {
                    "dominant_factor": claim,
                    "counter_evidence": [],
                    "state_limitations": [],
                    "convergence_transition": [],
                    "evidence_ids": ["real_yield"],
                },
                ensure_ascii=False,
            )
        )
        before = _output()
        result = enrich_research_coordinator(_snapshot(), before, gateway)
        assert result.input_payload["research_synthesis"]["status"] == "success"
        assert result.input_payload["research_synthesis"]["proposal_scope"] == "model_inference_not_canonical_decision"
        assert _hard_fields(result) == _hard_fields(before)


def test_gateway_failure_is_explicit_rule_fallback_and_does_not_expose_error_text() -> None:
    gateway = _FakeGateway(error=RuntimeError("secret-key=do-not-persist"))
    result = enrich_research_coordinator(_snapshot(), _output(), gateway)

    metadata = result.input_payload["research_synthesis"]
    assert metadata["status"] == "rule_fallback"
    assert metadata["failure_reason"] == "RuntimeError"
    assert "secret-key" not in str(result.model_dump(mode="json"))


def test_composite_and_daily_use_distinct_methods_for_the_same_reader_profile():
    from apps.analysis.agents.research_synthesis import _build_messages

    payload = {
        "report_profile": {"version": "gold_reader.v4"},
        "gold_workflow": {"reader_presentation": "gold_reader.research.v1"},
    }
    daily = _build_messages(payload)
    composite = _build_messages({**payload, "composite_report": True})

    assert "黄金宏观日报研究与表达方法" in daily[1]["content"]
    assert "黄金宏观与期权综合研判｜盘前研究" in composite[1]["content"]
    assert "周一可用上周五公报" in composite[1]["content"]
    assert "期权如何改变判断" in composite[1]["content"]
    assert "16 项明细" in composite[1]["content"]
    assert all("14模块" not in entry["content"] and "最多50000字符" not in entry["content"] for entry in composite)
    assert len(composite) == 3
    assert len(daily) == 4


def test_transient_review_retry_composite_check_and_revision_toggle() -> None:
    from apps.analysis.agents.macro_causal_review import review_macro_thesis
    from apps.analysis.agents.research_input import DETAILED_TOPICS
    from apps.analysis.agents.research_quality import quality_contract

    class RateLimitError(RuntimeError):
        pass

    calls = 0

    def transient_review_gateway(**kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RateLimitError("transient 429")
        q_count = len(json.loads(kwargs["messages"][1]["content"])["questions"])
        assert q_count == 18
        return {
            "content": json.dumps({"checks": [{"id": i, "passed": True, "reason": "ok"} for i in range(q_count)]}),
            "audit_id": "rev-retry-ok",
        }

    review = review_macro_thesis(
        gateway=transient_review_gateway,
        analysis={"dominant_factor": "rates", "evidence_ids": []},
        evidence={
            "composite_report": True,
            "research_quality_standard": quality_contract(),
            "gold_workflow": {"reader_report_version": "gold_reader.v4"},
        },
        audit_context={"run_id": "r1"},
        transient_retries=1,
    )
    assert review["status"] == "pass"
    assert review["retry_attempts"] == 1
    assert calls == 2

    snap = _snapshot()
    snap["gold_workflow"]["reader_report_version"] = "gold_reader.v4"
    snap["daily_research"]["passport"] = [
        {"symbol": "US10Y", "label": "10Y", "unit": "%", "value": 4.2, "observation_date": "2026-09-07", "status": "fresh", "lineage_status": "verified", "source_refs": [{"source": "fred"}]},
        {"symbol": "XAUUSD_DAILY", "label": "XAUUSD", "unit": "USD/oz", "value": 2500.0, "observation_date": "2026-09-07", "frequency": "daily", "status": "fresh", "lineage_status": "verified", "source_refs": [{"source": "twelvedata"}]},
    ]
    report_sections = {}
    for t in DETAILED_TOPICS:
        sec = {
            f: "基于当前已核验快照记录的事实说明，用于测试审阅修订控制开关行为。"
            for f in ("judgment", "facts", "transmission", "response", "alternatives", "falsification")
        }
        sec["evidence_ids"] = [f"detailed:{t}"]
        sec["pending"] = ["待下一期完整数据复核并核验传导持续性。"]
        if t == "scenarios":
            sec["paths"] = {
                p: {
                    "macro": "宏观条件按当前口径继续跟踪观察。",
                    "funds": "资金流量仍待下一次正式披露核验。",
                    "price": "价格尚未确认关键结构突破方向。",
                    "region": "观察当前已核验价格结构区间变化。",
                    "trigger": "满足同期限与完整收盘确认后升级。",
                    "invalidation": "核心利率与美元约束反转即告失效。",
                    "window": "未来一至三个交易日窗口持续验证。",
                }
                for p in ("main", "up", "down")
            }
        if t == "observation":
            sec["cards"] = {
                c: {
                    "4H": "4H 方向保持等待结构清晰后再观察。",
                    "1H": "1H 仍受制于前高前低区间震荡约束。",
                    "15m": "15m 主确认尚未出现有效结构闭合。",
                    "invalidation": "若跨周期跌破或收复失守位则撤回。",
                }
                for c in ("flat", "long", "short")
            }
        report_sections[t] = sec

    v4_body = {
        "dominant_factor": "rates pressure",
        "counter_evidence": [],
        "state_limitations": [],
        "convergence_transition": [],
        "evidence_ids": ["real_yield"],
        "report_sections": report_sections,
    }
    rev_calls: list[str] = []

    def no_rev_gateway(**kwargs):
        caller = kwargs["audit_context"]["caller"]
        rev_calls.append(caller)
        if caller == "macro_causal_reviewer":
            q_len = len(json.loads(kwargs["messages"][1]["content"])["questions"])
            assert q_len == 17
            return {"content": json.dumps({"checks": [{"id": i, "passed": i != 0, "reason": "check"} for i in range(q_len)]}), "audit_id": "r-audit"}
        return {"content": json.dumps(v4_body, ensure_ascii=False), "audit_id": "g-audit"}

    res_no_rev = enrich_research_coordinator(
        snap, _output(), gateway=no_rev_gateway, allow_repairs=True, allow_review_revision=False
    )
    assert len(rev_calls) == 2
    assert res_no_rev.input_payload["research_synthesis"]["review_status"] == "needs_revision"

    rev_calls.clear()
    res_with_rev = enrich_research_coordinator(
        snap, _output(), gateway=no_rev_gateway, allow_repairs=False, allow_review_revision=True
    )
    assert len(rev_calls) == 4
    assert res_with_rev.input_payload["research_synthesis"]["macro_review"]["revision_attempts"] == 1


def test_blocked_research_result_preserves_generation_draft_on_review_block(tmp_path) -> None:
    from pathlib import Path
    from apps.worker.composite_analysis_pipeline import blocked_research_result

    draft_text = "完整生成的未过审研究草稿"
    coordinator = _output().model_copy(
        update={
            "llm_model": "gpt-6.2-astra",
            "llm_provider": "cockpit",
            "llm_audit_id": "audit-gen-1",
            "llm_raw_output": json.dumps({"reader_narrative": draft_text}, ensure_ascii=False),
            "input_payload": {
                "research_synthesis": {
                    "status": "quality_blocked",
                    "generation_status": "success",
                    "review_status": "unavailable",
                    "analysis": {"reader_narrative": draft_text},
                    "macro_review": {
                        "status": "unavailable",
                        "reason": "RateLimitError",
                        "audit_id": "audit-rev-1",
                        "retry_attempts": 1,
                    },
                },
                "input_validation": {},
            },
        }
    )
    _, out = blocked_research_result(
        storage_root=tmp_path,
        snapshot={"snapshot_id": "snap-draft", "trade_date": "2026-12-02"},
        run_id="run-draft",
        summaries={},
        reasons=["research_review_not_accepted"],
        agents={"coordinator_agent": coordinator},
    )
    draft_path = Path(out["diagnostic_result"]["generation_draft_path"])
    assert draft_path.name == "generation_draft.json"
    draft_json = json.loads(draft_path.read_text(encoding="utf-8"))
    assert draft_json["is_report"] is False
    assert draft_json["publish_allowed"] is False
    assert draft_json["accepted_authority"] is False
    assert draft_json["analysis"] == {"reader_narrative": draft_text}
    diagnostic = json.loads((draft_path.parent / "research_diagnostic.json").read_text(encoding="utf-8"))
    assert diagnostic["draft_preserved"] is True
    assert diagnostic["review_diagnostics"]["retry_attempts"] == 1
    assert draft_text not in out["agents"]["coordinator_agent"].model_dump_json()

def test_reader_narrative_is_not_limited_by_the_audit_summary_budget():
    from apps.analysis.agents.research_synthesis import _parse_and_validate

    body = "## 一句话结论\n" + "实际利率回落，美元却走强。" * 7000
    obj = dict(dominant_factor="美元", counter_evidence=[], state_limitations=[],
               convergence_transition=[], evidence_ids=[], reader_narrative=body)
    payload = {"gold_workflow": {"reader_presentation": "gold_reader.research.v1"}}
    assert _parse_and_validate(json.dumps(obj), payload)["reader_narrative"] == body
    with pytest.raises(ValueError, match="unknown evidence"):
        _parse_and_validate(json.dumps(dict(obj, evidence_ids=["fabricated"])), payload)
