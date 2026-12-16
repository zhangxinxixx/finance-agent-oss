"""A search hit is not evidence for the search terms."""

import pytest

from apps.collectors.news.base import classify_discovery_headline
from apps.collectors.news.fed_rss import _classify_fed_event
from apps.collectors.news.gdelt import fetch_gdelt_doc_articles
from apps.collectors.news.google_news_rss import _parse_google_news_items
from apps.collectors.news.reuters_public import _parse_reuters_public_items
from apps.features.news.event_candidates import build_event_candidates
from apps.features.news.impact_classifier import build_impact_assessments


@pytest.mark.parametrize("group", ["oil_supply", "fed_inflation", "gold_macro", "middle_east_hormuz"])
def test_same_unrelated_title_cannot_pick_up_search_group_or_direction(group):
    title = "Britain's Burnham heads to G20 with ambitious AI aims"
    url = "https://news.google.com/rss/articles/item"
    feed = (f'<rss><channel><item><title>{title}</title><link>{url}</link>'
            '<source url="https://www.reuters.com">Reuters</source>'
            '<pubDate>Sun, 13 Dec 2026 00:05:55 GMT</pubDate></item></channel></rss>')
    stamp = "2026-12-13T08:02:24+00:00"
    args = dict(query_group=group, query="oil gold Fed", fetched_at=stamp, max_items=1)
    items = [
        *_parse_reuters_public_items(feed_text=feed, **args),
        *_parse_google_news_items(feed_text=feed, **args),
        *fetch_gdelt_doc_articles(payload={"articles": [{"title": title, "url": url}]}, **args),
    ]
    assert len(items) == 3
    for item in items:
        assert item.raw_payload["query_group"] == item.feed_key == group
        assert item.title == title and item.event_type == "market_news_candidate"
    events = build_event_candidates(items, as_of=stamp, preserve_articles=True).event_candidates
    assert events
    for impact in build_impact_assessments(events, as_of=stamp):
        assert impact.impact_path == "market_news_watchlist"
        assert impact.gold_impact == impact.pricing_status == "unknown"


@pytest.mark.parametrize(("title", "expected"), [
    ("BOJ signals confidence in broadening wage gains next year", "market_news_candidate"),
    ("Dollar weakens ahead of Fed meeting", "market_news_candidate"),
    ("Goldman Sachs reports bank profits", "market_news_candidate"),
    ("Oil Market Trading Hours: When Crude Oil Trades", "market_news_candidate"),
    ("US crude production to hit record high", "market_news_candidate"),
    ("Oil supply disruption after pipeline outage", "oil_supply_shock"),
    ("Yen intervention risk rises as USD/JPY trades near key level", "yen_intervention_risk"),
    ("Fed raises rates", "fed_hawkish"),
    ("Fed cuts rates", "fed_dovish"),
    ("黄金价格日内回落", "gold_market_narrative"),
])
def test_search_title_needs_its_own_evidence(title, expected):
    assert classify_discovery_headline(title + " - Gold", "Gold") == expected


def test_fed_press_release_is_not_automatically_a_policy_decision():
    assert _classify_fed_event(feed_key="press_releases", title="Federal Reserve Board issues enforcement actions") == "market_news_candidate"
    assert _classify_fed_event(feed_key="monetary_policy", title="Minutes of the Board's discount rate meetings") == "fed_policy_release"
    assert _classify_fed_event(feed_key="monetary_policy", title="Federal Reserve issues FOMC statement") == "fomc_statement"
