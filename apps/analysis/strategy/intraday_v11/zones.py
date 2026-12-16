"""v1.1 execution micro-zones; intentionally distinct from legacy zones.v1."""

from decimal import ROUND_CEILING, ROUND_FLOOR

from .models import EvaluationInput, Zone, fingerprint, fixed_decimal
from .structure import pivots


class ZoneUnavailable(ValueError):
    pass


def rounded(value, tick, *, up):
    return (value / tick).to_integral_value(rounding=ROUND_CEILING if up else ROUND_FLOOR) * tick


@fixed_decimal
def build_zone(data: EvaluationInput) -> Zone:
    r, request = data.rules, data.zone_request
    series = next(s for s in data.series if s.timeframe == request.timeframe)
    bars = tuple(b for b in series.bars if b.slot.close_at <= request.width_cutoff)
    candidates = [
        p
        for p in pivots(bars, r.swing_n)
        if p.pivot_at == request.pivot_at and p.side == request.side and p.available_at <= request.derived_at
    ]
    if not candidates:
        raise ZoneUnavailable("ZONE_ANCHOR_UNCONFIRMED")
    anchor = candidates[0]
    # Identity is the structural point, independent of revision, width and report.
    anchor_id = fingerprint((data.source, request.timeframe, request.pivot_at, request.side, "STRICT_SWING_V1"))
    m15 = next(s for s in data.series if s.timeframe == "15m")
    width_bars = tuple(b for b in m15.bars if b.slot.close_at <= request.width_cutoff)
    available = {"tick": r.k_tick * r.tick_size}
    references = {"tick": (f"rules:{r.revision}:tick_size",)}
    used_at = {"tick": anchor.available_at}
    if (
        len(width_bars) >= r.atr_length + 1
        and max(b.available_at for b in width_bars[-r.atr_length - 1 :]) <= request.derived_at
    ):
        selected = width_bars[-r.atr_length - 1 :]
        true_ranges = [
            max(b.high - b.low, abs(b.high - previous.close), abs(b.low - previous.close))
            for previous, b in zip(selected, selected[1:])
        ]
        available["atr"] = r.k_vol * sum(true_ranges) / r.atr_length
        references["atr"] = tuple(b.ref for b in selected)
        used_at["atr"] = max(b.available_at for b in selected)
    if request.spread:
        s = request.spread
        available["spread"] = r.k_spread * s.value
        references["spread"] = (f"spread:{s.source_revision}:{s.input_hash}",)
        used_at["spread"] = s.available_at
    missing = tuple(term for term in r.required_width_terms if term not in available)
    if missing:
        raise ZoneUnavailable("ZONE_REQUIRED_WIDTH_MISSING")
    declared = r.required_width_terms + r.optional_width_terms
    terms = tuple((t, available[t]) for t in declared if t in available)
    driver, width = max(terms, key=lambda t: t[1])
    if width <= 0:
        raise ZoneUnavailable("ZONE_WIDTH_INVALID")
    low, high = anchor.price - width, anchor.price + width
    if low <= 0:
        raise ZoneUnavailable("ZONE_WIDTH_INVALID")
    refs = tuple(dict.fromkeys((*anchor.refs, *(ref for term, _ in terms for ref in references[term]))))
    available_at = max(anchor.available_at, request.derived_at, r.available_at, *(used_at[t] for t, _ in terms))
    geometry = fingerprint((anchor_id, terms, refs, low, high, r.revision, available_at))
    return Zone(
        anchor_id,
        fingerprint((anchor_id, "EXEC_MICRO_V1")),
        geometry,
        data.source,
        request.timeframe,
        anchor,
        low,
        high,
        rounded(low, r.display_tick, up=False),
        rounded(high, r.display_tick, up=True),
        available_at,
        driver,
        terms,
        tuple(t for t in declared if t not in available),
        "EXEC_ATR_SMA_SPREAD_TICK_V1",
        refs,
    )
