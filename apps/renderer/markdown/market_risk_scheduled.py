"""Weekly research text from the bound inputs. No prior week's editorial or unverified event assertions."""

from datetime import date, datetime
from decimal import Decimal
import re
from urllib.parse import urlsplit

from apps.renderer.markdown.market_risk_table import dated, number


def _same_week(*rows):
    return (
        all(r["status"] == "available" and r["week_change"] is not None for r in rows)
        and len({(r["date"], r["week_date"]) for r in rows}) == 1
    )


def _headlines(packet):
    links = []
    for row in packet["leads"]:
        url = row["url"]
        if (
            urlsplit(url).scheme != "https"
            or not urlsplit(url).hostname
            or re.search(r"[\s()<>]", url)
            or row["evidence_kind"] != "headline_only"
        ):
            continue
        title = re.sub(r"[\r\n\[\]<>\\*_|]", " ", row["title"]).strip()
        links.append(f"- {row['published_at'][:10]}　[{title}]({url})")
        if len(links) == 3:
            break
    if not links:
        return "本期未取得可追溯的项目融资线索，无法据此判断企业融资进度。"
    return "以下为本周融资相关新闻标题，仅作核查线索，未据此确认项目停工或债务违约。\n\n" + "\n".join(links)


def weekly_sections(packet, result, direction):
    m = result["metrics"]
    hy, ig = m["BAMLH0A0HYM2"], m["BAMLC0A0CM"]
    nominal, real, spot = m["DGS10"], m["DFII10"], m["XAUUSD"]
    repo, reserves = m["SOFR_IORB"], m["WRESBAL"]
    policy = (packet.get("policy_liquidity") or {}).get("report", {})
    summary = [f"**{direction}**"]
    summary.append(
        f"截至 {hy['date']}，高收益债利差为 {number(hy['value'])}%，较 {hy['week_date']} 变化 "
        f"{number(hy['week_change'], 0, signed=True)}bp。"
        f"{repo['date']} 的 SOFR−IORB 为 {number(repo['value'], 0, signed=True)}bp，"
        f"截至 {reserves['date']} 的银行准备金周均变化为 {number(reserves['week_change'], 2, scale=10, signed=True)} 亿美元。"
    )
    macro = [
        f"10 年期名义收益率截至 {nominal['date']} 为 {number(nominal['value'])}%，周变化 "
        f"{number(nominal['week_change'], 0, signed=True)}bp。10 年期实际利率截至 {real['date']} 为 "
        f"{number(real['value'])}%，周变化 {number(real['week_change'], 0, signed=True)}bp。"
    ]
    if _same_week(hy, ig):
        macro.append(
            f"同一窗口内投资级利差变化 {number(ig['week_change'], 0, signed=True)}bp，"
            "需结合实际发行、再融资进度和贷款条件判断压力是否扩散。"
        )
    else:
        macro.append("高收益债与投资级利差缺少同一比较窗口，无法判断信用压力的覆盖面。")
    if _same_week(hy, nominal) and Decimal(hy["week_change"]) > 0 > Decimal(nominal["week_change"]):
        macro.append("国债收益率下降时，企业信用补偿仍在上升。下一步看新增债券发行是否需要更高让价。")

    technology = []
    if _same_week(m["SOXX"], m["QQQ"]):
        diff = Decimal(m["SOXX"]["week_change"]) - Decimal(m["QQQ"]["week_change"])
        technology.append(
            f"截至 {m['SOXX']['date']}，SOXX 与 QQQ 的周价格回报之差为 {number(diff, signed=True)} 个百分点。"
            "股价相对表现无法单独验证 AI 项目的融资条件。"
        )
    technology.append(_headlines(packet))

    gold = "现货与实际利率缺少相同起止日期，暂不判断两者的周度联动。"
    if _same_week(spot, real):
        change = Decimal(spot["week_change"]) * Decimal(real["week_change"])
        comment = (
            "两者同向变动，单靠持金机会成本难以解释，需要核对美元与赎回压力。"
            if change > 0
            else "两者反向变动，与机会成本渠道一致，仍需美元和资金流佐证。"
            if change < 0
            else "至少一项周度持平，方向证据有限。"
        )
        gold = (
            f"{dated(spot['week_date'])} 至 {dated(spot['date'])}，纽约 17:00 黄金现货变化 "
            f"{number(spot['week_change'], signed=True)}%，实际利率变化 "
            f"{number(real['week_change'], 0, signed=True)}bp。{comment}"
        )
    phase = {
        "easing": "尾部融资价格和常备回购用量暂未共同上冲，需在下一轮财政结算后再次检验。",
        "tightening": "隔夜融资价格与常备回购需求共同上行，需核对准备金流失是否持续。",
        "mixed": "隔夜价格、常备回购和准备金的周变化存在分歧，暂不确认全面收紧。",
        "unavailable": "分位数、常备回购或准备金缺少同口径数据，无法确认整体融资方向。",
    }[policy.get("direction", "unavailable")]
    watch = []
    if policy:
        as_of = datetime.fromisoformat(packet["policy_liquidity"]["as_of"]).date()
        upcoming = [r for r in policy["treasury"]["windows"] if date.fromisoformat(r["date"]) >= as_of]
        for row in upcoming[:2]:
            net = row["ex_soma_net_face_bn"]
            size = (
                f"非 SOMA 口径的面额差为 {number(net, 2, scale=10, signed=True)} 亿美元"
                if net is not None
                else "尚缺可对账的发行或到期额"
            )
            watch.append(f"{row['date']} 国债结算，{size}。")
    watch.append("结算后按同日利率复核 SOFR 尾部溢价，并与常备回购两场成交、财政日终余额和下一期准备金对照。")
    return dict(
        summary="\n\n".join(summary),
        macro="\n\n".join(macro),
        technology="\n\n".join(technology),
        gold=gold,
        phase=phase + "本稿按观测规则自动生成，不自动沿用上期风险颜色。",
        watch="\n\n".join(watch),
    )
