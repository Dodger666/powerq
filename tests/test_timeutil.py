from datetime import date

from conftest import TZ, utc

from powerq.timeutil import day_bounds_utc, floor_slot, local_to_utc, slot_local


def test_day_lengths_follow_dst():
    s, e = day_bounds_utc(date(2026, 3, 29), TZ)  # spring forward
    assert e - s == 23 * 3600
    s, e = day_bounds_utc(date(2026, 10, 25), TZ)  # fall back
    assert e - s == 25 * 3600
    s, e = day_bounds_utc(date(2026, 6, 1), TZ)
    assert e - s == 24 * 3600


def test_nonexistent_local_time_is_rejected():
    from datetime import datetime

    assert local_to_utc(datetime(2026, 3, 29, 2, 30), TZ) is None
    assert local_to_utc(datetime(2026, 3, 29, 3, 0), TZ) == utc(2026, 3, 29, 3, 0)


def test_slot_helpers():
    t = utc(2026, 6, 1, 14, 7, 31)
    assert floor_slot(t) == utc(2026, 6, 1, 14, 5)
    assert slot_local(floor_slot(t), TZ) == "2026-06-01T14:05"
