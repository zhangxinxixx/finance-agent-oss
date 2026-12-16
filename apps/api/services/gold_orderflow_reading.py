"""Present one common window of published minute facts; no collection or model fitting."""

import hashlib
import json
import math
import time
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path

from apps.features.market.gold_orderflow_validation import forecast_reading
from apps.worker.gold_spot_store import MARKETS, REFERENCE, connect, read_manifest, utc


MINUTES = 5
HISTORY_MINUTES = 60
UNITS = {
    "XAUT/USD": ("XAUT", "USD"),
    "PAXG-USD": ("PAXG", "USD"),
    "PAXG/USD": ("PAXG", "USD"),
    "XAUUSDT": ("XAU", "USDT"),
}
VENUE_NAMES = {
    "bitfinex": "Bitfinex",
    "coinbase": "Coinbase",
    "kraken": "Kraken",
    "bybit": "Bybit",
    "binance": "Binance",
}
GROUP_NAMES = {"spot": "代币现货", "linear_perpetual": "永续合约"}
SIDE = {"buy": "买入", "sell": "卖出"}


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


@dataclass
class VenueWindow:
    market: str
    name: str
    group: str
    minutes: int
    reason: str | None = None
    segment: str | None = None
    side: str | None = None
    trades: int | None = None
    buy: float | None = None
    sell: float | None = None
    net_fraction: float | None = None
    ofi: float | None = None
    mid_change_bps: float | None = None
    absorption: dict | None = None


def _metrics(row):
    try:
        data = json.loads(row["metrics"])
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def _valid_flow(bar, market):
    count, buy, sell = (bar.get(k) for k in ("trade_count", "buy_base", "sell_base"))
    return (
        bar.get("market") == market
        and type(count) is int
        and count >= 0
        and all(_finite(v) and v >= 0 for v in (buy, sell))
        and (count == 0) == (buy + sell == 0)
    )


def _side(count, buy, sell):
    if count == 0:
        return "quiet"
    if math.isclose(buy, sell, rel_tol=1e-12):
        return "balanced"
    return "buy" if buy > sell else "sell"


def _minute_point(market, row):
    bar = row["bar"]
    if bar.get("market") != market:
        return None
    mid, obi, origin = (bar.get(k) for k in ("mid", "obi", "book_start_received_at"))
    point = dict(
        mid=mid if _finite(mid) and mid > 0 else None,
        obi=obi if _finite(obi) and -1 <= obi <= 1 else None,
        segment=f"{row['segment']}:{origin}" if _finite(origin) else None,
        state="unavailable",
        buy=None,
        sell=None,
        delta=None,
        trades=None,
        pressure=None,
    )
    if _valid_flow(bar, market):
        buy, sell, count = bar["buy_base"], bar["sell_base"], bar["trade_count"]
        delta = buy - sell
        point.update(
            state=_side(count, buy, sell),
            buy=buy,
            sell=sell,
            delta=delta,
            trades=count,
            pressure=delta / (buy + sell) if count else None,
        )
    return point


def _chart_note(row):
    if row.reason:
        return f"{row.name} 最近五分钟缺少可比较的成交窗口。{row.reason}。"
    if row.side == "quiet":
        flow = "未观察到主动成交"
    elif row.side == "balanced":
        flow = "主动买量与卖量相等"
    else:
        flow = f"主动{SIDE[row.side]}量占优"
    if row.mid_change_bps is None:
        return f"{row.name} 近五分钟{flow}。缺少同一盘口段的起止报价。"
    move = (
        f"{'上移' if row.mid_change_bps > 0 else '下移'} {abs(row.mid_change_bps):.3g} bp"
        if row.mid_change_bps
        else "持平"
    )
    return f"{row.name} 近五分钟{flow}，中间价同期{move}。"


def _venue(records, market, group, start, end):
    window = [r for r in records if r["end"] > start]
    venue = VenueWindow(market, VENUE_NAMES[market.split("_")[0]], group, len(window))
    if [r["end"] for r in window] != list(range(start + 60, end + 1, 60)):
        venue.reason = "完整分钟有缺口"
        return venue
    if len({r["segment"] for r in window}) != 1:
        venue.reason = "窗口跨越重连"
        return venue
    venue.segment = window[0]["segment"]
    bars = [r["bar"] for r in window]
    if not all(_valid_flow(bar, market) for bar in bars):
        venue.reason = "主动成交量未核实"
        return venue
    venue.buy = math.fsum(b["buy_base"] for b in bars)
    venue.sell = math.fsum(b["sell_base"] for b in bars)
    venue.trades = sum(b["trade_count"] for b in bars)
    venue.side = _side(venue.trades, venue.buy, venue.sell)
    if venue.trades:
        venue.net_fraction = (venue.buy - venue.sell) / (venue.buy + venue.sell)

    book_origin = bars[0].get("book_start_received_at")
    if not _finite(book_origin) or any(b.get("book_start_received_at") != book_origin for b in bars):
        return venue
    if all(_finite(b.get("ofi_base")) for b in bars) and any(b.get("book_transitions") for b in bars):
        venue.ofi = math.fsum(b["ofi_base"] for b in bars)
    # Five one-minute returns require the quote at the opening boundary as well.
    if records[0]["end"] == start and records[0]["segment"] == venue.segment:
        before = records[0]["bar"]
        p0, p1 = before.get("mid"), bars[-1].get("mid")
        if (
            before.get("market") == market
            and before.get("book_start_received_at") == book_origin
            and all(_finite(p) and p > 0 for p in (p0, p1))
        ):
            venue.mid_change_bps = 10000 * (p1 - p0) / p0

    if venue.side in SIDE:
        passive = "passive_ask" if venue.side == "buy" else "passive_bid"
        for row, bar in reversed(list(zip(window, bars))):
            obs = bar.get(passive)
            if not isinstance(obs, dict):
                continue
            fraction, matched = obs.get("absorption_fraction"), obs.get("matched_aggressor_base")
            if _finite(fraction) and 0 < fraction <= 1 and _finite(matched) and matched > 0:
                venue.absorption = dict(minute_end=utc(row["end"]), fraction=fraction, matched_base=matched)
                break
    return venue


def _book_response(rows):
    observations, aligned = {}, []
    for r in rows:
        if r.mid_change_bps is None:
            continue
        phrase = None
        if r.side == "quiet" and r.mid_change_bps != 0:
            move = "上移" if r.mid_change_bps > 0 else "下移"
            phrase = f"没有成交记录，中间价仍然{move}"
        if r.side in SIDE:
            buying = r.side == "buy"
            direction = 1 if buying else -1
            move = "上涨" if buying else "下跌"
            if direction * r.mid_change_bps <= 0:
                phrase = f"的主动{SIDE[r.side]}量较大，但中间价没有{move}"
            elif r.ofi is not None and direction * r.ofi > 0:
                aligned.append(r.name)
                book = "买方" if buying else "卖方"
                phrase = f"的最优档盘口变化偏向{book}，中间价{move}"
            elif r.ofi is not None and direction * r.ofi < 0:
                book = "卖方" if buying else "买方"
                phrase = f"的中间价{move}，最优档盘口变化却偏向{book}"
        if phrase:
            observations.setdefault(phrase, []).append(r.name)
    if observations:
        return "。".join(f"{'、'.join(names)} {phrase}" for phrase, names in observations.items()) + "。", aligned
    if any(r.side in SIDE for r in rows):
        return "盘口和中间价尚未共同印证净主动成交方向。", []
    return "没有可用于核对价格反应的净主动成交方向。", []


def _group(kind, rows):
    rows = [r for r in rows if r.group == kind]
    valid = [r for r in rows if r.side is not None]
    sides = {s: [r.name for r in valid if r.side == s] for s in ("buy", "sell", "balanced", "quiet")}
    clauses = [
        f"{'、'.join(sides[s])} {phrase}"
        for s, phrase in (
            ("buy", "主动买入量较大"),
            ("sell", "主动卖出量较大"),
            ("balanced", "主动买卖量相等"),
            ("quiet", "未见成交"),
        )
        if sides[s]
    ]
    missing = [r.name for r in rows if r.side is None]
    if missing:
        clauses.append(f"{'、'.join(missing)} 的五分钟窗口未核实")
    if sides["buy"] and sides["sell"]:
        state, verdict = "mixed", "买卖方向分化"
    elif len(valid) < len(rows):
        state, verdict = "partial", "覆盖不完整"
    elif sides["buy"] or sides["sell"]:
        s = "buy" if sides["buy"] else "sell"
        n = len(sides[s])
        state, verdict = (s if n >= 2 else "single"), f"{n} 家净主动{SIDE[s]}"
    elif len(sides["quiet"]) == len(rows):
        state, verdict = "quiet", "未见主动成交"
    else:
        state, verdict = "balanced", "主动买卖净额为零"
    example = max((r for r in valid if r.absorption), key=lambda r: r.absorption["minute_end"], default=None)
    absorption = None
    if example:
        passive, move = ("卖", "上涨") if example.side == "buy" else ("买", "下跌")
        absorption = f"{example.name} 出现局部承接迹象。部分主动{SIDE[example.side]}成交后，同价{passive}盘补量，中间价未继续{move}。"
    trade_count = sum(r.trades for r in valid) if valid else None
    detail = "，".join(clauses) + "。"
    if trade_count is not None and trade_count > 0:
        detail += f"已覆盖场所共 {trade_count:,} 条成交记录。"
    response, aligned = _book_response(valid)
    directional = [r for r in valid if r.side in SIDE]
    thin_evidence = None
    if directional and all(r.trades == 1 for r in directional):
        thin_evidence = f"{'、'.join(r.name for r in directional)} 的方向判断仅有单笔成交支撑，持续性仍待验证。"
    return dict(
        group=kind,
        label=GROUP_NAMES[kind],
        state=state,
        verdict=verdict,
        detail=detail,
        response=response,
        aligned_venues=aligned,
        thin_evidence=thin_evidence,
        absorption=absorption,
        covered=len(valid),
        expected=len(rows),
    )


def _conclusion(spot, perp):
    a, b = spot["state"], perp["state"]
    if a in SIDE and b in SIDE:
        if a == b:
            aligned = spot["aligned_venues"] + perp["aligned_venues"]
            meaning = (
                f"{'、'.join(aligned)} 的中间价和盘口同步{'向上' if a == 'buy' else '向下'}，这段价格变化有实际成交印证。"
                if spot["aligned_venues"] and perp["aligned_venues"]
                else "两类市场都有同向成交，价格与盘口的同步响应尚未在两类市场同时得到印证。"
            )
            return (
                f"现货与永续均有多家净主动{SIDE[a]}",
                meaning,
                f"下一窗口若仍有主动{SIDE[a]}，但中间价不再跟随，重点检查成交价位是否有对手方补单。",
            )
        return (
            f"代币现货净{SIDE[a]}，永续净{SIDE[b]}",
            f"代币现货的主动成交与永续相反，把永续的{SIDE[b]}压力外推到黄金现货缺少依据。",
            "若两类市场在下一窗口重新同向，系统会核对中间价和盘口是否也随成交方向移动。",
        )
    if a in SIDE or b in SIDE:
        leader, other = (spot, perp) if a in SIDE else (perp, spot)
        side = SIDE[leader["state"]]
        markets = "两个永续市场" if leader is perp else "多家代币现货市场"
        return (
            f"{markets}净主动{side}，{other['label']}尚未确认",
            f"这段{side}压力在{leader['label']}有成交依据。把它当作黄金整体方向，仍缺另一类市场的确认。",
            f"若{leader['label']}方向延续，且{other['label']}也有至少两家净主动{side}、没有反向场所，系统会重新评估跨市场跟随。",
        )
    if a == b == "mixed":
        return (
            "代币现货与永续内部都出现买卖分歧",
            "单个交易所的买盘或卖盘无法代表这段黄金相关市场的共同方向。",
            "下一窗口会分别核对现货和永续。若组内至少两家出现同向主动成交且没有反向场所，再核对两类市场是否同步。",
        )
    if a == "mixed" or b == "mixed":
        mixed = spot if a == "mixed" else perp
        return (
            f"{mixed['label']}成交分化，跨市场方向未形成",
            "至少两家场所出现相反的净主动成交，按单一交易所判断会遗漏另一侧成交。",
            "若相反方向的成交消失、同向成交扩展到更多场所，系统会重新评估跨市场方向。",
        )
    if a == b == "quiet":
        return (
            "五个市场在这五分钟都未见成交",
            "可见挂单仍可能移动，目前没有主动买卖可用来解释价格变化。",
            "等新的主动成交出现，再检验盘口是否跟随，或在成交价位持续补量。",
        )
    return (
        "尚未观察到跨市场的一致主动买卖",
        "当前完整窗口里的成交不足以确认共同买压或卖压。",
        "下一窗口需要看到更多独立场所出现同向成交，并核对各自的中间价。",
    )


def _reference_window(db, anchor, as_of, study_start):
    start = anchor - MINUTES * 60
    bars = db.execute(
        "SELECT end,close FROM reference_bar WHERE ticker=? AND end BETWEEN ? AND ? "
        "AND received<=? AND end+delay_seconds<=received ORDER BY end",
        (REFERENCE, max(study_start, start), anchor, as_of),
    ).fetchall()
    count = sum(_finite(r["close"]) and r["close"] > 0 for r in bars)
    move = None
    if count == MINUTES + 1 and [r["end"] for r in bars] == list(range(start, anchor + 1, 60)):
        first, last = bars[0]["close"], bars[-1]["close"]
        move = 10000 * (last - first) / first
        change = f"{'上涨' if move > 0 else '下跌'} {abs(move):.3g} bp" if move else "持平"
        text = f"OANDA 的 XAUUSD 在同一窗口{change}，从 {first:.10g} 到 {last:.10g}。"
    elif count:
        text = f"同一窗口的 XAUUSD 参考收盘只核实了 {count}/{MINUTES + 1} 根，完整窗口需要连续收盘价。"
    else:
        text = "同一窗口还没有 XAUUSD 参考收盘。"
    return dict(ticker=REFERENCE, observed=count, required=MINUTES + 1, change_bps=move, detail=text)


def _market_windows(db, anchor, study_start):
    first = max(study_start + 60, anchor - (HISTORY_MINUTES - 1) * 60)
    times = list(range(first, anchor + 1, 60))
    history = {"times": times, "venues": []}
    markets = []
    for market, (group, symbol) in MARKETS.items():
        records = [
            {"end": row["end"], "segment": row["segment"], "bar": _metrics(row)}
            for row in db.execute(
                "SELECT end,segment,metrics FROM minute WHERE market=? AND complete=1 AND end BETWEEN ? AND ? ORDER BY end",
                (market, first, anchor),
            )
        ]
        window_start = anchor - MINUTES * 60
        venue = _venue([row for row in records if row["end"] >= window_start], market, group, window_start, anchor)
        markets.append(venue)
        points = {row["end"]: _minute_point(market, row) for row in records}
        base, quote = UNITS[symbol]
        history["venues"].append(
            dict(
                market=market,
                name=venue.name,
                symbol=symbol,
                group=group,
                base=base,
                quote=quote,
                points=[points.get(stamp) for stamp in times],
            )
        )
    return markets, history


def study_reading(root: Path, *, as_of: float | None = None):
    now = time.time() if as_of is None else as_of
    cfg = read_manifest(root)
    cap = int(min(now, cfg["end"]) // 60) * 60
    markets = []
    history = {"times": [], "venues": []}
    anchor = None
    reference = None
    has_db = (root / "study.sqlite").is_file()
    if has_db:
        with closing(connect(root, readonly=True)) as db:
            db.execute("BEGIN")
            ends = [
                db.execute(
                    "SELECT max(end) FROM minute WHERE market=? AND complete=1 AND end>? AND end<=?",
                    (market, cfg["start"], cap),
                ).fetchone()[0]
                for market in MARKETS
            ]
            anchor = max((t for t in ends if t is not None), default=None)
            if anchor is not None:
                markets, history = _market_windows(db, anchor, cfg["start"])
                reference = _reference_window(db, anchor, now, cfg["start"])
    groups = [_group(kind, markets) for kind in GROUP_NAMES] if markets else []
    available = sum(r.side is not None for r in markets)
    if not available:
        state = "waiting" if has_db else "missing"
        headline = "暂时无法判读这五分钟的主动买卖"
        meaning = "尚未取得同一市场连续五个完整分钟的可核实成交。" if has_db else "当前读服务尚未取得研究的分钟记录。"
        watch = "等连续成交窗口到齐，系统会重新核对买卖方向、盘口变化与价格反应。"
    else:
        state = "current" if available == len(MARKETS) else "partial"
        headline, meaning, watch = _conclusion(*groups)
        meaning += "".join(g["thin_evidence"] for g in groups if g["thin_evidence"])
    if now >= cfg["end"]:
        state = "ended"
        watch = "研究窗口已结束。以下判断以最后可核验的窗口和已发布的前向检验为准。"
    elif anchor is not None and cap - anchor >= 120:
        state = "stale"
        headline = "订单流窗口停更，当前买卖方向待确认"
        meaning = "下面保留最后一个可核验窗口的观察。"
        watch = "恢复后需要新的连续五分钟成交，才能重新判读当前盘面。"
    report_error = False
    try:
        report = json.loads((root / "report.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        report = None
    except (OSError, ValueError):
        report = None
        # Keep the independently published minute reading available and identify the failed input.
        report_error = True
    validation = forecast_reading(report, start=cfg["start"], end=cfg["end"], as_of=now)
    if report_error:
        validation["detail"] = "阶段报告读取失败，当前无法核验各预测期限的样本外结果。"
    evidence = [{**asdict(r), "chart_note": _chart_note(r)} for r in markets]
    identity = [
        cfg["study_id"],
        anchor,
        state,
        headline,
        meaning,
        watch,
        groups,
        evidence,
        reference,
        validation,
        history,
    ]
    digest = hashlib.sha256(json.dumps(identity, sort_keys=True, allow_nan=False).encode()).hexdigest()[:20]
    return dict(
        study_id=cfg["study_id"],
        snapshot_id=digest,
        start_utc=utc(cfg["start"]),
        end_utc=utc(cfg["end"]),
        as_of_utc=utc(now),
        window_start_utc=utc(max(cfg["start"], anchor - MINUTES * 60)) if anchor else None,
        window_end_utc=utc(anchor) if anchor else None,
        state=state,
        headline=headline,
        meaning=meaning,
        watch=watch,
        groups=groups,
        markets=evidence,
        history=history,
        reference=reference,
        validation=validation,
        execution_allowed=False,
    )
