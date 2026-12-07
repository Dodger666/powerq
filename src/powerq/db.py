"""SQLite connection and schema migrations (`PRAGMA user_version`)."""

import json
import sqlite3
from pathlib import Path
from typing import Any

SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS p1_reading (
    ts_utc          INTEGER PRIMARY KEY,
    segment         INTEGER NOT NULL DEFAULT 0,
    power_w         REAL,
    import_kwh      REAL NOT NULL,
    export_kwh      REAL NOT NULL,
    import_t1_kwh   REAL, import_t2_kwh REAL,
    export_t1_kwh   REAL, export_t2_kwh REAL,
    tariff          INTEGER,
    avg_power_15m_w REAL,
    monthly_peak_w  REAL
) STRICT;

CREATE TABLE IF NOT EXISTS solar_point (
    slot_utc    INTEGER PRIMARY KEY,
    power_kw    REAL NOT NULL,
    fetched_utc INTEGER NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS solar_daily (
    day_local   TEXT PRIMARY KEY,
    energy_kwh  REAL NOT NULL,
    updated_utc INTEGER NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS energy_5min (
    slot_utc   INTEGER PRIMARY KEY,
    slot_local TEXT NOT NULL,
    import_kwh REAL,
    export_kwh REAL,
    solar_kwh  REAL,
    grid_q     INTEGER NOT NULL DEFAULT 0,
    solar_q    INTEGER NOT NULL DEFAULT 0
) STRICT;
CREATE INDEX IF NOT EXISTS ix_energy_5min_local ON energy_5min(slot_local);

CREATE TABLE IF NOT EXISTS source_status (
    source            TEXT PRIMARY KEY,
    last_ok_utc       INTEGER,
    last_err_utc      INTEGER,
    last_err          TEXT,
    last_payload_json TEXT
) STRICT;
"""

MIGRATIONS: list[str] = [SCHEMA_V1]


def connect(path: Path | str) -> sqlite3.Connection:
    """Open the database (WAL) and apply pending migrations."""
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    # The app uses this connection only from the event-loop thread; tests may
    # touch it from another thread, hence check_same_thread=False.
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    migrate(conn)
    return conn


def migrate(conn: sqlite3.Connection) -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    for number, script in enumerate(MIGRATIONS[version:], start=version + 1):
        conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {number};\nCOMMIT;")


def set_status(
    conn: sqlite3.Connection,
    source: str,
    now: int,
    *,
    error: str | None = None,
    payload: dict[str, Any] | None = None,
) -> None:
    """Record a success (error=None) or a failure for a source."""
    with conn:
        if error is None:
            conn.execute(
                """INSERT INTO source_status (source, last_ok_utc, last_payload_json)
                   VALUES (?, ?, ?)
                   ON CONFLICT(source) DO UPDATE SET
                     last_ok_utc = excluded.last_ok_utc,
                     last_payload_json = COALESCE(excluded.last_payload_json,
                                                  source_status.last_payload_json)""",
                (source, now, json.dumps(payload) if payload is not None else None),
            )
        else:
            conn.execute(
                """INSERT INTO source_status (source, last_err_utc, last_err)
                   VALUES (?, ?, ?)
                   ON CONFLICT(source) DO UPDATE SET
                     last_err_utc = excluded.last_err_utc,
                     last_err = excluded.last_err""",
                (source, now, error[:500]),
            )


def get_status(conn: sqlite3.Connection, source: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM source_status WHERE source = ?", (source,)).fetchone()
    if row is None:
        return None
    status = dict(row)
    raw = status.pop("last_payload_json")
    status["payload"] = json.loads(raw) if raw else None
    return status
