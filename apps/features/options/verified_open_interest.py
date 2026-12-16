"""Monthly PG64 OI and change from the selected edition's passing field checks."""

from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.collectors.cme.downloader import DEFAULT_SECTION_FILE, build_daily_bulletin_url
from database.models.cme import CmeParseRun, CmeRawFile
from database.models.cme_evidence import (
    CmeParseEvidence, CmeSelectedEvidenceBinding, CmeSelectedEvidenceFact, CmeSourceSelectionGuard,
    CmeTotalCheck, CmeTotalObservation,
)
from database.models.warehouse_sources import CmeOptionFact


def _checked_monthly_totals(groups, checks):
    fields = ("open_interest", "oi_change")
    keys = {(c.expiry, c.side, c.field_code) for c in checks}
    if (not groups or keys != {(e, s, f) for e, s in groups for f in fields} or len(keys) != len(checks)
            or {s for _, s in groups} != {"CALL", "PUT"}
            or any(c.status != "pass" or c.actual is None or c.actual != c.expected or c.actual != int(c.actual)
                   or (c.field_code == "open_interest" and c.actual < 0) for c in checks)):
        return None
    sides = {s: dict(open_interest=0, oi_change=0) for s in ("CALL", "PUT")}
    months = defaultdict(int)
    monthly_oi = {}
    for c in checks:
        amount = int(c.actual)
        sides[c.side][c.field_code] += amount
        if c.field_code == "open_interest":
            months[c.expiry] += amount
            monthly_oi[c.expiry, c.side] = amount
    return sides, months, monthly_oi


def verified_open_interest(db: Session, as_of: datetime):
    guard = db.scalar(select(CmeSourceSelectionGuard).where(
        CmeSourceSelectionGuard.product_code == "OG", CmeSourceSelectionGuard.trade_date <= as_of.date(),
        CmeSourceSelectionGuard.updated_at <= as_of).order_by(CmeSourceSelectionGuard.trade_date.desc()).limit(1))
    if guard is None or not ((guard.status in {"pending", "ready"} and guard.reason is None)
                             or (guard.status == "blocked" and guard.reason == "CME_TOTAL_UNKNOWN")):
        return None
    stmt = (select(CmeSelectedEvidenceBinding, CmeParseEvidence, CmeParseRun.notes_json)
            .join(CmeParseEvidence, CmeParseEvidence.id == CmeSelectedEvidenceBinding.evidence_id)
            .join(CmeRawFile, CmeRawFile.id == CmeParseEvidence.source_raw_id)
            .join(CmeParseRun, CmeParseRun.raw_file_id == CmeRawFile.id)
            .where(CmeSelectedEvidenceBinding.selected_receipt_id == guard.selected_receipt_id,
                   CmeSelectedEvidenceBinding.source_generation == guard.source_generation,
                   CmeSelectedEvidenceBinding.status == "matched", CmeSelectedEvidenceBinding.input_known_at <= as_of,
                   CmeParseEvidence.trade_date == guard.trade_date, CmeParseEvidence.report_date == guard.selected_report_date,
                   CmeParseEvidence.product_code == "OG", CmeParseEvidence.scope == "monthly",
                   CmeParseEvidence.phase.in_(("PRELIMINARY", "FINAL")), CmeParseEvidence.parse_available_at <= as_of,
                   CmeRawFile.source_url == build_daily_bulletin_url(), CmeRawFile.section == Path(DEFAULT_SECTION_FILE).stem,
                   CmeRawFile.sha256 == CmeParseEvidence.raw_sha256, CmeRawFile.retrieved_at <= as_of))
    matches = [(b, e) for b, e, notes in db.execute(stmt)
               if json.loads(notes or "{}").get("parse_evidence_edition") == e.edition_fingerprint]
    if len(matches) != 1:
        return None
    binding, evidence = matches[0]
    groups = set(db.execute(select(CmeTotalObservation.expiry, CmeTotalObservation.side).where(
        CmeTotalObservation.evidence_id == evidence.id, CmeTotalObservation.scope == "monthly",
        CmeTotalObservation.total_role == "monthly").distinct()).tuples())
    fields = ("open_interest", "oi_change")
    checks = db.scalars(select(CmeTotalCheck).where(CmeTotalCheck.binding_id == binding.id,
        CmeTotalCheck.evidence_id == evidence.id, CmeTotalCheck.scope == "monthly", CmeTotalCheck.total_role == "monthly",
        CmeTotalCheck.field_code.in_(fields), CmeTotalCheck.created_at <= as_of)).all()
    totals = _checked_monthly_totals(groups, checks)
    if totals is None:
        return None
    sides, months, monthly_oi = totals
    max_oi = max(months.values())
    leaders = sorted(e for e, oi in months.items() if oi == max_oi)
    facts = db.execute(select(CmeOptionFact.expiry, CmeOptionFact.option_type, CmeOptionFact.strike,
        CmeOptionFact.open_interest, CmeOptionFact.oi_change).join(
        CmeSelectedEvidenceFact, CmeSelectedEvidenceFact.warehouse_fact_id == CmeOptionFact.id).where(
            CmeSelectedEvidenceFact.binding_id == binding.id, CmeOptionFact.raw_sha256 == evidence.raw_sha256,
            CmeOptionFact.product_code == "OG", CmeOptionFact.trade_date == evidence.trade_date,
            CmeOptionFact.expiry.in_(leaders))).all()
    concentrations = []
    for expiry in leaders:
        peaks = []
        for side in ("CALL", "PUT"):
            rows = [f for f in facts if f.expiry == expiry and f.option_type == side]
            if (not rows or any(f.open_interest is None for f in rows)
                    or sum(f.open_interest for f in rows) != monthly_oi.get((expiry, side))):
                continue
            largest = max(f.open_interest for f in rows)
            peaks.extend(dict(side=side, strike=f.strike, open_interest=largest, oi_change=f.oi_change)
                         for f in sorted(rows, key=lambda f: f.strike) if f.open_interest == largest and largest > 0)
        concentrations.append(dict(expiry=expiry, open_interest=max_oi, peaks=peaks))
    return dict(product="OG", trade_date=evidence.trade_date.isoformat(), phase=evidence.phase, unit="张",
                source_sha256=evidence.raw_sha256, binding_id=binding.id, scope="monthly", checked_fields=len(checks),
                expiries=len(months), sides=sides, open_interest=sum(s["open_interest"] for s in sides.values()),
                oi_change=sum(s["oi_change"] for s in sides.values()), concentrations=concentrations)
