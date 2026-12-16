"""Inputs to the local warehouse freshness check: the installed timer and independent monthly releases."""

import json
import os
import re
import subprocess
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

NY = ZoneInfo("America/New_York")
BLS = "https://api.bls.gov/publicAPI/v2/timeseries/data/CUSR0000SA0"
BEA = "https://www.bea.gov/data/personal-consumption-expenditures-price-index"


def installed_dispatches(now):
    output = subprocess.check_output(
        ["systemctl", "--user", "show", "finance-agent-market-refresh.timer", "-p", "TimersCalendar", "--value"],
        text=True,
        timeout=5,
    )
    calendars = re.findall(r"OnCalendar=([^;]+?)\s*;", output)
    if not calendars:
        raise ValueError("market collector has no installed calendar")
    base = (now - timedelta(days=8)).astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    env = {**os.environ, "TZ": "UTC", "LC_ALL": "C"}
    due = set()
    groups = {}
    for calendar in calendars:
        clock = re.search(r"\S+:(\d+|\*)(?:/(\d+))?:(\d{2})(?:\s|$)", calendar)
        if not clock:
            raise ValueError("unsupported installed market timer expression")
        step = int(clock[2]) if clock[2] else 1 if clock[1] == "*" else None
        if step is not None and not 1 <= step <= 60:
            raise ValueError("invalid installed market timer repetition")
        groups.setdefault(step, []).append(calendar)
    for step, batch in groups.items():
        # Eight days cover the published trading week. Bound the installed minute
        # repetitions by their actual step; a fixed calendar occurs at most daily.
        count = 8 * 24 * 60 // step + 2 if step else 10
        upcoming = subprocess.check_output(
            ["systemd-analyze", "calendar", "--base-time=" + base, "--iterations=" + str(count), *batch],
            env=env,
            text=True,
            timeout=15,
        )
        for stamp in re.findall(
            r"(?:Next elapse|Iteration #\d+):\s+\w+ (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) UTC", upcoming
        ):
            utc = datetime.fromisoformat(stamp).replace(tzinfo=UTC)
            if utc <= now:
                due.add(utc)
    if not due:
        raise ValueError("no collection dispatch in the checked calendar interval")
    return sorted(due, reverse=True)


def _bls(get):
    response = get(BLS)
    doc = response.json()
    series = doc["Results"]["series"]
    if doc["status"] != "REQUEST_SUCCEEDED" or len(series) != 1 or series[0]["seriesID"] != "CUSR0000SA0":
        raise ValueError("BLS CPI series identity mismatch")
    records = [
        r for r in series[0]["data"] if r.get("latest") == "true" and re.fullmatch(r"M(0[1-9]|1[0-2])", r["period"])
    ]
    if len(records) != 1 or not Decimal(records[0]["value"]).is_finite():
        raise ValueError("BLS latest CPI observation unavailable")
    row = records[0]
    return {
        "period": date(int(row["year"]), int(row["period"][1:]), 1).isoformat(),
        "value": row["value"],
        "source": BLS,
        "sha256": sha256(response.content).hexdigest(),
    }


def _bea(get):
    product = get(BEA)
    links = {
        urljoin(BEA, a["href"])
        for a in BeautifulSoup(product.content, "html.parser").select("a[href]")
        if a.get_text(" ", strip=True).lower() == "current release"
    }
    if len(links) != 1:
        raise ValueError("BEA current release link is ambiguous")
    url = links.pop()
    if urlparse(url).hostname != "www.bea.gov" or not re.fullmatch(
        r"/news/\d{4}/personal-income-and-outlays-[a-z]+-\d{4}", urlparse(url).path, re.I
    ):
        raise ValueError("BEA release identity mismatch")
    response = get(url)
    soup = BeautifulSoup(response.content, "html.parser")
    labels = [
        match[1]
        for heading in soup.select("h1")
        if (
            match := re.fullmatch(
                r"Personal Income and Outlays,\s*([A-Za-z]+ \d{4})", heading.get_text(" ", strip=True)
            )
        )
    ]
    if len(labels) != 1:
        raise ValueError("BEA release reference month missing")
    line = next(
        (p.get_text(" ", strip=True) for p in soup.select("p") if "Next release:" in p.get_text(" ", strip=True)), ""
    )
    next_release = re.search(
        r"Next release:\s*([A-Za-z]+ \d{1,2}, \d{4}),?\s+at\s+(\d{1,2}:\d{2})\s*([ap])\.m\.\s+(EST|EDT).*?Personal Income and Outlays,\s*([A-Za-z]+ \d{4})",
        line,
        re.I,
    )
    if not next_release:
        raise ValueError("BEA upcoming release time or reference month missing")
    next_at = datetime.strptime(
        next_release[1] + " " + next_release[2] + " " + next_release[3].upper() + "M", "%B %d, %Y %I:%M %p"
    ).replace(tzinfo=NY)
    if next_at.tzname() != next_release[4].upper():
        raise ValueError("BEA release timezone mismatch")
    return {
        "period": datetime.strptime(labels[0], "%B %Y").date().isoformat(),
        "next_period": datetime.strptime(next_release[5], "%B %Y").date().isoformat(),
        "next_at": next_at.isoformat(),
        "source": url,
        "sha256": sha256(response.content).hexdigest(),
    }


def release_controls(root: Path, now: datetime):
    """Keep the first receipt. A later check can recover a transient HTTP failure once."""
    local = now.astimezone(NY)
    business = local.date()
    if business.weekday() > 4:
        business -= timedelta(days=business.weekday() - 4)
    phase = "after" if business != local.date() or local.time() >= time(8, 30) else "before"
    directory = root / "monitoring" / "warehouse_freshness" / "official_release_checks" / business.isoformat() / phase
    directory.mkdir(parents=True, exist_ok=True)

    def get(url):
        reply = requests.get(url, timeout=(4, 10), headers={"User-Agent": "finance-agent/0.1"})
        reply.raise_for_status()
        return reply

    controls = {}
    for symbol, collect in (("CPIAUCSL", _bls), ("PCEPI", _bea)):
        target = directory / (symbol + ".json")
        if target.exists():
            first = json.loads(target.read_bytes())
            if (
                first["status"] == "unavailable"
                and first["reason"] in {"HTTPError", "ConnectionError", "ReadTimeout", "ConnectTimeout"}
                and now - datetime.fromisoformat(first["checked_at"]) >= timedelta(minutes=30)
            ):
                target = directory / (symbol + ".recheck.json")
        if not target.exists():
            try:
                receipt = {"status": "available", **collect(get)}
            except (requests.RequestException, KeyError, ValueError, ArithmeticError) as exc:
                receipt = {"status": "unavailable", "reason": type(exc).__name__}
            receipt["checked_at"] = datetime.now(UTC).isoformat()
            tmp = target.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps(receipt, ensure_ascii=False) + "\n")
            os.replace(tmp, target)
        controls[symbol] = json.loads(target.read_bytes())
    return controls


def monthly_control(symbol, control, now):
    if not control or control["status"] != "available" or datetime.fromisoformat(control["checked_at"]) > now:
        return None
    period = date.fromisoformat(control["period"])
    if symbol == "CPIAUCSL":
        return period, False, f"BLS 季调 CPI 最新公布期 {period:%Y-%m}，公布值 {control['value']}。"
    next_at = datetime.fromisoformat(control["next_at"])
    if now >= next_at:
        return date.fromisoformat(control["next_period"]), False, "本期应已到 BEA 官方发布时刻。"
    return period, True, f"BEA 当前公报为 {period:%Y-%m}，下一期定于 {next_at.isoformat()}。"
