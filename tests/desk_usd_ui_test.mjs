// Долларовый профит/риск для лота 0.01 и 0.03 в UI:
// core-хелперы, «План сделки», brief/исход, «Журнал», «Сейчас», «Анализ», «Инструмент».
import { readFileSync } from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");
const JS = ["core.js", "ui.js", "views-now.js", "views-instrument.js",
  "views-journal.js", "views-scenarios.js"];
const fixture = (name) => JSON.parse(readFileSync(path.join(ROOT, "web", "desk", "fixtures", name), "utf8"));
const clone = (v) => JSON.parse(JSON.stringify(v));
const NOW_MS = Date.parse("2027-01-01T10:00:00Z");

const handlers = {};
const fakeDocument = {
  readyState: "complete",
  addEventListener(name, fn) { (handlers[name] = handlers[name] || []).push(fn); },
  getElementById() { return null; },
  querySelector() { return null; },
  querySelectorAll() { return []; }
};
const store = {};
const sandbox = {
  console, Date, Math, JSON, Number, String, isFinite, setTimeout, clearTimeout,
  Promise, document: fakeDocument,
  localStorage: {
    getItem(k) { return Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null; },
    setItem(k, v) { store[k] = String(v); }
  }
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
for (const f of JS) {
  vm.runInContext(readFileSync(path.join(ROOT, "web", "desk", "js", f), "utf8"), sandbox, { filename: f });
}
const LD = sandbox.LD;

const failures = [];
const chk = (ok, msg) => { if (!ok) failures.push(msg); };
const norm = (v) => String(v).replace(/\u00A0/g, " ");
const noJunk = (html, label) => chk(!/undefined|NaN|\[object Object\]/.test(html), "undefined/NaN in " + label);
const noHonesty = (html, label) => chk(!/честн/i.test(html), "word «честность» in " + label);
const textOf = (html) => norm(html).replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
const hasText = (html, needle) => textOf(html).includes(needle);

const FIXED = {
  symbol: "EURUSD", lots: [0.01, 0.03],
  risk_usd: { "0.01": 2.0, "0.03": 6.0 },
  profit_usd: { "0.01": 4.0, "0.03": 12.0 },
  profit_net_usd: { "0.01": 3.86, "0.03": 11.58 },
  realized_usd: null, realized_basis: null,
  conversion: { quote: "USD", pair: null, pair_price: null, rate: 1.0, source: "fixed", reason: "", note: null }
};
const EST = {
  symbol: "USDJPY", lots: [0.01, 0.03],
  risk_usd: { "0.01": 3.18, "0.03": 9.55 },
  profit_usd: { "0.01": 7.96, "0.03": 23.89 },
  profit_net_usd: { "0.01": 7.64, "0.03": 22.94 },
  realized_usd: { "0.01": -2.0, "0.03": -6.0 }, realized_basis: "r_net",
  conversion: { quote: "JPY", pair: "USDJPY", pair_price: 162.75, rate: 0.006144, source: "estimated", reason: "", note: "курс USDJPY 162.75 оценочный" }
};

// ======================= 1. core helpers =======================
{
  chk(LD.fmtUsd(4) === "+$4.00", "fmtUsd positive: " + LD.fmtUsd(4));
  chk(LD.fmtUsd(-2) === "−$2.00", "fmtUsd negative: " + LD.fmtUsd(-2));
  chk(LD.fmtUsd(0) === "$0.00", "fmtUsd zero: " + LD.fmtUsd(0));
  chk(LD.fmtUsdAbs(6) === "$6.00", "fmtUsdAbs: " + LD.fmtUsdAbs(6));
  chk(norm(LD.usdMapText(FIXED, "profit_usd", true)) === "+$4.00 / +$12.00", "usdMapText signed");
  chk(norm(LD.usdMapText(FIXED, "risk_usd", false)) === "$2.00 / $6.00", "usdMapText unsigned");
  chk(LD.usdMapText(FIXED, "realized_usd", true) === "—", "usdMapText missing field → —");
  chk(LD.usdConversionNote(FIXED) === "", "conversion note fixed empty");
  chk(LD.usdConversionNote(EST) === "курс USDJPY 162.75 оценочный", "conversion note estimated: " + LD.usdConversionNote(EST));
  chk(LD.usdConversionNote(null) === "", "conversion note null");
}

// ======================= 2. «План сделки» =======================
{
  const sig = fixture("signals.json").items[0];
  const basePlan = (over) => Object.assign({
    signal_id: sig.id, signal_status: "triggered", symbol: "EURUSD",
    direction: "long", rule_id: "orb_m15", rule_name: "ORB M15",
    rule_status: "active", rule_known: true,
    entry: 1.0552, stop: 1.0532, target: 1.0592, target_label: "TP1", rr: 2.0,
    risk_distance: 0.002, risk_pct_of_price: 0.1895,
    cost_r: 0.0668, costs_measured: false, costs_source: "assumption",
    cost_r_basis: "estimate_window", cost_r_days: 0.3333,
    breakeven_winrate: 0.3556, breakeven_winrate_gross: 0.3333,
    net_r_at_target: 1.9332, deposit: 1000, currency: "USD",
    risk_pct: 0.5, risk_pct_requested: 0.5, risk_pct_clamped: false,
    risk_amount: 5.0,
    position_size: {
      lots: 0.02, min_lot: 0.01, lot_step: 0.01, units: 2000, contract: 100000,
      notional_usd: 2110.4, required_margin_usd: 70.35, leverage: 30,
      margin_source: "assumption", quote_to_usd: 1.0, risk_actual_usd: 4.0,
      risk_at_min_lot_usd: 2.0, min_lot_required_deposit_usd: null,
      veto: false, reason: ""
    },
    sample: { n: 40, hit: 0.5, avg_r_net: 0.5, oos_n: 12, oos_avg_r_net: 0.5,
      forward_n_closed: 0, forward_avg_r_net: null, costs_measured: false,
      costs_source: "assumption", group: null },
    checklist: [], warnings: [], diary: null
  }, over || {});

  const html = LD.plan.bodyHtml(basePlan({ dollar_lots: FIXED }), { diary: false });
  noJunk(html, "plan fixed");
  noHonesty(html, "plan fixed");
  chk(norm(html).includes("Риск $ 0.01/0.03"), "plan: risk lots tile");
  chk(norm(html).includes("$2.00 / $6.00"), "plan: risk lots values");
  chk(norm(html).includes("Профит $ 0.01/0.03"), "plan: profit lots tile");
  chk(hasText(html, "+$4.00 / +$12.00"), "plan: profit lots values");
  chk(norm(html).includes("после издержек +$3.86 / +$11.58"), "plan: net profit lots");
  chk(html.includes("по контракту инструмента для лота 0.01 и 0.03"), "plan: contract disclaimer");

  const jpy = LD.plan.bodyHtml(basePlan({ symbol: "USDJPY", dollar_lots: EST }), { diary: false });
  noJunk(jpy, "plan estimated");
  chk(hasText(jpy, "$3.18 / $9.55") && hasText(jpy, "+$7.96 / +$23.89"), "plan: JPY values");
  chk(jpy.includes("курс USDJPY 162.75 оценочный"), "plan: estimated conversion note");
  chk(jpy.includes("не курс брокера"), "plan: broker rate caveat");

  const noDl = LD.plan.bodyHtml(basePlan({}), { diary: false });
  noJunk(noDl, "plan without dollar_lots");
  chk(norm(noDl).includes("Риск $ 0.01/0.03"), "plan: tiles render without dollar_lots");
}

// ======================= 3. briefHtml / outcomeHtml =======================
{
  const sig = clone(fixture("signals.json").items[0]);
  sig.dollar_lots = clone(FIXED);
  const openHtml = LD.ui.briefHtml(sig, { precision: 2, expandable: true, outcome: true });
  noJunk(openHtml, "brief open");
  chk(hasText(openHtml, "Профит $ 0.01 / 0.03") && hasText(openHtml, "+$4.00 / +$12.00") &&
    openHtml.includes("к цели"), "brief: target potential in $");
  chk(hasText(openHtml, "Риск $ 0.01 / 0.03") && hasText(openHtml, "$2.00 / $6.00"), "brief: risk in $");

  const closed = clone(fixture("signals.json").items.find((s) => s.status === "closed_sl"));
  closed.dollar_lots = clone(EST);
  const closedHtml = LD.ui.briefHtml(closed, { precision: 3, expandable: true, outcome: true });
  noJunk(closedHtml, "brief closed");
  chk(hasText(closedHtml, "−$2.00 / −$6.00") && closedHtml.includes("реализовано"), "brief: realized in $");
  chk(closedHtml.includes("курс USDJPY 162.75 оценочный"), "brief: estimated note");
  const outHtml = LD.ui.outcomeHtml(closed, 3);
  noJunk(outHtml, "outcome");
  chk(hasText(outHtml, "Профит $ 0.01 / 0.03") && hasText(outHtml, "−$2.00 / −$6.00"), "outcome: realized row");
}

// ======================= 4. «Журнал» =======================
{
  const items = clone(fixture("signals.json").items);
  items[0].dollar_lots = clone(FIXED);
  const closedSl = items.find((s) => s.status === "closed_sl");
  closedSl.dollar_lots = clone(EST);
  const state = { items, total: items.length, filters: LD.views.journal.defaultFilters(), expanded: {}, nowMs: NOW_MS };
  const html = LD.views.journal.render(state);
  noJunk(html, "journal");
  noHonesty(html, "journal");
  chk(html.includes("R · $ 0.01/0.03"), "journal: $ in R header");
  chk(hasText(html, "+$4.00 / +$12.00"), "journal: open target potential");
  chk(hasText(html, "−$2.00 / −$6.00"), "journal: realized net");
  chk(html.includes("реализовано (нетто, как R)") && html.includes("потенциал у цели"), "journal: $ note");
  chk(html.includes("курс USDJPY 162.75 оценочный"), "journal: estimated conversion note");
  chk(html.includes("реализовано, нетто; курс USDJPY 162.75 оценочный"), "journal: realized tooltip");
  chk(html.includes("ld-usd-sub"), "journal: usd sub-line in R cell");
  const expanded = {}; expanded[closedSl.id] = true;
  const expHtml = LD.views.journal.render(Object.assign({}, state, { expanded }));
  chk(expHtml.includes("ld-detail-row") && hasText(expHtml, "−$2.00 / −$6.00"), "journal: expanded brief shows $");
}

// ======================= 5. «Сейчас» =======================
{
  const now = clone(fixture("now.json"));
  const sig = clone(fixture("signals.json").items[0]);
  sig.dollar_lots = clone(FIXED);
  now.instruments[0].last_signal = sig;
  now.summary.today_realized_usd = { "0.01": 4.0, "0.03": 12.0 };
  const closedSig = clone(fixture("signals.json").items.find((s) => s.status === "closed_tp"));
  closedSig.dollar_lots = clone(EST);
  closedSig.dollar_lots.realized_usd = { "0.01": 3.1, "0.03": 9.3 };
  const state = { now, health: fixture("health.json"), closed: [closedSig], nowMs: NOW_MS };
  const html = LD.views.now.render(state);
  noJunk(html, "now");
  noHonesty(html, "now");
  chk(html.includes("Профит $ (0.01/0.03)"), "now: $ column header");
  chk(hasText(html, "+$4.00 / +$12.00"), "now: row target potential");
  chk(html.includes("потенциал у цели; риск $2.00 / $6.00"), "now: row tooltip");
  chk(norm(html).includes("$ 0.01/0.03: +$4.00 / +$12.00"), "now: KPI daily PnL hint in $");
  chk(hasText(html, "+$3.10 / +$9.30"), "now: rail outcomes realized $");
}

// ======================= 6. «Анализ» (#/scenarios) =======================
{
  const snap = {
    schema_version: "scenarios_v1",
    generated_at_utc: "2027-01-01T17:45:00Z",
    cache: { hit: false, age_sec: 0, ttl_sec: 120 },
    summary: { instruments: 1, with_data: 1, accumulation: 0, in_game: 1, waiting_orders: 1, signals: 0, confirmed_today: 0 },
    instruments: [{
      symbol: "USDJPY", name: "USD/JPY", precision: 3, price: 162.5, price_text: "162.500",
      regime: "range", regime_label: "боковик", atr: 0.5, atr_pctile: 50,
      rank: 1, in_game: true, session_short: "Азия", market_closed: false,
      accumulation: null, now: { kind: "limit", text: "сейчас: лимит на 162.30" },
      tfs: {
        "15m": { tf: "15m", bars: 40, regime: "range", atr_pctile: 50, now: { text: "сейчас: лимит на 162.30" },
          scenarios: [
            { scenario_id: "scn_USDJPY_15m_A", symbol: "USDJPY", tf: "15m", kind: "A",
              variant: "continuation_up", title: "A · вверх", direction: "long",
              condition: "закрытие выше 162.4", limit_entry: 162.30, sl: 162.0, tp: 163.05,
              rr: 2.5, state: "at_limit", now_text: "сейчас: лимит на 162.300",
              probability: { p: 0.5, n: 20, ci_low: 0.3, ci_high: 0.7 }, expired_now: false,
              dollar_lots: clone(EST) },
            { scenario_id: "scn_USDJPY_15m_C", symbol: "USDJPY", tf: "15m", kind: "C",
              variant: "no_expansion", title: "C · без расширения", direction: "none",
              condition: "внутри диапазона", limit_entry: null, sl: null, tp: null, rr: null,
              state: "watch", now_text: "диапазон", probability: { p: 0.4, n: 20 }, expired_now: false }
          ] },
        "1h": { tf: "1h", bars: 0, regime: "no_data", scenarios: [], now: { text: "нет данных" } },
        "4h": { tf: "4h", bars: 0, regime: "no_data", scenarios: [], now: { text: "нет данных" } },
        "1d": { tf: "1d", bars: 0, regime: "no_data", scenarios: [], now: { text: "нет данных" } }
      },
      signals: [],
      scenarios: [
        { scenario_id: "scn_USDJPY_15m_A", symbol: "USDJPY", tf: "15m", kind: "A",
          variant: "continuation_up", title: "A · вверх", direction: "long",
          condition: "закрытие выше 162.4", limit_entry: 162.30, sl: 162.0, tp: 163.05,
          rr: 2.5, state: "at_limit", now_text: "сейчас: лимит на 162.300",
          probability: { p: 0.5, n: 20, ci_low: 0.3, ci_high: 0.7 }, expired_now: false,
          dollar_lots: clone(EST) },
        { scenario_id: "scn_USDJPY_15m_C", symbol: "USDJPY", tf: "15m", kind: "C",
          variant: "no_expansion", title: "C · без расширения", direction: "none",
          condition: "внутри диапазона", limit_entry: null, sl: null, tp: null, rr: null,
          state: "watch", now_text: "диапазон", probability: { p: 0.4, n: 20 }, expired_now: false }
      ],
      rank_score: 1
    }],
    history_today: [{
      scenario_id: "scn_USDJPY_15m_A_prev", symbol: "USDJPY", tf: "15m", kind: "A",
      title: "A · вверх", status: "tp", limit_text: "162.300", sl_text: "162.000",
      tp_text: "163.050", p: 0.5, n: 20, ci_low: 0.3, ci_high: 0.7, r: 2.5,
      outcome: { reason: "tp", r: 2.5, exit_price: 163.05 },
      created_at_utc: "2027-01-01T07:00:00Z", confirmed_at_utc: "2027-01-01T07:20:00Z",
      dollar_lots: Object.assign(clone(EST), { realized_usd: { "0.01": 7.96, "0.03": 23.89 } })
    }],
    calibration: { n_scenarios: 1, n_confirmed: 0, tp: 1, sl: 0, expired: 0, cancelled: 0,
      total_r: 2.5, predicted_vs_actual: { n: 1, brier: null, label: "мало данных", buckets: [] } }
  };
  const html = LD.views.scenarios.render({ loading: false, data: snap, nowMs: NOW_MS });
  noJunk(html, "scenarios");
  noHonesty(html, "scenarios");
  chk(norm(html).includes("0.01 / 0.03 лот"), "scenarios: lot label");
  chk(hasText(html, "риск $3.18 / $9.55") && hasText(html, "цель +$7.96 / +$23.89"), "scenarios: risk → profit in $");
  chk(html.includes("суммы для лота 0.01 / 0.03; курс USDJPY 162.75 оценочный"), "scenarios: scenario tooltip note");
  chk(html.includes("суммы в $ — по контракту для лота 0.01 / 0.03; курс USDJPY 162.75 оценочный (не курс брокера)"), "scenarios: card estimated note");
  chk(html.includes("$ рядом с TP/SL") && html.includes("курс конвертации оценочный"), "scenarios: header hint");
  chk(html.includes("объёмы, лоты и плечо не используются в расчёте сценариев"), "scenarios: price-only caveat kept");
  chk(html.includes("Профит $ (0.01/0.03)") && hasText(html, "+$7.96 / +$23.89"), "scenarios: history realized $");
  chk(!/position_size|leverage/i.test(html), "scenarios: no sizing field names in HTML");
  // без dollar_lots строка $ не появляется
  const noDl = clone(snap);
  delete noDl.instruments[0].scenarios[0].dollar_lots;
  noDl.instruments[0].tfs["15m"].scenarios[0].dollar_lots = undefined;
  const noDlHtml = LD.views.scenarios.render({ loading: false, data: noDl, nowMs: NOW_MS });
  noJunk(noDlHtml, "scenarios no dollar_lots");
  chk(!norm(noDlHtml).includes("0.01 / 0.03 лот"), "scenarios: no $ line without dollar_lots");
}

// ======================= 7. «Инструмент» =======================
{
  const data = clone(fixture("instrument_BTCUSD.json"));
  if (Array.isArray(data.signals) && data.signals.length) {
    data.signals[0].dollar_lots = clone(FIXED);
    const html = LD.views.instrument.render({ symbol: "BTCUSD", data, nowMs: NOW_MS });
    noJunk(html, "instrument");
    noHonesty(html, "instrument");
    chk(html.includes("Профит $ (0.01/0.03)"), "instrument: $ column header");
    chk(hasText(html, "+$4.00 / +$12.00"), "instrument: $ cell");
  } else {
    chk(false, "instrument fixture has no signals");
  }
}

if (failures.length) {
  console.error("FAILURES (" + failures.length + "):");
  failures.forEach((f) => console.error(" - " + f));
  process.exit(1);
}
console.log("desk_usd_ui_test OK");
