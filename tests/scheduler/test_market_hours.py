from datetime import datetime

import pytest

from apps.scheduler.market_hours import xauusd_collection_is_open


@pytest.mark.parametrize(("clock", "expected"), [
    ("2026-10-23T16:59:59-04:00", True),
    ("2026-10-23T17:00:00-04:00", False),
    ("2026-10-24T04:59:59+08:00", True),  # Saturday Beijing is still Friday NY
    ("2026-10-24T05:00:00+08:00", False),
    ("2026-10-25T17:59:59-04:00", False),
    ("2026-10-26T06:00:00+08:00", True),
    ("2026-11-02T06:59:59+08:00", False),  # DST ends Nov 1
    ("2026-11-02T07:00:00+08:00", True),
    ("2026-03-09T05:59:59+08:00", False),  # DST starts Mar 8
    ("2026-03-09T06:00:00+08:00", True),
    ("2026-10-26T16:59:59-04:00", True),
    ("2026-10-26T17:00:00-04:00", False),
    ("2026-10-26T17:59:59-04:00", False),
    ("2026-10-26T18:00:00-04:00", True),
])
def test_new_york_session_boundaries_and_dst(clock, expected):
    assert xauusd_collection_is_open(datetime.fromisoformat(clock)) is expected


def test_naive_clock_is_rejected():
    with pytest.raises(ValueError, match="timezone"):
        xauusd_collection_is_open(datetime(2026, 10, 26, 10))
