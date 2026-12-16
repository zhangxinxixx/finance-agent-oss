from datetime import UTC, datetime
from types import SimpleNamespace

import fitz
import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session

from apps.data_layer.cme_evidence_ingestion import resolve_selected_evidence
from apps.data_layer.warehouse_sources import load_source_warehouse
from apps.parsers.cme.pdf_parser import evidence_edition_fingerprint, parse_pg64_pdf
from apps.parsers.cme.strike_filter import EXTREME_STRIKE_REASON, derive_strike_anchor
from database.models.cme import CmeOptionRow, CmeParseRun, CmeRawFile
from database.models.cme_evidence import CmeSourceSelectionGuard
from database.models.warehouse_sources import CmeOptionFact
from database.queries.cme import ingest_cme_parse_result
from database.queries.warehouse_cme import get_cme_option_rows
from scripts.prune_cme_extreme_strikes import prune
from tests.helpers.warehouse import create_collection_schema


def strike_pdf(path, *, extreme_missing=None, total_oi=50, extreme_only_put=False):
    """Small real PDF with five boundary/tail contracts and signed monthly TOTAL."""
    with fitz.open() as document:
        cover = document.new_page()
        cover.insert_text((10, 60), "Thu, Oct 22, 2026 FINAL BULLETIN #1")
        page = document.new_page(width=660)

        def line(y, fields):
            for x, word in fields:
                page.insert_text((x, y), str(word), fontsize=7)

        line(140, [(10, "OG"), (30, "CALL")])
        line(155, [(10, "NOV26")])
        for i, strike in enumerate([1500, 2500, 4500, 6500, 10000]):
            fields = [(10, strike), (395, ".50" if strike == 4500 else ".01"), (460, 1),
                      (490, 3), (520, 2), (545, 10), (565, "-"), (580, 2)]
            line(170 + 15*i, [(x, w) for x, w in fields if strike != 1500 or x != extreme_missing])
        line(250, [(10, "TOTAL"), (460, 5), (490, 15), (520, 10), (545, total_oi), (565, "-"), (580, 10)])
        if extreme_only_put:
            line(270, [(10, "OG"), (30, "PUT")])
            line(285, [(10, "NOV26")])
            values = [(460, 1), (490, 3), (520, 2), (545, 10), (565, "-"), (580, 2)]
            line(300, [(10, 10000), *values])
            line(315, [(10, "TOTAL"), *values])
        document.save(path)
    return path


def test_pdf_filter_preserves_boundaries_pdf_cells_full_totals_and_fingerprint(tmp_path):
    path = strike_pdf(tmp_path / "pg64.pdf")
    original = path.read_bytes()
    full = parse_pg64_pdf(path, strike_band=None)
    parsed = parse_pg64_pdf(path)
    assert original == path.read_bytes()
    assert [r.strike for r in full.detail_rows] == [1500, 2500, 4500, 6500, 10000]
    assert [r.strike for r in parsed.detail_rows] == [2500, 4500, 6500]
    assert parsed.summary_rows[0].open_interest == 30
    assert parsed.notes["strike_filter_anchor"] == 4500
    assert parsed.notes["strike_filter_band"] == 2000
    assert parsed.notes["filtered_extreme_strike_count"] == 2
    assert full.notes["strike_filter_band"] is None and full.notes["filtered_extreme_strike_count"] == 0
    assert all(f["matched"] for c in parsed.notes["monthly_total_reconciliation"]["checks"] for f in c["fields"])
    evidence = parsed.parse_evidence
    assert evidence["expected_rows"] == evidence["parsed_rows"] == 3
    assert evidence["skipped_rows"] == 0 and evidence["skip_reason"] is None
    excluded = [c for c in evidence["coverage"] if not c["included"]]
    assert len(excluded) == 10
    assert {c["strike"] for c in excluded} == {1500, 10000}
    assert all(c["presence"] == "present" and c["skip_reason"] == EXTREME_STRIKE_REASON for c in excluded)
    assert {c["observed_value"] for c in excluded if c["field_code"] == "open_interest"} == {10}
    for result in (full, parsed):
        assert result.parse_evidence["edition_fingerprint"] == evidence_edition_fingerprint(
            result.parse_evidence, result.detail_rows)
    assert full.parse_evidence["edition_fingerprint"] != evidence["edition_fingerprint"]
    assert parse_pg64_pdf(path, anchor_price=4500).parse_evidence["edition_fingerprint"] == evidence["edition_fingerprint"]
    assert [r.strike for r in parse_pg64_pdf(path, anchor_price=6500, strike_band=0).detail_rows] == [6500]


def row(strike, *, delta=None, oi=1, settlement=None, side="CALL", expiry="NOV26"):
    return SimpleNamespace(strike=strike, delta=delta, open_interest=oi, settlement=settlement,
                           option_type=side, expiry=expiry)


@pytest.mark.parametrize("rows,anchor", [
    ([row(4400, delta=-.35), row(4600, delta=.65), row(10000, delta=.05)], 4500),
    ([row(1500, delta=.01), row(4500, delta=-.30), row(4600, delta=.70)], 4500),
    ([row(1500, settlement=8), row(1500, settlement=8, side="PUT", expiry="DEC26"),
      row(4400, settlement=4), row(4400, settlement=9, side="PUT"),
      row(4500, settlement=4), row(4500, settlement=5, side="PUT")], 4500),
    ([row(1500, oi=0), row(4400), row(4600), row(10000, oi=None)], 4500),
    ([row(1500, oi=0), row(3000, oi=0), row(6000, oi=None), row(10000, oi=None)], 4500),
    ([], None),
])
def test_anchor_priority_and_order_independence(rows, anchor):
    assert derive_strike_anchor(rows) == derive_strike_anchor(rows[::-1]) == anchor


@pytest.mark.parametrize("config", [dict(strike_band=-1), dict(anchor_price=float("nan"))])
def test_parser_rejects_invalid_bounds(tmp_path, config):
    with pytest.raises(ValueError):
        parse_pg64_pdf(tmp_path / "unused.pdf", **config)


@pytest.fixture
def cme_db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'strike-filter.sqlite'}")
    event.listen(engine, "connect", lambda c, _: c.execute("PRAGMA foreign_keys=ON"))
    create_collection_schema(engine)
    with Session(engine, expire_on_commit=False) as session:
        yield session
    engine.dispose()


def test_filtered_ingest_passes_monthly_total_reconciliation_and_warehouse_selection(cme_db, tmp_path):
    path = strike_pdf(tmp_path / "pg64.pdf")
    parsed = parse_pg64_pdf(path)
    ingest_result = ingest_cme_parse_result(cme_db, raw_pdf_path=path, parse_result=parsed)
    cme_db.commit()

    stored_ods = cme_db.scalars(select(CmeOptionRow.strike).order_by(CmeOptionRow.strike)).all()
    assert stored_ods == [2500, 4500, 6500]

    loaded = load_source_warehouse(cme_db, "cme-options", record_ids=[ingest_result.raw_file_id], dry_run=False)
    cme_db.commit()
    assert loaded["inserted"] == 3 and loaded["rejected"] == 0

    stored_facts = cme_db.scalars(select(CmeOptionFact.strike).order_by(CmeOptionFact.strike)).all()
    assert stored_facts == [2500, 4500, 6500]

    selected = get_cme_option_rows(cme_db, report_date="2026-10-22")
    binding, checks, reason = resolve_selected_evidence(cme_db, selected)
    assert binding is not None and binding.status == "matched"
    assert reason is None
    assert len(checks) == 5 and all(c.status == "pass" for c in checks)

    guard = cme_db.get(CmeSourceSelectionGuard, ("OG", datetime(2026, 10, 22).date()))
    assert guard is not None and guard.status == "pending"


def test_storage_guards_strip_wide_and_unfiltered_legacy_inputs(cme_db, tmp_path):
    # 1. Wide parse (strike_band=None) passes through storage_parse_result on ingest
    wide_path = strike_pdf(tmp_path / "wide.pdf")
    wide_parsed = parse_pg64_pdf(wide_path, strike_band=None)
    assert [r.strike for r in wide_parsed.detail_rows] == [1500, 2500, 4500, 6500, 10000]
    ingest_cme_parse_result(cme_db, raw_pdf_path=wide_path, parse_result=wide_parsed)
    cme_db.commit()
    assert cme_db.scalars(select(CmeOptionRow.strike).order_by(CmeOptionRow.strike)).all() == [2500, 4500, 6500]

    # 2. Legacy no-evidence ODS rows with extreme strikes get filtered by _prepare_cme
    day = "2026-10-23"
    raw = CmeRawFile(
        source="cme_daily_bulletin",
        section="options",
        raw_path=str(tmp_path / "legacy.pdf"),
        sha256="a" * 64,
        report_date=day,
        bytes=1,
        retrieved_at=datetime(2026, 10, 24, tzinfo=UTC),
    )
    cme_db.add(raw)
    cme_db.flush()
    cme_db.add(CmeParseRun(raw_file_id=raw.id, status="FINAL", created_at=raw.retrieved_at, notes_json=None))
    for strike in (1500, 2500, 4500, 6500, 10000):
        cme_db.add(
            CmeOptionRow(
                raw_file_id=raw.id,
                trade_date=day,
                report_date=day,
                version_type="FINAL",
                product_code="OG",
                expiry="NOV26",
                strike=strike,
                option_type="CALL",
                settlement=1.0,
                delta=0.5 if strike == 4500 else 0.05,
                open_interest=10,
            )
        )
    cme_db.commit()

    loaded = load_source_warehouse(cme_db, "cme-options", record_ids=[raw.id], dry_run=False)
    cme_db.commit()
    assert loaded["inserted"] == 3 and loaded["rejected"] == 0
    legacy_facts = cme_db.scalars(
        select(CmeOptionFact.strike).where(CmeOptionFact.source_raw_id == raw.id).order_by(CmeOptionFact.strike)
    ).all()
    assert legacy_facts == [2500, 4500, 6500]


def test_prune_script_dry_run_apply_idempotent_and_skips_evidence_scopes(cme_db, tmp_path):
    # Protected scope with immutable CmeParseEvidence
    ev_path = strike_pdf(tmp_path / "ev.pdf")
    ev_parsed = parse_pg64_pdf(ev_path)
    ingest_cme_parse_result(cme_db, raw_pdf_path=ev_path, parse_result=ev_parsed)

    # Unprotected legacy scope (no CmeParseEvidence / CmeResultInput) with null notes_json
    day = "2026-09-10"
    raw = CmeRawFile(
        source="cme_daily_bulletin",
        section="options",
        raw_path="legacy.pdf",
        sha256="b" * 64,
        report_date=day,
        bytes=1,
        retrieved_at=datetime(2026, 9, 11, tzinfo=UTC),
    )
    cme_db.add(raw)
    cme_db.flush()
    cme_db.add(CmeParseRun(raw_file_id=raw.id, status="FINAL", created_at=raw.retrieved_at, notes_json=None))
    for strike in (1000, 4500, 9000):
        cme_db.add(
            CmeOptionRow(
                raw_file_id=raw.id,
                trade_date=day,
                report_date=day,
                version_type="FINAL",
                product_code="OG",
                expiry="DEC26",
                strike=strike,
                option_type="CALL",
                settlement=1.0,
                delta=0.5 if strike == 4500 else 0.02,
                open_interest=50,
            )
        )
    cme_db.commit()

    dry = prune(cme_db, apply=False)
    assert dry["dry_run"] is True and dry["deleted"] == 0
    legacy_scope = next(s for s in dry["scopes"] if s["trade_date"] == day)
    assert legacy_scope["cme_option_rows"] == 2
    assert cme_db.scalar(select(func.count()).select_from(CmeOptionRow).where(CmeOptionRow.trade_date == day)) == 3

    applied = prune(cme_db, apply=True)
    cme_db.commit()
    assert applied["dry_run"] is False and applied["deleted"] == 2
    assert cme_db.scalars(select(CmeOptionRow.strike).where(CmeOptionRow.trade_date == day)).all() == [4500]

    # Idempotent second run deletes nothing further
    second = prune(cme_db, apply=True)
    assert second["deleted"] == 0


def test_prune_script_fixed_strike_range_3000_6000(cme_db):
    day = "2026-09-15"
    raw = CmeRawFile(
        source="cme_daily_bulletin",
        section="options",
        raw_path="fixed-range.pdf",
        sha256="c" * 64,
        report_date=day,
        bytes=1,
        retrieved_at=datetime(2026, 9, 16, tzinfo=UTC),
    )
    cme_db.add(raw)
    cme_db.flush()
    cme_db.add(CmeParseRun(raw_file_id=raw.id, status="FINAL", created_at=raw.retrieved_at, notes_json=None))
    for strike in (1000, 2999, 3000, 4500, 6000, 6001, 10000):
        cme_db.add(
            CmeOptionRow(
                raw_file_id=raw.id,
                trade_date=day,
                report_date=day,
                version_type="FINAL",
                product_code="OG",
                expiry="DEC26",
                strike=strike,
                option_type="CALL",
                settlement=1.0,
                delta=0.5 if strike == 4500 else 0.02,
                open_interest=50,
            )
        )
    cme_db.commit()

    dry = prune(cme_db, strike_min=3000, strike_max=6000, apply=False)
    assert dry["dry_run"] is True and dry["deleted"] == 0
    scope = next(s for s in dry["scopes"] if s["trade_date"] == day)
    assert scope["cme_option_rows"] == 4

    applied = prune(cme_db, strike_min=3000, strike_max=6000, apply=True)
    cme_db.commit()
    assert applied["dry_run"] is False and applied["deleted"] == 4
    assert cme_db.scalars(select(CmeOptionRow.strike).where(CmeOptionRow.trade_date == day).order_by(CmeOptionRow.strike)).all() == [
        3000,
        4500,
        6000,
    ]

    second = prune(cme_db, strike_min=3000, strike_max=6000, apply=True)
    assert second["deleted"] == 0
