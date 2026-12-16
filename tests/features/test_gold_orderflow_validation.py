from datetime import UTC, datetime

import pytest

from apps.features.market.gold_orderflow_validation import forecast_reading


START = int(datetime(2026, 11, 28, 7, 20, tzinfo=UTC).timestamp())
END = START + 30 * 86400
AS_OF = START + 86400


def iso(epoch):
    return datetime.fromtimestamp(epoch, UTC).isoformat()


def report(**updates):
    return {
        "target": "OANDA:XAUUSD",
        "start_utc": iso(START),
        "end_utc": iso(END),
        "generated_at": iso(AS_OF),
        "forward_label_reference_closes": 1300,
        "markets_by_type": {"spot": {}, "linear_perpetual": {}},
        **updates,
    }


def block(**updates):
    return {
        "reference_pairs": 1000,
        "test_start_epoch": START + 701 * 60,
        "signals": {
            "ofi_base": {
                "status": "evaluated",
                "n": 45,
                "train_n": 30,
                "test_n": 10,
                "model_rmse_bps": 1.25,
                "baseline_rmse_bps": 1.5,
                **updates,
            }
        },
    }


def add(data, group, market, horizons):
    data["markets_by_type"].setdefault(group, {})[market] = {"xauusd_forward": horizons}


def read(data, *, as_of=AS_OF):
    return forecast_reading(data, start=START, end=END, as_of=as_of)


def test_reads_exact_known_groups_per_horizon_and_preserves_independent_results():
    data = report()
    add(data, "spot", "bitfinex_xaut_usd", {"1": block(), "5": block(model_rmse_bps=2)})
    add(data, "spot", "coinbase_paxg_usd", {"1": block(model_rmse_bps=1.5)})
    add(data, "spot", "kraken_paxg_usd", {"1": block(model_rmse_bps=2, train_n=34, test_n=11)})
    add(data, "linear_perpetual", "bybit_xauusdt", {"1": block(model_rmse_bps=None)})
    add(data, "linear_perpetual", "binance_xauusdt", {"1": block(model_rmse_bps=0)})

    result = read(data)
    assert set(result) == {"status", "headline", "detail", "report_as_of", "horizons"}
    assert result["status"] == "evaluated"
    assert result["report_as_of"] == iso(AS_OF)
    assert "独立窗口" in result["detail"]
    assert [h["minutes"] for h in result["horizons"]] == [1, 5, 15]
    minute, five, fifteen = result["horizons"]
    assert all(set(h) == {"minutes", "label", "detail"} for h in result["horizons"])
    lines = minute["detail"].splitlines()
    assert len(lines) == 5
    assert "现货 Bitfinex XAUT/USD" in lines[0] and "配对 45、训练 30、测试 10" in lines[0]
    assert "1.25 bp，低于训练均值基准 1.5 bp" in lines[0]
    assert "现货 Coinbase PAXG/USD" in lines[1] and "等于" in lines[1]
    assert "现货 Kraken PAXG/USD" in lines[2] and "训练 34、测试 11" in lines[2] and "高于" in lines[2]
    assert "线性永续 Bybit XAUUSDT" in lines[3] and "缺少有效" in lines[3]
    assert "线性永续 Binance XAUUSDT" in lines[4] and "0 bp，低于" in lines[4]
    assert "未低于" in five["label"]
    assert "缺少" in fifteen["label"]


def test_no_improvement_and_equal_zero_baseline_do_not_support_prediction():
    data = report()
    add(data, "spot", "kraken_paxg_usd", {"5": block(model_rmse_bps=0, baseline_rmse_bps=0, pearson=1.0)})
    result = read(data)
    assert result["status"] == "evaluated"
    assert "不支持" in result["detail"]
    assert "等于训练均值基准 0 bp" in result["horizons"][1]["detail"]


def test_close_errors_compare_unrounded_values_and_remain_distinguishable():
    data = report()
    add(data, "spot", "kraken_paxg_usd", {"5": block(model_rmse_bps=1.00001, baseline_rmse_bps=1.00002)})
    assert "1.00001 bp，低于训练均值基准 1.00002 bp" in read(data)["horizons"][1]["detail"]


def test_missing_reference_is_distinct_from_missing_counts_and_no_paired_labels():
    result = read(report(forward_label_reference_closes=0))
    assert result["status"] == "no_reference"
    assert result["report_as_of"] == iso(AS_OF)
    assert "30 个训练样本" in result["detail"] and "10 个互不重叠" in result["detail"]
    for row in result["horizons"]:
        assert f"连续 {row['minutes'] + 1} 个参考收盘价" in row["detail"]

    data = report(forward_label_reference_closes=1)
    empty = block(status="insufficient_samples", n=0, train_n=0, test_n=0, model_rmse_bps=None, baseline_rmse_bps=None)
    empty.update(reference_pairs=0, test_start_epoch=None)
    add(data, "spot", "bitfinex_xaut_usd", {"15": empty})
    result = read(data)
    assert result["status"] == "insufficient"
    assert "配对 0、训练 0、测试 0" in result["horizons"][2]["detail"]

    del data["forward_label_reference_closes"]
    assert read(data)["status"] == "unavailable"


def test_short_markets_do_not_pool_samples_or_use_another_signal_or_comparison():
    data = report()
    short = block(status="insufficient_samples", train_n=29, model_rmse_bps=None, baseline_rmse_bps=None, pearson=1)
    short["signals"]["delta_base"] = block()["signals"]["ofi_base"]
    add(data, "spot", "coinbase_paxg_usd", {"1": short})
    add(data, "linear_perpetual", "bybit_xauusdt", {"1": short})
    for group, key in (("dated_futures", "GOL"), ("spot", "bybit_xauusdt"), ("linear_perpetual", "other")):
        add(data, group, key, {"1": block()})
    data["same_minute_spot_comparison"] = {"markets": {"coinbase_paxg_usd": {"xauusd_forward": {"1": block()}}}}
    data["price_lead_lag"] = {"pairs": [{"pearson": 1}]}
    result = read(data)
    assert result["status"] == "insufficient"
    assert result["horizons"][0]["detail"].count("训练 29、测试 10") == 2
    assert "低于基准" not in result["headline"]


def test_constant_training_ofi_honors_sample_gate_but_supplies_no_model_score():
    data = report()
    add(data, "spot", "kraken_paxg_usd", {"15": block(status="constant_training_feature", model_rmse_bps=None)})
    result = read(data)
    assert result["status"] == "insufficient"
    assert "样本达标，但训练期 OFI 无变化" in result["horizons"][2]["detail"]
    assert "训练期还需要观测到 OFI 变化" in result["detail"]


@pytest.mark.parametrize(
    "updates",
    [
        {"target": "COMEX:GC1!"},
        {"start_utc": iso(START - 60)},
        {"end_utc": iso(END + 60)},
        {"end_utc": "undefined"},
        {"generated_at": iso(AS_OF + 1)},
        {"generated_at": iso(START - 1)},
        {"generated_at": "2026-11-28T07:30:00"},
        {"generated_at": None},
    ],
)
def test_wrong_report_identity_or_time_is_unavailable(updates):
    result = read(report(**updates))
    assert result["status"] == "unavailable"
    assert result["report_as_of"] is None


def test_missing_report_and_nonfinite_query_time():
    assert read(None)["status"] == "unavailable"
    assert read(report(), as_of=float("inf"))["status"] == "unavailable"
    assert read(report(), as_of=float("nan"))["status"] == "unavailable"


def test_offsets_normalize_to_utc_and_final_report_allows_reference_tail():
    epoch = END + 16 * 60
    data = report(generated_at="2026-12-28T15:36:00+08:00", forward_label_reference_closes=(END - START) // 60 + 16)
    last = block()
    last.update(reference_pairs=440, test_start_epoch=END - 9 * 15 * 60)
    add(data, "spot", "kraken_paxg_usd", {"15": last})
    result = read(data, as_of=epoch)
    assert result["status"] == "evaluated"
    assert result["report_as_of"] == iso(epoch)


@pytest.mark.parametrize("closes", [None, False, "0", -1, 0.5, 2000])
def test_reference_count_must_be_an_observable_minute_count(closes):
    assert read(report(forward_label_reference_closes=closes))["status"] == "unavailable"


@pytest.mark.parametrize(
    "updates",
    [
        {"n": None},
        {"n": 39},
        {"n": 1001},
        {"train_n": True},
        {"train_n": "30"},
        {"test_n": -1},
        {"train_n": 29},
        {"test_n": 9},
        {"status": "unknown"},
        {"status": "insufficient_samples"},
        {"model_rmse_bps": False},
        {"model_rmse_bps": -1},
        {"model_rmse_bps": "1.0"},
        {"baseline_rmse_bps": float("nan")},
        {"baseline_rmse_bps": float("inf")},
        {"baseline_rmse_bps": None},
    ],
)
def test_malformed_evaluations_are_not_promoted(updates):
    data = report()
    add(data, "spot", "coinbase_paxg_usd", {"1": block(**updates)})
    assert read(data)["status"] == "unavailable"


@pytest.mark.parametrize(
    "updates",
    [
        {"reference_pairs": True},
        {"reference_pairs": 1290},
        {"test_start_epoch": None},
        {"test_start_epoch": AS_OF + 60},
        {"test_start_epoch": AS_OF - 9 * 15 * 60},
        {"test_start_epoch": START + 60},
    ],
)
def test_paired_labels_and_disjoint_intervals_must_fit_the_report(updates):
    data = report()
    add(data, "spot", "coinbase_paxg_usd", {"15": {**block(), **updates}})
    assert read(data)["status"] == "unavailable"


def test_counts_respect_the_chronological_split_and_the_reference_intervals():
    data = report()
    add(data, "spot", "kraken_paxg_usd", {"1": {**block(n=40), "reference_pairs": 40}})
    assert read(data)["status"] == "unavailable"  # The earlier 70% contains at most 28 observations.

    data = report(forward_label_reference_closes=160)
    add(data, "spot", "kraken_paxg_usd", {"15": {**block(), "reference_pairs": 100}})
    assert read(data)["status"] == "unavailable"  # The test intervals alone require 151 closes.
