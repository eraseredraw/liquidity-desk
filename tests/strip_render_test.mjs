// B2 shared instrument strip (web/strip.js): mounts into [data-ld-strip],
// renders 10 cards with H1 sparkline, Δ24H, holdout badge and filters, and
// opens /chart?symbol= on click. Executes the real script against fixtures.
import { readFileSync } from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");
const failures = [];
const chk = (ok, msg) => { if (!ok) failures.push(msg); };
const read = (rel) => readFileSync(path.join(ROOT, rel), "utf8");

const SYMS = ["EURUSD", "GBPUSD", "AUDUSD", "USDCHF", "USDJPY",
  "EURJPY", "GBPJPY", "XAUUSD", "DAX", "BTCUSD"];

function parseCards(html) {
  const out = [];
  for (const m of html.matchAll(/<article[^>]*data-symbol="([^"]+)"[^>]*>/g)) {
    const sym = m[1];
    out.push({
      sym,
      getAttribute(k) { return k === "data-symbol" ? sym : null; },
      onclick: null, onkeydown: null,
    });
  }
  return out;
}

function parseChips(html) {
  const out = [];
  for (const m of html.matchAll(/<button[^>]*class="ld-strip-chip[^"]*"[^>]*data-c="([^"]+)"[^>]*>/g)) {
    const c = m[1];
    out.push({
      c,
      getAttribute(k) { return k === "data-c" ? c : null; },
      onclick: null,
    });
  }
  return out;
}

function makeHost() {
  let html = "";
  let cards = [];
  let chips = [];
  return {
    _ldStrip: false,
    __ldStripState: null,
    get innerHTML() { return html; },
    set innerHTML(v) {
      html = String(v);
      cards = parseCards(html);
      chips = parseChips(html);
    },
    querySelector(sel) {
      if (sel === ".ld-strip-cards") return { scrollLeft: 0 };
      return null;
    },
    querySelectorAll(sel) {
      if (sel === "[data-symbol]") return cards;
      if (sel === ".ld-strip-chip") return chips;
      return [];
    },
    getAttribute() { return null; },
    _cards() { return cards; },
    _chips() { return chips; },
  };
}

function candles(base) {
  return Array.from({ length: 48 }, (_, i) => ({
    time: 1700000000 + i * 3600,
    open: base, high: base * 1.002, low: base * 0.998,
    close: base + (i - 24) * base * 0.0004,
  }));
}

const host = makeHost();
const listeners = {};
const document = {
  readyState: "complete",
  hidden: false,
  addEventListener(type, fn) { (listeners[type] ||= []).push(fn); },
  querySelectorAll(sel) { return sel === "[data-ld-strip]" ? [host] : []; },
};
const win = {
  location: { search: "", href: "http://127.0.0.1:8000/" },
};
const fetch = async (url) => {
  if (url === "/api/overview") {
    return {
      ok: true,
      json: async () => ({
        symbols: SYMS,
        validation: {
          EURUSD: { holdout_ok: true },
          GBPUSD: { holdout_ok: false, dev: { trades: 40, exp: 0.12 } },
        },
        advice: { GBPUSD: { backtest: { trades: 40 } } },
      }),
    };
  }
  if (url === "/api/assistant-forecast/latest") {
    return {
      ok: true,
      json: async () => ({
        symbols: {
          EURUSD: {
            price: 1.1034, engine_signal: "buy",
            trends: { trend_w1: "bullish", trend_d1: "bullish", trend_h4: "bearish" },
          },
          BTCUSD: { price: 65000, engine_signal: "sell", trends: { trend_h1: "bearish" } },
        },
      }),
    };
  }
  if (url === "/api/market/quotes") {
    return { ok: true, json: async () => ({ quotes: { EURUSD: { price: 1.104 } } }) };
  }
  if (url.startsWith("/api/chart?symbol=")) {
    const sym = decodeURIComponent(url.split("symbol=")[1].split("&")[0]);
    const base = sym === "XAUUSD" ? 3700 : sym === "BTCUSD" ? 65000 : 1.1;
    return { ok: true, json: async () => ({ candles: candles(base) }) };
  }
  return { ok: false, status: 404, json: async () => ({}) };
};

const ctx = vm.createContext({
  window: win, document, fetch, URLSearchParams, console,
  setInterval: () => 0, clearInterval: () => {},
  Math, Date, Number, String, Array, Object, Promise, isFinite,
});
win.document = document;
vm.runInContext(read("web/strip.js"), ctx, { filename: "strip.js" });

async function waitFor(fn, ms = 1500) {
  const t0 = Date.now();
  while (!fn() && Date.now() - t0 < ms) {
    await new Promise((r) => setTimeout(r, 10));
  }
}

await waitFor(() => host._cards().length === 10 &&
  host.innerHTML.includes("ld-spark up"));

chk(host._cards().length === 10, "expected 10 instrument cards");
chk(host.innerHTML.includes("EURUSD"), "EURUSD card missing");
chk(host.innerHTML.includes("1.104"), "live quote price not used");
chk(host.innerHTML.includes("ld-spark"), "sparkline SVG missing");
chk(host.innerHTML.includes("holdout-ok"), "holdout-ok badge missing");
chk(host.innerHTML.includes("overfitted"), "overfitted badge missing");
chk(host.innerHTML.includes("no-data"), "no-data badge missing");
chk(host._chips().length === 6, "expected 6 filter chips");
chk(!/undefined|NaN/.test(host.innerHTML), "undefined/NaN leaked into strip");
chk(host.innerHTML.includes("Δ24"), "Δ24H change missing");

const eur = host._cards().find((c) => c.sym === "EURUSD");
chk(!!(eur && typeof eur.onclick === "function"), "EURUSD card has no click handler");
if (eur && eur.onclick) {
  eur.onclick();
  chk(win.location.href === "/chart?symbol=EURUSD",
    "card click did not open chart: " + win.location.href);
}

const cryptoChip = host._chips().find((c) => c.c === "crypto");
chk(!!(cryptoChip && typeof cryptoChip.onclick === "function"), "crypto chip has no handler");
if (cryptoChip && cryptoChip.onclick) {
  cryptoChip.onclick();
  chk(host._cards().length === 1 && host._cards()[0].sym === "BTCUSD",
    "crypto filter should show only BTCUSD");
  chk(host.innerHTML.includes("ld-strip-chip on"), "active filter chip not marked");
}

/* ── B2 empty/API-down state: no invented prices, no-data badges ────── */
async function testStripApiDown() {
  const errHost = makeHost();
  const errDocument = {
    readyState: "complete",
    hidden: false,
    addEventListener() {},
    querySelectorAll(sel) { return sel === "[data-ld-strip]" ? [errHost] : []; },
  };
  const errWin = { location: { search: "", href: "http://127.0.0.1:8000/" } };
  const failingFetch = async () => ({ ok: false, status: 503, json: async () => ({}) });
  const errCtx = vm.createContext({
    window: errWin, document: errDocument, fetch: failingFetch, URLSearchParams, console,
    setInterval: () => 0, clearInterval: () => {},
    Math, Date, Number, String, Array, Object, Promise, isFinite,
  });
  errWin.document = errDocument;
  vm.runInContext(read("web/strip.js"), errCtx, { filename: "strip.js" });

  await waitFor(() => errHost._cards().length === 10 &&
    /ld-spark-empty/.test(errHost.innerHTML));
  const html = errHost.innerHTML;
  chk(errHost._cards().length === 10, "API-down strip should still list 10 instruments");
  chk(!/undefined|NaN|null/.test(html), "API-down strip leaked undefined/NaN/null");
  chk((html.match(/badge no-data/g) || []).length === 10,
    "API-down strip must mark every card НЕТ ДАННЫХ");
  chk(/<div class="iprice">—<\/div>/.test(html), "API-down strip invented a price");
  chk(/ld-spark-empty/.test(html), "API-down strip has no explicit empty spark state");
  chk(/Δ24Ч —/.test(html) || /Δ24H —/.test(html), "API-down strip invented Δ24Ч");
}

await testStripApiDown();

if (failures.length) {
  console.error("STRIP RENDER FAIL:\n - " + failures.join("\n - "));
  process.exit(1);
}
console.log("STRIP RENDER OK");
