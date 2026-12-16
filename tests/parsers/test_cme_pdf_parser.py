from __future__ import annotations

import csv
import json
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import pytest

from apps.parsers.cme.pdf_parser import (
    _group_words_by_physical_line,
    _parse_block_page,
    _parse_detail_page,
    _parse_summary_totals_page,
    _observed_fields,
    parse_pg64_pdf,
)


PDF_PATH = (
    Path(__file__).resolve().parents[1]
    / "fixtures"
    / "cme_repository"
    / "Section64_Metals_Option_Products_2026-05-06.pdf"
)


def _resolve_pdf_path() -> Path:
    assert PDF_PATH.is_file(), PDF_PATH
    return PDF_PATH


def _sum_rows(detail_rows):
    bucket = defaultdict(int)
    for row in detail_rows:
        key = (row.expiry, row.option_type)
        bucket[(key, "open_interest")] += int(row.open_interest or 0)
        bucket[(key, "oi_change")] += int(row.oi_change or 0)
        bucket[(key, "total_volume")] += int(row.total_volume or 0)
        bucket[(key, "block_volume")] += int(row.block_volume or 0)
        bucket[(key, "pnt_volume")] += int(row.pnt_volume or 0)
        bucket[(key, "globex_volume")] += int(row.globex_volume or 0)
        bucket[(key, "outcry_volume")] += int(row.outcry_volume or 0)
        bucket[(key, "exercises")] += int(row.exercises or 0)
    return bucket


class _SyntheticPage:
    def __init__(self, lines, *, number=0, text=None):
        self.number = number
        self._words = []
        for line_no, (y, tokens) in enumerate(lines):
            for word_no, (x, token) in enumerate(tokens):
                self._words.append((x, y, x + len(token), y + 1, token, 0, line_no, word_no))
        self._text = text or "\n".join(token for _, tokens in lines for _, token in tokens)

    def get_text(self, kind):
        if kind == "text":
            return self._text
        if kind == "words":
            return list(self._words)
        raise AssertionError(f"Unexpected synthetic text mode: {kind}")


class _SyntheticDocument:
    def __init__(self, pages):
        self._pages = pages
        self.page_count = len(pages)

    def load_page(self, page_index):
        return self._pages[page_index]


def _scope_lines(product, side, expiry, open_interest):
    lines = [(131.5, [(18.0, product), (29.0, side), (78.0, "COMEX"), (99.7, "GOLD")])]
    if expiry is not None:
        lines.append((137.5, [(18.0, expiry)]))
    lines.append((150.0, [(552.0, str(open_interest)), (590.4, "0"), (18.8, "TOTAL")]))
    return lines


def _parse_synthetic_totals(document):
    warnings = []
    observations = []
    unresolved = []
    summary = _parse_summary_totals_page(
        document,
        product="OG",
        wanted_expiries=None,
        warnings=warnings,
        observations=observations,
        unresolved=unresolved,
    )
    return summary, observations, unresolved, warnings


def test_parse_pg64_pdf_extracts_og_rows_and_summary_matches_detail() -> None:
    result = parse_pg64_pdf(_resolve_pdf_path(), product="OG", expiries={"JUN26", "JUL26"})
    detail_by_key = {(row.expiry, row.option_type, row.strike): row for row in result.detail_rows}
    keys = [(row.product, row.expiry, row.strike, row.option_type) for row in result.detail_rows]

    assert result.trade_date == "2026-05-06"
    assert result.status == "PRELIMINARY"
    assert result.bulletin == "PG64 Bulletin #86"
    assert result.detail_rows
    assert result.summary_rows
    assert len(keys) == len(set(keys))
    assert any(row.expiry == "JUN26" for row in result.detail_rows)
    assert any(row.expiry == "JUL26" for row in result.detail_rows)
    assert any(row.option_type == "CALL" for row in result.detail_rows)
    assert any(row.option_type == "PUT" for row in result.detail_rows)
    assert sum(row.block_volume or 0 for row in result.detail_rows) > 0
    assert detail_by_key[("JUN26", "CALL", 3700)].settlement == pytest.approx(994.9, rel=1e-4)
    assert detail_by_key[("JUL26", "CALL", 3700)].settlement == pytest.approx(1032.4, rel=1e-4)
    assert detail_by_key[("JUN26", "CALL", 3700)].open_interest == 389
    assert detail_by_key[("JUN26", "CALL", 4700)].block_volume == 100
    assert detail_by_key[("JUN26", "CALL", 4950)].block_volume == 200
    assert detail_by_key[("JUL26", "CALL", 4700)].block_volume == 40
    assert detail_by_key[("JUN26", "PUT", 4350)].block_volume == 15
    assert result.notes["block_rule"].startswith("block_volume from a located OPTIONS EOO'S AND BLOCKS")

    first = result.detail_rows[0].to_dict()
    assert set(first) == {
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
    }
    assert first["trade_date"] == "2026-05-06"
    assert first["product"] == "OG"
    assert first["strike"] > 0

    summary_map = {(row.expiry, row.option_type): row for row in result.summary_rows}
    expected = _sum_rows(result.detail_rows)
    for key, summary in summary_map.items():
        for field in ["open_interest", "oi_change", "total_volume", "block_volume", "pnt_volume", "globex_volume", "outcry_volume", "exercises"]:
            assert getattr(summary, field) == expected[(key, field)]

    evidence = result.parse_evidence
    assert evidence is not None
    assert evidence["expected_rows"] == evidence["parsed_rows"]
    assert evidence["skipped_rows"] == 0
    assert evidence["skip_reason"] is None
    total_groups = {
        (row["expiry"], row["side"], row["source_page"], row["row_locator"])
        for row in evidence["totals"]
    }
    assert len(total_groups) == 4
    assert len(evidence["totals"]) == 20
    assert all(
        field["matched"]
        for check in result.notes["monthly_total_reconciliation"]["checks"]
        for field in check["fields"]
    )


def test_physical_line_grouping_keeps_baseline_drift_in_one_row() -> None:
    words = [
        (552.0, 548.866, "17"),
        (18.8, 549.616, "4300"),
        (18.8, 554.866, "TOTAL"),
        (553.2, 552.866, "352"),
    ]

    groups = _group_words_by_physical_line(words)

    assert [[text for _, text in items] for _, items in groups] == [
        ["17", "4300"],
        ["352", "TOTAL"],
    ]


def test_observed_fields_treats_unch_as_zero_change_without_erasing_blanks() -> None:
    fields = _observed_fields([
        (459.6, "----"),
        (489.6, "----"),
        (519.6, "----"),
        (562.8, "0"),
        (579.6, "UNCH"),
    ])

    assert fields["oi_change"] == (0, "present")
    assert fields["open_interest"] == (0, "present")
    # Printed dashes are the volume-column zero. A column with no token stays missing.
    assert fields["outcry_volume"] == (0, "present")
    assert fields["globex_volume"] == (0, "present")
    assert fields["pnt_volume"] == (0, "present")
    blank = _observed_fields([(562.8, "0"), (579.6, "UNCH")])
    assert blank["outcry_volume"] == (None, "missing")
    assert blank["globex_volume"] == (None, "missing")
    assert blank["pnt_volume"] == (None, "missing")
    assert _observed_fields([(516.0, "1,641")])["pnt_volume"] == (1641, "present")


def test_right_aligned_oi_change_and_omitted_total_volume_are_explicit() -> None:
    from apps.parsers.cme.pdf_parser import _parse_oi_change, _total_line_fields

    # 2026-11-24 FINAL DEC26 CALL TOTAL: six-digit change starts at x=572.4,
    # left of the old 575 window, and zero volume columns are omitted.
    total = [
        (18.8, "TOTAL"),
        (489.6, "5854"),
        (523.2, "500"),
        (560.4, "0"),
        (565.2, "-"),
        (572.4, "394904"),
    ]
    fields, omitted = _total_line_fields(total)
    assert omitted == {"outcry_volume"}
    assert fields["outcry_volume"] == (0, "present")
    assert fields["globex_volume"] == (5854, "present")
    assert fields["pnt_volume"] == (500, "present")
    assert fields["open_interest"] == (0, "present")
    assert fields["oi_change"] == (-394904, "present")
    assert _parse_oi_change(total) == -394904
    # No open interest: do not invent volume zeros from an unreadable TOTAL line.
    unread, omitted = _total_line_fields([(18.8, "TOTAL"), (489.6, "5")])
    assert omitted == set()
    assert unread["outcry_volume"] == (None, "missing")
    assert unread["pnt_volume"] == (None, "missing")
    assert unread["open_interest"] == (None, "missing")


def test_truncated_volume_mark_and_incomplete_total_are_not_zero_evidence() -> None:
    from apps.parsers.cme.pdf_parser import _total_line_fields

    assert _observed_fields([(460, "-")])["outcry_volume"] == (None, "unparsed")
    partial, omitted = _total_line_fields([(18.8, "TOTAL"), (559.2, "55")])
    assert not omitted
    assert partial["outcry_volume"] == (None, "missing")


def test_detail_row_stores_printed_dash_as_zero_and_leaves_blank_missing() -> None:
    coverage: list[dict] = []
    rows = _parse_detail_page(
        _SyntheticPage([
            (131.5, [(18.0, "OG"), (29.0, "CALL")]),
            (137.6, [(18.0, "DEC26")]),
            (150.0, [(18.8, "4000"), (459.6, "----"), (489.6, "----"), (519.6, "----"), (559.2, "6"), (579.6, "UNCH")]),
            (162.0, [(18.8, "4100"), (500.4, "1"), (519.6, "----"), (559.2, "1"), (566.4, "+"), (590.4, "1")]),
        ]),
        trade_date="2026-11-24",
        product="OG",
        wanted_expiries=None,
        warnings=[],
        coverage=coverage,
    )
    by_strike = {row.strike: row for row in rows}
    assert by_strike[4000].outcry_volume == 0
    assert by_strike[4000].globex_volume == 0
    assert by_strike[4000].pnt_volume == 0
    assert by_strike[4000].oi_change == 0
    assert (by_strike[4100].outcry_volume, by_strike[4100].globex_volume, by_strike[4100].pnt_volume) == (None, 1, 0)
    assert by_strike[4100].oi_change == 1
    stored = {(cell["strike"], cell["field_code"]): (cell["observed_value"], cell["presence"]) for cell in coverage}
    assert stored[(4000, "outcry_volume")] == (0, "present")
    assert stored[(4100, "outcry_volume")] == (None, "missing")
    assert stored[(4100, "globex_volume")] == (1, "present")


def test_observed_fields_keeps_extra_oi_change_token_ambiguous() -> None:
    fields = _observed_fields([(579.6, "UNCH"), (590.4, "7")])

    assert fields["oi_change"] == (None, "ambiguous")


def test_observed_fields_keeps_sign_plus_unch_ambiguous() -> None:
    fields = _observed_fields([(566.4, "-"), (579.6, "UNCH")])

    assert fields["oi_change"] == (None, "ambiguous")


def test_block_table_is_located_by_title_not_fixed_page_number() -> None:
    block_lines = [
        (131.0, [(18.0, "PRODUCT"), (245.0, "BLOCK"), (84.0, "STRIKE"), (168.0, "EOO")]),
        (150.0, [(18.0, "OG"), (29.0, "CALL")]),
        (156.0, [(22.0, "JUN26"), (54.0, "CALL")]),
        (163.0, [(24.0, "OG"), (96.0, "4700"), (188.0, "0"), (276.0, "100")]),
        (169.0, [(24.0, "OG"), (96.0, "4820"), (188.0, "0"), (276.0, "20")]),
        (176.0, [(22.0, "SEP26"), (54.0, "CALL")]),
        (182.0, [(24.0, "SO"), (96.0, "8450"), (188.0, "0"), (276.0, "75")]),
    ]
    document = _SyntheticDocument([
        _SyntheticPage([(131.0, [(18.0, "DETAIL")])], number=0),
        _SyntheticPage([(131.0, [(18.0, "DETAIL")])], number=1),
        _SyntheticPage(
            block_lines,
            number=2,
            text="OPTIONS EOO'S AND BLOCKS\nOG CALL\nJUN26 CALL\nSO CALL",
        ),
    ])
    warnings = []

    block_map = _parse_block_page(document, product="OG", wanted_expiries=None, warnings=warnings)

    assert block_map[("JUN26", "CALL", 4700)] == 100
    assert block_map[("JUN26", "CALL", 4820)] == 20
    assert ("SEP26", "CALL", 8450) not in block_map
    assert warnings == []


def test_missing_block_table_stays_unavailable_instead_of_becoming_zero() -> None:
    warnings = []
    block_map = _parse_block_page(
        _SyntheticDocument([_SyntheticPage([(131.0, [(18.0, "DETAIL")])])]),
        product="OG",
        wanted_expiries=None,
        warnings=warnings,
    )

    assert block_map == {}
    assert warnings == ["Block page was not found; block volumes remain unavailable."]


def test_summary_carry_requires_adjacent_target_page_and_repeated_header() -> None:
    pages = [
        _SyntheticPage(_scope_lines("OG", "PUT", "APR27", 10), number=0),
        _SyntheticPage(_scope_lines("OG", "PUT", None, 11), number=1),
        _SyntheticPage(
            _scope_lines("MMG", "MON", "OCT26", 3),
            number=2,
            text="MMG MON MICRO GOLD WEEKLY MONDAY OPTION WEE\nOCT26\nTOTAL",
        ),
        _SyntheticPage(_scope_lines("OG", "PUT", None, 12), number=3),
    ]

    summary, observations, unresolved, warnings = _parse_synthetic_totals(_SyntheticDocument(pages))

    assert summary[("APR27", "PUT")]["open_interest"] == 11
    assert len(observations) == 10
    assert any("unscoped_TOTAL page:4" in reason for reason in unresolved)
    assert warnings == []

    block_pages = [
        _SyntheticPage(_scope_lines("OG", "PUT", "APR27", 10), number=0),
        _SyntheticPage(_scope_lines("OG", "PUT", None, 11), number=1),
        _SyntheticPage(
            _scope_lines("OG", "PUT", "OCT26", 3),
            number=2,
            text="OPTIONS EOO'S AND BLOCKS\nOG PUT\nTOTAL",
        ),
        _SyntheticPage(_scope_lines("OG", "PUT", None, 12), number=3),
    ]
    _, _, block_unresolved, _ = _parse_synthetic_totals(_SyntheticDocument(block_pages))
    assert any("unscoped_TOTAL page:4" in reason for reason in block_unresolved)


def test_total_after_detail_only_page_uses_its_explicit_month_scope() -> None:
    # 2026-11-06 PG64 pp.11-12: JAN27 PUT ends on a page without TOTAL;
    # the adjacent page repeats OG PUT, then prints its TOTAL before FEB27.
    detail = _SyntheticPage([
        (131.5, [(18.0, "OG"), (28.9, "PUT")]),
        (137.6, [(18.0, "JAN27")]),
        (154.6, [(18.8, "6000"), (555.6, "6")]),
    ], number=0, text="OG PUT\nJAN27\n6000 6")
    following = _SyntheticPage(_scope_lines("OG", "PUT", None, 30444), number=1)
    summary, observations, unresolved, warnings = _parse_synthetic_totals(
        _SyntheticDocument([detail, following]))
    assert summary[("JAN27", "PUT")]["open_interest"] == 30444
    assert len(observations) == 5
    assert unresolved == [] and warnings == []


def test_summary_carry_does_not_cross_side_or_same_page_header() -> None:
    same_page_lines = _scope_lines("OG", "PUT", "APR27", 10)
    same_page_lines.extend([
        (170.0, [(18.0, "OG"), (29.0, "PUT")]),
        (182.0, [(552.0, "3"), (590.4, "0"), (18.8, "TOTAL")]),
    ])
    summary, observations, unresolved, warnings = _parse_synthetic_totals(
        _SyntheticDocument([_SyntheticPage(same_page_lines)])
    )
    assert set(summary) == {("APR27", "PUT")}
    assert len(observations) == 5
    assert any("unscoped_TOTAL" in reason for reason in unresolved)
    assert warnings == []

    side_pages = [
        _SyntheticPage(_scope_lines("OG", "PUT", "APR27", 10), number=0),
        _SyntheticPage(_scope_lines("OG", "CALL", None, 3), number=1),
    ]
    summary, observations, unresolved, warnings = _parse_synthetic_totals(
        _SyntheticDocument(side_pages)
    )
    assert set(summary) == {("APR27", "PUT")}
    assert len(observations) == 5
    assert any("unscoped_TOTAL page:2" in reason for reason in unresolved)
    assert warnings == []


def test_summary_scope_resets_after_mmg_and_gww_products() -> None:
    lines = _scope_lines("OG", "CALL", "APR27", 10)
    lines.extend([
        (170.0, [(18.0, "MMG"), (29.0, "MON"), (78.0, "MICRO"), (99.7, "GOLD"), (117.8, "OPTION")]),
        (176.0, [(18.0, "OCT26")]),
        (188.0, [(552.0, "3"), (590.4, "0"), (18.8, "TOTAL")]),
        (200.0, [(18.0, "GWW"), (29.0, "WED"), (78.0, "GOLD"), (99.7, "OPTION")]),
        (206.0, [(18.0, "OCT26")]),
        (218.0, [(552.0, "4"), (590.4, "0"), (18.8, "TOTAL")]),
    ])

    summary, observations, unresolved, warnings = _parse_synthetic_totals(
        _SyntheticDocument([_SyntheticPage(lines)])
    )

    assert set(summary) == {("APR27", "CALL")}
    assert len(observations) == 5
    assert unresolved == []
    assert warnings == []


def test_unscoped_total_and_missing_strike_remain_unresolved() -> None:
    summary, observations, unresolved, warnings = _parse_synthetic_totals(
        _SyntheticDocument([_SyntheticPage(_scope_lines("OG", "CALL", None, 10))])
    )
    assert summary == {}
    assert observations == []
    assert any("unscoped_TOTAL" in reason for reason in unresolved)
    assert warnings == ["Monthly TOTAL rows were not found in the PDF summary pages."]

    skipped_details = []
    rows = _parse_detail_page(
        _SyntheticPage([
            (131.5, [(18.0, "OG"), (29.0, "CALL")]),
            (137.5, [(18.0, "APR27")]),
            (150.0, [(78.0, "----"), (342.0, "12.90"), (552.0, "5")]),
        ]),
        trade_date="2026-05-06",
        product="OG",
        wanted_expiries=None,
        warnings=[],
        skipped_details=skipped_details,
    )
    assert rows == []
    assert any("unparsed_strike" in reason for reason in skipped_details)


def test_parse_pg64_pdf_filters_expiries() -> None:
    result = parse_pg64_pdf(_resolve_pdf_path(), product="OG", expiries={"JUN26"})
    assert result.detail_rows
    assert {row.expiry for row in result.detail_rows} == {"JUN26"}
    assert {row.expiry for row in result.summary_rows} == {"JUN26"}


def test_parse_cme_pdf_cli_writes_json_and_csv(tmp_path: Path) -> None:
    out_dir = tmp_path / "parsed"
    cmd = [
        sys.executable,
        "scripts/parse_cme_pdf.py",
        "--pdf",
        str(_resolve_pdf_path()),
        "--product",
        "OG",
        "--expiries",
        "JUN26,JUL26",
        "--out-dir",
        str(out_dir),
    ]
    completed = subprocess.run(cmd, check=True, capture_output=True, text=True)
    payload = json.loads(completed.stdout.strip())
    json_path = Path(payload["json_path"])
    csv_path = Path(payload["csv_path"])
    assert json_path.exists()
    assert csv_path.exists()
    assert payload["rows"] > 0

    with json_path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    assert data["trade_date"] == "2026-05-06"
    assert data["detail_rows"]
    detail_keys = [
        (row["product"], row["expiry"], row["strike"], row["option_type"])
        for row in data["detail_rows"]
    ]
    assert len(detail_keys) == len(set(detail_keys))
    assert any(
        row["expiry"] == "JUN26"
        and row["option_type"] == "CALL"
        and int(row["strike"]) == 3700
        and pytest.approx(994.9, rel=1e-4) == float(row["settlement"])
        for row in data["detail_rows"]
    )
    assert any(
        row["expiry"] == "JUL26"
        and row["option_type"] == "CALL"
        and int(row["strike"]) == 3700
        and pytest.approx(1032.4, rel=1e-4) == float(row["settlement"])
        for row in data["detail_rows"]
    )
    assert sum(int(row["block_volume"] or 0) for row in data["summary_rows"]) > 0

    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows
    assert rows[0]["trade_date"] == "2026-05-06"
    assert any(int(row["block_volume"] or 0) > 0 for row in rows)


def test_wide_comma_pnt_volume_does_not_bleed_into_globex_column() -> None:
    from apps.parsers.cme.pdf_parser import _total_line_fields

    # 2026-09-10 FINAL DEC26 CALL TOTAL: PNT volume "16,440" starts at x0=512.4
    # (< 515) but its right edge x1=534.1 stays cleanly inside the PNT column.
    total_boxes = [
        (18.8, 36.8, "TOTAL"),
        (486.0, 504.1, "10383"),
        (512.4, 534.1, "16,440"),
        (542.4, 564.1, "294878"),
        (565.2, 568.8, "+"),
        (576.0, 594.1, "16148"),
    ]
    fields, omitted = _total_line_fields(total_boxes)
    assert omitted == {"outcry_volume"}
    assert fields["outcry_volume"] == (0, "present")
    assert fields["globex_volume"] == (10383, "present")
    assert fields["pnt_volume"] == (16440, "present")
    assert fields["open_interest"] == (294878, "present")
    assert fields["oi_change"] == (16148, "present")


def test_dynamic_header_layout_tracks_horizontally_shifted_page() -> None:
    from apps.parsers.cme.pdf_parser import _detect_page_column_layout

    shift = 14.0
    header_words = [
        (348.0 + shift, 107.3, 384.2 + shift, 112.0, "SETT.PRICE", 0, 0, 0),
        (402.0 + shift, 113.3, 420.1 + shift, 118.0, "DELTA", 0, 1, 0),
        (430.8 + shift, 113.3, 445.3 + shift, 118.0, "EXER", 0, 1, 1),
        (456.0 + shift, 113.3, 477.7 + shift, 118.0, "OUTCRY", 0, 1, 2),
        (486.0 + shift, 113.3, 511.3 + shift, 118.0, "GLOBEX®", 0, 1, 3),
        (516.0 + shift, 113.3, 526.9 + shift, 118.0, "PNT", 0, 1, 4),
        (456.0 + shift, 119.3, 477.7 + shift, 124.0, "VOLUME", 0, 2, 0),
        (486.0 + shift, 119.3, 507.7 + shift, 124.0, "VOLUME", 0, 2, 1),
        (516.0 + shift, 119.3, 537.7 + shift, 124.0, "VOLUME", 0, 2, 2),
        (559.2 + shift, 119.3, 588.1 + shift, 124.0, "INTEREST", 0, 2, 3),
    ]
    layout = _detect_page_column_layout(header_words)
    assert layout.header_anchored is True

    class _ShiftedPage:
        number = 4

        def get_text(self, kind: str):
            if kind == "text":
                return "OG CALL\nDEC26\n4000\nTOTAL"
            return header_words + [
                (18.0, 131.5, 28.9, 136.0, "OG", 1, 0, 0),
                (32.5, 131.5, 46.0, 136.0, "CALL", 1, 0, 1),
                (18.0, 137.6, 36.0, 142.0, "DEC26", 1, 1, 0),
                (18.8, 150.0, 33.2, 154.0, "4000", 1, 2, 0),
                (338.4 + shift, 150.0, 360.1 + shift, 154.0, "106.90", 1, 2, 1),
                (402.0 + shift, 150.0, 420.1 + shift, 154.0, ".6145", 1, 2, 2),
                (459.6 + shift, 150.0, 474.1 + shift, 154.0, "----", 1, 2, 3),
                (486.0 + shift, 150.0, 504.1 + shift, 154.0, "10383", 1, 2, 4),
                (512.4 + shift, 150.0, 534.1 + shift, 154.0, "16,440", 1, 2, 5),
                (542.4 + shift, 150.0, 564.1 + shift, 154.0, "294878", 1, 2, 6),
                (565.2 + shift, 150.0, 568.8 + shift, 154.0, "+", 1, 2, 7),
                (576.0 + shift, 150.0, 594.1 + shift, 154.0, "16148", 1, 2, 8),
                (18.8, 166.0, 36.8, 170.0, "TOTAL", 1, 3, 0),
                (486.0 + shift, 164.0, 504.1 + shift, 168.0, "10383", 1, 3, 1),
                (512.4 + shift, 164.0, 534.1 + shift, 168.0, "16,440", 1, 3, 2),
                (542.4 + shift, 164.0, 564.1 + shift, 168.0, "294878", 1, 3, 3),
                (565.2 + shift, 164.0, 568.8 + shift, 168.0, "+", 1, 3, 4),
                (576.0 + shift, 164.0, 594.1 + shift, 168.0, "16148", 1, 3, 5),
            ]

    page = _ShiftedPage()
    coverage: list[dict] = []
    rows = _parse_detail_page(
        page,
        trade_date="2026-09-10",
        product="OG",
        wanted_expiries=None,
        warnings=[],
        coverage=coverage,
    )
    assert len(rows) == 1
    assert rows[0].settlement == pytest.approx(106.90)
    assert rows[0].delta == pytest.approx(0.6145)
    assert rows[0].outcry_volume == 0
    assert rows[0].globex_volume == 10383
    assert rows[0].pnt_volume == 16440
    assert rows[0].open_interest == 294878
    assert rows[0].oi_change == 16148
    assert all(cell["presence"] == "present" for cell in coverage)

    summary, observations, unresolved, warnings = _parse_synthetic_totals(_SyntheticDocument([page]))
    assert summary[("DEC26", "CALL")] == {
        "outcry_volume": 0,
        "globex_volume": 10383,
        "pnt_volume": 16440,
        "open_interest": 294878,
        "oi_change": 16148,
    }
    assert all(obs["presence"] == "present" for obs in observations)
    assert unresolved == []
    assert warnings == []
