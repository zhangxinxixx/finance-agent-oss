from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from apps.analysis.strategy.intraday_v1.direction_arbiter import analyze_h4_structure
from apps.analysis.strategy.intraday_v1.models import H4, closed_bars
from apps.analysis.strategy.intraday_v1.pa_analysis import build_pa_analysis
from apps.output.intraday_pa import read_verified_pa, save_verified_pa
from apps.runtime.immutable_artifact import ImmutableArtifactConflictError


def test_h4_explanation_matches_trend_pivots_and_weeks_require_visible_friday():
    monday = datetime(2026, 11, 30, tzinfo=UTC)
    day = timedelta(days=1)
    cutoff = monday + 11 * day

    def bar(opening, period, price):
        return dict(open_at=opening, close_at=opening + period, open=price, high=price + 1, low=price - 1, close=price)

    daily = [bar(monday + i * day, day, 100 + i) for i in (*range(5), *range(7, 12))]
    prices = [110, 111, 115, 120, 116, 112, 108, 109, 113, 117, 112, 108, 104, 106, 109, 112, 108, 104, 100, 102, 104]
    raw_h4 = [bar(monday + i * H4, H4, value) for i, value in enumerate(prices)]
    bars = {f: [] for f in ("1d", "4h", "1h", "15m", "5m")}
    for f, seq, period in (("4h", raw_h4, H4), ("1d", daily, day)):
        bars[f] = [asdict(b) for b in closed_bars(seq, cutoff, period)]
    judgment = asdict(analyze_h4_structure(raw_h4, cutoff))
    assert judgment["h4_trend"] == "BEARISH"
    book = {"opportunity_id": "s1", "lifecycle_status": "WAITING_15M"}
    unrelated = {"level_id": "4h-high-older", "zone_low": 999, "published_at": monday}
    analysis = build_pa_analysis(batch_id="sample", cutoff=cutoff, judgment=judgment, books=[book],
                                 option_map={"level_interactions": {"active_levels": [unrelated]}}, proofs={}, bars=bars)
    frames = {r["timeframe"]: r for r in analysis["timeframes"]}
    assert frames["1w"]["bar_count"] == 1
    assert frames["1w"]["candles"] == [dict(close_at="2026-12-05T00:00:00Z", open=100, low=99, high=105, close=104)]
    assert frames["1d"]["bar_count"] == 9
    assert "118.00、113.00" in " ".join(frames["4h"]["evidence"])
    assert "103.00、99.00" in " ".join(frames["4h"]["evidence"])
    assert "999" not in " ".join(frames["4h"]["evidence"])
    assert frames["5m"]["judgment"] == "先等待 15m 确认"
    assert frames["15m"]["confirmations"][0]["state"] == "waiting"


def test_legacy_uses_only_sealed_values_and_chart_archive_is_bound_to_batch(tmp_path):
    cutoff = datetime(2026, 12, 10, 7, tzinfo=UTC)
    future = cutoff + timedelta(minutes=5)
    proofs = {"5m": {"source": "test_feed", "count": 12, "last_close_at": cutoff.isoformat()}}
    analysis = build_pa_analysis(batch_id="old", cutoff=cutoff, judgment={}, books=[], proofs=proofs,
                                 option_map={"sync_basis": {"spot_quote_at": future, "spot_price": Decimal("90")}})
    five = analysis["timeframes"][-1]
    assert analysis["origin"] == "historical_projection"
    assert five["bar_count"] == 12 and not five["candles"] and five["missing_reason"]
    assert all("90.00" not in line for line in five["evidence"])
    assert read_verified_pa(tmp_path, "old", cutoff, "manifest", proofs) is None

    derived = dict(analysis, origin="verified_archive")
    path = save_verified_pa(tmp_path, derived, "manifest", proofs)
    assert save_verified_pa(tmp_path, derived, "manifest", proofs) == path
    assert read_verified_pa(tmp_path, "old", cutoff, "manifest", proofs) == derived
    with pytest.raises(ValueError, match="does not match"):
        read_verified_pa(tmp_path, "old", future, "manifest", proofs)
    with pytest.raises(ValueError, match="does not match"):
        read_verified_pa(tmp_path, "old", cutoff, "manifest", {})
    with pytest.raises(ImmutableArtifactConflictError):
        save_verified_pa(tmp_path, dict(derived, timeframes=[]), "manifest", proofs)
    path.write_bytes(path.read_bytes().replace(b"test_feed", b"fake_feed"))
    with pytest.raises(ValueError, match="does not match"):
        read_verified_pa(tmp_path, "old", cutoff, "manifest", proofs)
