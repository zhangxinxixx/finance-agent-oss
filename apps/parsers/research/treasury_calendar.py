"""Treasury issuance, redemption and buyback calendars. Face amounts are not bank reserve flows."""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from xml.etree import ElementTree
import json

from apps.parsers.research.policy_liquidity import BN, amount
from apps.parsers.research.weekly_rates import _auction_number, _date_field


def cash_balances(raw, day):
    values = {}
    payload = json.loads(raw)
    if payload["meta"]["total-count"] != len(payload["data"]):
        raise ValueError("incomplete Treasury operating balance response")
    for row in payload["data"]:
        if row["account_type"] != "Treasury General Account (TGA) Closing Balance":
            continue
        dt = row["record_date"]
        if date.fromisoformat(dt) <= day:
            # DTS Table I stores the selected row's amount under open_today_bal.
            value = str(amount(row["open_today_bal"]) / 1000)
            if values.setdefault(dt, value) != value:
                raise ValueError("conflicting Treasury closing balance")
    if not values:
        raise ValueError("missing TGA daily closing balance")
    return dict(sorted(values.items()))


def calendar_xml(raw, day, *, buyback=False):
    doc = ElementTree.fromstring(raw)
    tag = "BuybackCalendarDate" if buyback else "AuctionCalendarDate"
    if doc.tag not in ({"BuyBackCalendar", "BuybackCalendar"} if buyback else {"AuctionCalendar"}):
        raise ValueError("wrong Treasury calendar")
    out = []
    for item in doc.findall(tag):
        values = {n.tag: n.text for n in item}
        if "HolidayDate" in values:
            continue
        sale = values["OperationDate" if buyback else "AuctionDate"]
        settlement = values["SettlementDate"]
        announced = values["AnnouncementDate"]
        announced_dt = date.fromisoformat(announced)
        sale_dt = date.fromisoformat(sale)
        settle_dt = date.fromisoformat(settlement)
        if not announced_dt <= sale_dt <= settle_dt:
            raise ValueError("invalid Treasury schedule sequence")
        if not day <= settle_dt <= day + timedelta(days=46):
            continue
        record = dict(
            announcement=announced_dt.isoformat(),
            operation=sale_dt.isoformat(),
            settlement=settle_dt.isoformat(),
            security=values["SecurityType"],
        )
        if buyback:
            record.update(
                kind=values["OperationType"],
                bucket=values["PurchaseBucketName"],
                max_bn=str(amount(values["MaximumPurchaseAmountDollars"]) / BN),
            )
        else:
            record.update(
                term=values["SecurityTermWeekYear"],
                maturity=values["MaturityDate"],
                tips=values["TIPS"],
                floating=values["FloatingRate"],
            )
        out.append(record)
    if not out:
        raise ValueError("no upcoming operations in this Treasury calendar")
    return sorted(out, key=lambda r: (r["settlement"], r["operation"]))


def outstanding_at_maturity(raw, day):
    data = json.loads(raw)
    if data["meta"]["total-count"] != len(data["data"]):
        raise ValueError("incomplete outstanding debt page")
    positions = {}
    for row in data["data"]:
        dt = date.fromisoformat(row["maturity_date"])
        if not day <= dt <= day + timedelta(days=46) or row["security_type_desc"] != "Marketable":
            continue
        cusip = row["security_class2_desc"]
        if not cusip or len(cusip) != 9:
            raise ValueError("unidentified maturity")
        key = (row["maturity_date"], cusip)
        group = positions.setdefault(
            key,
            dict(
                maturity=key[0],
                cusip=cusip,
                as_of=row["record_date"],
                kind=row["security_class1_desc"],
                outstanding_bn=None,
            ),
        )
        # Reopenings create several rows. Outstanding is a CUSIP stock, never sum issued amounts.
        if row["outstanding_amt"] not in {"null", None, ""}:
            v = str(amount(row["outstanding_amt"]) / 1000)
            if group["outstanding_bn"] not in (None, v):
                raise ValueError("conflicting outstanding balances for one maturity")
            group["outstanding_bn"] = v
    if not positions or any(
        not r["outstanding_bn"] or date.fromisoformat(r["as_of"]) > day for r in positions.values()
    ):
        raise ValueError("incomplete or future maturity snapshot")
    return list(positions.values())


def announcements(raw, day):
    issues = {}
    for row in json.loads(raw):
        settle = _date_field(row, "issueDate")
        if not day <= settle <= day + timedelta(days=46) or _date_field(row, "announcementDate") > day:
            continue
        auction = _date_field(row, "competitiveAuctionCloseDate")
        if not _date_field(row, "announcementDate") <= auction <= settle:
            raise ValueError("inconsistent TreasuryDirect dates")
        key = (row["cusip"], str(auction))
        size = _auction_number(row, "offeringAmount")
        if not key[0] or size is None or size <= 0 or key in issues:
            raise ValueError("invalid or duplicate announced security")
        record = dict(
            cusip=key[0],
            term=row["securityTerm"],
            security=row["securityType"],
            announcement=row["announcementDate"][:10],
            auction=str(auction),
            settlement=str(settle),
            maturity=row["maturityDate"][:10],
            offering_bn=str(size / BN),
            maturing_kind=row.get("maturingSecuritiesType"),
            maturing_date=row.get("maturingDate", "")[:10],
            soma_outside=row.get("somaInsideOfOfferingAmount") == "No",
        )
        for src, to in (("totalMarketableAmountOutstanding", "maturing_bn"), ("somaHoldings", "soma_bn")):
            value = _auction_number(row, src)
            record[to] = None if value is None else str(value / BN)
        issues[key] = record
    return sorted(issues.values(), key=lambda r: (r["settlement"], r["cusip"]))


def settlement_windows(planned, announced, maturities):
    windows = []
    for day in sorted({r["settlement"] for r in [*planned, *announced]}):
        plans = [r for r in planned if r["settlement"] == day]
        issues = [r for r in announced if r["settlement"] == day]
        holdings = [r for r in maturities if r["maturity"] == day]
        entry = dict(
            date=day,
            scheduled=len(plans),
            announced=len(issues),
            offering_bn=None,
            maturing_bn=None,
            ex_soma_maturing_bn=None,
            ex_soma_net_face_bn=None,
        )
        if issues:
            entry["offering_bn"] = str(sum(amount(r["offering_bn"]) for r in issues))
        if holdings:
            entry["maturing_bn"] = str(sum(amount(r["outstanding_bn"]) for r in holdings))
        # Announcements repeat a maturity total per (maturity date, Bill/Coupon). Deduplicate before netting.
        groups = defaultdict(set)
        for r in issues:
            if (
                r["soma_outside"]
                and r["maturing_date"] == day
                and r["maturing_kind"]
                and r["maturing_bn"] is not None
                and r["soma_bn"] is not None
            ):
                groups[r["maturing_kind"]].add((amount(r["maturing_bn"]), amount(r["soma_bn"])))
        aligned = (
            len(plans) == len(issues)
            and bool(issues)
            and sorted((x["operation"], x["maturity"]) for x in plans)
            == sorted((x["auction"], x["maturity"]) for x in issues)
        )
        if (
            aligned
            and holdings
            and all(len(g) == 1 for g in groups.values())
            and all(
                r["maturing_kind"] in groups
                and r["soma_outside"]
                and r["maturing_date"] == day
                and r["maturing_bn"] is not None
                and r["soma_bn"] is not None
                for r in issues
            )
        ):
            pairs = [next(iter(g)) for g in groups.values()]
            if all(0 <= soma <= total for total, soma in pairs) and sum(v[0] for v in pairs) == amount(
                entry["maturing_bn"]
            ):
                rollover = sum(total - soma for total, soma in pairs)
                entry.update(
                    ex_soma_maturing_bn=str(rollover), ex_soma_net_face_bn=str(amount(entry["offering_bn"]) - rollover)
                )
        windows.append(entry)
    return windows


def dealer_results(raw, day):
    results = []
    for row in json.loads(raw):
        auction = _date_field(row, "competitiveAuctionCloseDate")
        if not day - timedelta(days=14) <= auction <= day or row["securityType"] not in ("Note", "Bond"):
            continue
        total = _auction_number(row, "subtotalCompetitiveParAwardedInsideOfOfferingAmount")
        parts = [
            _auction_number(row, f"{k}CompetitiveParAwarded")
            for k in ("primaryDealers", "directBidders", "indirectBidders")
        ]
        if not total or None in parts or sum(parts) != total or min(parts) < 0:
            continue
        results.append(
            dict(
                date=str(auction),
                cusip=row["cusip"],
                term=row["securityTerm"],
                bid_to_cover=row["bidToCoverRatio"] or None,
                high_yield_pct=row["highYield"] or None,
                dealer_pct=str((parts[0] / total * 100).quantize(Decimal("0.0001"))),
                tail_bp=None,
                limitation="no_time_matched_when_issued_yield",
            )
        )
    return sorted(results, key=lambda r: r["date"], reverse=True)
