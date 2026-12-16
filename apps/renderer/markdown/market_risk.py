"""Independent market-risk research. Commentary is bound to an immutable snapshot, never used as pricing data."""

from datetime import date, datetime, timedelta

from apps.llm.audit import canonical_sha256
from apps.renderer.markdown.market_risk_table import DASH, dated, monitor_rows, number
from apps.worker.gold_session_evidence import bjt


def _table(headers, rows):
    def line(row):
        return "| " + " | ".join(str(v).replace("|", r"\|").replace("\n", " ") for v in row) + " |"

    return "\n".join([line(headers), line(["---"] * len(headers)), *(line(row) for row in rows)])


def _timestamp(t):
    return bjt(datetime.fromisoformat(t))[:16].replace("T", " ")


def _direction(result):
    d = result["diagnosis"]
    credit = {
        "wider": "高收益与投资级信用利差同步走阔",
        "narrower": "两类信用利差同步收窄",
        "mixed": "两类信用利差未同步变化",
        "unavailable": "缺同窗口信用对照",
    }[d["credit"]]
    cash = {
        "easing": "回购利差下降，准备金周均回升",
        "tightening": "回购利差上升，准备金周均下降",
        "mixed": "融资价格和准备金未同时指向收紧",
        "unavailable": "融资价格或准备金缺少可比周差",
    }[d["funding"]]
    return f"{credit}。{cash}。"


def _thresholds(result):
    names = {
        "DGS10": ("10 年名义利率", "%"),
        "DFII10": ("10 年实际利率", "%"),
        "BAMLH0A0HYM2": ("HY OAS", "%"),
        "WRESBAL": ("准备金周均", "十亿美元"),
        "BRENT_SETTLE": ("Brent", "美元/桶"),
    }
    for row in result["thresholds"]:
        key = row["symbol"]
        label, unit = names[key]
        point = result["metrics"][key]
        rule = f"{label} {row['op'].replace('>=', '≥')} {row['threshold']}{unit}"
        observed = DASH if point["value"] is None else f"{point['value']} · {dated(point['date'])}"
        state = {True: "达到", False: "未达到", None: "不可判定"}[row["triggered"]]
        if row["triggered"]:
            state += f" · {row['observations']} 次，{dated(row['start_date'])} 至 {dated(row['end_date'])}"
        yield rule, observed, state
    spread = result["metrics"]["SOFR_IORB"]
    value = DASH if spread["value"] is None else f"{spread['value']}bp · {dated(spread['date'])}"
    yield "SOFR−IORB 持续异常", value, "未约定异常幅度与天数，保留观测"


def _capex(packet):
    capex = packet["capex"]
    if capex["status"] != "available":
        return "四家云企业缺少同季有效财报，不估算合计现金缺口。"
    current = capex["current"]
    rows = []
    for issuer, item in [*current["companies"].items(), ("四家合计", current)]:

        def amount(field):
            val = number(item[field], 2, scale="0.00000001")
            if issuer == "四家合计":
                return val
            ref = packet["sources"][f"{issuer}.{field}"][0]
            return f"[{val}]({ref['url']})"

        ratio = number(item["ratio_pct"]) + "%" if item["ratio_pct"] is not None else DASH
        rows.append((issuer, amount("cash_capex"), amount("operating_cash_flow"), ratio))
    table = _table(("企业", "购置固定资产现金支出（亿美元）", "经营现金流（亿美元）", "支出 / 现金流"), rows)
    comparison = ""
    if capex["yoy_pct"] is not None and capex["prior_year"]["ratio_pct"] is not None:
        comparison = (
            f"现金支出同比变化 {number(capex['yoy_pct'], signed=True)}%，"
            f"上年同期支出占经营现金流的 {number(capex['prior_year']['ratio_pct'])}%。"
        )
    return (
        f"**{capex['quarter']} 同一自然季度的现金收支**\n\n{table}\n\n{comparison}"
        "直接取单季现金流，只有累计值时减同一财年上期累计。总比例按两列合计相除。"
        "各公司购置额包含非 AI 用途，未把非现金融资租赁加回，也不能将差额直接认作新增借款。"
    )


def _intervals(results):
    m = results["metrics"]
    for code, label in (
        ("DGS10", "美债 10 年"),
        ("BAMLH0A0HYM2", "HY 信用"),
        ("BAMLC0A0CM", "IG 信用"),
        ("SOFR_IORB", "SOFR−IORB"),
        ("WRESBAL", "准备金"),
        ("DTWEXBGS", "广义美元"),
        ("SPX", "标普 500"),
        ("XAUUSD", "黄金现货"),
    ):
        yield label, *(m[code][key] or DASH for key in ("date", "week_date", "month_date"))


def _evidence(packet, result):
    entries = []
    for note in packet.get("notes", []):
        kind = {"official": "官方", "comparison": "对照", "news": "报道", "institution": "机构"}[note["kind"]]
        entries.append(f"- {note['date']} · {kind} · [{note['label']}]({note['url']})　{note['fact']}")
    for row in packet.get("policy", []):
        entries.append(f"- {row['period']} · 官方 · [{row['label']}]({row['url']})　{row['fact']}")
    if packet.get("fedwatch"):
        pricing = packet["fedwatch"]
        entries.append(
            f"- {_timestamp(pricing['as_of'])} · [CME FedWatch]({pricing['url']})，截至该快照的市场定价，不是联储承诺。"
        )
    extras = []
    for key, label in (
        ("DFEDTARL", "政策下限"),
        ("DFEDTARU", "政策上限"),
        ("PPIFIS", "季调 PPI"),
        ("NET_INTEREST", "美国财政部月报表 9"),
        ("QQQ_PE", "QQQ 估值"),
        ("SOXX_PE", "SOXX 估值"),
    ):
        refs = packet["sources"].get(key)
        if refs:
            extras.append(f"[{label}]({refs[0]['url']})")
    if extras:
        entries.append("- 其他序列包括" + "、".join(extras) + "。")
    quality = result["quality"]
    limitations = []
    if quality["stale"]:
        limitations.append("滞后观察仅作背景（" + "、".join(quality["stale"]) + "）。")
    if quality["missing"]:
        limitations.append("缺少可用读数（" + "、".join(quality["missing"]) + "）。")
    for gap in packet["gaps"]:
        reason = gap["reason"]
        if reason == "no_unique_pg62":
            reason = "未取得唯一的 CME 第 62 节公报，缺同口径结算对照"
        limitations.append(f"{gap['source']} {gap.get('date', '')} {reason}。")
    if not packet["notes"]:
        limitations.append("本版缺少经复核的融资事件和机构材料，新闻标题不参与风险升级。")
    if not limitations:
        limitations.append("本版只衡量已观察到的市场变量，无法穷尽未披露的融资承诺。")
    return "\n\n".join(
        [
            "**比较日期**\n\n" + _table(("指标", "本期", "周基准", "月基准"), _intervals(result)),
            "**边界与缺失**　" + " ".join(limitations),
            "**核验来源**\n\n" + "\n".join(entries),
            f"研究版本 `{packet['report_id']}`  \n输入摘要 `{canonical_sha256(packet)}`  \n"
            "原始输入、定量结果和研究判断分别留存。本稿仅供研究，未对外发布，不产生交易指令。",
        ]
    )


def _default_paths():
    return [
        (
            "高利率与信用分化",
            "HY 在 3.5% 至 4.5% 之间，实际利率高于 2.6%，回购平稳",
            "信用持续改善，或授信广泛收紧",
            "再融资成本主导企业分化，黄金仍受实际利率制约",
        ),
        (
            "通胀降温带动修复",
            "核心价格转弱、实际利率下行、HY 回到 3.5% 下方",
            "核心价格或利率路径重新上修",
            "成长股估值压力下降，黄金还需美元配合",
        ),
        (
            "信用向融资扩散",
            "HY 接近 4.5%，融资受阻扩散，隔夜利差持续升高且准备金下降",
            "发行、回购和准备金同期修复",
            "现金需求上升，黄金可能先承压再分化",
        ),
    ]


def render(packet, result, editorial=None):
    if result["quality"]["status"] == "UNAVAILABLE":
        raise ValueError("no weekly conclusion without core observations")
    if editorial is not None:
        if editorial.get("input_sha256") != canonical_sha256(packet):
            raise ValueError("editorial does not reference this frozen input")
        if not all(
            isinstance(editorial.get(k), str) and editorial[k].strip()
            for k in ("summary", "macro", "technology", "gold", "phase", "watch")
        ):
            raise ValueError("incomplete editorial sections")
    editorial = editorial or {}
    m = result["metrics"]
    day = date.fromisoformat(packet["trade_date"])
    direction = _direction(result)
    label = "本地研究稿"
    if packet.get("scheduled_for") and not editorial:
        from apps.renderer.markdown.market_risk_scheduled import weekly_sections

        editorial = weekly_sections(packet, result, direction)
        label = "系统自动研究稿 · 待复核"
    lines = [
        f"# 每周市场风险分析｜{day - timedelta(days=4)} 至 {day}",
        f"{label} · 第 {packet['edition']} 版 · 北京时间 {_timestamp(packet['research_cutoff'])} 冻结"
        f" · 数据状态 {result['quality']['status']}",
        "## 一、核心判断",
        editorial.get("summary", direction),
        "## 二、统一监控表",
        "金额为美元，原油按桶、黄金按盎司计。日频用实际观察日，周频用原始统计周。"
        "日频周差对照 7 天前，月差对照上月同日。普通市场序列缺值时，在前后 3 日内取最近观测，等距优先后一个交易日。"
        "周频使用前 7 天和 28 天，月季数据在第四列列示上期水平。bp 为基点，pp 为百分点，— 表示不可比或缺失。",
        _table(
            ("指标", "本期读数 · 观察日", "周变化", "约一月变化 / 上期值", "读法与口径"), monitor_rows(packet, result)
        ),
        "## 三、宏观、信用与美元融资",
        editorial.get("macro", direction),
    ]
    checks = []
    for key, label in (("2Y_3M", "2Y−3M"), ("30Y_10Y", "30Y−10Y"), ("EFFR_IORB", "EFFR−IORB")):
        if key in result["checks"]:
            c = result["checks"][key]
            checks.append(f"{dated(c['date'])} {label} 为 {number(c['value'], 0, signed=True)}bp")
    if checks:
        lines.append("利差按同日两端计算。" + "，".join(checks) + "。")
    if "INTEREST" in result["special"]:
        item = result["special"]["INTEREST"]
        if item["yoy_pct"] is not None:
            lines.append(
                f"财政部月报显示，截至 {item['date']} 的财年累计净利息同比变化 "
                f"{number(item['yoy_pct'], 2, signed=True)}%。该累计数不能与单月流量直接比较。"
            )
    if "policy_liquidity" in packet:
        from apps.renderer.markdown.policy_liquidity import render as render_policy

        lines.append(render_policy(packet["policy_liquidity"], full=False).rstrip())
    lines.extend(["## 四、AI 融资、半导体与美股", _capex(packet)])
    if editorial.get("technology"):
        lines.append(editorial["technology"])
    else:
        lines.append("市场宽度衡量调整的覆盖面。判断企业融资是否受阻，还要核对项目、授信和实际发行进度。")
    lines.append("## 五、黄金传导")
    if editorial.get("gold"):
        lines.append(editorial["gold"])
    elif all(m[k]["status"] == "available" and m[k]["week_change"] is not None for k in ("XAUUSD", "DFII10")):
        lines.append(
            f"纽约 17:00 现货周变化 {number(m['XAUUSD']['week_change'], signed=True)}%，"
            f"10 年实际利率周变化 {number(m['DFII10']['week_change'], 0, signed=True)}bp。"
            "两者按各自收盘口径比较，仅用于检验利率解释，不据此归因。"
        )
    else:
        lines.append("缺同周现货或实际利率对照，无法验证黄金是否出现独立避险需求。")
    lines.extend(
        [
            "## 六、市场阶段",
            editorial.get("phase", direction + "缺少校准依据，暂不赋综合颜色。"),
            "## 七、未来三条路径",
            "情景为条件判断，未经历史校准，不赋数值概率。",
            _table(("路径", "触发条件", "失效条件", "传导结果"), _default_paths()),
            "## 八、风险阈值与下次验证",
            _table(("研究阈值", "读数 · 日期", "本期状态"), _thresholds(result)),
            "次数只覆盖冻结窗口内的有效观测，未证明窗口开始前的持续时间。单项越线不自动改变综合等级。",
        ]
    )
    if editorial.get("watch"):
        lines.append(editorial["watch"])
    for event in packet["calendar"]:
        if event["title"] == "Producer Price Index":
            lines.append(
                f"美国劳工统计局[日历]({event['url']})列示下一次 PPI 公布时间为北京时间 {_timestamp(event['at'])}。"
            )
    lines.extend(["## 九、数据日期、来源与限制", _evidence(packet, result)])
    return "\n\n".join(lines) + "\n"
