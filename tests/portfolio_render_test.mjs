// F13 / B4 portfolio: closed journal trades only, honest empty state (zero
// invented numbers), callable/cumulative equity SVG with clickable points.
import { readFileSync } from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");
const read = (rel) => readFileSync(path.join(ROOT, rel), "utf8");
const failures = [];
const chk = (ok, msg) => { if (!ok) failures.push(msg); };

function makeEl(id) {
  const classes = new Set();
  return {
    id, innerHTML: "", textContent: "", className: "", value: "",
    style: {}, dataset: {}, attrs: {},
    classList: {
      add(c) { classes.add(c); },
      remove(c) { classes.delete(c); },
      contains(c) { return classes.has(c); },
      toggle(c, on) {
        const has = on === undefined ? !classes.has(c) : !!on;
        if (has) classes.add(c); else classes.delete(c);
        return has;
      },
    },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getAttribute(k) { return this.attrs[k]; },
    appendChild() {}, querySelectorAll() { return []; },
    focus() {}, click() {}, onclick: null, onkeydown: null, oninput: null,
  };
}

const forecast = {
  snapshot_at: new Date(Date.now() - 5 * 60000).toISOString(),
  created_at: new Date().toISOString(), horizon_hours: 36,
  symbols: {
    EURUSD: {
      bias: "none", engine_signal: "neutral", price: 1.1,
      entry: null, sl: null, tp: null, holdout_ok: false, veto: true,
      kill_zone: false, entry_rule: { level: null, direction: "long" },
      reversal_zones: [],
      scenario_probabilities: { up_pct: 33, down_pct: 33, sideways_pct: 34 },
    },
  },
};

const routes = {
  "/api/assistant-forecast/latest": forecast,
  "/api/alerts": { events: [], config: { live_send: false } },
  "/api/health": { ok: true, feeds: { ok: true, alerts: [] } },
  "/api/projection": { status: "empty" },
  "/api/indicator": { status: "empty" },
  "/api/market/quotes": { quotes: {} },
};

async function runScenario(journal) {
  const els = new Map();
  const get = (id) => { if (!els.has(id)) els.set(id, makeEl(id)); return els.get(id); };
  const handlers = {};
  const pfCache = { html: null, nodes: [] };
  const makePfNode = (idx) => {
    const node = makeEl("pf-" + idx);
    node.attrs["data-pf-i"] = String(idx);
    node.dataset.pfI = String(idx);
    return node;
  };
  const document = {
    readyState: "complete", title: "",
    documentElement: makeEl("html"), head: makeEl("head"), body: makeEl("body"),
    createElement: (tag) => makeEl(tag),
    getElementById: (id) => get(id),
    querySelector: (sel) => {
      if (typeof sel === "string" && sel.startsWith("#")) return get(sel.slice(1));
      return makeEl("anon");
    },
    querySelectorAll: (sel) => {
      if (sel === "[data-pf-i]") {
        const html = get("pfChart").innerHTML;
        if (pfCache.html !== html) {
          pfCache.html = html;
          pfCache.nodes = [...html.matchAll(/<g class="pf-pt" data-pf-i="(\d+)"/g)]
            .map((m) => makePfNode(Number(m[1])));
        }
        return pfCache.nodes;
      }
      return [];
    },
    addEventListener(type, fn) { (handlers[type] ||= []).push(fn); },
    dispatchEvent(ev) {
      for (const fn of handlers[ev && ev.type] || []) {
        try { fn(ev); } catch (e) {}
      }
      return true;
    },
  };
  const store = new Map();
  if (journal && journal.length) store.set("ld_journal_v2", JSON.stringify(journal));
  const localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k),
  };
  const location = { search: "", href: "http://127.0.0.1:8000/" };
  const fetch = async (url, opts) => {
    const clean = String(url).split("?")[0];
    const method = (opts && opts.method) || "GET";
    if (clean === "/api/ui-journal") {
      if (method === "PUT") return { ok: false, status: 503, json: async () => ({}) };
      return { ok: true, status: 200, json: async () => ({ ok: true, entries: [] }) };
    }
    if (routes[clean]) {
      return { ok: true, status: 200, json: async () => routes[clean] };
    }
    return { ok: false, status: 404, json: async () => ({}) };
  };
  class CustomEventShim {
    constructor(type, init) { this.type = type; this.detail = init && init.detail; }
  }
  const windowObj = { document, location, localStorage };
  const sandbox = {
    window: windowObj, document, fetch, location, localStorage,
    URL: { createObjectURL: () => "blob:" }, Blob: class {},
    confirm: () => false, prompt: () => null, alert: () => {},
    setInterval: () => 0, clearInterval: () => {},
    requestAnimationFrame: () => 0, console, Date, Math, JSON, Number,
    String, Array, Object, Promise, isFinite, setTimeout, URLSearchParams,
    CustomEvent: CustomEventShim,
  };
  vm.createContext(sandbox);
  vm.runInContext(read("web/i18n.js"), sandbox, { filename: "i18n.js" });
  const html = read("web/desk_v2.html");
  const code = [...html.matchAll(/<script(?![^>]*src)[^>]*>([\s\S]*?)<\/script>/g)]
    .map((m) => m[1]).join("\n");
  vm.runInContext(code, sandbox, { filename: "desk_v2.html" });
  await new Promise((r) => setTimeout(r, 160));
  return { sandbox, document, get, pfNodes: () => pfCache.nodes, store };
}

const dyn = (get) => ["pfStats", "pfChart", "pfDetail"].map((id) => {
  const el = get(id);
  return String(el.innerHTML || "") + String(el.textContent || "");
}).join("\n");

/* ── 1. Empty journal: honest empty state, zero invented numbers ─────── */
{
  const { sandbox, get } = await runScenario([]);
  const out = dyn(get);
  chk(sandbox.portfolioData() === null, "empty journal must yield no portfolio data");
  chk(get("pfStats").innerHTML === "", "empty journal must not render stats");
  chk(/Нет закрытых сделок/.test(get("pfChart").innerHTML),
    "empty journal missing empty-state message");
  chk(!/[0-9]/.test(out), "empty journal invented a number: " + out);
  chk(!/NaN|undefined|\$|%/.test(out), "empty journal leaked numeric symbols: " + out);
  chk(get("pfDetail").innerHTML === "", "empty journal must not render trade detail");
}

/* ── 2. Only open trades: still empty, open positions never count ────── */
{
  const openOnly = [
    { id: "o1", at: "2026-12-01T00:00:00Z", symbol: "EURUSD", side: "long",
      entry: 1.1, stop: 1.09, tp: 1.13, lots: 0.1, status: "open" },
    { id: "o2", at: "2026-12-02T00:00:00Z", symbol: "XAUUSD", side: "short",
      entry: 3700, stop: 3730, tp: 3600, lots: 0.02, status: "open" },
  ];
  const { sandbox, get } = await runScenario(openOnly);
  chk(sandbox.portfolioData() === null, "open-only journal must yield no portfolio");
  chk(get("pfStats").innerHTML === "", "open-only journal must not render stats");
  chk(/Нет закрытых сделок/.test(get("pfChart").innerHTML),
    "open-only journal missing empty-state message");
  chk(!/[0-9]/.test(dyn(get)), "open-only journal invented numbers");
}

/* ── 3. Closed trades: cumulative curve, clickable points, open ignored ─ */
{
  const journal = [
    { id: "c1", at: "2026-12-01T09:00:00Z", closed_at: "2026-12-01T10:00:00Z",
      symbol: "EURUSD", side: "long", entry: 1.1, stop: 1.09, tp: 1.13,
      lots: 0.1, status: "closed", exit: 1.12, pnl: 200, r: 2 },
    { id: "c2", at: "2026-12-02T09:00:00Z", closed_at: "2026-12-02T10:00:00Z",
      symbol: "XAUUSD", side: "short", entry: 3700, stop: 3720, tp: 3640,
      lots: 0.01, status: "closed", exit: 3710 },
    { id: "c3", at: "2026-12-03T09:00:00Z", closed_at: "2026-12-03T10:00:00Z",
      symbol: "GBPJPY", side: "long", entry: 195, stop: 194, tp: 197,
      lots: 0.01, status: "closed", exit: 196, pnl: 100, r: 1 },
    { id: "o1", at: "2026-12-04T09:00:00Z", symbol: "EURUSD", side: "long",
      entry: 1.1, stop: 1.09, tp: 1.13, lots: 0.1, status: "open" },
    { id: "bad", at: "2026-12-05T09:00:00Z", symbol: "EURUSD", side: "long",
      entry: 1.1, stop: 1.09, lots: 0.1, status: "closed" },
  ];
  const { sandbox, get, pfNodes } = await runScenario(journal);
  const d = sandbox.portfolioData();
  chk(!!d && d.n === 3, "portfolio must count 3 valid closed trades, got " + (d && d.n));
  chk(d && d.wins === 2 && d.losses === 1, "wins/losses wrong");
  chk(d && Math.abs(d.pnl - 290) < 1e-9, "cumulative P&L must be 290, got " + (d && d.pnl));
  chk(d && Math.abs(d.maxDD - 10) < 1e-9, "max drawdown must be 10, got " + (d && d.maxDD));
  const stats = get("pfStats").innerHTML;
  for (const needle of [">3<", "66.7%", "+290.00 $", "-10.00 $", "30.00", "+0.83R"]) {
    chk(stats.includes(needle), `portfolio stats missing ${needle}: ${stats}`);
  }
  const chart = get("pfChart").innerHTML;
  chk(/<svg /.test(chart) && /<polyline /.test(chart) && /<polygon /.test(chart),
    "equity SVG/polyline/area missing");
  chk((chart.match(/class="pf-pt"/g) || []).length === 3, "expected 3 clickable points");
  chk(/data-pf-i="0"/.test(chart) && /data-pf-i="2"/.test(chart), "points miss data-pf-i index");
  const all = dyn(get);
  chk(!/undefined|NaN/.test(all), "portfolio leaked undefined/NaN: " + all);
  chk(/Нажми точку/.test(get("pfDetail").innerHTML), "detail prompt missing");

  const pts = pfNodes();
  chk(pts.length === 3, "clickable nodes not bound: " + pts.length);
  pts[0].onclick();
  chk(/EURUSD/.test(get("pfDetail").innerHTML) && /\+200\.00 \$/.test(get("pfDetail").innerHTML) &&
      /\+2\.00/.test(get("pfDetail").innerHTML), "point 0 detail wrong: " + get("pfDetail").innerHTML);
  chk(pts[0].classList.contains("on") && !pts[1].classList.contains("on"), "selected point class wrong");
  pts[1].onclick();
  chk(/XAUUSD/.test(get("pfDetail").innerHTML) && /-10\.00 \$/.test(get("pfDetail").innerHTML) &&
      /-0\.50/.test(get("pfDetail").innerHTML), "derived XAUUSD P&L/R detail wrong: " + get("pfDetail").innerHTML);
  chk(pts[1].classList.contains("on") && !pts[0].classList.contains("on"), "selection did not move");
  let prevented = false;
  pts[2].onkeydown({ key: "Enter", preventDefault() { prevented = true; } });
  chk(prevented, "keyboard activation did not preventDefault");
  chk(/GBPJPY/.test(get("pfDetail").innerHTML), "keyboard activation did not select point");

  // English repaint keeps the same honest data contract.
  sandbox.window.LD_I18N.setLang("en");
  await new Promise((r) => setTimeout(r, 20));
  const enStats = get("pfStats").innerHTML;
  chk(/profit factor/.test(enStats) && /max drawdown \$/.test(enStats),
    "English portfolio stats not translated: " + enStats);
  chk(/Cumulative P&amp;L curve/.test(get("pfChart").innerHTML), "English chart aria not translated");
  pfNodes()[0].onclick();
  chk(/trade #1/.test(get("pfDetail").innerHTML), "English detail not translated: " + get("pfDetail").innerHTML);
}

/* ── 4. Malicious symbol is escaped in clickable detail ──────────────── */
{
  const journal = [
    { id: "x1", at: "2026-12-01T09:00:00Z", closed_at: "2026-12-01T10:00:00Z",
      symbol: "<img src=x onerror=1>", side: "long", entry: 1, stop: 0.9,
      lots: 0.01, status: "closed", exit: 1.2, pnl: 10, r: 2 },
  ];
  const { get, pfNodes } = await runScenario(journal);
  pfNodes()[0].onclick();
  const detail = get("pfDetail").innerHTML;
  chk(detail.includes("&lt;img src=x onerror=1&gt;"), "symbol not escaped in detail: " + detail);
  chk(!/<img /.test(detail), "raw HTML leaked into portfolio detail");
}

if (failures.length) {
  console.error("PORTFOLIO RENDER FAIL:\n - " + failures.join("\n - "));
  process.exit(1);
}
console.log("PORTFOLIO RENDER OK");
