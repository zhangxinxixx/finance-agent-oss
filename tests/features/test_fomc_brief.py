from copy import deepcopy

import pytest

from apps.features.macro.fomc_brief import build_fomc_brief


MEETING = "2026-12-09"
DECISION = "2026-12-09T19:00:00+00:00"
PRESS = "2026-12-09T19:30:00+00:00"
BEFORE = "2026-12-09T18:50:00+00:00"
BINS = [
    {"target_low": 3.75, "target_high": 4, "probability": 0.0},
    {"target_low": 4, "target_high": 4.25, "probability": 0.95},
    {"target_low": 4.25, "target_high": 4.5, "probability": 0.05},
]


def view():
    return {"snapshot_id": "market-capture", "official_policy": {"status": "available", "lower": 3.75, "upper": 4},
            "source_health": {"status": "fresh", "actionable": True,
                              "collected_at": "2026-12-09T18:46:00Z", "allowed_staleness_seconds": 3600},
            "next_meeting": {"meeting_date": MEETING, "source_as_of": "2026-12-09T18:45:00Z", "bins": deepcopy(BINS)},
            "source_refs": [{"source_url": "https://www.cmegroup.com/markets/interest-rates/cme-fedwatch-tool.html"}]}


def build(*, fedwatch=None, cutoff=BEFORE, official=None, premeeting=None):
    return build_fomc_brief(meeting_date=MEETING, decision_at=DECISION, press_at=PRESS, as_of=cutoff,
                           fedwatch=view() if fedwatch is None else fedwatch, official=official or {}, market={},
                           premeeting=premeeting)


def test_premeeting_prices_have_source_time_modal_outcome_and_zero_bin():
    study = build(official={"statement": {"status": "available", "target_lower": 4, "target_upper": 4.25}})
    assert study["phase"] == "premeeting" and study["result"]["status"] == "scheduled"
    assert study["official"]["statement"]["status"] == "scheduled"
    assert study["pricing"]["status"] == "fresh"
    assert study["pricing"]["bins"][0]["probability"] == 0
    assert [b["change_bp"] for b in study["pricing"]["bins"]] == [0, 25, 50]
    assert study["pricing"]["expected_midpoint_pct"] == pytest.approx(4.1375)
    assert study["pricing"]["modal_bins"][0]["probability"] == .95
    assert all(s["gold_channel"] and s["check"] for s in study["scenarios"])


def test_published_result_uses_frozen_pre_scenarios_even_if_latest_is_next_meeting():
    baseline = build()
    latest = view()
    latest["next_meeting"]["meeting_date"] = "2027-01-27"
    official = {"statement": {"status": "available", "target_lower": 4., "target_upper": 4.25,
                              "url": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm"},
                "press_conference": {"status": "available", "summary": "未来讲话"}}
    post = build(fedwatch=latest, cutoff=DECISION, official=official, premeeting=baseline)
    assert post["phase"] == "statement"
    assert post["pricing"]["snapshot_id"] == "market-capture"
    assert post["scenarios"] == baseline["scenarios"]
    assert post["result"]["surprise_bp"] == pytest.approx(-1.25)
    assert post["result"]["matched_bin_probability"] == .95
    assert post["official"]["press_conference"]["status"] == "scheduled"
    assert "未来讲话" not in str(post)


def test_stale_fedwatch_is_only_historical_and_cannot_quantify_an_actual_surprise():
    stale = view()
    stale["source_health"].update(status="stale", actionable=False)
    baseline = build(fedwatch=stale)
    assert baseline["pricing"]["status"] == "stale" and "历史" in baseline["headline"]
    official = {"statement": {"status": "available", "target_lower": 4.25, "target_upper": 4.5}}
    post = build(cutoff=PRESS, premeeting=baseline, official=official)
    assert post["phase"] == "press_conference"
    assert post["result"]["target_lower"] == 4.25 and post["result"]["surprise_bp"] is None


def test_valid_at_publication_of_premeeting_brief_can_still_expire_before_decision():
    f = view()
    f["source_health"]["allowed_staleness_seconds"] = 450
    baseline = build(fedwatch=f)
    assert baseline["pricing"]["status"] == "fresh"
    post = build(cutoff=DECISION, premeeting=baseline)
    assert post["pricing"]["status"] == "stale" and post["pricing"]["reason"] == "expired_before_decision"
    assert baseline["pricing"]["status"] == "fresh"


@pytest.mark.parametrize(("section", "key", "bad"), [
    ("next_meeting", "meeting_date", "2027-01-27"),
    ("next_meeting", "source_as_of", DECISION),
    ("source_health", "collected_at", DECISION),
    ("next_meeting", "source_as_of", "2026-12-09T18:42:00"),
    ("next_meeting", "bins", [{"target_low": 4., "target_high": 4.25, "probability": .4}]),
    ("next_meeting", "bins", [{**BINS[1], "probability": .5}, {**BINS[1], "probability": .5}]),
])
def test_ineligible_data_yields_source_gap_and_qualitative_scenarios(section, key, bad):
    f = view()
    f[section][key] = bad
    study = build(fedwatch=f)
    assert study["pricing"]["status"] == "unavailable" and not study["pricing"]["bins"]
    assert len(study["scenarios"]) == 4


def test_no_anchor_for_other_meeting_or_postrelease_edition():
    previous = build()
    for update in [{"meeting_date": "2026-10-28"}, {"as_of": DECISION}, {"phase": "statement"}]:
        post = build(cutoff=PRESS, premeeting={**previous, **update})
        assert post["pricing"]["status"] == "unavailable"


def test_release_fetched_after_cutoff_is_pending():
    official = {"statement": {"status": "available", "fetched_at": "2026-12-09T19:05:00Z",
                              "target_lower": 4., "target_upper": 4.25}}
    study = build(cutoff=DECISION, official=official)
    assert study["official"]["statement"]["status"] == "pending"
    assert study["result"]["target_lower"] is None


def test_assessment_uses_aligned_rate_directions_and_preserves_observation_dates():
    obs = [
        {"key": "US02Y", "label": "2年期美债", "value": 4.2, "unit": "%", "observed_at": "2026-12-08", "previous_date": "2026-12-07", "daily_change": .04},
        {"key": "REAL10Y", "label": "10年期实际利率", "value": 2.5, "unit": "%", "observed_at": "2026-12-08", "previous_date": "2026-12-07", "daily_change": -.02},
        {"key": "CORE_PCE_MOM", "label": "核心PCE月率", "value": .3, "unit": "%", "observed_at": "2026-10-01"},
        {"key": "DXY", "label": "未来美元点位", "value": 99, "unit": "index", "observed_at": "2026-12-10"},
    ]
    def paragraphs():
        study = build_fomc_brief(meeting_date=MEETING, decision_at=DECISION, press_at=PRESS, as_of=BEFORE,
                                 fedwatch=view(), official={}, market={"observations": obs})
        return " ".join(study["assessment"])
    text = paragraphs()
    assert "95.0%" in text and "5.0%" in text and "方向相反" in text
    assert "0.3%（2026-10-01）" in text and "未来美元点位" not in text
    obs[1]["observed_at"] = "2026-12-07"
    assert "方向相反" not in paragraphs() and "2026-12-07" in paragraphs()


def test_dots_compare_matching_calendar_years_and_keep_frozen_prior():
    prior = {"meeting_date": "2026-09-16", "status": "available", "medians": {"2026": 4.1, "2027": 4.1, "longer_run": 3}}
    current = {"status": "available", "medians": {"2026": 4.1, "2027": 4.4, "2028": 4.2}}
    before = build(official={"prior_projections": prior, "projections": current})
    assert before["projection_comparison"]["years"][1] == {"year": "2027", "prior_pct": 4.1, "current_pct": None, "change_bp": None}
    assert "2027 年末 4.1%" in " ".join(before["assessment"])
    after = build(cutoff=PRESS, premeeting=before,
                  official={"prior_projections": {**prior, "medians": {"2027": 3.9}}, "projections": current})
    assert [r["change_bp"] for r in after["projection_comparison"]["years"]] == [0.0, 30.0]
    assert "2027 年末由 4.1% 至 4.4%（+30 个基点）" in " ".join(after["assessment"])


def test_prior_projection_cannot_be_same_meeting_and_missing_year_is_not_zero():
    invalid = {"meeting_date": MEETING, "status": "available", "medians": {"2026": 4.1}}
    result = build(cutoff=PRESS, official={"prior_projections": invalid,
                                          "projections": {"status": "available", "medians": {"2027": 4.4}}})
    assert all(r["prior_pct"] is None and r["change_bp"] is None for r in result["projection_comparison"]["years"])
    assert result["projection_comparison"]["years"][0]["current_pct"] is None
