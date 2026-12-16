from datetime import UTC, date, datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from apps.worker.pipelines.macro_report_evidence import load_report_evidence
from database.models.analysis import ensure_analysis_tables
from tests.api.test_market_history_warehouse import add_candle
from tests.helpers.warehouse import create_collection_schema, materialize_candles


def test_cutoff_selects_typed_closes_and_preserves_missing_options():
    engine = create_engine("sqlite:///:memory:")
    ensure_analysis_tables(engine)
    create_collection_schema(engine)
    cutoff = datetime(2026, 11, 26, 12, tzinfo=UTC)
    with Session(engine) as db:
        for day, close, known in (
            (date(2026, 10, 26), 101, cutoff),
            (date(2026, 11, 18), 104, cutoff),
            (date(2026, 11, 25), 103, cutoff),
            (date(2026, 11, 26), 110, cutoff + timedelta(days=1)),
        ):
            add_candle(db, key=day.isoformat(), day=day, value=close, asset="DXY",
                       source="yahoo_finance_dx_y_nyb", provider="yahoo_finance",
                       provider_symbol="DX-Y.NYB", instrument_type="index", retrieved=known)
        db.commit()
        materialize_candles(db)
        evidence = load_report_evidence(db, trade_date=cutoff.date(), cutoff=cutoff)
        closes = evidence["dollar_closes"]
        assert {key: value["value"] for key, value in closes.items()} == {"close": 103, "week": 104, "month": 101}
        assert all(value["fact_id"] and value["version"] for value in closes.values())
        assert "gamma_flip" not in evidence["cme"]
        earlier = load_report_evidence(db, trade_date=cutoff.date(), cutoff=cutoff - timedelta(seconds=1))
        assert earlier["dollar_closes"] == {}
    engine.dispose()
