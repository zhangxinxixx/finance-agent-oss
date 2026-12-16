from datetime import datetime

from apps.analysis.options.edition_context import _attribution, _bars, gc_ticker
from apps.features.options.black76 import black76_gamma


def test_gc_delivery_and_complete_candles():
    assert gc_ticker("GC FEB27") == "GCG27.CMX"
    start = int(datetime.fromisoformat("2026-12-10T13:00:00+00:00").timestamp())
    bars = [(start + 900*i, 3810, 3815+i, 3800-i, 3806+i) for i in range(4)]
    assert _bars(bars, 60) == [{"close_bjt": "2026-12-10T22:00:00+08:00", "o": 3810, "h": 3818, "l": 3797, "c": 3809}]
    assert _bars([bars[0], *bars[2:]], 60) == []
    assert _bars([*bars, bars[-1]], 60) == []


def test_common_leg_attribution_adds_back_and_flags_missing_model():
    def leg(f, iv, oi, side):
        gamma = black76_gamma(f, 3800, iv, .15, .03)
        return dict(expiry="FEB27", option_type=side, strike=3800, F=f, iv=iv, T=.15, r=.03, open_interest=oi,
                    gex=(1 if side=="CALL" else -1)*gamma*oi*100*f*f*.01)
    old = [leg(3800, .28, 20, "CALL"), leg(3800, .3, 15, "PUT")]
    new = [leg(3810, .27, 23, "CALL"), leg(3810, .32, 18, "PUT")]
    data = _attribution(old, new)
    change = sum(r["gex"] for r in new) - sum(r["gex"] for r in old)
    assert abs(sum(data["effects_usd_per_1pct"].values()) - change) < 1e-6
    assert _attribution(old, [dict(new[0],iv=None),new[1]])["status"] == "incomplete_model_coverage"
