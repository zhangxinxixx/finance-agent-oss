"""Point-in-time evidence for the intraday gold research reader."""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import select

from apps.analysis.options.bulletin_evidence import SECTIONS, inspect_pair
from apps.analysis.options.bulletin_model import build_model
from apps.analysis.options.main_report import inventory_by_side, research_packet
from apps.analysis.options.settlement_publication import read_settlement_metrics
from apps.analysis.strategy.intraday_v1.clock_and_day import resolve_strategy_day
from apps.api.services.report_reading.authority import _verified_macro_daily_binding
from apps.collectors.cme.downloader import bulletin_archive_path
from apps.features.market_data.canonical_candles import is_xauusd_compatible_row
from apps.features.options.verified_open_interest import verified_open_interest
from apps.features.research.sessions import build_session_quality
from apps.runtime.output_disposition import is_output_purged
from apps.worker.pipelines.intraday_candidate_monitor import PERIODS, spot_source
from database.models.report import ReportItem
from database.models.warehouse import LoadBatch
from database.models.warehouse_sources import NewsItemFact
from database.queries.warehouse_read import list_completed_warehouse_candles, list_warehouse_macro_observations

BJT = ZoneInfo("Asia/Shanghai")
NY = ZoneInfo("America/New_York")
FAMILY = "gold_session_research_markdown"


def bjt(value):
    if value.utcoffset() is None:
        raise ValueError("missing observation timezone")
    return value.astimezone(BJT).isoformat()


def readable(item, cutoff):
    return (not is_output_purged(item) and item.lifecycle_status == "generated"
            and item.created_at <= cutoff and all(not is_output_purged(a) and a.created_at <= cutoff
            and (a.generated_at is None or a.generated_at <= cutoff) for a in item.artifacts))


def main_text(item, root):
    primary, = (a for a in item.artifacts if a.is_primary and a.artifact_type == "analysis_md")
    path = Path(primary.file_path).resolve()
    if not path.is_relative_to(root / "outputs"):
        raise ValueError("research outside output archive")
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != primary.sha256:
        raise ValueError("research hash mismatch")
    return dict(report_id=item.report_id, sha256=primary.sha256, registered_at=bjt(item.created_at),
                markdown=raw.decode("utf-8"))


def morning(db, day, cutoff, root):
    items = db.scalars(select(ReportItem).where(
        ReportItem.family == "gold_macro_daily_markdown", ReportItem.asset == "XAUUSD",
        ReportItem.trade_date == day, ReportItem.created_at <= cutoff,
        ReportItem.lifecycle_status == "generated").order_by(ReportItem.created_at.desc()))
    for item in items:
        meta = item.report_metadata or {}
        if meta.get("historical_replay") or meta.get("delivery_mode") != "scheduled_morning":
            continue
        if not readable(item, cutoff):
            return None
        proof = _verified_macro_daily_binding(item, item.artifacts)
        if not proof or proof.reviewed_schedule != "scheduled_morning":
            return None
        at = datetime.fromisoformat(proof.analysis_cutoff)
        if at > cutoff or at.astimezone(BJT).date() != day:
            return None
        return dict(**main_text(item, root), analysis_cutoff=bjt(at), status="研究候选")


def settlement_at(db, root, day, cutoff, *, weekly_close=False):
    oi = verified_open_interest(db, cutoff)
    if not oi:
        return None
    s = read_settlement_metrics(root, oi, cutoff)
    if not s or s["phase"] not in {"PRELIMINARY", "FINAL"}:
        return None
    same_day = weekly_close and s["trade_date"] == day.isoformat()
    if not same_day and resolve_strategy_day(datetime.fromisoformat(s["available_at"])) != day:
        return None
    # Reject an older bulletin reloaded today, including Monday's stale Thursday copy.
    previous = day - timedelta(days=1)
    while previous.weekday() >= 5 or build_session_quality({"trade_date": str(previous)})["session_class"] == "HOLIDAY":
        previous -= timedelta(days=1)
    if not same_day and s["trade_date"] != previous.isoformat():
        return None
    if any(datetime.fromisoformat(v["acquired_at"]) > cutoff for v in s["sources"].values()):
        raise ValueError("future CME receipt")
    return dict(s, inventory_binding=oi["binding_id"])


def edition_key(s):
    return "/".join([s["trade_date"], s["phase"], *(s["sources"][k]["sha256"] for k in SECTIONS)])


def option_evidence(root, s, cutoff, *, include_nearby=False):
    from apps.analysis.options.edition_context import previous_edition

    paths = {k: root / bulletin_archive_path(name, s["trade_date"], s["sources"][k]["sha256"])
             for k, name in SECTIONS.items()}
    audit, legs = inspect_pair(paths, day=s["trade_date"], allow_unprinted_pnt=True)
    if ((audit["stage"], audit["bulletin"]) != (s["phase"], s["bulletin"])
            or any(audit["sources"][k]["sha256"] != s["sources"][k]["sha256"] for k in paths)):
        raise ValueError("CME edition changed")
    model = build_model(audit, legs)
    packet = research_packet(audit, model)
    if include_nearby:
        from apps.analysis.options.bulletin_model import _summary

        # Compare like-for-like signed exposures, centred on each expiry's
        # underlying contract. _summary leaves incomplete nonzero OI unpriced.
        near = [r for r in legs if abs(r["strike"] - audit["contracts"][r["expiry"]]["F"]) <= 100]
        packet["nearby_100_usd"] = [
            _summary([r for r in near if r["expiry"] == month], "within_100_usd", month)
            for month in audit["contracts"]
        ]
        if len({c["underlying"] for c in audit["contracts"].values()}) == 1:
            packet["nearby_100_usd"].append(_summary(near, "within_100_usd", "combined"))
    prior = previous_terms(root, s, cutoff)
    if prior:
        comparison = previous_edition(root, audit, legs)
        if (comparison.get("trade_date") == prior["trade_date"] and comparison.get("source_sha256")
                == {k: prior["sources"][k]["sha256"] for k in SECTIONS}):
            packet["historical_comparison"] = comparison
    packet.update(sources=s["sources"], available_at=s["available_at"], inventory_binding=s["inventory_binding"],
                  inventory_by_side=inventory_by_side(audit["contracts"], legs))
    return packet


def spot(db, cutoff, frame, start):
    duration = PERIODS[frame]
    rows = list_completed_warehouse_candles(
        db, asset="XAUUSD", source=spot_source(frame), timeframe=frame, as_of=cutoff,
        bar_duration=duration, require_loaded_by_cutoff=True, start_time=start,
        limit=int((cutoff-start) / duration) + 1)
    result = []
    for r in rows:
        ref = r.source_ref or {}
        close = r.open_time + duration
        retrieved = ref.get("retrieved_at")
        if (not is_xauusd_compatible_row(r) or ref.get("quality_status") in {"invalid", "rejected", "quarantined"}
                or not retrieved or not close <= retrieved <= cutoff
                or not all(v and math.isfinite(v) and r.low <= v <= r.high for v in (r.open, r.high, r.low, r.close))):
            continue
        result.append(dict(open_at=bjt(r.open_time), close_at=bjt(close), retrieved_at=bjt(retrieved),
                           o=r.open, h=r.high, l=r.low, c=r.close, fact=r.warehouse_fact_id, sha256=r.version_sha256))
    return result


def macro_evidence(db, cutoff):
    # Keep the two latest observations per provider, never splice providers for a change.
    keys = ("DGS2 DGS10 DGS30 DFII5 DFII10 DFII30 T10YIE DXY DTWEXBGS VIXCLS DCOILWTICO DCOILBRENTEU "
            "BAMLH0A0HYM2 EFFR IORB SOFR RRPONTSYD WALCL WRESBAL WTREGEN GDP_NOW ICSA CPIAUCSL CPILFESL "
            "PCEPI PCEPILFE PPIACO PAYEMS UNRATE AHEPTI RSAFS GLD_gold_holdings_tonnes COT_GOLD_combined_mm_net")
    data = {}
    for symbol in keys.split():
        rows = list_warehouse_macro_observations(db, symbol=symbol, as_of=cutoff, limit=8,
                                                require_loaded_by_cutoff=True, end_date=cutoff.date())
        for row in sorted(rows, key=lambda r: r.observation_date, reverse=True):
            if row.source_key not in {"fred", "treasury_rates", "cnbc", "atlanta_fed_gdpnow", "spdr_gld",
                                      "ssga_gld", "cftc", "fed_prates", "treasury_fiscaldata"}:
                continue
            if row.value is None or not math.isfinite(row.value) or row.retrieved_at is None:
                continue
            series = data.setdefault(symbol + "/" + row.source_key, [])
            if len(series) < 2:
                series.append(dict(date=str(row.observation_date), value=row.value, unit=row.unit,
                                   retrieved_at=bjt(row.retrieved_at), url=row.source_url, fact=row.warehouse_fact_id))
    return data


def headlines(db, start, cutoff):
    rows = db.scalars(select(NewsItemFact).join(LoadBatch, NewsItemFact.batch_id == LoadBatch.id).where(
        LoadBatch.status == "loaded", LoadBatch.load_time <= cutoff,
        NewsItemFact.source_key.in_(("fed_rss", "reuters_public_news", "eia_energy")),
        NewsItemFact.published_at.between(start, cutoff), NewsItemFact.fetched_at <= cutoff,
        NewsItemFact.title.op("~*")("federal reserve|gold|treasur|yield|inflation|dollar|fed |payroll|crude|oil |PPI|CPI|PCE|retail sales|GDP")
    ).order_by(NewsItemFact.fetched_at.desc()))
    unique = {}
    for r in rows:
        unique.setdefault(r.duplicate_key, dict(source=r.source_key, title=r.title, url=r.url,
                          published=bjt(r.published_at), retrieved=bjt(r.fetched_at), fact=r.id))
    return list(unique.values())


def _archive_clocks(raw):
    from apps.collectors.news.bls import _parse_ics_datetime, _parse_ics_events

    if raw["source_key"] == "bls_calendar":
        for event in _parse_ics_events(raw["ics"]):
            stamp = event.get("DTSTART", "")
            zone = event.get("DTSTART_TZID")
            if "T" not in stamp or not (zone or stamp.endswith("Z")):
                continue
            at = _parse_ics_datetime(stamp, zone)
            if at:
                yield event["SUMMARY"], datetime.fromisoformat(at)
    elif raw["source_key"] == "bea_calendar":
        for title, release in raw["payload"].items():
            if not isinstance(release, dict) or "by State" in title:
                continue
            for stamp in release.get("release_dates", []):
                if isinstance(stamp, str) and "T" in stamp:
                    instant = datetime.fromisoformat(stamp)
                    if instant.utcoffset() is not None:
                        yield title, instant


def calendar(db, root, start, cutoff):
    from apps.collectors.news.fomc_announcement_times import confirmed_meetings
    from apps.event_sla.sla_orchestrator import official_intraday_events

    events = []
    for source in ("bls_calendar", "bea_calendar"):
        record = db.execute(select(NewsItemFact.raw_path, LoadBatch.load_time).join(
            LoadBatch, LoadBatch.id == NewsItemFact.batch_id).where(
            LoadBatch.status == "loaded", LoadBatch.load_time <= cutoff, NewsItemFact.source_key == source,
            NewsItemFact.verification_status == "official_confirmed", NewsItemFact.fetched_at <= cutoff,
            NewsItemFact.raw_path.is_not(None)).order_by(NewsItemFact.fetched_at.desc()).limit(1)).first()
        if not record:
            continue
        path = (root / record.raw_path).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            continue
        raw = json.loads(path.read_bytes())
        if raw["source_key"] != source or datetime.fromisoformat(raw["fetched_at"]) > cutoff:
            raise ValueError("calendar source mismatch")
        for title, instant in _archive_clocks(raw):
            if start <= instant <= cutoff + timedelta(days=7):
                events.append(dict(event_time=instant, available_at=record.load_time, source_key=source,
                                   title=title, verification_status="official_confirmed", event_id=raw["source_url"]))
    for meeting in confirmed_meetings(root, cutoff):
        for key, title in (("decision_at", "FOMC decision"), ("press_at", "FOMC press conference")):
            instant = datetime.fromisoformat(meeting[key])
            if start <= instant <= cutoff + timedelta(days=7):
                events.append(dict(event_time=instant, available_at=cutoff, title=title, source_key="fomc_calendar",
                                   verification_status="official_confirmed", event_id=meeting["calendar_url"]))
    unique = {(r["event_time"], r["title"]): r for r in official_intraday_events(events, cutoff)}
    return [dict(at=bjt(at), title=title, source=r["source_key"], url=r["event_id"])
            for (at, title), r in sorted(unique.items())]


def previous_terms(root, s, cutoff):
    # The comparison is only eligible if its paired receipts predate this research.
    archives = root / "outputs/cme_settlement/OG"
    editions = []
    for path in archives.glob("????-??-??/*/v1.json"):
        if path.parents[1].name >= s["trade_date"]:
            continue
        old = json.loads(path.read_bytes())
        if (old["phase"] == s["phase"] and int(old["bulletin"]) == int(s["bulletin"]) - 1
                and datetime.fromisoformat(old["available_at"]) <= cutoff
                and all(datetime.fromisoformat(v["acquired_at"]) <= cutoff for v in old["sources"].values())):
            editions.append(old)
    if len(editions) == 1:
        return editions[0]
    return None
