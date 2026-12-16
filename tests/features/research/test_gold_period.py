import json
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from apps.features.research.gold_period import build_period_evidence

NY = ZoneInfo("America/New_York")
BJT = ZoneInfo("Asia/Shanghai")
BAR = timedelta(minutes=5)
DAY = timedelta(days=1)


def at(day, clock):
    return datetime.combine(day, time.fromisoformat(clock), NY)


def bar(closed, price="3000.00", *, high=None, low=None, opened=None, retrieved=None):
    fact = int(closed.timestamp())
    return {
        "open_at": (opened or closed - BAR).astimezone(BJT).isoformat(),
        "close_at": closed.astimezone(BJT).isoformat(),
        "retrieved_at": (retrieved or closed).astimezone(BJT).isoformat(),
        "o": price,
        "h": price if high is None else high,
        "l": price if low is None else low,
        "c": price,
        "fact": fact,
        "sha256": f"{fact:064x}",
    }


def test_daily_full_window_uses_previous_close_and_preserves_candle_lineage():
    day = date(2026, 7, 15)
    start = at(day - DAY, "18:00")
    end = at(day, "17:00")
    prev_close = bar(at(day - DAY, "17:00"), "3000.03")
    rows = {start + n * BAR: bar(start + n * BAR) for n in range(1, 277)}
    trough = at(day, "03:00")
    peak = at(day, "09:30")
    rows[start + BAR] = bar(start + BAR, "3010.04")
    rows[trough] = bar(trough, "2991.01", low="2966.05")
    rows[peak] = bar(peak, "3005", high="3044.23")
    rows[peak + BAR] = bar(peak + BAR, "3006", high="3044.23")
    rows[end] = bar(end, "3000.13", retrieved=end + BAR)
    ignored = bar(at(day - DAY, "17:05"), "4000")

    result = build_period_evidence([ignored, prev_close, *reversed(rows.values())], day, "daily", end + BAR)

    assert json.loads(json.dumps(result, allow_nan=False)) == result
    assert result["source"]["source_key"] == "twelvedata_xauusd_5m"
    assert result["cutoff"] == (end + BAR).isoformat()
    assert result["baseline"]["trade_date"] == (day - DAY).isoformat()
    (session,) = result["sessions"]
    assert session["start_at"] == start.isoformat()
    assert session["end_at"] == end.isoformat()
    assert session["coverage"] == {
        "status": "complete",
        "observed_bars": 276,
        "expected_bars": 276,
        "pct": "100.000000",
        "missing_intervals": [],
    }
    assert session["first_observed_close"]["price"] == "3010.04"
    assert session["last_observed_close"] == session["scheduled_1700_close"]
    assert session["last_close_minutes_before_end"] == 0
    assert session["observed_high"] == {
        "price": "3044.23",
        "open_at": (peak - BAR).isoformat(),
        "close_at": peak.isoformat(),
        "retrieved_at": peak.isoformat(),
        "fact": rows[peak]["fact"],
        "sha256": rows[peak]["sha256"],
    }
    assert session["observed_low"]["price"] == "2966.05"
    assert session["observed_low"]["close_at"] == trough.isoformat()
    assert session["key_hour_closes"]["03:00"]["price"] == "2991.01"
    assert session["key_hour_closes"]["09:30"]["price"] == "3005"
    comparison = session["comparison"]
    assert comparison["basis"] == "scheduled_end_5m_close"
    assert comparison["ny_time"] == "17:00"
    assert comparison["current_close"]["retrieved_at"] == (end + BAR).isoformat()
    assert comparison["baseline_close"]["fact"] == prev_close["fact"]
    assert comparison["change"] == "0.10"
    assert comparison["change_pct"] == "0.003333"


@pytest.mark.parametrize("shorter_is_current", [True, False])
def test_partial_windows_pair_exact_earlier_endpoint_and_expose_gaps(shorter_is_current):
    day = date(2026, 7, 15)
    date_short = day if shorter_is_current else day - DAY
    date_long = day - DAY if shorter_is_current else day
    rows = [
        bar(at(date_short - DAY, "18:10"), "2990"),
        bar(at(date_short - DAY, "18:15"), "2980"),
        bar(at(date_short, "16:55"), "3000.20"),
        bar(at(date_long, "16:55"), "3001.30"),
        bar(at(date_long, "17:00"), "3010"),
    ]

    result = build_period_evidence(rows, day, "daily", at(day, "17:00"))

    (session,) = result["sessions"]
    shorter = session if shorter_is_current else result["baseline"]
    assert shorter["coverage"]["status"] == "partial"
    assert shorter["coverage"]["observed_bars"] == 3
    assert shorter["coverage"]["missing_intervals"] == [
        {
            "start_at": at(date_short - DAY, "18:00").isoformat(),
            "end_at": at(date_short - DAY, "18:05").isoformat(),
            "missing_bars": 1,
        },
        {
            "start_at": at(date_short - DAY, "18:15").isoformat(),
            "end_at": at(date_short, "16:50").isoformat(),
            "missing_bars": 271,
        },
        {
            "start_at": at(date_short, "16:55").isoformat(),
            "end_at": at(date_short, "17:00").isoformat(),
            "missing_bars": 1,
        },
    ]
    assert shorter["scheduled_1700_close"] is None
    assert shorter["last_close_minutes_before_end"] == 5
    assert shorter["observed_high"]["price"] == "3000.20"
    assert shorter["observed_low"]["price"] == "2980"
    assert shorter["key_hour_closes"]["03:00"] is None
    comparison = session["comparison"]
    assert comparison["basis"] == "same_ny_time_5m_close"
    assert comparison["ny_time"] == "16:55"
    assert comparison["minutes_before_session_end"] == 5
    assert comparison["current_close"]["close_at"] == at(day, "16:55").isoformat()
    assert comparison["baseline_close"]["close_at"] == at(day - DAY, "16:55").isoformat()
    assert Decimal(comparison["change"]) == Decimal("-1.10" if shorter_is_current else "1.10")


def test_missing_exact_pair_does_not_search_earlier_times_or_dates():
    day = date(2026, 7, 15)
    rows = [
        bar(at(day, "16:40")),
        bar(at(day, "16:55")),
        bar(at(day - DAY, "16:40")),
        bar(at(day - DAY, "17:00")),
        bar(at(day - 2 * DAY, "16:55")),
    ]

    result = build_period_evidence(rows, day, "daily", at(day, "17:00"))

    assert result["sessions"][0]["comparison"] == {
        "status": "unavailable",
        "reason": "no_bar_at_aligned_endpoint",
    }


@pytest.mark.parametrize(
    ("friday", "prior_offset", "current_offset"),
    [(date(2026, 3, 13), "-05:00", "-04:00"), (date(2026, 11, 6), "-04:00", "-05:00")],
)
def test_weekly_daily_schedule_uses_new_york_clocks_on_both_sides_of_dst(friday, prior_offset, current_offset):
    prior = friday - 7 * DAY
    sunday = friday - 5 * DAY
    days = [friday - i * DAY for i in range(4, -1, -1)]
    rows = [
        bar(at(prior, "17:00"), "3000"),
        bar(at(prior + DAY, "12:00"), "9999"),
        bar(at(sunday, "17:55"), "9999"),
        bar(at(sunday, "18:05"), "2950"),
        *(bar(at(day, "17:00"), str(3001 + i)) for i, day in enumerate(days)),
        bar(at(friday, "18:05"), "9999"),
    ]

    result = build_period_evidence(rows, friday, "weekly", at(friday, "20:00").astimezone(UTC))

    assert result["baseline"]["trade_date"] == prior.isoformat()
    assert result["baseline"]["end_at"].endswith(prior_offset)
    assert [session["trade_date"] for session in result["sessions"]] == [day.isoformat() for day in days]
    assert [session["comparison"]["change"] for session in result["sessions"]] == ["1", "2", "3", "4", "5"]
    monday = result["sessions"][0]
    assert monday["start_at"] == f"{sunday}T18:00:00{current_offset}"
    assert monday["first_observed_close"]["price"] == "2950"
    assert monday["coverage"]["observed_bars"] == 2
    for session in result["sessions"]:
        assert session["coverage"]["expected_bars"] == 276
        assert session["coverage"]["status"] == "partial"
        assert session["observed_high"]["price"] != "9999"
        comparison = session["comparison"]
        assert comparison["current_close"]["close_at"].endswith(f"17:00:00{current_offset}")
        assert comparison["baseline_close"]["close_at"].endswith(f"17:00:00{prior_offset}")


def test_holiday_is_context_and_a_missing_holiday_cannot_be_replaced_by_friday():
    holiday = date(2026, 9, 7)
    friday = holiday - 3 * DAY
    tuesday = holiday + DAY
    friday_tail = bar(at(friday, "16:55"), "3000")
    monday_tail = bar(at(holiday, "16:55"), "3005")
    tuesday_tail = bar(at(tuesday, "16:55"), "3010")

    monday = build_period_evidence([monday_tail, friday_tail], holiday, "daily", at(holiday, "17:00"))
    assert monday["baseline"]["trade_date"] == friday.isoformat()
    assert monday["sessions"][0]["comparison"]["change"] == "5"

    result = build_period_evidence([tuesday_tail, friday_tail], tuesday, "daily", at(tuesday, "17:00"))
    assert result["baseline"]["trade_date"] == holiday.isoformat()
    assert result["baseline"]["cme_holiday"]["name"] == "Labor Day"
    assert result["baseline"]["cme_holiday"]["source_refs"]
    assert result["baseline"]["coverage"]["status"] == "unavailable"
    assert result["sessions"][0]["comparison"] == {"status": "unavailable", "reason": "baseline_bars_missing"}

    result = build_period_evidence([tuesday_tail, friday_tail, monday_tail], tuesday, "daily", at(tuesday, "17:00"))
    assert result["baseline"]["coverage"]["status"] == "partial"
    assert result["sessions"][0]["comparison"]["change"] == "5"


def test_weekly_missing_prior_friday_keeps_the_expected_holiday_baseline():
    friday = date(2027, 1, 1)
    prior = friday - 7 * DAY
    result = build_period_evidence(
        [
            bar(at(prior - DAY, "17:00")),
            bar(at(friday - DAY, "17:00")),
        ],
        friday,
        "weekly",
        at(friday, "17:00"),
    )

    assert result["baseline"]["trade_date"] == prior.isoformat()
    assert result["baseline"]["cme_holiday"]["name"] == "Christmas Day"
    assert result["sessions"][-1]["trade_date"] == friday.isoformat()
    assert result["sessions"][-1]["scheduled_1700_close"] is None
    assert result["sessions"][-2]["comparison"] == {"status": "unavailable", "reason": "baseline_bars_missing"}


def test_future_late_and_incomplete_candles_cannot_supply_prices_or_coverage():
    day = date(2026, 7, 15)
    end = at(day, "17:00")
    cutoff = end + BAR
    good = bar(at(day, "16:30"), "3001", retrieved=cutoff)
    missing_high = bar(at(day, "16:40"), "9999")
    del missing_high["h"]
    rows = [
        good,
        bar(at(day - DAY, "16:30"), "3000"),
        bar(end, "9999", retrieved=cutoff + timedelta(microseconds=1)),
        bar(at(day, "16:55"), "9999", opened=at(day, "16:53")),
        bar(at(day, "16:51"), "9999"),
        bar(at(day, "16:50"), "9999", retrieved=at(day, "16:49")),
        bar(at(day, "16:45"), "9999", high="NaN"),
        missing_high,
        bar(at(day, "16:35"), "9999", low="10000"),
        bar(at(day, "18:05"), "9999"),
        bar(at(day - DAY, "17:00"), "9999", retrieved=cutoff + BAR),
    ]

    result = build_period_evidence(rows, day, "daily", cutoff)

    (session,) = result["sessions"]
    assert session["coverage"]["observed_bars"] == 1
    assert result["baseline"]["coverage"]["observed_bars"] == 1
    assert session["observed_high"]["price"] == session["observed_low"]["price"] == "3001"
    assert session["scheduled_1700_close"] is None
    assert session["last_close_minutes_before_end"] == 30
    assert session["comparison"]["change"] == "1"
    assert session["comparison"]["minutes_before_session_end"] == 30


def test_no_valid_data_retains_window_and_allows_no_return():
    day = date(2026, 7, 15)
    naive = bar(at(day, "17:00"))
    naive["close_at"] = "2026-07-15T17:00:00"
    result = build_period_evidence([naive], day, "daily", at(day, "17:00"))

    (session,) = result["sessions"]
    assert session["coverage"] == {
        "status": "unavailable",
        "observed_bars": 0,
        "expected_bars": 276,
        "pct": "0.000000",
        "missing_intervals": [{"start_at": session["start_at"], "end_at": session["end_at"], "missing_bars": 276}],
    }
    for key in (
        "first_observed_close",
        "last_observed_close",
        "last_close_minutes_before_end",
        "scheduled_1700_close",
        "observed_high",
        "observed_low",
    ):
        assert session[key] is None
    assert all(value is None for value in session["key_hour_closes"].values())
    assert session["comparison"] == {"status": "unavailable", "reason": "session_bars_missing"}


@pytest.mark.parametrize(
    ("day", "cadence", "cutoff", "message"),
    [
        (date(2026, 7, 15), "monthly", datetime(2026, 7, 16, tzinfo=UTC), "cadence"),
        (date(2026, 7, 15), "weekly", datetime(2026, 7, 16, tzinfo=UTC), "Friday"),
        (date(2026, 7, 18), "daily", datetime(2026, 7, 19, tzinfo=UTC), "weekday"),
        (date(2026, 7, 15), "daily", datetime(2026, 7, 16), "timezone-aware"),
        (date(2026, 7, 15), "daily", datetime(2026, 7, 15, 20, 59, tzinfo=UTC), "17:00"),
    ],
)
def test_rejects_requests_outside_the_interface_contract(day, cadence, cutoff, message):
    with pytest.raises(ValueError, match=message):
        build_period_evidence([], day, cadence, cutoff)


@pytest.fixture
def morning_close_evidence():
    from apps.features.research.gold_period import build_morning_close_evidence

    return build_morning_close_evidence


def test_morning_projects_the_previous_complete_session_with_bjt_lineage(morning_close_evidence):
    day = date(2026, 7, 15)
    start = at(day - DAY, "18:00")
    end = at(day, "17:00")
    cutoff = datetime(2026, 7, 16, 2, tzinfo=UTC)
    prior = bar(at(day - DAY, "17:00"), "3000.03")
    rows = {start + n * BAR: bar(start + n * BAR) for n in range(1, 277)}
    rows[end] = bar(end, "3000.13", retrieved=cutoff)
    rows[at(day, "08:00")] = bar(at(day, "08:00"), "3001")
    rows[at(day, "09:30")] = bar(at(day, "09:30"), "3002", high="3030")
    rows[at(day, "12:00")] = bar(at(day, "12:00"), "3003")
    rows[at(day, "15:00")] = bar(at(day, "15:00"), "3004", low="2970")

    result = morning_close_evidence(iter([prior, *rows.values(), bar(at(day, "18:05"), "9999")]), cutoff)

    assert json.loads(json.dumps(result, allow_nan=False)) == result
    assert result["timezone"] == "Asia/Shanghai"
    assert result["cutoff_bjt"] == "2026-07-16T10:00:00+08:00"
    assert result["trade_date"] == "2026-07-15"
    assert result["prior_trade_date"] == "2026-07-14"
    assert result["start_at_bjt"] == result["observed_start_at_bjt"] == "2026-07-15T06:00:00+08:00"
    assert result["close_at_bjt"] == result["observed_end_at_bjt"] == "2026-07-16T05:00:00+08:00"
    assert result["next_asia_open_at_bjt"] == "2026-07-16T06:00:00+08:00"
    assert result["coverage"] == {
        "status": "complete",
        "observed_bars": 276,
        "expected_bars": 276,
        "pct": "100.000000",
        "missing_intervals": [],
    }
    assert result["close"] == {
        "price": "3000.13",
        "source": "twelvedata_xauusd_5m",
        "open_at": "2026-07-16T04:55:00+08:00",
        "close_at": "2026-07-16T05:00:00+08:00",
        "retrieved_at": "2026-07-16T10:00:00+08:00",
        "fact": rows[end]["fact"],
        "sha256": rows[end]["sha256"],
    }
    assert result["prior_close"]["price"] == "3000.03"
    assert result["prior_close"]["close_at"] == "2026-07-15T05:00:00+08:00"
    assert result["prior_close"]["fact"] == prior["fact"]
    assert result["change"] == "0.10"
    assert result["change_pct"] == "0.003333"
    anchors = result["key_hour_closes_ny"]
    assert {clock: (point["price"], point["close_at"]) for clock, point in anchors.items()} == {
        "08:00": ("3001", "2026-07-15T20:00:00+08:00"),
        "09:30": ("3002", "2026-07-15T21:30:00+08:00"),
        "12:00": ("3003", "2026-07-16T00:00:00+08:00"),
        "15:00": ("3004", "2026-07-16T03:00:00+08:00"),
    }
    assert result["observed_high"] == {**anchors["09:30"], "price": "3030"}
    assert result["observed_low"] == {**anchors["15:00"], "price": "2970"}


def test_morning_asia_reports_partial_coverage_and_compares_the_actual_endpoints(morning_close_evidence):
    day = date(2026, 7, 15)
    cutoff = at(day, "18:22:47")
    ny_close = bar(at(day, "17:00"), "3000.00")
    first = bar(at(day, "18:05"), "3001", high="3030.00")
    last = bar(at(day, "18:15"), "3012.00", high="3030.00", low="2982.00", retrieved=cutoff)
    rows = [
        ny_close,
        bar(at(day, "17:55"), "9999"),
        bar(at(day, "18:00"), "9999"),
        first,
        bar(at(day, "18:10"), "9999", opened=at(day, "18:06")),
        bar(at(day, "18:10"), "9999", retrieved=at(day, "18:09")),
        last,
        bar(at(day, "18:20"), "9999", retrieved=cutoff + timedelta(microseconds=1)),
        bar(at(day, "18:25"), "9999"),
    ]

    def iter_rows():
        reused_row = {}
        for row in reversed(rows):
            reused_row.update(row)
            yield reused_row

    result = morning_close_evidence(iter_rows(), cutoff)

    asia = result["asia_session"]
    assert asia["start_at_bjt"] == result["next_asia_open_at_bjt"] == "2026-07-16T06:00:00+08:00"
    assert asia["end_at_bjt"] == "2026-07-16T06:20:00+08:00"
    assert asia["coverage"] == {
        "status": "partial",
        "observed_bars": 2,
        "expected_bars": 4,
        "pct": "50.000000",
        "missing_intervals": [
            {"start_at": "2026-07-16T06:05:00+08:00", "end_at": "2026-07-16T06:10:00+08:00", "missing_bars": 1},
            {"start_at": "2026-07-16T06:15:00+08:00", "end_at": "2026-07-16T06:20:00+08:00", "missing_bars": 1},
        ],
    }
    assert asia["last_close"] == {
        "price": "3012.00",
        "open_at": "2026-07-16T06:10:00+08:00",
        "close_at": "2026-07-16T06:15:00+08:00",
        "retrieved_at": "2026-07-16T06:22:47+08:00",
        "source": result["source"]["source_key"],
        "fact": last["fact"],
        "sha256": last["sha256"],
    }
    assert asia["observed_high"]["price"] == "3030.00"
    assert asia["observed_high"]["fact"] == first["fact"]
    assert asia["observed_low"] == {**asia["last_close"], "price": "2982.00"}
    assert result["close"]["close_at"] == "2026-07-16T05:00:00+08:00"
    assert result["close"]["fact"] == ny_close["fact"]
    assert result["prior_close"] is result["change"] is None
    assert asia["change_from_ny_close"] == "12.00"
    assert asia["change_pct_from_ny_close"] == "0.400000"


@pytest.mark.parametrize("late_close", [False, True])
def test_morning_asia_retains_prices_without_the_exact_ny_close(morning_close_evidence, late_close):
    day = date(2026, 7, 15)
    cutoff = at(day, "18:05")
    rows = [
        bar(at(day - DAY, "17:00"), "2980"),
        bar(at(day, "16:55"), "2995"),
        bar(cutoff, "3010"),
    ]
    if late_close:
        rows.append(bar(at(day, "17:00"), "3000", retrieved=cutoff + BAR))

    result = morning_close_evidence(iter(rows), cutoff)

    asia = result["asia_session"]
    assert result["close"] is None
    assert asia["last_close"]["price"] == "3010"
    assert asia["observed_high"] == asia["observed_low"] == asia["last_close"]
    assert asia["change_from_ny_close"] is asia["change_pct_from_ny_close"] is None
    assert asia["coverage"] == {
        "status": "complete",
        "observed_bars": 1,
        "expected_bars": 1,
        "pct": "100.000000",
        "missing_intervals": [],
    }


@pytest.mark.parametrize(
    ("monday", "friday_close_bjt", "reopen_bjt"),
    [
        (date(2026, 3, 9), "2026-03-07T06:00:00+08:00", "2026-03-09T06:00:00+08:00"),
        (date(2026, 11, 2), "2026-10-31T05:00:00+08:00", "2026-11-02T07:00:00+08:00"),
    ],
)
def test_monday_pairs_friday_and_thursday_across_dst(morning_close_evidence, monday, friday_close_bjt, reopen_bjt):
    friday = monday - 3 * DAY
    thursday = friday - DAY
    rows = [
        bar(at(thursday, "17:00"), "3000"),
        bar(at(friday, "17:00"), "2997"),
        bar(at(friday, "18:05"), "9999"),
        bar(at(monday - DAY, "17:55"), "9999"),
        bar(at(monday - DAY, "18:00"), "9999"),
        bar(at(monday - DAY, "18:05"), "2995"),
    ]

    cutoff = datetime.combine(monday, time(10), BJT)
    result = morning_close_evidence(rows, cutoff)

    assert result["trade_date"] == str(friday)
    assert result["prior_trade_date"] == str(thursday)
    assert result["close_at_bjt"] == result["close"]["close_at"] == friday_close_bjt
    assert result["next_asia_open_at_bjt"] == reopen_bjt
    assert result["change"] == "-3"
    assert result["change_pct"] == "-0.100000"
    assert result["observed_high"] == result["observed_low"] == result["close"]
    assert result["coverage"]["observed_bars"] == 1
    asia = result["asia_session"]
    assert asia["start_at_bjt"] == reopen_bjt
    assert asia["last_close"]["open_at"] == reopen_bjt
    assert asia["observed_high"] == asia["observed_low"] == asia["last_close"]
    assert asia["change_from_ny_close"] == "-2"
    assert asia["change_pct_from_ny_close"] == "-0.066733"
    assert asia["coverage"]["observed_bars"] == 1
    assert asia["coverage"]["expected_bars"] == (cutoff - datetime.fromisoformat(reopen_bjt)) // BAR


@pytest.mark.parametrize("clock", ["04:59", "05:00", "05:59", "06:00", "06:04:59"])
def test_morning_asia_excludes_previous_reopening_and_incomplete_first_bar(morning_close_evidence, clock):
    day = date(2026, 7, 15)
    cutoff = datetime.combine(day + DAY, time.fromisoformat(clock), BJT)
    rows = [
        bar(at(day - DAY, "17:00"), "2990"),
        bar(at(day - DAY, "18:05"), "9999"),
        bar(at(day, "17:00"), "3000"),
        bar(at(day, "18:00"), "9999"),
        bar(at(day, "18:05"), "3010"),
    ]

    result = morning_close_evidence(iter(rows), cutoff)

    assert result["asia_session"] == {
        "start_at_bjt": "2026-07-16T06:00:00+08:00" if cutoff.time() >= time(5) else None,
        "end_at_bjt": None,
        "observed_high": None,
        "observed_low": None,
        "last_close": None,
        "change_from_ny_close": None,
        "change_pct_from_ny_close": None,
        "coverage": {
            "status": "unavailable",
            "observed_bars": 0,
            "expected_bars": 0,
            "pct": None,
            "missing_intervals": [],
        },
    }


def test_morning_asia_reports_a_fully_missing_window_without_a_change(morning_close_evidence):
    day = date(2026, 7, 15)
    result = morning_close_evidence([bar(at(day, "17:00"))], at(day, "18:10"))

    asia = result["asia_session"]
    assert result["close"]["price"] == "3000.00"
    assert asia["last_close"] is asia["observed_high"] is asia["observed_low"] is None
    assert asia["change_from_ny_close"] is asia["change_pct_from_ny_close"] is None
    assert asia["coverage"] == {
        "status": "unavailable",
        "observed_bars": 0,
        "expected_bars": 2,
        "pct": "0.000000",
        "missing_intervals": [
            {"start_at": "2026-07-16T06:00:00+08:00", "end_at": "2026-07-16T06:10:00+08:00", "missing_bars": 2},
        ],
    }


def test_morning_missing_tail_does_not_use_the_aligned_earlier_close(morning_close_evidence):
    day = date(2026, 7, 15)
    rows = [
        bar(at(day - DAY, "16:55"), "2990"),
        bar(at(day - DAY, "17:00"), "2995"),
        bar(at(day, "16:55"), "3000"),
    ]

    result = morning_close_evidence(rows, datetime(2026, 7, 16, 10, tzinfo=BJT))

    assert result["close_at_bjt"] == "2026-07-16T05:00:00+08:00"
    assert result["close"] is result["change"] is result["change_pct"] is None
    assert result["prior_close"]["price"] == "2995"
    assert result["observed_start_at_bjt"] == "2026-07-16T04:50:00+08:00"
    assert result["observed_end_at_bjt"] == "2026-07-16T04:55:00+08:00"
    assert result["coverage"]["status"] == "partial"
    assert result["coverage"]["missing_intervals"][-1] == {
        "start_at": result["observed_end_at_bjt"],
        "end_at": result["close_at_bjt"],
        "missing_bars": 1,
    }


@pytest.mark.parametrize("late_field", ["close", "prior_close"])
def test_morning_excludes_closes_received_after_cutoff(morning_close_evidence, late_field):
    day = date(2026, 7, 15)
    cutoff = datetime(2026, 7, 16, 10, tzinfo=BJT)
    rows = {
        "close": bar(at(day, "17:00"), "3001"),
        "prior_close": bar(at(day - DAY, "17:00"), "3000"),
    }
    rows[late_field]["retrieved_at"] = (cutoff + timedelta(microseconds=1)).isoformat()

    result = morning_close_evidence(rows.values(), cutoff)

    assert result[late_field] is result["change"] is result["change_pct"] is None
    if late_field == "close":
        assert result["observed_start_at_bjt"] is result["observed_end_at_bjt"] is None
        assert result["coverage"]["status"] == "unavailable"
        assert result["prior_close"]["price"] == "3000"
    else:
        assert result["close"]["price"] == "3001"


def test_morning_missing_prior_close_does_not_borrow_an_older_date(morning_close_evidence):
    day = date(2026, 7, 15)
    rows = [
        bar(at(day - 2 * DAY, "17:00"), "2998"),
        bar(at(day - DAY, "16:55"), "2999"),
        bar(at(day, "16:55"), "3000"),
        bar(at(day, "17:00"), "3001"),
    ]

    result = morning_close_evidence(rows, datetime(2026, 7, 16, 10, tzinfo=BJT))

    assert result["close"]["price"] == "3001"
    assert result["prior_trade_date"] == "2026-07-14"
    assert result["prior_close"] is result["change"] is result["change_pct"] is None


@pytest.mark.parametrize(("clock", "expected"), [("04:59", "2026-07-14"), ("05:00", "2026-07-15")])
def test_morning_selects_the_latest_elapsed_new_york_close(morning_close_evidence, clock, expected):
    day = date(2026, 7, 15)
    rows = [bar(at(day - DAY, "17:00")), bar(at(day, "17:00"))]
    cutoff = datetime.combine(day + DAY, time.fromisoformat(clock), BJT)

    result = morning_close_evidence(rows, cutoff)

    assert result["trade_date"] == expected
    assert result["close"]["close_at"] <= result["cutoff_bjt"]


@pytest.mark.parametrize(
    ("cutoff", "message"),
    [
        (datetime(2026, 7, 16, 10), "timezone-aware"),
        (datetime(2026, 7, 16, 4, tzinfo=UTC), "before noon"),
        (datetime(2026, 7, 18, 10, tzinfo=BJT), "Beijing weekday"),
    ],
)
def test_morning_rejects_cutoffs_outside_beijing_weekday_mornings(morning_close_evidence, cutoff, message):
    with pytest.raises(ValueError, match=message):
        morning_close_evidence([], cutoff)
