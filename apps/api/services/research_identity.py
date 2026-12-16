"""One read-only identity and clock contract for research reading surfaces."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from apps.api.schemas.research_identity import (
    ResearchIdentityMissingReasons,
    ResearchIdentityTimes,
    ResearchIdentityV1,
    ResearchSnapshotBinding,
)


def _time(value):
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else None
    except (ValueError, TypeError):
        return None


def _text(value):
    return value.strip() if isinstance(value, str) and value.strip() else None


def _binding_text(value):
    """Return only a canonical non-empty string identity component."""
    return value if isinstance(value, str) and value and value == value.strip() else None


def _snapshot_binding(*, snapshot: dict, snapshot_id, run_id, trade_date) -> ResearchSnapshotBinding:
    """Describe the legacy exact binding test without reading another snapshot."""
    components = (
        ("snapshot_id", snapshot_id, snapshot.get("snapshot_id")),
        ("run_id", run_id, snapshot.get("run_id")),
        ("trade_date", trade_date, snapshot.get("trade_date")),
    )
    if all(
        _binding_text(expected) is not None
        and _binding_text(actual) is not None
        and actual == expected
        for _, expected, actual in components
    ):
        return ResearchSnapshotBinding(status="matched")
    if not snapshot:
        return ResearchSnapshotBinding(
            status="unavailable", reason_codes=["frozen_snapshot_unavailable"]
        )

    reasons = []
    for key, expected, actual in components:
        expected_text = _binding_text(expected)
        actual_text = _binding_text(actual)
        if expected_text is None:
            reasons.append(
                f"expected_{key}_missing"
                if expected is None or expected == ""
                else f"expected_{key}_invalid"
            )
        if actual_text is None:
            reasons.append(
                f"frozen_{key}_missing"
                if actual is None or actual == ""
                else f"frozen_{key}_invalid"
            )
        elif expected_text is not None and actual != expected:
            reasons.append(f"frozen_{key}_mismatch")
    return ResearchSnapshotBinding(
        status="mismatched",
        reason_codes=reasons or ["frozen_snapshot_binding_mismatch"],
    )


def _frozen_metadata(*, snapshot: dict, binding: ResearchSnapshotBinding, stamp: datetime | None):
    """Project only producer-defined, research-level metadata from the bound input.

    ``research_versions.manifest_id`` identifies code/package/Skill provenance,
    not the consumed research data version. The current snapshot producer does
    not define a research-wide scope, lifetime, consumed version, or fact
    lifecycle times, so those values remain null.
    """
    missing = ResearchIdentityMissingReasons(
        scope="research_scope_not_produced",
        consumed_version="research_consumed_version_not_produced",
        valid_until="research_valid_until_not_produced",
        observed_at="research_observed_at_not_produced",
        published_at="research_published_at_not_produced",
        available_at="research_available_at_not_produced",
        ingested_at="research_ingested_at_not_produced",
    )
    if binding.status != "matched":
        reason = "frozen_snapshot_binding_unavailable"
        return {
            "rule_version": None,
            "consumed_version": None,
            "provenance_manifest_id": None,
            "as_of": None,
            "missing_reasons": missing.model_copy(
                update={
                    "rule_version": reason,
                    "provenance_manifest_id": reason,
                    "as_of": reason,
                }
            ),
        }

    versions = snapshot.get("research_versions")
    versions = versions if isinstance(versions, dict) else {}
    rule_version = _binding_text(versions.get("rule_version"))
    provenance_manifest_id = _binding_text(versions.get("manifest_id"))
    raw_stamp = snapshot.get("snapshot_time")
    if rule_version is None:
        missing.rule_version = (
            "research_rule_version_invalid"
            if "rule_version" in versions
            else "research_rule_version_not_produced"
        )
    if provenance_manifest_id is None:
        missing.provenance_manifest_id = (
            "research_provenance_manifest_id_invalid"
            if "manifest_id" in versions
            else "research_provenance_manifest_id_not_produced"
        )
    if stamp is None:
        missing.as_of = (
            "snapshot_time_invalid_or_naive"
            if raw_stamp is not None
            else "snapshot_time_not_produced"
        )
    return {
        "rule_version": rule_version,
        "consumed_version": None,
        "provenance_manifest_id": provenance_manifest_id,
        "as_of": stamp.isoformat() if stamp else None,
        "missing_reasons": missing,
    }


def project_level_validity(level: dict, *, data_as_of=None, historical=False, now=None) -> dict:
    """Expose saved validity bounds; never manufacture a lifetime or activation."""
    clock = now or datetime.now(timezone.utc)
    source_time = _time(level.get("data_as_of") or level.get("as_of") or data_as_of)
    until = level.get("valid_until") or level.get("expiry_date")
    end = _time(until)
    reasons = []
    state = str(level.get("status") or "").casefold()
    if historical:
        status, reasons = "historical", ["historical_research"]
    elif state in {"stale", "invalidated", "expired"} or end is not None and clock >= end:
        status, reasons = "expired", ["level_expired_or_invalidated"]
    elif isinstance(until, str) and len(until) == 10 and until < clock.date().isoformat():
        status, reasons = "expired", ["level_expiry_date_passed"]
    elif source_time is None or source_time > clock:
        status, reasons = "unavailable", ["data_time_unverified"]
    elif end is None:
        status, reasons = "unavailable", ["valid_until_time_unverified"]
    elif state != "active" or level.get("eligible_for_target") is False or not level.get("source_refs"):
        status, reasons = "unavailable", ["level_activation_unverified"]
    else:
        status = "active"
    return {"status": status, "data_as_of": source_time.isoformat() if source_time else None,
            "valid_until": end.isoformat() if end else str(until) if until else None, "reason_codes": reasons}


def build_research_identity(*, report_id, run_id, snapshot_id, trade_date,
                            snapshot=None, generated_at=None, historical=False, now=None) -> dict:
    clock = now or datetime.now(timezone.utc)
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    binding = _snapshot_binding(
        snapshot=snapshot, snapshot_id=snapshot_id, run_id=run_id, trade_date=trade_date
    )
    bound = binding.status == "matched"
    stamp = _time(snapshot.get("snapshot_time")) if bound else None
    # Research from another session remains readable with explicit history status.
    historical = historical or bool(trade_date and str(trade_date) < clock.astimezone(ZoneInfo("Asia/Shanghai")).date().isoformat())
    levels = ((snapshot.get("gold_workflow") or {}).get("key_levels") or []) if bound else []
    states = [project_level_validity(level, data_as_of=stamp, historical=historical, now=clock)
              for level in levels if isinstance(level, dict)]
    if states:
        status = "historical" if historical else "unavailable" if any(s["status"] == "unavailable" for s in states) else "expired" if any(s["status"] == "expired" for s in states) else "active"
        bounds = [_time(s["valid_until"]) for s in states if _time(s["valid_until"]) is not None]
        validity = {"status": status, "data_as_of": stamp.isoformat() if stamp else None,
                    "valid_until": min(bounds).isoformat() if len(bounds) == len(states) else None,
                    "reason_codes": sorted({reason for s in states for reason in s["reason_codes"]})}
    else:
        validity = {"status": "historical" if historical else "unavailable", "data_as_of": stamp.isoformat() if stamp else None,
                    "valid_until": None, "reason_codes": ["key_levels_unavailable"]}
    generated = _time(generated_at)
    metadata = _frozen_metadata(snapshot=snapshot, binding=binding, stamp=stamp)
    return ResearchIdentityV1(
        report_id=_text(report_id),
        run_id=_binding_text(run_id),
        snapshot_id=_binding_text(snapshot_id),
        trade_date=_binding_text(trade_date),
        research_version=_binding_text(snapshot_id) or _binding_text(run_id),
        data_as_of=stamp.isoformat() if stamp else None,
        generated_at=generated.isoformat() if generated else None,
        key_level_validity=validity,
        binding=binding,
        scope=None,
        rule_version=metadata["rule_version"],
        consumed_version=metadata["consumed_version"],
        provenance_manifest_id=metadata["provenance_manifest_id"],
        as_of=metadata["as_of"],
        valid_until=None,
        time_metadata=ResearchIdentityTimes(),
        missing_reasons=metadata["missing_reasons"],
    ).model_dump(mode="json")


def project_research_levels(levels, identity: dict) -> list[dict]:
    return [{**deepcopy(level), "validity": project_level_validity(
        level, data_as_of=identity["data_as_of"],
        historical=identity["key_level_validity"]["status"] == "historical")}
        for level in levels or [] if isinstance(level, dict)]
