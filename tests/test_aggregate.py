from datetime import date

import pytest
from conftest import TZ, utc

from powerq.aggregate import (
    Counter,
    SlotEnergy,
    grid_slots,
    recompute_range,
    recompute_recent,
    solar_day_slots,
)
from powerq.collector import store_p1, store_solar
from powerq.sources.fusionsolar import SolarSnapshot
from powerq.sources.p1 import P1Reading

T0 = utc(2026, 6, 1, 12, 0)


def test_interpolation_is_exact_over_slot_edges():
    readings = [Counter(T0 - 30, 0, 10.0, 0.0), Counter(T0 + 270, 0, 10.3, 0.0),
                Counter(T0 + 330, 0, 10.36, 0.0)]  # fmt: skip
    (imp, exp, q) = grid_slots(readings, [T0], 120)[T0]
    # 0.001 kWh/s: counter(T0)=10.03, counter(T0+300)=10.33
    assert imp == pytest.approx(0.3)
    assert exp == 0.0
    assert q == 0


def test_gap_spreads_linearly_and_is_flagged_estimated():
    readings = [Counter(T0, 0, 0.0, 0.0), Counter(T0 + 3600, 0, 1.2, 0.0)]
    out = grid_slots(readings, list(range(T0, T0 + 3600, 300)), 60)
    assert all(q == 1 for _, _, q in out.values())
    assert sum(i for i, _, _ in out.values()) == pytest.approx(1.2)


def test_missing_edges_and_reset_give_null():
    readings = [Counter(T0, 0, 5.0, 0.0), Counter(T0 + 600, 1, 0.1, 0.0)]
    out = grid_slots(readings, [T0 - 300, T0, T0 + 600], 60)
    assert out[T0 - 300] == (None, None, 2)  # nothing before
    assert out[T0] == (None, None, 2)  # reset inside
    assert out[T0 + 600] == (None, None, 2)  # nothing after


def test_solar_scaling_and_quality():
    slots = [T0 + i * 300 for i in range(6)]
    points = {slots[1]: 6.0, slots[2]: 6.0, slots[4]: 6.0}  # 0.5 kWh each raw
    out = solar_day_slots(slots, points, daily_kwh=1.65, is_today=False)
    assert out[slots[1]].value == pytest.approx(0.55) and out[slots[1]].q == 0
    assert out[slots[3]].value == 0.0 and out[slots[3]].q == 2  # hole inside production
    assert out[slots[0]].q == 0 and out[slots[5]].q == 0  # outside production window
    assert sum(e.value for e in out.values()) == pytest.approx(1.65)

    unscaled = solar_day_slots(slots, points, daily_kwh=5.0, is_today=False)
    assert unscaled[slots[1]].value == pytest.approx(0.5) and unscaled[slots[1]].q == 1

    today = solar_day_slots(slots, {slots[1]: 6.0}, daily_kwh=None, is_today=True)
    assert today[slots[3]].value is None and today[slots[3]].q == 2  # kiosk lag

    assert all(
        e.q == 2 and e.value is None for e in solar_day_slots(slots, {}, None, False).values()
    )


def test_today_after_inverter_sleeps_is_night_not_missing():
    slots = [T0 + i * 300 for i in range(12)]
    points = {slots[1]: 6.0, slots[2]: 0.0}  # producing, then 0 W at slots[2]
    pending, night = SlotEnergy(None, 2), SlotEnergy(0.0, 0)

    lag = solar_day_slots(slots, points, None, True, last_poll=slots[2] + 600)
    assert lag[slots[5]] == pending  # too soon to tell

    asleep = solar_day_slots(slots, points, None, True, last_poll=slots[2] + 1800)
    assert asleep[slots[5]] == night and asleep[slots[11]] == night

    producing = {slots[1]: 6.0, slots[2]: 3.0}  # last point > 0: kiosk lag, never asleep
    assert solar_day_slots(slots, producing, None, True, slots[2] + 7200)[slots[5]] == pending

    dawn = solar_day_slots(slots, {}, None, True, last_poll=slots[0] + 60)
    assert all(e == night for e in dawn.values())  # before sunrise, poll OK
    assert solar_day_slots(slots, {}, None, True, last_poll=None)[slots[0]] == pending
    assert solar_day_slots(slots, {}, 1.2, True, last_poll=slots[0] + 60)[slots[0]] == pending


def test_recompute_writes_energy_rows(conn):
    for i in range(0, 31):  # readings 12:00 .. 12:30
        store_p1(conn, P1Reading(T0 + i * 60, 1000.0, 100 + i * 0.01, 50.0))
    snap = SolarSnapshot(T0 + 1800, date(2026, 6, 1), [(T0, 1.2), (T0 + 300, 1.2)])
    store_solar(conn, snap)
    now = T0 + 2200  # 12:36:40 -> last complete slot is 12:30
    assert recompute_range(conn, T0, now, TZ, 60, now) == 7
    rows = conn.execute("SELECT * FROM energy_5min ORDER BY slot_utc").fetchall()
    first = rows[0]
    assert first["slot_local"] == "2026-06-01T12:00"
    assert first["import_kwh"] == pytest.approx(0.05)
    assert first["grid_q"] == 0
    assert first["solar_kwh"] == pytest.approx(0.1)
    assert first["solar_q"] == 1  # no daily total to scale against
    assert rows[-1]["grid_q"] == 2  # 12:30-12:35 not covered by readings yet
    assert rows[-1]["solar_q"] == 2  # after the last curve point today

    # idempotent
    recompute_recent(conn, TZ, 60, now)
    again = conn.execute("SELECT * FROM energy_5min ORDER BY slot_utc").fetchall()
    assert [tuple(r) for r in again if r["slot_utc"] >= T0] == [tuple(r) for r in rows]
