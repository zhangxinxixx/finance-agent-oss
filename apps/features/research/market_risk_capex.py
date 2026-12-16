"""Comparable cash purchases and operating cash flow of four cloud providers, from SEC filings."""

from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal

PP_E = "PaymentsToAcquirePropertyPlantAndEquipment"
OCF_TAG = "NetCashProvidedByUsedInOperatingActivities"
ISSUERS = {
    "Amazon": (1018724, "PaymentsToAcquireProductiveAssets"),
    "Alphabet": (1652044, PP_E),
    "Meta": (1326801, PP_E),
    "Microsoft": (789019, PP_E),
}


def _end(year, month):
    return date(year, month, monthrange(year, month)[1])


def _facts(doc, cik, tag, cutoff):
    if (int(doc["cik"]), doc["taxonomy"], doc["tag"]) != (cik, "us-gaap", tag):
        raise ValueError(f"SEC company or concept mismatch for {cik}/{tag}")
    grouped = {}
    for row in doc["units"]["USD"]:
        if row["form"] not in {"10-Q", "10-K", "10-Q/A", "10-K/A"}:
            continue
        filed = date.fromisoformat(row["filed"])
        if filed > cutoff:
            continue
        start, end = date.fromisoformat(row["start"]), date.fromisoformat(row["end"])
        if not start <= end <= filed or type(row["val"]) is not int or not row["accn"]:
            raise ValueError(f"invalid SEC filing for {cik}/{tag}")
        key = start, end
        previous = grouped.get(key)
        if previous and previous["filed"] == row["filed"] and previous["val"] != row["val"]:
            raise ValueError(f"conflicting SEC facts for {cik}/{tag} on {end}")
        if not previous or row["filed"] > previous["filed"]:
            grouped[key] = {k: row[k] for k in ("accn", "filed", "start", "end", "val")}
    return grouped


def _quarter(facts, end, fiscal_month):
    start = date(end.year, end.month - 2, 1)
    direct = facts.get((start, end))
    if direct:
        return direct["val"], [direct]
    # Cumulative cash-flow statements need two periods starting on the same fiscal day.
    first = date(end.year - (end.month < fiscal_month), fiscal_month, 1)
    total, previous = facts.get((first, end)), facts.get((first, start - timedelta(days=1)))
    if not total or not previous:
        return None
    return total["val"] - previous["val"], [total, previous]


def _percent(numerator, denominator):
    if denominator <= 0:
        return None
    return str(round(Decimal(numerator) * 100 / denominator, 4))


def _aggregate(facts, end):
    companies = {}
    for name, metrics in facts.items():
        company = {"inputs": {}}
        for key, records in metrics.items():
            item = _quarter(records, end, 7 if name == "Microsoft" else 1)
            if not item:
                return None
            value, evidence = item
            if key == "cash_capex" and value < 0:
                raise ValueError(f"negative quarterly cash purchases for {name}")
            company[key] = value
            company["inputs"][key] = evidence
        company["ratio_pct"] = _percent(company["cash_capex"], company["operating_cash_flow"])
        companies[name] = company
    capex = sum(row["cash_capex"] for row in companies.values())
    cash = sum(row["operating_cash_flow"] for row in companies.values())
    return dict(
        end=str(end), companies=companies, cash_capex=capex, operating_cash_flow=cash, ratio_pct=_percent(capex, cash)
    )


def build_capex(documents, *, week_end: date):
    """Require the latest reported quarter to be common. No three-company proxy or silent date shift."""
    facts = {}
    for company, (cik, capex) in ISSUERS.items():
        if company not in documents or not {"cash_capex", "operating_cash_flow"} <= documents[company].keys():
            return dict(status="unavailable", reason=f"missing SEC input for {company}")
        facts[company] = {
            k: _facts(documents[company][k], cik, tag, week_end)
            for k, tag in (("cash_capex", capex), ("operating_cash_flow", OCF_TAG))
        }
    ends = [
        end
        for rows in facts.values()
        for values in rows.values()
        for _, end in values
        if end.month % 3 == 0 and end == _end(end.year, end.month)
    ]
    if not ends:
        return dict(status="unavailable", reason="no disclosed quarter")
    end = max(ends)
    quarter = f"{end.year}Q{end.month // 3}"
    current = _aggregate(facts, end)
    if not current:
        return dict(status="unavailable", quarter=quarter, reason="incomplete same-quarter filings")
    prior = _aggregate(facts, _end(end.year - 1, end.month))
    return dict(
        status="stale" if (week_end - end).days > 150 else "available",
        quarter=quarter,
        current=current,
        prior_year=prior,
        yoy_pct=_percent(current["cash_capex"] - prior["cash_capex"], prior["cash_capex"]) if prior else None,
    )
