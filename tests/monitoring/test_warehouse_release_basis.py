from datetime import UTC, datetime, timedelta
import json
from types import SimpleNamespace

import pytest

from apps.monitoring import warehouse_release_basis as basis


@pytest.mark.parametrize("recovers", [True, False])
def test_friday_failed_publication_is_rechecked_once_without_erasing_history(tmp_path, monkeypatch, recovers):
    fri = datetime(2026, 12, 11, 15, tzinfo=UTC)
    directory = tmp_path / "monitoring/warehouse_freshness/official_release_checks/2026-12-11/after"
    directory.mkdir(parents=True)
    first = {"status": "unavailable", "reason": "HTTPError", "checked_at": fri.isoformat()}
    for symbol, control in (("CPIAUCSL", first), ("PCEPI", {**first, "reason": "ValueError"})):
        (directory / f"{symbol}.json").write_text(json.dumps(control))
    calls = []

    def retry(get):
        calls.append(1)
        if not recovers:
            raise basis.requests.ReadTimeout()
        return {"period": "2026-11-01", "value": "337.196"}

    monkeypatch.setattr(basis, "_bls", retry)
    monkeypatch.setattr(basis, "_bea", lambda get: pytest.fail("schema errors are not network failures"))
    assert basis.release_controls(tmp_path, fri + timedelta(minutes=29))["CPIAUCSL"] == first
    assert not calls
    sunday = fri + timedelta(days=2)
    control = basis.release_controls(tmp_path, sunday)["CPIAUCSL"]
    assert control["status"] == ("available" if recovers else "unavailable")
    assert basis.release_controls(tmp_path, sunday + timedelta(hours=1))["CPIAUCSL"] == control
    assert len(calls) == 1
    assert json.loads((directory / "CPIAUCSL.json").read_text()) == first


def test_installed_calendar_keeps_timezone_and_minute_stride(monkeypatch):
    fixed = "Mon..Fri *-*-* 08:26:30 Asia/Shanghai"
    periodic = "Mon..Fri *-*-* 00..16:01/15:30 America/New_York"

    def output(args, **kw):
        if args[0] == "systemctl":
            return f"{{ OnCalendar={fixed} ; next_elapse=x }}\n{{ OnCalendar={periodic} ; next_elapse=y }}"
        if fixed in args:
            assert "--iterations=10" in args
            return "Next elapse: Thu 2026-12-10 00:26:30 UTC"
        assert periodic in args and "--iterations=770" in args
        return "Iteration #2: Thu 2026-12-10 14:46:30 UTC\nIteration #3: Thu 2026-12-10 15:01:30 UTC"

    monkeypatch.setattr(basis.subprocess, "check_output", output)
    now = datetime(2026, 12, 10, 14, 50, tzinfo=UTC)
    assert [d.isoformat() for d in basis.installed_dispatches(now)] == [
        "2026-12-10T14:46:30+00:00",
        "2026-12-10T00:26:30+00:00",
    ]


def test_bls_uses_the_declared_latest_observation():
    data = {
        "status": "REQUEST_SUCCEEDED",
        "Results": {
            "series": [
                {
                    "seriesID": "CUSR0000SA0",
                    "data": [
                        {"latest": "true", "year": "2026", "period": "M11", "value": "337.196"},
                        {"year": "2026", "period": "M10", "value": "336.798"},
                    ],
                }
            ]
        },
    }
    reply = SimpleNamespace(content=b"official", json=lambda: data)
    result = basis._bls(lambda _: reply)
    assert (result["period"], result["value"]) == ("2026-11-01", "337.196")
    data["Results"]["series"][0]["seriesID"] = "OTHER"
    with pytest.raises(ValueError, match="identity"):
        basis._bls(lambda _: reply)


def test_bea_product_title_and_due_instant():
    uri = "/news/2026/personal-income-and-outlays-october-2026"
    product = f'<a href="{uri}">Current Release</a>'.encode()
    release = (
        b"<h1>News Release</h1><h1>Personal Income and Outlays, October 2026</h1>"
        b"<p>Next release: December 23, 2026, at 8:30 a.m. EST<br>Personal Income and Outlays, November 2026</p>"
    )
    result = basis._bea(lambda url: SimpleNamespace(content=product if url == basis.BEA else release))
    receipt = {**result, "status": "available", "checked_at": "2026-12-10T14:50:00+00:00"}
    for minute, period, waiting in [(29, "2026-10-01", True), (30, "2026-11-01", False)]:
        expected, is_waiting, _ = basis.monthly_control(
            "PCEPI", receipt, datetime(2026, 12, 23, 13, minute, tzinfo=UTC)
        )
        assert (expected.isoformat(), is_waiting) == (period, waiting)


def test_second_check_in_window_reuses_official_receipts(tmp_path, monkeypatch):
    calls = []

    def check(_get):
        calls.append(1)
        return {"period": "2026-11-01", "sha256": "a" * 64}

    monkeypatch.setattr(basis, "_bls", check)
    monkeypatch.setattr(basis, "_bea", check)
    now = datetime(2026, 12, 10, 14, 50, tzinfo=UTC)
    first = basis.release_controls(tmp_path, now)
    assert basis.release_controls(tmp_path, now) == first
    assert len(calls) == 2
