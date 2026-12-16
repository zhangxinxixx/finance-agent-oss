from datetime import UTC, date, datetime
from hashlib import sha256
import json

import pytest

from apps.collectors.research.market_risk import parse_public
from apps.parsers.research.market_risk import breadth, crude_settlements, nasdaq_closes, net_interest
from apps.worker.market_risk_sources import verified_notes


FRIDAY = date(2026, 12, 11)
CUTOFF = datetime(2026, 12, 14, 12, tzinfo=UTC)


def test_market_close_identity_and_exclusion_of_future_and_weekend():
    response = dict(
        status={"rCode": 200},
        data=dict(
            symbol="QQQ",
            tradesTable={
                "rows": [
                    {"date": "12/14/2026", "close": "$999"},
                    {"date": "12/06/2026", "close": "$999"},
                    {"date": "12/11/2026", "close": "$640.57"},
                ]
            },
        ),
    )
    assert nasdaq_closes(json.dumps(response), FRIDAY, "QQQ") == {"QQQ": {"2026-12-11": "640.57"}}
    with pytest.raises(ValueError):
        nasdaq_closes(json.dumps(response), FRIDAY, "SOXX")
    response["data"]["tradesTable"]["rows"].append({"date": "12/11/2026", "close": "$640.58"})
    with pytest.raises(ValueError):
        nasdaq_closes(json.dumps(response), FRIDAY, "QQQ")


def test_breadth_uses_dated_column_and_named_universe():
    html = """<title>S&amp;P 500 Dec 11, 2026</title><table>
    <tr><th>Indicator</th><th>Dec 10</th><th>Dec 11</th></tr>
    <tr><td>% Above 50-Day MA</td><td>23%</td><td>41.6%</td></tr>
    <tr><td>% Above 200-Day MA</td><td>24%</td><td>50.7%</td></tr></table>"""
    assert breadth(html, FRIDAY)["SPX_ABOVE50"]["2026-12-11"] == "41.6"
    with pytest.raises(ValueError):
        breadth(html.replace("S&amp;P 500", "NASDAQ"), FRIDAY)
    with pytest.raises(ValueError):
        breadth(html.replace("50.7%", "123%"), FRIDAY)


def test_oil_contracts_and_mts_use_comparable_periods():
    html = """<title>Energy Edge — After-Market Recap | Friday, December 11, 2026</title>
    <table><tr><td>Contract</td><td>Fri Dec 11</td></tr>
    <tr><td>WTI Jan-27 ($/bbl)</td><td>$80.20</td></tr>
    <tr><td>Brent Feb-27 ($/bbl)</td><td>$84.77</td></tr></table>"""
    assert crude_settlements(html, FRIDAY)["BRENT_SETTLE/2027-02"]["2026-12-11"] == "84.77"
    with pytest.raises(ValueError):
        crude_settlements(html.replace("Jan-27", "Jan-26"), FRIDAY)
    row = dict(
        record_date="2026-11-30",
        table_nbr="9",
        classification_desc="Net Interest",
        line_code_nbr="320",
        record_fiscal_year="2027",
        current_fytd_rcpt_outly_amt="210199000000",
        prior_fytd_rcpt_outly_amt="178724000000",
    )
    out = net_interest(json.dumps({"data": [row]}), FRIDAY)
    assert out["NET_INTEREST"]["2026-11-30"] == "210.199"
    assert out["PRIOR_NET_INTEREST"]["2026-11-30"] == "178.724"
    with pytest.raises(ValueError):
        net_interest(json.dumps({"data": [row | {"record_fiscal_year": "2026"}]}), FRIDAY)


def test_replayed_fred_capture_scales_only_once_and_preserves_missing_sources(tmp_path):
    key = "WREPO"
    raw = json.dumps(
        dict(observations=[{"date": "2026-12-09", "value": "163"}, {"date": "2026-12-16", "value": "9000"}])
    ).encode()
    path = tmp_path / "raw/macro/fred/2026-12-14/WREPO-test.json"
    path.parent.mkdir(parents=True)
    path.write_bytes(raw)
    ref = dict(
        raw_path=str(path.relative_to(tmp_path)),
        sha256=sha256(raw).hexdigest(),
        url=f"https://fred.stlouisfed.org/series/{key}",
        retrieved_at="2026-12-14T08:00:00+00:00",
    )
    capture = dict(week_end=str(FRIDAY), receipts={key: ref}, gaps=[])
    report = parse_public(capture, tmp_path, FRIDAY, CUTOFF)
    assert report["series"] == {"H41_REPO": {"2026-12-09": "0.163"}}
    assert report["gaps"] and report["capex"]["status"] == "unavailable"
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="hash mismatch"):
        parse_public(capture, tmp_path, FRIDAY, CUTOFF)


def test_reviewed_evidence_is_local_hash_bound_and_cannot_predate_its_publication(tmp_path):
    path = tmp_path / "reviewed.json"
    original = b"a reviewed note"
    digest = sha256(original).hexdigest()
    (tmp_path / digest).write_bytes(original)
    item = dict(
        key="ref",
        kind="official",
        label="official release",
        date="2026-12-10",
        fact="source fact",
        url="https://example.test/release",
        sha256=digest,
        retrieved_at="2026-12-14T08:00:00+00:00",
    )

    def read(change):
        path.write_text(json.dumps(dict(week_end=str(FRIDAY), items=[item | change])))
        return verified_notes(path, FRIDAY, CUTOFF, tmp_path, write=True)

    assert (tmp_path / read({})[0]["raw_path"]).read_bytes() == original
    for change in ({"date": "2026-12-15"}, {"url": "file:///tmp/example"}, {"retrieved_at": "2026-12-14T13:00:00Z"}):
        with pytest.raises(ValueError):
            read(change)
