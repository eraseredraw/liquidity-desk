// Runtime smoke test for web/desk.html: the page must paint from the snapshot
// without waiting for quotes/candles, and must not leak undefined/NaN.
import { readFileSync } from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");

function el(id) {
  return { id, innerHTML: "", textContent: "", clientWidth: 900, clientHeight: 500, value: "",
    onclick: null, oninput: null, style: {}, classList: { toggle() {}, add() {}, remove() {} }, dataset: {} };
}
const els = new Map();
const get = (id) => { if (!els.has(id)) els.set(id, el(id)); return els.get(id); };
const document = {
  querySelector: (s) => (s.startsWith("#") ? get(s.slice(1)) : el("anon")),
  querySelectorAll: () => [],
  addEventListener: () => {},
  dispatchEvent: () => true,
  documentElement: {},
};
const getComputedStyle = () => ({ getPropertyValue: () => "#0e161a" });

const symbol = (bias, signal, p) => ({
  bias, engine_signal: signal, ai_verdict: signal, ai_conviction: 2, price: 1.1,
  entry: 1.105, sl: 1.09, tp: 1.12, holdout_ok: false, veto: false,
  scenario_probabilities: p, ai_plan: "ждать закрытия H1", ai_reason: "уровень и тренд",
  reversal_zones: [{ basis: "support", level: 1.09, direction_after_touch: "up",
    reaction_probability_pct: 55, condition: "касание", outcome: { status: "not_touched" } }],
  hourly_outcome: { status: "pending" }, scenario_outcome: { status: "pending" },
});
const forecast = {
  snapshot_at: "2026-12-15T10:00:00+00:00", created_at: "2026-12-15T10:00:05+00:00",
  horizon_hours: 36, symbols: {
    EURUSD: symbol("short", "sell", { up_pct: 10, down_pct: 40, sideways_pct: 50 }),
    XAUUSD: symbol("none", "neutral", { up_pct: 22, down_pct: 22, sideways_pct: 56 }),
  },
};
const now = Math.floor(Date.now() / 1000);
const candles = Array.from({ length: 40 }, (_, i) => ({
  time: now - (39 - i) * 3600, open: 1.1, high: 1.101, low: 1.099, close: 1.1 - i * 0.0001,
}));
const routes = {
  "/api/assistant-forecast/latest": forecast,
  "/api/market/quotes": { quotes: { EURUSD: { price: 1.09 }, XAUUSD: { price: 3747 } } },
  "/api/entry-markers": { markers: [{ symbol: "EURUSD", time: now - 3600, fired: true,
    direction: "long", status: "hit", size_pct: 60 }] },
  "/api/chart": { candles },
};
const fetch = async (url) => {
  const clean = String(url).split("?")[0];
  return clean in routes
    ? { ok: true, status: 200, json: async () => routes[clean] }
    : { ok: false, status: 404, json: async () => ({}) };
};
const series = { setData() {}, setMarkers() {}, createPriceLine() { return {}; }, removePriceLine() {} };
const chartStub = {
  ColorType: { Solid: "solid" }, LineStyle: { Solid: 0, Dashed: 2 },
  createChart: () => ({ addCandlestickSeries: () => series, applyOptions() {},
    timeScale: () => ({ fitContent() {} }) }),
};

const html = readFileSync(path.join(ROOT, "web", "desk.html"), "utf8");
const code = [...html.matchAll(/<script(?![^>]*src)[^>]*>([\s\S]*?)<\/script>/g)].map((m) => m[1]).join("\n");
const sandbox = { document, fetch, window: {}, location: { search: "", href: "" },
  LightweightCharts: chartStub, URLSearchParams, getComputedStyle,
  ResizeObserver: class { observe() {} }, setInterval: () => 0, clearInterval: () => {},
  console, Date, Math, JSON, Number, String, isFinite, setTimeout };
vm.createContext(sandbox);
vm.runInContext(code, sandbox, { filename: "desk.html" });
await new Promise((r) => setTimeout(r, 120));

const text = (id) => String(get(id).innerHTML || "") + String(get(id).textContent || "");
const failures = [];
const chk = (ok, msg) => { if (!ok) failures.push(msg); };
chk(/EURUSD/.test(text("cards")) && /XAUUSD/.test(text("cards")), "карточки не отрисованы");
chk(/снимок 2026-12-15/.test(text("status")), "статус снимка не выставлен");
chk(/НЕ ОТКРЫВАТЬСЯ|ОТКРЫВАТЬ/.test(text("entry")), "панель входа пуста");
chk(/зоны разворота/.test(text("pred")), "панель прогноза без зон");
chk(!/undefined|NaN/.test(text("cards") + text("entry") + text("pred") + text("why")), "в разметке undefined/NaN");
// Режим «Просто»: карточки и панель входа должны нести человеческий текст,
// а плотная таблица — прятаться за .detail-only.
chk(/растёт|падает|боком/.test(text("cards")), "нет простого описания тренда в карточках");
chk(/Сейчас лучше не входить|Сигнал есть/.test(text("entry")), "нет простой фразы в панели входа");
chk(/class="detail-only"/.test(text("entry")), "таблица входа не помечена detail-only");
chk(/class="simple-only/.test(text("cards")), "нет simple-only метки в карточках");

if (failures.length) {
  console.error("FAIL:");
  for (const f of failures) console.error(" -", f);
  process.exit(1);
}
console.log("DESK RENDER OK");
