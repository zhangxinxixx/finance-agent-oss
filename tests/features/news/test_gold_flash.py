from datetime import datetime

import pytest

from apps.features.news.gold_flash import build_gold_flash_items, flash_source

AS_OF = "2026-12-09T05:00:00+00:00"


def _article(title: str, **overrides: object) -> dict:
    return {
        "title": title,
        "source_key": "google_news_rss",
        "domain": "www.cls.cn",
        "url": "https://news.google.com/rss/articles/feed_item",
        "published_at": "2026-12-09T09:35:00+08:00",
        "raw_payload": {"publisher": "财联社"},
        "duplicate_key": "article-id",
        **overrides,
    }


def test_directional_chinese_facts_retain_publication_and_verification() -> None:
    title = "全球最大的黄金ETF SPDR Gold Trust持仓较前日减少1.42吨"
    item = _article(title + " - 财联社")
    [card] = build_gold_flash_items([item], as_of=AS_OF)
    assert card["title"] == title
    assert card["published_at"] == "2026-12-09T01:35:00+00:00"
    assert card["id"] == "article-id"
    assert card["publisher"] == "财联社"
    assert card["url"] == item["url"]
    assert "减仓" in card["analysis"]
    assert "发行人" in card["verification"]


@pytest.mark.parametrize("title", [
    "金价反弹，水贝金饰品变现走红", "券商预计金价突破4000美元", "今日金价为何上涨？",
    "美联储决议前亚洲科技股普跌", "美国参议院否决阻止沙特核协议的议案", "美联储主席发表讲话",
    "黄金ETF融资买入2578.82万元", "Gold rebounds before Fed announcement - Reuters",
])
def test_promotion_predictions_unrelated_and_untranslated_titles_are_excluded(title: str) -> None:
    assert build_gold_flash_items([_article(title)], as_of=AS_OF) == []


@pytest.mark.parametrize("overrides", [
    {"published_at": "2026-12-08T04:59:59Z"}, {"published_at": "2026-12-09T05:00:01Z"},
    {"published_at": "2026-12-09T04:00:00"}, {"published_at": None}, {"source_key": "gdelt_news"},
    {"fetched_at": "2026-12-09T05:03:00Z"},
    {"domain": "cls.cn.example.com"}, {"url": "javascript:alert(1)"}, {"url": "https://example.com/story"},
    {"url": "http://[broken/url"}, {"url": "https://www.cls.cn/"},
])
def test_only_attributable_dated_articles_enter_the_current_feed(overrides: dict) -> None:
    assert build_gold_flash_items([_article("现货黄金快速拉升，盘中突破3770美元/盎司", **overrides)], as_of=AS_OF) == []


def test_reposts_collapse_and_english_source_remains_available_for_editorial_processing() -> None:
    first = _article("金价在美联储决议前于3800美元下方盘整 - 财联社")
    second = _article("金价在美联储决议前于3800美元下方盘整 - 第一财经", duplicate_key="other", domain="yicai.com",
                      url="https://www.yicai.com/news/other", raw_payload={"publisher": "第一财经"})
    assert len(build_gold_flash_items([first, second], as_of=AS_OF)) == 1
    english = _article("Gold steady before Fed decision - Reuters", raw_payload={"publisher": "Reuters"},
                       domain="reuters.com")
    assert flash_source(english, cutoff=datetime.fromisoformat(AS_OF)) == {
        "id": "article-id", "original_title": "Gold steady before Fed decision", "publisher": "路透社",
        "published_at": "2026-12-09T01:35:00+00:00", "url": english["url"],
    }


def test_rate_channel_follows_the_specific_subject_and_does_not_assume_gold_return() -> None:
    [card] = build_gold_flash_items([_article("美元指数回落，黄金上涨")], as_of=AS_OF)
    assert card["topic"] == "美元指数"
    assert "美元回落" in card["analysis"]
    assert "实际收益率" in card["verification"]
