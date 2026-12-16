"""Week-specific source checks and read-only projections for the Sunday research brief."""

from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from pathlib import Path

from bs4 import BeautifulSoup

from apps.analysis.options.settlement_publication import publish_settlement_metrics
from apps.collectors.cme.downloader import DEFAULT_SECTION_FILE
from apps.collectors.macro.fomc_release import _projections, _statement, projection_revisions
from apps.features.macro.fomc_editions import latest_fomc_brief
from apps.features.macro.inflation import SERIES as INFLATION_SERIES, build_inflation
from apps.features.research.gold_weekly_comparisons import build_weekly_comparisons
from apps.scheduler.cme_refresh import cme_collection_lock, refresh_cme_bulletin
from apps.worker.gold_session_evidence import NY, bjt, settlement_at
from apps.worker.pipelines.cme_archive import collected_bulletin


def ensure_friday_settlement(db, root: Path, day: date):
    """Sunday's one data-only check. Never trigger an options report or accept an older PDF as Friday."""
    now = datetime.now(UTC)
    existing = settlement_at(db, root, day, now, weekly_close=True)
    if existing and existing["trade_date"] == str(day):
        return "already_verified"
    with cme_collection_lock(root) as acquired:
        if not acquired:
            return "collection_busy"
        raw = collected_bulletin(db, root, DEFAULT_SECTION_FILE, now)
        if not raw or raw.report_date != str(day):
            outcome = refresh_cme_bulletin(storage_root=root, catch_up=True, expected_trade_date=day)
            if outcome["status"] != "collected":
                return outcome["status"]
            raw = collected_bulletin(db, root, DEFAULT_SECTION_FILE, datetime.now(UTC))
        if not raw or raw.report_date != str(day):
            return "missing_matching_receipt"
        publish_settlement_metrics(root, raw)
        return "settlement_checked"


def _official_meeting(root, day, cutoff, gaps):
    # Re-parse the original Fed pages, not last week's analyst interpretation.
    brief = latest_fomc_brief(root, cutoff)
    if not brief:
        return []
    meeting = date.fromisoformat(brief["meeting_date"])
    if meeting > day or datetime.fromisoformat(brief["decision_at"]) > cutoff:
        return []
    notes = []
    for key, label in (("statement", "美联储议息声明"), ("projections", "美联储经济预测")):
        item = brief["official"].get(key) or {}
        if not item.get("raw_ref"):
            continue
        published = datetime.fromisoformat(brief["decision_at"])
        fetched = datetime.fromisoformat(item["fetched_at"])
        stamp = published.astimezone(NY).date()
        kind = "newsevents/pressreleases/monetary" if key == "statement" else "monetarypolicy/fomcprojtabl"
        ending = "a.htm" if key == "statement" else ".htm"
        url = f"https://www.federalreserve.gov/{kind}{stamp:%Y%m%d}{ending}"
        folder = root / "raw/fomc_release" / str(meeting)
        path = folder / f"{item['sha256']}.html"
        try:
            if (
                stamp != meeting
                or not published <= fetched <= cutoff
                or item["url"] != url
                or root / item["raw_ref"] != path
                or path.resolve() != path
                or path.parent != folder
            ):
                raise ValueError("FOMC source identity mismatch")
            raw = path.read_bytes()
            if sha256(raw).hexdigest() != item["sha256"]:
                raise ValueError("FOMC archive digest mismatch")
            soup = BeautifulSoup(raw, "html.parser")
            detail = _statement(soup, stamp) if key == "statement" else _projections(soup, stamp)
        except (ValueError, OSError) as exc:
            gaps.append(dict(source=label, reason=type(exc).__name__, url=url))
            continue
        notes.append(
            dict(
                label=label,
                period=str(stamp),
                url=url,
                published_bjt=bjt(published),
                retrieved_at=bjt(fetched),
                sha256=item["sha256"],
                raw_path=item["raw_ref"],
                fact=detail["summary"],
                original=detail.get("quote"),
            )
        )
        if key == "projections":
            notes[-1]["median_pct_by_round"] = projection_revisions(soup, stamp)
    return notes


def _matched_closes(packet, root, charts, cutoff, gaps):
    """Provider timestamps are bar starts. Join actual completed closes, never nearest neighbours."""
    periods = [packet["price"]["baseline"], *packet["price"]["sessions"]]
    start = datetime.fromisoformat(periods[0]["end_at"])
    end = datetime.fromisoformat(packet["market_close"])
    gold = {datetime.fromisoformat(r["close_at"]): r["c"] for r in packet["candles"]["5m"]}
    hours = sorted(t for t in gold if start <= t <= end and not t.minute)
    values, receipts = {}, {}
    for series in charts["series"]:
        ticker = series["ticker"]
        delay = series["delay_seconds"]
        fetched = datetime.fromisoformat(series["retrieved_at"])
        if (
            series["status"] != "available"
            or series["resolution_seconds"] != 3600
            or delay is None
            or delay < 0
            or fetched > cutoff
        ):
            gaps.append(dict(source=ticker, reason=series.get("error_class") or "unverified_hourly_series"))
            continue
        ref = series["source_refs"][0]
        closes = {}
        for bar in series["bars"]:
            at = datetime.fromisoformat(bar["time"]) + timedelta(hours=1)
            if start <= at <= end and at in gold and at + timedelta(seconds=delay) <= fetched:
                closes[at] = bar["close"]
        if not closes:
            gaps.append(dict(source=ticker, reason="no_matching_hourly_close"))
            continue
        raw = root / ref["raw_path"]
        receipts[ticker] = dict(
            url=ref["source_url"],
            retrieved_at=bjt(fetched),
            delay_seconds=delay,
            captured_at=bjt(max(closes)),
            front_contract=series["front_contract"],
            raw_path=ref["raw_path"],
            sha256=sha256(raw.read_bytes()).hexdigest(),
        )
        values[ticker] = closes
    # Use the complete same-source DXY window if available, without filling any
    # missing TV bars from the separate CNBC daily observation series.
    dxy = values.get("TVC:DXY", {})
    if start in dxy and end in dxy:
        receipt = receipts["TVC:DXY"]
        history = []
        for session in reversed(periods):
            at = datetime.fromisoformat(session["end_at"])
            if at in dxy:
                history.append(dict(date=session["trade_date"], value=dxy[at], **receipt, close_at=bjt(at)))
        packet["observations"]["DXY"] = dict(
            source="TradingView TVC:DXY 纽约17:00的小时收盘", unit="点", history=history
        )
    return dict(
        columns=["close_at_bjt", "XAUUSD", *values],
        rows=[[bjt(at), gold[at], *(series.get(at) for series in values.values())] for at in hours],
        receipts=receipts,
        parsed_path=charts["parsed_path"],
    )


def add_weekly_evidence(packet, root, day, cutoff, supplemental):
    """Carry source identity, release dates and the separate after-close window through the same freeze."""
    observations = packet["observations"]
    gaps = packet.setdefault("source_gaps", [])
    if supplemental:
        gaps.extend(supplemental["gaps"])
        packet["official_receipts"] = supplemental["receipts"]
        packet["sources"].extend(supplemental["sources"])
        # A Cboe close replaces the entire lagged VIX series, never just one endpoint.
        observations.update(supplemental["observations"])
        packet["hourly"] = _matched_closes(packet, root, supplemental["charts"], cutoff, gaps)
        clocks = {(r["at"], r["title"]) for r in packet["calendar"]}
        for event in supplemental["calendar"]:
            normalized = event["title"].removesuffix(" (PPI)").removesuffix(" (CPI)")
            if (event["at"], normalized) not in clocks:
                packet["calendar"].append(event)
        packet["cme_collection"] = supplemental["cme_collection"]
        packet["warehouse_refresh"] = supplemental["warehouse_refresh"]
    packet["sources"].extend(_official_meeting(root, day, cutoff, gaps))
    packet["calendar"].sort(key=lambda r: r["at"])
    packet["comparisons"] = build_weekly_comparisons(packet["price"], observations)
    monthly = [
        dict(symbol=key, source=series["source"], source_url=row["url"], warehouse_fact_id=row["fact"], **row)
        for key, series in observations.items()
        if key in INFLATION_SERIES
        for row in series["history"]
    ]
    inflation = build_inflation(monthly, as_of=cutoff.isoformat())
    packet["inflation"] = {k: v for k, v in inflation["series"].items() if v.get("observation_date")}
    options = packet["options"]
    if options is None or options["trade_date"] != str(day):
        gaps.append(dict(source="周五 CME 期权公报", reason="no_verified_friday_pair"))
    if options:
        packet["options_timing"] = {
            "matches_friday": options["trade_date"] == str(day),
            "available_after_close": datetime.fromisoformat(options["available_at"])
            > datetime.fromisoformat(packet["market_close"]),
            "unprinted_totals": [
                {key: check[key] for key in ("expiry", "side", "field")}
                for check in options["validation"]
                if check["expected"] is None
            ],
        }
    packet["outlook"] = {"from": str(day + timedelta(days=3)), "through": str(day + timedelta(days=7))}
