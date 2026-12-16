"""PG64 strike selection shared by parsing, storage and historical cleanup."""

import json
import math
from decimal import Decimal
from statistics import median

DEFAULT_CME_STRIKE_BAND = 2000
EXTREME_STRIKE_REASON = "outside_strike_band"


def derive_strike_anchor(rows):
    """One anchor per bulletin scope. Equal distances choose the lower strike."""
    deltas = [(abs(Decimal(str(row.delta))), row.strike) for row in rows if row.delta is not None]
    if deltas:
        near_atm = [strike for delta, strike in deltas if Decimal("0.35") <= delta <= Decimal("0.65")]
        if near_atm:
            return float(median(near_atm))
        return float(min((abs(delta - Decimal("0.50")), strike) for delta, strike in deltas)[1])

    settlements = {(r.expiry, r.strike, r.option_type): Decimal(str(r.settlement))
                   for r in rows if r.settlement is not None}
    parity = [(abs(price - settlements[expiry, strike, "PUT"]), strike)
              for (expiry, strike, side), price in settlements.items()
              if side == "CALL" and (expiry, strike, "PUT") in settlements]
    if parity:
        return float(min(parity)[1])
    strikes = [r.strike for r in rows if r.open_interest is not None and r.open_interest > 0]
    return float(median(strikes or [r.strike for r in rows])) if rows else None


def validate_strike_filter(anchor, band):
    if anchor is not None and not math.isfinite(anchor):
        raise ValueError("anchor_price must be finite")
    if band is not None and (type(band) is not int or band < 0):
        raise ValueError("strike_band must be a nonnegative integer or None")


def outside_strike_band(strike, anchor, band):
    return anchor is not None and band is not None and not anchor - band <= strike <= anchor + band


def strike_filter_config(scope_hash, anchor, band):
    # The existing immutable config column also binds the bounds for future
    # reconciliation, independently of the mutable ODS parse-run notes.
    return scope_hash + ":" + json.dumps([anchor, band], separators=(",", ":"))


def edition_strike_filter(config):
    scope_hash, sep, bounds = config.partition(":")
    if not sep or len(scope_hash) != 64:  # previous editions only stored a digest
        return None
    anchor, band = json.loads(bounds)
    validate_strike_filter(anchor, band)
    return anchor, band
