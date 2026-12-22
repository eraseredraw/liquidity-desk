// Progressive chart load regression: the candle chart and verdict must paint
// without waiting for slow side endpoints (/api/indicator, /api/entry-markers).
import { readFileSync } from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const failures = [];
const chk = (ok, msg) => { if (!ok) failures.push(msg); };

function el(id) {
  return {
    id, innerHTML: "", textContent: "", outerHTML: "", clientWidth: 900, clientHeight: 500,
    onclick: null, onchange: null, style: {}, classList: { toggle() {}, add() {}, remove() {} },
    dataset: {}, attrs: {},
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getAttribute(k) { return this.attrs[k]; },
  };
}
const els = new Map();
const get = (id) => { if (!els.has(id)) els.set(id, el(id)); return els.get(id); };
const document = {
  querySelector: (s) => (s.startsWith("#") ? get(s.slice(1)) : el("anon")),
  querySelectorAll: () => [],
  documentElement: {},
  createElementNS: () => ({ setAttribute() {}, appendChild() {}, textContent: "" }),
};
const getComputedStyle = () => ({ getPropertyValue: () => "#0e161a" });
const now = Math.floor(Date.now() / 1000);
const candles = Array.from({ length: 60 }, (_, i) => ({
  time: now - (59 - i) * 3600, open: 1.1, high: 1.101, low: 1.099, close: 1.1 - i * 0.0005,
}));
const review = {
  record_id: "rec1234567890", symbol: "EURUSD",
  created_at: "2026-12-10T00:00:00+00:00", snapshot_at: "2026-12-10T00:00:00+00:00",
  horizon_hours: 36, horizon_end: "2026-12-11T12:00:00+00:00", bars_in_window: 36,
  verdict: "miss",
  thesis: { bias: "long", conviction: 2, probabilities: { up_pct: 40, down_pct: 10, sideways_pct: 50 },
    signal: "buy", entry: 1.105, sl: 1.09, tp: 1.12, reason: "отбой", plan: "ждать",
    trends: { h1: "up" }, veto: false, holdout_ok: false },
  actual: { status: "graded", realized_class: "down", delta_pct: -1.2, brier: 0.52,
    mfe_pct: 0.2, mae_pct: -1.4, direction_hit: false },
  zone_stats: {}, zones: [], causes: ["направление не совпало: ожидали up, факт down"],
  alternatives: [], costs_note: "без костов",
};
const indicator = {
  symbol: "EURUSD", ok: true, action: "watch", side: "short", score: 60,
  engine_signal: "neutral", tier: "C",
  plan: { trigger: 1.105, sl: 1.11, tp: 1.095, rr: 2, conditional: true, condition: "тест" },
  components: { trend: { value: 25, max: 25 } }, reasons: [],
  missing_gates: [], historical: {}, event: {}, news: {}, disclaimer: "не вероятность",
};
const marker = {
  record_id: "r1", symbol: "EURUSD", time: now - 3600, fired: true, price: 1.101,
  level: 1.099, direction: "long", marker_type: "zone", size_pct: null,
  status: "hit", basis: "support", probability_pct: 60, source: "live", note: "тест",
};
let resolveIndicator;
let resolveMarkers;
const indicatorGate = new Promise((r) => { resolveIndicator = r; });
const markersGate = new Promise((r) => { resolveMarkers = r; });
const routes = {
  "/api/chart": { candles },
  "/api/verdict-review": review,
  "/api/verdict-reviews": { reviews: [review] },
  "/api/assistant-forecast/latest": { symbols: { EURUSD: {} } },
  "/api/projection": { status: "no_forecast", symbols: {} },
  "/api/alerts": { events: [] },
  "/api/desk/events": { events: [] },
};
const fetchedUrls = [];
const fetch = async (url) => {
  fetchedUrls.push(String(url));
  const clean = String(url).split("?")[0];
  if (clean === "/api/indicator") return indicatorGate;
  if (clean === "/api/entry-markers") return markersGate;
  if (clean in routes) return { ok: true, status: 200, json: async () => routes[clean] };
  return { ok: false, status: 404, json: async () => ({}) };
};
const state = { setData: 0, markers: [] };
const series = {
  setData() { state.setData++; }, setMarkers(ms) { state.markers = ms; },
  applyOptions() {}, createPriceLine() { return {}; }, removePriceLine() {},
  priceToCoordinate() { return null; },
};
const chartStub = {
  ColorType: { Solid: "solid" }, LineStyle: { Solid: 0, Dashed: 2 },
  createChart: () => ({
    addCandlestickSeries: () => series, applyOptions() {},
    timeScale: () => ({ fitContent() {}, subscribeVisibleLogicalRangeChange() {},
      timeToCoordinate() { return null; }, coordinateToTime() { return null; } }),
  }),
};
const sandbox = {
  document, fetch, LightweightCharts: chartStub, location: { search: "?symbol=EURUSD", href: "" },
  URLSearchParams, requestAnimationFrame: (cb) => { try { cb(); } catch (e) {} },
  getComputedStyle, ResizeObserver: class { observe() {} }, console,
  Date, Math, JSON, Number, String, Array, Object, Set, Map, Promise,
  isFinite, parseFloat, parseInt, setTimeout, clearTimeout,
};
vm.createContext(sandbox);
const html = readFileSync(path.join(ROOT, "web", "chart.html"), "utf8");
const code = [...html.matchAll(/<script(?![^>]*src)[^>]*>([\s\S]*?)<\/script>/g)].map((m) => m[1]).join("\n");
vm.runInContext(code, sandbox, { filename: "chart.html" });

async function waitFor(fn, ms = 1000) {
  const t0 = Date.now();
  while (!fn() && Date.now() - t0 < ms) await sleep(10);
  return fn();
}

await waitFor(() => state.setData > 0 && /EURUSD/.test(get("status").textContent));
chk(state.setData > 0, "chart did not draw before slow side endpoints resolved");
chk(fetchedUrls.some((u) => u.startsWith("/api/entry-markers") &&
    /[?&]symbol=EURUSD(?:&|$)/.test(u)),
  "entry markers requested without symbol filter (top-120 list drops chart arrows)");
chk(/НЕ СРАБОТАЛ/.test(get("outcome").innerHTML), "verdict panel not rendered early");
chk(/направление не совпало/.test(get("review").innerHTML), "review not rendered early");
chk(/loading|загрузка/i.test(get("indicator").innerHTML), "indicator not in loading state");
chk(!state.markers.some((m) => /ЗОНА/.test(m.text)), "markers appeared before /api/entry-markers resolved");

resolveMarkers({ ok: true, status: 200, json: async () => ({ markers: [marker], sources: { live: 1, replay: 0 } }) });
resolveIndicator({ ok: true, status: 200, json: async () => indicator });
await waitFor(() => state.markers.some((m) => /ЗОНА/.test(m.text)) &&
  /60\.0\/100/.test(get("indicator").innerHTML));
chk(state.markers.some((m) => /ЗОНА/.test(m.text)), "archive marker missing after lazy markers resolved");
chk(/60\.0\/100/.test(get("indicator").innerHTML), "indicator missing after lazy endpoint resolved");
chk(!/undefined|NaN/.test(get("indicator").innerHTML + get("eventsList").innerHTML),
  "undefined/NaN leaked after progressive update");

if (failures.length) {
  console.error("FAIL:");
  for (const f of failures) console.error(" -", f);
  process.exit(1);
}
console.log("CHART PROGRESSIVE RENDER OK");
