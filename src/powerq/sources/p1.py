"""HomeWizard P1 Meter adapter (local API v1)."""

import time
from dataclasses import dataclass

from aiohttp import ClientSession
from homewizard_energy import HomeWizardEnergyV1
from homewizard_energy.models import Measurement

MAX_ABS_POWER_W = 30_000


class InvalidReadingError(ValueError):
    """The meter answered, but the values are unusable."""


@dataclass(frozen=True, slots=True)
class P1Reading:
    ts_utc: int
    power_w: float | None
    import_kwh: float
    export_kwh: float
    import_t1_kwh: float | None = None
    import_t2_kwh: float | None = None
    export_t1_kwh: float | None = None
    export_t2_kwh: float | None = None
    tariff: int | None = None
    avg_power_15m_w: float | None = None
    monthly_peak_w: float | None = None


def reading_from_measurement(m: Measurement, ts_utc: int) -> P1Reading:
    if m.energy_import_kwh is None or m.energy_export_kwh is None:
        raise InvalidReadingError("meter counters missing")
    if m.power_w is not None and abs(m.power_w) > MAX_ABS_POWER_W:
        raise InvalidReadingError(f"implausible power {m.power_w} W")
    return P1Reading(
        ts_utc=ts_utc,
        power_w=m.power_w,
        import_kwh=m.energy_import_kwh,
        export_kwh=m.energy_export_kwh,
        import_t1_kwh=m.energy_import_t1_kwh,
        import_t2_kwh=m.energy_import_t2_kwh,
        export_t1_kwh=m.energy_export_t1_kwh,
        export_t2_kwh=m.energy_export_t2_kwh,
        tariff=m.tariff,
        avg_power_15m_w=m.average_power_15m_w,
        monthly_peak_w=m.monthly_power_peak_w,
    )


class P1Source:
    def __init__(self, host: str, session: ClientSession) -> None:
        self._api = HomeWizardEnergyV1(host=host, clientsession=session, timeout=10)

    async def read(self) -> P1Reading:
        measurement = await self._api.measurement()
        return reading_from_measurement(measurement, int(time.time()))
