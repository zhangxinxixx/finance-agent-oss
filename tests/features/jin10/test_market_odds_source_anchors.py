from __future__ import annotations

import hashlib
import json

import pytest
from pydantic import ValidationError

from apps.features.jin10.market_odds_evidence import build_jin10_market_odds_evidence
from apps.features.jin10.schemas.market_odds import Jin10MarketOddsEvidence, MarketOddsEvidenceItem


PUBLISHED_AT = "2026-07-22T14:25:56+08:00"
SOURCE_URL = "https://reportory.jin10.com/example/synthetic.html"


def _card():
    return {
        "category": "黄金",
        "title": "黄金7月触及价位",
        "odds": [{"label": "上破4300美元", "probability": 17.25}],
    }


def _build(data=None, raw=None, source=None, **kwargs):
    return build_jin10_market_odds_evidence(
        article_id="synthetic", published_at=PUBLISHED_AT, parser_version="synthetic-v1",
        figures=[], structured_report_data=data, structured_report_bytes=raw,
        structured_report_source=source, **kwargs,
    )


def _source(raw):
    return {"path": "synthetic/report_data.json", "sha256": hashlib.sha256(raw).hexdigest(), "source_url": SOURCE_URL}


def test_json_locators_resolve_original_indices_and_keep_all_occurrences():
    card = _card()
    card["odds"] = [None, {}, *card["odds"], *card["odds"]]
    data = {"items": [None, card, card]}
    raw = json.dumps(data, ensure_ascii=False, indent=2).encode()
    feature = _build(data, raw, _source(raw))

    assert feature.schema_version == "1.1"
    assert feature.published_at == PUBLISHED_AT
    assert feature.extraction_status == "needs_review"
    assert len(feature.diagnostics) == 4
    assert feature.panel_count == 2
    assert len(feature.items) == len({item.item_id for item in feature.items}) == 4
    assert [item.source_locator for item in feature.items] == [
        "/items/1/odds/2", "/items/1/odds/3", "/items/2/odds/2", "/items/2/odds/3",
    ]
    for item in feature.items:
        node = json.loads(raw)
        for token in item.source_locator.strip("/").split("/"):
            node = node[int(token)] if isinstance(node, list) else node[token]
        assert item.probability == node["probability"] / 100 == 0.1725
        assert item.anchor_kind == "json" and item.anchor_status == "anchored"
        assert item.source_sha256 == hashlib.sha256(raw).hexdigest()
        assert item.source_path == "synthetic/report_data.json"
        assert item.source_url == SOURCE_URL
        assert item.page_no is item.figure_id is item.bbox is None
        assert item.quote_observed_at is None
        assert "image_url" not in item.model_dump()
        assert item.evidence_refs == [{
            "anchor_kind": "json", "anchor_status": "anchored", "source_locator": item.source_locator,
            "source_sha256": item.source_sha256, "source_path": item.source_path, "source_url": SOURCE_URL,
        }]
    assert feature.source_refs == [_source(raw)]


def test_same_dict_different_bytes_have_distinct_input_and_item_identity():
    data = {"items": [_card()]}
    raw = json.dumps(data).encode()
    revised = raw + b"\n "
    first, second = (_build(data, value, _source(value)) for value in (raw, revised))
    assert first.feature_id != second.feature_id
    assert first.items[0].item_id != second.items[0].item_id
    assert first.items[0].source_sha256 != second.items[0].source_sha256
    assert first.items[0].source_locator == second.items[0].source_locator
    assert first.items[0].probability == second.items[0].probability


@pytest.mark.parametrize("case", ["dict_only", "metadata_only", "hash_mismatch", "payload_mismatch", "bytes_only"])
def test_missing_or_mismatched_byte_proof_never_raises_extraction_quality(case):
    data = {"items": [_card()]}
    raw = json.dumps(data).encode()
    source = _source(raw)
    if case == "dict_only":
        raw, source = None, None
    elif case == "metadata_only":
        raw = None
    elif case == "hash_mismatch":
        source["sha256"] = "0" * 64
    elif case == "payload_mismatch":
        data["items"][0]["odds"][0]["probability"] = 20
    else:
        source = None
    item = _build(data, raw, source).items[0]
    assert item.extraction_status == "needs_review"
    assert item.anchor_status == "unproven"
    assert item.source_sha256 is None
    assert item.quote_observed_at is None
    assert item.page_no is item.figure_id is item.bbox is None


def test_duplicate_json_event_conflicts_stay_within_original_card():
    first = _card()
    first["odds"].append({"label": "上破4300美元", "probability": 20})
    data = {"items": [first, _card()]}
    raw = json.dumps(data).encode()
    feature = _build(data, raw, _source(raw))
    assert [item.extraction_status for item in feature.items] == ["needs_review", "needs_review", "accepted"]
    assert len({item.item_id for item in feature.items}) == 3


@pytest.mark.parametrize("version", ["1.0", "1.1"])
def test_legacy_schema_remains_readable_and_explicitly_unverified(version):
    from tests.features.jin10.test_market_odds_evidence import _feature

    original = _feature().model_dump(mode="json")
    original["schema_version"] = version
    original.pop("diagnostics")
    new_fields = {
        "anchor_kind", "anchor_status", "source_sha256", "source_locator", "source_path",
        "source_url", "source_ref", "quote_observed_at",
    }
    for item in original["items"]:
        for key in new_fields:
            item.pop(key)
        # Historical Reportory card numbers are preserved, never reinterpreted.
        item["figure_id"] = "reportory_item_001"
    raw = json.dumps(original).encode()
    historical_hash = hashlib.sha256(raw).hexdigest()
    feature = Jin10MarketOddsEvidence.model_validate_json(raw)
    assert feature.extraction_status == "accepted"  # old extraction judgement only
    assert feature.diagnostics == []
    assert all(item.anchor_kind == "legacy" and item.anchor_status == "legacy_unverified" for item in feature.items)
    assert all(item.figure_id == "reportory_item_001" and item.source_sha256 is None for item in feature.items)
    assert hashlib.sha256(raw).hexdigest() == historical_hash


def test_schema_refuses_json_figure_coordinates_and_unproven_acceptance():
    data = {"items": [_card()]}
    raw = json.dumps(data).encode()
    item = _build(data, raw, _source(raw)).items[0].model_dump()
    for updates in (
        {"page_no": 1}, {"figure_id": "reportory_item_001"}, {"bbox": [0, 0, 1, 1]},
        {"source_sha256": None}, {"source_locator": "/items/0"}, {"anchor_status": "unproven"},
    ):
        with pytest.raises(ValidationError):
            MarketOddsEvidenceItem.model_validate({**item, **updates})


@pytest.fixture
def adapter_fixture(tmp_path, monkeypatch):
    import apps.collectors.jin10.adapter as adapter
    from apps.analysis.jin10.agent_analysis import build_jin10_agent_analysis_report

    # Explicitly exclude the model entrypoint even if the host forces live LLM.
    monkeypatch.setattr(
        adapter, "build_jin10_agent_analysis_report_with_llm",
        lambda raw, daily, **kwargs: build_jin10_agent_analysis_report(raw, daily),
    )
    external = tmp_path / "external"
    report_dir = external / "2026-07-22" / "market_observation" / "synthetic"
    report_dir.mkdir(parents=True)
    (report_dir / "meta.json").write_text(json.dumps({
        "id": "synthetic", "date": "2026-07-22", "title": "市场赔率数据表",
        "category": "市场观察", "report_type": "market_observation", "series": "market_odds",
        "source_url": SOURCE_URL, "published_at": PUBLISHED_AT, "images": [],
    }), encoding="utf-8")
    (report_dir / "report.md").write_text("# 市场赔率数据表\n\n黄金7月底上破4300美元 17.25%\n", encoding="utf-8")
    return adapter, external, report_dir, tmp_path / "isolated-output"


@pytest.mark.parametrize("fallback", [False, True])
def test_actual_adapter_to_feature_writer_carries_consumed_bytes(adapter_fixture, fallback):
    adapter, external, report_dir, output = adapter_fixture
    raw = json.dumps({"items": [_card(), _card()]}, ensure_ascii=False, indent=3).encode() + b"\n"
    path = report_dir / "report_data.json"
    path.write_bytes(raw)
    outputs = adapter.build_jin10_outputs(external_root=external, date="2026-07-22", category="458", storage_root=output)
    if fallback:
        outputs["daily_reports"] = []
    adapter.write_jin10_outputs(outputs, storage_root=output)
    target = output / "features/jin10/2026-07-22/synthetic/market_odds_evidence.json"
    feature = Jin10MarketOddsEvidence.model_validate_json(target.read_bytes())
    assert feature.extraction_status == "accepted"
    assert feature.panel_count == 2
    assert len(feature.items) == 2
    source = next(ref for ref in feature.source_refs if ref.get("asset_type") == "report_data_json")
    assert source["sha256"] == hashlib.sha256(raw).hexdigest()
    assert source["path"] == str(path) and source["source_url"] == SOURCE_URL
    assert source["size_bytes"] == len(raw)
    assert [item.source_locator for item in feature.items] == ["/items/0/odds/0", "/items/1/odds/0"]
    assert all(item.source_sha256 == source["sha256"] and item.quote_observed_at is None for item in feature.items)
    if not fallback:
        daily = outputs["daily_reports"][0]["market_odds_evidence"]
        assert daily == json.loads(target.read_text())
    assert path.read_bytes() == raw


def test_writer_uses_captured_input_when_source_is_revised_after_build(adapter_fixture):
    adapter, external, report_dir, output = adapter_fixture
    path = report_dir / "report_data.json"
    raw = json.dumps({"items": [_card()]}).encode()
    path.write_bytes(raw)
    outputs = adapter.build_jin10_outputs(external_root=external, date="2026-07-22", category="458", storage_root=output)
    path.write_bytes(raw + b"\n")
    adapter.write_jin10_outputs(outputs, storage_root=output)
    feature = Jin10MarketOddsEvidence.model_validate_json(
        (output / "features/jin10/2026-07-22/synthetic/market_odds_evidence.json").read_bytes(),
    )
    assert feature.items[0].source_sha256 == hashlib.sha256(raw).hexdigest()
    assert feature.items[0].source_sha256 != hashlib.sha256(path.read_bytes()).hexdigest()


def test_invalid_json_can_fall_back_to_a_real_figure_anchor(adapter_fixture):
    adapter, _, report_dir, _ = adapter_fixture
    from tests.features.jin10.test_market_odds_evidence import GOLDEN_TEXT

    raw = b"{invalid"
    (report_dir / "report_data.json").write_bytes(raw)
    feature = build_jin10_market_odds_evidence(
        article_id="synthetic", published_at=PUBLISHED_AT, parser_version="synthetic-v1",
        figures=[{"page_no": 3, "figure_id": "fig_p3_001", "bbox": [1, 2, 10, 20], "recognized_text": GOLDEN_TEXT}],
        **adapter._load_reportory_data({"external_report_dir": str(report_dir), "source_url": SOURCE_URL}),
    )
    assert feature.extraction_status == "accepted"
    assert all(item.anchor_kind == "figure" and item.anchor_status == "anchored" for item in feature.items)
    assert all(item.page_no == 3 and item.figure_id == "fig_p3_001" and item.bbox == [1, 2, 10, 20] for item in feature.items)
    assert all(item.source_locator is None and item.quote_observed_at is None for item in feature.items)
    assert feature.source_refs[0]["sha256"] == hashlib.sha256(raw).hexdigest()


@pytest.mark.parametrize("raw", [None, b"{broken", b"\xff", b"[]", b"null", b'{"items": {"bad": 1}}'])
def test_adapter_missing_or_invalid_json_does_not_create_verified_items(adapter_fixture, raw):
    adapter, external, report_dir, output = adapter_fixture
    if raw is not None:
        (report_dir / "report_data.json").write_bytes(raw)
    outputs = adapter.build_jin10_outputs(external_root=external, date="2026-07-22", category="458", storage_root=output)
    adapter.write_jin10_outputs(outputs, storage_root=output)
    feature = Jin10MarketOddsEvidence.model_validate_json(
        (output / "features/jin10/2026-07-22/synthetic/market_odds_evidence.json").read_bytes(),
    )
    assert feature.extraction_status != "accepted"
    assert feature.items == []
    refs = [ref for ref in feature.source_refs if ref.get("asset_type") == "report_data_json"]
    assert len(refs) == (0 if raw is None else 1)
    if refs:
        assert refs[0]["sha256"] == hashlib.sha256(raw).hexdigest()


@pytest.mark.parametrize("value", [-5, 130, True, False, float("nan"), float("inf"), -float("inf"), "17.25", "-5", None, 10**400])
@pytest.mark.parametrize("mixed", [False, True])
def test_invalid_structured_probability_is_auditable_without_drawable_value(value, mixed):
    card = _card()
    invalid = {"label": "跌破3900美元", "probability": value}
    card["odds"] = ([*card["odds"], invalid] if mixed else [invalid])
    data = {"items": [None, card]}
    raw = json.dumps(data, ensure_ascii=False).encode()
    feature = _build(data, raw, _source(raw))
    assert feature.extraction_status == "needs_review"
    assert [item.probability for item in feature.items] == ([0.1725] if mixed else [])
    diagnostic, = feature.diagnostics
    assert diagnostic.code == "invalid_structured_probability"
    assert diagnostic.source_locator == f"/items/1/odds/{1 if mixed else 0}"
    assert diagnostic.source_sha256 == hashlib.sha256(raw).hexdigest()
    assert diagnostic.raw_input == json.dumps(invalid, ensure_ascii=False)
    assert "probability" not in diagnostic.model_dump()
    restored = Jin10MarketOddsEvidence.model_validate_json(feature.model_dump_json())
    assert restored.diagnostics == feature.diagnostics


@pytest.mark.parametrize("value", [0, 0.5, 17.25, 100, 1e-8])
def test_structured_contract_uses_percent_units_without_guessing(value):
    card = _card()
    card["odds"][0]["probability"] = value
    data = {"items": [card]}
    raw = json.dumps(data).encode()
    feature = _build(data, raw, _source(raw))
    assert feature.extraction_status == "accepted"
    item, = feature.items
    assert item.probability == value / 100
    assert item.probability_raw == f"{value}%"


@pytest.mark.parametrize("field,value", [
    ("article_id", "another-article"), ("report_id", "jin10:another-article"),
    ("published_at", "2020-01-01"),
])
def test_explicit_source_context_conflicts_are_unproven_and_preserved(field, value):
    data = {"items": [_card()]}
    raw = json.dumps(data).encode()
    source = {**_source(raw), field: value}
    feature = _build(data, raw, source)
    item, = feature.items
    assert feature.extraction_status == item.extraction_status == "needs_review"
    assert item.anchor_status == "unproven"
    assert f"source_{field}_conflict" in item.validation_flags
    assert feature.source_refs == [source]
    assert feature.diagnostics[0].code == "source_identity_conflict"
    assert feature.diagnostics[0].source_sha256 == hashlib.sha256(raw).hexdigest()
    assert json.loads(feature.diagnostics[0].raw_input)[field] == value
    assert item.quote_observed_at is None


@pytest.mark.parametrize("fallback", [False, True])
def test_actual_writer_preserves_mixed_rejections_and_daily_diagnostics(adapter_fixture, fallback):
    from apps.features.jin10.market_odds_evidence import to_daily_market_observation

    adapter, external, report_dir, output = adapter_fixture
    card = _card()
    card["odds"] += [{"label": "跌破3900美元", "probability": value} for value in (-5, 130, True, float("nan"), float("inf"))]
    raw = json.dumps({"items": [card]}, ensure_ascii=False).encode()
    path = report_dir / "report_data.json"
    path.write_bytes(raw)
    outputs = adapter.build_jin10_outputs(external_root=external, date="2026-07-22", category="458", storage_root=output)
    if fallback:
        outputs["daily_reports"] = []
    adapter.write_jin10_outputs(outputs, storage_root=output)
    feature = Jin10MarketOddsEvidence.model_validate_json(
        (output / "features/jin10/2026-07-22/synthetic/market_odds_evidence.json").read_bytes(),
    )
    assert feature.extraction_status == "needs_review"
    assert [item.probability for item in feature.items] == [0.1725]
    assert len(feature.diagnostics) == 5
    assert [d.source_locator for d in feature.diagnostics] == [f"/items/0/odds/{i}" for i in range(1, 6)]
    assert all(d.source_sha256 == hashlib.sha256(raw).hexdigest() for d in feature.diagnostics)
    observation = to_daily_market_observation(feature)
    assert observation["diagnostics"] == feature.model_dump(mode="json")["diagnostics"]
    assert observation["extraction_status"] == "needs_review"
    assert path.read_bytes() == raw
    if not fallback:
        assert outputs["daily_reports"][0]["market_odds_evidence"] == feature.model_dump(mode="json")


@pytest.mark.parametrize("raw_value,data_value", [(True, 1), (False, 0)])
def test_python_bool_number_equality_cannot_establish_byte_proof(raw_value, data_value):
    card = _card()
    card["odds"][0]["probability"] = raw_value
    raw = json.dumps({"items": [card]}).encode()
    card["odds"][0]["probability"] = data_value
    item, = _build({"items": [card]}, raw, _source(raw)).items
    assert item.anchor_status == "unproven"
    assert item.extraction_status == "needs_review"


@pytest.mark.parametrize("fallback", [False, True])
def test_actual_adapter_writer_keeps_explicit_source_identity_conflict(adapter_fixture, monkeypatch, fallback):
    adapter, external, report_dir, output = adapter_fixture
    raw = json.dumps({"items": [_card()]}).encode()
    (report_dir / "report_data.json").write_bytes(raw)
    original_loader = adapter._load_reportory_data

    def conflicting_loader(report):
        loaded = original_loader(report)
        loaded["structured_report_source"]["article_id"] = "another-article"
        return loaded

    monkeypatch.setattr(adapter, "_load_reportory_data", conflicting_loader)
    outputs = adapter.build_jin10_outputs(external_root=external, date="2026-07-22", category="458", storage_root=output)
    if fallback:
        outputs["daily_reports"] = []
    adapter.write_jin10_outputs(outputs, storage_root=output)
    feature = Jin10MarketOddsEvidence.model_validate_json(
        (output / "features/jin10/2026-07-22/synthetic/market_odds_evidence.json").read_bytes(),
    )
    assert feature.extraction_status == "needs_review"
    assert feature.items[0].anchor_status == "unproven"
    assert feature.items[0].probability == 0.1725
    assert feature.diagnostics[0].code == "source_identity_conflict"
    assert any(ref.get("article_id") == "another-article" for ref in feature.source_refs)
