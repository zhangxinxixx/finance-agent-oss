from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from database.models.analysis import AnalysisBase
from database.models.cme import CmeOptionRow, CmeRawFile, CmeParseRun
from apps.data_layer.warehouse_sources import load_source_warehouse
from tests.helpers.warehouse import create_collection_schema
from database.models.task import Base


def _session() -> Session:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    AnalysisBase.metadata.create_all(engine)
    create_collection_schema(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)()

def _snapshot() -> dict:
    return {
        "trade_date": "2026-07-15",
        "data_source": {"product": "OG", "status": "FINAL", "expiries": ["AUG26", "SEP26"]},
        "parameters": {"report_p0": 4140.0, "model_f": {"AUG26": 4141.0, "SEP26": 4148.0}},
        "gex": {
            "netgex_aggregate": {
                "net_gex": -1.0,
                "gamma_zero": {"price": 4144.7, "method": "interpolated"},
                "price_grid": [4100, 4125, 4150],
            }
        },
        "support_resistance": {
            "support": [{"strike": 4100, "wall_score": 8.0}],
            "resistance": [{"strike": 4200, "wall_score": 7.0}],
        },
        "source_trace": [{"source_ref": "cme://bulletin"}],
    }

def _seed_rows(
    session: Session, *, missing_open_interest: bool = False, zero_open_interest: bool = False
) -> None:
    for date, values in {
        "2026-07-15": [
            ("AUG26", "CALL", 110000),
            ("AUG26", "PUT", 105236),
            ("SEP26", "CALL", 55000),
            ("SEP26", "PUT", 58263),
            ("OCT26", "CALL", 999999),
        ],
        "2026-07-14": [
            ("AUG26", "CALL", 110100),
            ("AUG26", "PUT", 105390),
            ("SEP26", "CALL", 54537),
            ("SEP26", "PUT", 57429),
            ("OCT26", "CALL", 888888),
        ],
        "2026-07-13": [("AUG26", "CALL", 110050), ("OCT26", "CALL", 999999)],
    }.items():
        if missing_open_interest and date == "2026-07-15":
            values = [(values[0][0], values[0][1], None), (values[0][0], values[0][1], 10), *values[1:]]
        if zero_open_interest and date == "2026-07-15":
            values = [(values[0][0], values[0][1], 0), *values[1:]]
        raw = CmeRawFile(
            source="cme_daily_bulletin",
            source_url="https://www.cmegroup.com/bulletin.pdf",
            section="options",
            raw_path=f"{date}.pdf",
            sha256=hashlib.sha256(date.encode()).hexdigest(),
            report_date=date,
            bytes=1,
            retrieved_at=datetime(2026, 7, 16, tzinfo=timezone.utc),
        )
        session.add(raw)
        session.flush()
        session.add(CmeParseRun(raw_file_id=raw.id, status="FINAL", created_at=raw.retrieved_at))
        for index, (expiry, option_type, oi) in enumerate(values):
            session.add(
                CmeOptionRow(
                    raw_file_id=raw.id,
                    trade_date=date,
                    report_date=date,
                    version_type="FINAL",
                    product_code="OG",
                    expiry=expiry,
                    strike=4100 + index * 25,
                    option_type=option_type,
                    open_interest=oi,
                )
            )
    session.commit()
    assert load_source_warehouse(session, "cme-options", dry_run=False)["rejected"] == 0
    session.commit()
