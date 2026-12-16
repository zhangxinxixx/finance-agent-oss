"""Separate the unfiltered bulletin chain from the storage strike band.

The formal Black-76 grid uses a zero discount rate. A settlement-research flip
that estimates a discount rate and a timestamp year fraction is a different
number and is not stored here.
"""

from __future__ import annotations

from typing import Any, Mapping

STORAGE_STRIKE_BAND_SCOPE = "storage_strike_band"
UNFILTERED_PARTICIPATION_SCOPE = "unfiltered_bulletin_detail"


def _field(row, name: str) -> int:
    value = row.get(name) if isinstance(row, Mapping) else getattr(row, name, None)
    return int(value or 0)


def modeled_side_totals(rows) -> dict[tuple[str, str], dict[str, int]]:
    totals: dict[tuple[str, str], dict[str, int]] = {}
    for row in rows:
        expiry = str(_value(row, "expiry")).upper()
        side = str(_value(row, "option_type")).upper()
        if not expiry or side not in {"CALL", "PUT"}:
            continue
        bucket = totals.setdefault((expiry, side), {"row_count": 0, "open_interest": 0, "oi_change": 0})
        bucket["row_count"] += 1
        bucket["open_interest"] += _field(row, "open_interest")
        bucket["oi_change"] += _field(row, "oi_change")
    return totals


def _value(row, name: str):
    return row.get(name) if isinstance(row, Mapping) else getattr(row, name, None)


def bulletin_exceeds_modeled(rows, bulletin: Mapping[str, Any] | None) -> bool:
    """True when the unfiltered detail has open interest the modeled rows do not."""

    if not bulletin:
        return False
    modeled = modeled_side_totals(rows)
    for expiry, sides in (bulletin.get("by_expiry") or {}).items():
        if not isinstance(sides, Mapping):
            return False
        for side in ("CALL", "PUT"):
            item = sides.get(side) or {}
            got = modeled.get((str(expiry).upper(), side), {"open_interest": 0, "oi_change": 0, "row_count": 0})
            if any(int(item.get(field) or 0) != got[field] for field in ("open_interest", "oi_change", "row_count")):
                return True
    return False


def selected_month_band_gap(rows, bulletin: Mapping[str, Any]) -> dict[str, Any]:
    """Difference between selected-month bulletin detail and the modeled rows.

    Other contract months in the same bulletin are a separate universe. They
    are not added to this difference.
    """

    modeled = modeled_side_totals(rows)
    by_expiry: dict[str, dict[str, dict[str, dict[str, int]]]] = {}
    outside_rows = outside_oi = outside_change = 0
    modeled_rows = bulletin_rows = 0
    for expiry, sides in (bulletin.get("by_expiry") or {}).items():
        if not isinstance(sides, Mapping):
            continue
        expiry_key = str(expiry).upper()
        month: dict[str, dict[str, dict[str, int]]] = {}
        for side in ("CALL", "PUT"):
            item = sides.get(side) or {}
            got = modeled.get((expiry_key, side), {"row_count": 0, "open_interest": 0, "oi_change": 0})
            printed = {
                "row_count": int(item.get("row_count") or 0),
                "open_interest": int(item.get("open_interest") or 0),
                "oi_change": int(item.get("oi_change") or 0),
            }
            outside = {field: printed[field] - int(got[field]) for field in printed}
            month[side] = {
                "bulletin": printed,
                "modeled": {field: int(got[field]) for field in printed},
                "outside_storage_strike_band": outside,
            }
            outside_rows += outside["row_count"]
            outside_oi += outside["open_interest"]
            outside_change += outside["oi_change"]
            modeled_rows += int(got["row_count"])
            bulletin_rows += printed["row_count"]
        by_expiry[expiry_key] = month
    return {
        "scope": "selected_expiries_only",
        "modeled_row_count": modeled_rows,
        "bulletin_row_count": bulletin_rows,
        "outside_band_row_count": outside_rows,
        "outside_band_open_interest": outside_oi,
        "outside_band_oi_change": outside_change,
        "by_expiry": by_expiry,
        "other_bulletin_months": "not_in_this_difference",
    }


def participation_from_bulletin(
    bulletin: Mapping[str, Any], *, trade_date: str, modeled_rows=None,
) -> dict[str, Any]:
    by_expiry = {}
    for expiry, sides in bulletin["by_expiry"].items():
        by_expiry[str(expiry).upper()] = {
            side: {
                "status": "partial",
                "open_interest": int(sides[side]["open_interest"]),
                "oi_change": int(sides[side]["oi_change"]),
                "total_volume": None,
                "row_count": int(sides[side]["row_count"]),
                "identical_duplicates_removed": 0,
                "conflicting_rows": 0,
            }
            for side in ("CALL", "PUT")
        }
    band = bulletin.get("strike_band") or {}
    anchor = band.get("anchor")
    width = band.get("band")
    band_text = (
        f"存储行权带为锚点 {anchor} ± {width}。"
        if anchor is not None and width is not None else
        "存储行权带已排除部分执行价。"
    )
    gap = selected_month_band_gap(modeled_rows, bulletin) if modeled_rows is not None else None
    gap_text = ""
    if gap is not None:
        gap_text = (
            f"已选到期月的带外差额是 {gap['outside_band_row_count']} 腿、"
            f"{gap['outside_band_open_interest']} 张持仓。"
            "整份公报的其余到期月不计入这组差额。"
        )
    payload = {
        "schema_version": "cme_oi_participation.v1",
        "trade_date": trade_date,
        "status": "partial",
        "by_expiry": by_expiry,
        "scope": UNFILTERED_PARTICIPATION_SCOPE,
        "unit": "contracts",
        "official_total_reconciliation": "matched_unfiltered_detail_coverage",
        "interpretation": (
            "这里是未过滤的公报明细合计，含带外腿。"
            + band_text
            + gap_text
            + "带内 GEX 与 Gamma Flip 使用 r=0、PG62 期货结算和 PG64 日历日计数；"
            "它不是用贴现率和精确时刻年分数计算的结算研究翻转。"
        ),
    }
    if gap is not None:
        payload["schema_version"] = "cme_oi_participation.v2"
        payload["selected_month_band_gap"] = gap
    return payload


def load_unfiltered_bulletin_inventory(db, *, raw_sha256: str, expiries) -> dict[str, Any] | None:
    """Read the unfiltered detail coverage for one archived bulletin, if it is unique."""

    from sqlalchemy import select

    from apps.parsers.cme.strike_filter import edition_strike_filter
    from database.models.cme_evidence import CmeDetailFieldCoverage, CmeParseEvidence

    evidences = list(db.scalars(select(CmeParseEvidence).where(
        CmeParseEvidence.raw_sha256 == raw_sha256,
        CmeParseEvidence.product_code == "OG",
    )))
    unfiltered = [item for item in evidences if edition_strike_filter(item.config_version) is None]
    banded = [item for item in evidences if edition_strike_filter(item.config_version) is not None]
    if len(unfiltered) != 1:
        return None
    evidence = unfiltered[0]
    selected = {str(expiry).upper() for expiry in expiries}
    coverage = list(db.scalars(select(CmeDetailFieldCoverage).where(
        CmeDetailFieldCoverage.evidence_id == evidence.id,
        CmeDetailFieldCoverage.expiry.in_(selected),
        CmeDetailFieldCoverage.presence == "present",
    )))
    if not coverage or any(not row.included for row in coverage):
        return None
    grouped: dict[tuple[str, str], dict[str, int]] = {}
    for row in coverage:
        bucket = grouped.setdefault((row.expiry, row.side), {})
        bucket[row.field_code] = bucket.get(row.field_code, 0) + int(row.observed_value or 0)
        if row.field_code == "open_interest":
            bucket["row_count"] = bucket.get("row_count", 0) + 1
    by_expiry: dict[str, dict[str, dict[str, int]]] = {}
    for expiry in sorted(selected):
        sides = {}
        for side in ("CALL", "PUT"):
            item = grouped.get((expiry, side))
            if item is None or "open_interest" not in item or "oi_change" not in item or "row_count" not in item:
                return None
            sides[side] = {
                "row_count": item["row_count"],
                "open_interest": item["open_interest"],
                "oi_change": item["oi_change"],
            }
        by_expiry[expiry] = sides
    strike_band = None
    if len(banded) == 1:
        parsed = edition_strike_filter(banded[0].config_version)
        if parsed is not None:
            anchor, width = parsed
            strike_band = {"anchor": anchor, "band": width}
    return {
        "evidence_id": evidence.id,
        "by_expiry": by_expiry,
        "strike_band": strike_band,
    }


def band_semantics(semantics: dict[str, Any], bulletin: Mapping[str, Any]) -> dict[str, Any]:
    band = bulletin.get("strike_band") or {}
    updated = dict(semantics)
    updated["scope"] = STORAGE_STRIKE_BAND_SCOPE
    anchor = band.get("anchor")
    width = band.get("band")
    window = f"锚点 {anchor} ± {width}" if anchor is not None and width is not None else "已声明的存储行权带"
    updated["interpretation"] = (
        f"OI-Signed GEX Proxy 只覆盖{window}内、且有结算隐含 IV 的腿。"
        "带外持仓保留在未过滤明细合计中，不进入这条网格。"
        "翻转使用 r=0，不是贴现率结算研究口径。"
        "dealer inventory 未知。"
    )
    return updated
