from datetime import datetime

import pytest
from conftest import TZ, utc
from fastapi.testclient import TestClient

from powerq import db
from powerq.aggregate import recompute_range
from powerq.collector import store_p1, store_solar
from powerq.config import Settings
from powerq.main import create_app
from powerq.sources.fusionsolar import SolarSnapshot
from powerq.sources.p1 import P1Reading

NOW = utc(2026, 6, 1, 14, 2)


@pytest.fixture
def client(tmp_path):
    settings = Settings(_env_file=None, powerq_db_path=tmp_path / "api.db", fusionsolar_kk="x")
    app = create_app(settings, start_background=False)
    app.state.clock = lambda: NOW
    with TestClient(app) as c:
        conn = app.state.conn
        start = utc(2026, 6, 1, 12, 0)
        for i in range(0, 121):
            store_p1(conn, P1Reading(start + i * 60, 600.0 - i * 10, 10 + i * 0.002, 5 + i * 0.001))
        points = [(start + i * 300, 2.4) for i in range(24)]
        store_solar(conn, SolarSnapshot(NOW, datetime(2026, 6, 1).date(), points, daily_kwh=None,
                                        realtime_kw=2.4, last_point_utc=points[-1][0]))  # fmt: skip
        db.set_status(conn, "p1", NOW - 30)
        db.set_status(conn, "solar", NOW - 60, payload={"realtime_kw": 2.4,
                      "last_point_utc": points[-1][0], "month_kwh": 100.0})  # fmt: skip
        recompute_range(conn, start, NOW, TZ, 60, NOW)
        yield c


def test_energy_day_has_24_hour_buckets(client):
    r = client.get("/api/energy", params={"level": "day", "at": "2026-06-01"})
    assert r.status_code == 200
    data = r.json()
    assert [b["key"] for b in data["buckets"]][:2] == ["2026-06-01T00", "2026-06-01T01"]
    assert len(data["buckets"]) == 24
    b12 = data["buckets"][12]
    assert b12["import_kwh"] == pytest.approx(0.12, abs=1e-6)
    assert b12["solar_kwh"] == pytest.approx(2.4, abs=1e-6)
    assert b12["self_kwh"] == pytest.approx(2.4 - b12["export_kwh"], abs=1e-6)
    assert data["child_level"] == "hour"
    assert data["next_at"] is None  # tomorrow is in the future
    assert data["prev_at"] is None  # no data before today
    t = data["totals"]
    assert t["consumption_kwh"] == pytest.approx(t["import_kwh"] + t["self_kwh"], abs=1e-3)


def test_energy_levels(client):
    for level, at, n in [("all", "", 1), ("year", "2026", 12), ("month", "2026-06", 30),
                         ("hour", "2026-06-01T12", 12)]:  # fmt: skip
        r = client.get("/api/energy", params={"level": level, "at": at})
        assert r.status_code == 200, r.text
        assert len(r.json()["buckets"]) == n


@pytest.mark.parametrize(
    ("level", "at"),
    [("day", "2026-13-01"), ("day", "2026-06"), ("week", "2026"), ("hour", "2026-06-01")],
)
def test_energy_rejects_bad_params(client, level, at):
    assert client.get("/api/energy", params={"level": level, "at": at}).status_code == 422


def test_solar_without_grid_is_not_counted_as_self_consumed(client):
    conn = client.app.state.conn
    start = utc(2026, 6, 1, 10, 0)
    points = [(start + i * 300, 1.2) for i in range(12)]
    store_solar(conn, SolarSnapshot(NOW, datetime(2026, 6, 1).date(), points))
    recompute_range(conn, start, NOW, TZ, 60, NOW)
    data = client.get("/api/energy", params={"level": "day", "at": "2026-06-01"}).json()
    b10 = data["buckets"][10]
    assert b10["solar_kwh"] == pytest.approx(1.2)
    assert b10["import_kwh"] is None
    assert b10["self_kwh"] is None and b10["consumption_kwh"] is None
    assert b10["missing"] is True
    assert "_solar_matched" not in b10
    t = data["totals"]
    matched_solar = data["buckets"][12]["solar_kwh"] + data["buckets"][13]["solar_kwh"]
    assert t["solar_kwh"] == pytest.approx(1.2 + matched_solar, abs=1e-3)
    assert t["self_consumption_rate"] == pytest.approx(t["self_kwh"] / matched_solar, abs=1e-3)


def test_power_series(client):
    r = client.get("/api/power", params={"level": "hour", "at": "2026-06-01T12"})
    assert r.status_code == 200
    data = r.json()
    assert len(data["grid_w"]) == 60
    assert len(data["solar_w"]) == 12
    assert data["house_w_est"][0][1] == pytest.approx(600 + 2400)
    assert client.get("/api/power", params={"level": "month", "at": "2026-06"}).status_code == 422


def test_live_and_health(client):
    live = client.get("/api/live").json()
    assert live["grid_power_w"] == pytest.approx(600 - 1200)
    assert live["solar_power_w"] == 2400
    assert live["source_kpi"] == {"month": 100.0}
    health = client.get("/api/health").json()
    assert health["sources"]["p1"]["stale"] is False
    assert health["sources"]["solar"]["stale"] is False


def test_live_house_estimate_when_inverter_asleep(client):
    conn = client.app.state.conn
    old = NOW - 2 * 3600
    db.set_status(conn, "solar", NOW - 60, payload={"realtime_kw": 2.4, "last_point_utc": old})
    assert client.get("/api/live").json()["house_power_w_est"] is None  # stale, still producing
    db.set_status(conn, "solar", NOW - 60, payload={"realtime_kw": 0.0, "last_point_utc": old})
    live = client.get("/api/live").json()
    assert live["house_power_w_est"] == pytest.approx(live["grid_power_w"])  # night: house = grid


def test_static_and_security_headers(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert client.get("/api/health").headers["cache-control"] == "no-store"
    assert client.get("/docs").status_code == 404
