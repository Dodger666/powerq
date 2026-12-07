import json
from pathlib import Path

import pytest
from homewizard_energy.models import Measurement

from powerq.collector import store_p1
from powerq.sources.p1 import InvalidReadingError, P1Reading, reading_from_measurement

FIXTURE = Path(__file__).parent / "fixtures" / "p1_v1_data.json"


def test_v1_fixture_maps_to_reading():
    m = Measurement.from_json(FIXTURE.read_text())
    r = reading_from_measurement(m, 1_000)
    data = json.loads(FIXTURE.read_text())
    assert r.power_w == data["active_power_w"]
    assert r.import_kwh == data["total_power_import_kwh"]
    assert r.export_kwh == data["total_power_export_kwh"]
    assert r.import_t1_kwh == data["total_power_import_t1_kwh"]
    assert r.tariff == data["active_tariff"]
    assert r.monthly_peak_w == data["montly_power_peak_w"]


def test_rejects_missing_counters_and_absurd_power():
    with pytest.raises(InvalidReadingError):
        reading_from_measurement(Measurement(power_w=100.0), 1)
    with pytest.raises(InvalidReadingError):
        reading_from_measurement(
            Measurement(power_w=50_000.0, energy_import_kwh=1.0, energy_export_kwh=1.0), 1
        )


def test_counter_reset_starts_new_segment(conn):
    assert store_p1(conn, P1Reading(100, 0.0, 10.0, 5.0)) == 0
    assert store_p1(conn, P1Reading(160, 0.0, 10.0005, 5.0)) == 0  # jitter tolerated
    assert store_p1(conn, P1Reading(220, 0.0, 0.2, 5.0)) == 1
    assert store_p1(conn, P1Reading(280, 0.0, 0.3, 5.0)) == 1
