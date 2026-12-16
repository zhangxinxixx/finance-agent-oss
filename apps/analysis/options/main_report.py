"""Build the reviewed evidence packet and the immutable local audit attachments."""

import csv
import hashlib
import io
import json
from datetime import datetime
from pathlib import Path
import re
from typing import Any, Mapping
from zipfile import ZipFile, ZIP_DEFLATED

from openpyxl import Workbook

from apps.analysis.evidence_bundle import export_packet_evidence_bundle
from apps.analysis.options.report_bundle import verified_local_bundle
from apps.runtime.immutable_artifact import ImmutableArtifactItem, immutable_json_item

PROMPT = Path(__file__).resolve().parents[1] / "prompts" / "cme_options_main.md"


def build_cme_packet_bundle(packet: Mapping[str, Any]) -> dict[str, Any]:
    """Build a topic-scoped CLI session evidence bundle spec for CME main reports."""
    sections: dict[str, tuple[str, Any]] = {
        "00_audit_and_contracts.json": (
            "CME 原件审计、标的合约期货结算、16项对账、模型参数与口径约束",
            {
                key: packet.get(key)
                for key in (
                    "trade_date",
                    "bulletin",
                    "stage",
                    "contracts",
                    "sources",
                    "validation",
                    "params",
                    "roll_note",
                    "spot_basis",
                    "ohlc_confirmation",
                )
                if key in packet
            },
        ),
        "01_summary_and_skew.json": (
            "汇总结构、Greeks/GEX 模型概况与波动率 Skew",
            {
                key: packet.get(key)
                for key in ("summary", "skew", "gamma_zero", "used_real_gex", "expiry_selection")
                if key in packet
            },
        ),
        "02_walls_and_active_flow.json": (
            "分层关键墙位、活跃流量变动腿与竞合结构数据",
            {
                key: packet.get(key)
                for key in ("walls", "active_flow", "inventory_by_side")
                if key in packet
            },
        ),
        "03_historical_and_events.json": (
            "前序同口径全链比较基线与官方事件日历",
            {
                key: packet.get(key)
                for key in ("historical_comparison", "official_events", "edition_context", "research_cutoff")
                if key in packet
            },
        ),
    }
    return {
        "packet": dict(packet),
        "title": "CME 黄金期权主分析证据包",
        "bundle_kind": "cme_options_main",
        "sections": {k: v for k, v in sections.items() if any(val is not None for val in v[1].values())},
    }


def export_cme_evidence_bundle(
    packet: Mapping[str, Any],
    *,
    bundle_dir: Path,
    readonly: bool = True,
) -> dict[str, Any]:
    """Export a read-only, SHA-256 verified CME evidence directory."""
    spec = build_cme_packet_bundle(packet)
    return export_packet_evidence_bundle(
        spec["packet"],
        bundle_dir=bundle_dir,
        title=spec["title"],
        sections=spec["sections"],
        bundle_kind=spec["bundle_kind"],
        readonly=readonly,
    )


def build_prompt(packet):
    prompt = PROMPT.read_text(encoding="utf-8")
    if packet.get("edition_context"):
        prompt += ("\n近价表分月、逐腿列持仓、增减和常规成交。结算上下100美元和上下10%是两个窗口。"
                   "近价表是抽样。全链排名、最近一档和跨月抵消须查 inventory_by_side 的逐档数据，"
                   "把距离最近和增量最显著分开。正文用中文，不显示字段名。")
    if (packet.get("control_review") or {}).get("not_printed"):
        prompt += "\n原印空白保持缺失。没有完整核验的月份只写持仓分布，不给墙分或认定动态墙。"
    if packet.get("editorial_review"):
        prompt += ("\n重编沿用原研究截止，另标重编时间。逐项核对旧稿，保留正确的论证、反证和明细，"
                   "改正不准确的说法，尤其核实相邻执行价、各期限的净增减和价格实际到达的先后顺序。")
    return prompt + "\n" + json.dumps(packet, ensure_ascii=False, allow_nan=False)


def _has_contract_month(positions, pricing, code, contracts):
    delivery = datetime.strptime(code, "%b%y")
    month = rf"0?{delivery.month}\s*月"
    if code.lower() in positions.lower() or re.search(rf"{delivery.year}\s*年\s*{month}", positions):
        return True

    # Short month labels need both legs and an unambiguous, dated expiry in the pricing table.
    expiry = contracts[code].get("expiry")
    if not expiry or sum(key[:3] == code[:3] for key in contracts) != 1:
        return False
    if re.search(rf"\d{{4}}\s*年\s*{month}", positions):
        return False
    sides = re.findall(rf"^\|\s*{month}\s*\|\s*(看涨|看跌)\s*\|", positions, re.M)
    dates = re.findall(rf"^\|\s*(\d{{4}})\s*年\s*{month}\s*\|\s*(\d{{4}}-\d{{2}}-\d{{2}})\b", pricing, re.M)
    return set(sides) == {"看涨", "看跌"} and dates == [
        (str(delivery.year), datetime.fromisoformat(expiry).date().isoformat())
    ]


def validate_chapters(markdown, audit):
    expected = re.findall(r"^## (.+)$", PROMPT.read_text(encoding="utf-8"), re.M)
    parts = re.split(r"^## (.+)$", markdown, flags=re.M)
    if parts[1::2] != expected or any(not body.strip() for body in parts[2::2]):
        raise ValueError("CME main report requires eight ordered, nonempty chapters")

    bodies = parts[2::2]

    def require(body, tokens, section):
        if any(token.lower() not in body.lower() for token in tokens):
            raise ValueError(f"CME main report missing required evidence in {section}")

    quoted_prices = {
        float(n) for n in re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?![\d.])", markdown.replace(",", ""), flags=re.ASCII)
    }
    if any(contract["F"] not in quoted_prices for contract in audit["contracts"].values()):
        raise ValueError("CME main report omits official GC settlement")
    if any(not _has_contract_month(bodies[1], bodies[2], code, audit["contracts"]) for code in audit["contracts"]):
        raise ValueError(f"CME main report missing required evidence in {expected[1]}")
    volatility = bodies[2].replace("隐含波动率", "IV").replace("隐波", "IV")
    require(volatility, ("IV", "25", "10"), expected[2])
    exposure = (bodies[3].replace("净伽马名义暴露", "净暴露")
                .replace("看涨为正", "看涨取正").replace("看跌为负", "看跌取负"))
    if "GEX" not in exposure.upper() and "净伽马敞口" not in exposure:
        require(exposure, ("净暴露", "1%", "看涨取正", "看跌取负"), expected[3])
    levels = bodies[5].replace("支持", "支撑").replace("压力", "阻力")
    if (audit.get("control_review") or {}).get("not_printed"):
        levels = re.sub(r"下方(?:三层|前三)", "支撑", levels)
        levels = re.sub(r"上方(?:三层|前三)", "阻力", levels)
    require(levels, ("支撑", "阻力"), expected[5])
    scenarios = bodies[6].replace("整理", "区间").replace("上破", "向上").replace("下破", "向下")
    require(scenarios, ("区间", "向上", "向下", "失效"), expected[6])
    stage = str((audit or {}).get("stage") or "").strip().upper()
    passport_lower = bodies[7].lower()
    if stage == "PRELIMINARY" and "final" in passport_lower and "prelim" not in passport_lower and "初版" not in bodies[7]:
        raise ValueError("CME main report mislabels PRELIMINARY bulletin as FINAL")
    if stage == "FINAL" and "prelim" in passport_lower and "final" not in passport_lower and "终版" not in bodies[7]:
        raise ValueError("CME main report mislabels FINAL bulletin as PRELIMINARY")


def inventory_by_side(contracts, rows):
    """Rank each side of the full PG64 chain separately from the nearby strike sample."""
    result = []
    for expiry, contract in contracts.items():
        for side in ("CALL", "PUT"):
            group = [r for r in rows if r["expiry"] == expiry and r["option_type"] == side]
            if not group:
                continue
            ranked = sorted((r for r in group if r["open_interest"] > 0),
                            key=lambda r: (-r["open_interest"], r["strike"]))
            near = [r for r in group if abs(r["strike"] - contract["F"]) <= 100]
            fields = ("strike", "open_interest", "oi_change", "regular_volume", "pnt_volume", "block_volume", "gex")
            columns = fields[:-1]
            result.append({
                "expiry": expiry, "side": side,
                "columns": list(columns),
                "strikes": [[r.get(k) for k in columns] for r in sorted(group, key=lambda r: r["strike"])],
                "near_100_oi_change": sum(r["oi_change"] for r in near),
                "outside_100_oi_change": sum(r["oi_change"] for r in group if abs(r["strike"] - contract["F"]) > 100),
                "below": [{k: r.get(k) for k in fields} for r in ranked if r["strike"] < contract["F"]][:3],
                "above": [{k: r.get(k) for k in fields} for r in ranked if r["strike"] > contract["F"]][:3],
            })
    return result


def research_packet(audit, model):
    top_walls = []
    for month, contract in audit["contracts"].items():
        for above in (False, True):
            candidates = [
                w
                for w in model["walls"]
                if w["expiry"] == month and (w["strike"] > contract["F"] if above else w["strike"] < contract["F"])
            ]
            top_walls.extend(candidates[:4])
    flow = []
    for month in audit["contracts"]:
        for side in ("CALL", "PUT"):
            group = [r for r in model["active_flow"] if r["expiry"] == month and r["option_type"] == side]
            for main in (True, False):
                for positive in (True, False):
                    flow.extend(
                        [
                            r
                            for r in group
                            if r["main"] == main and (r["oi_change"] > 0 if positive else r["oi_change"] < 0)
                        ][:2]
                    )
    return {
        **audit,
        **{k: v for k, v in model.items() if k not in ("active_flow", "walls", "gamma_curve")},
        "walls": top_walls,
        "active_flow": flow,
        "historical_comparison": None,
        "official_events": None,
        "spot_basis": None,
        "ohlc_confirmation": None,
    }


def edition_tag(audit, generated_at):
    stage = {"PRELIMINARY": "PRELIM", "FINAL": "FINAL"}[audit["stage"]]
    return f"{audit['trade_date']}_{stage}_{generated_at:%H%M}_BJT"


def attachments(directory, audit, model, rows, paths, tag):

    def binary(name, data):
        return ImmutableArtifactItem(directory / name, data, "binary")

    result = [binary(f"{s}_{tag}.pdf", p.read_bytes()) for s, p in paths.items()]
    columns = list(dict.fromkeys(k for row in rows for k in row))
    csv_buffer = io.StringIO(newline="")
    writer = csv.DictWriter(csv_buffer, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)
    result.append(binary(f"OG_{tag}.csv", csv_buffer.getvalue().encode("utf-8")))
    book = Workbook(write_only=True)
    for name, records in {
        "Details": rows,
        "Validation": audit["validation"],
        "Summary": model["summary"],
        "Walls": model["walls"],
        "ActiveFlow": model["active_flow"],
        "GammaCurve": model["gamma_curve"],
        "Model_Audit": [dict(month=m, **p, **model["skew"][m]) for m, p in model["params"].items()],
    }.items():
        sheet = book.create_sheet(name)
        headers = list(dict.fromkeys(k for row in records for k in row))
        sheet.append(headers)
        for record in records:
            sheet.append([record.get(k) for k in headers])
    buffer = io.BytesIO()
    book.save(buffer)
    result.append(binary(f"OG_{tag}.xlsx", buffer.getvalue()))
    code = io.BytesIO()
    root = Path(__file__).resolve().parents[3]
    with ZipFile(code, "w", compression=ZIP_DEFLATED) as bundle:
        for rel in (
            "apps/analysis/options/bulletin_evidence.py",
            "apps/analysis/options/bulletin_model.py",
            "apps/parsers/cme/pdf_parser.py",
            "apps/features/options/black76.py",
        ):
            bundle.write(root / rel, rel)
    result.append(binary(f"recalculation_{tag}.zip", code.getvalue()))
    result.append(
        immutable_json_item(
            directory / f"validation_{tag}.json",
            {**audit, "sha256": {x.path.name: hashlib.sha256(x.content).hexdigest() for x in result}},
        )
    )
    return result


def comparison_and_events(db, audit, details, cutoff, root):
    from datetime import date, datetime
    from sqlalchemy import inspect, select
    from database.models.calendar_results import CalendarPublicationEvent
    from database.models.report import ReportItem
    from database.queries.calendar_results import get_latest_calendar_read_model
    from apps.analysis.options.bulletin_evidence import BJT

    day = date.fromisoformat(audit["trade_date"])
    previous = db.scalar(
        select(ReportItem)
        .where(
            ReportItem.family == "cme_options_research_markdown",
            ReportItem.trade_date <= day,
            ReportItem.lifecycle_status == "generated",
            ReportItem.created_at <= cutoff,
            ReportItem.report_metadata["historical_replay"].as_boolean().is_not(True),
            ReportItem.report_metadata["cme_main_qualification"].as_string() == "cme_main_analysis.v1",
        )
        .order_by(ReportItem.trade_date.desc(), ReportItem.created_at.desc())
        .limit(1)
    )
    comparison = {"status": "unavailable", "reason": "no prior local qualified full chain"}
    if previous and verified_local_bundle(previous.report_metadata, previous.artifacts, root):
        files = [Path(a.file_path) for a in previous.artifacts]
        baseline = json.loads(next(p for p in files if p.name == "options_analysis.json").read_bytes())[
            "cme_main_analysis"
        ]
        with next(p for p in files if p.suffix == ".csv").open(encoding="utf-8", newline="") as stream:
            prior = list(csv.DictReader(stream))

        def key(row):
            return row["expiry"], row["option_type"], int(row["strike"])

        old, new = {key(r): r for r in prior}, {key(r): r for r in details}
        comparison.update(
            report_id=previous.report_id, prior_date=previous.trade_date.isoformat(), prior_stage=baseline["stage"]
        )
        same_contracts = {m: (c["expiry"], c["underlying"]) for m, c in audit["contracts"].items()} == {
            m: (c["expiry"], c["underlying"]) for m, c in baseline["contracts"].items()
        }
        if same_contracts and old.keys() == new.keys():
            changes = [
                {
                    "month": m,
                    "side": s,
                    "strike": k,
                    "cross_snapshot_oi_diff": new[m, s, k]["open_interest"] - int(old[m, s, k]["open_interest"]),
                    "current_published_doi": new[m, s, k]["oi_change"],
                }
                for m, s, k in new
            ]
            comparison.update(
                status="comparable",
                reason="matched contract, strike keys, model version",
                change_type="edition_revision" if previous.trade_date == day else "cross_day",
                largest_changes=sorted(changes, key=lambda r: abs(r["cross_snapshot_oi_diff"]), reverse=True)[:12],
                prior_contracts=baseline["contracts"],
                prior_params=baseline["params"],
                prior_skew=baseline["skew"],
            )
        else:
            comparison["reason"] = "contract or full-chain strike universe differs"

    calendar = {"status": "unavailable", "reason": "calendar store unavailable"}
    if inspect(db.get_bind()).has_table(CalendarPublicationEvent.__tablename__):
        calendar = get_latest_calendar_read_model(db, business_date=cutoff.astimezone(BJT).date(), now=cutoff)
        stamps = [calendar.get(k) for k in ("requested_at", "as_of")]
        if any(t and datetime.fromisoformat(t) > cutoff for t in stamps):
            calendar = {"status": "unavailable", "reason": "calendar publication after analysis cutoff"}
    return comparison, calendar
