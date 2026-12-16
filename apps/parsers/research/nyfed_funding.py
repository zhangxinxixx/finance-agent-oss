"""New York Fed reference rates, standing repo results and SOMA holdings."""

from datetime import date, datetime, timedelta
import json

from apps.parsers.research.policy_liquidity import BN, ET, amount


def reference_rates(raw, kind, day):
    observations = {}
    for row in json.loads(raw)["refRates"]:
        dt = row["effectiveDate"]
        if row["type"] != kind or date.fromisoformat(dt) > day or dt in observations:
            raise ValueError("unexpected, future or duplicate reference rate")
        p1, p25, p75, p99 = (amount(row[f"percentPercentile{q}"]) for q in (1, 25, 75, 99))
        rate = amount(row["percentRate"])
        volume = amount(row["volumeInBillions"])
        if not p1 <= p25 <= rate <= p75 <= p99 or volume <= 0:
            raise ValueError("invalid reference-rate distribution")
        observations[dt] = dict(
            rate_pct=str(rate),
            p1_pct=str(p1),
            p25_pct=str(p25),
            p75_pct=str(p75),
            p99_pct=str(p99),
            volume_bn=str(volume),
            revision=row["revisionIndicator"],
        )
    if not observations:
        raise ValueError("no reference rates")
    return observations


def standing_repo(raw, cutoff):
    # Regular overnight operations only. A missing operation cannot be counted as zero take-up.
    schedule = {("08:15", "08:30"): "am", ("13:30", "13:45"): "pm"}
    operations, seen = {}, set()
    for row in json.loads(raw)["repo"]["operations"]:
        if row["auctionStatus"] != "Results":
            continue
        if (
            row["operationType"] != "Repo"
            or row["operationMethod"] != "Full Allotment"
            or row["settlementType"] != "Same Day"
            or row["term"] != "Overnight"
            or row["note"]
        ):
            continue
        day = row["operationDate"]
        when = datetime.fromisoformat(row["lastUpdated"]).replace(tzinfo=ET)
        slot = schedule.get((row["releaseTime"], row["closeTime"]))
        if (
            day != row["settlementDate"]
            or date.fromisoformat(day) > when.date()
            or when > cutoff
            or date.fromisoformat(row["maturityDate"]) <= date.fromisoformat(day)
        ):
            raise ValueError("standing repo date mismatch")
        session = operations.setdefault(day, {})
        if not slot or slot in session or row["operationId"] in seen:
            raise ValueError("unrecognized or duplicate repo window")
        seen.add(row["operationId"])
        accepted = amount(row["totalAmtAccepted"])
        detail = [amount(r["amtAccepted"]) for r in row["details"]]
        if not detail or min(detail) < 0 or sum(detail) != accepted or accepted > amount(row["totalAmtSubmitted"]):
            raise ValueError("accepted repo amount does not reconcile")
        session[slot] = dict(
            id=row["operationId"],
            updated_at=when.isoformat(),
            accepted_bn=str(accepted / BN),
            maturity=row["maturityDate"],
        )
    if not operations:
        raise ValueError("no standing repo operations")
    result = {}
    for dt, slots in operations.items():
        total = sum(amount(s["accepted_bn"]) for s in slots.values()) if len(slots) == 2 else None
        result[dt] = dict(windows=slots, accepted_bn=str(total) if total is not None else None)
    return result


def soma_holdings(raw, day):
    values = {}
    for row in json.loads(raw)["soma"]["summary"]:
        dt = row["asOfDate"]
        if not day - timedelta(days=42) <= date.fromisoformat(dt) <= day:
            continue
        bills, total = (amount(row[k]) / BN for k in ("bills", "total"))
        if dt in values or not 0 <= bills <= total:
            raise ValueError("invalid or duplicate SOMA stock")
        values[dt] = dict(bills_bn=str(bills), total_bn=str(total))
    if not values:
        raise ValueError("no recent SOMA data")
    return values
