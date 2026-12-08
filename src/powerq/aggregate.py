"""5-minute energy aggregation.

Grid energy = difference of linearly interpolated meter counters (exact over gaps).
Solar energy = curve power x 5 min, scaled so that the day sums to `dailyEnergy`.
Quality flags: grid_q 0 ok / 1 estimated / 2 missing; solar_q 0 ok / 1 unscaled / 2 missing.
"""

import sqlite3
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from powerq import db
from powerq.timeutil import SLOT, day_bounds_utc, floor_slot, slot_local

RECENT_WINDOW = 26 * 3600
SCALE_MIN, SCALE_MAX = 0.8, 1.25
MIN_RAW_FOR_SCALING = 0.05  # kWh
ASLEEP_AFTER = 1800  # s without new curve points after a 0 W point => inverter off for the night


@dataclass(frozen=True, slots=True)
class Counter:
    ts: int
    segment: int
    import_kwh: float
    export_kwh: float


@dataclass(frozen=True, slots=True)
class CounterValue:
    segment: int
    import_kwh: float
    export_kwh: float
    gap: int  # seconds between the two surrounding readings


@dataclass(frozen=True, slots=True)
class SlotEnergy:
    value: float | None
    q: int


def counter_at(readings: list[Counter], times: list[int], t: int) -> CounterValue | None:
    """Interpolated counters at time t, or None if undefined."""
    i = bisect_right(times, t)
    if i == 0:
        return None
    r0 = readings[i - 1]
    if r0.ts == t:
        return CounterValue(r0.segment, r0.import_kwh, r0.export_kwh, 0)
    if i >= len(readings):
        return None
    r1 = readings[i]
    if r0.segment != r1.segment:
        return None
    frac = (t - r0.ts) / (r1.ts - r0.ts)
    return CounterValue(
        r0.segment,
        r0.import_kwh + (r1.import_kwh - r0.import_kwh) * frac,
        r0.export_kwh + (r1.export_kwh - r0.export_kwh) * frac,
        r1.ts - r0.ts,
    )


def grid_slots(
    readings: list[Counter], slots: list[int], poll_seconds: int
) -> dict[int, tuple[float | None, float | None, int]]:
    """Per slot start: (import_kwh, export_kwh, grid_q)."""
    times = [r.ts for r in readings]
    max_gap = 3 * poll_seconds
    out: dict[int, tuple[float | None, float | None, int]] = {}
    for s in slots:
        a = counter_at(readings, times, s)
        b = counter_at(readings, times, s + SLOT)
        if a is None or b is None or a.segment != b.segment:
            out[s] = (None, None, 2)
            continue
        q = 1 if max(a.gap, b.gap) > max_gap else 0
        # Decreases within a segment are < 0.001 kWh (larger ones start a new segment).
        out[s] = (
            max(b.import_kwh - a.import_kwh, 0.0),
            max(b.export_kwh - a.export_kwh, 0.0),
            q,
        )
    return out


def _inverter_asleep(
    points: dict[int, float], daily_kwh: float | None, last_poll: int | None, day_start: int
) -> bool:
    """True when a successful poll shows the inverter is off (night), not just lagging."""
    if last_poll is None or last_poll < day_start:
        return False
    if not points:
        return not daily_kwh  # before sunrise: no curve and nothing produced yet
    last = max(points)
    return points[last] <= 0 and last_poll - last >= ASLEEP_AFTER


def solar_day_slots(
    day_slots: list[int],
    points: dict[int, float],
    daily_kwh: float | None,
    is_today: bool,
    last_poll: int | None = None,
) -> dict[int, SlotEnergy]:
    """Solar energy for every slot of one local day.

    `last_poll` is the time of the last successful solar poll; for today it tells a
    sleeping inverter (slots after the last point are 0) from kiosk lag (unknown).
    """
    asleep = is_today and _inverter_asleep(points, daily_kwh, last_poll, day_slots[0])
    pending = SlotEnergy(0.0, 0) if asleep else SlotEnergy(None, 2)
    if not points:
        return {s: pending if is_today else SlotEnergy(None, 2) for s in day_slots}

    raw = {s: kw * SLOT / 3600 for s, kw in points.items()}
    total = sum(raw.values())
    factor, q_point = 1.0, 1
    if total <= MIN_RAW_FOR_SCALING:
        q_point = 0  # a (near) dark day: nothing meaningful to scale
    elif daily_kwh is not None and SCALE_MIN <= daily_kwh / total <= SCALE_MAX:
        factor, q_point = daily_kwh / total, 0

    nonzero = [s for s, kw in points.items() if kw > 0]
    first_nz, last_nz = (min(nonzero), max(nonzero)) if nonzero else (None, None)
    last_point = max(points)

    out: dict[int, SlotEnergy] = {}
    for s in day_slots:
        if s in raw:
            out[s] = SlotEnergy(raw[s] * factor, q_point)
        elif first_nz is not None and first_nz <= s <= last_nz:
            out[s] = SlotEnergy(0.0, 2)  # hole in the production window
        elif is_today and s > last_point:
            out[s] = pending  # night if the inverter is asleep, else not reported yet (lag)
        else:
            out[s] = SlotEnergy(0.0, 0)  # night
    return out


def _load_counters(conn: sqlite3.Connection, start: int, end: int) -> list[Counter]:
    """Readings covering [start, end], including the neighbours just outside."""
    rows = conn.execute(
        """SELECT ts_utc, segment, import_kwh, export_kwh FROM p1_reading
           WHERE ts_utc >= COALESCE((SELECT MAX(ts_utc) FROM p1_reading WHERE ts_utc <= :s), :s)
             AND ts_utc <= COALESCE((SELECT MIN(ts_utc) FROM p1_reading WHERE ts_utc >= :e), :e)
           ORDER BY ts_utc""",
        {"s": start, "e": end},
    ).fetchall()
    return [Counter(*row) for row in rows]


def _solar_slots(
    conn: sqlite3.Connection, start: int, end: int, tz: ZoneInfo, now: int
) -> dict[int, SlotEnergy]:
    today = datetime.fromtimestamp(now, tz).date()
    day = datetime.fromtimestamp(start, tz).date()
    last_day = datetime.fromtimestamp(end, tz).date()
    status = db.get_status(conn, "solar")
    last_poll = status["last_ok_utc"] if status else None
    out: dict[int, SlotEnergy] = {}
    while day <= last_day:
        d0, d1 = day_bounds_utc(day, tz)
        points = dict(
            conn.execute(
                "SELECT slot_utc, power_kw FROM solar_point WHERE slot_utc >= ? AND slot_utc < ?",
                (d0, d1),
            ).fetchall()
        )
        row = conn.execute(
            "SELECT energy_kwh FROM solar_daily WHERE day_local = ?", (day.isoformat(),)
        ).fetchone()
        daily = row[0] if row else None
        slots = list(range(d0, d1, SLOT))
        for s, e in solar_day_slots(slots, points, daily, day == today, last_poll).items():
            if start <= s <= end:
                out[s] = e
        day = day + timedelta(days=1)
    return out


def recompute_range(
    conn: sqlite3.Connection,
    start: int,
    end: int,
    tz: ZoneInfo,
    poll_seconds: int,
    now: int,
) -> int:
    """Recompute and UPSERT every slot start in [start, end]. Returns the slot count."""
    start, end = floor_slot(start), min(floor_slot(end), floor_slot(now) - SLOT)
    if end < start:
        return 0
    slots = list(range(start, end + 1, SLOT))
    grid = grid_slots(_load_counters(conn, start, end + SLOT), slots, poll_seconds)
    solar = _solar_slots(conn, start, end, tz, now)
    rows = []
    for s in slots:
        imp, exp, grid_q = grid[s]
        sol = solar.get(s, SlotEnergy(None, 2))
        rows.append((s, slot_local(s, tz), imp, exp, sol.value, grid_q, sol.q))
    with conn:
        conn.executemany(
            """INSERT INTO energy_5min
                 (slot_utc, slot_local, import_kwh, export_kwh, solar_kwh, grid_q, solar_q)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(slot_utc) DO UPDATE SET
                 slot_local = excluded.slot_local,
                 import_kwh = excluded.import_kwh,
                 export_kwh = excluded.export_kwh,
                 solar_kwh  = excluded.solar_kwh,
                 grid_q     = excluded.grid_q,
                 solar_q    = excluded.solar_q""",
            rows,
        )
    return len(rows)


def recompute_recent(conn: sqlite3.Connection, tz: ZoneInfo, poll_seconds: int, now: int) -> int:
    """Recompute the last 26 h, extended back to the last slot with known grid data."""
    earliest = conn.execute(
        """SELECT MIN(t) FROM (SELECT MIN(ts_utc) AS t FROM p1_reading
                              UNION ALL SELECT MIN(slot_utc) FROM solar_point)"""
    ).fetchone()[0]
    if earliest is None:
        return 0
    last_ok = conn.execute("SELECT MAX(slot_utc) FROM energy_5min WHERE grid_q != 2").fetchone()[0]
    start = now - RECENT_WINDOW
    if last_ok is not None:
        start = min(start, last_ok)
    elif conn.execute("SELECT 1 FROM energy_5min LIMIT 1").fetchone() is not None:
        start = earliest  # grid never worked: rebuild everything (small tables)
    start = max(start - SLOT, floor_slot(earliest))
    return recompute_range(conn, start, now, tz, poll_seconds, now)


def recompute_days(
    conn: sqlite3.Connection, first: date, last: date, tz: ZoneInfo, poll_seconds: int, now: int
) -> int:
    """Full rebuild of local days [first, last] (CLI)."""
    start, _ = day_bounds_utc(first, tz)
    _, end = day_bounds_utc(last, tz)
    return recompute_range(conn, start, end - SLOT, tz, poll_seconds, now)
