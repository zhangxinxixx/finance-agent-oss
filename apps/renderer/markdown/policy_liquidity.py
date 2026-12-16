"""The same evidence section is used in the standalone monitor and in the weekly study."""

from datetime import datetime
from decimal import Decimal

from apps.renderer.markdown.market_risk import _table, _timestamp
from apps.renderer.markdown.market_risk_table import dated, number
from apps.parsers.research.policy_liquidity import ET


def _money(value, signed=False):
    return number(value, 2, scale=10, signed=signed)


def _lead(report, *, include_credit):
    signal = {
        "easing": "美元隔夜融资压力较前一周缓和。中位和尾部融资溢价未同步上冲，常备回购用量没有增加，准备金回升。",
        "tightening": "隔夜融资价格和常备回购需求同时上行，准备金下降，需排查压力是否持续。",
        "mixed": "隔夜利差、常备回购与准备金的变化方向不一致，需结合结算后的读数判断。",
        "unavailable": "缺少新鲜、可比的融资数据，暂不下调或上调流动性风险。",
    }[report["direction"]]
    hy = report["views"].get("hy")
    if (
        include_credit
        and hy
        and not hy["stale"]
        and hy["change"]["level_pct"] is not None
        and Decimal(hy["change"]["level_pct"]) > 0
    ):
        signal += (
            f"截至 {dated(hy['date'])}，高收益债利差一周扩大 {number(hy['change']['level_pct'], 0)}bp。"
            "企业偿债风险和银行间资金价格应分开判断。"
        )
    return signal


def _plans(report, full):
    plan, t = report["plan"], report["treasury"]
    if plan:
        a, prev = plan["current"], plan["previous"]
        prior = f"上期 {_money(prev['rmp_bn'])} 亿美元，" if prev else ""
        status = "已过期的计划" if plan["stale"] else "购债计划"
        yield (
            f"**纽约联储{status}**　{a['start']} 至 {a['end']}，准备金管理购债（RMP）{prior}"
            f"本期 **{_money(a['rmp_bn'])} 亿美元**，另有再投资 {_money(a['reinvest_bn'])} 亿美元。"
            "只有前一项是计划中的新增购买。两类操作合并排期，不能将单笔上限全部归为新增流动性。"
        )
        if plan["schedule"]:
            yield (
                f"{len(plan['schedule'])} 场操作上限合计 {_money(plan['max_total_bn'])} 亿美元。"
                "金额按纽约联储操作表加总，与按约数公告的月度计划可能有尾差。"
            )
            yield _table(
                ("操作日", "结算日", "期限", "上限（亿美元）", "已接受（亿美元）"),
                (
                    (r["operation"], r["settlement"], r["segment"], _money(r["max_bn"]), _money(r["accepted_bn"]))
                    for r in plan["schedule"]
                ),
            )
    if q := t.get("qra"):
        a, b = q["quarters"]
        status = "历史融资估计" if q["stale"] else "季度融资估计"
        revision = ""
        if q["old_bn"] is not None:
            revision = (
                f"上次对 {a['quarter']} 的估计为 {_money(q['old_bn'])} 亿美元，"
                f"同季修订 {_money(q['revision_bn'], True)} 亿美元。"
            )
        yield (
            f"**财政部{status}**　{q['published_at'][:10]} 公布的私人持有可流通国债净借款估计，"
            f"从 {a['quarter']} 的 {_money(a['net_borrowing_bn'])} 亿美元至 {b['quarter']} 的 "
            f"{_money(b['net_borrowing_bn'])} 亿美元，跨季变化 **{number(q['growth_pct'], 1, signed=True)}%**。"
            f"{revision}两季末现金余额假设依次为 {_money(a['tga_target_bn'])} 和 {_money(b['tga_target_bn'])} 亿美元。"
        )
    if target := t.get("next_target"):
        cash = report["views"]["tga"]
        yield (
            f"**财政现金回笼窗口**　{cash['date']} 财政部日终余额 {_money(cash['current']['level_bn'])} 亿美元。"
            f"若在 {target['date']} 达到目标，较该日还需变化 **{_money(target['gap_bn'], True)} 亿美元**。"
            "测算使用日终余额，H.4.1 周均余额只用来对照准备金周均值。"
        )
    if p := t.get("path"):
        windows = "、".join(
            r["month"] + {"early": " 上旬", "mid": " 中旬", "late": " 下旬"}[r["part"]] for r in p["windows"]
        )
        yield (
            f"{p['published_at'][:10]} 的再融资声明列出可能的高点窗口，包括 {windows}。"
            f"TGA 峰值估计 {_money(p['peak_bn'])} 亿美元，上下浮动 {_money(p['tolerance_bn'])} 亿美元。"
            f"中值与首个季末假设相差 {_money(p['vs_anchor_bn'], True)} 亿美元。"
            "备付大额支出可能先回笼资金，支出落地后也可能回流。该路径不能与季度净借款或月度购债直接相减。"
        )
    if t["windows"]:
        yield "**发行与到期对账**　金额均为亿美元，日期为美东日期。"
        yield _table(
            ("结算", "已公告 / 暂定", "发行面额", "到期面额", "剔除 SOMA 的到期额", "面额差"),
            (
                (
                    r["date"],
                    f"{r['announced']} / {r['scheduled']}",
                    _money(r["offering_bn"]),
                    _money(r["maturing_bn"]),
                    _money(r["ex_soma_maturing_bn"]),
                    _money(r["ex_soma_net_face_bn"], True),
                )
                for r in t["windows"][: None if full else 3]
            ),
        )
        yield (
            "面额差为已公告发行额减去非 SOMA 持仓的到期额。只在公告覆盖排期、按券种去重后的到期总额与上月末存量相符时计算。"
            "折溢价、利息、税收、支出和资金来源都会改变实际结算影响。空白项待核验。"
        )
    if t["buybacks"]:
        yield _table(
            ("财政部回购日", "结算日", "用途", "回购上限（亿美元）"),
            (
                (
                    r["operation"],
                    r["settlement"],
                    {"Cash Management": "现金管理", "Liquidity Support": "流动性支持"}.get(r["kind"], r["kind"]),
                    _money(r["max_bn"]),
                )
                for r in t["buybacks"][: None if full else 2]
            ),
        )
    if t["dealer"]:
        r = t["dealer"][0]
        yield (
            f"{r['date']} 最近一笔已核对的附息券拍卖（{r['cusip']}），一级交易商承接竞争性获配的 "
            f"{number(r['dealer_pct'])}%，投标倍数 {number(r['bid_to_cover'])}。"
            "缺拍卖截止前同券的发行前交易收益率，尾差留空。"
        )


def _funding(report, full):
    views = report["views"]
    rows = []
    for key, field, label, digits, unit, scale in [
        ("reserves", "level_bn", "银行准备金周均", 2, "亿美元", 10),
        ("tga_average", "level_bn", "TGA 周均", 2, "亿美元", 10),
        ("tga", "level_bn", "TGA 日终", 2, "亿美元", 10),
        ("on_rrp", "level_bn", "隔夜逆回购", 2, "亿美元", 10),
        ("soma", "total_bn", "SOMA 证券持仓", 2, "亿美元", 10),
        ("soma", "bills_bn", "其中短期国库券", 2, "亿美元", 10),
        ("sofr", "median_bp", "SOFR − IORB", 0, "bp", 1),
        ("sofr", "tail_bp", "P99 − IORB", 0, "bp", 1),
        ("sofr", "iqr_bp", "P75 − P25", 0, "bp", 1),
        ("sofr", "volume_bn", "SOFR 成交额", 0, "亿美元", 10),
        ("effr", "effr_bp", "EFFR − IORB", 0, "bp", 1),
        ("srp", "accepted_bn", "常备回购两场合计", 2, "亿美元", 10),
    ]:
        if key not in views:
            continue
        r = views[key]
        rows.append(
            (
                label + ("（滞后）" if r["stale"] else ""),
                dated(r["date"]),
                number(r["current"][field], digits, scale=scale),
                dated(r["previous_date"]),
                number(r["previous"][field], digits, scale=scale),
                number(r["change"][field], digits, scale=scale, signed=True),
                unit,
            )
        )
    if rows:
        yield _table(("指标", "观察日", "本期", "基准日", "上周", "变化", "单位"), rows)
    if "sofr" in views:
        r = views["sofr"]
        f = r["current"]
        rates = " / ".join(number(f[k]) for k in ("p1_pct", "p25_pct", "rate_pct", "p75_pct", "p99_pct"))
        yield (
            f"{r['date']} 的 SOFR 成交量加权分布从低到高为 **{rates}**（%，依次为 P1、P25、中位数、P75、P99）。"
            f"同日 IORB 为 {number(f['iorb_pct'])}%。中位数刻画典型融资成本，P99 用于观察少数高价交易，四分位距反映分化。"
        )
    if report["funding_history"]:
        hist = report["funding_history"]
        dates = [dt for dt in sorted(hist) if hist[dt].get("rate_pct") is not None]
        if dates:
            last_month = [dt for dt in dates if dt[:7] < dates[-1][:7]]
            displayed = dates if full else sorted(set(last_month[-1:] + dates[-3:]))
            yield _table(
                ("交易日", "中位数 − IORB（bp）", "P99 − IORB（bp）", "四分位距（bp）", "常备回购（亿美元）"),
                (
                    (
                        dt,
                        number(hist[dt]["median_bp"], 0),
                        number(hist[dt]["tail_bp"], 0),
                        number(hist[dt]["iqr_bp"], 0),
                        _money(hist[dt]["srp_bn"]),
                    )
                    for dt in displayed
                ),
            )
    for r in report["intraday_repo"]:
        for slot, row in r["windows"].items():
            yield (
                f"{r['date']} 美东{'早' if slot == 'am' else '午后'}场常备回购接受 {_money(row['accepted_bn'])} 亿美元，"
                "另一场尚缺结果，未纳入全天比较。"
            )
    yield "常备回购（SRF，纽约联储现称 SRP）按操作日合计已接受金额。该流量与 H.4.1 回购资产周均余额口径不同。"
    if rde := report["rde"]:
        r = rde["estimates"][-1]
        note = (
            "区间包含零，尚不能据此认定准备金稀缺。"
            if r["includes_zero"]
            else "区间未包含零，需结合估计方向和实时融资压力复核。"
        )
        yield (
            f"**准备金需求弹性**　纽约联储于 {rde['published_at'][:10]} 发布的 {r['date']} 估计为 "
            f"{number(r['median_bp'], 3)}bp，95% 区间 [{number(r['lower_bp'], 3)}, {number(r['upper_bp'], 3)}]bp。"
            f"{note}这项估计衡量准备金相对银行资产增加一个百分点时联邦基金利差的敏感度，只作低频背景。"
        )


def _pricing(context):
    report = context["report"]
    if acm := report["views"].get("acm"):
        yield _table(
            ("纽约联储 ACM 十年期（%）", acm["date"], acm["previous_date"] or "缺精确基准", "变化（bp）"),
            (
                (
                    label,
                    number(acm["current"][key], 3),
                    number(acm["previous"][key], 3),
                    number(acm["change"][key], signed=True),
                )
                for key, label in [
                    ("fitted_pct", "模型拟合收益率"),
                    ("risk_neutral_pct", "风险中性收益率"),
                    ("premium_pct", "期限溢价"),
                ]
            ),
        )
        yield (
            "模型拟合收益率等于风险中性收益率加期限溢价。后者可以反映持有久期所需的补偿，单凭此项变化无法确定财政供给的贡献。"
            "实际利率与通胀补偿的分解使用另一组市场观测，两组分解各自对账。"
        )
    rows = []
    for e in context["events"]:
        f = e.get("feedback")
        if not f or e["key"].startswith("purchase/"):
            continue
        label = {"qra": "净借款公告", "tga_path": "现金路径公告", "rmp": "购债首笔结算"}.get(e["key"], "国债结算")
        changes = f["change_bp"]
        rows.append(
            (
                label,
                f["anchor"],
                f"{dated(f['before'])}–{dated(f['after'])}",
                *(number(changes.get(k), 0, signed=True) for k in ("DGS10", "DFII10", "BAMLH0A0HYM2", "tail_bp")),
                {"pending": "待观察", "observed": "有配对", "no_pair": "缺配对"}[f["status"]],
            )
        )
    if rows:
        yield _table(("事件", "锚定日", "前后窗口", "10Y", "实际 10Y", "HY", "尾部利差", "状态"), rows)
        yield "表内变化以 bp 计，取事件前后相邻工作日之差。缺任一端就留空。窗口内还可能有其他消息，不能单独归因。"
    yield (
        "**如何改判**　若财政账户回升和供给结算之后，P99 溢价、常备回购需求与信用利差持续同向上升，"
        "同时准备金下行，应重新评估信用压力向资金市场扩散的可能。若尾部成本很快回落且常备回购用量未持续上升，"
        "则优先按结算扰动跟踪。黄金还需结合实际利率和美元验证，现金需求突增时避险买盘未必占优。"
    )


def _provenance(context, full):
    refs = context["refs"]
    first = next((e["first_seen_at"] for e in context["events"] if e["key"] == "rmp"), None)
    if first and full:
        yield (
            f"本系统首份该期纽约联储计划的采集凭证时间为北京时间 {_timestamp(first)}。"
            "公告页未标明精确发布时间，该字段留空。"
        )
    if full and (news := context.get("news_lead")):
        yield (
            f"新闻库另于北京时间 {_timestamp(news['fetched_at'])} 采到准备金管理购债相关标题，"
            f"原报道时间 {_timestamp(news['published_at'])}，状态 {news['status']}。标题仅作线索。"
        )
    if full and (daily := context.get("macro_daily")):
        yield (
            f"最近已登记的宏观日报为 {daily['report_id']}，截止 {daily['cutoff']}。"
            f"已绑定的政策快照为 {daily['input_id'] or '无'}。"
        )
    gaps = context["report"]["gaps"]
    if gaps:
        yield "本次缺口包括" + "、".join(f"{r['source']}（{r['reason']}）" for r in gaps) + "。"
    names = {
        "rmp": "购债计划",
        "sched": "操作排期",
        "tsyops": "实际操作",
        "borrowing": "季度净借款",
        "prior_borrowing": "上次估计",
        "refund": "财政现金路径",
        "direct": "发行公告",
        "mspd": "月末存量",
        "auctionplan": "国债日历",
        "buyplan": "回购日历",
        "auctioned": "拍卖结果",
        "tga_daily": "财政日报",
        "sofr": "SOFR 分布",
        "overnight": "EFFR",
        "srf_allot": "常备回购",
        "soma": "SOMA 持仓",
        "rde_csv": "准备金弹性",
        "acmfile": "ACM 模型",
    }
    links = [f"[{label}]({refs[k]['url']})" for k, label in names.items() if k in refs]
    links.extend(
        [
            "[IORB](https://fred.stlouisfed.org/series/IORB)",
            "[准备金](https://fred.stlouisfed.org/series/WRESBAL)",
            "[TGA 周均](https://fred.stlouisfed.org/series/WTREGEN)",
            "[HY](https://fred.stlouisfed.org/series/BAMLH0A0HYM2)",
        ]
    )
    yield "核验入口　" + " · ".join(links)
    yield f"政策与流动性快照 `{context['snapshot_id']}`。本地研究稿，未对外发布，不产生交易指令。"


def render(context, *, full=True):
    if not context or context.get("status") == "stale":
        return "本期未取得截止时间内可用的政策与流动性快照，无法核验前瞻计划。"
    report = context["report"]
    day = datetime.fromisoformat(context["as_of"]).astimezone(ET).date()
    heading = f"# 美元流动性风险研究｜{day}" if full else "### 政策与流动性专题"
    # The enclosing weekly edition can have a later credit release. Only the standalone report
    # should repeat the credit comparison from this earlier snapshot.
    basis = "北京时间" if full else "流动性资料截止北京时间"
    label = f"{basis} {_timestamp(context['as_of'])}" + (" 截止" if full else "")
    return (
        "\n\n".join(
            [
                heading,
                f"{label} · {report['status']} · 计划按已知公告列示，数据按各自观察日比较。— 表示缺少可比读数。",
                "**" + _lead(report, include_credit=full) + "**",
                "#### 资金计划与结算窗口",
                *_plans(report, full),
                "#### 实际余额与融资压力",
                *_funding(report, full),
                "#### 长端利率和跨市场验证",
                *_pricing(context),
                "#### 证据与时点",
                *_provenance(context, full),
            ]
        )
        + "\n"
    )
