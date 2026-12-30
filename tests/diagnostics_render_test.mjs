// Runtime smoke test for the read-only diagnostics page: inline script executes
// against deterministic fixtures in a Node DOM stub (no browser / no network).
import { readFileSync } from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");
const failures = [];
const chk = (ok, msg) => { if (!ok) failures.push(msg); };
const html = readFileSync(path.join(ROOT, "web/diagnostics.html"), "utf8");
const inlineCode = [...html.matchAll(/<script(?![^>]*src)[^>]*>([\s\S]*?)<\/script>/g)]
  .map((m) => m[1]).join("\n");

function makeEl(id) {
  return {
    id, innerHTML: "", textContent: "", className: "", value: "",
    hidden: true, style: {}, dataset: {},
    setAttribute() {}, getAttribute() { return null; },
    addEventListener(ev, fn) { this._onClick = fn; },
    appendChild() {}, focus() {}, click() { if (this._onClick) this._onClick(); },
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
    readyState: "complete", getElementById: get,
    createElement: (tag) => makeEl(tag),
    querySelector: (sel) => (sel.startsWith("#") ? get(sel.slice(1)) : null),
    querySelectorAll: () => [], addEventListener() {},
  };
}

const CAP = {
  read_only: true, no_network_calls: true, production_change_allowed: false,
  no_independent_oos_validation: true, exact_usable_pairs: 24,
  verdict: "PARTIAL_EXACT_CAPABILITY_NOT_LIVE_DATA",
  missing_api_keys: ["finnhub", "twelvedata"],
  blocked_symbols: { XAUUSD: [] },
  caveats: ["no_network_calls", "exact_capability_not_live_data"],
};
const MET = {
  paper: { n: 0, expectancy_r: null, total_r: 0.0, costs_measured: false },
  shadow: { n: 0, expectancy_r: null, total_r: 0.0 },
  exit_efficiency: { verdict: "NO_OBSERVED_EXCURSIONS", observed_n: 0, avg_giveback_r: null },
  open_order_excursions: { verdict: "NO_OPEN_ORDERS", open_orders: 0, observed_n: 0 },
  mfe_mae_convention: "positive_magnitude_in_R",
  independently_validated: false,
  caveats: ["measured=false", "no_independent_oos_validation"],
};
const CMP = {
  ok: true, read_only: true, production_change_allowed: false,
  no_order_execution: true, independently_validated: false, costs_measured: false,
  mfe_mae_convention: "positive_magnitude_in_R",
  verdict: "NO_CLOSED_ORDERS",
  accounts: {
    single_entry: { orders_total: 0, closed_n: 0, expectancy_r: null, total_r: null,
      max_drawdown_r: null, mfe_r_mean: null, mae_r_mean: null, verdict: "NO_TRADES" },
    lot_acceleration: { orders_total: 0, closed_n: 0, expectancy_r: null, total_r: null,
      max_drawdown_r: null, mfe_r_mean: null, mae_r_mean: null, verdict: "NO_TRADES" },
  },
  paired: { paired_n: 0, mean_net_r_delta_lot_minus_single: null,
    total_net_r_delta_lot_minus_single: null, verdict: "NO_PAIRED_CLOSED_TRADES" },
  caveats: ["descriptive_comparison_of_paper_ledgers_only"],
};

const OB = {
  status: "ok", read_only: true, production_change_allowed: false,
  configured_dataset: false,
  orderbook: { status: "UNAVAILABLE", usable: false, metrics: null, reasons: ["no_local_l2_dataset"] },
};
const CROSS = {
  status: "insufficient_sources", read_only: true, production_change_allowed: false,
  affects_signal_logic: false, affects_order_logic: false, tolerance_pct: 0.5,
  groups_checked: 0, groups_skipped: 41, total_disagreements: 0,
  total_metadata_mismatches: 0, groups: [],
  skipped: [{ group: "EURUSD 1h 2mo", status: "insufficient_sources", sources: ["yahoo"] }],
};
const CAL = {
  status: "ok", read_only: true, production_change_allowed: false,
  affects_gap_detection: true, affects_order_logic: false,
  env_var: "LD_MARKET_CALENDAR", configured: true, path: "/tmp/cal.json",
  calendar: {
    configured: true, source: "broker calendar export", verified: true,
    exported_at: "2026-12-26T00:00:00Z",
    asset_classes: {
      forex: {
        timezone: "America/New_York", full_closures: ["2026-12-25"],
        early_closes: { "2026-12-24": "13:00" }, late_opens: {},
      },
    },
  },
};
const SHADOW = {
  events: 2, observations: 2, evaluated: 1,
  by_outcome: { tp_hit: 1 }, by_strategy: { single_entry: 2 },
  by_session: { europe_us_overlap: 2 }, median_mfe_r: 2.2, median_mae_r: 0.4,
  mean_close_r: 2.0, min_sample: 30, sufficient_sample: false,
  caveats: ["costs_measured_false", "gross_price_path_advisory_only"],
};
const REG = {
  events: 3, signals: 2, seq_ok: true,
  by_status: { ACTIVE: 1, CANDIDATE: 1 },
  by_strategy: { single_entry: 2 }, terminal: 0,
  append_only: true, auto_order_execution: false, recent: [{ signal_id: "s1" }],
};
const VENUE = {
  loaded: false, authoritative_symbols: [], measured: false,
  source_env: "LD_VENUE_SPECS", incomplete_is_conservative: true,
  no_builtin_broker_specs: true,
};
const CTX = {
  status: "ok", read_only: true, production_change_allowed: false,
  daily_range: {
    status: "STALE", quality: { status: "STALE", reasons: ["stale_h1_cache"] },
    previous_day: { high: 1.078, low: 1.071 },
    adr: { mean_range: 0.0063 }, volatility_regime: { label: "normal" },
    current_day: { range_used_pct_of_adr: null },
  },
  breakout: {
    status: "STALE", classification: "failed_breakout",
    level_source: "PDH 2026-12-24",
  },
  scenario_evaluation: {
    verdict: "insufficient_confirmations_for_trade_decision",
    invalidation: "not_computed_no_trade_plan",
  },
};

async function run(fixtures, expectations) {
  const doc = makeDoc();
  const requests = [];
  const sandbox = {
    document: doc, location: { pathname: "/diagnostics", href: "http://localhost/diagnostics", search: "" },
    localStorage: { getItem: () => null, setItem() {} },
    fetch: async (url) => {
      requests.push(url);
      if (!(url in fixtures)) throw new Error(`unexpected fetch ${url}`);
      return { ok: true, status: 200, json: async () => fixtures[url] };
    },
    console,
  };
  sandbox.window = sandbox;
  try {
    vm.runInNewContext(inlineCode, sandbox, { filename: "diagnostics.html" });
  } catch (e) {
    chk(false, `diagnostics.html: runtime error: ${e.message}`);
    return;
  }
  await new Promise((resolve) => setImmediate(resolve));
  await new Promise((resolve) => setImmediate(resolve));
  chk(requests.length === 10, `requests expected 10, got ${requests.length}`);
  for (const [id, needle] of expectations) {
    const el = doc.getElementById(id);
    const content = el.innerHTML || el.textContent;
    chk(String(content).includes(needle), `diagnostics.html: #${id} missing ${needle}`);
    chk(!String(content).includes("undefined"), `diagnostics.html: #${id} contains undefined`);
  }
  return doc;
}

await run({
  "/api/provider-capabilities": CAP,
  "/api/metrics": MET,
  "/api/lifecycle-comparison": CMP,
  "/api/breakout-quality?symbol=EURUSD&level_type=pdh": CTX,
  "/api/orderbook": OB,
  "/api/cross-source": CROSS,
  "/api/market-calendar": CAL,
  "/api/shadow-mode": SHADOW,
  "/api/signal-registry": REG,
  "/api/venue-specs": VENUE,
}, [
  ["meta", "10/10"],
  ["kpis", "PARTIAL_EXACT_CAPABILITY_NOT_LIVE_DATA"],
  ["kpis", "24"],
  ["kpis", "insufficient_sources"],
  ["cap", "finnhub, twelvedata"],
  ["cap", "no_network_calls"],
  ["metrics", "positive_magnitude_in_R"],
  ["metrics", "NO_OBSERVED_EXCURSIONS"],
  ["metrics", "NO_OPEN_ORDERS"],
  ["compare", "single_entry"],
  ["compare", "lot_acceleration"],
  ["compare", "NO_PAIRED_CLOSED_TRADES"],
  ["ctx", "insufficient_confirmations_for_trade_decision"],
  ["ctx", "PDH 2026-12-24"],
  ["ctx", "UNAVAILABLE"],
  ["cross", "41"],
  ["cross", "EURUSD 1h 2mo"],
  ["calendar", "broker calendar export"],
  ["calendar", "America/New_York"],
  ["calendar", "2026-12-25"],
  ["calendar", "LD_MARKET_CALENDAR"],
  ["kpis", "configured"],
  ["kpis", "SHADOW EVALUATED"],
  ["ledgers", "SHADOW MODE /api/shadow-mode"],
  ["ledgers", "tp_hit"],
  ["ledgers", "SIGNAL REGISTRY /api/signal-registry"],
  ["ledgers", "append_only"],
  ["ledgers", "VENUE SPECS /api/venue-specs"],
  ["ledgers", "no_builtin_broker_specs"],
  ["ledgers", "LD_VENUE_SPECS"],
  ["routes", "/api/breakout-quality"],
  ["routes", "/api/lifecycle-comparison"],
  ["routes", "/api/cross-source"],
  ["routes", "/api/market-calendar"],
]);

const doc = await run({
  "/api/provider-capabilities": { __error: "network down" },
  "/api/metrics": MET,
  "/api/lifecycle-comparison": CMP,
  "/api/breakout-quality?symbol=EURUSD&level_type=pdh": CTX,
  "/api/orderbook": OB,
  "/api/cross-source": { __error: "cross-source down" },
  "/api/market-calendar": { __error: "calendar down" },
  "/api/shadow-mode": { __error: "shadow down" },
  "/api/signal-registry": { __error: "registry down" },
  "/api/venue-specs": { __error: "venue specs down" },
}, [
  ["meta", "есть ошибки загрузки"],
  ["cap", "не удалось загрузить"],
  ["metrics", "NO_OBSERVED_EXCURSIONS"],
  ["compare", "NO_CLOSED_ORDERS"],
  ["ctx", "failed_breakout"],
  ["cross", "не удалось загрузить"],
  ["calendar", "не удалось загрузить"],
  ["ledgers", "shadow down"],
  ["ledgers", "registry down"],
  ["ledgers", "venue specs down"],
]);
doc.getElementById("reload").click();

if (failures.length) {
  console.error("DIAGNOSTICS RENDER FAIL:\n" + failures.join("\n"));
  process.exit(1);
}
console.log("DIAGNOSTICS RENDER OK");
