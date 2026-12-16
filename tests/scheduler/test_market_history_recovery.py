from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import create_engine, update
from sqlalchemy.orm import sessionmaker

from apps.collectors.technical import spot_history
from apps.collectors.twelvedata import TwelveDataClient
from apps.scheduler import market_history_recovery as recovery, twelvedata_refresh
from database.models.analysis import ensure_analysis_tables
from database.models.warehouse import MacroFact
from tests.helpers.warehouse import create_collection_schema


@pytest.mark.parametrize(("now", "last"), [
    ("2026-11-28T08:00:00", "2026-11-27T21:55:00"),  # Saturday, NY standard time
    ("2026-07-18T08:00:00", "2026-07-17T20:55:00"),  # Saturday, NY daylight time
    ("2026-11-30T22:40:00", "2026-11-30T21:55:00"),  # NY maintenance
    ("2026-11-30T15:00:50", "2026-11-30T14:50:00"),  # most recent bar still in grace
])
def test_targets_only_completed_market_windows(now, last):
    clock = datetime.fromisoformat(now).replace(tzinfo=UTC)
    intraday, daily = recovery.completed_history_window(clock)
    assert max(intraday).isoformat() == last + "+00:00"
    assert len(intraday) == 552 and len(daily) == 5
    assert all(t.weekday() < 5 and t + recovery.DAY <= clock for t in daily)


def test_repair_is_idempotent_for_partial_provider_coverage(monkeypatch, tmp_path):
    engine = create_engine("sqlite://")
    create_collection_schema(engine)
    ensure_analysis_tables(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(recovery, "SessionLocal", sessions)
    monkeypatch.setattr(twelvedata_refresh, "SessionLocal", sessions)
    now = datetime.now(UTC)
    days_since_friday = (now.weekday() - 4) % 7 or 7
    friday = (now - timedelta(days=days_since_friday)).replace(hour=0, minute=0, second=0, microsecond=0)
    observed = friday.replace(hour=21, minute=55)
    unpublished = observed - recovery.FIVE_MINUTES
    monkeypatch.setattr(recovery, "completed_history_window", lambda _: ({unpublished, observed}, {friday}))
    requests = []

    def respond(request):
        params = request.url.params
        requests.append((params["interval"], params["end_date"]))
        times = [observed, now] if params["interval"] == "5min" else [friday, now]
        values = [{"datetime": stamp.strftime("%Y-%m-%d %H:%M:%S"), "open": "2", "close": "3",
                   "high": "4", "low": "1"} for stamp in times]
        return httpx.Response(200, json={"meta": {"symbol": "XAU/USD", "interval": params["interval"]},
                                         "values": values, "status": "ok"})

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        def client_factory(**kwargs):
            return TwelveDataClient(api_key="fixture", storage_root=kwargs["storage_root"], http_client=http,
                                    clock=lambda: now - timedelta(seconds=10))

        monkeypatch.setattr(recovery, "TwelveDataClient", client_factory)
        monkeypatch.setattr(spot_history, "TwelveDataClient", client_factory)
        before = recovery.reconcile_history(tmp_path, now=now, dry_run=True)
        assert before["requests"] == 0 and requests == []
        first = recovery.reconcile_history(tmp_path, now=now)
        date = friday.date().isoformat()
        assert requests == [("5min", date + "T21:59:59"), ("1day", date + "T23:59:59")]
        assert first["status"] == "provider_pending"
        assert first["intervals"]["5m"]["recovered"] == first["intervals"]["1d"]["recovered"] == 1
        second = recovery.reconcile_history(tmp_path)
        assert len(requests) == 2 and second["requests"] == 0
        assert second["intervals"]["5m"]["missing"] == second["intervals"]["5m"]["provider_wait"] == 1
        assert second["intervals"]["1d"]["missing"] == 0
    with sessions() as session:
        missing, bars, closes = recovery._missing_coverage(session, datetime.now(UTC))
        assert missing == {"5m": {unpublished}, "1d": set()}
        assert bars == closes == {friday: 3.0}
    with sessions.begin() as session:
        session.execute(update(MacroFact).values(value=2.0))
    contradictory = recovery.reconcile_history(tmp_path)
    assert contradictory["status"] == "failed" and contradictory["requests"] == 0
    assert contradictory["intervals"]["1d"]["conflicting_closes"] == [friday.date().isoformat()]
