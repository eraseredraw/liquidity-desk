// Runtime smoke test for web/screen.html: the screener must build one row per
// instrument from the snapshot, compute ATR/relative strength client-side and
// never leak undefined/NaN into the table.
import { readFileSync } from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");

function el(id) {
  return { id, innerHTML: "", textContent: "", className: "", value: "",
    style: {}, dataset: {}, classList: { toggle() {}, add() {}, remove() {} },
    attrs: {}, setAttribute(k, v) { this.attrs[k] = v; },
    getAttribute(k) { return this.attrs[k]; },
    appendChild() {}, querySelectorAll() { return []; }, querySelector() { return el("q"); },
    onclick: null, oninput: null, click() {} };
}
const els = new Map();
const get = (id) => { if (!els.has(id)) els.set(id, el(id)); return els.get(id); };
const handlers = {};
const document = {
  querySelector: (s) => (s.startsWith("#") ? get(s.slice(1)) : el("anon")),
  querySelectorAll: () => [],
  createElement: () => el("created"),
  getElementById: (id) => get(id),
  addEventListener: (name, fn) => { handlers[name] = fn; },
  dispatchEvent: (ev) => { if (handlers[ev.type]) handlers[ev.type](ev); return true; },
  title: "", head: el("head"), body: el("body"), documentElement: el("html"),
};
const store = new Map();
const localStorage = {
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
};

const sym = (signal, extra) => Object.assign({
  bias: signal, engine_signal: signal, ai_verdict: signal, price: null,
  entry: null, sl: null, tp: null, holdout_ok: true, veto: false, kill_zone: false,
  trends: { trend_w1: "bullish", trend_d1: "bullish", trend_h4: "bullish", trend_h1: "bullish" },
  entry_rule: { level: null, direction: signal === "sell" ? "short" : "long" },
}, extra);

const forecast = {
  snapshot_at: new Date(Date.now() - 10 * 60000).toISOString(),
  symbols: {
    EURUSD: sym("buy", { price: 1.1, entry: 1.098, sl: 1.093, tp: 1.113 }),
    XAUUSD: sym("sell", { price: 3700, entry: 3710, sl: 3730, tp: 3650 }),
    USDJPY: sym("neutral", { price: 150 }),
  },
};

const candlesFor = (s) => {
  const base = s === "XAUUSD" ? 3700 : s === "USDJPY" ? 150 : 1.1;
  const step = base * 0.0002;
  return Array.from({ length: 60 }, (_, i) => {
    const close = base + step * (i - 30);
    return { timestamp: Date.now() - (60 - i) * 3600000,
      open: close, high: close + step, low: close - step, close };
  });
};

const fetch = async (url) => {
  const u = String(url);
  if (u.includes("/api/chart")) {
    const m = /symbol=([A-Z]+)/.exec(u);
    const symName = m ? m[1] : "EURUSD";
    return { ok: true, status: 200, json: async () => ({ candles: candlesFor(symName) }) };
  }
  const clean = u.split("?")[0];
  if (clean === "/api/assistant-forecast/latest") {
    return { ok: true, status: 200, json: async () => forecast };
  }
  if (clean === "/api/market/quotes") {
    return { ok: true, status: 200, json: async () => ({ quotes: {
      EURUSD: { price: 1.101 }, XAUUSD: { price: 3701 }, USDJPY: { price: 150.2 } } }) };
  }
  return { ok: false, status: 404, json: async () => ({}) };
};

const html = readFileSync(path.join(ROOT, "web", "screen.html"), "utf8");
const code = [...html.matchAll(/<script(?![^>]*src)[^>]*>([\s\S]*?)<\/script>/g)].map((m) => m[1]).join("\n");
const sandbox = { document, fetch, window: {}, location: { search: "" }, localStorage,
  URL: { createObjectURL: () => "blob:" }, Blob: class {}, console, Date, Math, JSON,
  Number, String, isFinite, setInterval: () => 0, clearInterval: () => {},
  setTimeout, URLSearchParams, CustomEvent };
vm.createContext(sandbox);
vm.runInContext(readFileSync(path.join(ROOT, "web", "i18n.js"), "utf8"), sandbox, { filename: "i18n.js" });
vm.runInContext(code, sandbox, { filename: "screen.html" });
await new Promise((r) => setTimeout(r, 250));

const text = (id) => String(get(id).innerHTML || "") + String(get(id).textContent || "");
const failures = [];
const chk = (ok, msg) => { if (!ok) failures.push(msg); };

const rows = text("rows");
chk(/EURUSD/.test(rows) && /XAUUSD/.test(rows) && /USDJPY/.test(rows), "в таблице не все инструменты");
chk(/ЛОНГ|LONG/.test(rows), "нет метки сигнала");
chk(/1:3/.test(rows), "нет R:R");
chk(/ATR|%/.test(rows), "нет волатильности");
chk(!/undefined|NaN/.test(rows + text("count") + text("note")), "в таблице undefined/NaN");
chk(/3 из 3/.test(text("count")), "счётчик строк неверен");
chk(/лот из депозита/.test(text("note")), "нет пояснения про лот");

sandbox.window.LD_I18N.setLang("en");
chk(/3 of 3/.test(text("count")), "счётчик не переведён");
chk(/lot from/.test(text("note")), "пояснение про лот не переведено");

if (failures.length) {
  console.error("FAIL:");
  for (const f of failures) console.error(" -", f);
  process.exit(1);
}
console.log("SCREEN RENDER OK");
