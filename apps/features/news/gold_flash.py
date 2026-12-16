"""Select source-published Chinese facts with a specific transmission channel to gold."""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urlsplit

from apps.collectors.news.base import stable_news_item_id


def reviewed_headlines(project_root: Path) -> dict[str, str]:
    """Editorial translations are keyed by full text, with no market interpretation."""
    path = project_root / "configs/news-headlines.zh-CN.local.json"
    if not path.is_file():
        return {}
    try:
        titles = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(titles, dict):
            raise ValueError("expected original and Chinese title pairs")
    except (OSError, ValueError) as exc:
        logging.getLogger(__name__).warning("Cannot read reviewed news titles: %s", exc)
        return {}
    return {source: title for source, title in titles.items() if isinstance(title, str) and re.search(r"[一-鿿]", title)}


# Use the publisher's domain, never a name quoted in the headline or the search query.
_PUBLISHERS = {
    "news.cn": "新华网", "xinhuanet.com": "新华网", "people.com.cn": "人民网",
    "chinanews.com.cn": "中国新闻网", "chinanews.com": "中国新闻网", "cctv.com": "央视网",
    "cls.cn": "财联社", "cnstock.com": "上海证券报", "cs.com.cn": "中国证券报",
    "stcn.com": "证券时报", "yicai.com": "第一财经", "21jingji.com": "21世纪经济报道",
    "nbd.com.cn": "每日经济新闻", "mrjjxw.com": "每日经济新闻", "ifnews.com": "国际金融报",
    "10jqka.com.cn": "同花顺财经", "eastmoney.com": "东方财富网",
    "bjd.com.cn": "北京日报", "reuters.com": "路透社", "ftchinese.com": "FT中文网",
    "wsj.com": "华尔街日报", "investing.com": "英为财情", "bloomberg.com": "彭博",
    "pbc.gov.cn": "中国人民银行", "safe.gov.cn": "国家外汇管理局",
    "federalreserve.gov": "美联储", "cnbc.com": "CNBC", "ft.com": "金融时报",
    "apnews.com": "美联社", "bbc.com": "英国广播公司", "bbc.co.uk": "英国广播公司",
    "gold.org": "世界黄金协会", "bls.gov": "美国劳工统计局", "bea.gov": "美国经济分析局",
    "treasury.gov": "美国财政部", "spdrgoldshares.com": "SPDR黄金信托",
}
_EXCLUDE = re.compile(
    r"金饰|饰品|水贝|加工工坊|回收价|以旧换新|每克|品牌金|金矿股|黄金股|融资买入|融资融券|"
    r"预测|预计|或将|传闻|消息人士|据传|传言|目标价|专家[:：]|交易提醒|如何交易|投资攻略|"
    r"广告|推广|开户|策略推荐|拉响警报|重大突发|有望|若是|如果|[?？]"
)
_SPOT = re.compile(r"现货黄金|国际金价|国际黄金|伦敦金|XAUUSD|金价", re.I)
_FUND = re.compile(r"黄金\s*ETF|SPDR\s+Gold\s+Trust", re.I)
_FLOW = re.compile(r"净流入|净流出|净申购|净赎回|(?:持仓|持金量|持有量).{0,14}?(增加|减少|增持|减持|上升|下降)")
_CENTRAL = re.compile(r"(?:央行|人民银行|外汇管理局).{0,14}(?:增持黄金|减持黄金|购入黄金|购金|黄金储备)")
_GOLD_ACTION = re.compile(r"跌破|失守|回落|下跌|下滑|走低|下挫|连跌|反弹|突破|上涨|走高|拉升|站上|盘整|横盘|持稳|企稳")
_MOVE = re.compile(r"攀升|飙升|上涨|上升|走高|上行|回升|突破|跌破|下跌|下降|回落|走低|下行|持平")
_RISE = {"攀升", "飙升", "上涨", "上升", "走高", "上行", "回升", "突破"}
_YIELD = re.compile(r"美债收益率|美国(?:\d+年期|[一二五十]+年期)?(?:国债|公债)收益率|美国(?:实际利率|实际收益率)")
_DOLLAR = re.compile(r"美元指数|\bDXY\b", re.I)
_RELEASE = re.compile(r"美国.{0,18}(?:CPI|PCE|非农就业|失业率|消费者价格指数)", re.I)
_FED_DECISION = re.compile(r"美联储(?:宣布|决定)(?:将(?:联邦基金|政策|基准)利率.{0,8})?(加息|降息|上调|下调|维持|按兵不动)")


def _interpret(title: str) -> tuple[int, str, str, str] | None:
    """The title establishes the fact. Market transmission and tests remain conditional."""
    if _EXCLUDE.search(title):
        return None
    flow = _FLOW.search(title)
    if _FUND.search(title) and flow and re.search(r"\d[\d,.]*\s*(?:吨|盎司|亿|万|美元|元|份)", title):
        outflow = (flow.group(1) or flow.group()) in {"净流出", "净赎回", "减少", "减持", "下降"}
        return (
            4, "黄金ETF资金",
            "基金披露的减仓或赎回会削弱这一渠道对黄金的需求，单只基金的变化不能代表全球资金流。"
            if outflow else "基金披露的增仓或申购支持投资需求，持续性取决于后续份额或实物持仓能否继续增加。",
            "核对发行人同一基金前后两期的吨数或份额；若仅资产净值随金价变化，不能据此推断申赎。",
        )
    if _CENTRAL.search(title) and re.search(r"\d[\d,.]*\s*(?:万盎司|盎司|吨)|连续.{0,6}(?:增持|购金)", title):
        return (
            4, "央行黄金储备",
            "官方黄金持有量的变化反映储备部门的中期配置。月度披露对应统计期，不能直接解释发布当日的金价波动。",
            "核对央行当期及上期实物盎司数。仅以美元计价的储备价值变化，无法区分数量与估值影响。",
        )
    policy = _FED_DECISION.search(title)
    if policy:
        if policy[1] in {"降息", "下调"}:
            path = "若降息超出此前定价并带动实际收益率回落，持有黄金的机会成本下降。"
        elif policy[1] in {"加息", "上调"}:
            path = "若紧缩超出此前定价并推高实际收益率，黄金相对生息资产的吸引力会下降。"
        else:
            path = "维持政策利率时，黄金更敏感的是后续利率路径相对会前预期的变化。"
        return 4, "美联储决议", path, "核对FOMC声明、会前利率预期和会后两年期美债收益率；若早已计价，政策动作本身的解释力较弱。"
    if _RELEASE.search(title) and re.search(r"公布|录得|同比|环比|新增|升至|降至", title) and re.search(r"\d", title):
        return (3, "美国经济数据",
                "通胀或就业数据相对预期的偏离，可能先改变短端利率定价，再影响持有黄金的成本。",
                "核对官方公布值、调查预期和前值修订。若短端与实际收益率未跟随，利率传导仍待确认。")
    for subject, topic in ((_YIELD, "美债收益率"), (_DOLLAR, "美元指数")):
        matched = subject.search(title)
        if not matched:
            continue
        move = _MOVE.search(re.split(r"[，。；！？！,;]", title[matched.end():], maxsplit=1)[0][:20])
        if not move:
            continue
        if topic == "美债收益率":
            if move[0] == "持平":
                path = "收益率持平意味着这一时点没有明显的利率重定价。黄金若有波动，仍需另查美元或资金需求。"
            elif move[0] in _RISE:
                path = "收益率上行若来自实际利率上升，会提高无息黄金的持有成本；若主要来自通胀预期，压力可能减弱。"
            else:
                path = "收益率回落若伴随实际利率下降，会降低黄金的机会成本；通胀预期单独下降时，这条路径较弱。"
            return 3, topic, path, "对照同期限美债实际收益率与通胀盈亏平衡率，拆分名义利率变化的来源。"
        if move[0] == "持平":
            path = "美元指数持平，汇率渠道暂缺方向性。需要其他证据解释同期美元金价的变化。"
        elif move[0] in _RISE:
            path = "美元走强会提高非美元买家的本币购金成本；若金价与美元同涨，单靠汇率无法解释行情。"
        else:
            path = "美元回落可缓解非美元买家的购金成本；若金价同步下跌，需要检查实际利率或资金流出。"
        return 3, topic, path, "对照同一时段的美元指数和现货黄金，再检查实际收益率是否给出相反信号。"
    spot = _SPOT.search(title)
    if spot and _GOLD_ACTION.search(title[spot.start():]) and re.search(r"美元|盎司|现货黄金|国际金价|XAUUSD", title, re.I):
        if re.search(r"(?:美联储.{0,6}决议|议息|FOMC)(?:前|临近|在即)|(?:静待|等待|聚焦)(?:美联储|FOMC)", title, re.I):
            return (2, "议息前金价", "报道记录的是议息窗口的金价表现。会前波动可能反映仓位调整，决定公布和利率路径仍需分开观察。",
                    "以FOMC实际公布时间划分会前与会后，比较两段的金价、美元和两年期美债收益率。")
        return (2, "国际金价",
                "这是黄金本身的价格证据。美元和实际利率的同步变化有助于区分计价因素与黄金自身需求。",
                "核对报道所指的现货或期货合约、盘中价与收盘价，并观察该价位随后是否守住。")
    return None


def _utc_stamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return stamp.astimezone(UTC) if stamp.tzinfo else None


def flash_source(item: dict, *, cutoff: datetime) -> dict | None:
    """Return the article's attributable identity, independently of language or topic."""
    # GDELT DOC's seendate measures discovery, not article publication.
    if item.get("source_key") == "gdelt_news":
        return None
    published = _utc_stamp(item.get("published_at"))
    retrieved = _utc_stamp(item.get("fetched_at"))
    if published is None or not cutoff - timedelta(days=1) <= published <= cutoff or (retrieved and retrieved > cutoff):
        return None
    url = item.get("url") or ""
    try:
        link = urlsplit(url)
    except ValueError:
        return None
    domain = (item.get("domain") or "").lower().removeprefix("www.")
    publisher = next((label for host, label in _PUBLISHERS.items()
                      if domain == host or domain.endswith("." + host)), None)
    if not publisher or link.scheme not in {"http", "https"} or link.username or link.password or link.path in {"", "/"}:
        return None
    rss_article = link.hostname == "news.google.com" and link.path.startswith(("/rss/articles/", "/articles/"))
    if not rss_article and (link.hostname or "").removeprefix("www.") != domain:
        return None
    submitted_title = str(item.get("title") or "").strip()
    source_name = (item.get("raw_payload") or {}).get("publisher") or ""
    title = submitted_title.removesuffix(f" - {source_name}").strip() if source_name else submitted_title
    if not title:
        return None
    identity = item.get("news_item_id") or item.get("duplicate_key") or stable_news_item_id(
        source_key=item["source_key"], title=submitted_title, url=url,
    )
    return {
        "id": identity, "original_title": title, "published_at": published.isoformat(),
        "publisher": publisher, "url": url,
    }


def build_gold_flash_items(raw_items: list[dict], *, as_of: str) -> list[dict]:
    """Select up to eight distinct reports published within 24 hours of the research cutoff."""
    cutoff = _utc_stamp(as_of)
    if cutoff is None:
        raise ValueError("gold flash cutoff must include its UTC offset")
    candidates = []
    for item in raw_items:
        source = flash_source(item, cutoff=cutoff)
        if source is None:
            continue
        title = source.pop("original_title")
        analysis = _interpret(title)
        if analysis is None:
            continue
        priority, topic, interpretation, verification = analysis
        candidates.append((priority, source["published_at"], {
            **source, "title": title, "topic": topic, "analysis": interpretation, "verification": verification,
        }))
    selected: list[dict] = []
    seen_urls = set()
    seen_titles: list[tuple[str, list[str], str]] = []
    topic_counts: dict[str, int] = {}
    for _, _, card in sorted(candidates, key=lambda row: (row[0], row[1], row[2]["id"]), reverse=True):
        key = re.sub(r"[\W_]+", "", card["title"]).lower()
        quantities = re.findall(r"\d+(?:\.\d+)?", card["title"])
        topic = card["topic"]
        if topic_counts.get(topic, 0) >= 2 or card["url"] in seen_urls:
            continue
        if any(card["analysis"] == analysis and quantities == other_numbers
               and SequenceMatcher(None, key, other).ratio() >= 0.88
               for other, other_numbers, analysis in seen_titles):
            continue
        selected.append(card)
        seen_urls.add(card["url"])
        seen_titles.append((key, quantities, card["analysis"]))
        topic_counts[topic] = topic_counts.get(topic, 0) + 1
        if len(selected) == 8:
            break
    return selected
