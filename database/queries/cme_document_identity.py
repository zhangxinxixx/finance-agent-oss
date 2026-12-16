"""Pure serving identity checks shared by background writers and readers.

No database, typed-tree reconstruction, financial calculation or repair occurs.
Text reports have no machine-readable body identity: their association still
depends on the immutable document FK, content hash and publication ledger.
"""

from datetime import date, datetime


def _source_phase(value):
    """Only explicit source phases qualify; PRELIM is the display alias."""
    if isinstance(value, str):
        if value in ("PRELIMINARY", "PRELIM"):
            return "PRELIMINARY"
        if value == "FINAL":
            return "FINAL"
    return None


def identity_matches(content, *, kind, result, structure):
    """Validate current serving projections; legacy template bodies stay untouched."""
    if kind not in {"snapshot", "decision", "visual_json", "markdown", "html"}:
        return False
    structure_id = getattr(structure, "id", None)
    result_id = getattr(result, "id", None)
    product = getattr(structure, "product_code", None)
    day = getattr(result, "trade_date", None)
    phase = _source_phase(getattr(structure, "source_phase", None))
    if (not isinstance(structure_id, str) or not structure_id
            or not isinstance(result_id, str) or not result_id
            or not isinstance(product, str) or not product
            or not isinstance(day, date) or isinstance(day, datetime)
            or day != getattr(structure, "trade_date", None)
            or product != getattr(result, "product_code", None)
            or phase is None or _source_phase(getattr(result, "source_phase", None)) != phase
            or getattr(structure, "result_kind", None) != "cme_options_structure"):
        return False
    if kind == "decision":
        if (getattr(result, "result_kind", None) != "cme_options_decision"
                or getattr(result, "structure_result_id", None) != structure_id):
            return False
    elif result_id != structure_id or getattr(result, "result_kind", None) != "cme_options_structure":
        return False
    if kind in {"markdown", "html"}:
        return isinstance(content, str)  # body identity is not claimed
    if not isinstance(content, dict):
        return False
    if kind == "snapshot":
        source = content.get("data_source")
        return (content.get("trade_date") == day.isoformat()
                and content.get("snapshot_id") == structure_id
                and isinstance(source, dict) and source.get("product") == product
                and _source_phase(source.get("status")) == phase)
    if kind == "decision":
        meta = content.get("meta")
        quality = content.get("data_quality")
        if not isinstance(meta, dict) or not isinstance(quality, dict):
            return False
        lookback = meta.get("lookback_days")
        return (content.get("schema_version") == "cme_options_decision.v1"
                and meta.get("product") == product
                and meta.get("current_trade_date") == day.isoformat()
                and meta.get("structure_result_id") == structure_id
                and meta.get("result_id") == result_id
                and meta.get("input_snapshot_ids") == [structure_id]
                and isinstance(lookback, int) and not isinstance(lookback, bool)
                and lookback == getattr(result, "lookback_days", None)
                and _source_phase(quality.get("cme_status")) == phase)
    return (content.get("version") == "cme_options_visual_report.v1"
            and content.get("snapshot_id") == structure_id
            and content.get("trade_date") == day.isoformat()
            and content.get("product") == product
            and _source_phase(content.get("data_source_status")) == phase)


__all__ = ["identity_matches"]
