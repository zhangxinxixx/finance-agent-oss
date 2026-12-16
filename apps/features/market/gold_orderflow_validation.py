"""Read the finite gold study's reported out-of-sample OFI diagnostics."""

from datetime import UTC, datetime
from sys import float_info


_HORIZONS = (1, 5, 15)
_MARKETS = (
    ("spot", "bitfinex_xaut_usd", "现货 Bitfinex XAUT/USD"),
    ("spot", "coinbase_paxg_usd", "现货 Coinbase PAXG/USD"),
    ("spot", "kraken_paxg_usd", "现货 Kraken PAXG/USD"),
    ("linear_perpetual", "bybit_xauusdt", "线性永续 Bybit XAUUSDT"),
    ("linear_perpetual", "binance_xauusdt", "线性永续 Binance XAUUSDT"),
)
_REASSESS = (
    "待完整的分钟订单流失衡（OFI）记录与连续的 OANDA:XAUUSD 分钟收盘价配对，"
    "单个市场在相应期限有至少 30 个训练样本和 10 个互不重叠的测试区间后，新报告会重新评估。"
)


def _field(data, *path):
    for key in path:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def _utc(value):
    if isinstance(value, str):
        try:
            stamp = datetime.fromisoformat(value)
            if stamp.tzinfo is not None:
                return stamp.astimezone(UTC)
        except (ValueError, OverflowError):
            pass
    return None


def _count(value):
    return type(value) is int and value >= 0


def _finite_nonnegative(value):
    return type(value) in (int, float) and 0 <= value <= float_info.max


def _reading(status, headline, detail, report_as_of=None, horizons=None):
    return {
        "status": status,
        "headline": headline,
        "detail": detail,
        "report_as_of": report_as_of,
        "horizons": [] if horizons is None else horizons,
    }


def _market_score(block, minutes, closes, start, end, generated):
    signal = _field(block, "signals", "ofi_base")
    if not isinstance(signal, dict):
        return "missing", "缺少该期限的 OFI 结果"
    pairs, cutoff = block.get("reference_pairs"), block.get("test_start_epoch")
    n, train, test = (signal.get(key) for key in ("n", "train_n", "test_n"))
    if not (all(_count(v) for v in (pairs, n, train, test)) and train + test <= n <= pairs <= max(0, closes - minutes)):
        return "missing", "配对数或训练、测试样本数缺失或不一致"
    split = pairs * 7 // 10  # The producer splits the matched timestamps before filtering on OFI.
    if train > split or test > pairs - split:
        return "missing", "样本数超过报告按时间划分的训练或测试配对数"
    train_closes = train + minutes if train else 0
    test_closes = 1 + test * minutes if test else 0
    if train_closes + test_closes > closes:
        return "missing", "参考收盘价不足以覆盖报告中的训练和测试区间"
    # Test intervals are disjoint. Even the earliest possible final label must already have closed.
    if pairs:
        if (
            not _count(cutoff)
            or cutoff % 60
            or not start <= cutoff <= end
            or (train and start + (train + minutes) * 60 > cutoff)
            or cutoff + max(1, test) * minutes * 60 > min(generated, end + minutes * 60)
        ):
            return "missing", "样本数与测试区间的时间不符"
    elif cutoff is not None:
        return "missing", "零个参考配对却带有测试起点"

    counts = f"配对 {n}、训练 {train}、测试 {test}"
    state = signal.get("status")
    model, baseline = signal.get("model_rmse_bps"), signal.get("baseline_rmse_bps")
    if train < 30 or test < 10:
        if state == "insufficient_samples" and model is None and baseline is None:
            return "short", f"{counts}，未达到样本门槛"
        return "missing", f"{counts}，报告结果与样本门槛不一致"
    if state == "constant_training_feature" and model is None and _finite_nonnegative(baseline):
        return "constant", f"{counts}，样本达标，但训练期 OFI 无变化，只有基准 RMSE {baseline:.4g} bp"
    if state != "evaluated" or not all(_finite_nonnegative(v) for v in (model, baseline)):
        return "missing", f"{counts}，样本达标，但缺少有效的样本外误差比较"
    relation = "低于" if model < baseline else "等于" if model == baseline else "高于"
    model_text, baseline_text = f"{model:.4g}", f"{baseline:.4g}"
    if model != baseline and model_text == baseline_text:
        model_text, baseline_text = str(model), str(baseline)
    return (
        "lower" if model < baseline else "not_lower",
        f"{counts}，样本达标。样本外 RMSE {model_text} bp，{relation}训练均值基准 {baseline_text} bp",
    )


def _conclusion(states):
    if "lower" in states:
        return "evaluated", "有市场的 OFI 模型误差低于基准"
    if "not_lower" in states:
        return "evaluated", "已评估市场的 OFI 模型误差均未低于基准"
    if "constant" in states:
        return "insufficient", "有市场样本达标，但训练期 OFI 无变化"
    if "short" in states:
        return "insufficient", "可核实的 OFI 样本尚未达标"
    return "unavailable", "缺少可核实的 OFI 评估记录"


def forecast_reading(report, *, start: int, end: int, as_of: float) -> dict:
    """Interpret a report for the caller's exact study window as known at as_of (epoch seconds)."""
    opened, closed, generated = (_utc(_field(report, key)) for key in ("start_utc", "end_utc", "generated_at"))
    if (
        opened is None
        or closed is None
        or not (_count(start) and _count(end) and start < end)
        or opened.timestamp() != start
        or closed.timestamp() != end
        or _field(report, "target") != "OANDA:XAUUSD"
    ):
        return _reading(
            "unavailable",
            "缺少本研究的 XAUUSD 报告",
            "待取得起止时间与本次研究一致、参考品种为 OANDA:XAUUSD 的报告，才能评估 1、5、15 分钟预测。",
        )
    if generated is None or not _finite_nonnegative(as_of) or not start <= generated.timestamp() <= as_of:
        return _reading(
            "unavailable",
            "报告时间无法核实",
            "评估 1、5、15 分钟预测需要带时区的报告生成时间，且应在研究开始至查询时点之间。",
        )
    stamp = generated.isoformat()
    closes = report.get("forward_label_reference_closes")
    # The producer admits the 15-minute reference tail beyond the last order-flow minute.
    possible_closes = (min(end + 15 * 60, generated.timestamp()) - start) // 60 + 1
    if not _count(closes) or closes > possible_closes:
        return _reading(
            "unavailable",
            "参考收盘价数量无法核实",
            "待报告给出研究时段内有效的 XAUUSD 分钟收盘价数量，才能评估 1、5、15 分钟预测。",
            stamp,
        )
    if closes == 0:
        return _reading(
            "no_reference",
            "本研究尚不能用订单流判断 XAUUSD 涨跌",
            "报告记录了 0 个 OANDA:XAUUSD 分钟收盘价，尚无法验证 1、5、15 分钟预测。" + _REASSESS,
            stamp,
            [
                {
                    "minutes": h,
                    "label": "无参考收益样本",
                    "detail": f"计算一次 {h} 分钟未来收益需要连续 {h + 1} 个参考收盘价，当前可配对样本为 0。",
                }
                for h in _HORIZONS
            ],
        )

    horizons, all_states = [], set()
    for h in _HORIZONS:
        details, states = [], set()
        for group, key, name in _MARKETS:
            block = _field(report, "markets_by_type", group, key, "xauusd_forward", str(h))
            state, detail = _market_score(block, h, closes, start, end, generated.timestamp())
            states.add(state)
            details.append(f"{name}，{detail}。")
        _, label = _conclusion(states)
        horizons.append({"minutes": h, "label": label, "detail": "\n".join(details)})
        all_states.update(states)

    status, headline = _conclusion(all_states)
    if status == "evaluated":
        detail = (
            "报告逐市场检验分钟订单流失衡（OFI）对 XAUUSD 未来收益的预测能力。"
            "每个期限须有至少 30 个训练样本和 10 个互不重叠的测试区间。"
            "基准预测取训练期平均收益，样本外均方根误差（RMSE）以基点计，越低越好。"
        )
        detail += (
            "误差较低的市场和期限仍待独立窗口复核，目前无法据此预测涨跌。"
            if "lower" in all_states
            else "已完成的比较未显示误差改善，本窗口不支持用 OFI 预测 XAUUSD 涨跌，后续须在独立窗口重新评估。"
        )
    elif status == "insufficient":
        detail = "当前无法用 OFI 验证 1、5、15 分钟预测。" + _REASSESS
        if "constant" in all_states:
            detail += "训练期还需要观测到 OFI 变化。"
    else:
        detail = "当前无法验证 1、5、15 分钟预测。待报告提供可核实的逐市场样本记录与对应的样本外评估，再行判断。"
    return _reading(status, headline, detail, stamp, horizons)
