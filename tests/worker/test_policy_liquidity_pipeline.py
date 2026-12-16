"""Offline runs, real archive writes, cutoff-safe daily intake and corruption checks."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json

import httpx
import pytest

from apps.collectors.research.policy_liquidity import capture, official_urls, replay
from apps.worker.pipelines import policy_liquidity as pipeline
from apps.worker.pipelines.gold_macro_daily import MacroDailySnapshotContractError, prepare_gold_macro_daily
from apps.worker.policy_liquidity_evidence import as_of, folder, read_version, version_for
from apps.parsers.research.policy_liquidity import ET
from tests.parsers.research.test_policy_liquidity import PLAN
from tests.worker.test_macro_daily_context_inputs import seed


def make_manifest(root, cutoff):
    day = cutoff.astimezone(ET).date()
    raw = PLAN
    digest = sha256(raw).hexdigest()
    relative = f"raw/policy_liquidity/{day}/{digest}"
    (root / relative).parent.mkdir(parents=True, exist_ok=True)
    (root / relative).write_bytes(raw)
    ref = dict(
        url=official_urls(day)["rmp"],
        sha256=digest,
        retrieved_at=cutoff.isoformat(),
        raw_path=relative,
        source_key="rmp",
    )
    return dict(day=str(day), receipts={"rmp": ref}, gaps=[])


def fake_warehouse(*args):
    return dict(series={}, gaps=[], sources={}, news_lead=None, macro_daily=None)


def test_public_capture_failure_keeps_valid_sections_and_errors(tmp_path):
    now = datetime.now(UTC)
    day = now.astimezone(ET).date()
    urls = official_urls(day)

    def respond(req):
        if str(req.url) == urls["rmp"]:
            return httpx.Response(200, content=PLAN)
        return httpx.Response(503)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        manifest = capture(tmp_path, day, client=client)
    raw, errors = replay(tmp_path, manifest, datetime.now(UTC))
    assert raw == {"rmp": PLAN}
    assert any(g["source"] == "sofr" and g["reason"] == "HTTP 503" for g in errors)
    record = pipeline.build(tmp_path, {"manifest": manifest, "warehouse": fake_warehouse()}, datetime.now(UTC))
    assert record["report"]["status"] == "PARTIAL"
    assert record["report"]["direction"] == "unavailable"


def test_financing_release_survives_delayed_calendar_and_no_second_link(tmp_path):
    day = datetime.now(ET).date()
    urls = official_urls(day)

    def respond(req):
        if str(req.url) == urls["qra"]:
            return httpx.Response(200, content=b'<a href="/news/press-releases/xx1">Financing Estimates</a>')
        if req.url.path == "/news/press-releases/xx1":
            return httpx.Response(200, content=b"released estimate")
        return httpx.Response(503)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        manifest = capture(tmp_path, day, client=client)
    raw, errors = replay(tmp_path, manifest, datetime.now(UTC))
    assert raw["borrowing"] == b"released estimate"
    assert {"refund", "auctionplan", "buyplan", "prior_borrowing"} <= {e["source"] for e in errors}


@pytest.mark.parametrize("field", ["url", "sha256", "raw_path", "retrieved_at", "source_key"])
def test_manifest_identity_time_and_digest_are_checked(tmp_path, field):
    now = datetime.now(UTC)
    manifest = make_manifest(tmp_path, now)
    ref = manifest["receipts"]["rmp"]
    ref[field] = (now + timedelta(hours=1)).isoformat() if field == "retrieved_at" else "wrong"
    with pytest.raises(ValueError):
        replay(tmp_path, manifest, now)


def test_archive_replay_is_idempotent_rejects_tampering_and_future(tmp_path, monkeypatch):
    now = datetime.now(UTC)
    m = make_manifest(tmp_path, now)
    monkeypatch.setattr(pipeline, "warehouse", fake_warehouse)
    result = pipeline.run(None, tmp_path, action="preview", manifest=m)
    assert result["action"] == "preview" and not (tmp_path / "features").exists()
    created = pipeline.run(None, tmp_path, action="refresh", manifest=m)
    assert as_of(tmp_path, now) is None
    t = datetime.fromisoformat(created["as_of"])
    assert as_of(tmp_path, t)["report"]["plan"]["current"]["rmp_bn"] == "10"
    assert as_of(tmp_path, t + timedelta(days=2))["status"] == "stale"
    assert pipeline.run(None, tmp_path, action="refresh", manifest=m)["action"] == "already_recorded"
    version = created["version"]
    assert pipeline.verify(tmp_path, version)["action"] == "verified"
    with pytest.raises(ValueError):
        read_version(tmp_path, "../outside")
    path = tmp_path / m["receipts"]["rmp"]["raw_path"]
    path.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="digest"):
        pipeline.verify(tmp_path, version)
    path.write_bytes(PLAN)
    p = folder(tmp_path, version) / "snapshot.json"
    p.write_text(p.read_text().replace('"rmp_bn": "10"', '"rmp_bn": "100"'))
    with pytest.raises(ValueError, match="digest"):
        as_of(tmp_path, t)


def test_daily_model_input_reads_only_known_policy_and_rechecks_digest(tmp_path):
    raw_root = tmp_path / "source"
    raw_root.mkdir()
    report_root = tmp_path / "archive"
    snapshot = seed(raw_root)
    before = deepcopy(snapshot)
    cutoff = datetime.fromisoformat(snapshot["snapshot_time"])
    a = cutoff - timedelta(minutes=1)
    b = cutoff + timedelta(minutes=1)
    for timestamp in (a, b):
        inputs = dict(manifest=make_manifest(report_root, timestamp), warehouse=fake_warehouse())
        record = pipeline.build(report_root, inputs, timestamp)
        location = folder(report_root, version_for(record))
        location.mkdir(parents=True)
        (location / "snapshot.json").write_text(json.dumps(record))
    result = prepare_gold_macro_daily(snapshot, source_root=raw_root, report_storage_root=report_root)
    assert snapshot == before
    assert result["status"] == "prepared" and result["model_calls"] == 0
    evidence = result["model_input"]["policy_liquidity"]
    assert evidence["as_of"] == a.isoformat()
    assert evidence["snapshot_id"] == result["snapshot"]["input_snapshot_ids"]["policy_liquidity"]
    assert evidence["snapshot_id"] in "".join(m["content"] for m in result["messages"])
    again = prepare_gold_macro_daily(result["snapshot"], source_root=raw_root, report_storage_root=report_root)
    assert again["messages_sha256"] == result["messages_sha256"]
    result["snapshot"]["policy_liquidity"]["as_of"] = b.isoformat()
    with pytest.raises(MacroDailySnapshotContractError, match="policy_liquidity_input_mismatch"):
        prepare_gold_macro_daily(result["snapshot"], source_root=raw_root, report_storage_root=report_root)
