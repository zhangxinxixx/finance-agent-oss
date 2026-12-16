"""Reading copy for Gold Policy closes with an unmeasured daily return."""

from datetime import datetime
from zoneinfo import ZoneInfo


def observed_close_markdown(report: dict, close_input: dict) -> str | None:
    """Describe frozen observations when the close could not establish a return or a trade."""
    if report["publication_status"] not in {"observe", "degraded"}:
        return None
    facts = {fact["fact_id"]: fact["value"] for section in report["sections"] for fact in section["facts"]}
    if facts.get("attribution.price_move") != "unavailable" or facts.get("strategy.status") not in {"unavailable", "NO_TRADE"}:
        return None

    def beijing(value: str) -> str:
        return datetime.fromisoformat(value).astimezone(ZoneInfo("Asia/Shanghai")).strftime("%m 月 %d 日 %H:%M")

    feature = close_input["current_feature"]
    spot = feature["xauusd_spot"]
    lines = ["## 日结判断", f"截至北京时间 {beijing(close_input['decision_as_of'])}，本期维持观望。"]
    if spot["value"] is not None and spot["quality_status"] in {"accepted", "observe"}:
        five_minute = any(r["source"] == "twelvedata_xauusd_5m" for r in spot["source_refs"])
        observation = "Twelve Data 的黄金现货 5 分钟 K 线收于" if five_minute else "黄金现货记录价为"
        lag = "这笔报价已过时，仅作当时行情记录。" if spot.get("freshness_status") == "stale" else ""
        lines.append(f"北京时间 {beijing(spot['as_of'])}，{observation} **{spot['value']:,.2f} 美元/盎司**。{lag}")
    lines.append("本期缺少同口径的收盘对照，日涨跌幅留空。")

    yields = []
    positive_real_yield = False
    for key, label in (("us02y", "美国 2 年期国债"), ("us10y", "美国 10 年期国债"),
                       ("us30y", "美国 30 年期国债"), ("real10y_direct", "美国 10 年期实际利率")):
        rate = feature.get(key)
        if rate and rate["value"] is not None and rate["quality_status"] == "accepted" and rate["freshness_status"] == "fresh":
            yields.append(f"| {label} | {rate['value']:.2f}% | {rate['as_of'][:10]} |")
            if key == "real10y_direct":
                positive_real_yield = rate["value"] > 0
    if yields:
        lines.extend(["## 利率背景", "\n".join(["| 指标 | 收益率 | 观测日 |", "|---|---:|---|", *yields])])
        if positive_real_yield:
            lines.append("10 年期实际收益率仍为正。持有无息黄金要放弃这部分债券收益。下一步看实际利率回落时，金价能否同步走高并守住涨幅。")
    options = close_input.get("options_regime")
    if options and options.get("underlying_price_source") == "pg62_futures_settlement" and options.get("underlying_price") is not None:
        phase = {"PRELIMINARY": "初版", "FINAL": "终版"}.get(options.get("settlement_status"), "")
        lines.extend(["## 黄金期货结算",
                      f"CME {options['trade_date']} {phase}公报所列的黄金期货结算价为 **{options['underlying_price']:,.2f} 美元/盎司**。"
                      "期货与现货分别计价，现货关键位需用同期现货行情检验。"])
    return "\n\n".join(lines)
