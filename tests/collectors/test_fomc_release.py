from datetime import UTC, date, datetime, timedelta
import hashlib

import httpx
import pymupdf
import pytest

from apps.collectors.macro import fomc_release as fed

DAY = date(2025, 12, 10)
DECISION = datetime(2025, 12, 10, 19, tzinfo=UTC)
PRESS = DECISION + timedelta(minutes=30)
BASE = "https://www.federalreserve.gov"
STATEMENT = f"{BASE}/newsevents/pressreleases/monetary20251210a.htm"
SEP = f"{BASE}/monetarypolicy/fomcprojtabl20251210.htm"
PRESS_PAGE = f"{BASE}/monetarypolicy/fomcpresconf20251210.htm"
PDF = f"{BASE}/mediacenter/files/FOMCpresconf20251210.pdf"

ST_HTML = """<div id="article"><p class="article__time">December 10, 2025</p>
<h3 class="title">Federal Reserve issues FOMC statement</h3>
<p>The Committee decided to lower the target range for the federal funds rate by 1/4
percentage point to 3-1/2 to 3-3/4 percent.</p>
<p>Voting against the action was a member who would have preferred 3 to 3-1/4 percent.</p></div>"""
SEP_HTML = """<h3>December 10, 2025: FOMC Projections materials, accessible version</h3>
<table aria-labelledby="xt1 xt1p1b"><thead><tr><th>Variable</th><th id="m">Median<sup>1</sup></th>
<th id="c">Central Tendency</th></tr><tr><th id="y1" headers="m">2025</th><th id="y2" headers="m">2026</th>
<th id="cy1" headers="c">2025</th></tr></thead><tbody>
<tr><th>Federal funds rate</th><td headers="m y1">3.6</td><td headers="m y2">3.4</td><td headers="c cy1">9.5</td></tr>
<tr><th>September projection</th><td headers="m y1">8.5</td><td headers="m y2">8.6</td></tr></tbody></table>"""
PRESS_HTML = '<div id="article"><h3>December 9-10, 2025 FOMC Meeting</h3><iframe src="/video"></iframe>{}</div>'
PDF_LINK = f'<a href="{PDF}">Press Conference Transcript (PDF)</a>'


def _transport(monkeypatch, pages):
    visited = []
    def reply(request):
        url = str(request.url)
        visited.append(url)
        body = pages.get(url, 404) if url == fed.FOMC_CALENDAR_URL else pages[url]
        return httpx.Response(body if isinstance(body, int) else 200, content=None if isinstance(body, int) else body)
    client = httpx.Client(transport=httpx.MockTransport(reply))
    monkeypatch.setattr(fed.httpx, "Client", lambda **kwargs: client)
    return visited


def _collect(tmp_path, as_of):
    return fed.collect_fomc_release(meeting_date=DAY, decision_at=DECISION, press_at=PRESS,
                                    as_of=as_of, storage_root=tmp_path)


def test_no_requests_before_release(tmp_path, monkeypatch):
    visited = _transport(monkeypatch, {})
    result = _collect(tmp_path, DECISION - timedelta(seconds=1))
    assert visited == [fed.FOMC_CALENDAR_URL]
    assert all(result[key]["status"] == "scheduled" for key in ("statement", "projections", "press_conference"))
    assert not (tmp_path / "raw").exists()


def test_decision_window_uses_this_statement_and_current_medians(tmp_path, monkeypatch):
    visited = _transport(monkeypatch, {STATEMENT: ST_HTML, SEP: SEP_HTML})
    result = _collect(tmp_path, DECISION)
    assert visited == [STATEMENT, SEP, fed.FOMC_CALENDAR_URL]
    assert result["press_conference"]["status"] == "scheduled"
    st = result["statement"]
    assert (st["target_lower"], st["target_upper"]) == (3.5, 3.75)
    assert (tmp_path / st["raw_ref"]).read_bytes() == ST_HTML.encode()
    assert hashlib.sha256(ST_HTML.encode()).hexdigest() == st["sha256"]
    assert result["projections"]["medians"] == {"2025": 3.6, "2026": 3.4}


@pytest.mark.parametrize("stamp", ["December 09, 2026", "December 9, 2026"])
def test_statement_preserves_single_digit_meeting_identity(stamp):
    soup = fed.BeautifulSoup(ST_HTML.replace("December 10, 2025", stamp), "html.parser")
    assert fed._statement(soup, date(2026, 12, 9))["target_upper"] == 3.75
    with pytest.raises(ValueError, match="日期"):
        fed._statement(soup, date(2026, 12, 10))


def test_unverified_scheduled_pages_cannot_establish_releases(tmp_path, monkeypatch):
    visited = _transport(monkeypatch, {STATEMENT: ST_HTML.replace("December 10", "October 29"),
                                      SEP: 404, PRESS_PAGE: PRESS_HTML.format("")})
    result = _collect(tmp_path, PRESS)
    assert len(visited) == 4
    assert result["statement"]["status"] == "unavailable" and "target_lower" not in result["statement"]
    assert result["projections"]["status"] == "pending"
    assert result["press_conference"]["status"] == "pending" and "quote" not in result["press_conference"]


@pytest.mark.parametrize(("day_label", "status"), [("December 10, 2025", "available"), ("October 29, 2025", "unavailable")])
def test_dated_official_transcript_required(tmp_path, monkeypatch, day_label, status):
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((28, 38), f"{day_label}\nTranscript of Chair Powell's Press Conference\n"
                                   "CHAIR POWELL. Good afternoon. Inflation remains somewhat elevated.")
        content = document.tobytes()
    visited = _transport(monkeypatch, {STATEMENT: ST_HTML, SEP: 504, PRESS_PAGE: PRESS_HTML.format(PDF_LINK), PDF: content})
    result = _collect(tmp_path, PRESS)
    assert visited == [STATEMENT, SEP, PRESS_PAGE, PDF, fed.FOMC_CALENDAR_URL]
    assert result["projections"]["status"] == "unavailable"
    press = result["press_conference"]
    assert press["status"] == status
    if status == "available":
        assert press["quote"] == "Inflation remains somewhat elevated."
        assert press["landing_page"]["url"] == PRESS_PAGE
        assert (tmp_path / press["raw_ref"]).read_bytes() == content
    else:
        assert "quote" not in press


def test_dynamic_transcript_link_only_sets_available_when_dated_pdf_exists(tmp_path, monkeypatch):
    page = PRESS_HTML.format('<script>video.mediainfo.custom_fields["transcriptlinkurl"];</script>')
    visited = _transport(monkeypatch, {STATEMENT: ST_HTML, SEP: SEP_HTML, PRESS_PAGE: page, PDF: 404})
    press = _collect(tmp_path, PRESS)["press_conference"]
    assert visited[-2] == PDF
    assert press["url"] == PDF and press["status"] == "pending"
    assert press["landing_page"]["raw_ref"] and "raw_ref" not in press


def test_prior_projection_uses_latest_linked_earlier_sep_and_reuses_validated_raw(tmp_path, monkeypatch):
    day = date(2025, 9, 17)
    url = BASE + "/monetarypolicy/fomcprojtabl20250917.htm"
    entries = [("September", "16-17*", "20250917"), ("December", "9-10*", "20251210")]
    calendar = "<h4>2025 FOMC Meetings</h4>" + "".join(
        f'<div class="row fomc-meeting"><div class="fomc-meeting__month">{month}</div>'
        f'<div class="fomc-meeting__date">{days}</div><a href="/monetarypolicy/fomcprojtabl{key}.htm">HTML</a></div>'
        for month, days, key in entries)
    prior = SEP_HTML.replace("December 10", "September 17") + "<p>For release at 2:00 p.m., EDT, September 17, 2025</p>"
    pages = {fed.FOMC_CALENDAR_URL: calendar, url: prior}
    original = httpx.Client
    visited = _transport(monkeypatch, pages)
    result = _collect(tmp_path, DECISION - timedelta(hours=1))["prior_projections"]
    assert visited == [fed.FOMC_CALENDAR_URL, url]
    assert (result["meeting_date"], result["published_at"]) == (day.isoformat(), "2025-09-17T18:00:00+00:00")
    assert result["medians"] == {"2025": 3.6, "2026": 3.4}

    monkeypatch.setattr(fed.httpx, "Client", original)
    visited = _transport(monkeypatch, {fed.FOMC_CALENDAR_URL: calendar})
    with fed.httpx.Client() as client:
        cached = fed._prior_projections(client, DAY, datetime.now(UTC) + timedelta(seconds=1), tmp_path)
    assert visited == [fed.FOMC_CALENDAR_URL]
    assert cached["sha256"] == result["sha256"] and cached["fetched_at"] == result["fetched_at"]


def test_same_sep_table_binds_prior_round_by_indicator_and_median_header():
    soup = fed.BeautifulSoup(
        """<table aria-labelledby="xt1"><thead><tr><th id="m">Median<sup>1</sup></th>
        <th id="y" headers="m">2027</th><th id="c">Central tendency</th></tr></thead><tbody>
        <tr><th id="p">Core PCE inflation<sup>4</sup></th><td headers="m p y">2.7</td></tr>
        <tr><th id="p2" headers="p">September projection</th><td headers="m p p2 y">2.5</td></tr>
        <tr><th id="f">Federal funds rate</th><td headers="m y f">4.6</td><td headers="c y f">9.0</td></tr>
        <tr><th id="f2" headers="f">September projection</th><td headers="m y f f2">4.1</td></tr>
        </tbody></table>""", "html.parser")
    result = fed.projection_revisions(soup, date(2026, 12, 9))
    assert result["Federal funds rate"] == {"current": {"2027": 4.6}, "September projection": {"2027": 4.1}}
    assert result["Core PCE inflation"]["September projection"]["2027"] == 2.5
