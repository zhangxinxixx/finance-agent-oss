"""Collect dated Federal Reserve releases for one scheduled FOMC meeting."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, date, datetime
from fractions import Fraction
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
import httpx
import pymupdf

from apps.parsers.news.fomc_calendar import FOMC_CALENDAR_URL, parse_fomc_calendar_html
from apps.runtime.immutable_artifact import ImmutableArtifactItem, immutable_json_item, write_immutable_artifact_bundle


_FED = "https://www.federalreserve.gov"
_RATE = r"(?:\d+[- ]\d+/\d+|\d+/\d+|\d+(?:\.\d+)?)"
_TARGET = re.compile(rf"\b(?:at|to|of)\s+({_RATE})\s+to\s+({_RATE})\s+percent\b", re.I)
_SUBJECT = re.compile(r"\b(?:the committee|the federal open market committee|the FOMC)\s+(?:today\s+)?(?:decided|voted|agreed|raised|lowered|maintained|kept)\b", re.I)


def _text(node):
    return " ".join(node.stripped_strings) if node is not None else ""


def _official_date(day):
    return f"{day:%B} {day.day}, {day.year}"


def _rate(value):
    parts = re.split(r"[- ]", value.strip(), maxsplit=1)
    return float(sum(Fraction(part) for part in parts))


def _statement(soup, day):
    # The Fed press page uses "December 09" while other releases use "December 9".
    if (_text(soup.select_one(".article__time")) not in {_official_date(day), day.strftime("%B %d, %Y")}
            or "fomc statement" not in _text(soup.select_one("h3.title")).lower()):
        raise ValueError("声明标题或发布日期与本次会议不符")
    paragraphs = [_text(p) for p in soup.select("#article p") if _text(p)]
    for paragraph in paragraphs:
        if not (_SUBJECT.search(paragraph) and "target range" in paragraph.lower()
                and "federal funds rate" in paragraph.lower()):
            continue
        normalized = paragraph.translate(str.maketrans({"¼": " 1/4", "½": " 1/2", "¾": " 3/4",
                                                        "‑": "-", "−": "-", "–": "-"}))
        match = _TARGET.search(normalized, normalized.lower().index("target range"))
        if match and (lower := _rate(match[1])) < (upper := _rate(match[2])):
            return {"status": "available", "target_lower": lower, "target_upper": upper,
                    "summary": f"美联储声明公布联邦基金利率目标区间为 {lower:g}% 至 {upper:g}%。",
                    "quote": re.split(r"(?<=[.!?])\s+(?=[A-Z])", paragraph, maxsplit=1)[0]}
    return {"status": "available", "summary": "本次官方声明已公布，尚未从委员会决议原文核实目标区间。",
            "quote": next((p for p in paragraphs if _SUBJECT.search(p)), None)}


def _projections(soup, day, *, horizon_year=None):
    title = _text(soup.select_one("h3"))
    if not title.startswith(_official_date(day)) or "FOMC Projections" not in title:
        raise ValueError("经济预测标题或发布日期与本次会议不符")
    table = soup.select_one('table[aria-labelledby~="xt1"]')
    year0 = horizon_year or day.year
    medians = {}
    if table:
        median = next((cell for cell in table.select("thead th")
                       if re.fullmatch(r"Median\s*\d*", _text(cell))), None)
        if median and median.get("id"):
            row_head = next((cell for cell in table.select("tbody th")
                             if _text(cell).casefold() == "federal funds rate"), None)
            if row_head:
                cells = row_head.parent.find_all("td", recursive=False)
                for column in table.select("thead th[headers]"):
                    year = _text(column)
                    if median["id"] not in column["headers"] or year not in {str(year0), str(year0 + 1)}:
                        continue
                    cell = next((v for v in cells if column.get("id") in v.get("headers", [])
                                 and median["id"] in v.get("headers", [])), None)
                    value = _text(cell)
                    if re.fullmatch(r"-?\d+(?:\.\d+)?", value):
                        medians[year] = float(value)
    if medians:
        entries = "、".join(f"{year} 年 {value:g}%" for year, value in medians.items())
        return {"status": "available", "medians": medians,
                "summary": f"与会者对年末适当联邦基金利率的预测中位数为{entries}。这是个人预测的中位数。",
                "quote": "Table 1 · Federal funds rate · Median (%) · " +
                         ", ".join(f"{year}: {value:g}" for year, value in medians.items())}
    return {"status": "available", "medians": {}, "summary": "本次经济预测材料已公布，尚未核实利率中位数。"}


def projection_revisions(soup, day: date) -> dict:
    """Read the previous round printed in the very same Table 1, using the Fed's column/row IDs."""
    table = soup.select_one('table[aria-labelledby~="xt1"]')
    if not table:
        return {}
    median = next((h.get("id") for h in table.select("thead th") if re.fullmatch(r"Median\s*\d*", _text(h))), None)
    columns = {h["id"]: _text(h) for h in table.select("thead th[id][headers]") if median in h["headers"]
               and _text(h) in {str(day.year), str(day.year + 1)}}
    indicators = {"Change in real GDP", "Unemployment rate", "PCE inflation", "Core PCE inflation", "Federal funds rate"}
    result, parents = {}, {}
    for header in table.select("tbody th[id]"):
        name = re.sub(r"\s+\d+$", "", _text(header))
        if name in indicators:
            parents[header["id"]] = indicator = name
            round_name = "current"
        elif name.endswith(" projection"):
            indicator = next((parents[p] for p in header.get("headers", []) if p in parents), None)
            if not indicator:
                continue
            round_name = name
        else:
            continue
        for cell in header.parent.select("td[headers]"):
            ids = cell["headers"]
            year = next((columns[c] for c in ids if c in columns), None)
            if (year and median in ids and header["id"] in ids and re.fullmatch(r"-?\d+(?:\.\d+)?", _text(cell))):
                result.setdefault(indicator, {}).setdefault(round_name, {})[year] = float(_text(cell))
    return result


def _transcript_link(soup, day, url):
    title = _text(soup.select_one("#article h3")).replace("–", "-")
    if not re.search(rf"\b{day:%B}\s+(?:\d{{1,2}}\s*-\s*)?{day.day},\s*{day.year}\s+FOMC Meeting\b", title):
        raise ValueError("记者会页面日期与本次会议不符")
    for anchor in soup.select("#article a[href]"):
        if not re.search(r"press conference transcript|opening (?:statement|remarks)", _text(anchor), re.I):
            continue
        target = urlsplit(urljoin(url, anchor["href"]))
        if (target.scheme == "https" and target.netloc == "www.federalreserve.gov"
                and day.strftime("%Y%m%d") in target.path and target.path.lower().endswith(".pdf")):
            return target.geturl()
    # Recent Fed pages populate the transcript anchor in the video player's
    # JavaScript. The same dated Fed PDF is independently checked below.
    if any("transcriptlinkurl" in (script.string or "") for script in soup.select("script")):
        return f"{_FED}/mediacenter/files/FOMCpresconf{day:%Y%m%d}.pdf"
    return None


def _transcript(content, day):
    with pymupdf.open(stream=content, filetype="pdf") as doc:
        first_page = " ".join(doc[0].get_text().split()) if len(doc) else ""
    if _official_date(day) not in first_page or "press conference" not in first_page.lower():
        raise ValueError("官方文字稿的日期或标题与本次会议不符")
    speaker = re.search(r"\bCHAIR(?:MAN|WOMAN)? [A-Z][A-Z.'’ -]{1,55}?[.:]\s+", first_page)
    if not speaker:
        raise ValueError("尚未核实主席本人发言")
    remarks = first_page[speaker.end():]
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z“])", remarks)
    quotes = [s for s in sentences if re.search(r"\binflation\b|labor market|policy (?:interest )?rate|monetary policy", s, re.I)
              and s.endswith((".", "?", "!"))]
    if not quotes:
        raise ValueError("尚未取得完整的政策发言原句")
    quote = next((s for s in quotes if re.search(r"remains? (?:somewhat )?elevated|decided to|labor market appear", s, re.I)), quotes[0])
    summary = "已取得主席记者会官方文字稿，可核对开场政策表述。"
    if re.search(r"\binflation remains (?:somewhat )?elevated\b", quote, re.I):
        summary = "主席在开场发言中表示，通胀仍处于偏高水平。"
    return {"status": "available", "summary": summary, "quote": quote}


def _read(client, url, day, root, suffix):
    response = client.get(url)
    observed = datetime.now(UTC).isoformat()
    if response.status_code in (404, 410):
        return {"status": "pending", "url": url, "checked_at": observed, "summary": "尚未取得本次官方材料。"}, None
    response.raise_for_status()
    content = response.content
    digest = hashlib.sha256(content).hexdigest()
    path = Path("raw/fomc_release") / day.isoformat() / f"{digest}.{suffix}"
    write_immutable_artifact_bundle([ImmutableArtifactItem(root / path, content, "binary")], storage_root=root)
    return {"url": url, "fetched_at": observed, "sha256": digest, "raw_ref": path.as_posix()}, content


def _calendar_for_baseline(client, meeting, cutoff, root):
    utc_day = cutoff.astimezone(UTC).date().isoformat()
    directory = root / "raw/news/fomc_calendar" / utc_day
    for path in sorted(directory.glob("meeting_calendar-*.json"), reverse=True):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["source_url"] == FOMC_CALENDAR_URL and datetime.fromisoformat(data["fetched_at"]) <= cutoff:
            return data["html"], {"url": FOMC_CALENDAR_URL, "fetched_at": data["fetched_at"],
                                  "raw_ref": path.relative_to(root).as_posix()}
    meta, content = _read(client, FOMC_CALENDAR_URL, meeting, root, "html")
    if content is None:
        raise ValueError("美联储会议日历尚不可用")
    return content.decode("utf-8-sig"), meta


def _prior_projections(client, meeting, cutoff, root):
    result = {"status": "unavailable", "url": FOMC_CALENDAR_URL,
              "summary": "尚未核实上一次已公布的官方利率预测。"}
    try:
        html, calendar_ref = _calendar_for_baseline(client, meeting, cutoff, root)
        calendar = parse_fomc_calendar_html(html, fetched_at=calendar_ref["fetched_at"])
        local_cutoff = cutoff.astimezone(ZoneInfo("America/New_York")).date()
        for event in reversed(calendar):
            row = event.raw_payload
            day = date.fromisoformat(row["end_date"])
            if not row["is_sep"] or day >= meeting or day > local_cutoff:
                continue
            url = f"{_FED}/monetarypolicy/fomcprojtabl{day:%Y%m%d}.htm"
            if url in {urljoin(FOMC_CALENDAR_URL, link) for link in row["links"]}:
                break
        else:
            return {**result, "calendar_source": calendar_ref}
        result.update(meeting_date=day.isoformat(), url=url, calendar_source=calendar_ref)
        directory = root / "raw/fomc_release" / day.isoformat()
        for receipt in sorted(directory.glob("sep-baseline-*.json"), reverse=True):
            meta = json.loads(receipt.read_text(encoding="utf-8"))
            if meta["url"] == url and datetime.fromisoformat(meta["fetched_at"]) <= cutoff:
                raw = root / meta["raw_ref"]
                if raw.is_file():
                    content = raw.read_bytes()
                    if hashlib.sha256(content).hexdigest() != meta["sha256"]:
                        raise ValueError("历史预测材料哈希不匹配")
                    break
        else:
            meta, content = _read(client, url, day, root, "html")
            if content is None:
                return {**result, "reason": "官方日历已列出材料，原文暂未取得"}
        soup = BeautifulSoup(content, "html.parser")
        values = _projections(soup, day, horizon_year=meeting.year)
        release = next((_text(p) for p in soup.select("p") if _text(p).startswith("For release at ")), "")
        timing = re.search(r"For release at (\d{1,2}):(\d{2})\s*([ap])\.m\.,?\s*(E[DS]T),?\s*" +
                           re.escape(_official_date(day)), release, re.I)
        if not timing:
            raise ValueError("尚未核实历史预测材料的官方发布时间")
        hour = int(timing[1]) % 12 + (12 if timing[3].lower() == "p" else 0)
        stamp = datetime(day.year, day.month, day.day, hour, int(timing[2]), tzinfo=ZoneInfo("America/New_York"))
        if stamp.tzname() != timing[4].upper() or stamp > cutoff:
            raise ValueError("历史预测的发布时间不在分析截止时点内")
        if not values.get("medians"):
            raise ValueError("历史利率预测未取得可比较的中位数")
        receipt = directory / f"sep-baseline-{meta['fetched_at'].replace(':', '')}.json"
        write_immutable_artifact_bundle([immutable_json_item(receipt, meta)], storage_root=root)
        return {**result, **meta, **values, "published_at": stamp.astimezone(UTC).isoformat()}
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        return {**result, "reason": str(exc)}


def collect_fomc_release(*, meeting_date: date, decision_at: datetime, press_at: datetime,
                         as_of: datetime, storage_root: Path) -> dict:
    """Poll public materials only after their corresponding scheduled time."""
    if any(t.utcoffset() is None for t in (as_of, decision_at, press_at)) or press_at < decision_at:
        raise ValueError("FOMC collection requires aware and ordered release times")
    key = meeting_date.strftime("%Y%m%d")
    materials = {
        "statement": (decision_at, f"{_FED}/newsevents/pressreleases/monetary{key}a.htm"),
        "projections": (decision_at, f"{_FED}/monetarypolicy/fomcprojtabl{key}.htm"),
        "press_conference": (press_at, f"{_FED}/monetarypolicy/fomcpresconf{key}.htm"),
    }
    result = {}
    with httpx.Client(timeout=12, headers={"User-Agent": "finance-agent/0.1"}) as client:
        for name, (scheduled, url) in materials.items():
            item = {"url": url, "scheduled_at": scheduled.isoformat(), "status": "scheduled", "summary": "尚未到官方发布时间。"}
            result[name] = item
            if as_of < scheduled:
                continue
            try:
                meta, content = _read(client, url, meeting_date, storage_root, "html")
                item.update(meta)
                if content is None:
                    continue
                soup = BeautifulSoup(content, "html.parser")
                if name == "statement":
                    item.update(_statement(soup, meeting_date))
                elif name == "projections":
                    item.update(_projections(soup, meeting_date))
                else:
                    link = _transcript_link(soup, meeting_date, url)
                    if not link:
                        item.update(status="pending", summary="记者会页面已上线，尚未见主席官方文字稿。")
                        continue
                    item = {"scheduled_at": scheduled.isoformat(), "landing_page": meta, "url": link}
                    result[name] = item
                    meta, content = _read(client, link, meeting_date, storage_root, "pdf")
                    item.update(meta)
                    if content is not None:
                        item.update(_transcript(content, meeting_date))
            except (httpx.HTTPError, ValueError, pymupdf.FileDataError) as exc:
                item.update(status="unavailable", summary="本次官方材料尚未核实。", reason=str(exc))
        result["prior_projections"] = _prior_projections(client, meeting_date, as_of, storage_root)
    return result
