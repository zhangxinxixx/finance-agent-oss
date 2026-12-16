from datetime import date, datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from apps.api.services.market_commentary import COMMENTARY_FAMILY, read_market_commentary
from database.models.report import ReportBase, ReportItem


def test_homepage_selects_the_latest_eligible_local_edition():
    engine = create_engine("sqlite://")
    ReportBase.metadata.create_all(engine)
    cutoff = datetime.fromisoformat("2026-01-05T12:00:00+08:00")
    with Session(engine) as db:
        for name, day, hour in [
            ("morning", "2026-01-05", "08:00"), ("noon", "2026-01-05", "11:59"),
            ("earlier-imported-last", "2026-01-05", "09:00"), ("future", "2026-01-05", "14:00"),
            ("yesterday", "2026-01-04", "17:00"), ("withdrawn", "2026-01-05", "12:00"),
        ]:
            brief = dict(as_of=f"{day}T{hour}:00+08:00", attribution="Submitted research",
                         headline=name, driver="Observed move", macro="Macro context", strategy="Watch condition")
            metadata = {"home_brief": brief}
            if name == "withdrawn":
                metadata["output_cleanup"] = {"schema_version": 1, "status": "purged"}
            db.add(ReportItem(report_id=name, title=name, asset="XAUUSD", family=COMMENTARY_FAMILY,
                              lifecycle_status="generated", trade_date=date.fromisoformat(day), report_metadata=metadata))
        db.flush()
        selected = read_market_commentary(db, cutoff)
        assert selected["report_id"] == "noon"
        assert selected["attribution"] == "Submitted research"
        assert selected["price_map"] is None
        assert read_market_commentary(db, datetime.fromisoformat("2026-01-06T00:01:00+08:00")) is None
