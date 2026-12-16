"""Authenticate the paired CME bulletins and reconcile the unfiltered monthly OG chain."""

from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import fitz
import tessdata

from apps.collectors.cme.downloader import DEFAULT_SECTION_FILE, build_daily_bulletin_url, download_cme_pdf
from apps.parsers.cme.pdf_parser import (
    _detect_page_column_layout,
    _observed_fields,
    _parse_trade_date,
    parse_pg64_pdf,
)

BJT = ZoneInfo("Asia/Shanghai")
CHICAGO = ZoneInfo("America/Chicago")
SECTIONS = {"PG64": DEFAULT_SECTION_FILE, "PG62": "Section62_Metals_Futures_Products.pdf"}
RULE = "https://www.cmegroup.com/rulebook/COMEX/1a/115.pdf"
SPECS = "https://www.cmegroup.com/markets/metals/precious/gold/specs/options"
MONTH = r"[A-Z]{3}\d{2}"
FIELDS = ("open_interest", "oi_change", "regular_volume", "pnt_volume")


def required_day(cutoff: datetime) -> str:
    return (cutoff.astimezone(BJT).date() - timedelta(days=1)).isoformat()


def _ocr(page, box):
    pix = page.get_pixmap(dpi=350, clip=box)
    with fitz.open(stream=pix.pdfocr_tobytes(tessdata=tessdata.data_path()), filetype="pdf") as doc:
        return " ".join(doc[0].get_text().split()).upper()


def _inspect(doc, section, target):
    edition = None
    for n, page in enumerate(doc, 1):
        text = page.get_text()
        numbers = re.findall(r"BULLETIN\s*#\s*(\d+)", text)
        phases = re.findall(r"\b(PRELIMINARY|FINAL)\b", text)
        day = _parse_trade_date(text)
        if day != target:
            raise ValueError(f"{section} expected {target}, observed {day}")
        if (
            len(numbers) != 1
            or len(phases) != 1
            or section not in text.split()
            or {int(i) for i in re.findall(r"Side\s+(\d+)", text)} != {n}
        ):
            raise ValueError(f"{section} page {n} header identity incomplete")
        identity = numbers[0], phases[0]
        if edition and identity != edition:
            raise ValueError(f"{section} mixed editions at page {n}")
        edition = identity
    if not edition:
        raise ValueError(f"{section} empty bulletin")
    return edition


def _check_render(page, section, day, bulletin, stage):
    line = page.search_for("BULLETIN #")[0]
    header = _ocr(page, fitz.Rect(0, line.y0 - 2, page.rect.width, line.y1 + 2))
    phase = _ocr(page, page.search_for(stage)[0])
    expected_date = date.fromisoformat(day).strftime("%b %d, %Y").upper().replace(" 0", " ")
    if (
        section not in header
        or expected_date not in header.replace(" 0", " ")
        or not re.search(rf"#\s*{bulletin}(?!\d)", header)
        or re.findall(r"\b(?:PRELIMINARY|FINAL)\b", phase) != [stage]
    ):
        raise ValueError(f"{section} page {page.number + 1} rendered header conflict: {header} / {phase}")


def _calendar(page, target):
    words = page.get_text("words")

    def line_at(anchor):
        return [w for w in words if abs(w[1] - anchor[1]) < 2]

    headers = [w for w in words if w[4] == "EXPIRATION:"]
    if len(headers) != 1:
        raise ValueError("PG64 ambiguous expiration calendar")
    columns = [w for w in line_at(headers[0]) if re.fullmatch(MONTH, w[4])]
    calendar = {}
    for side in ("CALL", "PUT"):
        lines = [line_at(w) for w in words if w[4] == "OG"]
        side_rows = [line for line in lines if side in {w[4] for w in line}]
        if len(side_rows) != 1:
            raise ValueError(f"PG64 OG {side} calendar row missing or duplicated")
        entries = {}
        for w in side_rows[0]:
            if not re.fullmatch(r"\d\d/\d\d", w[4]):
                continue
            matches = [c for c in columns if abs(c[0] + c[2] - w[0] - w[2]) < 12]
            if len(matches) != 1:
                raise ValueError("PG64 ambiguous expiration column")
            code = matches[0][4]
            cm = datetime.strptime(code, "%b%y")
            m, d = map(int, w[4].split("/"))
            expiry = date(cm.year - int(m > cm.month), m, d)
            if expiry > date.fromisoformat(target):
                entries[code] = datetime.combine(expiry, time(12, 30), CHICAGO)
        if side == "PUT" and calendar != entries:
            raise ValueError("PG64 OG CALL/PUT last-trade dates conflict")
        calendar = entries
    selected = sorted(calendar, key=calendar.get)[:2]
    if len(selected) != 2:
        raise ValueError("PG64 requires two unexpired standard OG months")
    return {m: calendar[m] for m in selected}


def _gc_contracts(doc, calendar):
    # Rule 115101: serial months exercise into the next even GC month.
    mapping = {}
    for code in calendar:
        month = datetime.strptime(code, "%b%y")
        mapping[code] = month.replace(month=month.month + month.month % 2).strftime("%b%y").upper()
    found = gc_month_settlements(doc, set(mapping.values()))
    return {
        m: dict(
            expiry=dt.isoformat(),
            underlying="GC " + mapping[m],
            multiplier_oz=100,
            exercise="American",
            **found[mapping[m]],
        )
        for m, dt in calendar.items()
    }


def gc_month_settlements(doc, months: set[str]):
    """Read specific GC delivery months from a dated PG62, independently of option expiries."""
    found = {}
    active = False
    for n, page in enumerate(doc, 1):
        for raw in page.get_text(sort=True).splitlines():
            line = raw.strip()
            if re.match(r"^[A-Z0-9]+ FUT\b", line):
                active = bool(re.match(r"^GC FUT\s+COMEX GOLD FUTURES\b", line))
            if line.startswith("TOTAL"):
                active = False
            if not active or not line or line.split(maxsplit=1)[0] not in months:
                continue
            match = re.fullmatch(
                r"(\w+)\s+.*?\s+(\d+\.\d+)\s*([+-]\s*[\d.]+|UNCH)\s+"
                r"([\d,]+|----)\s+([\d,]+|----)\s+([\d,]+)\s*([+-]\s*[\d,]+|UNCH)",
                line,
            )
            if not match or match[1] in found:
                raise ValueError(f"PG62 ambiguous GC quote on page {n}: {line}")

            def value(token):
                return int(token.replace(",", "").replace(" ", "")) if token not in {"----", "UNCH"} else 0

            found[match[1]] = dict(
                F=float(match[2]),
                price_change=match[3],
                volume=value(match[4]),
                pnt=value(match[5]),
                oi=value(match[6]),
                doi=value(match[7]),
                page=n,
                raw_line=line,
            )
    if set(found) != months:
        raise ValueError(f"PG62 GC settlement missing for {months - found.keys()}")
    return found


def _chain(path, doc, months, *, holdings_only=False, allow_unprinted_pnt=False):
    parsed = parse_pg64_pdf(path, expiries=set(months), strike_band=None)
    e = parsed.parse_evidence
    control_fields = ("open_interest", "oi_change") if holdings_only else FIELDS
    if e["skip_reason"] or any(c["presence"] != "present" for c in e["coverage"]):
        raise ValueError(f"PG64 incomplete OG chain: {e['skip_reason'] or 'missing detail field'}")
    pages = {}

    def original(cell):
        n = cell["source_page"]
        if n not in pages:
            words = doc[n - 1].get_text("words")
            pages[n] = words, _detect_page_column_layout(words)
        words, layout = pages[n]
        y = float(cell["row_locator"].removeprefix("y:"))
        tokens = sorted((w[0], w[2], w[4]) for w in words if abs(w[1] - y) <= 3)
        return tokens, layout

    details = {(r.expiry, r.option_type, r.strike): r.to_dict() for r in parsed.detail_rows}
    if len(details) != len(parsed.detail_rows) or len(details) != e["expected_rows"]:
        raise ValueError("PG64 duplicate or missing OG detail legs")
    for cell in e["coverage"]:
        if cell["field_code"] == "open_interest":
            row = details[cell["expiry"], cell["side"], cell["strike"]]
            tokens, _ = original(cell)
            row.update(
                source_page=cell["source_page"],
                raw_line=" ".join(t[2] for t in tokens),
                regular_volume=row["globex_volume"] + row["outcry_volume"],
            )
    totals = {}
    for cell in e["totals"]:
        if cell["field_code"] != "open_interest":
            continue
        key = cell["expiry"], cell["side"]
        tokens, layout = original(cell)
        # Read original tokens again. The serving parser may fill empty TOTAL
        # cells for compatibility; formal reconciliation needs printed controls.
        raw = " ".join(t[2] for t in tokens)
        if (
            key in totals
            or not raw.startswith("TOTAL ")
            or any(re.fullmatch(r"-+", t[2]) for t in tokens if len(t[2]) > 1)
        ):
            raise ValueError(f"PG64 ambiguous official TOTAL {key}: {raw}")
        fields = _observed_fields(tokens, layout=layout)
        volume = [fields[f][0] for f in ("outcry_volume", "globex_volume") if fields[f][1] == "present"]
        if any(fields[f][1] not in {"present", "missing"} for f in ("outcry_volume", "globex_volume")):
            raise ValueError(f"PG64 ambiguous regular volume {key}: {raw}")
        totals[key] = {f: fields[f][0] for f in ("open_interest", "oi_change", "pnt_volume")}
        totals[key].update(
            regular_volume=sum(volume) if volume else None,
            pnt_presence=fields["pnt_volume"][1],
            source_page=cell["source_page"],
            row_locator=cell["row_locator"],
            raw_line=raw,
        )
    checks = []
    for month in months:
        for side in ("CALL", "PUT"):
            total = totals.get((month, side), {})
            group = [r for (m, s, _), r in details.items() if (m, s) == (month, side)]
            for field in control_fields:
                actual = sum(r[field] for r in group)
                expected = total.get(field)
                unprinted = (allow_unprinted_pnt and field == "pnt_volume" and expected is None
                             and total.get("pnt_presence") == "missing" and actual == 0)
                if not group or (actual != expected and not unprinted):
                    raise ValueError(f"PG64 {month} {side} {field}: detail={actual}, TOTAL={expected}")
                checks.append(
                    dict(
                        expiry=month,
                        side=side,
                        field=field,
                        actual=actual,
                        expected=expected,
                        diff=None if unprinted else 0,
                        **({"status": "not_printed"} if unprinted else {}),
                        rows=len(group),
                        source_page=total["source_page"],
                        row_locator=total["row_locator"],
                        raw_line=total["raw_line"],
                    )
                )
    return list(details.values()), checks


def _verify_rendered_values(og, gc, checks, contracts):
    # TOTAL labels and their right-aligned numbers use different baselines.
    for check in checks:
        if check["field"] != "open_interest":
            continue
        page = og[check["source_page"] - 1]
        y = float(check["row_locator"].removeprefix("y:"))
        words = [w for w in page.get_text("words") if abs(w[1] - y) <= 3 and w[4] != "TOTAL"]
        box = fitz.Rect(
            min(w[0] for w in words) - 2,
            min(w[1] for w in words) - 1.6,
            max(w[2] for w in words),  # Exclude the adjacent vertical rule from the last digit.
            max(w[3] for w in words) + 1.6,
        )
        rendered = _ocr(page, box)

        def normalize(value):
            return re.sub(r"[\s,|]", "", value)

        expected = normalize(check["raw_line"].removeprefix("TOTAL"))
        if normalize(rendered) != expected:
            # Right-aligned totals in different editions meet the vertical rule at
            # different offsets. The second crop must still reproduce every glyph.
            rendered = _ocr(page, box + (0, 0, 2, 0))
        if normalize(rendered) != expected:
            raise ValueError(f"PG64 rendered TOTAL differs at page {page.number + 1}: {rendered}")

    for contract in contracts.values():
        page = gc[contract["page"] - 1]
        # Match the settlement at its printed position before the daily change,
        # which distinguishes it from open/high/low at the same price.
        month = contract["underlying"].split()[-1]
        words = page.get_text("words")
        rows = [[w for w in words if abs(w[1] - m[1]) <= 2] for m in words if m[4] == month]
        matched = []
        for row in rows:
            ordered = sorted(row, key=lambda w: w[0])
            for i, w in enumerate(ordered[:-1]):
                if w[4].replace(",", "") == f"{contract['F']:.2f}" and ordered[i + 1][4] in {"+", "-", "UNCH"}:
                    matched.append(w)
        if (
            len(matched) != 1
            or _ocr(page, fitz.Rect(matched[0][:4]) + (-1, -1, 1, 1)).strip() != f"{contract['F']:.2f}"
        ):
            raise ValueError(f"PG62 rendered GC settlement conflict for {month}")


def inspect_pair(paths: dict[str, Path], *, day: str, holdings_only=False, allow_unprinted_pnt=False):
    with fitz.open(paths["PG64"]) as og, fitz.open(paths["PG62"]) as gc:
        edition = _inspect(og, "PG64", day)
        if _inspect(gc, "PG62", day) != edition:
            raise ValueError("PG62 and PG64 editions differ")
        contracts = _gc_contracts(gc, _calendar(og[0], day))
        rows, checks = _chain(paths["PG64"], og, contracts, holdings_only=holdings_only,
                              allow_unprinted_pnt=allow_unprinted_pnt)
        _verify_rendered_values(og, gc, checks, contracts)
        sources = {}
        for section, doc, pages in [
            ("PG64", og, {r["source_page"] for r in rows + checks}),
            ("PG62", gc, {c["page"] for c in contracts.values()}),
        ]:
            raw = paths[section].read_bytes()
            if not raw.startswith(b"%PDF-"):
                raise ValueError(f"{section} invalid PDF magic")
            pages.update((1, len(doc)))
            for n in sorted(pages):
                _check_render(doc[n - 1], section, day, *edition)
            sources[section] = dict(
                sha256=hashlib.sha256(raw).hexdigest(),
                bytes=len(raw),
                pages=len(doc),
                rendered_pages=sorted(pages),
                url=build_daily_bulletin_url(SECTIONS[section]),
            )
    return dict(
        trade_date=day,
        bulletin=edition[0],
        stage=edition[1],
        sources=sources,
        contracts=contracts,
        validation=checks,
        rule=RULE,
        specifications=SPECS,
    ), rows


def collect_pair(snapshot, cutoff: datetime, root: Path):
    day = required_day(cutoff)
    if snapshot["trade_date"] != day:
        raise ValueError(f"strict Beijing D-1 expected {day}, snapshot {snapshot['trade_date']}")
    current = {ref.get("raw_sha256") for ref in snapshot["data_source"]["source_refs"] if ref.get("role") == "current"}
    if len(current) != 1 or None in current:
        raise ValueError("warehouse bulletin lacks one current PG64 raw SHA-256")
    paths, receipts = {}, {}
    for section, name in SECTIONS.items():
        receipt = download_cme_pdf(section_file=name, storage_root=root, max_attempts=2)
        if receipt.report_date != day or receipt.date_source != "pdf":
            raise ValueError(
                f"{section} expected {day}, official download returned {receipt.report_date} ({receipt.date_source})"
            )
        if section == "PG64" and receipt.sha256 not in current:
            raise ValueError("warehouse PG64 differs from the latest official download")
        receipts[section] = receipt
        paths[section] = root / receipt.raw_path
    audit, rows = inspect_pair(paths, day=day)
    for section, receipt in receipts.items():
        audit["sources"][section]["download_bjt"] = (
            datetime.fromisoformat(receipt.retrieved_at).astimezone(BJT).isoformat()
        )
    return audit, rows, paths
