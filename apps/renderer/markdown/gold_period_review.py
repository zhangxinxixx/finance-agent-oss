"""Build the complete reading copy from the reviewed analysis and frozen source receipts."""

import json
import re
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from apps.analysis.options.llm_conclusion import parse_llm_response
from apps.llm.audit import canonical_sha256

BJT = ZoneInfo("Asia/Shanghai")
PROMPT = Path(__file__).resolve().parents[2] / "analysis/prompts/gold_period_review.md"
WEEKLY_PROMPT = PROMPT.with_name("gold_weekly_review.md")
TITLES = {"daily": "黄金收盘复盘", "weekly": "黄金宏观周报"}


def prompt_for(packet):
    # Already-audited v1 drafts must still render with their original request hash.
    return (
        WEEKLY_PROMPT if packet.get("schema") == "gold_period_review.v2" and packet["cadence"] == "weekly" else PROMPT
    )


SERIES_LABELS = {
    "DGS2": "2 年期美债",
    "DGS10": "10 年期美债",
    "DGS30": "30 年期美债",
    "DFII5": "5 年实际利率",
    "DFII10": "10 年实际利率",
    "DFII30": "30 年实际利率",
    "T10YIE": "10 年通胀补偿",
    "BAMLH0A0HYM2": "高收益债利差",
    "VIXCLS": "VIX",
    "DXY": "CNBC 美元指数",
    "DTWEXBGS": "美联储广义美元指数",
    "GDP_NOW": "亚特兰大联储 GDPNow",
    "ICSA": "初请失业金",
    "CPIAUCSL": "CPI",
    "CPILFESL": "核心 CPI",
    "CPIENGSL": "能源价格",
    "CUSR0000SAH1": "住房价格",
    "CUSR0000SASLE": "非能源服务价格",
    "PCEPI": "PCE 价格指数",
    "PCEPILFE": "核心 PCE 价格指数",
    "PPIFIS": "最终需求 PPI",
    "JTSJOL": "职位空缺",
    "DCOILWTICO": "WTI 现货",
    "DCOILBRENTEU": "布伦特现货",
    "CES0000000001": "非农就业总人数",
    "CES0500000003": "平均时薪",
    "LNS11300000": "劳动参与率",
    "LNS14000000": "失业率",
    "ISM_MANUFACTURING": "ISM 制造业",
    "ISM_SERVICES": "ISM 服务业",
    "ISM_SERVICES_PRICES": "ISM 服务业价格",
    "WALCL": "美联储总资产",
    "WTREGEN": "TGA 周均余额",
    "WRESBAL": "银行准备金周均余额",
    "RRPONTSYD": "隔夜逆回购",
    "GLD_gold_holdings_tonnes": "GLD 持金量",
    "COT_GOLD_combined_mm_long": "CFTC 管理基金多头",
    "COT_GOLD_combined_mm_short": "空头",
    "COT_GOLD_combined_mm_net": "净多头（期货与期权合并）",
    "COT_GOLD_combined_open_interest": "合并总持仓",
    "COT_GOLD_mm_long": "CFTC 仅期货管理基金多头",
    "COT_GOLD_mm_short": "仅期货管理基金空头",
    "COT_GOLD_mm_net": "仅期货管理基金净多头",
    "COT_GOLD_open_interest": "仅期货总持仓",
    "COT_GOLD_other_long": "其他报告交易者多头",
    "COT_GOLD_other_short": "其他报告交易者空头",
    "GLD_shares_outstanding": "GLD 流通份额",
    "IAU": "IAU 持金量",
    "SAFE_GOLD": "中国官方黄金储备",
    "SPX": "标普 500",
    "DGS3MO": "3 个月期美债",
    "DGS5": "5 年期美债",
    "T5YIE": "5 年通胀补偿",
    "T5YIFR": "5 年后 5 年远期通胀预期",
    "CPIAUCNS": "CPI 未季调",
    "CPILFENS": "核心 CPI 未季调",
    "CPIUFDSL": "食品价格",
    "CUSR0000SACL1E": "核心商品",
    "CUSR0000SEHA": "主要居所租金",
    "CUSR0000SEHC": "业主等价租金",
}


def source_refs(packet):
    day = packet["trade_date"]
    refs = []
    prior = packet.get("previous_week")
    if prior and prior["status"] == "verified":
        refs.append(
            dict(
                source_key="previous_week",
                source_name="上期黄金宏观周报",
                ref=prior["report_id"],
                data_date=prior["trade_date"],
                captured_at=prior["actual_cutoff"],
                retrieved_at=prior["available_at"],
                sha256=prior["artifact_sha256"]["analysis.md"],
            )
        )
    for ticker, receipt in packet.get("hourly", {}).get("receipts", {}).items():
        refs.append(
            dict(
                source_key=ticker,
                source_name=f"TradingView {ticker} 小时线",
                symbol=ticker,
                **{k: receipt[k] for k in ("sha256", "url", "retrieved_at", "captured_at")},
            )
        )
    for frame, bars in packet["candles"].items():
        if bars:
            refs.append(
                dict(
                    source_key=f"twelvedata_xauusd_{frame}",
                    source_name=f"Twelve Data 现货黄金 {frame}",
                    data_date=day,
                    symbol="XAUUSD",
                    captured_at=bars[-1]["close_at"],
                    retrieved_at=bars[-1]["retrieved_at"],
                    sha256=canonical_sha256(bars),
                )
            )
    if packet.get("morning"):
        m = packet["morning"]
        refs.append(
            dict(
                source_key="macro",
                source_name="当日宏观早报",
                data_date=day,
                ref=m["report_id"],
                sha256=m["sha256"],
                captured_at=m["analysis_cutoff"],
                retrieved_at=m["registered_at"],
            )
        )
    for r in packet.get("decisions", []):
        refs.append(
            dict(
                source_key=r["batch_id"],
                source_name="盘中方向记录",
                data_date=day,
                captured_at=r["as_of"],
                retrieved_at=r["registered_at"],
                sha256=r["input_sha256"],
            )
        )
    for symbol, series in packet["observations"].items():
        latest = series["history"][0]
        refs.append(
            dict(
                source_key=symbol,
                source_name=_series_name(symbol, series),
                symbol=symbol,
                data_date=latest["date"],
                url=latest["url"],
                retrieved_at=latest["retrieved_at"],
                sha256=canonical_sha256(series),
            )
        )
    if fed := packet["fedwatch"]:
        refs.append(
            dict(
                source_key="fedwatch",
                source_name="CME FedWatch",
                captured_at=fed["as_of"],
                retrieved_at=fed["collected_at"],
                sha256=fed["content_hash"],
                url=fed["source_url"],
            )
        )
    if options := packet["options"]:
        for name, v in options["sources"].items():
            refs.append(
                dict(
                    source_key=name,
                    source_name=f"CME {name} 第 {options['bulletin']} 号",
                    data_date=options["trade_date"],
                    sha256=v["sha256"],
                    url=v["url"],
                    retrieved_at=v["acquired_at"],
                )
            )
    for r in packet["sources"]:
        refs.append(
            dict(
                source_key=f"news:{r['warehouse_fact_id']}"
                if "warehouse_fact_id" in r
                else (f"{r['label']}:{canonical_sha256(r)}" if r.get("sha256") else r["label"]),
                source_name=r["label"],
                observation_date=r["period"],
                captured_at=r["published_bjt"],
                retrieved_at=r["retrieved_at"],
                sha256=canonical_sha256(r),
                url=r["url"],
                **({"raw_sha256": r["sha256"]} if r.get("sha256") else {}),
            )
        )
    for r in packet["calendar"]:
        refs.append(
            dict(
                source_key=r["title"] + r["at"],
                source_name=r["title"],
                data_date=r["at"][:10],
                sha256=canonical_sha256(r),
                url=r["url"],
                **({"retrieved_at": r["retrieved_at"], "raw_sha256": r["sha256"]} if r.get("sha256") else {}),
            )
        )
    return refs


def _stamp(value):
    return datetime.fromisoformat(value).astimezone(BJT).strftime("%m-%d %H:%M")


def _series_name(symbol, series):
    if symbol == "DXY" and series["source"] != "cnbc":
        return series["source"]
    return SERIES_LABELS.get(symbol, symbol)


def _sources(packet):
    grouped = {}
    for symbol, series in packet["observations"].items():
        r = series["history"][0]
        key = (r["date"][5:], _stamp(r["retrieved_at"]))
        label = _series_name(symbol, series)
        grouped.setdefault(key, []).append(f"[{label}]({r['url']})")
    lines = ["## 数据与来源", "", "| 资料 | 最新观察或发布 | 获取时间（北京时间） |", "|---|---|---|"]
    for (day, receipt), links in sorted(grouped.items(), reverse=True):
        lines.append(f"| {' · '.join(links)} | {day} | {receipt} |")
    for ticker, receipt in packet.get("hourly", {}).get("receipts", {}).items():
        label = ticker + (f"（当前 {receipt['front_contract']}）" if receipt["front_contract"] else "")
        if receipt["delay_seconds"]:
            label += f" 延时 {receipt['delay_seconds']} 秒"
        lines.append(
            f"| [TradingView {label}]({receipt['url']}) | {_stamp(receipt['captured_at'])} 小时收盘 | "
            f"{_stamp(receipt['retrieved_at'])} |"
        )
    if fed := packet["fedwatch"]:
        lines.append(
            f"| [CME FedWatch]({fed['source_url']}) | {_stamp(fed['as_of'])} | {_stamp(fed['collected_at'])} |"
        )
    if options := packet["options"]:
        links = " · ".join(f"[{k}]({v['url']})" for k, v in options["sources"].items())
        lines.append(
            f"| CME 第 {options['bulletin']} 号 {links} | {options['trade_date']} | {_stamp(options['available_at'])} 核验 |"
        )
    displayed = set()
    for note in packet["sources"]:
        if note["url"] in displayed:
            continue
        displayed.add(note["url"])
        when = _stamp(note["published_bjt"]) if note["published_bjt"] else note["period"]
        lines.append(f"| [{note['label']}]({note['url']}) | {when} | {_stamp(note['retrieved_at'])} |")
    for event in packet["calendar"]:
        if event["url"] not in displayed and event.get("retrieved_at"):
            displayed.add(event["url"])
            lines.append(
                f"| [纽约联储经济日历]({event['url']}) | {event['at'][:7]} | {_stamp(event['retrieved_at'])} |"
            )
    prior = packet.get("previous_week")
    if prior and prior["status"] == "verified":
        href = prior["report_id"].replace(":", "%3A")
        lines.append(f"| [上期周报](/reports/{href}) | {prior['trade_date']} | {_stamp(prior['available_at'])} 登记 |")
    if news := packet.get("news_refresh"):
        status = "完成" if news["status"] == "success" else "部分完成，采用已入库的报道"
        lines.extend(("", f"周日午间新闻于 {_stamp(news['available_at'])} {status}。周末报道只用于下周展望。"))
    return "\n".join(lines)


def render(packet, audit, edited=None):
    body = parse_llm_response(audit.response_text)
    if edited is not None:
        revision = json.loads(edited.read_text(encoding="utf-8"))
        if revision["report_id"] != packet["report_id"] or revision["source_sha256"] != audit.response_sha256:
            raise ValueError("editorial revision requires this edition's audited response")
        body = revision["body"].strip()
    parts = re.split(r"^## (.+)$", body, flags=re.M)
    expected = re.findall(r"^## (.+)$", prompt_for(packet).read_text(encoding="utf-8"), re.M)
    if parts[0].strip() or parts[1::2] != expected or any(not text.strip() for text in parts[2::2]):
        raise ValueError("incomplete period analysis")
    if re.search(r"金十|jin10|暂不支持|不能证明|不能确认|!\[|<script", body, re.I):
        raise ValueError("unreviewed source or invalid period narrative")
    observation = packet["price"]["sessions"][-1]["scheduled_1700_close"]
    final = Decimal(observation["price"])
    if not re.search(rf"(?<![\d.]){re.escape(f'{final:.2f}')}(?!\d)", body.replace(",", "")):
        raise ValueError("the verified spot close must appear in the review")
    allowed = {ref["url"] for ref in source_refs(packet) if ref.get("url")}
    if any(url not in allowed for url in re.findall(r"\]\(([^)]+)\)", body)):
        raise ValueError("use only frozen references")
    first = packet["price"]["sessions"][0]["trade_date"]
    last = packet["trade_date"]
    interval = first if first == last else f"{first} 至 {last}"
    title = f"{TITLES[packet['cadence']]}｜{interval}"
    if packet.get("comparison_of"):
        title = f"黄金宏观周报（对照稿）｜{interval}"
    header = (
        f"# {title}\n\n"
        f"现货收盘 **{_stamp(packet['market_close'])}**，研究截至 **{_stamp(packet['research_cutoff'])}**。"
        "下文时间均为北京时间，金价单位为美元/盎司。\n\n"
        f"现货采用 Twelve Data 的 XAU/USD 五分钟线，以纽约 17:00 为收盘时点。最后一根收盘数据于 "
        f"{_stamp(observation['retrieved_at'])} 获取，初稿生成于 {audit.created_at.astimezone(BJT):%m-%d %H:%M}。"
    )
    if packet.get("comparison_of"):
        original = packet["comparison_of"].replace(":", "%3A")
        header += f"\n\n本篇按上述研究截止时间重新取数，保留[本周原稿](/reports/{original})作为周一早报依据。"
    summary = parts[2].strip().split("\n\n")[0]
    return title, f"{header}\n\n{body}\n\n{_sources(packet)}\n", summary
