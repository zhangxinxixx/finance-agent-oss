"""Deterministic reading projections of frozen inputs, never new research.

Charts copy stored observations and comparison endpoints. No interpolation,
returns, scenario scoring, DB/file reads or clock are involved.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime
from math import isfinite

from apps.analysis.agents.research_input import detailed_comparison
from apps.features.research.daily import _valid_ref
from database.queries.analysis import _sha256_hex


def _text(value):
    return isinstance(value, str) and bool(value) and value == value.strip()


def _number(value):
    return type(value) in (float, int) and isfinite(value)


def _time(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo is not None else None
    except (ValueError, TypeError, AttributeError):
        return None


def _day(value):
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date() if "T" in value else date.fromisoformat(value)
    except (ValueError, TypeError):
        return None


def _boundary_reasons(row, cutoff):
    refs = row.get("source_refs")
    reasons = []
    if not isinstance(refs, list) or not refs or any(
            not isinstance(ref, dict) or not _valid_ref(ref, cutoff) for ref in refs):
        reasons.append("source_missing_invalid_or_future")
    upper = _time(cutoff)
    def scoped_items(item):
        if not isinstance(item, dict):
            return
        yield item
        # Endpoint/component availability must not disappear during projection.
        # These are observation scopes, never scheduled conditional paths.
        for key in ("source_refs", "components", "current_source", "previous_source", "weekly_anchor_source"):
            child = item.get(key)
            children = child if isinstance(child, list) else [child]
            for value in children:
                yield from scoped_items(value)

    for item in scoped_items(row):
        if not isinstance(item, dict):
            continue
        for key in ("retrieved_at", "available_at", "published_at", "bar_close_time", "release_time",
                "ingested_at", "input_known_at", "observed_at"):
            if item.get(key) is not None:
                timestamp = _time(item[key])
                if upper is None or timestamp is None or timestamp > upper:
                    reasons.append(f"{key}_invalid_or_future")
        observation = item.get("observation_date")
        if isinstance(observation, str) and "T" in observation:
            timestamp = _time(observation)
            if upper is None or timestamp is None or timestamp > upper:
                reasons.append("observation_time_invalid_or_future")
    return list(dict.fromkeys(reasons))


def _reference(binding, path, value):
    return {**binding, "path": path, "content_hash": _sha256_hex(value)}


def _comparison_records(snapshot, binding, weekly):
    records = []
    for index, row in enumerate((snapshot.get("daily_research") or {}).get("passport") or []):
        if not isinstance(row, dict) or not _text(row.get("symbol")) or not row.get("source_refs"):
            continue
        # Reuse the actual research-input endpoint validator; never calculate a delta.
        comparison = detailed_comparison(row, cutoff=snapshot.get("snapshot_time"), weekly=weekly)
        reasons = list(dict.fromkeys(comparison["constraints"] + _boundary_reasons(row, snapshot.get("snapshot_time"))))
        comparison.update(comparison_allowed=not reasons, constraints=reasons)
        records.append({"symbol": row["symbol"], "label": row.get("label") or row["symbol"],
            "observation": deepcopy(row), "comparison": comparison,
            "storage_ref": _reference(binding, f"daily_research.passport[{index}]", row)})
    return records


def _comparison_series(records):
    series = []
    for record in records:
        comparison = record["comparison"]
        if not comparison["comparison_allowed"] or not _text(comparison.get("unit")):
            continue
        series.append({"id": record["symbol"], "label": record["label"], "unit": comparison["unit"],
            "identity": record["symbol"], "render": "points", "connect_points": False,
            "source_id": comparison["source_refs"][0].get("source"), "observed_at": comparison["end_date"],
            "quality_status": record["observation"].get("quality_status", "unknown"),
            "status": record["observation"].get("status", "unknown"),
            "continuity": "unproven", "source_refs": deepcopy(comparison["source_refs"]),
            "storage_ref": deepcopy(record["storage_ref"]),
            "points": [{"date": comparison[f"{side}_date"], "value": comparison[f"{side}_value"]}
                for side in ("start", "end")]})
    return series


def _spot_series(snapshot, binding):
    """Legacy production stores daily arrays in its selected technical ref notes."""
    technical = snapshot.get("technical") or {}
    data = technical.get("data") or {}
    if technical.get("status") != "available":
        return [], []
    selected = {(ref.get("source"), ref.get("raw_path")) for ref in data.get("source_refs") or []
        if isinstance(ref, dict) and ref.get("source") and ref.get("raw_path")}
    series, gaps = [], []
    for index, ref in enumerate(snapshot.get("source_refs") or []):
        if not isinstance(ref, dict) or (ref.get("source"), ref.get("raw_path")) not in selected:
            continue
        # Exact instrument identity only; no futures or guessed dollar identity.
        if ref.get("symbol") != "XAUUSD" or ref.get("instrument_type") not in {"spot", "composite_otc_spot_proxy"}:
            continue
        notes = ref.get("notes") or {}
        dates, closes = notes.get("dates"), notes.get("closes")
        if not isinstance(dates, list) or not isinstance(closes, list):
            continue
        reference = _reference(binding, f"source_refs[{index}]", ref)
        reasons = _boundary_reasons({"source_refs": [ref]}, snapshot.get("snapshot_time"))
        if len(dates) != len(closes):
            reasons.append("daily_array_length_mismatch")
        upper = _time(snapshot.get("snapshot_time"))
        parsed = [_day(value) for value in dates]
        if not parsed or any(day is None for day in parsed) or len(set(parsed)) != len(parsed) or (
                all(day is not None for day in parsed) and parsed != sorted(parsed)):
            reasons.append("daily_dates_invalid_or_unordered")
        if not parsed or parsed[-1] != _day(data.get("as_of")) or not closes or closes[-1] != data.get("price"):
            reasons.append("selected_technical_endpoint_mismatch")
        if reasons:
            gaps.append({"storage_ref": reference, "constraints": reasons, "observation": deepcopy(ref)})
            continue
        points, rejected = [], []
        for ordinal, (day, value) in enumerate(zip(parsed, closes)):
            point_time = _time(dates[ordinal]) if "T" in dates[ordinal] else None
            if (upper is None or day > upper.date() or not _number(value)
                    or ("T" in dates[ordinal] and (point_time is None or point_time > upper))):
                rejected.append({"ordinal": ordinal, "date": dates[ordinal], "value": value,
                    "reason": "future_or_invalid_point"})
            else:
                points.append({"date": dates[ordinal], "value": value})
        if rejected:
            gaps.append({"storage_ref": reference, "rejected_points": rejected})
        if points:
            series.append({"id": f"XAUUSD:{index}", "identity": "XAUUSD", "label": "XAUUSD 现货代理日频原始点",
                "instrument_type": ref["instrument_type"],
                "unit": "USD/oz", "render": "points", "connect_points": False, "continuity": "unproven",
                "source_id": ref.get("source"), "observed_at": data.get("as_of"),
                "source_refs": [deepcopy(ref)], "storage_ref": reference, "points": points,
                "quality_status": data.get("quality_status", "unknown")})
    return series, gaps


def _chart(snapshot, records, spot, gaps):
    return {"as_of": snapshot.get("snapshot_time"), "series": deepcopy(spot) + _comparison_series(records),
        "comparisons": records, "gaps": deepcopy(gaps), "window_alignment": "independent_windows",
        "constraints": ["各序列保留各自实际日期和单位；不代表同窗一致性。", "仅原始点，连续性未经证明，不连接缺日。"]}


def _reading(view_id, label, sections, **metadata):
    return {"view_id": view_id, "label": label, "sections": sections, "focus_factor_ids": [],
        "factor_conclusion_ids": {}, "research_identity": None, "research_evidence": None,
        "horizon_key": None, "horizon_label": None, "scenario_key": None, "scenario_label": None, **metadata}


def build_research_workbench_views(snapshot, selected, assessment, renderer=None):
    """Return current chart and extra readings bound to this frozen delivery.

    The caller checks selected/renderer attestation and snapshot DB identity.
    Additional readings deliberately carry no model consumption receipts.
    """
    binding = {"snapshot_id": snapshot["snapshot_id"], "run_id": snapshot["run_id"],
        "snapshot_content_hash": _sha256_hex(snapshot)}
    daily = _comparison_records(snapshot, binding, weekly=False)
    weekly = _comparison_records(snapshot, binding, weekly=True)
    spot, gaps = _spot_series(snapshot, binding)
    current_chart = _chart(snapshot, daily, spot, gaps)
    views = []
    # A declared weekly anchor plus a PIT-safe source is background evidence,
    # including partial comparisons. Unrelated daily-only rows cannot enable it.
    candidates = [record for record in weekly if (
        record["observation"].get("weekly_anchor_date") is not None
        or record["observation"].get("weekly_change") is not None)]
    if any(not _boundary_reasons(record["observation"], snapshot.get("snapshot_time")) for record in candidates):
        views.append(_reading("weekly-background", "周度比较证据", {
            "daily_comparison": _chart(snapshot, weekly, spot, gaps),
            "summary": {"title": "周度比较证据", "gap": "仅已存周度比较观察及缺口；独立周度模型结论、方向和消费证据未保存。"}},
            horizon_key="week", horizon_label="一周背景"))
    # Prefer the canonical engine; display is a copy with normalized rule scores.
    # Assessment scenarios are accepted only with explicit conditional status.
    flow = snapshot.get("gold_workflow") or {}
    seen = set()
    for path, container in (("gold_workflow.scenario_engine", flow.get("scenario_engine")),
            ("gold_workflow.scenario_display", flow.get("scenario_display")),
            ("research_assessment", assessment)):
        for index, row in enumerate((container or {}).get("scenarios") or []):
            if not isinstance(row, dict) or row.get("status") != "conditional" or not _text(row.get("id")):
                continue
            identifier = row["id"]
            if identifier in seen:
                continue
            seen.add(identifier)
            # Copy only declared conditions, limitations and verification paths.
            body = {key: deepcopy(row[key]) for key in ("id", "name", "status", "trigger", "macro_confirmation",
                "price_path", "invalidation", "conditions", "limitations", "verification_path", "path",
                "next_verification", "observation_window", "instrument") if key in row}
            if not any(body.get(key) for key in ("trigger", "conditions", "path", "verification_path", "price_path")):
                continue
            if path == "research_assessment":
                if renderer is None:
                    continue
                # The actual renderer attests the final assessment, including
                # fallback generation and post-coordinator report controls.
                reference = {"renderer": {key: getattr(renderer, key) for key in ("snapshot_id", "agent_name", "module", "version")},
                    "path": f"input_payload.research_workbench_source.research_assessment.scenarios[{index}]",
                    "content_hash": _sha256_hex(row)}
            else:
                reference = _reference(binding, f"{path}.scenarios[{index}]", row)
            label = f"条件路径 / 尚未确认：{row.get('name') or identifier}"
            body.update(storage_ref=reference, label=label)
            passages = [body]
            for key in ("trigger", "macro_confirmation", "price_path", "invalidation", "conditions",
                    "limitations", "verification_path", "path", "next_verification", "observation_window"):
                values = row.get(key)
                values = values if isinstance(values, list) else [values]
                for value in values:
                    if isinstance(value, str) and value:
                        # Existing passage readers consume these literal text
                        # aliases; the original complete condition stays above.
                        passages.append({"label": key, "condition": value, "status": "conditional",
                            "storage_ref": deepcopy(reference)})
            views.append(_reading(f"conditional:{identifier}", label,
                {"summary": {"title": label}, "reassessment_paths": passages},
                scenario_key=f"conditional:{identifier}", scenario_label=label,
                horizon_key=row.get("horizon_key"), horizon_label=row.get("horizon_label")))
    return current_chart if current_chart["series"] or gaps else None, views
