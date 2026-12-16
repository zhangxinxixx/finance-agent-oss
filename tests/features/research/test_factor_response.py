from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from xml.etree import ElementTree

from apps.features.research.factor_response import bound_factor_study, compact_factor_study, compare_factor, study_digest
from apps.renderer.markdown.factor_response import factor_chart_name, factor_report_appendix


def series():
    day = date(2026, 8, 3)
    gold, factor = {day: 3500.0}, {day: 4.0}
    for i in range(70):
        last = day
        day += timedelta(days=1)
        while day.weekday() >= 5:
            day += timedelta(days=1)
        move = (i % 5 - 2) or 0.5
        factor[day] = factor[last] + move / 100
        gold[day] = gold[last] * (1 - move / 1000)
    return gold, factor


def compare(gold, factor, **kwargs):
    return compare_factor(gold, factor, key="rate", label="收益率", family="利率",
                          change_unit="bp", source="fixture", **kwargs)


def test_pairs_changes_with_the_same_start_and_end_and_counts_following_observed_bar():
    gold, rates = series()
    missing = sorted(gold)[-9]
    del rates[missing]
    after_missing = sorted(gold)[-8]
    row = compare(gold, rates)
    assert row["window20"] == {"pairs": 18, "window": 20, "min_pairs": 15, "r": -1.0}
    assert row["window60"]["pairs"] == 58 and row["window60"]["r"] == -1.0
    assert not {missing.isoformat(), after_missing.isoformat()} & {p["end"] for p in row["points"]}
    assert row["after_factor_turn"]["down"]["observed"] > 0
    assert row["next_gold_baseline"]["observed"] >= sum(x["observed"] for x in row["after_factor_turn"].values())
    assert compare(gold, {t: 2 for t in rates})["window20"]["r"] is None
    assert compare(gold, dict(list(rates.items())[-7:]))["window60"]["r"] is None


def test_intraday_gaps_and_unobserved_next_response_are_excluded():
    step = timedelta(minutes=15)
    end = datetime(2026, 12, 11, 6, tzinfo=UTC)
    times = [end + i * step for i in range(5)]
    gold = dict(zip(times, [100, 101, 102, 101, 103]))
    factor = dict(zip(times, [4, 4.1, 4.0, 4.2, 4.0]))
    row = compare(gold, factor, step=step)
    assert row["after_factor_turn"]["down"] == {"observed": 1, "gold_up_next": 0, "gold_down_next": 1}
    del gold[times[2]]
    row = compare(gold, factor, step=step)
    assert [p["end"] for p in row["points"]] == [times[1].isoformat(), times[4].isoformat()]
    assert row["after_factor_turn"]["down"]["observed"] == 0


def test_frozen_chart_and_model_use_the_same_pairs_and_cutoff():
    row = compare(*series())
    study = {"schema_version": "gold_factor_study.v1", "as_of": "2026-12-11T04:00:00+00:00",
             "daily": [row], "intraday": [], "lineage": {}}
    snapshot = {"snapshot_time": study["as_of"], "gold_factor_study": study,
                "input_snapshot_ids": {"gold_factor_study": study_digest(study)}}
    assert bound_factor_study(snapshot) is study
    compact = compact_factor_study(study)["daily"][0]
    assert compact["window60"] == row["window60"] and "points" not in compact
    markdown, svg = factor_report_appendix(study)
    assert factor_chart_name(svg) in markdown and "-1.000（60）" in markdown
    assert len(ElementTree.fromstring(svg).findall("{http://www.w3.org/2000/svg}circle")) == 60
    dated = {**study, "turn_watch": {"as_of": study["as_of"], "levels": [], "last_close_at": None}}
    new_md, new_chart = factor_report_appendix(dated)
    assert "按日期对齐" in new_md and factor_chart_name(new_chart) in new_md
    assert row["points"][-20]["end"] in new_chart and row["points"][-1]["end"] in new_chart
    assert "因子变化（±" in new_chart and "黄金变化（±" in new_chart
    assert "按日期对齐" not in markdown
    changed = deepcopy(snapshot)
    changed["gold_factor_study"]["daily"][0]["points"][0]["gold_pct"] = 99
    assert bound_factor_study(changed) is None
    assert bound_factor_study({**snapshot, "snapshot_time": "2026-12-11T05:00:00Z"}) is None
