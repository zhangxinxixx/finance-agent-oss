"""The opt-in report window is nearest-two, not nearest-plus-highest-OI."""
import pytest

from apps.features.options.selection import select_expiry_window, select_nearest_two_expiries


def test_nearest_two_ignores_far_month_oi_and_retains_full_summary_coverage():
    rows = [dict(expiry="NOV26", open_interest=10, row_count=2),
            dict(expiry="DEC26", open_interest=20, row_count=3),
            dict(expiry="FEB27", open_interest=970, row_count=5)]
    result = select_nearest_two_expiries(rows, trade_date="2026-10-22")
    assert result.selected_expiries == ["NOV26", "DEC26"]
    assert (result.total_row_count, result.selected_row_count) == (10, 5)
    assert result.row_coverage == .5 and result.open_interest_coverage == .03
    assert result.all_expiries == ["NOV26", "DEC26", "FEB27"]
    assert result.selection_policy["expiry_date_source"]["FEB27"] == "estimated_from_delivery_month"
    assert result.selection_policy["selected_is_full_chain"] is False
    assert select_expiry_window(rows, trade_date="2026-10-22").selected_expiries == ["NOV26", "FEB27"]


def test_raw_rows_actual_expiry_dates_and_expiry_conflicts_are_not_guessed():
    rows = [dict(expiry="NOV26", expiry_date="2026-10-21", open_interest=100),
            dict(expiry="DEC26", expiry_date="2026-11-25", open_interest=10),
            dict(expiry="JAN27", expiry_date="2026-11-20", open_interest=20),
            dict(expiry="FEB27", expiry_date="2027-01-20", open_interest=30),
            dict(expiry="FEB27", expiry_date="2027-01-21", open_interest=40)]
    result = select_nearest_two_expiries(rows, trade_date="2026-10-22")
    assert result.selected_expiries == ["DEC26", "JAN27"]
    assert result.eligible_expiries == ["JAN27", "DEC26"]
    assert result.selection_policy["front_active_option_expiry"] == "JAN27"
    assert result.excluded_expiries == {"NOV26": "expired_before_trade_date", "FEB27": "conflicting_expiry_dates"}
    assert result.total_row_count == 5 and result.selected_row_count == 2


def test_fixed_current_window_never_substitutes_missing_historical_month():
    rows = [dict(expiry="NOV26", open_interest=10), dict(expiry="JAN27", open_interest=20)]
    result = select_nearest_two_expiries(rows, trade_date="2026-10-21", expiries={"DEC26", "JAN27"})
    assert result.selected_expiries == ["JAN27"]
    assert result.total_row_count == 2 and result.selected_row_count == 1
    assert result.selection_policy["name"] == "fixed_current_nearest_two_window"
    assert select_nearest_two_expiries(rows, trade_date="2026-10-21", expiries={"FEB27"}).selected_expiries == []


def test_fewer_than_two_eligible_months_are_honest():
    result = select_nearest_two_expiries([dict(expiry="DEC26", open_interest=0)], trade_date="2026-10-22")
    assert result.selected_expiries == ["DEC26"]
    assert result.open_interest_coverage is None and result.row_coverage == 1
    assert result.selection_policy["selected_is_full_chain"] is True
    assert select_nearest_two_expiries([], trade_date="2026-10-22").selected_expiries == []


@pytest.mark.parametrize("kwargs", [dict(trade_date="invalid"), dict(expiries=set()),
    dict(expiries={"NOV26", "DEC26", "JAN27"}), dict(expiries={""})])
def test_invalid_window_is_rejected(kwargs):
    with pytest.raises(ValueError):
        select_nearest_two_expiries([], **(dict(trade_date="2026-10-22") | kwargs))
