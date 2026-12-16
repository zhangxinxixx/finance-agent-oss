"""Offline checks for the opt-in, bounded XAU hourly capture."""

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from scripts import capture_gold_perp_hourly as hourly


@pytest.fixture
def feed(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return datetime(2026, 12, 13, 5, 3, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(hourly, "datetime", Clock)
    end = int(Clock.now(UTC).replace(minute=0).timestamp())
    start = end - 24 * 3600
    stamps = list(range(start, end, 3600))
    ms = [str(t * 1000) for t in stamps]
    mexc = {k: [1] * 24 for k in ("open", "high", "low", "close", "amount")}
    pages = {
        "info": {"name": "XAU_USDT", "type": "direct", "quanto_multiplier": "0.0001"},
        "gate": [{"time": t, "open_interest": 100} for t in [start - 3600, *stamps, end]],
        "gt24": [{"t": t, "c": "3700"} for t in stamps],
        "okoi": {"code": "0", "data": [[str(t * 1000), "1000", "1", "3700"] for t in [start - 3600, *stamps]]},
        "ok24": {"code": "0", "data": [[t, *["3700"] * 4, "3000", "3", "11100", "1"] for t in reversed(ms)]},
        "okflow": {"code": "0", "data": [[t, "1", "2.000000000000003"] for t in ms]},
        "bg24": {"code": "00000", "data": [[t, *["3700"] * 4, "3", "11100"] for t in ms]},
        "bgtaker": {"code": "00000", "data": [{"ts": t, "buyVolume": "2", "sellVolume": "1"} for t in ms]},
        "mx24": {"code": 0, "data": {**mexc, "time": stamps}},
    }
    urls = {v: k for k, v in hourly.sources(end).items()}
    calls = []

    def handler(request):
        assert request.method == "GET"
        key = urls[str(request.url)]
        calls.append(key)
        if pages[key] is None:
            return httpx.Response(503)
        return httpx.Response(200, json=pages[key])

    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(handler), **kw))
    return pages, calls


def test_preview_capture_and_repeated_window(tmp_path, capsys, feed):
    _, calls = feed
    args = ["--root", str(tmp_path / "archive")]
    hourly.main(args)
    preview = json.loads(capsys.readouterr().out)
    assert preview["end_bjt"] == "2026-12-13T13:00:00+08:00"
    assert not calls and not list(tmp_path.iterdir())
    assert hourly.main([*args, "--capture"]) == 0
    summary = json.loads(capsys.readouterr().out)
    receipt = Path(summary["receipt"])
    assert receipt.parent == Path(preview["output"])
    assert summary["status"] == "complete" and summary["passed"] == len(calls) == len(set(calls)) == 9
    archived = receipt.read_bytes()
    assert hashlib.sha256(archived).hexdigest() == summary["sha256"]
    for key, meta in json.loads(archived)["sources"].items():
        assert hashlib.sha256((receipt.parent / f"{key}.json").read_bytes()).hexdigest() == meta["sha256"]
    with pytest.raises(SystemExit, match="2"):
        hourly.main([*args, "--capture"])
    assert len(calls) == 9 and receipt.read_bytes() == archived


def test_lagging_exchange_statistics_and_failure_keep_other_sources(tmp_path, feed, capsys):
    pages, _ = feed
    pages["gate"].pop()
    pages["okflow"]["data"][-1][-1] = "0"
    pages["bg24"] = None
    assert hourly.main(["--root", str(tmp_path), "--capture"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "partial"
    assert set(report["failed"]) == {"gate", "okflow", "bg24", "bgtaker"}
    receipt = Path(report["receipt"])
    sources = json.loads(receipt.read_text())["sources"]
    assert sources["mx24"]["status"] == sources["okoi"]["status"] == "ok"
    assert sources["bg24"]["http_status"] == 503
    assert (receipt.parent / "okflow.json").exists()


def test_invalid_root_does_not_request_or_overwrite(tmp_path, feed):
    _, calls = feed
    file = tmp_path / "prior"
    file.write_text("untouched")
    with pytest.raises(SystemExit, match="2"):
        hourly.main(["--root", str(file), "--capture"])
    assert not calls and file.read_text() == "untouched"
