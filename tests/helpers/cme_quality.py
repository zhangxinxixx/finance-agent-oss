"""Independent synthetic records for CME quality API tests."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from apps.data_layer.cme_evidence_ingestion import refresh_cme_source_scopes
from database.models.cme import CmeParseRun
from database.models.cme_evidence import CmeParseEvidence, CmeSelectedEvidenceBinding, CmeTotalCheck
from database.models.cme_observations import CmeObservationVersion
from database.models.cme_results import (
    CmeResultBase, CmeResultCheckRef, CmeResultInput, CmeResultVersion,
)
from database.models.warehouse_sources import CmeOptionFact
from database.queries.cme_evidence import persist_parse_evidence, reconcile_binding
from database.queries.cme_readmodel import CmePublishedDocument
from tests.database.test_cme_evidence_foundation import REPORT, TRADE, bind, seed
from tests.helpers.warehouse import create_collection_schema


def quality_session() -> Session:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_collection_schema(engine)
    CmeResultBase.metadata.create_all(engine)
    return Session(engine, expire_on_commit=False)


def seed_observation_quality(session: Session, *, expected=10, actual=10):
    raw, batch, fact, header, totals, coverage = seed(
        session, expected=expected, actual=actual
    )
    evidence = persist_parse_evidence(session, header=header, totals=totals, coverage=coverage)
    binding = bind(session, batch, fact, evidence)
    reconcile_binding(session, binding_id=binding.id)
    session.add(CmeParseRun(
        raw_file_id=raw.id,
        status="FINAL",
        detail_rows_count=1,
        notes_json='{"fixture":"quality"}',
        created_at=datetime.now(UTC),
    ))
    session.flush()
    summary = refresh_cme_source_scopes(session, {("OG", TRADE)})[0]
    session.commit()
    return session.get(CmeObservationVersion, summary["observation_version_id"])


def seed_research_quality(session: Session, *, expected=10, actual=10):
    observation = seed_observation_quality(session, expected=expected, actual=actual)
    binding = session.scalar(select(CmeSelectedEvidenceBinding))
    evidence = session.get(CmeParseEvidence, binding.evidence_id)
    fact = session.scalar(select(CmeOptionFact).where(CmeOptionFact.trade_date == TRADE))
    checks = list(session.scalars(select(CmeTotalCheck).where(
        CmeTotalCheck.binding_id == binding.id
    )))
    now = datetime(2026, 10, 24, 4, tzinfo=UTC)
    result = CmeResultVersion(
        id="quality-research-snapshot",
        result_kind="cme_options_structure",
        namespace="cme",
        asset="XAUUSD",
        domain="options",
        business_date=TRADE,
        variant_key="NONE",
        product_code="OG",
        trade_date=TRADE,
        structure_result_id=None,
        previous_structure_result_id=None,
        lookback_days=None,
        mode="report_only",
        price_input_version="NONE",
        identity_hash="1" * 64,
        content_hash="2" * 64,
        input_set_hash="3" * 64,
        history_input_set_hash="4" * 64,
        parameter_hash="5" * 64,
        schema_version="cme_typed_results.v1",
        algorithm_version="quality-fixture.v1",
        quality_status="pass",
        status="available",
        source_phase="FINAL",
        computed_at=now,
        input_known_at=binding.input_known_at,
        persisted_at=now,
    )
    session.add(result)
    session.flush()
    session.add(CmeResultInput(
        result_id=result.id,
        role="current",
        ordinal=0,
        warehouse_fact_id=fact.id,
        batch_id=fact.batch_id,
        source_record_id=fact.source_record_id,
        version_sha256=fact.version_sha256,
        source_raw_id=evidence.source_raw_id,
        raw_sha256=evidence.raw_sha256,
        product_code="OG",
        trade_date=TRADE,
        report_date=REPORT,
        phase="FINAL",
        input_known_at=binding.input_known_at,
        source_url=None,
        raw_path="/private/fixture.pdf",
        source_page=64,
        producer_run_id=None,
        source_generation=binding.source_generation,
        selection_fingerprint=binding.selection_fingerprint,
        binding_status=binding.status,
        guard_fingerprint=binding.selection_fingerprint,
        binding_id=binding.id,
    ))
    for check in checks:
        session.add(CmeResultCheckRef(result_id=result.id, total_check_id=check.id))
    session.commit()
    content = {
        "snapshot_id": result.id,
        "trade_date": TRADE.isoformat(),
        "data_source": {
            # This legacy alias is intentionally the trade date. The API must
            # use parse evidence's independently stored REPORT date instead.
            "report_date": TRADE.isoformat(),
            "product": "OG",
            "status": "FINAL",
        },
        "expiry_selection": {"selected_expiries": ["NOV26"]},
        "audit": {
            "black76_audit": {
                "NOV26": {
                    "trade_date": TRADE.isoformat(),
                    "expiry_date": "2026-11-25",
                    "expiry_source": "estimated_from_delivery_month",
                    "expiry_confidence": "medium",
                    "T": 0.09315068,
                }
            },
            "price_anchor_audit": {
                "model_f_by_expiry": {"NOV26": {"f_value": 4000.0}},
            },
            "data_audit": {
                "black76_rows": 1,
                "proxy_rows": 0,
                "proxy_rows_by_expiry": {"NOV26": 0},
                "shape_proxy_unit": "contracts_times_dimensionless_delta_shape",
            },
            "gex_audit": {
                "gex_unit": "USD per 1% move estimated settlement-implied Black-76 model gamma exposure",
                "proxy_included_in_zero": False,
                "gamma_flip_label": "Selected Expiry Window Proxy Gamma Flip",
            },
        },
    }
    document = CmePublishedDocument(
        status="available",
        trade_date=TRADE,
        result_id=result.id,
        structure_result_id=result.id,
        content=content,
        content_type="application/json",
        content_hash="6" * 64,
        generated_at=now,
        run_id="quality-fixture",
    )
    return result, document, observation
