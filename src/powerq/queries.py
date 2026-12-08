"""Read-side queries for the API (energy buckets, power series, live, health)."""

import re
import sqlite3
from calendar import monthrange
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from powerq import db
from powerq.timeutil import SLOT, day_bounds_utc, floor_slot, local_to_utc

Level = Literal["all", "year", "month", "day", "hour"]

CHILD: dict[str, str | None] = {
    "all": "year",
    "year": "month",
    "month": "day",
    "day": "hour",
    "hour": None,
}
PREFIX_LEN = {"all": 4, "year": 7, "month": 10, "day": 13, "hour": 16}
AT_RE = {
    "all": re.compile(r"^$"),
    "year": re.compile(r"^\d{4}$"),
    "month": re.compile(r"^\d{4}-\d{2}$"),
    "day": re.compile(r"^\d{4}-\d{2}-\d{2}$"),
    "hour": re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}$"),
}
AT_FMT = {"year": "%Y", "month": "%Y-%m", "day": "%Y-%m-%d", "hour": "%Y-%m-%dT%H"}
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

P1_STALE_S = 300
SOLAR_STALE_S = 1200
BACKUP_STALE_S = 2 * 86400

# Self-consumption is only known when the grid flows are known for the same slot.
SELF_SQL = (
    "CASE WHEN import_kwh IS NULL THEN NULL ELSE "
    "MIN(MAX(COALESCE(solar_kwh,0) - COALESCE(export_kwh,0), 0), COALESCE(solar_kwh,0)) END"
)


class QueryError(ValueError):
    """Invalid request parameters (mapped to HTTP 422)."""


@dataclass(frozen=True, slots=True)
class Period:
    level: str
    at: str
    start: datetime | None  # naive local; None for "all"
    end: datetime | None


def parse_period(level: str, at: str) -> Period:
    if level not in AT_RE:
        raise QueryError("invalid level")
    if not AT_RE[level].fullmatch(at):
        raise QueryError(f"invalid 'at' for level {level}")
    if level == "all":
        return Period(level, at, None, None)
    try:
        start = datetime.strptime(at, AT_FMT[level])
    except ValueError:
        raise QueryError("invalid date") from None
    return Period(level, at, start, shift(level, start, 1))


def shift(level: str, start: datetime, n: int) -> datetime:
    match level:
        case "year":
            return start.replace(year=start.year + n)
        case "month":
            month = start.month - 1 + n
            return start.replace(year=start.year + month // 12, month=month % 12 + 1)
        case "day":
            return start + timedelta(days=n)
        case _:
            return start + timedelta(hours=n)


def _bucket_axis(period: Period, years: tuple[int, int] | None) -> list[tuple[str, str]]:
    """Full list of (key, label) for the buckets of a period."""
    match period.level:
        case "all":
            if years is None:
                return []
            return [(str(y), str(y)) for y in range(years[0], years[1] + 1)]
        case "year":
            return [(f"{period.at}-{m:02d}", MONTHS[m - 1]) for m in range(1, 13)]
        case "month":
            assert period.start is not None
            days = monthrange(period.start.year, period.start.month)[1]
            return [(f"{period.at}-{d:02d}", str(d)) for d in range(1, days + 1)]
        case "day":
            return [(f"{period.at}T{h:02d}", f"{h:02d}:00") for h in range(24)]
        case _:
            hh = period.at[-2:]
            return [(f"{period.at}:{m:02d}", f"{hh}:{m:02d}") for m in range(0, 60, 5)]


def _r(value: float | None) -> float | None:
    return None if value is None else round(value, 4)


def totals(rows: list[dict[str, Any]]) -> dict[str, float | None]:
    t = {
        k: sum(r.get(k) or 0.0 for r in rows)
        for k in ("import_kwh", "export_kwh", "solar_kwh", "self_kwh", "consumption_kwh")
    }
    # Rates only over slots where both grid and solar are known.
    solar_matched = sum(r.get("_solar_matched") or 0.0 for r in rows)
    out: dict[str, float | None] = {k: round(v, 4) for k, v in t.items()}
    out["self_consumption_rate"] = (
        round(t["self_kwh"] / solar_matched, 4) if solar_matched > 0 else None
    )
    out["self_sufficiency_rate"] = (
        round(t["self_kwh"] / t["consumption_kwh"], 4) if t["consumption_kwh"] > 0 else None
    )
    return out


def _local_key(dt: datetime, level: str) -> str:
    return "" if level == "all" else dt.strftime(AT_FMT[level])


def energy(conn: sqlite3.Connection, level: str, at: str, now: int, tz: ZoneInfo) -> dict:
    period = parse_period(level, at)
    n = PREFIX_LEN[level]
    lo = period.start.strftime("%Y-%m-%dT%H:%M") if period.start else "0000"
    hi = period.end.strftime("%Y-%m-%dT%H:%M") if period.end else "9999"
    rows = conn.execute(
        f"""SELECT substr(slot_local, 1, {n}) AS k,
                   SUM(import_kwh) AS import_kwh, SUM(export_kwh) AS export_kwh,
                   SUM(solar_kwh) AS solar_kwh, SUM({SELF_SQL}) AS self_kwh,
                   SUM(CASE WHEN import_kwh IS NOT NULL THEN solar_kwh END) AS solar_matched,
                   MAX(grid_q) AS grid_q, MAX(solar_q) AS solar_q, COUNT(*) AS slots
            FROM energy_5min
            WHERE slot_local >= ? AND slot_local < ?
            GROUP BY k""",  # noqa: S608 - n comes from a fixed dict
        (lo, hi),
    ).fetchall()
    by_key = {r["k"]: r for r in rows}

    bounds = conn.execute("SELECT MIN(slot_local), MAX(slot_local) FROM energy_5min").fetchone()
    first_local, _ = bounds
    years = None
    if first_local:
        years = (int(first_local[:4]), datetime.fromtimestamp(now, tz).year)

    buckets = []
    for key, label in _bucket_axis(period, years):
        r = by_key.get(key)
        if r is None:
            buckets.append({
                "key": key, "label": label, "import_kwh": None, "export_kwh": None,
                "solar_kwh": None, "self_kwh": None, "consumption_kwh": None,
                "estimated": False, "missing": False, "slots": 0,
            })  # fmt: skip
            continue
        self_kwh = r["self_kwh"]
        imp = r["import_kwh"]
        buckets.append({
            "key": key,
            "label": label,
            "import_kwh": _r(imp),
            "export_kwh": _r(r["export_kwh"]),
            "solar_kwh": _r(r["solar_kwh"]),
            "self_kwh": _r(self_kwh),
            "consumption_kwh": None if imp is None else _r(imp + (self_kwh or 0.0)),
            "estimated": r["grid_q"] == 1 or r["solar_q"] == 1,
            "missing": r["grid_q"] == 2 or r["solar_q"] == 2,
            "slots": r["slots"],
            "_solar_matched": r["solar_matched"],
        })  # fmt: skip

    prev_at = next_at = None
    if period.start is not None:
        now_key = _local_key(datetime.fromtimestamp(now, tz).replace(tzinfo=None), level)
        prev_key = _local_key(shift(level, period.start, -1), level)
        next_key = _local_key(shift(level, period.start, 1), level)
        if first_local and first_local < lo:
            prev_at = prev_key
        if next_key <= now_key:
            next_at = next_key

    period_totals = totals(buckets)
    for b in buckets:
        b.pop("_solar_matched", None)

    return {
        "level": level,
        "at": at,
        "buckets": buckets,
        "totals": period_totals,
        "prev_at": prev_at,
        "next_at": next_at,
        "child_level": CHILD[level],
    }


def power(conn: sqlite3.Connection, level: str, at: str, tz: ZoneInfo, poll_seconds: int) -> dict:
    """Grid (60 s), solar (5 min) and estimated house power for a local day or hour."""
    if level not in ("day", "hour"):
        raise QueryError("power is available for level day or hour")
    period = parse_period(level, at)
    assert period.start is not None
    if level == "day":
        start, end = day_bounds_utc(period.start.date(), tz)
    else:
        start = local_to_utc(period.start, tz)
        if start is None:
            raise QueryError("this local hour does not exist (DST change)")
        end = start + 3600

    solar = dict(
        conn.execute(
            "SELECT slot_utc, power_kw FROM solar_point WHERE slot_utc >= ? AND slot_utc < ? "
            "ORDER BY slot_utc",
            (start, end),
        ).fetchall()
    )
    grid: list[list[float | None]] = []
    house: list[list[float | None]] = []
    prev_ts = None
    for ts, w in conn.execute(
        "SELECT ts_utc, power_w FROM p1_reading WHERE ts_utc >= ? AND ts_utc < ? ORDER BY ts_utc",
        (start, end),
    ):
        if prev_ts is not None and ts - prev_ts > 3 * poll_seconds:
            grid.append([(prev_ts + poll_seconds) * 1000, None])  # break the line on gaps
            house.append([(prev_ts + poll_seconds) * 1000, None])
        prev_ts = ts
        grid.append([ts * 1000, w])
        kw = solar.get(floor_slot(ts))
        house.append([ts * 1000, None if w is None or kw is None else round(w + kw * 1000, 1)])

    return {
        "level": level,
        "at": at,
        "from_ms": start * 1000,
        "to_ms": end * 1000,
        "grid_w": grid,
        "solar_w": [[s * 1000, round(kw * 1000, 1)] for s, kw in solar.items()],
        "house_w_est": house,
        "slot_seconds": SLOT,
    }


def live(conn: sqlite3.Connection, now: int, tz: ZoneInfo) -> dict:
    p1 = conn.execute(
        "SELECT ts_utc, power_w FROM p1_reading ORDER BY ts_utc DESC LIMIT 1"
    ).fetchone()
    grid_w = p1["power_w"] if p1 else None
    grid_ts = p1["ts_utc"] if p1 else None

    status = db.get_status(conn, "solar")
    payload = (status or {}).get("payload") or {}
    solar_kw = payload.get("realtime_kw")
    solar_w = None if solar_kw is None else round(solar_kw * 1000, 1)
    solar_ts = payload.get("last_point_utc")
    solar_fresh = (
        status is not None and status["last_ok_utc"] is not None
        and now - status["last_ok_utc"] <= SOLAR_STALE_S
        and solar_ts is not None
        and (now - solar_ts <= SOLAR_STALE_S or solar_w == 0)  # 0 W: inverter asleep
    )  # fmt: skip
    house = None
    if grid_w is not None and solar_w is not None and solar_fresh:
        house = round(grid_w + solar_w, 1)

    today = datetime.fromtimestamp(now, tz).date()
    kpi = {
        k: payload.get(f"{k}_kwh")
        for k in ("daily", "month", "year", "lifetime")
        if payload.get(f"{k}_kwh") is not None
    }
    return {
        "grid_power_w": grid_w,
        "grid_ts": grid_ts,
        "solar_power_w": solar_w,
        "solar_ts": solar_ts,
        "house_power_w_est": house,
        "today": energy(conn, "day", today.isoformat(), now, tz)["totals"],
        "today_at": today.isoformat(),
        "source_kpi": kpi,
    }


def health(conn: sqlite3.Connection, now: int, solar_enabled: bool, version: str) -> dict:
    sources: dict[str, dict] = {}
    for name, limit in (("p1", P1_STALE_S), ("solar", SOLAR_STALE_S), ("backup", BACKUP_STALE_S)):
        s = db.get_status(conn, name) or {}
        last_ok, last_err = s.get("last_ok_utc"), s.get("last_err_utc")
        if name == "backup":
            stale = (last_ok is not None and now - last_ok > limit) or (
                last_err is not None and (last_ok is None or last_err > last_ok)
            )
        else:
            stale = last_ok is None or now - last_ok > limit
        sources[name] = {
            "enabled": solar_enabled if name == "solar" else True,
            "last_ok": last_ok,
            "last_err": last_err,
            "last_err_msg": s.get("last_err"),
            "stale": bool(stale),
        }
    return {"version": version, "now": now, "sources": sources}
