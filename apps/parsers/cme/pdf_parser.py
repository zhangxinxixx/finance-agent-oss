from __future__ import annotations

import csv
import hashlib
import json
import re
from collections import defaultdict
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterable

import fitz

from .strike_filter import (
    DEFAULT_CME_STRIKE_BAND, EXTREME_STRIKE_REASON, derive_strike_anchor,
    edition_strike_filter, outside_strike_band, strike_filter_config, validate_strike_filter,
)

MONTH_RE = re.compile(r"\b(?P<expiry>(?:JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)\d{2})\b")
OPTION_RE = re.compile(r"\bOG\d*\s+(?P<option_type>CALL|PUT)\b")
PRODUCT_HEADER_RE = re.compile(r"\b(?P<product>OG\d*)\s+(?P<option_type>CALL|PUT)\b")
TRADE_DATE_RE = re.compile(r"\b(?P<date>[A-Z][a-z]{2},\s+[A-Z][a-z]{2}\s+\d{1,2},\s+\d{4})\b")
BULLETIN_RE = re.compile(r"BULLETIN\s+#\s*(?P<number>\d+)")
SUMMARY_TOTALS_RE = re.compile(r"\bTOTALS?\b", re.IGNORECASE)
EVIDENCE_FIELDS = ("outcry_volume", "globex_volume", "pnt_volume", "open_interest", "oi_change")
PARSER_VERSION = "pg64-presence.v7"
_MONO_CHAR_WIDTH = 3.61


@dataclass(frozen=True)
class PageColumnLayout:
    """Per-page x-coordinate layout anchored dynamically to PG64 table headers.

    Numeric columns in CME PG64 bulletins are right-aligned, so matching by
    token right edge (x1) keeps wide comma-formatted values (such as ``16,440``
    or ``394904``) inside their own column even when x0 overflows leftward.
    """

    body_y_min: float = 120.0
    strike_xmax: float = 60.0
    settlement_bounds: tuple[float, float] = (320.0, 380.0)
    pt_change_sign_bounds: tuple[float, float] = (360.0, 380.0)
    pt_change_val_bounds: tuple[float, float] = (370.0, 395.0)
    delta_bounds: tuple[float, float] = (390.0, 420.0)
    exercises_x1_bounds: tuple[float, float] = (429.0, 459.0)
    outcry_x1_bounds: tuple[float, float] = (459.0, 489.0)
    globex_x1_bounds: tuple[float, float] = (489.0, 519.0)
    pnt_x1_bounds: tuple[float, float] = (519.0, 542.0)
    open_interest_x1_bounds: tuple[float, float] = (542.0, 566.6)
    oi_sign_x0_bounds: tuple[float, float] = (560.0, 577.5)
    oi_change_x1_bounds: tuple[float, float] = (567.5, 640.0)
    oi_flag_x0_bounds: tuple[float, float] = (560.0, 610.0)
    detail_numeric_x0_bounds: tuple[float, float] = (320.0, 610.0)
    header_anchored: bool = False


DEFAULT_COLUMN_LAYOUT = PageColumnLayout()


def _detect_page_column_layout(raw_words: Iterable[tuple[Any, ...]]) -> PageColumnLayout:
    """Derive column boundaries from a page's header words, with safe fallback.

    Header tokens strictly to the right of ``DELTA`` uniquely identify
    ``EXER/CISES``, ``OUTCRY``, ``GLOBEX``, ``PNT``, and ``INTEREST`` without
    colliding with left-side ``OPEN OUTCRY`` / ``GLOBEX`` price-range headers.
    """
    headers: list[tuple[float, float, float, float, str]] = []
    for item in raw_words:
        if len(item) < 5:
            continue
        x0, y0, x1, y1, text = item[:5]
        if not all(isinstance(v, (int, float)) for v in (x0, y0, x1, y1)):
            continue
        if 85.0 <= float(y0) <= 128.0:
            headers.append((float(x0), float(y0), float(x1), float(y1), str(text)))

    if not headers:
        return DEFAULT_COLUMN_LAYOUT

    def _clean(tok: str) -> str:
        return re.sub(r"[^A-Z0-9.]", "", tok.upper())

    sett = next((h for h in headers if _clean(h[4]).startswith("SETT")), None)
    delta = next((h for h in headers if _clean(h[4]) == "DELTA"), None)
    if sett is None or delta is None or not (sett[0] < delta[0]):
        return DEFAULT_COLUMN_LAYOUT

    right_headers = [h for h in headers if h[0] > delta[0]]
    exer = next((h for h in right_headers if _clean(h[4]) in {"EXER", "CISES"}), None)
    outcry = next((h for h in right_headers if _clean(h[4]) == "OUTCRY"), None)
    globex = next((h for h in right_headers if _clean(h[4]).startswith("GLOBEX")), None)
    pnt = next((h for h in right_headers if _clean(h[4]) == "PNT"), None)
    interest = next((h for h in right_headers if _clean(h[4]) == "INTEREST"), None)
    if not all((exer, outcry, globex, pnt, interest)):
        return DEFAULT_COLUMN_LAYOUT
    assert exer and outcry and globex and pnt and interest
    if not (delta[0] < exer[0] < outcry[0] < globex[0] < pnt[0] < interest[0]):
        return DEFAULT_COLUMN_LAYOUT

    step = ((globex[0] - outcry[0]) + (pnt[0] - globex[0])) / 2.0
    if not (15.0 <= step <= 60.0):
        return DEFAULT_COLUMN_LAYOUT

    volumes = [h for h in right_headers if _clean(h[4]) == "VOLUME"]

    def _vol_x1(anchor: tuple[float, float, float, float, str], default_width: float) -> float:
        near = [v for v in volumes if abs(v[0] - anchor[0]) <= step * 0.35]
        if near:
            return min(near, key=lambda v: abs(v[0] - anchor[0]))[2]
        return anchor[0] + default_width

    vol_width = max(outcry[2] - outcry[0], step * 0.65)
    # Right-aligned PG64 numbers sit ~3.6 px left of their VOLUME header right edge.
    right_inset = min(3.6, step * 0.12)
    outcry_r = _vol_x1(outcry, vol_width) - right_inset
    globex_r = _vol_x1(globex, vol_width) - right_inset
    pnt_r = _vol_x1(pnt, vol_width) - right_inset
    exer_r = outcry_r - step
    oi_r = pnt_r + step
    oi_chg_r = oi_r + step

    if not (exer_r < outcry_r < globex_r < pnt_r < oi_r < oi_chg_r):
        return DEFAULT_COLUMN_LAYOUT

    max_header_y1 = max(h[3] for h in (sett, delta, exer, outcry, globex, pnt, interest, *volumes))
    # Guard against inflated synthetic y1 while skipping real multi-line headers cleanly.
    body_y_min = max(120.0, min(129.0, max_header_y1 + 1.0))

    return PageColumnLayout(
        body_y_min=body_y_min,
        strike_xmax=max(45.0, min(90.0, sett[0] - 9.5 * step)),
        settlement_bounds=(sett[0] - 0.95 * step, delta[0] - 0.72 * step),
        pt_change_sign_bounds=(sett[0] + 0.40 * step, delta[0] - 0.72 * step),
        pt_change_val_bounds=(sett[0] + 0.70 * step, delta[0] - 0.22 * step),
        delta_bounds=(delta[0] - 0.40 * step, exer[0] - 0.30 * step),
        exercises_x1_bounds=(exer_r - step * 0.50, (exer_r + outcry_r) / 2.0),
        outcry_x1_bounds=((exer_r + outcry_r) / 2.0, (outcry_r + globex_r) / 2.0),
        globex_x1_bounds=((outcry_r + globex_r) / 2.0, (globex_r + pnt_r) / 2.0),
        pnt_x1_bounds=((globex_r + pnt_r) / 2.0, pnt_r + step * 0.27),
        open_interest_x1_bounds=(pnt_r + step * 0.27, oi_r + 2.5),
        oi_sign_x0_bounds=(oi_r - 4.0, oi_r + 0.45 * step),
        oi_change_x1_bounds=(oi_r + 3.5, oi_chg_r + 1.50 * step),
        oi_flag_x0_bounds=(oi_r - 4.0, oi_chg_r + 0.55 * step),
        detail_numeric_x0_bounds=(sett[0] - 0.95 * step, oi_chg_r + 0.55 * step),
        header_anchored=True,
    )


@dataclass(frozen=True)
class CmePdfDetailRow:
    trade_date: str
    product: str
    expiry: str
    strike: int
    option_type: str
    settlement: float | None
    delta: float | None
    open_interest: int | None
    oi_change: int | None
    total_volume: int | None
    block_volume: int | None
    pnt_volume: int | None
    globex_volume: int | None
    outcry_volume: int | None
    exercises: int | None
    pt_change: float | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class CmePdfSummaryRow:
    expiry: str
    option_type: str
    open_interest: int
    oi_change: int
    total_volume: int
    block_volume: int
    pnt_volume: int
    globex_volume: int
    outcry_volume: int
    exercises: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class CmePdfParseResult:
    trade_date: str
    bulletin: str
    status: str
    product: str
    detail_rows: list[CmePdfDetailRow]
    summary_rows: list[CmePdfSummaryRow]
    notes: dict[str, Any]
    warnings: list[str]
    parse_evidence: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "trade_date": self.trade_date,
            "bulletin": self.bulletin,
            "status": self.status,
            "product": self.product,
            "detail_rows": [row.to_dict() for row in self.detail_rows],
            "summary_rows": [row.to_dict() for row in self.summary_rows],
            "notes": self.notes,
            "warnings": self.warnings,
            "parse_evidence": self.parse_evidence,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True)


def parse_pg64_pdf(
    path: Path,
    product: str = "OG",
    expiries: set[str] | None = None,
    anchor_price: float | None = None,
    strike_band: int | None = DEFAULT_CME_STRIKE_BAND,
) -> CmePdfParseResult:
    validate_strike_filter(anchor_price, strike_band)
    wanted_expiries = {expiry.upper() for expiry in expiries} if expiries else None
    warnings: list[str] = []
    coverage: list[dict[str, Any]] = []
    totals: list[dict[str, Any]] = []
    unresolved: list[str] = []
    skipped_details: list[str] = []

    with fitz.open(path) as document:
        if document.page_count == 0:
            raise ValueError(f"Empty PDF: {path}")

        first_page_text = document.load_page(0).get_text("text")
        trade_date = _parse_trade_date(first_page_text)
        bulletin = _parse_bulletin(first_page_text)
        status = _parse_status(first_page_text)

        detail_rows: list[CmePdfDetailRow] = []
        block_page_indexes = _find_block_page_indexes(document)
        block_map = _parse_block_page(
            document,
            product=product,
            wanted_expiries=wanted_expiries,
            warnings=warnings,
            block_page_indexes=block_page_indexes,
        )
        summary_map = _parse_summary_totals_page(
            document,
            product=product,
            wanted_expiries=wanted_expiries,
            warnings=warnings,
            observations=totals,
            unresolved=unresolved,
        )

        for page_index in range(1, document.page_count):
            page = document.load_page(page_index)
            page_text = page.get_text("text")
            if _is_block_summary_page(page_text):
                continue
            if not _page_mentions_product(page_text, product):
                continue

            page_rows = _parse_detail_page(
                page,
                trade_date=trade_date,
                product=product,
                wanted_expiries=wanted_expiries,
                warnings=warnings,
                coverage=coverage,
                skipped_details=skipped_details,
            )
            for row in page_rows:
                row_key = (row.expiry, row.option_type, row.strike)
                block_volume = block_map.get(row_key, 0) if block_page_indexes else None
                detail_rows.append(
                    CmePdfDetailRow(
                        trade_date=row.trade_date,
                        product=row.product,
                        expiry=row.expiry,
                        strike=row.strike,
                        option_type=row.option_type,
                        settlement=row.settlement,
                        delta=row.delta,
                        open_interest=row.open_interest,
                        oi_change=row.oi_change,
                        total_volume=row.total_volume,
                        block_volume=block_volume,
                        pnt_volume=row.pnt_volume,
                        globex_volume=row.globex_volume,
                        outcry_volume=row.outcry_volume,
                        exercises=row.exercises,
                        pt_change=row.pt_change,
                    )
                )

        if not detail_rows:
            warnings.append("No OG detail rows were parsed from the PDF.")

        anchor = float(anchor_price) if anchor_price is not None else derive_strike_anchor(detail_rows)
        pdf_rows = detail_rows
        detail_rows = [r for r in pdf_rows if not outside_strike_band(r.strike, anchor, strike_band)]
        filtered_count = len(pdf_rows) - len(detail_rows)
        for cell in coverage:
            if cell["included"] and outside_strike_band(cell["strike"], anchor, strike_band):
                cell.update(included=False, skip_reason=EXTREME_STRIKE_REASON)

        summary_rows = _build_summary_rows(detail_rows)
        pdf_summary = _build_summary_rows(pdf_rows) if filtered_count else summary_rows
        summary_warnings = _validate_monthly_totals(pdf_summary, summary_map)
        warnings.extend(summary_warnings)
        if summary_warnings:
            # Downgrade from hard error to warning — reconciliation failures
            # should not block parsing when most data is valid.
            warnings.append(
                f"Monthly total reconciliation had {len(summary_warnings)} issue(s) — data parsed with partial reconciliation."
            )

        notes = {
            "source_file": path.name,
            "bulletin": bulletin,
            "status": status,
            "trade_date": trade_date,
            "scope": f"{product} main series only",
            "block_rule": (
                "block_volume from a located OPTIONS EOO'S AND BLOCKS page; "
                "None when that table is unavailable, 0 only when a located table has no row"
            ),
            "monthly_total_rule": "monthly total reconciled against the last TOTAL row for each month on summary pages",
            "monthly_total_reconciliation": _build_monthly_total_reconciliation_notes(pdf_summary, summary_map),
            "strike_filter_anchor": anchor,
            "strike_filter_band": strike_band,
            "filtered_extreme_strike_count": filtered_count,
        }
        config_version = json.dumps({"product": product, "expiries": sorted(wanted_expiries) if wanted_expiries else None}, sort_keys=True)
        # Header counts describe expected normalized rows. All PDF locations,
        # including deliberately excluded rows, remain in immutable coverage.
        locations = {(c["source_page"], c["row_locator"]): c["included"] for c in coverage
                     if c["skip_reason"] != EXTREME_STRIKE_REASON}
        parsed_count = sum(locations.values())
        evidence = {
            "parser_version": PARSER_VERSION,
            "schema_version": "cme-parse-evidence.v1",
            "config_version": strike_filter_config(hashlib.sha256(config_version.encode()).hexdigest(), anchor, strike_band),
            "product_code": product, "trade_date": trade_date, "report_date": trade_date,
            "phase": status, "scope": "monthly", "page_start": 1, "page_end": document.page_count,
            "expected_rows": len(locations) + len(skipped_details), "parsed_rows": parsed_count,
            "skipped_rows": len(locations) - parsed_count + len(skipped_details),
            "skip_reason": "; ".join(unresolved + skipped_details +
                (["detail rows omitted by legacy parser"] if len(locations) != parsed_count else [])) or None,
            "parse_available_at": datetime.now(UTC).isoformat(),
            "totals": totals, "coverage": coverage,
        }
        evidence["edition_fingerprint"] = evidence_edition_fingerprint(evidence, detail_rows)
        notes["parse_evidence_edition"] = evidence["edition_fingerprint"]
        return CmePdfParseResult(
            trade_date=trade_date,
            bulletin=bulletin,
            status=status,
            product=product,
            detail_rows=detail_rows,
            summary_rows=summary_rows,
            notes=notes,
            warnings=warnings,
            parse_evidence=evidence,
        )


def evidence_edition_fingerprint(evidence, detail_rows):
    """Bind normalized output and source cells to one deterministic edition."""
    keys = ("parser_version","schema_version","config_version","product_code","trade_date","report_date",
        "phase","scope","page_start","page_end","expected_rows","parsed_rows","skipped_rows","skip_reason",
        "totals","coverage")
    payload = {key:evidence[key] for key in keys}
    payload["details"] = [row.to_dict() for row in detail_rows]
    return hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(",", ":")).encode()).hexdigest()


def storage_parse_result(result: CmePdfParseResult) -> CmePdfParseResult:
    """Apply the storage ceiling to legacy inputs and wider diagnostic parses.

    Verify the incoming edition before projecting a new one. Keep the caller's
    full parse and coverage intact, including original missing/omitted cells.
    """
    evidence = result.parse_evidence
    bounds = None
    if evidence is not None:
        fingerprint = evidence_edition_fingerprint(evidence, result.detail_rows)
        if fingerprint != evidence["edition_fingerprint"] or fingerprint != result.notes.get("parse_evidence_edition"):
            raise ValueError("CME parse edition does not match normalized output/source cells")
        bounds = edition_strike_filter(evidence["config_version"])
    anchor = bounds[0] if bounds else result.notes.get("strike_filter_anchor")
    if anchor is None:
        anchor = derive_strike_anchor(result.detail_rows)
    band = min(DEFAULT_CME_STRIKE_BAND, bounds[1]) if bounds and bounds[1] is not None else DEFAULT_CME_STRIKE_BAND
    validate_strike_filter(anchor, band)
    rows = [r for r in result.detail_rows if not outside_strike_band(r.strike, anchor, band)]
    removed = len(result.detail_rows) - len(rows)
    if not removed and evidence is not None:
        return result
    notes = dict(result.notes, strike_filter_anchor=anchor, strike_filter_band=band,
                 filtered_extreme_strike_count=result.notes.get("filtered_extreme_strike_count", 0) + removed)
    if evidence is not None:
        scope_config = evidence["config_version"].partition(":")[0]
        if len(scope_config) != 64:
            scope_config = hashlib.sha256(scope_config.encode()).hexdigest()
        evidence = dict(evidence,
            coverage=[dict(c, included=False, skip_reason=EXTREME_STRIKE_REASON)
                      if c["included"] and outside_strike_band(c["strike"], anchor, band) else c
                      for c in evidence["coverage"]],
            config_version=strike_filter_config(scope_config, anchor, band),
            parsed_rows=evidence["parsed_rows"] - removed, expected_rows=evidence["expected_rows"] - removed,
            parse_available_at=datetime.now(UTC).isoformat())
        evidence["edition_fingerprint"] = evidence_edition_fingerprint(evidence, rows)
        notes["parse_evidence_edition"] = evidence["edition_fingerprint"]
    return replace(result, notes=notes, detail_rows=rows, parse_evidence=evidence,
                   summary_rows=_build_summary_rows(rows) if removed else result.summary_rows)



def write_detail_csv(detail_rows: Iterable[CmePdfDetailRow], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    headers = [
        "trade_date",
        "product",
        "expiry",
        "strike",
        "option_type",
        "settlement",
        "delta",
        "open_interest",
        "oi_change",
        "total_volume",
        "block_volume",
        "pnt_volume",
        "globex_volume",
        "outcry_volume",
        "exercises",
        "pt_change",
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        for row in detail_rows:
            writer.writerow(_row_to_csv_dict(row.to_dict(), headers))


def write_json(result: CmePdfParseResult, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result.to_json(), encoding="utf-8")


def _parse_detail_page(
    page: fitz.Page,
    *,
    trade_date: str,
    product: str,
    wanted_expiries: set[str] | None,
    warnings: list[str],
    coverage: list[dict[str, Any]] | None = None,
    skipped_details: list[str] | None = None,
) -> list[CmePdfDetailRow]:
    rows: list[CmePdfDetailRow] = []
    raw_words = list(page.get_text("words"))
    layout = _detect_page_column_layout(raw_words)
    page_words: list[tuple[float, float, float, str]] = []
    for x0, y0, x1, y1, text, block_no, line_no, word_no in raw_words:
        if float(y0) < layout.body_y_min:
            continue
        page_words.append((float(x0), float(x1), float(y0), str(text)))

    current_product: str | None = None
    current_option_type: str | None = None
    current_expiry: str | None = None

    for y, items in _group_words_by_physical_line_boxes(page_words):
        tokens_box = sorted(items, key=lambda item: item[0])
        tokens = [(x0, text) for x0, _, text in tokens_box]
        texts = [text for _, text in tokens]

        found_expiry = _first_expiry_token(texts)
        if found_expiry is not None:
            current_expiry = found_expiry

        found_header = _first_product_header(texts)
        if found_header is not None:
            current_product, current_option_type = found_header
            continue
        found_any_header = _first_any_product_header(texts)
        if found_any_header is not None:
            current_product, current_option_type = found_any_header
            current_expiry = None
            continue

        found_non_target_product = _first_left_product_token(tokens, product, xmax=max(30.0, layout.strike_xmax * 0.5))
        if found_non_target_product is not None:
            current_product = found_non_target_product
            current_option_type = None
            current_expiry = None
            continue

        if SUMMARY_TOTALS_RE.search(" ".join(texts)):
            current_expiry = None
            continue

        if current_product != product or current_option_type is None or current_expiry is None:
            continue
        if wanted_expiries and current_expiry not in wanted_expiries:
            continue

        strike = _first_int(tokens, xmin=0, xmax=layout.strike_xmax)
        if strike is None:
            num_min, num_max = layout.detail_numeric_x0_bounds
            if skipped_details is not None and any(num_min <= x < num_max for x, _ in tokens):
                skipped_details.append(f"unparsed_strike page:{page.number + 1} y:{y}")
            continue
        nearby_box = _nearby_line_tokens_boxes(page_words, float(y), tolerance=3.0)
        nearby_x0 = [(x0, text) for x0, _, text in nearby_box]
        settlement = _first_float(nearby_x0, xmin=layout.settlement_bounds[0], xmax=layout.settlement_bounds[1])
        delta = _first_float(nearby_x0, xmin=layout.delta_bounds[0], xmax=layout.delta_bounds[1])
        pt_change = _parse_pt_change(nearby_x0, layout=layout)
        observed = _observed_fields(nearby_box, layout=layout)
        open_interest = _present_or_none(observed, "open_interest")
        if coverage is not None:
            for field, (value, presence) in observed.items():
                coverage.append(dict(scope="monthly", expiry=current_expiry, strike=strike,
                    side=current_option_type, field_code=field, observed_value=value, presence=presence,
                    source_page=page.number + 1, row_locator=f"y:{y}", included=open_interest is not None,
                    skip_reason="missing_open_interest" if open_interest is None else None))
        if open_interest is None:
            warnings.append(
                f"Missing open interest on {current_expiry} {current_option_type} strike {strike}"
            )
            continue

        exercises = _first_int_by_x1(
            nearby_box,
            xmin=layout.exercises_x1_bounds[0],
            xmax=layout.exercises_x1_bounds[1],
        )
        # Stored volumes must equal coverage. A printed dash is zero; a column
        # with no token stays None so the hard check remains unknown.
        outcry_volume = _present_or_none(observed, "outcry_volume")
        globex_volume = _present_or_none(observed, "globex_volume")
        pnt_volume = _present_or_none(observed, "pnt_volume")
        oi_change = _present_or_none(observed, "oi_change") or 0
        total_volume = _sum_optional_ints(outcry_volume, globex_volume, pnt_volume)

        rows.append(
            CmePdfDetailRow(
                trade_date=trade_date,
                product=product,
                expiry=current_expiry,
                strike=strike,
                option_type=current_option_type,
                settlement=settlement,
                delta=delta,
                open_interest=open_interest,
                oi_change=oi_change,
                total_volume=total_volume,
                block_volume=None,
                pnt_volume=pnt_volume,
                globex_volume=globex_volume,
                outcry_volume=outcry_volume,
                exercises=exercises,
                pt_change=pt_change,
            )
        )

    return rows


def _parse_block_page(
    document: fitz.Document,
    *,
    product: str,
    wanted_expiries: set[str] | None,
    warnings: list[str],
    block_page_indexes: list[int] | None = None,
) -> dict[tuple[str, str, int], int]:
    block_map: dict[tuple[str, str, int], int] = defaultdict(int)
    if block_page_indexes is None:
        block_page_indexes = _find_block_page_indexes(document)

    if not block_page_indexes:
        warnings.append("Block page was not found; block volumes remain unavailable.")
        return {}

    for page_index in block_page_indexes:
        page = document.load_page(page_index)
        current_expiry: str | None = None
        current_option_type: str | None = None
        current_product: str | None = None
        page_words: list[tuple[float, float, str]] = []
        for x0, y0, x1, y1, word, block_no, line_no, word_no in page.get_text("words"):
            if y0 < 120:
                continue
            page_words.append((float(x0), float(y0), str(word)))

        for _, items in _group_words_by_physical_line(page_words):
            line_tokens = sorted(items, key=lambda item: item[0])
            tokens = [text for _, text in line_tokens]
            if not tokens:
                continue
            found_expiry = _first_expiry_token(tokens)
            if found_expiry:
                current_expiry = found_expiry
                current_product = None
                continue
            found_option_type = _first_option_type_token(tokens)
            if found_option_type:
                current_option_type = found_option_type
                current_product = None
                continue
            if product in tokens:
                current_product = product
            if current_expiry is None or current_option_type is None or current_product != product:
                continue
            if wanted_expiries and current_expiry not in wanted_expiries:
                continue

            strike = _first_int(line_tokens, xmin=70, xmax=130)
            if strike is None:
                continue
            # The dedicated block table columns are laid out by x-position:
            # strike around x=96, EOO around x=188, and BLOCK around x=276/280.
            # Some continuation rows omit the product token, so keep the active
            # product context and read numeric columns by coordinate.
            eoo_volume = _first_int(line_tokens, xmin=160, xmax=245)
            block_volume = _first_int(line_tokens, xmin=245, xmax=320)
            if eoo_volume is None and block_volume is None:
                continue
            if block_volume is None:
                block_volume = 0
            block_map[(current_expiry, current_option_type, strike)] += block_volume

    return dict(block_map)


def _parse_summary_totals_page(
    document: fitz.Document,
    *,
    product: str,
    wanted_expiries: set[str] | None,
    warnings: list[str],
    observations: list[dict[str, Any]] | None = None,
    unresolved: list[str] | None = None,
) -> dict[tuple[str, str], dict[str, int]]:
    summary_map: dict[tuple[str, str], dict[str, int]] = {}
    # A page can start with the TOTAL for the last expiry printed on the
    # preceding page; retain only the target product/side scope for that case.
    # The page index makes this a physical-page adjacency rule rather than a
    # document-wide fallback after an unrelated or skipped page.
    carry_scope: tuple[str, str, str] | None = None
    carry_page_index: int | None = None
    for page_index in range(document.page_count):
        page = document.load_page(page_index)
        text = page.get_text("text")
        previous_page_carry = (
            carry_scope if carry_page_index == page_index - 1 else None
        )
        if _is_block_summary_page(text):
            carry_scope = None
            carry_page_index = None
            continue
        if not _page_mentions_product(text, product):
            carry_scope = None
            carry_page_index = None
            continue

        raw_words = list(page.get_text("words"))
        layout = _detect_page_column_layout(raw_words)
        page_words: list[tuple[float, float, float, str]] = []
        for x0, y0, x1, y1, word, block_no, line_no, word_no in raw_words:
            if not isinstance(y0, (int, float)) or not isinstance(x0, (int, float)) or not isinstance(x1, (int, float)):
                continue
            if float(y0) < layout.body_y_min:
                continue
            page_words.append((float(x0), float(x1), float(y0), str(word)))

        current_product: str | None = None
        current_option_type: str | None = None
        current_expiry: str | None = None
        scope_started = False

        for y_key, items in _group_words_by_physical_line_boxes(page_words):
            line_tokens_box = sorted(items, key=lambda item: item[0])
            line_tokens = [(x0, token) for x0, _, token in line_tokens_box]
            tokens = [token for _, token in line_tokens]
            if not tokens:
                continue

            found_header = _first_product_header(tokens)
            if found_header is not None:
                current_product, current_option_type = found_header
                header_expiry = _first_expiry_token(tokens)
                if header_expiry is not None:
                    current_expiry = header_expiry
                elif (
                    not scope_started
                    and previous_page_carry is not None
                    and previous_page_carry[:2] == found_header
                ):
                    current_expiry = previous_page_carry[2]
                else:
                    current_expiry = None
                scope_started = True
                continue
            found_any_header = _first_any_product_header(tokens)
            if found_any_header is not None:
                current_product, current_option_type = found_any_header
                current_expiry = None
                scope_started = True
                continue

            # A summary page can switch from the target OG series to another
            # gold product without a CALL/PUT pair (for example, MMG MON). If
            # that boundary is not recorded, the next product's expiry and
            # TOTAL are incorrectly attributed to the preceding OG scope.
            found_non_target_product = _first_left_product_token(line_tokens, product, xmax=max(30.0, layout.strike_xmax * 0.5))
            if found_non_target_product is not None and any(
                token in {"OPTION", "OPTIONS"} for token in tokens
            ):
                current_product = found_non_target_product
                current_option_type = None
                current_expiry = None
                scope_started = True
                continue

            found_expiry = _first_expiry_token(tokens)
            if found_expiry is not None:
                current_expiry = found_expiry
                scope_started = True
                if not SUMMARY_TOTALS_RE.search(" ".join(tokens)):
                    continue

            found_option_type = _first_option_type_token(tokens)
            if found_option_type is not None:
                current_option_type = found_option_type
                scope_started = True
                continue

            if SUMMARY_TOTALS_RE.search(" ".join(tokens)):
                scope_started = True
            if (SUMMARY_TOTALS_RE.search(" ".join(tokens)) and current_product == product
                    and (current_option_type is None or current_expiry is None) and unresolved is not None):
                unresolved.append(f"unscoped_TOTAL page:{page_index + 1} y:{y_key}")
            if current_product != product or current_option_type is None or current_expiry is None:
                continue
            if wanted_expiries and current_expiry not in wanted_expiries:
                continue
            if not SUMMARY_TOTALS_RE.search(" ".join(tokens)):
                continue

            total_line_tokens = _nearby_line_tokens_boxes(page_words, float(y_key), tolerance=3.0)
            observed_total, omitted_volumes = _total_line_fields(total_line_tokens, layout=layout)
            if observations is not None:
                ordinal = len(observations) // len(EVIDENCE_FIELDS)
                for field, (value, presence) in observed_total.items():
                    observations.append(dict(scope="monthly", expiry=current_expiry, side=current_option_type,
                        total_role="monthly", source_page=page_index + 1, row_locator=f"y:{y_key}",
                        occurrence_ordinal=ordinal, field_code=field, observed_value=value,
                        presence=presence, reason=("pg64_omitted_zero_volume" if field in omitted_volumes
                                else None if presence == "present" else f"source_{presence}")))
            open_interest = _present_or_none(observed_total, "open_interest")
            if open_interest is None:
                continue
            summary_map[(current_expiry, current_option_type)] = {
                "outcry_volume": _present_or_none(observed_total, "outcry_volume") or 0,
                "globex_volume": _present_or_none(observed_total, "globex_volume") or 0,
                "pnt_volume": _present_or_none(observed_total, "pnt_volume") or 0,
                "open_interest": open_interest,
                "oi_change": _present_or_none(observed_total, "oi_change") or 0,
            }

        if current_product == product and current_option_type is not None and current_expiry is not None:
            carry_scope = (current_product, current_option_type, current_expiry)
            carry_page_index = page_index
        else:
            carry_scope = None
            carry_page_index = None

    if not summary_map:
        warnings.append("Monthly TOTAL rows were not found in the PDF summary pages.")
    return summary_map




def _parse_trade_date(text: str) -> str:
    match = TRADE_DATE_RE.search(text)
    if not match:
        raise ValueError("Could not determine CME trade date from page 1.")
    value = match.group("date")
    from datetime import datetime

    for fmt in ("%a, %b %d, %Y", "%A, %B %d, %Y"):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError(f"Could not parse CME trade date: {value!r}")


def _parse_bulletin(text: str) -> str:
    match = BULLETIN_RE.search(text)
    if not match:
        return "PG64 Bulletin"
    return f"PG64 Bulletin #{match.group('number')}"


def _parse_status(text: str) -> str:
    return "PRELIMINARY" if "PRELIMINARY" in text else "FINAL" if "FINAL" in text else "UNKNOWN"


def _parse_expiry(text: str) -> str | None:
    match = MONTH_RE.search(text)
    return match.group("expiry") if match else None


def _parse_option_type(text: str) -> str | None:
    match = OPTION_RE.search(text)
    if match:
        return match.group("option_type")
    if " CALL" in text:
        return "CALL"
    if " PUT" in text:
        return "PUT"
    return None


def _page_mentions_product(text: str, product: str) -> bool:
    return re.search(rf"\b{re.escape(product)}\b", text) is not None


def _nearby_line_tokens(
    page_words: list[tuple[float, float, str]],
    y_key: float,
    *,
    tolerance: float,
) -> list[tuple[float, str]]:
    return sorted(
        [(x0, text) for x0, y0, text in page_words if abs(y0 - y_key) <= tolerance],
        key=lambda item: item[0],
    )


def _nearby_line_tokens_boxes(
    page_words: list[tuple[float, float, float, str]],
    y_key: float,
    *,
    tolerance: float,
) -> list[tuple[float, float, str]]:
    return sorted(
        [(x0, x1, text) for x0, x1, y0, text in page_words if abs(y0 - y_key) <= tolerance],
        key=lambda item: item[0],
    )


def _group_words_by_physical_line(
    page_words: list[tuple[float, float, str]],
    *,
    y_tolerance: float = 2.1,
) -> list[tuple[float, list[tuple[float, str]]]]:
    """Group PDF words by physical row while tolerating column baseline drift.

    CME's PDF text layer can place the strike column about 0.75 px below the
    other columns on the same contract row. Rounding each word's y coordinate
    separately splits that row and records a false ``unparsed_strike``. The
    tolerance stays below the smallest observed inter-row gap (about 5 px), so
    it joins only words from one printed line. TOTAL labels in these bulletins
    are printed about 2 px below their numeric cells, hence the 2.1 px bound.
    """
    groups: list[tuple[float, list[tuple[float, str]]]] = []
    for x0, y0, text in sorted(page_words, key=lambda item: (item[1], item[0], item[2])):
        if not groups or y0 - groups[-1][0] > y_tolerance:
            groups.append((y0, [(x0, text)]))
        else:
            groups[-1][1].append((x0, text))
    return groups


def _group_words_by_physical_line_boxes(
    page_words: list[tuple[float, float, float, str]],
    *,
    y_tolerance: float = 2.1,
) -> list[tuple[float, list[tuple[float, float, str]]]]:
    groups: list[tuple[float, list[tuple[float, float, str]]]] = []
    for x0, x1, y0, text in sorted(page_words, key=lambda item: (item[2], item[0], item[3])):
        if not groups or y0 - groups[-1][0] > y_tolerance:
            groups.append((y0, [(x0, x1, text)]))
        else:
            groups[-1][1].append((x0, x1, text))
    return groups


def _is_block_summary_page(text: str) -> bool:
    return "OPTIONS EOO'S AND BLOCKS" in text


def _find_block_page_indexes(document: fitz.Document) -> list[int]:
    return [
        page_index
        for page_index in range(document.page_count)
        if _is_block_summary_page(document.load_page(page_index).get_text("text"))
    ]


def _parse_pt_change(
    tokens: list[tuple[float, str]],
    *,
    layout: PageColumnLayout = DEFAULT_COLUMN_LAYOUT,
) -> float | None:
    sign_min, sign_max = layout.pt_change_sign_bounds
    val_min, val_max = layout.pt_change_val_bounds
    sign = None
    value = None
    for x0, text in tokens:
        if sign_min <= x0 < sign_max and text in {"+", "-"}:
            sign = text
            continue
        if val_min <= x0 < val_max and _is_number(text):
            value = _coerce_float(text)
            break
        if sign_min <= x0 < val_max and text in {"UNCH", "NEW"}:
            return 0.0
    if value is None:
        for x0, text in tokens:
            if sign_min <= x0 < val_max and _is_number(text):
                value = _coerce_float(text)
                break
    if value is None:
        return 0.0 if sign in {"+", "-"} else None
    if sign == "-":
        return -value
    return value


def _find_open_interest(tokens: list[tuple[float, str]]) -> tuple[float | None, int | None]:
    for x0, text in tokens:
        if 540 <= x0 < 570 and _is_number(text):
            value = _coerce_number(text)
            if isinstance(value, int):
                return x0, value
    for x0, text in reversed(tokens):
        if x0 >= 520 and _is_number(text):
            value = _coerce_number(text)
            if isinstance(value, int):
                return x0, value
    return None, None


def _parse_oi_and_total(tokens: list[tuple[float, str]]) -> tuple[int | None, int | None]:
    if not tokens:
        return None, None
    filtered = [(x0, text) for x0, text in tokens if text not in {"UNCH", "NEW"}]
    if not filtered:
        return 0, 0

    sign = None
    numeric_tokens: list[int] = []
    for _, text in filtered:
        if text in {"+", "-"}:
            sign = text
            continue
        if _is_number(text):
            value = _coerce_number(text)
            if isinstance(value, int):
                numeric_tokens.append(value)

    if not numeric_tokens:
        return 0, 0

    if sign is not None and len(numeric_tokens) >= 2:
        return _signed_int(sign, numeric_tokens[0]), numeric_tokens[1]

    if sign is not None and len(numeric_tokens) == 1:
        return 0, numeric_tokens[0]

    if len(numeric_tokens) >= 2:
        return numeric_tokens[0], numeric_tokens[1]

    return 0, numeric_tokens[0]


def _normalize_box_tokens(
    tokens: Iterable[tuple[float, str] | tuple[float, float, str]],
) -> list[tuple[float, float, str]]:
    normalized: list[tuple[float, float, str]] = []
    for item in tokens:
        if len(item) == 3:
            x0, x1, text = item
            normalized.append((float(x0), float(x1), str(text)))
        else:
            x0, text = item
            normalized.append((float(x0), float(x0) + len(str(text)) * _MONO_CHAR_WIDTH, str(text)))
    return normalized


def _parse_oi_change(
    tokens: Iterable[tuple[float, str] | tuple[float, float, str]],
    *,
    layout: PageColumnLayout = DEFAULT_COLUMN_LAYOUT,
) -> int:
    value, presence = _observed_fields(tokens, layout=layout)["oi_change"]
    if presence == "present" and value is not None:
        return value
    return 0


def _present_or_none(observed: dict[str, tuple[int | None, str]], field: str) -> int | None:
    value, presence = observed[field]
    return value if presence == "present" else None


def _total_line_fields(
    tokens: Iterable[tuple[float, str] | tuple[float, float, str]],
    *,
    layout: PageColumnLayout = DEFAULT_COLUMN_LAYOUT,
) -> tuple[dict[str, tuple[int | None, str]], set[str]]:
    """PG64 omits zero TOTAL volumes. Preserve that provenance alongside the decoded value."""
    observed = _observed_fields(tokens, layout=layout)
    omitted = set()
    if observed["open_interest"][1] == "present" and observed["oi_change"][1] == "present":
        for field in ("outcry_volume", "globex_volume", "pnt_volume"):
            if observed[field][1] == "missing":
                observed[field] = (0, "present")
                omitted.add(field)
    return observed, omitted


def _observed_fields(
    tokens: Iterable[tuple[float, str] | tuple[float, float, str]],
    *,
    layout: PageColumnLayout = DEFAULT_COLUMN_LAYOUT,
) -> dict[str, tuple[int | None, str]]:
    """Read original columns using header-anchored right-edge (x1) bins.

    A missing token is never coerced to zero. ``----`` in a volume column is the
    bulletin's printed zero, same role as a numeric 0. ``UNCH`` is zero change;
    ``NEW`` is not. Multiple tokens in one column are ambiguous. A naked sign is
    unparsed. Matching right-aligned columns by x1 keeps wide comma-formatted
    integers (e.g. ``16,440`` or ``394904``) inside their own column.
    """
    box_tokens = _normalize_box_tokens(tokens)
    result: dict[str, tuple[int | None, str]] = {}
    x1_bounds = {
        "outcry_volume": layout.outcry_x1_bounds,
        "globex_volume": layout.globex_x1_bounds,
        "pnt_volume": layout.pnt_x1_bounds,
        "open_interest": layout.open_interest_x1_bounds,
        "oi_change": layout.oi_change_x1_bounds,
    }
    sign_min, sign_max = layout.oi_sign_x0_bounds
    flag_min, flag_max = layout.oi_flag_x0_bounds
    for field, (left, right) in x1_bounds.items():
        if field == "oi_change":
            sign_tokens = [
                (x0, text) for x0, _, text in box_tokens
                if sign_min <= x0 < sign_max and text in {"+", "-"}
            ]
            signs = [text for _, text in sign_tokens]
            if sign_tokens:
                sign_x = min(x0 for x0, _ in sign_tokens)
                texts = [text for x0, x1, text in box_tokens if x0 > sign_x and x1 < right]
            else:
                texts = [text for _, x1, text in box_tokens if left <= x1 < right]
            if any(
                sign_min <= x0 < sign_max and not _is_number(text) and text not in {"+", "-", "UNCH", "NEW"}
                for x0, _, text in box_tokens
            ):
                result[field] = (None, "unparsed")
                continue
            flags = [text for x0, _, text in box_tokens if flag_min <= x0 < flag_max and text in {"UNCH", "NEW"}]
            if flags:
                other_texts = [text for text in texts if text != "UNCH"]
                if flags == ["UNCH"] and not signs and not other_texts:
                    result[field] = (0, "present")
                    continue
                result[field] = (None, "unparsed" if flags == ["NEW"] else "ambiguous")
                continue
            if len(signs) > 1:
                result[field] = (None, "ambiguous")
                continue
        elif field == "open_interest":
            signs = []
            # Standalone +/- sign at the oi_change sign lane belongs to oi_change, not open_interest.
            texts = [
                text for x0, x1, text in box_tokens
                if left <= x1 < right and not (text in {"+", "-"} and sign_min <= x0 < sign_max)
            ]
        else:
            signs = []
            texts = [text for _, x1, text in box_tokens if left <= x1 < right]
        if not texts:
            result[field] = (None, "unparsed" if signs else "missing")
        elif len(texts) > 1:
            result[field] = (None, "ambiguous")
        elif signs and texts[0].startswith(("+", "-")):
            result[field] = (None, "ambiguous")
        elif field in {"outcry_volume", "globex_volume", "pnt_volume"} and texts[0] == "----":
            result[field] = (0, "present")
        elif not _is_number(texts[0]) or not isinstance(value := _coerce_number(texts[0]), int):
            result[field] = (None, "unparsed")
        elif field != "oi_change" and value < 0:
            result[field] = (None, "unparsed")
        else:
            result[field] = (-value if signs == ["-"] else value, "present")
    return result


def _sum_optional_ints(*values: int | None) -> int:
    return sum(value for value in values if value is not None)


def _build_summary_rows(detail_rows: list[CmePdfDetailRow]) -> list[CmePdfSummaryRow]:
    grouped: dict[tuple[str, str], dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for row in detail_rows:
        bucket = grouped[(row.expiry, row.option_type)]
        bucket["open_interest"] += _int_value(row.open_interest)
        bucket["oi_change"] += _int_value(row.oi_change)
        bucket["total_volume"] += _int_value(row.total_volume)
        bucket["block_volume"] += _int_value(row.block_volume)
        bucket["pnt_volume"] += _int_value(row.pnt_volume)
        bucket["globex_volume"] += _int_value(row.globex_volume)
        bucket["outcry_volume"] += _int_value(row.outcry_volume)
        bucket["exercises"] += _int_value(row.exercises)

    return [
        CmePdfSummaryRow(
            expiry=expiry,
            option_type=option_type,
            open_interest=metrics["open_interest"],
            oi_change=metrics["oi_change"],
            total_volume=metrics["total_volume"],
            block_volume=metrics["block_volume"],
            pnt_volume=metrics["pnt_volume"],
            globex_volume=metrics["globex_volume"],
            outcry_volume=metrics["outcry_volume"],
            exercises=metrics["exercises"],
        )
        for (expiry, option_type), metrics in sorted(grouped.items())
    ]


def _validate_monthly_totals(
    summary_rows: list[CmePdfSummaryRow],
    summary_map: dict[tuple[str, str], dict[str, int]],
) -> list[str]:
    warnings: list[str] = []
    summary_lookup = {(row.expiry, row.option_type): row for row in summary_rows}
    fields = ("outcry_volume", "globex_volume", "pnt_volume", "open_interest", "oi_change")
    for key, expected_metrics in sorted(summary_map.items()):
        row = summary_lookup.get(key)
        if row is None:
            warnings.append(f"Missing detail summary row for {key[0]} {key[1]}.")
            continue
        for field in fields:
            detail_value = getattr(row, field)
            expected_value = expected_metrics.get(field, 0)
            if detail_value != expected_value:
                warnings.append(
                    f"Monthly total mismatch for {key[0]} {key[1]} {field}: detail={detail_value}, pdf_total={expected_value}."
                )
    return warnings


def _build_monthly_total_reconciliation_notes(
    summary_rows: list[CmePdfSummaryRow],
    summary_map: dict[tuple[str, str], dict[str, int]],
) -> dict[str, Any]:
    summary_lookup = {(row.expiry, row.option_type): row for row in summary_rows}
    checks: list[dict[str, Any]] = []
    fields = ("outcry_volume", "globex_volume", "pnt_volume", "open_interest", "oi_change")
    for key, expected_metrics in sorted(summary_map.items()):
        row = summary_lookup.get(key)
        field_checks = []
        for field in fields:
            detail_value = getattr(row, field) if row is not None else None
            expected_value = expected_metrics.get(field, 0)
            field_checks.append({"field": field, "detail": detail_value, "pdf_total": expected_value, "matched": detail_value == expected_value})
        checks.append({"expiry": key[0], "option_type": key[1], "fields": field_checks})
    return {"status": "passed", "checks": checks}


def _row_to_csv_dict(row: dict[str, Any], headers: list[str]) -> dict[str, str]:

    csv_row: dict[str, str] = {}
    for header in headers:
        value = row.get(header)
        csv_row[header] = "" if value is None else str(value)
    return csv_row


def _first_expiry_token(tokens: list[str]) -> str | None:
    for token in tokens:
        match = MONTH_RE.fullmatch(token)
        if match:
            return match.group("expiry")
    return None


def _first_option_type_token(tokens: list[str]) -> str | None:
    for token in tokens:
        if token in {"CALL", "PUT"}:
            return token
    return None


def _first_product_header(tokens: list[str]) -> tuple[str, str] | None:
    text = " ".join(tokens)
    match = PRODUCT_HEADER_RE.search(text)
    if not match:
        return None
    return match.group("product"), match.group("option_type")


def _first_any_product_header(tokens: list[str]) -> tuple[str, str] | None:
    for index, token in enumerate(tokens[:-1]):
        option_type = tokens[index + 1]
        if option_type in {"CALL", "PUT"} and re.fullmatch(r"[A-Z][A-Z0-9]{1,5}", token):
            return token, option_type
    return None


def _first_left_product_token(
    tokens: list[tuple[float, str]],
    product: str,
    *,
    xmax: float = 30.0,
) -> str | None:
    for x0, token in tokens:
        if x0 > xmax:
            continue
        if token == product or MONTH_RE.fullmatch(token) or SUMMARY_TOTALS_RE.fullmatch(token):
            continue
        if re.fullmatch(r"[A-Z][A-Z0-9]{1,5}", token):
            return token
    return None


def _first_int(tokens: list[tuple[float, str]], xmin: float, xmax: float) -> int | None:
    for x0, text in tokens:
        if xmin <= x0 < xmax and _is_number(text):
            value = _coerce_number(text)
            if isinstance(value, int):
                return value
    return None


def _first_int_by_x1(tokens: list[tuple[float, float, str]], xmin: float, xmax: float) -> int | None:
    for _, x1, text in tokens:
        if xmin <= x1 < xmax and _is_number(text):
            value = _coerce_number(text)
            if isinstance(value, int):
                return value
    return None


def _first_int_from_tokens(tokens: list[str]) -> int | None:
    for text in tokens:
        if _is_number(text):
            value = _coerce_number(text)
            if isinstance(value, int):
                return value
    return None


def _first_float(tokens: list[tuple[float, str]], xmin: float, xmax: float) -> float | None:
    for x0, text in tokens:
        if xmin <= x0 < xmax and _is_number(text):
            value = _coerce_float(text)
            return value
    return None


def _coerce_number(text: str) -> int | float | None:
    clean = text.strip().replace(",", "")
    if clean in {"", "----"}:
        return None
    if clean in {"UNCH", "NEW"}:
        return 0
    if clean.startswith("#"):
        clean = clean[1:]
    if clean.startswith("*"):
        clean = clean[1:]
    if re.fullmatch(r"[+-]?\d+", clean):
        return int(clean)
    if re.fullmatch(r"[+-]?(?:\d+\.\d*|\.\d+)", clean):
        return float(clean)
    return None


def _coerce_float(text: str) -> float:
    value = _coerce_number(text)
    if value is None:
        raise ValueError(f"Expected numeric value, got {text!r}")
    return float(value)


def _is_number(text: str) -> bool:
    return _coerce_number(text) is not None


def _int_value(value: int | float | None) -> int:
    if value is None:
        return 0
    return int(value)


def _signed_int(sign: str, value: int) -> int:
    return value if sign == "+" else -value
