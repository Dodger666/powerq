# Technical Specification: powerQ – Home Solar & Grid Energy Monitor

**Document Version**: 1.1
**Created**: 2026-12-05
**Last Updated**: 2026-12-07 (aligned with the phase-1 implementation)
**Author**: The Architect (AI-Assisted)
**Status**: Draft
**Related Functional Spec**: [powerq-functional-spec.md](../functional/powerq-functional-spec.md)

---

## 1. Technical Summary

powerQ is a **single Python process** (FastAPI and Uvicorn) running directly on the home Linux server, in a `uv`-managed virtual environment. No Docker, no database server and no other service: **the whole backend lives inside the FastAPI app**. It does four things:

1. **Collects data.** Two asyncio background loops, started in the FastAPI lifespan:
   - Every 60 s it reads the **HomeWizard P1 Meter** through local API v1 (`GET http://<P1_HOST>/api/v1/data`, no auth), using the official `python-homewizard-energy` library.
   - Every 5 min it reads the **FusionSolar kiosk** JSON.
2. **Aggregates.** After each poll, an idempotent job recomputes a `energy_5min` table:
   - Grid energy comes from **interpolated meter counter differences**.
   - Solar energy comes from the 5-minute curve, scaled to `dailyEnergy`.
3. **Serves.** A small read-only JSON API, plus a static HTML/JS page that uses **Apache ECharts** (vendored, no build step).
4. **Backs up.** A nightly in-process task copies the SQLite database with the `sqlite3` online backup API.

Storage is **SQLite** (stdlib, WAL mode). There is no authentication: the app is LAN only, as the owner decided.

## 2. Architecture Overview

### 2.1 High-Level Architecture

```mermaid
graph TB
    subgraph "Home LAN"
        P1[HomeWizard P1 Meter<br/>HWE-P1 · local API v1]
        BR[Browser<br/>desktop / phone]
        subgraph "Linux server"
            subgraph "powerq · 1 uvicorn process (FastAPI)"
                C1[P1 poller<br/>every 60 s]
                C2[Solar poller<br/>every 5 min]
                AG[Aggregator<br/>energy_5min]
                API[FastAPI JSON API]
                ST[Static UI<br/>HTML + JS + ECharts]
            end
            DB[(SQLite file<br/>data/powerq.db)]
        end
    end
    FS[Huawei FusionSolar<br/>kiosk endpoint · cloud]

    C1 -->|HTTP GET /api/v1/data| P1
    C2 -->|HTTPS| FS
    C1 --> DB
    C2 --> DB
    C1 --> AG
    C2 --> AG
    AG --> DB
    API --> DB
    BR -->|HTTP :8000| ST
    BR -->|fetch /api/*| API
```

### 2.2 Component Diagram

| Component | Module | Responsibility |
|-----------|--------|----------------|
| Config | `powerq/config.py` | Load settings from the environment or `.env` with `pydantic-settings`; validate them |
| DB | `powerq/db.py` | Open the connection (WAL), apply the schema at startup (`PRAGMA user_version` migrations), and provide query helpers |
| P1 source | `powerq/sources/p1.py` | Adapter: `async read() -> P1Reading`. Wraps `HomeWizardEnergyV1` |
| Solar source | `powerq/sources/fusionsolar.py` | Adapter: `async read() -> SolarSnapshot` (curve, daily, realtime). Parses the kiosk JSON |
| Collector | `powerq/collector.py` | Polling loops, error handling and backoff, source status, aggregator trigger |
| Aggregator | `powerq/aggregate.py` | Pure functions: counter interpolation, slot energy, solar scaling, UPSERT into `energy_5min` |
| Backup | `powerq/backup.py` | Nightly `sqlite3` online backup to `data/backup/` and pruning of copies older than 14 days |
| API | `powerq/api.py` | FastAPI routers: `/api/live`, `/api/energy`, `/api/power`, `/api/health` |
| App | `powerq/main.py` | FastAPI app, lifespan (start and stop the collector and backup tasks), static file mount |
| CLI | `powerq/cli.py` | `recompute --from --to` |
| UI | `powerq/static/` | `index.html`, `app.js` (ES module), `style.css`, `vendor/echarts.min.js` |

### 2.3 Architecture Decision Records (ADRs)

#### ADR-001: SQLite instead of a time-series database

- **Status**: Accepted
- **Context**: About 525k P1 rows per year (60 s), about 105k 5-minute slots per year, a single writer and a single user.
- **Decision**: SQLite through the stdlib `sqlite3` module, WAL mode, no ORM.
- **Consequences**:
  - (+) No extra service and a single-file backup. Year queries over about 105k rows take milliseconds.
  - (−) No built-in retention or downsampling. Not needed at this volume.
- **Alternatives Considered**:
  - InfluxDB or TimescaleDB: an extra service to install and operate.
  - Home Assistant recorder: rejected earlier (option A).

#### ADR-002: Grid energy from counter differences, not from integrating power

- **Status**: Accepted
- **Context**: Sampling power every 60 s misses short peaks. The meter's cumulative kWh registers are exact.
- **Decision**: Energy in an interval = interpolated counter at the end − interpolated counter at the start. Power is used for display only.
- **Consequences**:
  - (+) Exact totals, independent of poll rate and gaps.
  - (−) The resolution inside a gap is estimated (linear).
- **Alternatives Considered**: Riemann sum of `power_w`, rejected as inaccurate.

#### ADR-003: HomeWizard local API v1 for now, through `python-homewizard-energy`

- **Status**: Accepted (owner decision, 2026-12-05). Revisit when HomeWizard announces a removal date for v1.
- **Context**:
  - v1 already works on this P1 Meter: plain HTTP on the LAN, no token, no pairing.
  - HomeWizard states that v1 is feature-frozen and will be removed in the future, and recommends v2 (token + HTTPS).
  - The official library (`python-homewizard-energy` 10.4.x, Apache-2.0, used by Home Assistant) provides `HomeWizardEnergyV1` and `HomeWizardEnergyV2`. Both return the **same `Measurement` model** (v2 field names such as `energy_import_kwh`, `power_w`), with serialised requests and backoff.
- **Decision**:
  - Use `HomeWizardEnergyV1(host=P1_HOST)` and its `measurement()` method.
  - No v2 code, token or pairing command for now.
- **Consequences**:
  - (+) Zero setup; simplest option.
  - (+) A later move to v2 only touches `sources/p1.py` and `.env` (swap the client class, add a token and the `identifier` for TLS). The schema and aggregation stay the same.
  - (−) Plain, unauthenticated HTTP on the LAN. The data is read-only meter data, which is acceptable on a home LAN.
  - (−) Grid collection stops if a firmware update disables v1. This shows up as a red P1 status in the UI.
- **Alternatives Considered**:
  - v2 now: more future-proof, but needs a token and pairing. Deferred.
  - Raw `aiohttp` GET on `/api/v1/data`: viable, but the library already gives the forward-compatible model.

#### ADR-004: Unofficial FusionSolar kiosk for solar data, behind a replaceable adapter

- **Status**: Accepted (with known risk)
- **Context**:
  - The P1 meter cannot see production.
  - The official Northbound API needs installer involvement.
  - The kiosk link gives today's 5-minute curve and the daily, month, year and lifetime totals.
- **Decision**:
  - Poll the kiosk every 5 min.
  - Keep the `SolarSource` protocol small, so that a Modbus TCP adapter can replace it later.
- **Consequences**:
  - (+) Works now, with no installer and no hardware.
  - (−) Undocumented and may change. About 10 minutes of lag. Today only, so the collector must run every day.
- **Alternatives Considered**:
  - Modbus TCP to the SUN2000 inverter: preferred in the future.
  - Northbound API.

#### ADR-005: No frontend build step

- **Status**: Accepted
- **Decision**:
  - A single `index.html` with a native ES module `app.js`.
  - ECharts 6.1.0 `echarts.min.js` vendored in `static/vendor/`.
  - No CDN, no npm and no framework.
- **Consequences**:
  - (+) Zero toolchain and works offline on the LAN.
  - (−) The UI code must stay small. It is about 2 views, so this is fine.

#### ADR-006: A single process with in-process asyncio loops

- **Status**: Accepted
- **Decision**:
  - The collectors, the aggregator and the nightly backup run as `asyncio` tasks created in the FastAPI `lifespan`, and are cancelled cleanly on shutdown.
  - No APScheduler, Celery, cron or any other external scheduler.
  - Uvicorn runs with **exactly 1 worker**, to avoid duplicate collectors.
- **Consequences**:
  - (+) One process, one log, one thing to start.
  - (−) The API and the collectors restart together. This is acceptable: the counters make gaps lossless for grid data.

#### ADR-008: No Docker; run with `uv` directly, started at boot by a systemd unit

- **Status**: Accepted (owner decision, 2026-12-05)
- **Context**:
  - The app is one Python process with an embedded SQLite file. There is no companion service (no database server, no broker, no proxy) to orchestrate.
  - Docker would only add packaging, an auto-restart policy and isolation, at the cost of another tool to install and maintain.
- **Decision**:
  - Install with `uv sync --frozen` into `.venv` in the project folder, and run `uvicorn powerq.main:app --workers 1`.
  - Use a small **systemd unit**. It is not an extra service: it is just how Linux starts a program at boot and restarts it if it crashes. It also provides sandboxing options and log collection (journald).
- **Consequences**:
  - (+) Nothing to install beyond `uv`; uv downloads Python 3.14 itself.
  - (+) Simpler updates: `git pull && uv sync --frozen && systemctl restart powerq`.
  - (−) Less isolation than a container. Mitigated by a dedicated user and systemd hardening options (section 6.2).
- **Alternatives Considered**:
  - Docker Compose: rejected as unnecessary.
  - Starting by hand in `tmux`/`nohup`: does not survive a reboot or crash (fails FR-014). Fine for development only.

#### ADR-007: Store UTC; bucket by a precomputed local-time string

- **Status**: Accepted
- **Context**: Calendar periods must follow Europe/Brussels, including DST. SQLite's `localtime` depends on the server's time zone.
- **Decision**:
  - Store `slot_utc` (epoch seconds) and also `slot_local` (`YYYY-MM-DDTHH:MM`), computed with `zoneinfo` when writing.
  - Group with `substr(slot_local, 1, n)`.
- **Consequences**:
  - (+) Simple, fast and correct SQL. 23- and 25-hour days come out naturally.
  - (−) In the duplicated fall-back hour (02:00–03:00), the `hour` bucket holds 24 slots. This is documented and harmless (at night).

## 3. Technology Stack

### 3.1 Core Technologies

| Layer | Technology | Version | Justification |
|-------|------------|---------|---------------|
| Runtime | Python | 3.14.x | Current stable bugfix line. 3.15 was released 2026-10, so wait for dependency wheels to settle. |
| Web framework | FastAPI | 0.165.x (plain `fastapi`) | Async, lifespan hooks, validation. The `[standard]` extra is not used: it pulls `fastapi-cloud-cli` and `sentry-sdk`, which are not needed. |
| ASGI server | Uvicorn | 0.56.x (`uvicorn[standard]`) | Standard; 1 worker |
| P1 client | python-homewizard-energy | 10.4.x | Official; `HomeWizardEnergyV1` now, same model as V2 for a later migration |
| HTTP client (kiosk) | aiohttp | transitive dependency of the above | Avoids a second HTTP library |
| Settings | pydantic-settings | 2.x | Typed `.env` configuration |
| Storage | SQLite | stdlib `sqlite3` | ADR-001 |
| Charts | Apache ECharts | 6.1.0 (vendored) | Rich time and bar charts, drill-down click events, no build step |
| Process supervisor | systemd (already part of the Linux server) | Server's version | Start at boot, restart on crash, journald logs |

### 3.2 Development Tools

| Tool | Purpose | Version |
|------|---------|---------|
| uv | Packaging, lockfile, virtual environment, running | Latest |
| Ruff | Linting and formatting | Latest |
| pytest + pytest-asyncio | Tests | Latest |

### 3.3 Version Compatibility Matrix

| Component A | Component B | Compatible | Notes |
|-------------|-------------|------------|-------|
| python-homewizard-energy 10.4.x | Python 3.14 | ✅ | Requires ≥ 3.12 |
| FastAPI 0.165.x | Python 3.14 | ✅ | Python 3.10 was dropped in 0.162.6; ≥ 3.11 is fine |
| HomeWizard API v1 | P1 firmware 6.0503 | ✅ | Verified live on 2026-12-05 (`/api/v1/data`) |
| ECharts 6.1.0 | Current evergreen browsers | ✅ | – |

> Pin exact versions in `uv.lock` when the project is created. Versions were verified on 2026-12-05.

## 4. Data Architecture

### 4.1 Data Model

```mermaid
erDiagram
    P1_READING {
        int ts_utc PK "epoch s, receive time"
        int segment "increments on counter reset"
        real power_w
        real import_kwh
        real export_kwh
        real import_t1_kwh
        real import_t2_kwh
        real export_t1_kwh
        real export_t2_kwh
        int tariff
        real avg_power_15m_w
        real monthly_peak_w
    }
    SOLAR_POINT {
        int slot_utc PK "start of 5-min slot"
        real power_kw
        int fetched_utc
    }
    SOLAR_DAILY {
        text day_local PK "YYYY-MM-DD"
        real energy_kwh "max dailyEnergy seen"
        int updated_utc
    }
    ENERGY_5MIN {
        int slot_utc PK
        text slot_local "YYYY-MM-DDTHH:MM"
        real import_kwh
        real export_kwh
        real solar_kwh
        int grid_q "0 ok,1 estimated,2 missing"
        int solar_q "0 ok,1 unscaled,2 missing"
    }
    SOURCE_STATUS {
        text source PK "p1 | solar"
        int last_ok_utc
        int last_err_utc
        text last_err
        text last_payload_json "latest live values"
    }
```

### 4.2 Database Schema

```sql
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;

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
```

Writes are UPSERTs (`INSERT … ON CONFLICT DO UPDATE`), so every job is idempotent.

### 4.3 Algorithms

#### 4.3.1 P1 ingestion and reset detection

1. Read the `Measurement`. Use the **collector receive time** (UTC) as `ts_utc`, because v1 does not provide a meter timestamp.
2. Reject the reading if `energy_import_kwh` or `energy_export_kwh` is missing, or if `|power_w| > 30000`.
3. If `import_kwh < prev.import_kwh − 0.001` or `export_kwh < prev.export_kwh − 0.001`, then set `segment = prev.segment + 1` and log a WARNING "meter counter reset". Otherwise keep `prev.segment`.

#### 4.3.2 Grid energy per 5-minute slot (counter interpolation)

```
counter_at(t):
    r0 = last reading with ts ≤ t ; r1 = first reading with ts ≥ t
    if r0 or r1 missing                -> undefined
    if r0.segment != r1.segment        -> undefined   (reset inside)
    linear interpolation of import_kwh / export_kwh between r0 and r1

slot [s, s+300):
    import = counter_at(s+300).import − counter_at(s).import   (same for export)
    undefined                         -> NULL, grid_q = 2 (missing)
    (r1.ts − r0.ts) > 3 × poll interval at either edge -> grid_q = 1 (estimated)
    clamp tiny negatives (> −0.0005) to 0
```

- A slot is computed only when `s+300 ≤ latest reading ts`. The current, incomplete slot is not stored.
- Gaps are therefore spread linearly, and the **sum over the gap is exact** (BR-009).

#### 4.3.3 Solar ingestion (kiosk)

1. Request `GET https://{FUSIONSOLAR_HOST}/rest/pvms/web/kiosk/v1/station-kiosk-file?kk={FUSIONSOLAR_KK}`, with a 20 s timeout.
2. Check `success == true`. Parse the payload with `payload = json.loads(html.unescape(resp["data"]))`.
3. Use only `realKpi` (`realTimePower`, `dailyEnergy`, `monthEnergy`, `yearEnergy`, `cumulativeEnergy`) and `powerCurve` (`xAxis`, `activePower`).
4. **`stationOverview` and `socialContribution` are discarded and never stored or logged.** They contain the address.
5. **Midnight guard**: skip the curve and daily processing when the local time is between 23:50 and 00:30. This is safe because there is no sun in Belgium at that time, and it avoids assigning one day's data to the other.
6. For each `(label "HH:MM", value)` with `value != '-'`:
   - `local = today + HH:MM` (Europe/Brussels, `fold=0`), then `slot_utc = to_utc(local)`.
   - UPSERT into `solar_point`.
   - Because the whole of today's curve is re-read every poll, any gap within the same day is recovered automatically.
7. UPSERT `solar_daily(today, max(existing, dailyEnergy))`.
8. Store `realKpi` (including `realTimePower` and the timestamp of the last non-empty curve point) in `source_status.last_payload_json` for the live view.

#### 4.3.4 Solar energy per slot with daily scaling (FR-005)

```
raw_slot_kwh = power_kw × 5/60
f = solar_daily.energy_kwh / Σ raw_slot_kwh (for that local day)
if Σraw > 0.05 and 0.8 ≤ f ≤ 1.25:  solar_kwh = raw × f ; solar_q = 0
else:                                solar_kwh = raw     ; solar_q = 1 (unscaled)
slot without point between the day's first and last non-zero point -> solar_kwh = 0, solar_q = 2
```

Implementation refinements:

- If `Σraw ≤ 0.05` kWh (a near-dark day), the points are kept unscaled with `solar_q = 0`.
- Today's slots after the last curve point (kiosk lag) → `NULL`, `solar_q = 2`. They are filled by the next polls.
- Slots outside the production window (night) → `0`, `solar_q = 0`.
- A day without any curve point → `NULL`, `solar_q = 2`.

> **To verify in phase 1**: whether a curve label `HH:MM` marks the start or the end of its interval, and whether the value is an average or a snapshot. Compare `Σraw` with `dailyEnergy` over a few days. The scaling makes the totals correct either way; the label convention only shifts the bars by 5 minutes.

#### 4.3.5 Aggregation trigger and window

- Run after each successful poll of either source, and once at startup.
- `start = min(now − 26 h, max(slot_utc) of energy_5min with grid_q != 2) − 300 s`. This covers today's solar rescaling and reconstructs any gap after downtime.
- `end` = last complete slot.
- Recompute and UPSERT all slots in `[start, end]`, then run `PRAGMA optimize` once a day.
- CLI: `powerq recompute --from 2026-01-01 --to 2026-12-31` does a full rebuild from the raw tables.

#### 4.3.6 Derived quantities (in SQL, per slot, then summed; BR-005)

```sql
-- per-slot derived values
self_kwh        = MIN(MAX(COALESCE(solar_kwh,0) - COALESCE(export_kwh,0), 0), COALESCE(solar_kwh,0))
consumption_kwh = COALESCE(import_kwh,0) + self_kwh
-- bucket query (example: hours of one day)
SELECT substr(slot_local, 1, 13)                        AS bucket,
       SUM(import_kwh)  AS import_kwh,
       SUM(export_kwh)  AS export_kwh,
       SUM(solar_kwh)   AS solar_kwh,
       SUM(MIN(MAX(COALESCE(solar_kwh,0)-COALESCE(export_kwh,0),0), COALESCE(solar_kwh,0))) AS self_kwh,
       MAX(grid_q) AS grid_q, MAX(solar_q) AS solar_q
FROM energy_5min
WHERE slot_local >= :from_local AND slot_local < :to_local
GROUP BY bucket ORDER BY bucket;
```

- Consumption = import + self. This equals Import + Solar − Export whenever no clamping occurs, and stays consistent when it does.
- Rates are computed in Python from the summed totals.

| Level | `substr` length | Bucket |
|-------|-----------------|--------|
| all | 4 | year |
| year | 7 | month |
| month | 10 | day |
| day | 13 | hour |
| hour | 16 | 5-min slot (`slot_local` itself) |

### 4.4 Data Migration Strategy

| Phase | Action | Rollback Plan |
|-------|--------|---------------|
| Schema v1 | Created at first start (`user_version = 1`) | Delete the DB file (no data yet) |
| Later changes | Numbered SQL scripts applied when `user_version` < N, run in a transaction | Restore the nightly backup |

### 4.5 Data Retention & Backup

| Data Type | Retention | Strategy |
|-----------|-----------|----------|
| All tables | Indefinitely (about 50 MB per year) | – |
| Backup | 14 daily copies | In-process nightly task (03:30 local): `sqlite3.Connection.backup()` to `data/backup/powerq-YYYY-MM-DD.db`, then delete copies older than 14 days. Optionally copy that folder to a NAS. |

## 5. API Design

### 5.1 API Overview

All endpoints use `GET` and are read-only. They return JSON. There is no CORS, because the UI is served from the same origin.

| Endpoint | Purpose | Parameters |
|----------|---------|------------|
| `/` | UI (static `index.html`) | – |
| `/api/live` | Latest grid and solar power, estimated house power, today's totals, source KPIs | – |
| `/api/energy` | Energy buckets for one period plus totals and navigation | `level` = `all\|year\|month\|day\|hour`, `at` = `""\|YYYY\|YYYY-MM\|YYYY-MM-DD\|YYYY-MM-DDTHH` |
| `/api/power` | Power time series for the line chart | `level` = `day\|hour`, `at` = `YYYY-MM-DD\|YYYY-MM-DDTHH` |
| `/api/health` | Source status and app version | – |

### 5.2 Request/Response Schemas

```python
class Bucket(BaseModel):
    key: str                 # e.g. "2026-12-05T14" (drill-down 'at' for next level)
    label: str               # e.g. "14:00"
    import_kwh: float | None
    export_kwh: float | None
    solar_kwh: float | None
    self_kwh: float
    consumption_kwh: float
    estimated: bool          # grid_q == 1 or solar_q == 1 in any slot
    missing: bool            # grid_q == 2 or solar_q == 2 in any slot

class Totals(BaseModel):
    import_kwh: float
    export_kwh: float
    solar_kwh: float
    self_kwh: float
    consumption_kwh: float
    self_consumption_rate: float | None   # None when solar == 0
    self_sufficiency_rate: float | None   # None when consumption == 0

class EnergyResponse(BaseModel):
    level: Literal["all", "year", "month", "day", "hour"]
    at: str
    buckets: list[Bucket]
    totals: Totals
    prev_at: str | None
    next_at: str | None
    child_level: str | None  # None at the 'hour' level

class LiveResponse(BaseModel):
    grid_power_w: float | None        # + import / − export
    grid_ts: datetime | None
    solar_power_w: float | None       # from kiosk realTimePower
    solar_ts: datetime | None         # time of the latest curve point
    house_power_w_est: float | None   # only if solar age ≤ 20 min (BR-007)
    today: Totals
    source_kpi: dict[str, float]      # month/year/lifetime kWh from the kiosk (FR-017)

class PowerResponse(BaseModel):
    level: Literal["day", "hour"]
    at: str
    from_ms: int                                  # period bounds (epoch ms)
    to_ms: int
    grid_w: list[tuple[int, float | None]]        # [epoch ms, W]; null breaks the line on gaps
    solar_w: list[tuple[int, float]]              # [slot start epoch ms, W]
    house_w_est: list[tuple[int, float | None]]

class HealthResponse(BaseModel):
    version: str
    sources: dict[str, dict]  # p1 | solar | backup: enabled, last_ok, last_err, last_err_msg, stale
```

`/api/power` returns P1 readings at 60 s resolution as compact `[ts, value]` pairs (ECharts format). Solar values (5 min) are matched by the slot that contains each reading; `house_w_est = grid_w + solar_w`.

Implementation notes:

- Bucket `key` and `label` are generated for the full axis (12 months, every day of the month, 24 hours, 12 slots), so empty periods show up as gaps. Empty buckets have `null` values and `slots = 0`.
- `prev_at` is `null` when there is no data before the period. `next_at` is `null` when the next period starts in the future.
- Timestamps in `/api/live` (`grid_ts`, `solar_ts`) are epoch seconds. `today_at` gives the server's local date, which the UI uses for its default view.

### 5.3 Error Handling

| Error | HTTP Status | Description | Client Action |
|-------|-------------|-------------|---------------|
| Invalid `level`/`at` combination or format | 422 | Validated with a strict regex per level | The UI never sends invalid values; show an error |
| `/api/power` with a level other than `day`/`hour`, or a non-existent local hour (DST) | 422 | Bounds the response size | Use a day or hour period |
| DB error | 500 | Generic message only (no stack trace in the response) | Retry on the next refresh |

### 5.4 API Versioning Strategy

None. The single client is served by the same process, so the UI and the API always change together.

## 6. Security Architecture

The threat model: a home LAN with trusted users. The main risks are leaked secrets and accidental exposure to the internet.

### 6.1 Authentication & Authorization

| Mechanism | Implementation | Notes |
|-----------|----------------|-------|
| UI and API | None (owner decision) | **Must not** be exposed through router port forwarding. Bind to the LAN interface. |
| P1 local API v1 | None (plain HTTP on the LAN) | Read-only meter data. Can be disabled in the HomeWizard app. v2 (token + TLS) is the future upgrade path. |
| FusionSolar kiosk | `kk` share key in the query string | Stored only in `.env`. **Regenerate the current key** (it was exposed during design). |

### 6.2 Security Controls

| Control | Implementation | Layer |
|---------|----------------|-------|
| P1 meter transport | Plain HTTP, LAN only (v1 has no TLS). Accepted risk: read-only data on the home LAN. | Source |
| TLS to FusionSolar | Default aiohttp certificate verification (never disabled) | Source |
| Input validation | FastAPI `Query` with regex, `Literal` levels and range limits | API |
| SQL injection | Parameterised `sqlite3` queries only; the `substr` length comes from a fixed mapping, never from user input | Data |
| XSS | Only numbers and server-generated labels are rendered. The UI uses `textContent`, never `innerHTML`, with dynamic data. ECharts tooltips use formatter functions on numeric values. | UI |
| Security headers | `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer` | API middleware |
| Secret hygiene | `.env` mode 600 and listed in `.gitignore`; `.env.example` contains no values. The kiosk URL is never logged with `kk`: log the host only. | Ops |
| Least privilege | Runs as a dedicated non-root system user `powerq`. The systemd unit uses `NoNewPrivileges`, `ProtectSystem=strict`, `ProtectHome=true`, `PrivateTmp=true`, and `ReadWritePaths` limited to the `data/` folder | OS (systemd) |
| Dependency hygiene | `uv lock`; periodic `uv lock --upgrade` and `pip-audit` (or `uv` audit tooling) | Supply chain |

### 6.3 Secrets Management

| Secret | Storage | Rotation |
|--------|---------|----------|
| `FUSIONSOLAR_KK` | `.env` on the server (600) | Regenerate in the FusionSolar app if it is suspected to have leaked |

### 6.4 Compliance Requirements

- Private household use. Store no personal data from the kiosk (address, coordinates).
- HomeWizard API terms allow personal integrations. The kiosk is a public share link used for the owner's own plant.

## 7. Infrastructure & Deployment

### 7.1 Infrastructure Diagram

```mermaid
graph LR
    subgraph "Linux server"
        SD["systemd unit<br/>powerq.service"]
        APP["/opt/powerq/.venv<br/>uvicorn :8000 (1 worker)<br/>FastAPI + collectors + backup"]
        VOL[("/opt/powerq/data<br/>powerq.db + backup/")]
        ENV["/opt/powerq/.env (600)"]
    end
    SD -->|start at boot / restart on crash| APP
    APP --- VOL
    ENV -.-> APP
    LAN[LAN browsers] -->|http://server:8000| APP
```

### 7.2 Environment Configuration

`.env.example`:

```dotenv
# --- HomeWizard P1 ---
P1_HOST=192.168.0.142
P1_POLL_SECONDS=60

# --- FusionSolar kiosk ---
FUSIONSOLAR_HOST=uni002eu5.fusionsolar.huawei.com
FUSIONSOLAR_KK=                  # secret share key
SOLAR_POLL_SECONDS=300

# --- App ---
POWERQ_TIMEZONE=Europe/Brussels
POWERQ_DB_PATH=/opt/powerq/data/powerq.db
POWERQ_BACKUP_DIR=/opt/powerq/data/backup
POWERQ_BACKUP_KEEP_DAYS=14
POWERQ_LOG_LEVEL=INFO
```

| Environment | Purpose | Config |
|-------------|---------|--------|
| Development | Laptop (macOS) | `uv run uvicorn powerq.main:app --reload`, local `.env`, `./data` |
| Production | Home Linux server | `/opt/powerq`, started by `powerq.service` (systemd) |

Note: give the P1 Meter a **DHCP reservation** so that `P1_HOST` does not change.

### 7.3 Installation and process start

One-time install on the server: see the step-by-step commands in the [README](../../README.md#install-on-the-linux-server). In short:

- Create a system user `powerq` and put the project in `/opt/powerq`.
- Run `UV_PYTHON_INSTALL_DIR=/opt/powerq/.python uv sync --frozen --no-dev`. This keeps the uv-managed Python inside `/opt/powerq`, so the service user can reach it under `ProtectHome=true`.
- Create `.env` (mode 600) from `.env.example`, and create `data/`, owned by `powerq`.
- Install [deploy/powerq.service](../../deploy/powerq.service) into `/etc/systemd/system/`, then run `systemctl enable --now powerq`.

The unit runs `/opt/powerq/.venv/bin/uvicorn powerq.main:app --host 0.0.0.0 --port 8000 --workers 1 --no-server-header` with `Restart=on-failure`. Hardening: `NoNewPrivileges`, `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`, `PrivateDevices`, `ProtectKernel*`, `ProtectControlGroups`, `RestrictSUIDSGID`, `LockPersonality`, and `ReadWritePaths=/opt/powerq/data`.

To listen on the LAN IP only, replace `0.0.0.0` with the server's LAN address.

### 7.4 CI/CD

Kept minimal: run `ruff check`, `ruff format --check` and `pytest` locally or in a pre-commit hook. Deploy with `git pull && uv sync --frozen --no-dev && sudo systemctl restart powerq` on the server. There is no registry and no pipeline (no extras).

### 7.5 Scaling Strategy

Not applicable: one household, one process.

## 8. Performance & Optimization

### 8.1 Performance Requirements

| Metric | Target | Measurement |
|--------|--------|-------------|
| `/api/energy` (any level) | < 100 ms | Log timing |
| `/api/live` | < 50 ms | Log timing |
| Aggregation run (26 h window, about 312 slots) | < 200 ms | Log timing |
| Memory | < 150 MB RSS | `systemctl status powerq` |

### 8.2 Caching Strategy

None needed. Static files are served with `Cache-Control: no-cache` (revalidated with ETag), and `/api/*` with `no-store`.

### 8.3 Database Optimization

| Optimization | Implementation |
|--------------|----------------|
| Range scans | PK on `ts_utc`/`slot_utc`; index on `slot_local` |
| Concurrency | WAL mode. One shared connection, used only from the event-loop thread (collectors, aggregator and API), so writes are naturally serialised. The nightly backup and the CLI open their own connections. |
| Blocking I/O | DB calls are fast (< 10 ms). Run them directly, or with `asyncio.to_thread` for recompute and CLI jobs. |

## 9. Observability

### 9.1 Logging Strategy

| Level | Usage |
|-------|-------|
| ERROR | Source failure after retries, DB errors |
| WARNING | Counter reset, kiosk format change (missing keys), solar scaling factor out of range, stale source |
| INFO | Startup configuration (secrets redacted), aggregation summary at most once per hour |
| DEBUG | Each poll (off by default) |

Logs go to stdout and are collected by journald (`journalctl -u powerq -f`). Rotation and size limits are handled by journald's defaults (`SystemMaxUse`).

### 9.2 Health

- `/api/health` reports per source: `last_ok`, `last_err`, `last_err_msg`, and `stale` (P1 > 5 min, solar > 20 min during daylight).
- The UI shows status dots (green, orange or red).
- `/api/health` also reports the time and result of the last backup.

### 9.3 Alerting / Tracing

Out of scope (no extras).

## 10. Testing Strategy

### 10.1 Test Pyramid

| Level | Scope | Tools |
|-------|-------|-------|
| Unit | Counter interpolation, gaps, resets, solar scaling, midnight guard, DST slot labelling (last Sunday of March and of October), derived formulas and clamping, rate edge cases (0 division) | pytest |
| Parser | Kiosk JSON parsing using recorded fixtures (**address and `kk` removed**), including `'-'` values and missing keys; P1 v1 `/api/v1/data` fixtures | pytest |
| Integration | FastAPI `TestClient` on a temporary SQLite DB with seeded data for all levels and parameter validation (422) | pytest + httpx2 |
| Manual | First live run: compare daily import and export against the meter's counter differences, and solar against the FusionSolar app | Checklist |

### 10.2 Test Data Management

| Environment | Data Source | Refresh |
|-------------|-------------|---------|
| Tests | JSON fixtures in `tests/fixtures/` (sanitised) and generated synthetic series | Static |
| Dev | Live sources with a local `.env` | – |

## 11. Error Handling & Recovery

### 11.1 Error Categories

| Category | Handling | User Experience |
|----------|----------|-----------------|
| P1 unreachable or timeout | The library retries 3× with backoff; the loop logs and continues at the next interval | Status dot turns orange or red; history is reconstructed later |
| P1 `403`/`404` on `/api/v1/data` | ERROR log "local API v1 disabled or removed – enable it in the HomeWizard app, or migrate to v2"; keep retrying every interval | Red status with that message |
| Kiosk HTTP error, `success=false` or bad JSON | Log and continue | Solar status orange or red; the current day catches up on the next success |
| Kiosk schema change (missing keys) | WARNING; skip the poll | Same as above |
| DB locked or busy | `busy_timeout = 5000` ms; retry the next cycle | None |

### 11.2 Retry Policy

| Source | Retry | Note |
|--------|-------|------|
| P1 | Library: 3 tries with exponential backoff; then the next interval | Never faster than 1 request per 500 ms (HomeWizard guidance) |
| Kiosk | None within a cycle; next interval (5 min) | Be polite to an unofficial endpoint |

### 11.3 Disaster Recovery

| Scenario | RPO | Recovery Steps |
|----------|-----|----------------|
| Process crash | 0 (grid), within the same day (solar) | systemd `Restart=on-failure` restarts it after 10 s |
| Server down for more than 1 day | Grid: 0 (counters); solar: the missed days are lost, but the kiosk's monthly total remains visible | Start the service; grid energy over the gap is spread linearly and flagged |
| DB corruption or disk loss | ≤ 24 h | Restore the latest `.backup` file, then run `powerq recompute` |
| Meter replaced by Fluvius | 0 | Automatic reset detection (new segment) |

## 12. Implementation Plan

### 12.1 Phases

| Phase | Deliverables | Exit criteria |
|-------|--------------|---------------|
| 1 – Foundation and collection | `uv` project, config, schema, P1 adapter (v1), kiosk adapter with sanitised fixtures, collector loops, health endpoint | Raw tables fill correctly for 24 h; label convention of the solar curve verified |
| 2 – Aggregation and API | `aggregate.py` with unit tests (gaps, resets, DST, scaling), `/api/energy`, `/api/live`, `/api/power`, `recompute` CLI | Daily totals match the meter counters (≤ 0.01 kWh) and `dailyEnergy` (≤ 2%) |
| 3 – UI | `index.html` and `app.js` with live tiles, breadcrumb and previous/next, ECharts bars with drill-down, power lines, estimated/missing styling, status dots, CSP-compliant (no inline scripts) | All user stories pass manually on desktop and phone |
| 4 – Deployment | In-process nightly backup task, `.env.example`, `powerq.service` unit, README (install, update, backup and restore) | Runs unattended on the server through a reboot |

### 12.2 Task Breakdown

| Task | Phase |
|------|-------|
| Regenerate the FusionSolar kiosk key; add a DHCP reservation for the P1 Meter | 0 (owner) |
| Scaffold the project (`uv init --package powerq`, ruff, pytest) | 1 |
| `config.py`, `db.py` with schema v1 | 1 |
| `sources/p1.py` (`HomeWizardEnergyV1`) | 1 |
| `sources/fusionsolar.py` and fixtures | 1 |
| `collector.py` loops and `source_status` | 1 |
| `aggregate.py` and tests | 2 |
| `api.py` and tests | 2 |
| UI | 3 |
| Backup task, systemd unit and README | 4 |

## 13. Risks & Technical Debt

### 13.1 Technical Risks

| Risk | Probability | Impact | Mitigation |
|------|-------------|--------|------------|
| Kiosk endpoint changes or is removed | Medium | High | Adapter isolation, schema-change WARNING, Modbus TCP adapter as the planned replacement |
| HomeWizard removes v1 (or a firmware update disables it) | Medium | Medium | Red P1 status; migrate `sources/p1.py` to `HomeWizardEnergyV2` (same model) |
| Curve label semantics are wrong (start or end of the slot) | Medium | Low | Verify in phase 1; daily scaling keeps the totals right |
| Clock drift on the server affects slot alignment | Low | Low | NTP (systemd-timesyncd) on the host |
| More than one Uvicorn worker by mistake leads to duplicate collectors | Low | Medium | Hard-coded `--workers 1`; the UPSERTs are idempotent anyway |
| The kiosk region host changes (`uni002eu5`) | Low | Medium | Configurable `FUSIONSOLAR_HOST` |

### 13.2 Known Technical Debt (accepted)

| Item | Priority | Remediation Plan |
|------|----------|------------------|
| Solar resolution limited to 5 min and about 10 min of lag | Low | Modbus TCP adapter (future) |
| P1 read through deprecated local API v1 (plain HTTP) | Medium | Migrate to `HomeWizardEnergyV2` (token + TLS) when HomeWizard sets a removal date |
| No authentication on the UI | Low | Add a reverse proxy with basic auth if remote access is ever wanted |
| The fall-back DST hour is merged in the `hour` bucket | Very low | Leave as is |

## 14. References & Sources

### 14.1 External Documentation

- [HomeWizard API – Changelog (v1 deprecation, v2 recommended)](https://api-documentation.homewizard.com/docs/changelog) – Accessed 2026-12-05
- [HomeWizard API v1 – Recent measurement `/api/v1/data` (P1 fields)](https://api-documentation.homewizard.com/docs/v1/measurement) – Accessed 2026-12-05
- [HomeWizard API v2 – Measurement (future migration)](https://api-documentation.homewizard.com/docs/v2/measurement) – Accessed 2026-12-05
- [HomeWizard API v2 – Authorization (future migration: token, CA, hostname)](https://api-documentation.homewizard.com/docs/v2/authorization) – Accessed 2026-12-05
- [python-homewizard-energy – GitHub (v10.4.1; `HomeWizardEnergyV2(host, identifier, token)`, `get_token`)](https://github.com/homewizard/python-homewizard-energy) – Accessed 2026-12-05
- [Python downloads (3.15.2 / 3.14.x)](https://www.python.org/downloads/) – Accessed 2026-12-05
- [FastAPI release notes (0.165.2)](https://fastapi.tiangolo.com/release-notes/) – Accessed 2026-12-05
- [Apache ECharts releases (6.1.0)](https://github.com/apache/echarts/releases) – Accessed 2026-12-05
- [SQLite – Write-Ahead Logging](https://www.sqlite.org/wal.html)
- [SQLite – STRICT tables](https://www.sqlite.org/stricttables.html)
- FusionSolar kiosk endpoint – unofficial and undocumented; behaviour verified live on 2026-12-05

### 14.2 Internal Documentation

- [Functional specification](../functional/powerq-functional-spec.md)

---

## 15. Open Questions & Next Steps

| # | Item | Owner |
|---|------|-------|
| 1 | Regenerate the FusionSolar kiosk key and put it in `.env` only | Home owner |
| 2 | Confirm that the Linux server uses systemd and has `git` and `uv` installed (uv installs Python 3.14 itself) | Home owner |
| 3 | Add a DHCP reservation for the P1 Meter (192.168.0.142) | Home owner |
| 4 | Keep "Local API" enabled for the P1 Meter in the HomeWizard Energy app (v1) | Home owner |
| 5 | Verify the curve label semantics and compare `Σcurve` with `dailyEnergy` over 3 or more sunny days | Phase 1 |

---

## Approval

| Role | Name | Signature | Date |
|------|------|-----------|------|
| Tech Lead | | | |
| Architect | | | |
