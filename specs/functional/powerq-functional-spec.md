# Functional Specification: powerQ – Home Solar & Grid Energy Monitor

**Document Version**: 1.0
**Created**: 2026-12-05
**Last Updated**: 2026-12-05
**Author**: The Architect (AI-Assisted)
**Status**: Draft
**Related Technical Spec**: [powerq-technical-spec.md](../technical/powerq-technical-spec.md)

---

## 1. Executive Summary

powerQ is a small, self-hosted web app, running on the owner's local Linux server, that shows:

- how much electricity the house **takes from the grid** (import),
- how much it **injects into the grid** (export / injection),
- how much the **solar panels produce**,
- and, derived from these, how much the house **consumes** and how much of the solar energy is **used directly** (self-consumption).

It shows the current power and the energy totals per **hour, day, month and year**, with charts and a drill-down from year to month to day to hour. History is kept indefinitely.

Guiding principle: **keep it simple**. It is a home app for one household on the LAN. Slow polling (about once a minute) is enough. No extras for now.

## 2. Problem Statement

### 2.1 Current State

- Grid data is available live from a **HomeWizard P1 Meter** on the Fluvius digital meter, but the HomeWizard app is the only viewer and it does not combine grid data with solar data.
- Solar data is only visible in the **Huawei FusionSolar** app or kiosk page. It shows today's curve and running totals, but it does not show consumption or self-consumption.
- No single view answers questions like "How much did my house really consume yesterday?" or "Which share of my solar did I use myself in June?"

### 2.2 Desired State

One browser page on the LAN shows live power plus historical energy for grid import, grid export, solar production, house consumption and self-consumption. The user can drill down from year to month to day to hour, and the history builds up automatically.

## 3. Objectives & Success Criteria

| Objective | Success Metric | Target |
|-----------|---------------|--------|
| See what is happening now | The live view shows grid power and the latest solar power | Grid value ≤ 2 min old; solar value ≤ 20 min old (limited by the source) |
| Know energy per period | Totals per hour, day, month and year are available for all five quantities | 100% of periods since the collector started |
| Trustworthy grid totals | powerQ daily import and export match the meter counter differences | Deviation ≤ 0.01 kWh per day |
| Trustworthy solar totals | powerQ daily solar matches FusionSolar `dailyEnergy` | Deviation ≤ 2% per day |
| Easy navigation | The user reaches any hour of history | ≤ 4 clicks from the year view |
| Low maintenance | Runs unattended on the home server | Restarts automatically; no manual action during normal operation |

## 4. Scope

### 4.1 In Scope

- Periodic collection of grid data from the HomeWizard P1 Meter (local API).
- Periodic collection of solar data from the FusionSolar kiosk (public share link).
- Permanent storage of the collected data in a local database.
- Derived quantities: house consumption, self-consumption, self-consumption rate and self-sufficiency rate.
- **Live view** with current values and today's totals.
- **History view** with energy totals per year, month, day and hour, drill-down, and previous/next navigation.
- Charts: stacked energy bars and power lines.
- Clear indication when data is missing, stale or estimated.
- Deployment on the local Linux server, reachable on the LAN only.

### 4.2 Out of Scope

- Cost or revenue in € and tariff simulation.
- Alerts or notifications, including for the capacity tariff peak.
- Remote or internet access, user accounts and authentication.
- Multiple houses, meters or users.
- Import of solar history from before the collector starts. The kiosk only shows today.
- Gas or water meters.
- Mobile apps. The web page should still be usable on a phone browser.
- Control of devices: inverter settings, load switching and batteries.

### 4.3 Future Considerations

- Local **Modbus TCP** connection to the Huawei SUN2000 inverter for second-level solar data and independence from the cloud.
- Cost calculation with Belgian tariffs (day/night, injection, capacity tariff).
- Capacity-tariff peak tracking and alerts. The P1 already provides `average_power_15m_w` and `monthly_power_peak_w`.
- CSV export.
- Import of historical solar data, if an official FusionSolar Northbound API account becomes available.
- Migration of the P1 source to HomeWizard local API v2 (token + HTTPS), when v1 is removed.

## 5. User Stories & Use Cases

### 5.1 User Personas

| Persona | Role | Needs |
|---------|------|-------|
| Home owner | Single user and system administrator | A quick view of the current situation, insight into the history, and minimal maintenance |
| Household member | Occasional viewer on the LAN | A simple page that shows whether "the sun is paying" right now |

### 5.2 User Stories

```
US-01 As the home owner,
I want to see the current grid power (import or export) and the latest solar power,
So that I know right now whether I am using or injecting electricity.

Acceptance Criteria:
- [ ] The grid power is shown in W, with a clear import or export direction.
- [ ] The latest solar power is shown in W or kW, with the time of the measurement.
- [ ] The estimated house consumption is shown and labelled "estimated".
- [ ] Values refresh automatically without reloading the page.
- [ ] Stale values (grid > 5 min, solar > 20 min) are visibly flagged.
```

```
US-02 As the home owner,
I want to see today's totals for import, export, solar, consumption and self-consumption,
So that I know how today is going.

Acceptance Criteria:
- [ ] Totals are in kWh with 2 decimals.
- [ ] The self-consumption rate and self-sufficiency rate are shown in %.
```

```
US-03 As the home owner,
I want to see energy totals per year, month, day and hour in charts,
So that I can analyse my history.

Acceptance Criteria:
- [ ] Year view: one bar per month. Month view: one bar per day. Day view: one bar per hour.
      Hour view: one bar per 5 minutes.
- [ ] Each bar shows consumption split into "from solar" and "from grid", and export as a separate series.
- [ ] Solar production is visible per bar.
- [ ] Totals for the selected period are shown next to the chart.
```

```
US-04 As the home owner,
I want to click a bar to drill down to the next level, and to go back up with a breadcrumb,
So that I can quickly find a specific hour.

Acceptance Criteria:
- [ ] Clicking a bar opens the next level for that bar's period.
- [ ] A breadcrumb (All › 2026 › December › 05 › 14:00) allows jumping back up.
- [ ] Previous and next buttons move to the adjacent period at the same level.
```

```
US-05 As the home owner,
I want to see a power curve (W over time) for a day or an hour,
So that I can see peaks and when the sun was producing.

Acceptance Criteria:
- [ ] The day and hour views show lines for grid power, solar power and estimated consumption.
```

```
US-06 As the home owner,
I want gaps and estimated values to be visible,
So that I am not misled when the server or a source was down.

Acceptance Criteria:
- [ ] Periods that contain estimated or missing data are visually marked.
- [ ] Grid energy over a gap is never lost, because it is reconstructed from the meter counters.
```

```
US-07 As the home owner,
I want the app to run unattended and restart by itself,
So that I do not have to look after it.

Acceptance Criteria:
- [ ] The app starts automatically after a server reboot.
- [ ] A health page or endpoint shows when each source last succeeded.
```

### 5.3 Use Case Diagram

```mermaid
flowchart LR
    U((Home owner)) --> L[View live power]
    U --> T[View today's totals]
    U --> H[Browse history: year/month/day/hour]
    U --> D[Drill down / navigate]
    U --> S[Check system health]
    C((powerQ collector)) --> P1[Read P1 meter]
    C --> FS[Read FusionSolar kiosk]
    C --> AG[Compute 5-minute energy]
```

## 6. Functional Requirements

### 6.1 Core Requirements

| ID | Requirement | Priority | Notes |
|----|-------------|----------|-------|
| FR-001 | Poll the P1 meter at a configurable interval, default 60 s | Must Have | Store power, the import and export counters (total, T1, T2) and the tariff |
| FR-002 | Poll the FusionSolar kiosk at a configurable interval, default 5 min | Must Have | Store today's 5-minute power curve and the `dailyEnergy` total |
| FR-003 | Compute grid import and export energy from **meter counter differences**, not from integrated power | Must Have | Exact and robust against gaps |
| FR-004 | Compute solar energy per 5-minute slot from the FusionSolar curve | Must Have | |
| FR-005 | Scale each day's solar slot energies so that the daily sum equals FusionSolar `dailyEnergy` | Should Have | Corrects curve sampling error |
| FR-006 | Derive consumption, self-consumption, self-consumption rate and self-sufficiency rate (see BR-001 to BR-004) | Must Have | |
| FR-007 | Provide energy totals per 5 minutes, hour, day, month and year | Must Have | |
| FR-008 | Live view with current values and today's totals; automatic refresh, default every 60 s | Must Have | |
| FR-009 | History view with drill-down Year → Month → Day → Hour, breadcrumb and previous/next navigation | Must Have | |
| FR-010 | Power line chart for the day and hour views | Should Have | |
| FR-011 | Mark periods that contain estimated or missing data | Must Have | |
| FR-012 | Keep all data indefinitely | Must Have | About 50 MB per year |
| FR-013 | Health endpoint and page showing the last success and last error per source | Must Have | |
| FR-014 | Recover automatically after a source outage or server restart, with no manual action | Must Have | |
| FR-015 | Read the P1 Meter through the HomeWizard **local API v1** (no token, no pairing) | Must Have | Owner decision. v1 is feature-frozen; migration to v2 is a future item (see the technical spec, ADR-003) |
| FR-017 | Show the FusionSolar lifetime, year and month totals in the live view, as reported by the source | Could Have | Useful context before own history exists |

### 6.2 Business Rules

| ID | Rule | Rationale |
|----|------|-----------|
| BR-001 | **Consumption = Import + Solar − Export** | Energy balance at the house connection |
| BR-002 | **Self-consumption = Solar − Export**, clamped to `[0, Solar]` | Solar energy used directly in the house. Clamping absorbs timing misalignment between the sources. |
| BR-003 | **Self-consumption rate = Self-consumption / Solar** (shown as "–" when Solar = 0) | Share of the production used directly |
| BR-004 | **Self-sufficiency rate = Self-consumption / Consumption** (shown as "–" when Consumption = 0) | Share of the consumption covered by solar |
| BR-005 | Derived values are computed **per 5-minute slot first, then summed**. Rates are computed from the summed energies, never by averaging percentages. | Mathematically correct aggregation |
| BR-006 | All periods are calendar periods in **Europe/Brussels** local time, including DST changes. A day can have 23 or 25 hours. | Matches the meter, the bills and user expectations |
| BR-007 | Live "estimated consumption" = grid power + latest solar power. It is shown only when the solar value is ≤ 20 minutes old, and it is always labelled "estimated". | Solar data lags about 10 minutes |
| BR-008 | When the P1 counters go **down**, a meter replacement or reset is assumed. No energy is computed across that point and an event is logged. | Avoids large negative or false values |
| BR-009 | Grid energy over a gap between two readings is spread evenly over the gap and marked **estimated**. The total stays exact. | Counter differences are exact over any interval |
| BR-010 | Solar slots with no curve point count as 0 and are marked **missing** if they fall in daylight hours | Transparency |
| BR-011 | Positive grid power means import and negative means export | P1 sign convention |

## 7. User Interface Requirements

### 7.1 Screen Layout (single page)

```
┌──────────────────────────────────────────────────────────────────────┐
│ powerQ                                         ● P1 ok  ● Solar ok   │
├──────────────────────────────────────────────────────────────────────┤
│ LIVE                                                                 │
│ [Grid: ↓ 1 240 W import] [Solar: 2.4 kW @14:30] [House ≈ 3.6 kW est] │
│ TODAY  Solar 8.4 kWh | Cons. 11.2 | Import 5.1 | Export 2.3          │
│        Self-consumption 73% | Self-sufficiency 54%                   │
├──────────────────────────────────────────────────────────────────────┤
│ HISTORY   All › 2026 › December › 05            [◀ prev] [next ▶]    │
│ ┌──────────────────────────────────────────────────────────────────┐ │
│ │ stacked bars: self-consumed solar + grid import (above zero)     │ │
│ │ export (below zero), solar production line                       │ │
│ └──────────────────────────────────────────────────────────────────┘ │
│ ┌──────────────────────────────────────────────────────────────────┐ │
│ │ power lines (day/hour view): grid W, solar W, house W (est.)     │ │
│ └──────────────────────────────────────────────────────────────────┘ │
│ Period totals: Solar | Consumption | Import | Export | Self | rates  │
└──────────────────────────────────────────────────────────────────────┘
```

- Colours (consistent everywhere): solar/self-consumed = yellow or orange; grid import = red or grey; export = green; consumption line = blue.
- Estimated or missing buckets are drawn with a hatched or faded style, with a tooltip note.
- The layout is responsive: a single column on a phone.

### 7.2 User Flow

```mermaid
flowchart TD
    A[Open http://server:8000] --> B[Live + Today + History of current month]
    B -->|click month bar| C[Month view: days]
    B -->|breadcrumb 'All'| Y[All years view]
    Y -->|click year| YV[Year view: months]
    YV -->|click month| C
    C -->|click day bar| D[Day view: 24 hours + power curve]
    D -->|click hour bar| E[Hour view: 12 x 5-min + power curve]
    E -->|breadcrumb| D
    D -->|prev/next| D
```

## 8. Data Requirements

### 8.1 Data Entities

| Entity | Description | Key Attributes |
|--------|-------------|----------------|
| P1 reading | Raw snapshot from the P1 meter | time, power (W), import/export counters (kWh, total/T1/T2), tariff |
| Solar curve point | 5-minute solar power point from FusionSolar | slot time, power (kW) |
| Solar daily total | FusionSolar `dailyEnergy` for a local day | day, kWh, time of capture |
| Energy slot (5 min) | Derived energy per 5-minute slot | slot start, import, export, solar (kWh), quality flags |
| Source status | Health information per source | last success, last error, error message |

### 8.2 Data Validation Rules

| Field | Validation | Handling |
|-------|------------|----------|
| P1 counters | Numeric, ≥ 0, not decreasing | A decrease is treated as a reset (BR-008) |
| P1 power | Numeric, \|value\| < 30 000 W | The reading is rejected and logged |
| Solar curve value | Numeric kW ≥ 0, or `'-'` meaning no data | `'-'` is treated as no point |
| Solar `dailyEnergy` | Numeric ≥ 0 | Ignored if it decreases during the same day |
| Timestamps | Stored in UTC; displayed in Europe/Brussels | – |

## 9. Integration Requirements

### 9.1 External Systems

| System | Integration Type | Purpose |
|--------|-----------------|---------|
| HomeWizard P1 Meter (HWE-P1) on the LAN | Local HTTP(S) JSON API, polled | Grid power and energy counters |
| Huawei FusionSolar kiosk (cloud, EU) | HTTPS JSON (unofficial public kiosk link), polled | Solar power curve and daily total |

## 10. Non-Functional Requirements

| Category | Requirement | Target |
|----------|-------------|--------|
| Performance | Any history view loads quickly on the LAN | < 1 s |
| Footprint | Light on the home server | < 150 MB RAM; storage about 50 MB per year |
| Reliability | Survives source outages and reboots | Automatic restart; no data corruption |
| Data accuracy | Grid totals exact (counter based); solar within the source's precision | See section 3 |
| Security | LAN only; the secret (kiosk key) never in git or in logs | – |
| Privacy | No personal data (address, location) stored from the kiosk | – |
| Maintainability | Small codebase, one process, no frontend build step | – |
| Usability | Works on desktop and phone browsers | Current Chrome, Firefox and Safari |

## 11. Assumptions & Dependencies

### 11.1 Assumptions

- The home server runs Linux, is always on, and can reach both the P1 meter (LAN) and the internet (FusionSolar).
- The app runs directly on the server as one FastAPI process, without Docker. The operating system (systemd) starts it at boot and restarts it after a crash.
- The FusionSolar kiosk link remains active and keeps the same response format.
- A FusionSolar curve point labelled `HH:MM` represents the 5-minute interval that **starts** at `HH:MM`. To be verified against `dailyEnergy` during phase 1; FR-005 makes the totals correct either way.
- No battery and no other generator sits behind the meter. If one is added later, the formulas must be revisited.

### 11.2 Dependencies

- HomeWizard P1 Meter with the local API enabled.
- The FusionSolar kiosk share key (`kk`). It must be regenerated, because the current one was shared during design.
- The "Local API" setting stays enabled for the P1 Meter in the HomeWizard Energy app (it is already enabled: v1 answers today).

## 12. Risks & Mitigations

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| Huawei changes or removes the unofficial kiosk API | Medium | High (no solar data) | Isolated adapter; future Modbus TCP adapter; grid data unaffected |
| HomeWizard removes local API v1 (announced, no date) | Medium | Medium (no grid data until migrated) | The P1 adapter uses the official library, whose v1 and v2 clients return the same data model, so migration is a small, local change |
| The collector is down for a whole day | Low | Medium (solar for that day is lost; grid is reconstructed) | Automatic restart; health status; the kiosk curve allows catch-up within the same day |
| Meter replacement resets the counters | Low | Low | Reset detection (BR-008) |
| Solar data lag (about 10 min) makes live consumption inaccurate | Certain | Low | Label "estimated"; energy history computed in 5-minute slots after the data arrives |
| Kiosk key leaks, exposing production data and the address | Low | Medium | Key kept in `.env` only; regenerate the key; LAN only |

## 13. Glossary

| Term | Definition |
|------|------------|
| Import | Energy taken from the grid (kWh) |
| Export / Injection | Energy delivered to the grid (kWh) |
| Solar / Production | Energy produced by the PV installation (kWh) |
| Consumption | Energy used by the house = Import + Solar − Export |
| Self-consumption | Solar energy used directly in the house = Solar − Export |
| Self-consumption rate | Self-consumption ÷ Solar |
| Self-sufficiency rate | Self-consumption ÷ Consumption |
| P1 | Standardised customer port on Belgian and Dutch digital meters (DSMR) |
| Kiosk | FusionSolar read-only public share page of a plant |
| Slot | A fixed 5-minute time interval, the base unit of the history |
| T1 / T2 | Day and night tariff registers of the meter |

## 14. References & Sources

- [HomeWizard API documentation – Introduction & changelog](https://api-documentation.homewizard.com/docs/changelog) – Accessed 2026-12-05
- [HomeWizard API v1 – Recent measurement `/api/v1/data`](https://api-documentation.homewizard.com/docs/v1/measurement) – Accessed 2026-12-05
- [HomeWizard API v2 – Measurement](https://api-documentation.homewizard.com/docs/v2/measurement) – Accessed 2026-12-05 (future migration)
- [HomeWizard API v2 – Authorization](https://api-documentation.homewizard.com/docs/v2/authorization) – Accessed 2026-12-05 (future migration)
- [python-homewizard-energy (GitHub)](https://github.com/homewizard/python-homewizard-energy) – v10.4.1, accessed 2026-12-05
- FusionSolar kiosk endpoint `/rest/pvms/web/kiosk/v1/station-kiosk-file` – verified live on 2026-12-05 (unofficial, undocumented)
- [Fluvius – capaciteitstarief](https://www.fluvius.be/nl/thema/factuur-en-tarieven/capaciteitstarief) – context for future peak tracking

---

## Approval

| Role | Name | Signature | Date |
|------|------|-----------|------|
| Product Owner (home owner) | | | |
| Tech Lead | | | |
