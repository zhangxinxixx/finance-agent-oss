"""Evidence for comparing adjacent OG bulletins with the traded GC delivery month."""

from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
import json
import math
import re
from pathlib import Path
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
import fitz
import requests
from sqlalchemy import select

from apps.analysis.options.bulletin_evidence import SECTIONS, _inspect, inspect_pair
from apps.analysis.options.bulletin_model import _curve, build_model
from apps.collectors.cme.downloader import bulletin_archive_path
from apps.features.options.black76 import CONTRACT_MULTIPLIER, black76_gamma
from apps.runtime.immutable_artifact import ImmutableArtifactItem, immutable_json_item, write_immutable_artifact_bundle
from database.models.warehouse_sources import NewsItemFact

BJT = ZoneInfo("Asia/Shanghai")
CHICAGO = ZoneInfo("America/Chicago")
FUTURES_CODES = "FGHJKMNQUVXZ"


def _key(row):
    return row["expiry"], row["option_type"], row["strike"]


def _net(rows):
    if not rows or any(r["iv"] is None and r["open_interest"] for r in rows):
        return None
    return math.fsum(r["gex"] for r in rows if r["iv"] is not None)


def _attribution(prior_rows, rows):
    old, new = ({_key(r): r for r in source} for source in (prior_rows, rows))
    common = old.keys() & new.keys()
    factors = ("F", "T", "r", "iv", "open_interest")
    parts = dict.fromkeys(factors, 0.0)
    for key in sorted(common):
        a, b = old[key], new[key]
        if a["iv"] is None or b["iv"] is None:
            if a["open_interest"] or b["open_interest"]:
                return {"status": "incomplete_model_coverage", "common_legs": len(common)}
            continue
        state = {k: a[k] for k in factors}
        previous = a["gex"]
        for factor in factors:
            state[factor] = b[factor]
            f = state["F"]
            gamma = black76_gamma(f, b["strike"], state["iv"], state["T"], state["r"])
            value = (
                (1 if b["option_type"] == "CALL" else -1)
                * gamma
                * state["open_interest"]
                * CONTRACT_MULTIPLIER
                * f
                * f
                * 0.01
            )
            parts[factor] += value - previous
            previous = value
    return {
        "status": "available",
        "common_legs": len(common),
        "order": list(factors),
        "effects_usd_per_1pct": parts,
        "new_only_legs": len(new.keys() - old.keys()),
        "prior_only_legs": len(old.keys() - new.keys()),
    }


def previous_edition(root, audit, rows):
    base = root / "raw/cme/daily_bulletin"
    day = date.fromisoformat(audit["trade_date"])
    days = sorted(
        (
            p
            for p in base.glob("????-??-??")
            if p.name < day.isoformat() and list(p.glob(Path(SECTIONS["PG64"]).stem + "_*.pdf"))
        ),
        reverse=True,
    )
    if not days:
        return {"status": "no_previous_archive"}
    prior_day = days[0].name
    paths = {}
    for section, name in SECTIONS.items():
        matches = []
        for path in days[0].glob(Path(name).stem + "_*.pdf"):
            digest = sha256(path.read_bytes()).hexdigest()
            if root / bulletin_archive_path(name, prior_day, digest) != path:
                continue
            with fitz.open(path) as doc:
                number, phase = _inspect(doc, section, prior_day)
            if phase == audit["stage"] and int(number) == int(audit["bulletin"]) - 1:
                matches.append(path)
        if len(matches) != 1:
            return {"status": "adjacent_matching_edition_unavailable", "trade_date": prior_day}
        paths[section] = matches[0]
    old, legs = inspect_pair(paths, day=prior_day, allow_unprinted_pnt=True)
    if {m: c["underlying"] for m, c in old["contracts"].items()} != {
        m: c["underlying"] for m, c in audit["contracts"].items()
    }:
        return {"status": "delivery_month_changed", "trade_date": prior_day}
    model = build_model(old, legs)
    source = {_key(r): r for r in legs}
    costs = []
    for m, c in audit["contracts"].items():
        base_strike = min((r["strike"] for r in rows if r["expiry"] == m), key=lambda k: (abs(k - c["F"]), k))
        for r in rows:
            a = source.get(_key(r))
            if r["expiry"] == m and r["strike"] == base_strike and a and None not in (a["settlement"], r["settlement"]):
                costs.append(
                    dict(
                        expiry=m,
                        side=r["option_type"],
                        strike=r["strike"],
                        prior_usd=a["settlement"] * 100,
                        current_usd=r["settlement"] * 100,
                    )
                )
    return dict(
        status="available",
        trade_date=prior_day,
        bulletin=old["bulletin"],
        phase=old["stage"],
        source_sha256={s: v["sha256"] for s, v in old["sources"].items()},
        contracts=old["contracts"],
        skew=model["skew"],
        prior_full_net_gex=_net(legs),
        current_full_net_gex=_net(rows),
        prior_rows=len(legs),
        current_rows=len(rows),
        premium_per_contract=costs,
        attribution=_attribution(legs, rows),
    )


def capture_once(directory, key, url):
    """Store one public response with its true retrieval time, so retries use the same edition."""
    receipt = directory / f"{key}.json"
    body = directory / f"{key}.raw"
    if not receipt.is_file():
        reply = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=(6, 18))
        reply.raise_for_status()
        meta = {"url": url, "retrieved_at": datetime.now(UTC).isoformat(), "sha256": sha256(reply.content).hexdigest()}
        write_immutable_artifact_bundle(
            [ImmutableArtifactItem(body, reply.content, "binary"), immutable_json_item(receipt, meta)]
        )
    meta, content = json.loads(receipt.read_bytes()), body.read_bytes()
    if meta["url"] != url or sha256(content).hexdigest() != meta["sha256"]:
        raise ValueError("public report input does not match its frozen receipt")
    return meta, content


def gc_ticker(underlying):
    month = datetime.strptime(underlying.removeprefix("GC "), "%b%y")
    return f"GC{FUTURES_CODES[month.month - 1]}{month:%y}.CMX"


def _bars(records, minutes):
    grouped = defaultdict(list)
    for bar in records:
        stamp = datetime.fromtimestamp(bar[0], CHICAGO)
        opening = stamp.replace(hour=17, minute=0, second=0, microsecond=0)
        if stamp.hour < 17:
            opening -= timedelta(days=1)
        origin = int(opening.timestamp())
        slot = origin + (bar[0] - origin) // (minutes * 60) * minutes * 60
        grouped[slot].append(bar)
    result = []
    for t, group in sorted(grouped.items()):
        if [bar[0] for bar in group] != list(range(t, t + minutes * 60, 900)):
            continue
        result.append(
            dict(
                close_bjt=datetime.fromtimestamp(t + minutes * 60, BJT).isoformat(),
                o=group[0][1],
                h=max(b[2] for b in group),
                l=min(b[3] for b in group),
                c=group[-1][4],
            )
        )
    return result


def contract_chart(directory, underlying, settle):
    ticker = gc_ticker(underlying)
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?interval=15m&range=5d"
    receipt, body = capture_once(directory, "contract-15m", url)
    data = json.loads(body)["chart"]["result"][0]
    meta = data["meta"]
    if (meta["symbol"], meta["currency"], meta["instrumentType"], meta["exchangeName"], meta["dataGranularity"]) != (
        ticker,
        "USD",
        "FUTURE",
        "CMX",
        "15m",
    ):
        raise ValueError("intraday quote contract or interval mismatch")
    at = datetime.fromtimestamp(meta["regularMarketTime"], UTC)
    captured = datetime.fromisoformat(receipt["retrieved_at"])
    if at > captured:
        raise ValueError("GC quote is later than its receipt")
    quote = data["indicators"]["quote"][0]
    series = list(zip(data["timestamp"], *(quote[k] for k in ("open", "high", "low", "close")), strict=True))
    closed = [
        (t, *(round(float(v), 2) for v in (opening, high, low, close)))
        for t, opening, high, low, close in series
        if t % 900 == 0
        and t + 900 <= at.timestamp()
        and None not in (opening, high, low, close)
        and all(math.isfinite(v) for v in (opening, high, low, close))
        and 0 < low <= min(opening, close) <= max(opening, close) <= high
    ]
    return dict(
        status="available",
        ticker=ticker,
        **receipt,
        price=meta["regularMarketPrice"],
        quote_bjt=at.astimezone(BJT).isoformat(),
        quote_minus_settlement=round(meta["regularMarketPrice"] - settle, 2),
        quote_age_at_capture_minutes=round((captured - at).total_seconds() / 60, 1),
        delay_minutes=meta.get("exchangeDataDelayedBy"),
        session_high=meta.get("regularMarketDayHigh"),
        session_low=meta.get("regularMarketDayLow"),
        bar_alignment="GC session opens 17:00 America/Chicago; only complete contiguous 15m bars",
        bars_15m=_bars(closed, 15)[-12:],
        bars_1h=_bars(closed, 60)[-5:],
        bars_4h=_bars(closed, 240)[-4:],
    )


def _fed_statement(db, directory, day, cutoff):
    lo = datetime.combine(day, datetime.min.time(), CHICAGO) - timedelta(days=2)
    stmt = (
        select(NewsItemFact.url, NewsItemFact.published_at)
        .where(
            NewsItemFact.source_key == "fed_rss",
            NewsItemFact.title == "Federal Reserve issues FOMC statement",
            NewsItemFact.published_at.between(lo, cutoff),
            NewsItemFact.fetched_at <= cutoff,
            NewsItemFact.verification_status == "official_confirmed",
        )
        .order_by(NewsItemFact.published_at.desc())
        .limit(1)
    )
    entry = db.execute(stmt).first()
    if entry is None or not re.fullmatch(
        r"https://www\.federalreserve\.gov/newsevents/pressreleases/monetary\d{8}a\.htm", entry.url
    ):
        return {"status": "no_verified_statement_in_window"}
    receipt, body = capture_once(directory, "fomc-statement", entry.url)
    paragraphs = [p.get_text(" ", strip=True) for p in BeautifulSoup(body, "html.parser").select("p")]
    sentence = next((p.split(". ")[0] for p in paragraphs if "target range for the federal funds rate" in p), None)
    return dict(
        status="available" if sentence else "statement_text_unavailable",
        **receipt,
        release_bjt=entry.published_at.astimezone(BJT).isoformat(),
        decision_sentence=sentence,
    )


def edition_context(db, root, audit, rows, cutoff):
    day = date.fromisoformat(audit["trade_date"])
    first = next(iter(audit["contracts"].values()))
    directory = root / "raw/cme_report_inputs" / day.isoformat() / audit["sources"]["PG64"]["sha256"] / "v2"
    output = {}
    for key, load in (
        ("previous_bulletin", lambda: previous_edition(root, audit, rows)),
        ("intraday_gc", lambda: contract_chart(directory, first["underlying"], first["F"])),
        ("fomc_statement", lambda: _fed_statement(db, directory, day, cutoff)),
    ):
        try:
            output[key] = load()
        except (OSError, ValueError, KeyError, IndexError, TypeError, requests.RequestException) as exc:
            output[key] = {"status": "unavailable", "reason": f"{type(exc).__name__}: {str(exc)[:240]}"}
    center = round(first["F"] / 25) * 25
    strikes = {center + i for i in (-100, -50, -25, 0, 25, 50, 100)}
    chart = output["intraday_gc"]
    if chart["status"] == "available":
        strikes.add(round(chart["price"] / 5) * 5)
    ladder = defaultdict(dict)
    for r in rows:
        if r["strike"] in strikes:
            ladder[r["expiry"], r["strike"]][r["option_type"]] = {
                k: r[k] for k in ("open_interest", "oi_change", "regular_volume", "settlement")
            }
    near = [r for r in rows if abs(r["strike"] - r["F"]) <= 100]
    far = [r for r in rows if abs(r["strike"] - r["F"]) > 100]
    traded = [r for r in rows if not r["zero_regular"]]
    output.update(
        nearby_ladder=[{"expiry": m, "strike": k, **v} for (m, k), v in sorted(ladder.items())],
        gex_window=dict(
            width_usd=100,
            near_net_gex=_net(near),
            outside_net_gex=_net(far),
            near_crossings=_curve(near, first["F"])[1] if _net(near) is not None else None,
            traded_only_crossings=_curve(traded, first["F"])[1] if _net(traded) is not None else None,
        ),
    )
    return output
