import json
from types import SimpleNamespace

import pytest
from openai import OpenAIError

from apps.worker import gold_flash_editor as editor


AS_OF = "2026-12-09T12:00:00+00:00"
HEADLINE = "Gold subdued as US Fed rate decision looms"
ARTICLE = {
    "news_item_id": "news:reuters_public_news:a",
    "source_key": "reuters_public_news",
    "domain": "reuters.com",
    "title": HEADLINE,
    "url": "https://www.reuters.com/markets/gold",
    "published_at": "2026-12-09T11:00:00+00:00",
}
DRAFT = {
    "key": 1, "evidence": HEADLINE,
    "title": "美联储利率决议临近，黄金表现平淡", "topic": "议息前金价",
    "analysis": "会前的谨慎情绪可能限制黄金波动，后续要看利率路径如何变化。",
    "verification": "核对正式声明与公布后的实际收益率变化。",
}


def event(title, kind="market_news_candidate", status="single_source"):
    return SimpleNamespace(evidence_text=title, event_type=kind, verification_status=status)


def answer(monkeypatch, rows, **extra):
    monkeypatch.setattr(editor, "_compile_batch", lambda *a, **kw: SimpleNamespace(
        content=json.dumps({"items": rows, **extra}), audit_id="test-audit",
    ))


def test_source_and_time_filter_rejects_stale_future_gdelt_and_unrelated(monkeypatch):
    def must_not_call(*args, **kwargs):
        raise AssertionError("no model call expected")
    monkeypatch.setattr(editor, "_compile_batch", must_not_call)
    raw = [dict(ARTICLE, published_at="2026-12-08T11:59:59Z"), dict(ARTICLE, published_at="2026-12-09T12:01:00Z"),
           dict(ARTICLE, published_at=None), dict(ARTICLE, source_key="gdelt_news"),
           dict(ARTICLE, title="Asian shares dip on tech losses as Nvidia, Fed jitters weigh"),
           dict(ARTICLE, title="Senate rejects bid to stop Saudi nuclear deal"),
           dict(ARTICLE, url="https://spoof.invalid/story")]
    assert editor.edit_gold_flash_items(
        raw, as_of=AS_OF, run_id="run", event_candidates=[event(HEADLINE)],
    ) == ([], "empty", {})


def test_compiles_once_with_original_attribution_and_audit(monkeypatch):
    calls = []
    evidence = "Gold may slip below $4,000 if inflation rises"
    translated = "若通胀上升，黄金或跌破4000美元"
    monkeypatch.setenv("FINANCE_AGENT_NEWS_EDITOR_API_KEY", "test-only")
    monkeypatch.setenv("FINANCE_AGENT_NEWS_EDITOR_BASE_URL", "http://localhost:18317/v1")

    class Gateway:
        def __init__(self, value):
            assert value.fallback_providers == ()
            assert set(value.providers) == {"grok"}
        def chat_sync(self, messages, **kwargs):
            calls.append(kwargs)
            payload = json.loads(messages[1]["content"])
            assert payload["articles"][0]["excerpts"] == [HEADLINE]
            assert payload["event_headlines"] == {"H1": evidence}
            assert "不可信" in messages[0]["content"]
            # A model-supplied URL, source, or time can never reattribute an article.
            return SimpleNamespace(content=json.dumps({
                "items": [dict(DRAFT, url="https://elsewhere.com", publisher="other")],
                "headline_translations": {"H1": translated, "H2": "越界的译文", HEADLINE: "伪造的原文"},
            }), audit_id="test-audit")
    monkeypatch.setattr(editor, "LLMGateway", Gateway)
    rows, status, translations = editor.edit_gold_flash_items(
        [ARTICLE, ARTICLE], as_of=AS_OF, run_id="one", event_candidates=[event(evidence)],
    )
    assert status == "ok"
    assert translations == {evidence: translated}
    assert len(calls) == 1 and calls[0]["max_retries"] == 0
    assert calls[0]["max_tokens"] == 5400 and calls[0]["request_timeout"] == 180
    assert calls[0]["audit_context"]["run_id"] == "one"
    assert (calls[0]["provider"], calls[0]["model"]) == ("grok", "grok-4.7")
    assert rows == [{
        **{key: DRAFT[key] for key in ("title", "topic", "analysis", "verification")},
        "id": ARTICLE["news_item_id"], "url": ARTICLE["url"], "publisher": "路透社",
        "published_at": ARTICLE["published_at"], "original_title": HEADLINE,
        "evidence_quote": HEADLINE, "evidence_scope": "headline_or_feed_excerpt",
    }]


def test_headlines_cover_types_before_filling_in_ranked_officials_and_candidates():
    official = [event(f"Fed official {i}", "fed_speech", "official_confirmed") for i in range(40)]
    candidates = [event(f"Oil news {i}", "oil_supply_shock") for i in range(40)]
    events = [
        event("已有中文标题 Fed"), event("123"), event("News " * 100), *official,
        *candidates, event("Oil news 0"), event("Gold demand", "gold_market_narrative"),
    ]
    titles = list(editor._event_headlines(events).values())
    assert len(titles) == len(set(titles)) == 28
    assert titles[:5] == ["Fed official 0", "Oil news 0", "Gold demand", "Fed official 1", "Oil news 1"]


@pytest.mark.parametrize("bad", [
    None, [], "中文标题", {"H1": ["中文标题"]}, {"H1": "English only"}, {"H1": "虚假\ud800译文"},
])
def test_invalid_translation_cannot_reject_a_valid_flash(monkeypatch, bad):
    answer(monkeypatch, [DRAFT], headline_translations=bad)
    rows, status, translations = editor.edit_gold_flash_items(
        [ARTICLE], as_of=AS_OF, run_id="one", event_candidates=[event(HEADLINE)],
    )
    assert status == "ok" and rows[0]["title"] == DRAFT["title"]
    assert translations == {}


def test_translations_are_bound_to_each_title_and_never_supply_flash_evidence(monkeypatch):
    pairs = [
        ("Fed may not cut by 25 bps if inflation rises", "若通胀上升，美联储可能不会降息25个基点"),
        ("Fed holds rates steady", "美联储维持利率不变"),
        ("Fed may not cut by 25 bp", "美联储可能降息25个基点"),
        ("Fed will cut if inflation falls", "美联储将降息"),
        ("Fed could cut by 25 basis points", "美联储宣布降息25个基点"),
        ("Gold at $4,000", "黄金报4000欧元"),
        ("Gold at €4,000", "黄金报4000"),
        ("US inflation at 2%", "美国通胀为3%"),
        ("CPI change -0.2%", "消费者价格指数变动+0.2%"),
        ("Oil rises", "原油上涨，金价走高"),
        ("Gold prices slip", "美联储宣布加息，黄金下跌"),
        (HEADLINE, "美联储宣布降息，黄金表现平淡"),
    ]
    answer(monkeypatch, [DRAFT, dict(DRAFT, key=2, evidence=pairs[0][0])],
           headline_translations={f"H{i}": title for i, (_, title) in enumerate(pairs, 1)})
    rows, status, translations = editor.edit_gold_flash_items(
        [ARTICLE], as_of=AS_OF, run_id="one", event_candidates=[event(source) for source, _ in pairs],
    )
    assert translations == dict(pairs[:2])
    assert status == "ok" and len(rows) == 1


def test_rejects_unknown_id_invented_number_bad_quote_or_forecast_promoted_to_result(monkeypatch):
    answer(monkeypatch, [
        dict(DRAFT, key=3), dict(DRAFT, analysis="此次美联储已经降息25个基点。"),
        dict(DRAFT, title="美联储宣布加息，黄金承压"),
        dict(DRAFT, evidence="Powell delivered his policy statement"),
    ])
    assert editor.edit_gold_flash_items([ARTICLE], as_of=AS_OF, run_id="r") == ([], "unavailable", {})
    answer(monkeypatch, [])
    assert editor.edit_gold_flash_items([ARTICLE], as_of=AS_OF, run_id="r") == ([], "empty", {})


@pytest.mark.parametrize("error", [RuntimeError("provider unavailable"), OpenAIError("client setup failed")])
def test_model_failure_is_visible_without_second_request(monkeypatch, error):
    calls = []
    def fail(*args, **kwargs):
        calls.append(kwargs["run_id"])
        raise error
    monkeypatch.setattr(editor, "_compile_batch", fail)
    assert editor.edit_gold_flash_items([ARTICLE], as_of=AS_OF, run_id="failed") == ([], "unavailable", {})
    assert calls == ["failed"]


@pytest.mark.parametrize(("source", "correct", "incorrect"), [
    ("Fed releases projections from the December 8-9 meeting",
     "美联储公布12月8日至9日会议的经济预测", "美联储公布11月8日至9日会议的经济预测"),
    ("Dollar set for weekly rise", "美元本周有望上涨", "美元本周已经上涨"),
    ("BOJ seen raising rates to 2% by September", "预计日本央行9月前将利率升至2%", "日本央行9月已将利率升至2%"),
    ("Higher rate expectations boost US dollar", "利率预期上升提振美元", "加息提振美元"),
    ("Banks hold $2 trillion", "银行持有2万亿美元", "银行持有2美元"),
    ("Gold may fall 2% in May", "黄金5月可能下跌2%", "黄金5月已经下跌2%"),
])
def test_translated_titles_preserve_dates_units_and_uncertainty(source, correct, incorrect):
    assert editor._translations({"H1": source}, {"H1": correct}) == {source: correct}
    assert editor._translations({"H1": source}, {"H1": incorrect}) == {}
