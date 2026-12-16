"""The reference report's 52 monitoring rows. All levels, windows and changes come from the backend."""

from datetime import datetime
from decimal import Decimal
from urllib.parse import urlsplit

from apps.worker.gold_session_evidence import bjt

DASH = "—"


def number(raw, digits=2, *, signed=False, scale=1):
    if raw is None:
        return DASH
    value = Decimal(raw) * Decimal(str(scale))
    sign = "+" if signed and value > 0 else ""
    return sign + f"{value:,.{digits}f}".replace("-", "−")


def dated(raw):
    return raw[5:10].replace("-", "/") if raw else DASH


def quarter(raw):
    return f"{raw[:4]} Q{(int(raw[5:7]) - 1) // 3 + 1}" if raw else DASH


def _change(raw, unit):
    if raw is None:
        return DASH
    digits, suffix, scale = {
        "%": (2, "%", 1),
        "bp": (0, "bp", 1),
        "pp": (1, "pp", 1),
        "points": (2, "点", 1),
        "usd_bn": (2, "亿", 10),
        "usd": (3, "美元", 1),
        "people": (1, "万", "0.0001"),
    }[unit]
    return number(raw, digits, signed=True, scale=scale) + suffix


def _link(packet, key, text):
    refs = packet["sources"].get(key, [])
    if not refs:
        return text
    url = refs[0]["url"]
    if urlsplit(url).scheme != "https":
        return text
    return f"[{text}]({url})"


def _metric(packet, results, key, label, unit, digits, scale, note):
    row = results["metrics"][key]
    if row["value"] is None:
        return label, DASH, DASH, DASH, "无合格观测"
    at = quarter(row["date"]) if key == "CRE" else dated(row["date"])
    value = f"{number(row['value'], digits, scale=scale)}{unit} · {at}"
    if key == "GC_DEC":
        ref = next(r for r in packet["sources"][key] if r["date"] == row["date"])
        note = f"{ref['contract']} · {ref['stage']}"
    if key in {"BRENT_SETTLE", "WTI_SETTLE"}:
        note = f"{packet['sources'][key][0]['contract']} 合约，二级来源"
    if row["status"] != "available":
        note = "滞后，仅供背景"
    elif key in results["readings"]:
        note = results["readings"][key]
    return (
        _link(packet, key, label),
        value,
        _change(row["week_change"], row["change_unit"]),
        _change(row["month_change"], row["change_unit"]),
        note,
    )


def _release(packet, releases, key, title, note):
    keys = key.split("/")
    rows = [releases[k] for k in keys]
    row = rows[0]
    if not row["date"] or any(v["date"] != row["date"] for v in rows):
        return title, DASH, DASH, DASH, "缺同一期数据"
    quarterly = key in {"GDP", "PRIVATE_SALES"}
    at = quarter(row["date"]) if quarterly else row["date"][:7]

    def rate(v):
        if v is None:
            return DASH
        return number(v, 1, scale="0.1") + "万" if key == "PAYROLLS" else number(v, 1) + "%"

    latest = " / ".join(rate(r["value"]) for r in rows)
    prior = " / ".join(rate(r["previous_value"]) for r in rows)
    if any(v["status"] != "available" for v in rows):
        note = "过期或缺项，仅作背景"
    return _link(packet, row["symbols"][0], title), f"{latest} · {at}", DASH, prior, note


_RELEASES = (
    ("GDP", "实际 GDP", "季环比年率，滞后指标"),
    ("PRIVATE_SALES", "私人国内最终销售", "季环比年率，观察内需"),
    ("PAYROLLS", "非农新增", "按同版就业人数相减"),
    ("UNEMPLOYMENT", "失业率", "与新增就业交叉判断"),
)
_PRICES = (
    ("CPI_YOY", "CPI 同比", "非季调"),
    ("CPI_MOM", "CPI 环比", "季调"),
    ("CORE_CPI_YOY", "核心 CPI 同比", "非季调"),
    ("CORE_CPI_MOM", "核心 CPI 环比", "季调，观察黏性"),
    ("ENERGY_MOM", "CPI 能源环比", "区分能源与核心价格"),
    ("PPI_YOY/PPI_MOM", "PPI 同比 / 环比", "同比非季调，环比季调"),
    ("PPI_CORE_MOM", "PPI 剔除食能贸易环比", "剔除食品、能源和贸易服务"),
    ("PCE_YOY/PCE_MOM", "PCE 同比 / 环比", "消费价格"),
    ("CORE_PCE_YOY/CORE_PCE_MOM", "核心 PCE 同比 / 环比", "关注服务价格传导"),
)
_MARKET = (
    ("DGS2", "2Y 美债", "%", 2, 1, "短端政策定价"),
    ("DGS10", "10Y 美债", "%", 2, 1, "名义折现率"),
    ("DFII10", "10Y 实际利率", "%", 2, 1, "财政部 TIPS 曲线"),
    ("T10YIE", "10Y 通胀补偿", "%", 2, 1, "含风险溢价"),
    ("10Y2Y", "10Y−2Y", "bp", 0, 1, "同日曲线斜率"),
    ("DTWEXBGS", "广义美元", "", 4, 1, "贸易加权美元"),
    ("EFFR", "EFFR", "%", 2, 1, "无担保隔夜利率"),
    ("SOFR", "SOFR", "%", 2, 1, "有担保隔夜利率"),
    ("IORB", "IORB", "%", 2, 1, "政策管理利率"),
    ("SOFR_IORB", "SOFR−IORB", "bp", 0, 1, "只配对同日利率"),
    ("WRESBAL", "准备金周均", "万亿", 6, "0.001", "银行体系缓冲"),
    ("WTREGEN", "TGA 周均", "亿", 2, 10, "财政账户余额"),
    ("H41_RRP", "逆回购负债周均", "亿", 2, 10, "H.4.1 总额，含境外官方账户"),
    ("H41_REPO", "回购资产周均", "亿", 2, 10, "联储提供的回购资金"),
    ("H41_PRIMARY", "一级信贷周均", "亿", 2, 10, "贴现窗口借款"),
    ("BAMLH0A0HYM2", "HY OAS", "%", 2, 1, "高收益债信用补偿"),
    ("BAMLC0A0CM", "IG OAS", "%", 2, 1, "投资级信用补偿"),
    ("BRENT_SETTLE", "Brent 近月", "", 2, 1, "美元/桶"),
    ("WTI_SETTLE", "WTI 近月", "", 2, 1, "美元/桶"),
    ("DIESEL", "美国公路柴油", "", 3, 1, "美元/加仑，全国零售价"),
    ("SOX", "费城半导体指数", "", 2, 1, "行业价格表现"),
    ("SOXX", "SOXX", "", 2, 1, "半导体 ETF，价格回报"),
    ("QQQ", "QQQ", "", 2, 1, "纳指 100 ETF，价格回报"),
    ("SPX", "标普 500", "", 2, 1, "大盘"),
    ("RUT", "Russell 2000", "", 2, 1, "小盘"),
    ("VIXCLS", "VIX", "点", 2, 1, "标普期权隐含波动率"),
)
_GOLD = (
    ("XAUUSD", "黄金现货", "", 2, 1, "XAU/USD 纽约 17:00"),
    ("GC_DEC", "COMEX 12 月黄金", "", 2, 1, "GC，独立于现货"),
)


def monitor_rows(packet, results):
    releases = results["releases"]
    special = results["special"]
    yield from (_release(packet, releases, *spec) for spec in _RELEASES)
    for key, label in (("ICSA", "初请失业金"), ("CCSA", "续请失业金")):
        yield _metric(packet, results, key, label, "万", 1, "0.0001", "按各自报告周")
    yield from (_release(packet, releases, *spec) for spec in _PRICES)
    lo, hi = releases["FED_LOWER"], releases["FED_UPPER"]
    targets = f"{number(lo['value'])}%–{number(hi['value'])}% · {dated(lo['date'])}" if lo["value"] else DASH
    changes = [_change(lo[k], "bp") if lo[k] == hi[k] else DASH for k in ("change", "month_change")]
    note = "同日目标区间" if not lo["effective_date"] else f"{dated(lo['effective_date'])} 起生效"
    if lo["status"] == "stale":
        note = "滞后，仅供背景"
    yield "Fed 目标利率", targets, *changes, note
    sep = special.get("SEP")
    if sep:
        prior = f"前轮 {sep['prior']}%" if sep["prior"] is not None else DASH
        yield "Fed SEP", f"{sep['year']} 年末 {sep['value']}% · {dated(sep['date'])}", DASH, prior, "预测中位数"
    else:
        yield "Fed SEP", DASH, DASH, DASH, "无近期同年预测"
    odds = special.get("FEDWATCH")
    if odds:
        yield (
            "下次会议加息概率",
            f"{number(odds['value'], 1)}% · {dated(odds['date'])}",
            DASH,
            DASH,
            f"CME 定价，{odds['meeting']}",
        )
    else:
        yield "下次会议加息概率", DASH, DASH, DASH, "缺同区间概率分布"
    yield from (_metric(packet, results, *spec) for spec in _MARKET)
    for key, ma in (("SPX_ABOVE200", 200), ("SPX_ABOVE50", 50)):
        row = releases[key]
        value = DASH if row["value"] is None else f"{number(row['value'], 1)}% · {dated(row['date'])}"
        yield (
            _link(packet, key, f"标普高于 {ma} 日线"),
            value,
            _change(row["change"], "pp"),
            _change(row["month_change"], "pp"),
            "同一提供商成分股口径" if row["status"] == "available" else "缺当期市场宽度",
        )
    pe = special.get("PE")
    if pe:
        stamp = dated(bjt(datetime.fromisoformat(pe["retrieved_at"])))
        yield (
            "QQQ / SOXX 远期市盈率",
            f"{number(pe['value'])} / {number(pe['soxx'])} 倍",
            DASH,
            DASH,
            f"{stamp} 读取，仅供参考",
        )
    else:
        yield "QQQ / SOXX 远期市盈率", DASH, DASH, DASH, "缺同一来源的成对快照"
    yield _metric(packet, results, "DEBT", "美国联邦总债务", "万亿", 4, "0.001", "财政部每日余额")
    interest = special.get("INTEREST")
    if interest:
        yield (
            "财年累计净利息",
            f"{number(interest['value'], 2, scale=10)} 亿 · {dated(interest['date'])}",
            DASH,
            f"上年同期 {number(interest['prior'], 2, scale=10)} 亿",
            "财政部月报表 9",
        )
    else:
        yield "财年累计净利息", DASH, DASH, DASH, "缺财政部同月可比数"
    yield _metric(packet, results, "CRE", "银行 CRE 逾期率", "%", 2, 1, "美国商业银行，不含农地")
    yield from (_metric(packet, results, *spec) for spec in _GOLD)
