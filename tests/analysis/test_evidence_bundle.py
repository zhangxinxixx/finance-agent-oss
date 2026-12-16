from __future__ import annotations

import json
import stat
from pathlib import Path

import pytest

from apps.analysis.evidence_bundle import (
    BUNDLE_SCHEMA_VERSION,
    export_research_evidence_bundle,
    verify_evidence_bundle,
)
from apps.analysis.options.main_report import export_cme_evidence_bundle


def _sample_research_payload() -> dict:
    return {
        "schema_version": "research_synthesis.v1",
        "snapshot_id": "snap-20261202",
        "trade_date": "2026-12-02",
        "cutoff": "2026-12-02T04:00:00+00:00",
        "report_kind": "gold_macro_daily",
        "evidence_catalog": [{"evidence_id": "src_1", "rationale": "DFII10 real yield"}],
        "source_catalog": [{"id": "src_1", "source": "FRED DFII10"}],
        "prior_report_contexts": {
            "status": "partial",
            "contexts": {
                "daily": {
                    "status": "verified",
                    "report_id": "rep-daily-1",
                    "trade_date": "2026-12-01",
                    "actual_cutoff": "2026-12-01T04:00:00+00:00",
                    "availability_basis": "report_and_artifact_registry_revision",
                    "model_input_status": "included_full_body",
                    "formal_state_authority": False,
                    "accepted_authority": False,
                    "body": "# 昨日日报\n\n昨日核心判断正文。\n",
                    "verified_body_sha256": "a" * 64,
                },
                "weekly": {
                    "status": "unavailable",
                    "reason_code": "no_matching_report",
                    "model_input_status": "not_included",
                    "body": "SHOULD_NEVER_BE_EXPORTED_UNVERIFIED_BODY",
                },
            },
        },
        "report_profile": {
            "version": "gold_reader.v4",
            "passport": {"DFII10": 1.85},
            "modules": {
                "real_rate": {"availability": "available", "value": 1.85},
                "options": {"availability": "partial"},
                "central_banks": {"availability": "unavailable"},
            },
        },
        "macro_causal": {"dominant_driver": "real_yield"},
        "cme_options": {"trade_date": "2026-12-01", "stage": "PRELIMINARY"},
        "cot_reports": {"readiness": "ready"},
        "mainstream_news": [{"title": "Fed comments"}],
    }


def test_export_research_evidence_bundle_splits_topics_filters_priors_and_sets_readonly(tmp_path: Path) -> None:
    bundle_dir = tmp_path / "bundle"
    result = export_research_evidence_bundle(_sample_research_payload(), bundle_dir=bundle_dir, readonly=True)

    assert (bundle_dir / "INDEX.md").is_file()
    assert (bundle_dir / "manifest.json").is_file()
    assert (bundle_dir / "00_meta_and_catalog.json").is_file()
    assert (bundle_dir / "01_clean_research_brief.md").is_file()
    assert (bundle_dir / "01_passport_and_rates.json").is_file()
    brief_text = (bundle_dir / "01_clean_research_brief.md").read_text(encoding="utf-8")
    assert "核心宏观与利率清洗表" in brief_text
    assert "CME 黄金期权轻度加工摘要" in brief_text
    assert (bundle_dir / "03_cme_options.json").is_file()
    assert (bundle_dir / "06_prior_reports" / "latest_daily.md").is_file()
    assert not (bundle_dir / "06_prior_reports" / "latest_weekly.md").exists()

    prior_meta = json.loads((bundle_dir / "06_prior_reports" / "metadata.json").read_text(encoding="utf-8"))
    assert prior_meta["contexts"]["daily"]["report_id"] == "rep-daily-1"
    assert "body" not in prior_meta["contexts"]["daily"]
    assert "body" not in prior_meta["contexts"]["weekly"]
    for file_path in bundle_dir.rglob("*"):
        if file_path.is_file():
            assert "SHOULD_NEVER_BE_EXPORTED_UNVERIFIED_BODY" not in file_path.read_text(encoding="utf-8")
            assert stat.S_IMODE(file_path.stat().st_mode) & 0o222 == 0

    manifest = verify_evidence_bundle(bundle_dir)
    assert manifest["schema_version"] == BUNDLE_SCHEMA_VERSION
    assert manifest["bundle_sha256"] == result["bundle_sha256"]


def test_verify_evidence_bundle_detects_tampering_and_unexpected_files(tmp_path: Path) -> None:
    bundle_dir = tmp_path / "bundle_tamper"
    export_research_evidence_bundle(_sample_research_payload(), bundle_dir=bundle_dir, readonly=True)

    target = bundle_dir / "00_meta_and_catalog.json"
    target.chmod(0o644)
    target.write_text('{"tampered": true}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="checksum mismatch"):
        verify_evidence_bundle(bundle_dir)

    clean_dir = tmp_path / "bundle_extra"
    export_research_evidence_bundle(_sample_research_payload(), bundle_dir=clean_dir, readonly=True)
    (clean_dir / "intruder.txt").write_text("bad", encoding="utf-8")
    with pytest.raises(ValueError, match="unexpected file added"):
        verify_evidence_bundle(clean_dir)


def test_export_cme_evidence_bundle_exports_and_verifies(tmp_path: Path) -> None:
    packet = {
        "trade_date": "2026-12-01",
        "snapshot_id": "cme-snap-1",
        "bulletin": "86",
        "stage": "PRELIMINARY",
        "contracts": {"AUG26": {"F": 3350.0, "expiry": "2026-07-28"}},
        "validation": [{"field": "oi", "passed": True}],
        "summary": [{"month": "AUG26", "net_gex": -12000.0}],
        "skew": {"AUG26": {"atm_iv": 0.21}},
        "walls": [{"expiry": "AUG26", "strike": 3400, "wall_score": 88.5}],
        "active_flow": [{"expiry": "AUG26", "strike": 3400, "oi_change": 150}],
        "historical_comparison": {"status": "unavailable"},
        "official_events": {"status": "available"},
    }
    bundle_dir = tmp_path / "cme_bundle"
    result = export_cme_evidence_bundle(packet, bundle_dir=bundle_dir, readonly=True)

    assert (bundle_dir / "00_audit_and_contracts.json").is_file()
    assert (bundle_dir / "01_summary_and_skew.json").is_file()
    assert (bundle_dir / "02_walls_and_active_flow.json").is_file()
    assert (bundle_dir / "03_historical_and_events.json").is_file()
    manifest = verify_evidence_bundle(bundle_dir)
    assert manifest["bundle_kind"] == "cme_options_main"
    assert manifest["bundle_sha256"] == result["bundle_sha256"]


def test_compact_source_ref_collapses_bloated_warehouse_arrays_and_keeps_digest() -> None:
    from apps.analysis.provenance_compact import compact_source_ref

    raw_ref = {
        "source": "dwh_fact_cme_option",
        "raw_path": "raw/cme/Section64.pdf",
        "sha256": "abc" * 20,
        "source_url": "https://www.cmegroup.com/example.pdf",
        "warehouse_fact_ids": list(range(1000, 1500)),
        "source_record_ids": [f"rec-{i}" for i in range(500)],
        "version_sha256s": [f"{i:064x}" for i in range(500)],
    }
    compacted = compact_source_ref(raw_ref)
    assert len(json.dumps(compacted)) < 1200
    assert compacted["raw_path"] == raw_ref["raw_path"]
    assert compacted["sha256"] == raw_ref["sha256"]
    assert compacted["source_url"] == raw_ref["source_url"]
    assert compacted["warehouse_fact_id_count"] == 500
    assert compacted["warehouse_fact_id_range"] == [1000, 1499]
    assert len(compacted["warehouse_fact_ids_sha256"]) == 64
    assert compacted["version_sha256_count"] == 500
    assert len(compacted["version_sha256_sample"]) == 3


def test_clean_research_brief_renders_deltas_and_beijing_pivots(tmp_path: Path) -> None:
    payload = _sample_research_payload()
    payload["cutoff"] = "2026-12-02T00:34:50+00:00"
    payload["report_profile"] = {
        "passport": [
            {
                "symbol": "US02Y",
                "observation_date": "2026-11-30",
                "value": 4.74,
                "unit": "%",
                "status": "fresh",
                "source_ids": ["s1"],
            }
        ],
        "daily_comparisons": [
            {
                "symbol": "US02Y",
                "start_date": "2026-11-27",
                "supplied_change": 0.05,
                "change_unit": "%",
                "comparison_allowed": True,
            }
        ],
        "weekly_comparisons": [
            {
                "symbol": "US02Y",
                "start_date": "2026-11-23",
                "supplied_change": 0.11,
                "change_unit": "%",
                "comparison_allowed": True,
            }
        ],
    }
    payload["source_catalog"] = {"s1": {"source": "fred"}}
    payload["price_action"] = {
        "timeframes": {
            "15m": {
                "structure_trend": "bearish",
                "event_count": 10,
                "pivot_count": 5,
                "latest_bar_time": "2026-12-02T00:15:00+00:00",
                "status": "available",
                "recent_pivots_table": [
                    {
                        "side": "low",
                        "label": "LL",
                        "price": 3594.98471,
                        "pivot_time": "2026-12-01T18:15:00+00:00",
                        "confirmed_at": "2026-12-01T18:45:00+00:00",
                    }
                ],
            }
        }
    }
    bundle_dir = tmp_path / "brief_bjt"
    export_research_evidence_bundle(payload, bundle_dir=bundle_dir, readonly=True)
    brief = (bundle_dir / "01_clean_research_brief.md").read_text(encoding="utf-8")
    assert "+0.05% (2026-11-27→2026-11-30)" in brief
    assert "+0.11% (2026-11-23→2026-11-30)" in brief
    assert "2026-12-02 02:15 北京" in brief
    assert "2026-12-02 02:45 北京" in brief
    assert "trend=bearish" in brief
