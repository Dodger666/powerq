"""Background polling loops: P1 every minute, FusionSolar every 5 minutes."""

import asyncio
import logging
import sqlite3
import time
from collections.abc import Awaitable, Callable

import aiohttp

from powerq import aggregate, db
from powerq.config import Settings
from powerq.sources.fusionsolar import FusionSolarSource, SolarSnapshot
from powerq.sources.p1 import P1Reading, P1Source

log = logging.getLogger(__name__)

RESET_TOLERANCE_KWH = 0.001


def store_p1(conn: sqlite3.Connection, r: P1Reading) -> int:
    """Insert a reading; returns its segment (incremented on a counter reset)."""
    prev = conn.execute(
        "SELECT segment, import_kwh, export_kwh FROM p1_reading "
        "WHERE ts_utc < ? ORDER BY ts_utc DESC LIMIT 1",
        (r.ts_utc,),
    ).fetchone()
    segment = 0
    if prev is not None:
        segment = prev["segment"]
        if (
            r.import_kwh < prev["import_kwh"] - RESET_TOLERANCE_KWH
            or r.export_kwh < prev["export_kwh"] - RESET_TOLERANCE_KWH
        ):
            segment += 1
            log.warning("P1 meter counter reset detected (segment %d)", segment)
    with conn:
        conn.execute(
            """INSERT OR REPLACE INTO p1_reading
                 (ts_utc, segment, power_w, import_kwh, export_kwh, import_t1_kwh, import_t2_kwh,
                  export_t1_kwh, export_t2_kwh, tariff, avg_power_15m_w, monthly_peak_w)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                r.ts_utc, segment, r.power_w, r.import_kwh, r.export_kwh,
                r.import_t1_kwh, r.import_t2_kwh, r.export_t1_kwh, r.export_t2_kwh,
                r.tariff, r.avg_power_15m_w, r.monthly_peak_w,
            ),
        )  # fmt: skip
    return segment


def store_solar(conn: sqlite3.Connection, snap: SolarSnapshot) -> None:
    with conn:
        conn.executemany(
            """INSERT INTO solar_point (slot_utc, power_kw, fetched_utc) VALUES (?, ?, ?)
               ON CONFLICT(slot_utc) DO UPDATE SET
                 power_kw = excluded.power_kw, fetched_utc = excluded.fetched_utc""",
            [(slot, kw, snap.fetched_utc) for slot, kw in snap.points],
        )
        if snap.daily_kwh is not None:
            conn.execute(
                """INSERT INTO solar_daily (day_local, energy_kwh, updated_utc) VALUES (?, ?, ?)
                   ON CONFLICT(day_local) DO UPDATE SET
                     energy_kwh = MAX(solar_daily.energy_kwh, excluded.energy_kwh),
                     updated_utc = excluded.updated_utc""",
                (snap.day.isoformat(), snap.daily_kwh, snap.fetched_utc),
            )


def solar_payload(snap: SolarSnapshot) -> dict[str, float | int | None]:
    return {
        "realtime_kw": snap.realtime_kw,
        "daily_kwh": snap.daily_kwh,
        "month_kwh": snap.month_kwh,
        "year_kwh": snap.year_kwh,
        "lifetime_kwh": snap.lifetime_kwh,
        "last_point_utc": snap.last_point_utc,
    }


class Collector:
    def __init__(
        self,
        conn: sqlite3.Connection,
        settings: Settings,
        session: aiohttp.ClientSession,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.conn = conn
        self.settings = settings
        self.clock = clock
        self.p1 = P1Source(settings.p1_host, session)
        self.solar: FusionSolarSource | None = None
        if settings.fusionsolar_kk is not None:
            self.solar = FusionSolarSource(
                settings.fusionsolar_host,
                settings.fusionsolar_kk.get_secret_value(),
                session,
                settings.tz,
            )
        self._failing: dict[str, bool] = {}

    def recompute(self) -> None:
        now = int(self.clock())
        count = aggregate.recompute_recent(
            self.conn, self.settings.tz, self.settings.p1_poll_seconds, now
        )
        log.debug("recomputed %d slots", count)

    def _ok(self, source: str, payload: dict | None = None) -> None:
        db.set_status(self.conn, source, int(self.clock()), payload=payload)
        if self._failing.pop(source, False):
            log.info("%s source recovered", source)

    def _fail(self, source: str, message: str) -> None:
        db.set_status(self.conn, source, int(self.clock()), error=message)
        level = logging.DEBUG if self._failing.get(source) else logging.WARNING
        log.log(level, "%s poll failed: %s", source, message)
        self._failing[source] = True

    async def poll_p1(self) -> None:
        try:
            reading = await self.p1.read()
            store_p1(self.conn, reading)
        except Exception as exc:  # noqa: BLE001 - keep polling whatever happens
            self._fail("p1", f"{type(exc).__name__}: {exc}")
            return
        self._ok("p1", {"power_w": reading.power_w, "ts_utc": reading.ts_utc})
        self.recompute()

    async def poll_solar(self) -> None:
        assert self.solar is not None
        try:
            snap = await self.solar.read(int(self.clock()))
            store_solar(self.conn, snap)
        except Exception as exc:  # noqa: BLE001
            self._fail("solar", self.solar.sanitize(f"{type(exc).__name__}: {exc}"))
            return
        self._ok("solar", solar_payload(snap))
        self.recompute()

    async def _loop(self, poll: Callable[[], Awaitable[None]], interval: int) -> None:
        while True:
            started = time.monotonic()
            try:
                await poll()
            except Exception:
                log.exception("unexpected error in poll loop")
            await asyncio.sleep(max(1.0, interval - (time.monotonic() - started)))

    async def run_p1(self) -> None:
        await self._loop(self.poll_p1, self.settings.p1_poll_seconds)

    async def run_solar(self) -> None:
        await self._loop(self.poll_solar, self.settings.solar_poll_seconds)
