"""Build the read-only warehouse side of a Friday market-risk edition."""

from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re
from xml.etree.ElementTree import ParseError

import fitz
from sqlalchemy import select

from apps.analysis.options.bulletin_evidence import _inspect, gc_month_settlements
from apps.collectors.twelvedata.client import TWELVE_DATA_API_URL
from apps.collectors.news.reuters_public import _parse_reuters_public_items
from apps.worker.gold_session_evidence import NY, bjt, calendar, spot
from apps.worker.gold_weekly_evidence import _official_meeting
from database.models.fedwatch_results import FedWatchResult, FedWatchResultMeeting, FedWatchResultTarget
from database.models.raw_source import RawSourceFile
from database.queries.warehouse_read import list_warehouse_macro_observations


_MONTHLY = "CPIAUCSL CPIAUCNS CPILFESL CPILFENS CPIENGSL CPIUFDSL CUSR0000SAH1 PPIFIS PCEPI PCEPILFE"
_WAREHOUSE = (
    ("treasury_rates", "DGS2 DGS3MO DGS10 DGS30 DFII10", False),
    ("fred", "T10YIE DTWEXBGS BAMLH0A0HYM2 WRESBAL WTREGEN SOFR EFFR IORB ICSA WALCL RRPONTSYD", False),
    ("fred", _MONTHLY, True),
    ("bls_public_api_v2", "CES0000000001 LNS14000000", True),
)
_FINANCING = re.compile(
    r"\b(?:credit spreads?|default(?:s|ed)?|debt restructuring|liquidity crunch|private credit|"
    r"financing (?:delays?|pressures?)|funding (?:delays?|crunch)|loan losses)\b|"
    r"\b(?:data cent(?:er|re)|AI campus|hyperscaler).{0,100}\b(?:debt|financing|funding|pause)",
    re.I,
)


def _warehouse_series(db, day, cutoff, packet, groups=_WAREHOUSE):
    for name, symbols, monthly in groups:
        for symbol in symbols.split():
            rows = list_warehouse_macro_observations(
                db,
                source_key=name,
                symbol=symbol,
                as_of=cutoff,
                require_loaded_by_cutoff=True,
                end_date=day,
                limit=15 if monthly else 65,
            )
            if not rows:
                packet["gaps"].append(dict(source=symbol, reason="no_loaded_observation"))
                continue
            rows = sorted(rows, key=lambda r: r.observation_date, reverse=True)
            values = {}
            refs = {}
            for row in rows:
                if monthly and (row.raw_path, row.retrieved_at) != (rows[0].raw_path, rows[0].retrieved_at):
                    continue
                if (
                    row.value is None
                    or not isfinite(row.value)
                    or not row.version_sha256
                    or not row.source_url
                    or not row.raw_path
                    or not row.retrieved_at
                    or row.retrieved_at > cutoff
                    or row.observation_metadata.get("quality_status") in {"invalid", "rejected", "quarantined"}
                ):
                    packet["gaps"].append(
                        dict(source=symbol, reason="unverified_observation", date=str(row.observation_date))
                    )
                    continue
                dt = str(row.observation_date)
                url = f"https://fred.stlouisfed.org/series/{symbol}" if name == "fred" else row.source_url
                ref = refs.setdefault(
                    row.raw_path,
                    dict(
                        source_key=name,
                        url=url,
                        raw_path=row.raw_path,
                        retrieved_at=bjt(row.retrieved_at),
                        facts={},
                    ),
                )
                ref["facts"][dt] = [row.warehouse_fact_id, row.batch_id, row.version_sha256]
                values[dt] = str(row.value)
            if values:
                packet["series"][symbol] = values
                packet["sources"][symbol] = list(refs.values())


def _gold_close(db, day, cutoff, packet):
    # A dated New York close from completed five-minute bars, not intraday execution analysis.
    start = datetime.combine(day - timedelta(days=38), time(16, 55), NY)
    observations = {}
    points = {}
    for row in spot(db, cutoff, "5m", start):
        at = datetime.fromisoformat(row["close_at"]).astimezone(NY)
        if at.date() > day or at.weekday() >= 5 or at.time() != time(17):
            continue
        observed = str(at.date())
        observations[observed] = str(row["c"])
        points[observed] = {k: row[k] for k in ("fact", "sha256", "close_at", "retrieved_at")}
    if observations:
        packet["series"]["XAUUSD"] = observations
        packet["sources"]["XAUUSD"] = [
            dict(
                source_key="twelvedata_xauusd_5m",
                url=f"{TWELVE_DATA_API_URL}?symbol=XAU%2FUSD&interval=5min",
                retrieved_at=max(r["retrieved_at"] for r in points.values()),
                facts=points,
            )
        ]
    if str(day) not in observations:
        packet["gaps"].append(dict(source="XAUUSD", reason="missing_friday_1700_NY"))


def _december_future(root, day, cutoff, packet):
    # GC December is a contract, never a continuous future or the option's underlying proxy.
    code = f"DEC{day.year % 100:02}"
    for observed in (day, day - timedelta(days=7)):
        paths = (root / "outputs/cme_settlement/OG" / str(observed)).glob("*/pg62-receipt.json")
        receipts = [json.loads(p.read_text()) for p in paths]
        receipts = {
            r["sha256"]: r
            for r in receipts
            if r["report_date"] == str(observed) and datetime.fromisoformat(r["retrieved_at"]) <= cutoff
        }
        if len(receipts) != 1:
            packet["gaps"].append(dict(source="GC_DEC", date=str(observed), reason="no_unique_pg62"))
            continue
        digest, r = next(iter(receipts.items()))
        raw = (root / r["raw_path"]).resolve()
        if not raw.is_relative_to(root) or r["source"] != "cme" or sha256(raw.read_bytes()).hexdigest() != digest:
            raise ValueError("GC PG62 receipt mismatch")
        try:
            with fitz.open(raw) as doc:
                bulletin, stage = _inspect(doc, "PG62", str(observed))
                quote = gc_month_settlements(doc, {code})[code]
        except ValueError as exc:
            packet["gaps"].append(dict(source="GC_DEC", date=str(observed), reason=str(exc)))
            continue
        packet["series"].setdefault("GC_DEC", {})[str(observed)] = str(quote["F"])
        packet["sources"].setdefault("GC_DEC", []).append(
            dict(
                source_key="CME PG62",
                url=r["source_url"],
                retrieved_at=r["retrieved_at"],
                raw_path=r["raw_path"],
                sha256=digest,
                date=str(observed),
                contract=code,
                bulletin=bulletin,
                stage=stage,
                page=quote["page"],
            )
        )


def _policy(db, root, day, cutoff, packet):
    notes = _official_meeting(root, day, cutoff, packet["gaps"])
    packet["policy"] = notes
    result = db.scalar(
        select(FedWatchResult)
        .where(
            FedWatchResult.persisted_at <= cutoff,
            FedWatchResult.source_as_of <= cutoff,
        )
        .order_by(FedWatchResult.source_as_of.desc(), FedWatchResult.persisted_at.desc())
        .limit(1)
    )
    if not result or result.status != "available" or result.source_as_of.astimezone(NY).date() < day:
        packet["gaps"].append(dict(source="FedWatch", reason="no_current_distribution"))
        return
    meeting = db.scalar(
        select(FedWatchResultMeeting)
        .where(
            FedWatchResultMeeting.result_id == result.result_id,
            FedWatchResultMeeting.meeting_date > day,
        )
        .order_by(FedWatchResultMeeting.meeting_date)
        .limit(1)
    )
    target = db.scalar(select(FedWatchResultTarget).where(FedWatchResultTarget.result_id == result.result_id))
    if not meeting or meeting.hike_probability is None or not target or target.status != "available":
        packet["gaps"].append(dict(source="FedWatch", reason="missing_target_or_probability"))
        return
    packet["fedwatch"] = dict(
        source_key="CME FedWatch",
        url="https://www.cmegroup.com/markets/interest-rates/cme-fedwatch-tool.html",
        as_of=bjt(result.source_as_of),
        retrieved_at=bjt(result.collected_at),
        result_id=str(result.result_id),
        snapshot_id=str(result.source_snapshot_id),
        sha256=result.content_hash,
        meeting=str(meeting.meeting_date),
        probability=str(meeting.hike_probability),
        target=[str(target.lower), str(target.upper)],
        research_publishability=result.research_publishability,
    )


def financing_leads(db, root, day, cutoff):
    """Search within already archived public RSS, before applying the topical limit. Headlines never confirm events."""
    start = datetime.combine(day - timedelta(days=4), time.min, NY).astimezone(UTC)
    rows = db.scalars(
        select(RawSourceFile)
        .where(
            RawSourceFile.source_key == "reuters_public_news",
            RawSourceFile.state == "loaded",
            RawSourceFile.storage_root == str(root),
            RawSourceFile.collected_at.between(start, cutoff),
        )
        .order_by(RawSourceFile.collected_at.desc())
    )
    hits = {}
    skipped = 0
    for row in rows:
        source = (root / row.raw_path).resolve()
        if not source.is_relative_to(root) or not source.is_file():
            skipped += 1
            continue
        raw = source.read_bytes()
        if sha256(raw).hexdigest() != row.sha256:
            raise ValueError("RSS source digest mismatch")
        if not _FINANCING.search(raw.decode("utf-8")):
            continue
        try:
            data = json.loads(raw)
            items = _parse_reuters_public_items(
                feed_text=data["xml"],
                query_group=data["query_group"],
                query=data["query"],
                fetched_at=data["fetched_at"],
                max_items=100,
            )
        except (KeyError, ValueError, ParseError):
            skipped += 1
            continue
        for item in items:
            if not item.published_at or not _FINANCING.search(item.title):
                continue
            if start <= datetime.fromisoformat(item.published_at) <= row.collected_at:
                hits.setdefault(
                    item.title,
                    dict(
                        title=item.title,
                        published_at=item.published_at,
                        retrieved_at=bjt(row.collected_at),
                        source_key=row.source_key,
                        sha256=row.sha256,
                        raw_path=row.raw_path,
                        url=item.url,
                        evidence_kind="headline_only",
                    ),
                )
    return sorted(hits.values(), key=lambda r: r["published_at"], reverse=True)[:20], skipped


def warehouse_inputs(db, root: Path, day: date, cutoff: datetime) -> dict:
    packet = dict(series={}, sources={}, gaps=[], warehouse_cutoff=bjt(cutoff))
    _warehouse_series(db, day, cutoff, packet)
    _gold_close(db, day, cutoff, packet)
    _december_future(root, day, cutoff, packet)
    _policy(db, root, day, cutoff, packet)
    packet["leads"], skipped = financing_leads(db, root, day, cutoff)
    if skipped:
        packet["gaps"].append(dict(source="Reuters RSS", reason="unreadable_archive", skipped=skipped))
    packet["calendar"] = calendar(db, root, datetime.combine(day + timedelta(days=1), time.min, NY), cutoff)
    return packet
