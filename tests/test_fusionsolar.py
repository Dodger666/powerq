import html
import json

import pytest
from conftest import TZ, utc

from powerq.sources.fusionsolar import FusionSolarSource, SolarError, parse_kiosk


def kiosk_body(labels, values, daily="12.34", realtime="1.5"):
    payload = {
        "realKpi": {
            "realTimePower": realtime,
            "dailyEnergy": daily,
            "monthEnergy": "100.5",
            "yearEnergy": "2000",
            "cumulativeEnergy": "5000.25",
        },
        "powerCurve": {"xAxis": labels, "activePower": values},
        "stationOverview": {"stationAddr": "SECRET STREET 1"},
        "socialContribution": {"co2": 1},
    }
    return {"success": True, "data": html.escape(json.dumps(payload))}


def test_parse_curve_and_kpis():
    now = utc(2026, 6, 1, 12, 7)
    body = kiosk_body(["11:50", "11:55", "12:00", "12:05"], ["1.0", "2.5", "-", "-"])
    snap = parse_kiosk(body, now, TZ)
    assert snap.points == [(utc(2026, 6, 1, 11, 50), 1.0), (utc(2026, 6, 1, 11, 55), 2.5)]
    assert snap.daily_kwh == pytest.approx(12.34)
    assert snap.realtime_kw == 1.5
    assert snap.lifetime_kwh == pytest.approx(5000.25)
    assert snap.last_point_utc == utc(2026, 6, 1, 11, 55)
    assert "SECRET" not in repr(snap)


def test_midnight_guard_skips_curve_and_daily():
    snap = parse_kiosk(kiosk_body(["00:00"], ["0"]), utc(2026, 6, 2, 0, 10), TZ)
    assert snap.points == []
    assert snap.daily_kwh is None
    assert snap.month_kwh == pytest.approx(100.5)


def test_nonexistent_dst_labels_are_skipped():
    now = utc(2026, 3, 29, 12, 0)
    snap = parse_kiosk(kiosk_body(["01:55", "02:00", "02:30", "03:00"], ["0"] * 4), now, TZ)
    assert [s for s, _ in snap.points] == [utc(2026, 3, 29, 1, 55), utc(2026, 3, 29, 3, 0)]


def test_unsuccessful_response_raises():
    with pytest.raises(SolarError):
        parse_kiosk({"success": False}, 0, TZ)
    with pytest.raises(SolarError):
        parse_kiosk({"success": True, "data": "not json"}, 0, TZ)


def test_sanitize_hides_kk():
    src = FusionSolarSource("example.invalid", "abc123SECRET", session=None, tz=TZ)
    assert "abc123SECRET" not in src.sanitize("GET https://x/?kk=abc123SECRET failed")
