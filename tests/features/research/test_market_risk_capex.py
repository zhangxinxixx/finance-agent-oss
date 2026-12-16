from datetime import date

import pytest

from apps.features.research.market_risk_capex import ISSUERS, OCF_TAG, build_capex


WEEK = date(2026, 12, 11)


def _fact(start, end, filed, value):
    return dict(start=start, end=end, filed=filed, val=value, form="10-Q", accn="synthetic-" + filed)


def _companies():
    result = {}
    for issuer, (cik, capex) in ISSUERS.items():
        fields = {}
        for k, tag, v in (("cash_capex", capex, 120), ("operating_cash_flow", OCF_TAG, 100)):
            rows = [_fact("2025-07-01", "2025-09-30", "2025-11-01", 80 if k == "cash_capex" else 160)]
            if issuer == "Microsoft":
                rows.append(_fact("2026-07-01", "2026-09-30", "2026-11-01", v))
            else:
                rows += [
                    _fact("2026-01-01", "2026-06-30", "2026-08-01", 500),
                    _fact("2026-01-01", "2026-09-30", "2026-11-01", 500 + v),
                ]
            fields[k] = dict(cik=cik, taxonomy="us-gaap", tag=tag, units={"USD": rows})
        result[issuer] = fields
    return result


def test_comparable_cash_ratio_and_annual_change_include_four_issuers():
    docs = _companies()
    rows = docs["Amazon"]["cash_capex"]["units"]["USD"]
    rows.append(_fact("2026-01-01", "2026-09-30", "2026-12-12", 5000))
    out = build_capex(docs, week_end=WEEK)
    assert out["status"] == "available" and out["quarter"] == "2026Q3"
    current = out["current"]
    assert (current["cash_capex"], current["operating_cash_flow"]) == (480, 400)
    assert float(current["ratio_pct"]) == 120
    assert float(out["prior_year"]["ratio_pct"]) == 50
    assert float(out["yoy_pct"]) == 50
    assert len(current["companies"]["Amazon"]["inputs"]["cash_capex"]) == 2
    assert len(current["companies"]["Microsoft"]["inputs"]["cash_capex"]) == 1
    assert build_capex(docs, week_end=date(2027, 5, 1))["status"] == "stale"


def test_incomplete_or_unmatched_statement_never_substitutes_an_older_quarter():
    docs = _companies()
    del docs["Meta"]["cash_capex"]["units"]["USD"][1]
    assert build_capex(docs, week_end=WEEK)["status"] == "unavailable"
    del docs["Meta"]
    assert "missing SEC input" in build_capex(docs, week_end=WEEK)["reason"]


def test_do_not_mix_operating_cash_flow_tag_or_same_day_conflicts():
    docs = _companies()
    docs["Microsoft"]["cash_capex"]["tag"] = OCF_TAG
    with pytest.raises(ValueError, match="concept mismatch"):
        build_capex(docs, week_end=WEEK)
    docs = _companies()
    rows = docs["Alphabet"]["operating_cash_flow"]["units"]["USD"]
    rows.append(rows[-1] | {"val": 0})
    with pytest.raises(ValueError, match="conflicting"):
        build_capex(docs, week_end=WEEK)


def test_combined_ratio_is_sum_over_sum_and_negative_denominator_is_not_a_percentage():
    docs = _companies()
    docs["Microsoft"]["operating_cash_flow"]["units"]["USD"][-1]["val"] = -100
    current = build_capex(docs, week_end=WEEK)["current"]
    assert current["companies"]["Microsoft"]["ratio_pct"] is None
    assert float(current["ratio_pct"]) == 240
