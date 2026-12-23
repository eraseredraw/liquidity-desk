// Runtime smoke test for the six «скоро» pages: real inline scripts execute
// against deterministic fixtures in a Node DOM stub (no browser required).
import { readFileSync } from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");
const failures = [];
const chk = (ok, msg) => { if (!ok) failures.push(msg); };
const read = (rel) => readFileSync(path.join(ROOT, rel), "utf8");
const inlineCode = (html) =>
  [...html.matchAll(/<script(?![^>]*src)[^>]*>([\s\S]*?)<\/script>/g)].map((m) => m[1]).join("\n");

function makeEl(id) {
  const classes = new Set();
  return {
    id, innerHTML: "", textContent: "", outerHTML: "", className: "", value: "",
    hidden: true, style: {}, dataset: {}, attrs: {},
    classList: {
      add(c) { classes.add(c); }, remove(c) { classes.delete(c); },
      contains(c) { return classes.has(c); },
      toggle(c, on) {
        const has = on === undefined ? !classes.has(c) : !!on;
        if (has) classes.add(c); else classes.delete(c);
        return has;
      },
    },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getAttribute(k) { return this.attrs[k]; },
    addEventListener() {}, removeEventListener() {},
    appendChild() {}, insertBefore() {}, focus() {}, click() {},
    querySelector() { return null; }, querySelectorAll() { return []; },
  };
}

function makeDoc() {
  const els = new Map();
  const get = (id) => {
    if (!els.has(id)) els.set(id, makeEl(id));
    return els.get(id);
  };
  return {
    readyState: "complete", title: "",
    documentElement: makeEl("html"), head: makeEl("head"), body: makeEl("body"),
    activeElement: makeEl("active"), hidden: false,
    createElement: (tag) => makeEl(tag),
    createElementNS: () => ({ setAttribute() {}, appendChild() {}, textContent: "" }),
    getElementById: (id) => get(id),
    querySelector: (sel) => {
      if (typeof sel === "string") {
        if (sel.startsWith("#")) return get(sel.slice(1));
        const m = sel.match(/^(\w+)\[data-([\w-]+)="([^"]+)"\]$/);
        if (m) {
          const el = makeEl(m[1] + "-" + m[3]);
          if (m[2] === "close") el.dataset.close = m[3];
          return el;
        }
      }
      return null;
    },
    querySelectorAll: () => [],
    addEventListener() {}, removeEventListener() {},
  };
}

const FIXTURES = {
  "/api/zones-map": {
    status: "ok", generated: "2026-12-23T18:00:00+00:00", source: "test",
    note: "уровни из снимка",
    symbols: {
      XAUUSD: {
        price: 3600.0, direction: "short", tier: "C", tier_text: "наблюдение",
        zone_below: 3590.0, zone_above: 3620.0, support: 3595.0, resistance: 3630.0,
        h4_support: 3580.0, resistance_h4: 3640.0, equilibrium: 3700.0,
        atr_h1: 10.0, dist_atr: 0.5, rsi_h1: 50.0,
        tline_support: 3550.0, tline_resistance: 3700.0,
        fib: { "0.382": 3610.0, "0.5": 3605.0, "0.618": 3600.0 },
        mtf: { h1: [3595.0, 3630.0] }, blocking: ["вне kill-zone"],
      },
      GBPJPY: {
        price: 206.2, zone_below: 205.0, zone_above: 208.0,
        support: 205.0, resistance: 208.0, h4_support: 204.0,
        resistance_h4: 209.0, equilibrium: 206.5,
      },
    },
  },
  "/api/setups": {
    status: "ok", generated: "2026-12-17T17:34:10+00:00",
    costs: { source: "assumption", measured: false, note: "оценка" },
    multiple_testing: { holm: { alpha: 0.05, k_tests: 20 }, tests: [
      { name: "XAUUSD:breakout_h1", raw_p: 0.41459, adj_p: 1.0 },
    ] },
    symbols: { XAUUSD: {
      reversal_m5: { n_closed: 13, winrate_net: 15.4, ci_low: 4.3, ci_high: 42.2,
        net_exp: -0.5858, kill: { killed: true },
        split_70_30: { train: { winrate_net: 23.1, net_exp: -0.3366 },
                       test: { winrate_net: 15.4, net_exp: -0.5858 } } },
      breakout_h1: { n_closed: 510, winrate_net: 44.1, ci_low: 39.9, ci_high: 48.5,
        net_exp: 0.0101, kill: { killed: false },
        bootstrap: { low: -0.0865, high: 0.1079 },
        split_70_30: { train: { n_closed: 357, winrate_net: 45.7, net_exp: 0.044 },
                       test: { n_closed: 153, winrate_net: 40.5, net_exp: -0.069 } },
        walk_forward: { windows: [{ train_n: 239, test_n: 57 }],
          oos_summary: { n_closed: 57, winrate_net: 40.5, net_exp: -0.069 } },
        buy_and_hold: { return_pct: 39.43 },
      },
    } },
  },
  "/api/pipeline": {
    status: "ok", source: "sentinel_state.json", note: "research/demo",
    symbols: { XAUUSD: {
      last_check: "2026-12-23T18:00:00+00:00",
      loop: { strategies_run: ["zone"], num_signals: 0, stop_reason: "no_signals" },
      trace: [{ step: 0, sid: null, ok: true, detail: "routing" }],
      evaluations: ["XAUUSD: no signals"],
    } },
    agents: { events_total: 4, seats_with_events: 1, count: 10,
      seats: [{ seat: "CHIEF", events_count: 4, state: "events_recorded",
        last_event: { kind: "llm_review_skipped", text: "no router" } }] },
  },
  "/api/llm-review": {
    status: "ok", source: "agent_events.jsonl", router_configured: false,
    note: "analysis only", counts: { reviewed: 1, skipped: 1, total: 2 },
    reviews: [{ ts: "2026-12-23T10:00:00+00:00", kind: "llm_review",
      stance: "AGREED", artifact: { bull: "b", bear: "s", judge: "AGREED" } }],
    skipped: [{ ts: "2026-12-23T11:00:00+00:00", reason: "no_llm_router",
      text: "skipped" }],
  },
  "/api/oracle": {
    status: "ok", generated: "2026-08-18T16:04:37+00:00", age_hours: 3000,
    stale: true, checked: 66, db_count: 66, advices_dir_present: false,
    note: "CLI", report_md: "# ORACLE REPORT",
    by_symbol: { XAUUSD: { advices: 16, buy_zone_reach: 0.0, sell_zone_reach: 0.0,
      actions: 0, action_winrate: null, action_expectancy: null } },
  },
  "/api/paper": {
    status: "ok", equity: 100000, cash: 100000, initial_equity: 100000,
    realized_pnl: 0, realized_r: 0,
    stats: { closed: 1, open: 1, winrate: 100.0, avg_r: 1.0, costs_measured: false },
    orders: [
      { id: "aaaa1111-0000", symbol: "GBPJPY", side: "buy", entry: 206.2,
        stop: 205.2, tp: 208.2, lots: 0.74, rr: 2.0, status: "open",
        exit: null, gross_r: null, closed_r: null, pnl_usd: null },
      { id: "bbbb2222-0000", symbol: "GBPJPY", side: "buy", entry: 206.2,
        stop: 205.2, tp: 208.2, lots: 0.74, rr: 2.0, status: "closed",
        exit: 208.2, gross_r: 2.0, closed_r: 1.96, pnl_usd: 147.0, close_reason: "tp" },
    ],
    events: [{ ts: "2026-12-23T10:00:00+00:00", kind: "order_opened", id: "aaaa1111" }],
    note: "Виртуальный счёт, брокера нет.",
  },
  "/api/gates": {
    GBPJPY: { enabled: true, reason: "holdout passed" },
    XAUUSD: { enabled: false, reason: "holdout failed" },
  },
  "/api/market/quotes": {
    quotes: { GBPJPY: { price: 206.2 }, USDJPY: { price: 150.0 } },
  },
  "/api/heat": {
    status: "ok",
    symbols: [{ symbol: "GBPJPY", bars: 12353, price: 206.2 }],
    windows: ["1mo", "3mo", "6mo", "1y", "2y"],
    disclaimer: "Не стакан, не реальный объём, не прогноз и не сигнал.",
    heat: {
      status: "ok", symbol: "GBPJPY", source: "var/cache/lock/GBPJPY_1h_2y.json",
      basis: "H1 OHLCV", disclaimer: "Не стакан, не реальный объём, не прогноз и не сигнал.",
      window: "2y", bars: 12353, from: "2024-12-15T19:46+00:00", to: "2026-12-15T19:46+00:00",
      price: 206.2, hist_last: 207.91, hist_stale_hours: 192.0,
      range_pct: 8.0, step_pct: 0.25, peak_touches: 420, max_rejections: 40,
      bins: [
        { pct: 0.0, price: 206.2, touches: 420, reject_up: 12, reject_down: 14,
          rejections: 26, heat: 1.0 },
        { pct: 0.25, price: 206.715, touches: 210, reject_up: 5, reject_down: 2,
          rejections: 7, heat: 0.5 },
      ],
      hot_zones: [{ pct_low: 0.0, pct_high: 0.0, price_low: 206.2, price_high: 206.2,
        touches: 420, touches_total: 420, rejections: 26, heat: 1.0 }],
    },
  },
};

async function runPage(file, apiPath, expectations) {
  const html = read(`web/${file}`);
  const doc = makeDoc();
  const requests = [];
  const sandbox = {
    document: doc,
    location: { pathname: apiPath, href: `http://localhost${apiPath}`, search: "" },
    localStorage: { getItem: () => null, setItem() {} },
    fetch: async (url) => {
      requests.push(url);
      const key = String(url).split("?")[0];
      const body = FIXTURES[key];
      if (!body) throw new Error(`unexpected fetch ${url}`);
      return { ok: true, status: 200, json: async () => body };
    },
    console,
  };
  sandbox.window = sandbox;
  sandbox.window.LD_I18N = { t: (k) => k };
  try {
    vm.runInNewContext(inlineCode(html), sandbox, { filename: file });
  } catch (e) {
    chk(false, `${file}: runtime error: ${e.message}`);
    return;
  }
  await new Promise((resolve) => setImmediate(resolve));
  await new Promise((resolve) => setImmediate(resolve));
  chk(requests.length > 0, `${file}: no fetch`);
  chk(requests.length > 0, `${file}: no fetch`);
  for (const [id, needle] of expectations) {
    const content = doc.getElementById(id).innerHTML || doc.getElementById(id).textContent;
    chk(String(content).includes(needle), `${file}: #${id} missing ${needle}`);
  }
}

const CASES = [
  ["zones_map.html", "/zones-map", [["cards", "XAUUSD"], ["cards", "3,590"], ["meta", "2 символов"]]],
  ["reversals.html", "/reversals", [["rows", "XAUUSD"], ["rows", "KILLED"], ["note", "measured=false"]]],
  ["breakouts.html", "/breakouts", [["rows", "0.415"], ["wfRows", "39.4"], ["note", "measured=false"]]],
  ["pipeline.html", "/pipeline", [["cards", "routing"], ["seats", "CHIEF"], ["meta", "sentinel_state.json"]]],
  ["llm_review.html", "/llm-review", [["rows", "AGREED"], ["skips", "no_llm_router"], ["router", "настроен: нет"]]],
  ["oracle.html", "/oracle", [["rows", "XAUUSD"], ["stale", "ОТЧЁТ УСТАРЕЛ"], ["md", "# ORACLE REPORT"]]],
  ["paper.html", "/paper", [["kpis", "100000"], ["orders", "GBPJPY"],
    ["orders", "закрыть"], ["events", "order_opened"], ["gateNote", "holdout failed"]]],
  ["heat.html", "/heat", [["disclaimer", "Не стакан"], ["kpis", "12353"],
    ["bins", "420"], ["hotZones", "206.2"], ["levels", "205.0"]]],
];

for (const [file, apiPath, expectations] of CASES) {
  await runPage(file, apiPath, expectations);
}

if (failures.length) {
  console.error(failures.join("\n"));
  process.exit(1);
}
console.log(`soon pages render: ${CASES.length} ok`);
