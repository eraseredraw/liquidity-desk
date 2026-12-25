// Runtime smoke test for web/chart.html: executes the real inline JS with a
// minimal DOM stub and fixtures. Catches null-node crashes and "undefined"
// leaking into the narrative — the two failure modes a static check misses.
import { readFileSync } from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");

function el(id) {
  return {
    id, innerHTML: "", textContent: "", outerHTML: "", clientWidth: 900, clientHeight: 500,
    onclick: null, onchange: null, style: {}, classList: { toggle() {}, add() {}, remove() {} },
    dataset: {},
  };
}
const els = new Map();
function get(id) {
  if (!els.has(id)) els.set(id, el(id));
  return els.get(id);
}
const document = {
  querySelector: (s) => (s.startsWith("#") ? get(s.slice(1)) : el("anon")),
  querySelectorAll: () => [],
  documentElement: {},
  // SVG-оверлей условных входов (drawProjectionOverlay) создаёт узлы через
  // createElementNS; заглушке достаточно молчаливых методов.
  createElementNS: () => ({ setAttribute() {}, appendChild() {}, textContent: "" }),
};
const getComputedStyle = () => ({ getPropertyValue: () => "#0e161a" });

const now = Math.floor(Date.now() / 1000);
const candles = Array.from({ length: 60 }, (_, i) => ({
  time: now - (59 - i) * 3600, open: 1.1, high: 1.101, low: 1.099, close: 1.1 - i * 0.0005,
}));
const review = {
  record_id: "rec1234567890", symbol: "EURUSD", created_at: "2026-12-10T00:00:00+00:00",
  snapshot_at: "2026-12-10T00:00:00+00:00", horizon_hours: 36,
  horizon_end: "2026-12-11T12:00:00+00:00", bars_in_window: 36,
  verdict: "miss",
  thesis: { bias: "long", conviction: 2, probabilities: { up_pct: 40, down_pct: 10, sideways_pct: 50 },
    signal: "buy", entry: 1.105, sl: 1.09, tp: 1.12, reason: "отбой от поддержки", plan: "ждать закрытия H1 выше входа",
    trends: { h1: "up", h4: "down" }, veto: false, holdout_ok: false, patterns: [] },
  actual: { status: "graded", realized_class: "down", delta_pct: -1.2, sigma_pct: 0.3,
    brier: 0.52, mfe_pct: 0.2, mae_pct: -1.4, direction_hit: false },
  zone_stats: { total: 2, touched: 1, reacted: 1, failed: 0, untouched: 1 },
  zones: [{ basis: "support", level: 1.1, direction: "up", probability_pct: 55,
    condition: "касание + закрытие H1 выше", status: "touched_reacted", reaction_hit: true }],
  causes: ["направление не совпало: ожидали up, факт down", "сработал импульс, а не отбой"],
  alternatives: [
    { name: "продать и держать до конца горизонта", return_pct: 1.2, note: "close→close" },
    { name: "не торговать", return_pct: 0, note: "нулевой риск" },
  ],
  best_alternative: { name: "продать и держать до конца горизонта", return_pct: 1.2 },
  costs_note: "без костов",
};
const review2 = { ...review, record_id: "rec2", verdict: "hit", actual: { ...review.actual, delta_pct: 0.4 }, causes: ["направление совпало с фактом"] };

const routes = {
  "/api/assistant-forecast/latest": { symbols: { EURUSD: {}, GBPUSD: {} } },
  "/api/chart": { symbol: "EURUSD", interval: "1h", candles,
    provenance: { provider: "yahoo", instrument_fidelity: "exact",
      last_bar_final: true, validation_status: "PASS" },
    integrity: { policy: "flag", stale: false, gap_count: 0, future_count: 0, jump_flags: [] } },
  "/api/entry-markers": { markers: [] },
  "/api/verdict-review": review,
  "/api/verdict-reviews": { count: 2, reviews: [review, review2] },
  "/api/indicator": {
    symbol: "EURUSD", ok: true, action: "watch", side: "short", score: 60,
    engine_signal: "neutral", tier: "C",
    plan: { trigger: 1.105, sl: 1.11, tp: 1.095, rr: 2, conditional: true,
      condition: "касание и закрытие H1" },
    components: { trend: { value: 25, max: 25, note: "4/4" },
      validation: { value: 25, max: 25, note: "holdout" } },
    reasons: [{ delta: 25, text: "тренды 4/4" }],
    missing_gates: ["engine", "holdout"],
    historical: { holdout_ok: false, verified_edge: false, costs_measured: false,
      best_setup: { setup: "breakout_h1", net_exp: -0.109, winrate_net: 41.7,
        n_closed: 643, killed: true } },
    event: { status: "no_upcoming" },
    news: { line: "нет новостей", headlines: [] },
    disclaimer: "не вероятность",
  },
};
const fetch = async (url) => {
  const clean = String(url).split("?")[0];
  if (!(clean in routes)) return { ok: false, status: 404, json: async () => ({}) };
  return { ok: true, status: 200, json: async () => routes[clean] };
};

const chartStub = {
  ColorType: { Solid: "solid" }, LineStyle: { Solid: 0, Dashed: 2 },
  createChart: () => ({
    addCandlestickSeries: () => ({
      setData() {}, setMarkers() {}, applyOptions() {},
      createPriceLine() { return {}; }, removePriceLine() {},
    }),
    applyOptions() {}, timeScale: () => ({ fitContent() {}, subscribeVisibleLogicalRangeChange() {} }),
  }),
};
const location = { search: "?symbol=EURUSD", href: "" };

const html = readFileSync(path.join(ROOT, "web", "chart.html"), "utf8");
const code = [...html.matchAll(/<script(?![^>]*src)[^>]*>([\s\S]*?)<\/script>/g)].map((m) => m[1]).join("\n");
// rAF-колбэк оверлея рисует SVG по координатам графика; в тесте графика нет,
// поэтому ошибки внутри колбэка глотаем — как браузер, не роняя renderLevels.
const requestAnimationFrame = (cb) => { try { cb(); } catch (e) {} };
const sandbox = { document, fetch, LightweightCharts: chartStub, location, URLSearchParams,
  requestAnimationFrame,
  getComputedStyle, ResizeObserver: class { observe() {} }, console, Date, Math, JSON, Number, String, isFinite, parseFloat, parseInt };
vm.createContext(sandbox);
vm.runInContext(code, sandbox, { filename: "chart.html" });

await new Promise((r) => setTimeout(r, 50));

const text = (id) => String(get(id).innerHTML || "") + String(get(id).textContent || "");
const failures = [];
const chk = (ok, msg) => { if (!ok) failures.push(msg); };
chk(/EURUSD/.test(text("status") + text("hSym")), "статус/символ не отрисованы");
chk(/ДАННЫЕ OK/.test(text("dataQuality")) && /источник yahoo/.test(text("dataQuality")),
    "provenance/integrity бейдж не показан");
chk(/НЕ СРАБОТАЛ/.test(text("outcome") + text("hVerdict")), "вердикт miss не показан");
chk(/направление не совпало/.test(text("review")), "причина промаха не показана");
chk(/продать и держать/.test(text("review")), "альтернативный путь не показан");
chk(/ВХОД/.test(text("levels")), "таблица уровней без входа");
chk(!/undefined|NaN/.test(text("levels") + text("outcome") + text("why")), "в разметке undefined/NaN");
chk(/support 1\.1/.test(text("zones")) || /support/.test(text("zones")), "зоны не отрисованы");
chk(/60\.0\/100/.test(text("indicator")) && /1\.105/.test(text("indicator")),
    "индикатор входа не отрисован");
chk(/breakout_h1/.test(text("indicator")), "история индикатора без статистики");
chk(!/undefined|NaN/.test(text("indicator")), "undefined/NaN в индикаторе");

if (failures.length) {
  console.error("FAIL:");
  for (const f of failures) console.error(" -", f);
  process.exit(1);
}
console.log("CHART RENDER OK");
