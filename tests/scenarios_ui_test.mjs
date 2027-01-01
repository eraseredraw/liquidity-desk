// UI checks for «Анализ рынка» (#/scenarios): pure render helpers, cards with
// limit/SL/TP/R:R + probability, wait recommendations, empty/loading/error/scan
// states, static wiring and app routing + POST /scan with a DOM stub.
import { readFileSync } from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");
const JS = [
  path.join(ROOT, "web", "desk", "js", "core.js"),
  path.join(ROOT, "web", "desk", "js", "ui.js"),
  path.join(ROOT, "web", "desk", "js", "views-scenarios.js")
];
const sandbox = { console, Date, Math, JSON, Number, String, isFinite, setTimeout, clearTimeout };
sandbox.window = sandbox;
vm.createContext(sandbox);
for (const file of JS) {
  vm.runInContext(readFileSync(file, "utf8"), sandbox, { filename: path.basename(file) });
}
const LD = sandbox.LD;
const S = LD.views.scenarios;
const clone = (v) => JSON.parse(JSON.stringify(v));
const failures = [];
const chk = (ok, msg) => { if (!ok) failures.push(msg); };
const noJunk = (html, label) => chk(!/undefined|NaN|\[object Object\]/.test(html), "undefined/NaN in " + label);
const noHonesty = (html, label) => chk(!/честн/i.test(html), "word «честность» in " + label);
const count = (html, needle) => (html.match(new RegExp(needle, "g")) || []).length;
const NOW_MS = Date.parse("2027-01-01T17:45:00Z");

function probA() {
  return { key: "A_up", setup: "london", tf: "15m", regime: "accumulation",
    source: "historical_analogues", p: 0.46, n: 38, ci_low: 0.31, ci_high: 0.62,
    label: null, tp_given_confirm: { p: 0.31, n: 16, ci_low: 0.15, ci_high: 0.5, label: null } };
}
function scA(over) {
  return Object.assign({
    scenario_id: "scn_EURUSD_15m_A_cont", symbol: "EURUSD", tf: "15m",
    session: "london", session_label: "Лондон · утро", kind: "A",
    variant: "continuation_up", title: "A · продолжение пробоя вверх",
    direction: "long", condition: "закрытие 15m выше 1.09588",
    trigger_level: 1.09588, limit_entry: 1.0955, sl: 1.0942, tp: 1.0987,
    rr: 2.5, state: "near", now_text: "близко: лимит 1.09550 (0.4 ATR)",
    probability: probA(), mapped_rule: "orb_m15", rule_status: "active",
    expired_now: false
  }, over || {});
}
function scB(over) {
  return Object.assign({
    scenario_id: "scn_EURUSD_15m_B_false", symbol: "EURUSD", tf: "15m",
    session: "london", kind: "B", variant: "false_break_up",
    title: "B · ложный пробой вверх и возврат", direction: "short",
    condition: "прокол выше 1.09550 и возврат закрытием ниже",
    trigger_level: 1.0955, limit_entry: 1.0955, sl: 1.09655, tp: 1.093,
    rr: 2.0, state: "waiting", now_text: "ждать 1.09550 (0.4 ATR) / пробой 1.09550 (0.4 ATR)",
    probability: { p: null, n: 4, ci_low: null, ci_high: null, label: "мало данных" },
    mapped_rule: "session_extreme_raid", rule_status: "probation", expired_now: false
  }, over || {});
}
function scC(over) {
  return Object.assign({
    scenario_id: "scn_EURUSD_15m_C_hold", symbol: "EURUSD", tf: "15m",
    session: "london", kind: "C", variant: "no_expansion",
    title: "C · без расширения", direction: "none",
    condition: "цена остаётся внутри 1.09300–1.09550 до 12:00 UTC",
    trigger_level: 1.09588, limit_entry: null, sl: null, tp: null, rr: null,
    state: "watch", now_text: "диапазон 1.09300–1.09550",
    probability: { p: 0.35, n: 38, ci_low: 0.22, ci_high: 0.5, label: null },
    mapped_rule: null, rule_status: null, expired_now: false
  }, over || {});
}
function makeInstrument() {
  return {
    symbol: "EURUSD", name: "EUR/USD", precision: 5, price: 1.0945,
    price_text: "1.09450", price_time_utc: "2027-01-01T17:30:00Z",
    stale: false, market_closed: false, asset_class: "forex",
    session_label: "Лондон", session_short: "Лондон",
    regime: "accumulation", regime_label: "накопление",
    atr: 0.0018, atr_pctile: 22, rank: 1, in_game: true,
    accumulation: {
      basis: "night", detected: true, window_start_utc: "2026-12-31T20:00:00Z",
      window_end_utc: "2027-01-01T07:00:00Z", range_low: 1.093, range_high: 1.0955,
      range_low_text: "1.09300", range_high_text: "1.09550", width_atr: 1.4,
      width_pct: 0.23, atr_pctile: 22, bars: 44, bars_inside_after: 9,
      bars_after: 10, inside_frac: 0.9, detected_flag: true
    },
    day_range: null,
    now: { kind: "limit", text: "сейчас: лимит на 1.09550 (0.4 ATR) · пробой 1.09588 (0.7 ATR)", level: 1.0955, distance_atr: 0.4 },
    wait: {
      buy_level: 1.0955, buy_level_text: "1.09550", sell_level: 1.093,
      sell_level_text: "1.09300", buy_distance_atr: 0.4, buy_distance_pct: 0.06,
      sell_distance_atr: 1.2, sell_distance_pct: 0.14,
      rescan_condition: "пересчитать при касании 1.09550 (покупка) или 1.09300 (продажа) либо закрытии 15m выше 1.09588 / ниже 1.09262",
      text: "ждать: покупка от 1.09550 (0.4 ATR / 0.06%) / продажа от 1.09300 (1.2 ATR / 0.14%); пересчитать при касании 1.09550 или 1.09300"
    },
    recommendation: "сейчас: лимит на 1.09550 (0.4 ATR) · пробой 1.09588 (0.7 ATR)",
    signals: [{
      signal_id: "f1", symbol: "EURUSD", rule_id: "orb_m15", direction: "long",
      scenario_id: "scn_EURUSD_15m_A_cont", scenario_kind: "A",
      scenario_title: "A · продолжение пробоя вверх", tf: "15m", confirms: true,
      regime: "accumulation", probability: probA(), limit: 1.0955,
      limit_text: "1.09550", sl: 1.0942, sl_text: "1.09420", tp: 1.0987,
      tp_text: "1.09870", rr: 2.5, now_text: "близко: лимит 1.09550 (0.4 ATR)",
      context_text: "сценарий A (A · продолжение пробоя вверх) · близко: лимит 1.09550 (0.4 ATR) · лимит 1.09550 · SL 1.09420 · TP 1.09870 · R:R 2.5"
    }],
    tfs: {
      "15m": { tf: "15m", bars: 44, regime: "accumulation", atr_pctile: 22,
        now: { text: "близко: лимит 1.09550 (0.4 ATR)" },
        scenarios: [scA(), scB(), scC()] },
      "1h": { tf: "1h", bars: 120, regime: "accumulation", atr_pctile: 30,
        now: { text: "ждать 1.09550 (1.1 ATR)" },
        scenarios: [scA({ scenario_id: "scn_EURUSD_1h_A", tf: "1h",
          probability: { p: 0.41, n: 52, ci_low: 0.29, ci_high: 0.54, label: null } })] },
      "4h": { tf: "4h", bars: 200, regime: "range", atr_pctile: 55,
        now: { text: "ждать 1.09620 (2.1 ATR)" },
        scenarios: [scA({ scenario_id: "scn_EURUSD_4h_A", tf: "4h", state: "waiting",
          limit_entry: 1.0962, sl: 1.091, tp: 1.108, rr: 2.5,
          probability: { p: null, n: 3, ci_low: null, ci_high: null, label: "мало данных" } })] },
      "1d": { tf: "1d", bars: 60, regime: "range", atr_pctile: 60,
        now: { text: "ждать 1.10200 (3.0 ATR)" },
        scenarios: [scC({ scenario_id: "scn_EURUSD_1d_C", tf: "1d" })] }
    },
    scenarios: [scA(), scB(), scC()],
    rank_score: 1
  };
}
function makeClosedInstrument() {
  return {
    symbol: "BTCUSD", name: "Bitcoin", precision: 2, price: 49211.69,
    price_text: "49211.69", price_time_utc: "2027-01-01T17:30:00Z",
    stale: false, market_closed: true, asset_class: "crypto",
    session_label: "Крипта 24/7", session_short: "24/7",
    regime: "range", regime_label: "боковик", atr: 98.86, atr_pctile: 1.5,
    rank: 2, in_game: false,
    accumulation: {
      basis: "night", detected: false, range_low_text: "49038.28",
      range_high_text: "49643.71", width_atr: 6.12, width_pct: 1.23,
      atr_pctile: 1.5, bars: 44, bars_inside_after: 0, bars_after: 0
    },
    now: { kind: "wait", text: "ждать: покупка от 49643.71 (3.0 ATR / 0.88%) / продажа от 49038.28 (1.2 ATR / 0.35%)" },
    wait: {
      buy_level_text: "49643.71", sell_level_text: "49038.28",
      buy_distance_atr: 3.0, buy_distance_pct: 0.88,
      sell_distance_atr: 1.2, sell_distance_pct: 0.35,
      rescan_condition: "пересчитать при касании 49643.71 (покупка) или 49038.28 (продажа)"
    },
    recommendation: "рынок закрыт — сценарии справочно; пересчитать после открытия",
    signals: [],
    tfs: {
      "15m": { tf: "15m", bars: 44, regime: "range", atr_pctile: 1.5,
        now: { text: "ждать 49595.42 (2.6 ATR) / пробой 49631.97 (2.9 ATR)" },
        scenarios: [scA({ symbol: "BTCUSD", tf: "15m", scenario_id: "scn_BTC_15m_A",
          limit_entry: 49595.42, sl: 49039.12, tp: 50986.18,
          state: "waiting", now_text: "ждать 49595.42 (2.6 ATR) / пробой 49631.97 (2.9 ATR)",
          probability: { p: 0.29, n: 56, ci_low: 0.18, ci_high: 0.41, label: null } })] },
      "1h": { tf: "1h", bars: 0, regime: "no_data", scenarios: [], now: { text: "нет данных" } },
      "4h": { tf: "4h", bars: 120, regime: "range", scenarios: [], now: { text: "нет данных" } },
      "1d": { tf: "1d", bars: 30, regime: "range", scenarios: [], now: { text: "нет данных" } }
    },
    scenarios: [scA({ symbol: "BTCUSD", scenario_id: "scn_BTC_15m_A", state: "waiting" })],
    rank_score: 50
  };
}
function makeSnapshot() {
  return {
    schema_version: "scenarios_v1",
    generated_at_utc: "2027-01-01T17:45:00Z",
    cache: { hit: false, age_sec: 0, ttl_sec: 120 },
    summary: { instruments: 2, with_data: 2, accumulation: 1, in_game: 1, waiting_orders: 4, signals: 1, confirmed_today: 1 },
    instruments: [makeInstrument(), makeClosedInstrument()],
    signals: [makeInstrument().signals[0]],
    history_today: [{
      scenario_id: "scn_EURUSD_15m_A_prev", symbol: "EURUSD", tf: "15m",
      kind: "A", title: "A · продолжение пробоя вверх", status: "tp",
      limit_text: "1.09550", sl_text: "1.09420", tp_text: "1.09870",
      p: 0.46, n: 38, ci_low: 0.31, ci_high: 0.62, r: 2.5,
      outcome: { reason: "tp", r: 2.5, exit_price: 1.0987 },
      created_at_utc: "2027-01-01T07:00:00Z", confirmed_at_utc: "2027-01-01T07:20:00Z"
    }],
    calibration: {
      n_scenarios: 6, n_confirmed: 2, tp: 1, sl: 1, expired: 0, cancelled: 0,
      total_r: 1.5,
      predicted_vs_actual: { n: 3, brier: null, label: "мало данных", buckets: [] }
    }
  };
}
const baseState = (over) => Object.assign({
  loading: false, error: null, scanning: false, scanError: null,
  data: makeSnapshot(), nowMs: NOW_MS
}, over || {});

// ---------- helpers ----------
chk(S.probText({ p: 0.46, n: 38, ci_low: 0.31, ci_high: 0.62 }) === "46% (n=38, ДИ 31–62%)", "probText with CI");
chk(S.probText({ p: null, n: 4, label: "мало данных" }) === "мало данных (n=4)", "probText low n");
chk(S.probText(null) === "мало данных", "probText null");
chk(S.regimeMeta("accumulation").label === "накопление" && S.regimeMeta("breakout_up").tone === "good", "regimeMeta");
chk(S.stateMeta("at_limit").label === "сейчас: лимит" && S.stateMeta("near").label === "близко", "stateMeta");
chk(S.fmtPrice("EURUSD", 1.0955) === "1.09550", "fmtPrice precision");
chk(S.fmtPrice("EURUSD", null) === "—", "fmtPrice null");

// ---------- full render ----------
{
  const html = S.render(baseState());
  noJunk(html, "full");
  noHonesty(html, "full");
  chk(html.includes('<h1 class="ld-h1">Анализ рынка</h1>'), "title");
  chk(html.includes('data-action="scenarios-scan"') && html.includes("Пересчитать анализ"), "scan button");
  chk(html.includes("расчёт 01.01 20:45 MSK"), "generated time in MSK");
  chk(html.includes("ld-kpi-strip") && html.includes("Накопление") && html.includes("Отложенные ордера") && html.includes("В игре"), "summary KPI");
  chk(html.includes('data-symbol="EURUSD"') && html.includes('data-symbol="BTCUSD"'), "instrument cards");
  chk(html.includes("Накопление 20:00–07:00 UTC") && html.includes("1.09300–1.09550") && html.includes("1.40 ATR") && html.includes("0.23%") && html.includes("ATR-перцентиль 22") && html.includes("внутри 9/10 баров"), "accumulation metrics");
  chk(html.includes("A · продолжение пробоя вверх") && html.includes("B · ложный пробой вверх и возврат") && html.includes("C · без расширения"), "scenario titles A/B/C");
  chk(html.includes("лимит") && html.includes("1.09550") && html.includes("SL") && html.includes("1.09420") && html.includes("TP") && html.includes("1.09870") && html.includes("R:R") && html.includes("2.50"), "limit/SL/TP/R:R");
  chk(html.includes("46% (n=38, ДИ 31–62%)"), "probability with n and CI");
  chk(html.includes("мало данных (n=4)") && html.includes("мало данных (n=3)"), "low n shows «мало данных»");
  chk(html.includes("до TP 31% (n=16, ДИ 15–50%)"), "tp probability");
  chk(html.includes("orb_m15 · active") && html.includes("session_extreme_raid · probation"), "rule badges");
  chk(html.includes("сейчас: лимит на 1.09550") && html.includes("сейчас: лимит"), "now action line");
  chk(html.includes("ждать") && html.includes("покупка от") && html.includes("1.09300") && html.includes("пересчитать при касании 1.09550"), "wait recommendation line");
  chk(html.includes("рынок закрыт"), "closed market badge");
  chk(html.includes("Сигналы и сценарий") && html.includes("orb_m15") && html.includes("подтверждает") && html.includes("сценарий A"), "signal scenario context");
  chk(html.includes('data-tf="15m"') && html.includes('data-tf="1h"') && html.includes('data-tf="4h"') && html.includes('data-tf="1d"'), "four timeframes");
  chk(html.includes("Зафиксировано сегодня") && html.includes("цель") && html.includes("+2.50R"), "history today fixed outcomes");
  chk(html.includes("Журнал сценариев и калибровка") && html.includes("сценариев 6") && html.includes("подтверждено 2") && html.includes("Brier: мало данных (n=3)"), "calibration block");
  chk(html.includes("Сейчас в игре: EURUSD"), "in-game focus note");
  chk(html.includes("Только цена") && html.includes("объёмы, лоты и плечо не используются"), "price-only note");
  chk(!/position_size|lots|leverage/i.test(html), "no sizing in view");
  chk(html.includes(".scn-card{") && html.includes(".scn-sc"), "inline scoped styles");
}

// ---------- no in-game / wait focus ----------
{
  const snap = makeSnapshot();
  snap.instruments.forEach((i) => { i.in_game = false; i.now = { kind: "wait", text: "ждать: покупка от 1.09550 / продажа от 1.09300" }; });
  snap.summary.in_game = 0;
  const html = S.render(baseState({ data: snap }));
  noJunk(html, "no in-game");
  chk(html.includes("Сейчас ни один инструмент не у триггера") && html.includes("уровни «ждать»"), "out-of-game hint");
  chk(html.includes("ждать: покупка от 1.09550 / продажа от 1.09300"), "wait text rendered");
}

// ---------- empty / loading / error / scanning ----------
{
  const loading = S.render({ loading: true, data: null });
  noJunk(loading, "loading");
  chk(loading.includes("Анализ рынка") && loading.includes("ld-skeleton"), "loading skeleton");
  const empty = S.render({ loading: false, error: null, data: null });
  noJunk(empty, "empty");
  noHonesty(empty, "empty");
  chk(empty.includes("Снимок анализа ещё не рассчитан") && empty.includes('data-action="scenarios-scan"') && empty.includes("Пересчитать анализ"), "empty state with CTA");
  const err = S.render({ loading: false, error: { message: "таймаут 30 с" }, data: null });
  noJunk(err, "error");
  chk(err.includes("Не удалось получить анализ рынка") && err.includes("таймаут 30 с") && err.includes('data-action="scenarios-retry"'), "error block with retry");
  const partial = S.render(baseState({ error: { message: "сеть недоступна" } }));
  noJunk(partial, "partial error with data");
  chk(partial.includes("ld-kpi-strip") && partial.includes('data-symbol="EURUSD"'), "cached data still rendered");
  const scanning = S.render(baseState({ scanning: true }));
  noJunk(scanning, "scanning");
  chk(scanning.includes("Пересчитываю…") && scanning.includes("disabled") && scanning.includes("Пересчитываю анализ по 10 инструментам"), "scanning state");
  const scanErr = S.render(baseState({ scanError: { message: "HTTP 500" } }));
  noJunk(scanErr, "scan error");
  chk(scanErr.includes("Ошибка пересчёта: HTTP 500") && scanErr.includes("Повторить"), "scan error banner");
  const emptyInst = S.render(baseState({ data: { generated_at_utc: "2027-01-01T17:45:00Z", instruments: [], summary: {} } }));
  noJunk(emptyInst, "empty instruments");
  chk(emptyInst.includes("В снимке пока нет инструментов"), "empty instruments state");
}

// ---------- static wiring: index.html + app.js ----------
{
  const indexHtml = readFileSync(path.join(ROOT, "web", "desk", "index.html"), "utf8");
  chk(indexHtml.includes('href="#/scenarios"') && indexHtml.includes("Анализ"), "index.html: scenarios nav link");
  chk(indexHtml.includes('data-nav-extra="scenarios"'), "index.html: extra nav attr");
  chk(indexHtml.includes('/js/views-scenarios.js'), "index.html: loads views-scenarios.js");
  chk(!/честн/i.test(indexHtml), "index.html: no forbidden word");
  const appJs = readFileSync(path.join(ROOT, "web", "desk", "js", "app.js"), "utf8");
  chk(appJs.includes("/^\\/+scenarios\\/?$/") && appJs.includes("loadScenarios") && appJs.includes("scanScenarios"), "app.js: scenarios route/loaders");
  chk(appJs.includes('"/scenarios/scan"') && appJs.includes('data-action="scenarios-scan"') === false, "app.js: scan POST wired");
  chk(appJs.includes('case "scenarios-scan"') && appJs.includes('case "scenarios-retry"'), "app.js: scenarios actions");
  const viewJs = readFileSync(path.join(ROOT, "web", "desk", "js", "views-scenarios.js"), "utf8");
  chk(!/честн/i.test(viewJs), "views-scenarios.js: no forbidden word");
  const css = readFileSync(path.join(ROOT, "web", "desk", "app.css"), "utf8");
  chk(!css.includes(".scn-card"), "app.css: untouched by scenarios styles");
}

// ---------- app routing + scan with DOM stub ----------
{
  function makeEl(id) {
    return {
      id, innerHTML: "", textContent: "", className: "", value: "",
      style: {}, dataset: {}, attrs: {}, children: [], parentNode: null,
      classList: { _s: new Set(), add(c) { this._s.add(c); }, remove(c) { this._s.delete(c); }, toggle() {} },
      setAttribute(k, v) { this.attrs[k] = String(v); },
      getAttribute(k) { return this.attrs[k] != null ? this.attrs[k] : null; },
      hasAttribute(k) { return this.attrs[k] != null; },
      removeAttribute(k) { delete this.attrs[k]; },
      addEventListener() {}, appendChild(c) { this.children.push(c); c.parentNode = this; },
      removeChild(c) { this.children = this.children.filter((x) => x !== c); c.parentNode = null; },
      focus() {}, blur() {}, click() {}, closest() { return null; }, matches() { return false; },
      querySelectorAll() { return []; }, querySelector() { return null; }
    };
  }
  const elements = new Map();
  const handlers = {};
  const document = {
    readyState: "loading", activeElement: null,
    documentElement: makeEl("html"), body: makeEl("body"), title: "",
    getElementById(id) { if (!elements.has(id)) elements.set(id, makeEl(id)); return elements.get(id); },
    querySelector() { return null; }, querySelectorAll() { return []; },
    createElement(tag) { return makeEl(tag); },
    addEventListener(name, fn) { (handlers[name] = handlers[name] || []).push(fn); },
    dispatch(name, ev) { (handlers[name] || []).forEach((fn) => fn(ev)); }
  };
  const calls = [];
  let scanMode = "ok";
  const snapshot = makeSnapshot();
  const scanSnapshot = makeSnapshot();
  scanSnapshot.generated_at_utc = "2027-01-01T17:46:00Z";
  scanSnapshot.instruments[0].now = { kind: "triggered", text: "сейчас: пробой 1.09588 · лимит 1.09550" };
  scanSnapshot.scan = { ran_at_utc: "2027-01-01T17:46:00Z", duration_ms: 120 };
  const fetchMock = async (url, opts) => {
    const method = (opts && opts.method) || "GET";
    calls.push({ url: String(url), method });
    if (method === "POST" && String(url) === "/api/desk/scenarios/scan") {
      if (scanMode === "fail") {
        return { ok: false, status: 500, json: async () => ({ error: { code: "internal", message: "сбой сканирования" } }) };
      }
      return { ok: true, status: 200, json: async () => scanSnapshot };
    }
    if (String(url) === "/api/desk/scenarios") {
      return { ok: true, status: 200, json: async () => snapshot };
    }
    return { ok: false, status: 404, json: async () => ({ error: { code: "not_found", message: "not found" } }) };
  };
  const sb = {
    console, Date, Math, JSON, Number, String, isFinite, setTimeout, clearTimeout,
    AbortController: undefined, Promise,
    document, fetch: fetchMock, confirm: () => true,
    localStorage: { getItem: () => null, setItem: () => {} },
    location: { hash: "#/scenarios" },
    addEventListener() {}, removeEventListener() {}
  };
  sb.window = sb;
  sb.globalThis = sb;
  vm.createContext(sb);
  for (const f of JS.concat([path.join(ROOT, "web", "desk", "js", "app.js")])) {
    vm.runInContext(readFileSync(f, "utf8"), sb, { filename: path.basename(f) });
  }
  const app = sb.LD.app;
  const view = () => document.getElementById("view").innerHTML;
  app.init();
  await new Promise((r) => setTimeout(r, 20));
  chk(calls.some((c) => c.url === "/api/desk/scenarios" && c.method === "GET"), "app: GET /api/desk/scenarios on route");
  chk(app.state.route.name === "scenarios", "app: route parsed as scenarios");
  chk(view().includes("Анализ рынка") && view().includes('data-symbol="EURUSD"') && view().includes("1.09550"), "app: scenarios view rendered");
  noJunk(view(), "app view");
  noHonesty(view(), "app view");
  // кнопка «Пересчитать анализ» → POST /scan → новый снимок
  app.handleAction("scenarios-scan", { getAttribute: () => null });
  await new Promise((r) => setTimeout(r, 20));
  chk(calls.some((c) => c.url === "/api/desk/scenarios/scan" && c.method === "POST"), "app: POST /api/desk/scenarios/scan on button");
  chk(view().includes("сейчас: пробой 1.09588") && view().includes("расчёт 01.01 20:46 MSK"), "app: scan result re-rendered");
  noJunk(view(), "app view after scan");
  // ошибка скана показывается баннером, старые данные остаются
  scanMode = "fail";
  app.handleAction("scenarios-scan", { getAttribute: () => null });
  await new Promise((r) => setTimeout(r, 20));
  chk(view().includes("Ошибка пересчёта: сбой сканирования") && view().includes('data-symbol="EURUSD"'), "app: scan error banner keeps data");
  noJunk(view(), "app scan error view");
  // повтор после ошибки (retry)
  calls.length = 0;
  app.handleAction("scenarios-retry", { getAttribute: () => null });
  await new Promise((r) => setTimeout(r, 20));
  chk(calls.some((c) => c.url === "/api/desk/scenarios" && c.method === "GET"), "app: retry reloads snapshot");
}

if (failures.length) {
  console.error("FAILURES (" + failures.length + "):");
  for (const f of failures) console.error(" - " + f);
  process.exit(1);
}
console.log("scenarios_ui_test: OK");
