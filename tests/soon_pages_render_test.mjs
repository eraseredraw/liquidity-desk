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
  "/api/paper/samples/summary": {
    path: "/root/work/liquidity-desk/var/paper_samples.jsonl", ticks: 12,
    first_ticked_at: "2026-12-25T17:44:39+00:00",
    last_ticked_at: "2026-12-25T20:15:08+00:00",
    quality_ok: 24, quality_rejected: 96, auto_attempts: 0, auto_wait: 24,
    auto_blocked_by_quality: 96, d1_sources: { native_d1: 24 },
    auto_wait_by_symbol: { AUDUSD: 12, EURJPY: 12 },
    latest_entry_points: {
      AUDUSD: { ticked_at: "2026-12-25T20:15:08+00:00", symbol: "AUDUSD", state: "wait",
        reason: "WAIT/NO TRADE (сигнал не подтверждён)", signal: "neutral",
        last_price: 0.655, nearest_support: 0.65, nearest_resistance: 0.66,
        h1_ema200: 0.654, h4_ema50: 0.653 },
    },
    quality_reject_reasons: { "последняя H1-свеча устарела (N с)": { EURUSD: 12 } },
    signals: { total: 0, by_status: {} }, orders: { total: 0, by_status: {} },
    closed_trades: 0, net_pnl_usd: 0,
    equity_first: 100000, equity_last: 100000, equity_min: 100000, equity_max: 100000,
    note: "Виртуальный paper-журнал, издержки measured=false; малая выборка не является статистическим доказательством.",
    integrity: { ok: true, seq_ok: true, issues: [], issue_count: 0 },
  },
  "/api/paper": {
    status: "ok", equity: 100000, cash: 100000, initial_equity: 100000,
    realized_pnl: 0, realized_r: 0,
    stats: { closed: 1, open: 1, pending: 1, expired: 1, cancelled: 0,
      ambiguous_exits: 1, winrate: 100.0, avg_r: 1.0, costs_measured: false,
      signals: { total: 1, rejected: 0 },
      execution_level: { fill_rate: 33.3, expiration_rate: 33.3,
        cancel_rate: 0.0, missed_rate: null, rejection_rate: 0.0 } },
    orders: [
      { id: "aaaa1111-0000", symbol: "GBPJPY", type: "market", side: "buy",
        entry: 206.2, stop: 205.2, tp: 208.2, lots: 0.74, rr: 2.0, status: "open",
        setup_id: "setup-a", execution_seq: 1, cost_r: 0.04, costs_measured: false,
        exit: null, gross_r: null, closed_r: null, pnl_usd: null },
      { id: "bbbb2222-0000", symbol: "GBPJPY", type: "limit", side: "buy",
        entry: 205.2, stop: 204.2, tp: 207.2, lots: 0.74, rr: 2.0, status: "closed",
        setup_id: "setup-a", execution_seq: 2, cost_r: 0.04, costs_measured: false,
        fill: { price: 205.2, trigger: "level", slippage: 0 },
        exit: 207.2, gross_r: 2.0, closed_r: 1.96, pnl_usd: 147.0, close_reason: "tp" },
      { id: "cccc3333-0000", symbol: "GBPJPY", type: "limit", side: "buy",
        entry: 205.2, stop: 204.2, tp: 207.2, lots: 0.74, rr: 2.0, status: "pending",
        setup_id: "setup-b", execution_seq: 1, cost_r: 0.03, costs_measured: false,
        expires_at: 1790000000, fill: null },
      { id: "dddd4444-0000", symbol: "EURUSD", type: "limit", side: "sell",
        entry: 1.1, stop: 1.11, tp: 1.08, lots: 0.5, rr: 2.0, status: "expired",
        setup_id: "setup-c", execution_seq: 1, cost_r: 0.03, costs_measured: false,
        expires_at: 1780000000, close_reason: "expired unfilled", fill: null },
      { id: "eeee5555-0000", symbol: "GBPJPY", type: "stop", side: "sell",
        entry: 205.2, stop: 206.2, tp: 203.2, lots: 0.74, rr: 2.0, status: "closed",
        setup_id: "setup-d", execution_seq: 1, cost_r: 0.04, costs_measured: true,
        fill: { price: 205.25, trigger: "level", slippage: 0.05 },
        ambiguous_exit: true, exit: 206.2, gross_r: -1.0, closed_r: -1.04,
        pnl_usd: -78.0, close_reason: "sl" },
    ],
    cost_scenarios: {
      status: "ok", n_trades: 1, base_costs_measured: false,
      optimistic: { expectancy_r: 1.97, multiplier: 0.5 },
      base: { expectancy_r: 1.96, multiplier: 1.0 },
      pessimistic: { expectancy_r: 1.92, multiplier: 2.0 },
    },
    margin: {
      status: "ok", complete: true, reserved_usd: 3390.8,
      pending_reserved_usd: 3390.8, open_reserved_usd: 0.0,
      active_orders: 1, priced_orders: 1, unknown_orders: 0,
      leverage: 30, max_margin_pct: 50.0, cap_usd: 50000.0,
      measured: false, source: "assumption",
    },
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
  "/api/validation": {
    status: "ok",
    grid: { generated: "2026-01-01T00:00:00+00:00", stale: true, symbols: {
      XAUUSD: {
        dev: { exp: 0.7378, trades: 42, winrate: 28.6, maxdd: 13.47 },
        oos: { exp: null, trades: 4, winrate: null, maxdd: null },
        holdout: { exp: -0.6735, trades: 20, winrate: 5.0, maxdd: 13.47 },
        holdout_ok: false,
        override: { enabled: true, reason: "владелец разрешил 22.12" },
      },
    } },
    gates: { XAUUSD: { enabled: true, reason: "разблокировано владельцем" } },
    f9: { status: "ok", generated: "2026-01-02T00:00:00+00:00", stale: true,
      verdict: { f9: "NO-GO" }, go_count: 0, killed_count: 18, alive_count: 2,
      cells_count: 20, h70: { verdict: "rejected" },
      costs: { measured: false }, lookahead_passed: true, survivorship_passed: true },
    f9b: { status: "ok", generated: "2026-01-03T00:00:00+00:00", stale: true,
      verdict: { f9b: "NO-GO" }, go_count: 0, killed_count: 36, alive_count: 4,
      cells_count: 40, h70: { verdict: "rejected" },
      costs: { measured: false }, lookahead_passed: true, survivorship_passed: true },
    note: "Издержки — оценка (measured=false); доходность не заявляется.",
  },
  "/api/replay": {
    status: "ok",
    replay: { generated: "2026-12-21T17:26:44+00:00",
      per_symbol: { XAUUSD: { n: 376, brier_mean: 0.2247 } } },
    pnl: { split_time: "2026-11-14T00:00:00+00:00", grid: [{
      sl_atr: 0.75, tp_atr: 0.5,
      all: { expectancy_r: -0.1708 }, train: { expectancy_r: -0.174 },
      test: { n: 105, expectancy_r: -0.1646 },
    }] },
    walk_forward: [{ symbol: "XAUUSD", kind: "breakout_h1", n_windows: 4,
      windows: [{ train_n: 239, test_n: 57 }],
      oos_summary: { n_closed: 57, winrate_net: 40.5, net_exp: -0.069 } }],
    costs: { measured: false },
    multiple_testing: {},
    note: "Walk-forward/Replay — исторические прогоны.",
  },
  "/api/verdicts-brier": {
    status: "ok", count: 430, assistant_count: 415,
    summary: { "1": { n: 5, accuracy_pct: 20.0, mean_bias_return_pct: -0.551 },
      "3": { n: 5, accuracy_pct: 60.0, mean_bias_return_pct: -1.005 },
      "5": { n: 0, accuracy_pct: null, mean_bias_return_pct: null } },
    ai_summary: { "1": { n: 0, accuracy_pct: null },
      "3": { n: 0, accuracy_pct: null }, "5": { n: 0, accuracy_pct: null } },
    abstention_summary: {},
    forecast_maturity: { graded: 1872, pending_within_horizon: 2170 },
    brier: { n: 1308, mean: 0.20425, uniform_reference: 0.22222,
      skill_vs_uniform: 0.081, low_data: false },
    direction: { hit_rate_pct: 60.4, by_conviction: {
      "2": { n: 11, hit_rate_pct: 18.2, ci_low: 5.1, ci_high: 47.7 },
      "3": { n: 1082, hit_rate_pct: 60.8, ci_low: 57.9, ci_high: 63.7 } } },
    scenario: {}, zones: {}, reliability: {}, meta: {},
    recent: [{ id: "b8ded00acc0740d0b43174e525be66db", record_type: "assistant_forecast",
      created_at: "2026-12-24T20:45:12+00:00", model: "Hy4 Flash",
      symbols_count: 10, symbols: { XAUUSD: { bias: "short" } } }],
    note: "Вердикты и Brier считаются только по размеченным записям; это не вероятность прибыли.",
  },
  "/api/calibration/entry-score": {
    status: "ok",
    entry_score: {
      status: "no_data", advice_files: 0, scored_advices: 0, graded_pairs: 0,
      min_sample: 10, reason: "нет пар entry_score → исход",
      buckets: [{ bucket: "70-84", scored_advices: 0, graded_n: 0,
        winrate_pct: null, avg_r: null, low_data: true }],
    },
    live: {
      brier: { n: 1308, mean: 0.20425 }, meta: { records: 415 },
      direction: { hit_rate_pct: 60.4, by_conviction: {
        "3": { n: 1082, hit_rate_pct: 60.8, ci_low: 57.9, ci_high: 63.7 } } },
      scenario: { n: 1308 }, zones: { hit_rate_pct: 83.1 },
      reliability: { scenario: [{ bin: "10-20", n: 1079, declared_mean_pct: 10.3,
        observed_pct: 15.7, ci_low: 13.6, ci_high: 18.0 }] },
    },
    live_error: null,
    note: "entry_score пока не калибруем.",
  },
  "/api/plans": {
    status: "ok",
    counts: { forecast_plans: 1, projection_entries: 1, journal_open: 1, ui_journal_open: 0 },
    forecast: { id: "plan1", created_at: "2026-12-24T20:39:00+00:00",
      model: "Hy4 Flash", source: "Yahoo Finance" },
    plans: [{ symbol: "XAUUSD", bias: "short", ai_verdict: "wait", ai_conviction: 3,
      engine_signal: "neutral", holdout_ok: false, veto: false, addons_allowed: 2,
      conditional_plan: { dir: "short", entry: 3731.3, stop: 3757.6, tp: 3603.87,
        source: "zone", actionable: false } }],
    projection: { entries: [{ symbol: "XAUUSD", side: "long", trigger_level: 3632.7,
      sl: 3607.27, tp: 3688.21, rr: 2.18, condition: "касание 3632.7" }] },
    journal_open: [{ symbol: "GBPJPY", side: "buy", entry: 216.5, sl: 215.8,
      tp: 218.0, lot: null, status: "open" }],
    ui_journal_open: [],
    note: "Условные планы; не ордера и не сигнал.",
  },
  "/api/closed": {
    status: "ok",
    counts: { closed_trades: 1, paper: 1, ui_journal: 0, legacy_journal: 0,
      graded_signals: 1 },
    paper: { closed: [{ symbol: "GBPJPY", side: "buy", entry: 206.2, exit: 208.2,
      closed_r: 1.96, pnl_usd: 147.0, close_reason: "tp" }], stats: {} },
    ui_journal: { closed: [], stats: {} },
    legacy_journal: { closed: [], open: 1 },
    graded_signals: [{ symbol: "EURUSD", side: "short", status: "win", r: 5.761,
      ts: "2026-11-24T17:53:32+00:00" }],
    note: "Только закрытые записи; брокерской истории нет.",
  },
  "/api/export": {
    status: "ok",
    kinds: [
      { key: "journal", label: "Журнал планов", count: 0, formats: ["json", "csv"],
        json: "/api/export/journal?format=json", csv: "/api/export/journal?format=csv" },
      { key: "signals", label: "Журнал сигналов", count: 46, formats: ["json", "csv"],
        json: "/api/export/signals?format=json", csv: "/api/export/signals?format=csv" },
    ],
    note: "Экспорт локальных записей как есть.",
  },
  "/api/capital": {
    status: "ok",
    risk_guard: { max_week_dd_r: -5, corr_block: 0.7 },
    sizing: { max_risk_pct: 2.0, min_risk_pct: 0.5, kelly_fraction: 0.25 },
    costs: { source: "assumption", measured: false, date: "2026-12-17",
      note: "ДЕМО/НЕ ИЗМЕРЕНО", defaults: { spread_pct: 0.0001 },
      symbols: { XAUUSD: { spread_pct: 0.00008 } } },
    paper: { equity: 100000, cash: 100000, realized_pnl: 0, realized_r: 0,
      stats: { open: 0 } },
    alerts_frame: { equity: 10000, risk_pct: 1 },
    gates: { XAUUSD: { enabled: false, reason: "holdout failed", source: "default",
      snapshot_stale: true, snapshot_age_days: 134.4, owner_override: true } },
    open_positions: 0,
    note: "Лимиты риска; доходность не заявляется, costs measured=false.",
  },
  "/api/alerts": {
    events: [{ ts: "2026-12-24T10:05:00+00:00", kind: "go", sym: "XAUUSD",
      sent: true, text: "вход по плану" }],
    config: { live_send: true, symbols: ["XAUUSD"], pre_lead_min: 2 },
    state: { XAUUSD: { record: "abc", stage: "go", bar: 3 } },
    total: 81,
    counts: { go: { total: 23, sent: 1, not_sent: 22 } },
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
    ["entryPoints", "AUDUSD"], ["entryPoints", "WAIT"], ["entryPoints", "0.655"],
    ["entryPoints", "0.65000"], ["entryMeta", "последний тик"],
    ["orders", "закрыть"], ["orders", "отменить"], ["orders", "ожидает fill"],
    ["orders", "expired unfilled"], ["orders", "ambiguous"], ["orders", "assump"],
    ["orders", "measured"], ["orders", "setup-a#2"],
    ["events", "order_opened"], ["gateNote", "holdout failed"],
    ["costScenarios", "пессим"], ["costScenarios", "measured=false"],
    ["execStats", "fill-rate"], ["execStats", "33.3%"],
    ["marginInfo", "assumption"], ["marginInfo", "3390.80"],
    ["marginInfo", "не спецификация брокера"], ["kpis", "маржа"],
    ["sampleInfo", "Качество"], ["sampleInfo", "WAIT"],
    ["sampleNote", "measured=false"], ["sampleMeta", "12 тиков"],
    ["sampleInfo", "журнал: цел"],
    ["sampleDiagnostics", "WAIT по символам"] ]],
  ["heat.html", "/heat", [["disclaimer", "Не стакан"], ["kpis", "12353"],
    ["bins", "420"], ["hotZones", "206.2"], ["levels", "205.0"]]],
  ["validation.html", "/validation", [["grid", "XAUUSD"], ["grid", "FAILED"],
    ["gates", "владелец"], ["verdicts", "NO-GO"], ["meta", "STALE"]]],
  ["replay.html", "/replay", [["pnl", "0.75"], ["pnl", "-0.171"],
    ["wf", "breakout_h1"], ["wf", "40.5"], ["note", "measured=false"]]],
  ["verdicts.html", "/verdicts", [["kpis", "0.20425"], ["summary", "20.0"],
    ["conviction", "60.8"], ["recent", "XAUUSD"], ["meta", "записей"]]],
  ["calibration.html", "/calibration", [["entry", "no_data"],
    ["entry", "нет пар"], ["buckets", "70-84"], ["kpis", "0.20425"],
    ["reliability", "10-20"]]],
  ["plans.html", "/plans", [["forecast", "XAUUSD"], ["forecast", "3731.3"],
    ["projection", "касание"], ["journal", "GBPJPY"]]],
  ["closed.html", "/closed", [["paper", "GBPJPY"], ["paper", "1.96"],
    ["journal", "открытых"], ["signals", "EURUSD"]]],
  ["export.html", "/export", [["kinds", "Журнал сигналов"], ["kinds", "46"],
    ["kinds", "/api/export/signals?format=csv"]]],
  ["capital.html", "/capital", [["kpis", "100000"], ["rules", "max_week_dd_r"],
    ["costs", "measured=false"], ["gates", "holdout failed"], ["gates", "stale"],
    ["gates", "override"], ["gatesSummary", "owner override"]]],
  ["alerts.html", "/alerts", [["events", "XAUUSD"], ["events", "вход по плану"],
    ["counts", "22"], ["meta", "81"]]],
];

for (const [file, apiPath, expectations] of CASES) {
  await runPage(file, apiPath, expectations);
}

if (failures.length) {
  console.error(failures.join("\n"));
  process.exit(1);
}
console.log(`soon pages render: ${CASES.length} ok`);
