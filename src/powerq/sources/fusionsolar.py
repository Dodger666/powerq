"""Huawei FusionSolar kiosk adapter (unofficial, read-only share link).

Only `realKpi` and `powerCurve` are used. `stationOverview` and
`socialContribution` contain the station address and are discarded.
The share key (kk) is a secret: it must never appear in logs or errors.
"""

import html
import json
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

import aiohttp

from powerq.timeutil import SLOT, local_to_utc

_LABEL_RE = re.compile(r"^(?:(\d{4}-\d{2}-\d{2})[ T])?(\d{2}):(\d{2})(?::\d{2})?$")
GUARD_START = time(23, 50)
GUARD_END = time(0, 30)


class SolarError(Exception):
    """Kiosk unreachable or payload unusable. Messages never contain the kk."""


@dataclass(slots=True)
class SolarSnapshot:
    fetched_utc: int
    day: date
    points: list[tuple[int, float]] = field(default_factory=list)  # (slot_utc, kW)
    daily_kwh: float | None = None
    realtime_kw: float | None = None
    month_kwh: float | None = None
    year_kwh: float | None = None
    lifetime_kwh: float | None = None
    last_point_utc: int | None = None


def _num(value: Any) -> float | None:
    if value is None or value == "-" or value == "":
        return None
    try:
        number = float(value)
    except TypeError, ValueError:
        return None
    return number if math.isfinite(number) else None


def in_midnight_guard(local: datetime) -> bool:
    t = local.time()
    return t >= GUARD_START or t < GUARD_END


def parse_kiosk(body: Any, now_utc: int, tz: ZoneInfo) -> SolarSnapshot:
    """Parse the kiosk response body into a snapshot for the current local day."""
    if not isinstance(body, dict) or body.get("success") is not True:
        raise SolarError("kiosk answered without success")
    try:
        payload = json.loads(html.unescape(body["data"]))
        kpi = payload.get("realKpi") or {}
        curve = payload.get("powerCurve") or {}
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise SolarError(f"unexpected kiosk payload ({type(exc).__name__})") from None

    local = datetime.fromtimestamp(now_utc, tz)
    snap = SolarSnapshot(
        fetched_utc=now_utc,
        day=local.date(),
        realtime_kw=_num(kpi.get("realTimePower")),
        month_kwh=_num(kpi.get("monthEnergy")),
        year_kwh=_num(kpi.get("yearEnergy")),
        lifetime_kwh=_num(kpi.get("cumulativeEnergy")),
    )
    if in_midnight_guard(local):
        return snap  # the curve/daily may belong to either day: skip them

    snap.daily_kwh = _num(kpi.get("dailyEnergy"))
    labels = curve.get("xAxis") or []
    values = curve.get("activePower") or []
    for label, raw in zip(labels, values, strict=False):
        kw = _num(raw)
        match = _LABEL_RE.match(str(label).strip())
        if kw is None or match is None:
            continue
        day_str, hh, mm = match.groups()
        day = date.fromisoformat(day_str) if day_str else snap.day
        if day != snap.day:
            continue
        slot = local_to_utc(datetime(day.year, day.month, day.day, int(hh), int(mm)), tz)
        if slot is None or slot % SLOT or slot > now_utc:
            continue
        snap.points.append((slot, max(kw, 0.0)))
    if snap.points:
        snap.last_point_utc = max(slot for slot, _ in snap.points)
    return snap


class FusionSolarSource:
    def __init__(self, host: str, kk: str, session: aiohttp.ClientSession, tz: ZoneInfo) -> None:
        self._url = f"https://{host}/rest/pvms/web/kiosk/v1/station-kiosk-file"
        self._kk = kk
        self._session = session
        self._tz = tz

    def sanitize(self, message: str) -> str:
        return message.replace(self._kk, "***") if self._kk else message

    async def read(self, now_utc: int) -> SolarSnapshot:
        try:
            async with self._session.get(
                self._url,
                params={"kk": self._kk},
                timeout=aiohttp.ClientTimeout(total=20),
                headers={"Accept": "application/json"},
            ) as resp:
                if resp.status != 200:
                    raise SolarError(f"kiosk HTTP {resp.status}")
                body = await resp.json(content_type=None)
        except TimeoutError:
            raise SolarError("kiosk timeout") from None
        except (aiohttp.ClientError, ValueError) as exc:
            # aiohttp messages may include the URL (with kk): never propagate them.
            raise SolarError(f"kiosk request failed ({type(exc).__name__})") from None
        return parse_kiosk(body, now_utc, self._tz)
