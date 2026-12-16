"""Decode independently published inputs. Failed sections stay visible and cannot create zeroes."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from xlrd.biffh import XLRDError

from apps.parsers.research import nyfed_funding as funding
from apps.parsers.research import policy_liquidity as policy
from apps.parsers.research import treasury_calendar as treasury


def decode(raw, manifest, gaps):
    refs = manifest["receipts"]
    day = date.fromisoformat(manifest["day"])
    result = {}

    def read(key, parse, *args, **kwargs):
        if key not in raw:
            return
        try:
            value = parse(raw[key], *args, **kwargs)
            if isinstance(value, dict) and value.get("published_at"):
                if datetime.fromisoformat(value["published_at"]) > datetime.fromisoformat(refs[key]["retrieved_at"]):
                    raise ValueError("release after capture")
            result[key] = value
        except (KeyError, ValueError, TypeError, IndexError, StopIteration, ParseError, XLRDError, BadZipFile) as exc:
            gaps.append(dict(source=key, reason=f"{type(exc).__name__}: {str(exc)[:100]}"))

    read("rmp", policy.nyfed_plan)
    read("sched", policy.purchase_schedule)
    read("tsyops", policy.purchases)
    read("borrowing", policy.borrowing)
    read("prior_borrowing", policy.borrowing)
    read("refund", policy.cash_path)
    read("auctionplan", treasury.calendar_xml, day)
    read("buyplan", treasury.calendar_xml, day, buyback=True)
    read("direct", treasury.announcements, day)
    read("auctioned", treasury.dealer_results, day)
    read("mspd", treasury.outstanding_at_maturity, day)
    read("tga_daily", treasury.cash_balances, day)
    read("sofr", funding.reference_rates, "SOFR", day)
    read("overnight", funding.reference_rates, "EFFR", day)
    read("soma", funding.soma_holdings, day)
    read("acmfile", policy.acm_daily, day)
    if "srf_allot" in refs:
        read("srf_allot", funding.standing_repo, datetime.fromisoformat(refs["srf_allot"]["retrieved_at"]))
    if "rdemeta" in raw:
        read("rde_csv", policy.reserve_demand, raw["rdemeta"])
        if "rde_csv" in result and datetime.fromisoformat(result["rde_csv"]["published_at"]) > datetime.fromisoformat(
            refs["rdemeta"]["retrieved_at"]
        ):
            gaps.append(dict(source="rdemeta", reason="RDE release after capture"))
            del result["rde_csv"]

    if "mspd" in result and any(
        date.fromisoformat(r["as_of"]) != day.replace(day=1) - timedelta(days=1) for r in result["mspd"]
    ):
        gaps.append(dict(source="mspd", reason="maturity stock from incorrect month"))
        del result["mspd"]
    if "tsyops" in result:
        cutoff = datetime.fromisoformat(refs["tsyops"]["retrieved_at"])
        if any(
            datetime.fromisoformat(r["updated_et"]).replace(tzinfo=policy.ET) > cutoff
            or date.fromisoformat(r["operation"]) > day
            for r in result["tsyops"]
        ):
            gaps.append(dict(source="tsyops", reason="purchase after capture"))
            del result["tsyops"]
    if result.get("rmp") and result.get("sched"):
        plan = result["rmp"][0]
        cap = sum(Decimal(row["max_bn"]) for row in result["sched"])
        if any((op["start"], op["end"]) != (plan["start"], plan["end"]) for op in result["sched"]) or abs(
            cap - Decimal(plan["rmp_bn"]) - Decimal(plan["reinvest_bn"])
        ) > Decimal("0.1"):
            gaps.append(dict(source="sched", reason="operation window or total inconsistent with NY Fed plan"))
            del result["sched"]
    return result
