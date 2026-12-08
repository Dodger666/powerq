// powerQuest UI: live values, drill-down energy chart and power chart.
// DOM updates use textContent only (no HTML injection).

const REFRESH_MS = 60_000;
const LEVELS = ["all", "year", "month", "day", "hour"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const COLORS = { self: "#2e9e5b", import: "#d64545", export: "#e0a526", solar: "#f2c200", house: "#2f6fde" };

const $ = (id) => document.getElementById(id);
const dark = matchMedia("(prefers-color-scheme: dark)").matches;
const energyChart = echarts.init($("energy-chart"), dark ? "dark" : null);
const powerChart = echarts.init($("power-chart"), dark ? "dark" : null);
let current = null; // last /api/energy response
let todayAt = null;

addEventListener("resize", () => { energyChart.resize(); powerChart.resize(); });

// ---------- formatting ----------
const fmtW = (w) => (w == null ? "–" : Math.abs(w) >= 10000 ? `${(w / 1000).toFixed(1)} kW` : `${Math.round(w)} W`);
const fmtKwh = (v) => (v == null ? "–" : `${v.toFixed(v < 10 ? 2 : 1)} kWh`);
const fmtPct = (v) => (v == null ? "–" : `${Math.round(v * 100)} %`);
const fmtTime = (epoch) => (epoch == null ? "" : new Date(epoch * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }));

function periodLabel(level, at) {
  if (level === "all") return "All years";
  if (level === "year") return at;
  const [y, m, d] = at.slice(0, 10).split("-");
  if (level === "month") return `${MONTHS[+m - 1]} ${y}`;
  if (level === "day") {
    const wd = new Date(+y, +m - 1, +d).toLocaleDateString([], { weekday: "short" });
    return `${wd} ${+d} ${MONTHS[+m - 1]} ${y}`;
  }
  return `${at.slice(11, 13)}:00`;
}

// ---------- routing (state in the URL hash) ----------
function readHash() {
  const p = new URLSearchParams(location.hash.slice(1));
  const level = p.get("level");
  if (!LEVELS.includes(level)) return null;
  return { level, at: p.get("at") ?? "" };
}

function go(level, at) {
  const hash = `#level=${level}&at=${encodeURIComponent(at)}`;
  if (location.hash === hash) load(); else location.hash = hash;
}

function ancestors(level, at) {
  // [{level, at}] from "all" down to the current period.
  const out = [{ level: "all", at: "" }];
  const parts = { year: 4, month: 7, day: 10, hour: 13 };
  for (const l of LEVELS.slice(1, LEVELS.indexOf(level) + 1)) out.push({ level: l, at: at.slice(0, parts[l]) });
  return out;
}

// ---------- API ----------
async function getJson(url) {
  const res = await fetch(url, { headers: { Accept: "application/json" } });
  if (!res.ok) throw new Error(`${url.split("?")[0]}: HTTP ${res.status}`);
  return res.json();
}

function showError(err) {
  const el = $("error");
  if (err) { el.textContent = String(err.message ?? err); el.hidden = false; } else { el.hidden = true; }
}

// ---------- live + health ----------
async function loadLive() {
  const live = await getJson("/api/live");
  todayAt = live.today_at;
  const g = live.grid_power_w;
  $("grid-label").textContent = g == null ? "Grid" : g >= 0 ? "Grid import" : "Grid export";
  $("live-grid").textContent = fmtW(g == null ? null : Math.abs(g));
  $("live-grid-ts").textContent = fmtTime(live.grid_ts);
  $("live-solar").textContent = fmtW(live.solar_power_w);
  $("live-solar-ts").textContent = live.solar_ts ? `curve ${fmtTime(live.solar_ts)}` : "";
  $("live-house").textContent = fmtW(live.house_power_w_est);
  const t = live.today;
  $("t-import").textContent = fmtKwh(t.import_kwh);
  $("t-export").textContent = fmtKwh(t.export_kwh);
  $("t-solar").textContent = fmtKwh(t.solar_kwh);
  $("t-cons").textContent = fmtKwh(t.consumption_kwh);
  $("t-suff").textContent = fmtPct(t.self_sufficiency_rate);
  const k = live.source_kpi;
  const parts = [];
  if (k.month != null) parts.push(`month ${fmtKwh(k.month)}`);
  if (k.year != null) parts.push(`year ${fmtKwh(k.year)}`);
  if (k.lifetime != null) parts.push(`lifetime ${Math.round(k.lifetime)} kWh`);
  $("kpi").textContent = parts.length ? `Inverter: ${parts.join(" · ")}` : "";
}

async function loadHealth() {
  const h = await getJson("/api/health");
  for (const [name, s] of Object.entries(h.sources)) {
    const el = $(`st-${name}`);
    if (!el) continue;
    el.classList.remove("ok", "bad");
    if (!s.enabled) { el.title = `${name}: disabled`; continue; }
    if (name === "backup" && s.last_ok == null && !s.stale) { el.title = "backup: none yet"; continue; }
    el.classList.add(s.stale ? "bad" : "ok");
    const ok = s.last_ok ? new Date(s.last_ok * 1000).toLocaleString() : "never";
    el.title = `${name}: last OK ${ok}${s.stale && s.last_err_msg ? `\n${s.last_err_msg}` : ""}`;
  }
}

// ---------- energy ----------
function renderCrumbs(level, at) {
  const ol = $("crumbs");
  ol.replaceChildren();
  for (const a of ancestors(level, at)) {
    const li = document.createElement("li");
    const label = periodLabel(a.level, a.at);
    if (a.level === level) {
      li.textContent = label;
    } else {
      const link = document.createElement("a");
      link.href = `#level=${a.level}&at=${encodeURIComponent(a.at)}`;
      link.textContent = label;
      li.append(link);
    }
    ol.append(li);
  }
}

function renderTotals(t) {
  const items = [
    ["Consumption", fmtKwh(t.consumption_kwh)],
    ["Solar", fmtKwh(t.solar_kwh)],
    ["Import", fmtKwh(t.import_kwh)],
    ["Export", fmtKwh(t.export_kwh)],
    ["Self-consumed", fmtKwh(t.self_kwh)],
    ["Self-consumption", fmtPct(t.self_consumption_rate)],
    ["Self-sufficiency", fmtPct(t.self_sufficiency_rate)],
  ];
  $("totals").replaceChildren(...items.map(([k, v]) => {
    const div = document.createElement("div");
    const span = document.createElement("span");
    const b = document.createElement("b");
    span.textContent = k;
    b.textContent = v;
    div.append(span, b);
    return div;
  }));
}

function renderEnergy(data) {
  const faded = (b) => (b.missing || b.estimated ? 0.45 : 1);
  const item = (b, v) => ({ value: v, itemStyle: { opacity: faded(b) } });
  const bars = data.buckets;
  energyChart.setOption({
    animation: false,
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow" },
      valueFormatter: (v) => (v == null ? "–" : `${Math.abs(v).toFixed(3)} kWh`),
    },
    legend: { top: 0 },
    grid: { left: 50, right: 16, top: 36, bottom: 28 },
    xAxis: { type: "category", data: bars.map((b) => b.label) },
    yAxis: { type: "value", name: "kWh", axisLabel: { formatter: (v) => Math.abs(v) } },
    series: [
      { name: "Self-consumed", type: "bar", stack: "e", color: COLORS.self,
        data: bars.map((b) => item(b, b.self_kwh)) },
      { name: "Import", type: "bar", stack: "e", color: COLORS.import,
        data: bars.map((b) => item(b, b.import_kwh)) },
      { name: "Export", type: "bar", stack: "e", color: COLORS.export,
        data: bars.map((b) => item(b, b.export_kwh == null ? null : -b.export_kwh)) },
      { name: "Solar (no grid data)", type: "bar", stack: "e", color: COLORS.solar,
        data: bars.map((b) => ({
          value: b.import_kwh == null && b.solar_kwh ? b.solar_kwh : null,
          itemStyle: { opacity: 0.35 },
        })) },
      { name: "Solar", type: "line", color: COLORS.solar, symbolSize: 4, connectNulls: false,
        data: bars.map((b) => b.solar_kwh) },
    ],
  }, { notMerge: true });

  const hints = [];
  if (data.child_level) hints.push("Click a bar to drill down.");
  if (bars.some((b) => b.estimated || b.missing)) hints.push("Faded bars contain estimated or missing data.");
  if (bars.some((b) => b.import_kwh == null && b.solar_kwh)) {
    hints.push("Pale yellow bars: solar production while grid data was not yet recorded.");
  }
  $("energy-hint").textContent = hints.join(" ");
  $("energy-title").textContent = `Energy – ${periodLabel(data.level, data.at)}`;
}

energyChart.on("click", (p) => {
  if (!current || !current.child_level) return;
  const b = current.buckets[p.dataIndex];
  if (b) go(current.child_level, b.key);
});

// ---------- power ----------
function rgba(hex, a) {
  const n = parseInt(hex.slice(1), 16);
  return `rgba(${n >> 16}, ${(n >> 8) & 255}, ${n & 255}, ${a})`;
}

async function loadPower(level, at, totals) {
  const box = $("power-box");
  if (level !== "day" && level !== "hour") { box.hidden = true; return; }
  box.hidden = false;
  const p = await getJson(`/api/power?level=${level}&at=${encodeURIComponent(at)}`);
  $("power-title").textContent =
    `Power – ↓ ${fmtKwh(totals.import_kwh)} import · ↑ ${fmtKwh(totals.export_kwh)} export`;
  // Import is drawn above the zero line, export below it.
  const clamp = (fn) => p.grid_w.map(([t, v]) => [t, v == null ? null : fn(v, 0)]);
  const fill = (color, up) => {
    const stops = [{ offset: 0, color: rgba(color, 0.85) }, { offset: 1, color: rgba(color, 0.25) }];
    return new echarts.graphic.LinearGradient(0, 0, 0, 1, up ? stops : stops.reverse());
  };
  const tip = (params) => {
    const rows = [];
    for (const s of params) {
      const v = s.value[1];
      if (v == null) continue;
      if (s.seriesName === "Import") { if (v > 0) rows.push(`${s.marker}↓ Import ${fmtW(v)}`); }
      else if (s.seriesName === "Export") { if (v < 0) rows.push(`${s.marker}↑ Export ${fmtW(-v)}`); }
      else rows.push(`${s.marker}${s.seriesName} ${fmtW(v)}`);
    }
    const time = new Date(params[0].axisValue).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    return [`<b>${time}</b>`, ...rows].join("<br>");
  };
  powerChart.resize();
  powerChart.setOption({
    animation: false,
    tooltip: { trigger: "axis", formatter: tip },
    legend: { top: 0 },
    grid: { left: 60, right: 16, top: 36, bottom: 28 },
    xAxis: { type: "time", min: p.from_ms, max: p.to_ms, axisLine: { onZero: false },
      axisLabel: { formatter: "{HH}:{mm}", hideOverlap: true } },
    yAxis: {
      type: "value", name: "W", axisLabel: { formatter: (v) => Math.abs(v) },
      // Always keep room on both sides of zero so import (up) and export (down) read clearly.
      max: (r) => Math.ceil(Math.max(r.max, 500) / 500) * 500,
      min: (r) => -Math.ceil(Math.max(-r.min, r.max * 0.25, 250) / 500) * 500,
    },
    series: [
      { name: "Import", type: "line", showSymbol: false, color: COLORS.import, data: clamp(Math.max),
        lineStyle: { width: 1.5 }, areaStyle: { color: fill(COLORS.import, true) },
        markLine: { silent: true, symbol: "none", label: { show: false }, data: [{ yAxis: 0 }],
          lineStyle: { color: "#888", type: "solid", width: 1 } } },
      { name: "Export", type: "line", showSymbol: false, color: COLORS.export, data: clamp(Math.min),
        lineStyle: { width: 1.5 }, areaStyle: { color: fill(COLORS.export, false) } },
      { name: "Solar", type: "line", showSymbol: false, color: COLORS.solar, data: p.solar_w,
        lineStyle: { width: 1.5 } },
      { name: "House (est.)", type: "line", showSymbol: false, color: COLORS.house,
        data: p.house_w_est, lineStyle: { width: 1, type: "dashed" } },
    ],
  }, { notMerge: true });
}

// ---------- main ----------
async function load() {
  const state = readHash();
  if (!state) { go("day", todayAt ?? ""); return; }
  const { level, at } = state;
  try {
    const data = await getJson(`/api/energy?level=${level}&at=${encodeURIComponent(at)}`);
    current = data;
    renderCrumbs(level, at);
    renderTotals(data.totals);
    renderEnergy(data);
    $("prev").disabled = !data.prev_at;
    $("next").disabled = !data.next_at;
    await loadPower(level, at, data.totals);
    showError(null);
  } catch (err) {
    showError(err);
  }
}

$("prev").addEventListener("click", () => current?.prev_at && go(current.level, current.prev_at));
$("next").addEventListener("click", () => current?.next_at && go(current.level, current.next_at));
$("today").addEventListener("click", () => todayAt && go("day", todayAt));
addEventListener("hashchange", load);

async function refresh() {
  try {
    await Promise.all([loadLive(), loadHealth()]);
  } catch (err) {
    showError(err);
  }
}

await refresh();
await load();
setInterval(async () => { await refresh(); await load(); }, REFRESH_MS);
