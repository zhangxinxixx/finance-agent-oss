"""Cold-session exposure provenance stays exact without per-fact reads."""
from copy import deepcopy
from datetime import date

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from apps.analysis.options.persistence import _input_refs
from database.models.cme_results import (
    CME_RESULT_NODE_MODELS, CmeExposureInput, CmeResultInput, CmeResultVersion,
)
from database.models.warehouse_sources import CmeOptionFact
from database.queries.cme_results import CmeResultShapeError, normalize_node, persist_result
from tests.database.test_cme_continuous_numeric import minimal_header
from tests.database.test_cme_results import pg as pg, seed


def test_cold_exposure_links_use_bounded_reads_and_reject_unmatched_contract(pg):
    engine, _ = pg
    with Session(engine) as session:
        snapshot, history, _ = seed(session, days=1)
        refs, *_ = _input_refs(session, history[snapshot.trade_date], {}, {})
        payload = normalize_node("structure", snapshot)
        session.commit()
        session.expunge_all()
        header = dict(minimal_header(), business_date=date.fromisoformat(snapshot.trade_date),
                      trade_date=date.fromisoformat(snapshot.trade_date), quality_status="unknown")
        reads = []
        pending_edges = []

        @event.listens_for(session, "before_flush")
        def capture_edges(db, *_):
            pending_edges.extend(row for row in db.new if isinstance(row, (CmeResultInput, CmeExposureInput)))

        def count_fact_reads(connection, cursor, statement, parameters, context, executemany):
            if statement.lstrip().upper().startswith("SELECT") and CmeOptionFact.__tablename__ in statement:
                reads.append(statement)

        event.listen(engine, "before_cursor_execute", count_fact_reads)
        try:
            record = persist_result(session, header=header, payload=payload, inputs=refs)
            identity = record.id
            session.commit()
        finally:
            event.remove(engine, "before_cursor_execute", count_fact_reads)
        assert len(payload["exposures"]) == 100
        assert len(reads) <= 2  # Independent of the 100 source facts and ORM cache.
        assert not pending_edges
        exposures = CME_RESULT_NODE_MODELS["structure__exposures"]
        links = session.execute(
            select(exposures.f_trade_date, exposures.f_expiry, exposures.f_strike, exposures.f_option_type,
                   CmeOptionFact.trade_date, CmeOptionFact.expiry, CmeOptionFact.strike, CmeOptionFact.option_type)
            .select_from(CmeExposureInput)
            .join(exposures, exposures.id == CmeExposureInput.exposure_id)
            .join(CmeResultInput, CmeResultInput.id == CmeExposureInput.input_id)
            .join(CmeOptionFact, CmeOptionFact.id == CmeResultInput.warehouse_fact_id)
            .where(CmeExposureInput.result_id == identity)
        ).all()
        assert len(links) == 100
        assert all(tuple(link[:4]) == tuple(link[4:]) for link in links)
        session.rollback()

        bad = deepcopy(payload)
        bad["exposures"][0]["strike"] += 1
        with pytest.raises(CmeResultShapeError, match="no matching typed DWD input"), session.begin():
            persist_result(session, header=dict(header, identity_hash="a" * 64), payload=bad, inputs=refs)
        assert session.scalar(select(func.count()).select_from(CmeResultVersion)) == 1
