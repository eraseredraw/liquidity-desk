// tests/render_test.mjs — исполняет РЕАЛЬНЫЙ инлайн-JS дашборда в Node с
// минимальным DOM-стабом и фикстурами вместо сети.
//
// Зачем: Chromium в proot роняет renderer (GPU process exited unexpectedly:
// exit_code=5), npm не качает jsdom, поэтому «посмотреть глазами» невозможно.
// Но главная угроза не CSS, а runtime-ошибки и текст вроде «undefined»/«NaN»
// в разметке — их исполнением проверяется полностью и без браузера.
//
// Первый прогон этого теста поймал реальный баг автора: signed() возвращал
// строку при отсутствии числа и объект при наличии, из-за чего в карточках
// текло «OOS 6м undefined». Тест существует, чтобы такое не возвращалось.
//
// Запуск:  node tests/render_test.mjs          (фикстуры, офлайн)
//          node tests/render_test.mjs --live   (против http://127.0.0.1:8000)
import { readFileSync } from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");
const LIVE = process.argv.includes("--live");
const BASE = "http://127.0.0.1:8000";

// ── фикстуры ────────────────────────────────────────────────────────────────
// Схема повторяет webui.py:/api/overview, thesis.py:collect, verdict.py,
// signals_log.stats. Цель — покрыть состояния, которые БЫВАЮТ в жизни:
// живой символ, упавший символ, вердикт недоступен, журнал пуст.
const OV = {
  generated: Math.floor(Date.now() / 1000),
  symbols: ["XAUUSD", "GBPUSD", "EURUSD", "GBPJPY", "DAX", "BTCUSD"],
  params: {
    XAUUSD: { zone: 1.015, sl_buf: 0.993, tp_buf: 1.008, hold: 5, k: 2, filter: "d1" },
    GBPJPY: { zone: 1.005, sl_buf: 0.995, tp_buf: 1.008, hold: 20, k: 1, filter: "w1" },
  },
  advice: {
    XAUUSD: { engine_enabled: true, watched: true, advice: { signal: "neutral", entry_score: 42 }, advice_at: String(Math.floor(Date.now() / 1000) - 7200), advice_file: "advice_XAUUSD_20261124.md" },
    GBPJPY: { engine_enabled: true, watched: false, advice: null },
  },
  validation: {
    XAUUSD: { dev: { exp: 0.7378, trades: 42, winrate: 28.6 }, oos: { exp: null, trades: 4 },
              holdout: { exp: -0.6735, trades: 20, winrate: 5.0 }, holdout_ok: false,
              generated: "2026-08-18T15:21:07+00:00", generated_s: Math.floor(Date.parse("2026-08-18T15:21:07Z") / 1000) },
    GBPJPY: { dev: { exp: 1.0727, trades: 45, winrate: 64.4 }, oos: { exp: null, trades: 8 },
              holdout: { exp: 1.6321, trades: 21, winrate: 90.5 }, holdout_ok: true,
              generated: "2026-08-18T15:21:07+00:00", generated_s: Math.floor(Date.parse("2026-08-18T15:21:07Z") / 1000) },
    DAX: { dev: { exp: 1.3796, trades: 17 }, oos: { exp: -0.1095, trades: 11, winrate: 36.4 },
           holdout: { exp: null, trades: 4 }, holdout_ok: false, generated: "2026-08-18T15:21:07+00:00" },
    BTCUSD: { dev: {}, oos: {}, holdout: {}, holdout_ok: null },
  },
  sentiment: {
    XAUUSD: { pair: "XAUUSD", buy_pct: 71.4, sell_pct: 28.6, spread: 41.2, bias: "neutral", reason: "без крайности (71.4% buy)", formed_text: "2026-11-24 16:20" },
    GBPJPY: { pair: "GBPJPY", buy_pct: 82.1, sell_pct: 17.9, spread: 64.1, bias: "sell", reason: "розница в лонгах (82.1% buy) — контрарианский sell" },
  },
  limits: { provider_rate: "TwelveData 8 запр/мин, 800/день" },
  sentinel: {},
};

const TH = {
  generated: new Date().toISOString(), generated_ms: Date.now(), took_ms: 41000,
  source: "Kraken (Yahoo Finance недоступен по сети; золото — токенизированное " +
          "замещение XAUT, GBP/JPY и DAX без источника)",
  cache_ttl: 900,
  // точность источника по каждому инструменту: 'exact' — тот же инструмент,
  // 'proxy' — замещение, 'none' — источника нет. Это то, что человек обязан
  // увидеть ДО входа, поэтому оно и в шапке, и в карточке.
  fidelity: { XAUUSD: "proxy", GBPUSD: "exact", EURUSD: "exact",
              GBPJPY: "none", DAX: "none", BTCUSD: "exact" },
  yahoo_probe: { alive: false, error: "ConnectionError", probed_s: 12 },
  symbols: {
    XAUUSD: {
      symbol: "XAUUSD", ok: true, yahoo: "GC=F",
      direction: { direction: "short", conviction: 3, agree_tf: 4,
        trends: { trend_w1: "bearish", trend_d1: "bearish", trend_h4: "bearish", trend_h1: "bearish" },
        reasons: ["D1 и H4 оба медвежьи — структура вниз", "W1 подтверждает вниз", "H1 уже развернулся вниз"],
        risks: [] },
      levels: { price: 3571.9, engine_signal: "neutral", entry: null, sl: null, tp: null,
        zone_below: 3502.9, zone_above: 3585.6, zone_below_pct: -1.91, zone_above_pct: 0.38,
        support: 3502.9, resistance: 3585.6, equilibrium: 3906.1, atr_h1: 14.8, rsi_h1: 41.2,
        fib: { "0.618": 3502.9 }, range: { high: 4155.3, low: 3502.9 } },
      timing: { kill_zone: true, kill_zone_name: "ny_overlap", utc_hour: 13, veto: false, veto_reason: null },
      tier: "C", tier_text: "наблюдение: направление есть, зона далеко или холдаут не пройден",
      blocking: ["движок не дал вход (цена не в зоне сработать триггеру)",
                 "холдаут не пройден — конфиг переобучен"],
      dist_atr: 4.6,
      sentiment: OV.sentiment.XAUUSD, sentiment_note: null,
      news: "нейтрально (0/0)", headlines: ["U.S. Treasury sells $69 billion the two-year notes at a high yield of 4.700%"],
      validation: OV.validation.XAUUSD, params: OV.params.XAUUSD,
      price_fidelity: "proxy",
      quality: { n_issues: 4, issues: ["цена замещена: цена с Kraken XAUTUSD — токенизированное золото, не спот XAU; база к споту измерена 24.11.2026: 3559.8 против 3571.9 (−0.34%)", "подбор DEV +0.74R -> холдаут -0.67R: конфиг не выдержал чужого периода",
        "бэктест 98 д назад (2026-08-18)", "снимок розницы от 2026-11-24 16:20: свежесть снимка нигде не сверяется"],
        method: [{ id: "forming_bar", where: "strategy.py:352", text: "цена и все фичи считаются по незакрытой свече" },
                 { id: "m5_rr_inverted", where: "m5_sniper.py:93", text: "у шортов RR посчитан как риск/награда" }] },
      ai: null,
    },
    GBPJPY: {
      symbol: "GBPJPY", ok: true, yahoo: "GBPJPY=X",
      direction: { direction: "short", conviction: 3, agree_tf: 4,
        trends: { trend_w1: "bearish", trend_d1: "bearish", trend_h4: "bearish", trend_h1: "bearish" },
        reasons: ["D1 и H4 оба медвежьи — структура вниз"], risks: ["H1 ещё бычий — цена не развернулась, входить рано"] },
      levels: { price: 208.537, engine_signal: "sell", entry: 208.659, sl: 209.608, tp: 206.898,
        zone_below: 206.898, zone_above: 208.659, zone_below_pct: -0.79, zone_above_pct: 0.06,
        support: 206.898, resistance: 209.969, equilibrium: 210.5, atr_h1: 0.58, rsi_h1: 38.4,
        fib: {}, range: { high: 213.2, low: 206.9 } },
      timing: { kill_zone: true, kill_zone_name: "ny_overlap", utc_hour: 13, veto: true,
        veto_reason: "HIGH IMPACT событие через 12 мин: BoE rate decision (UK)" },
      tier: "A", tier_text: "вход: движок дал buy/sell, холдаут пройден, вето нет",
      blocking: ["новостное вето: HIGH IMPACT событие через 12 мин: BoE rate decision (UK)"],
      dist_atr: 0.21,
      sentiment: OV.sentiment.GBPJPY,
      sentiment_note: "розница в лонгах — контрарианно этому байасу; для шорта это скорее хорошо",
      news: "анти-риск (2 негативных / 0 позитивных заголовков)",
      headlines: ["German Ifo survey hints at a recovery in November but the ECB still can't get to 2%"],
      validation: OV.validation.GBPJPY, params: OV.params.GBPJPY,
      quality: { n_issues: 2, issues: ["бэктест 98 д назад (2026-08-18)"], method: [] },
      ai: { verdict: "short", conviction: 4, reason: "Единственный инструмент с валидным holdout",
        scenario_probabilities: { up_pct: 20, down_pct: 65, sideways_pct: 15 },
        reversal_zones: [{ level: 209.969, basis: "resistance", direction_after_touch: "down",
          reaction_probability_pct: 57, condition: "reject on H4" }],
        plan: "Вход при ретесте сопротивления в зоне 209.969",
        invalidates: "Закрытие H4 выше 209.969", data_trust: "Высокое" },
    },
    // упавший символ: Yahoo отрезал — страница обязана это показать, а не
    // молчать и не рисовать нули
    BTCUSD: {
      symbol: "BTCUSD", ok: false,
      error: "RuntimeError: Yahoo BTC-USD 1d/6mo failed: Max retries exceeded",
      direction: { direction: "none", conviction: 0, agree_tf: 0, trends: {}, reasons: [], risks: [] },
      levels: {}, timing: { kill_zone: true, kill_zone_name: "ny", utc_hour: 13, veto: false, veto_reason: null },
      tier: null, tier_text: null, blocking: [], dist_atr: null,
      sentiment: {}, sentiment_note: null, news: "новостей нет", headlines: [],
      validation: OV.validation.BTCUSD, params: null,
      quality: { n_issues: 4, issues: ["свечи не получены — направление построить нечем",
        "ни одной бэктест-ячейки по инструменту (нет в backtest_grid.json)",
        "за 24 ч ни одного релевантного заголовка", "инструмент не покрыт экономическим календарём"],
        method: [{ id: "no_costs", where: "backtest.py:109-134", text: "в бэктесте нет спреда" }] },
      ai: null,
    },
  },
  summary: [
    { symbol: "GBPJPY", signal: "sell", direction: "short", conviction: 3, zone_dist_pct: 0.06, kill_zone: true, veto: true, n_quality: 2, ok: true },
    { symbol: "XAUUSD", signal: null, direction: "short", conviction: 3, zone_dist_pct: 0.38, kill_zone: true, veto: false, n_quality: 3, ok: true },
    { symbol: "BTCUSD", signal: null, direction: "none", conviction: 0, zone_dist_pct: null, kill_zone: true, veto: false, n_quality: 4, ok: false },
  ],
  breadth: { long: [], short: ["GBPJPY", "XAUUSD"], none: [], total: 2, one_sided: true,
    note: "все 2 инструмента смотрят вниз — это одно движение, а не 2 отдельных сетапа" },
  sentiment_meta: { formed: "2026-11-24 16:20", error: null },
  calendar: { ok: true, events: 74, uncovered: ["BTCUSD"] },
  cached: false,
};
// дополняю недостающие символы копией XAUUSD, чтобы проверить рендер всех шести
for (const s of ["GBPUSD", "EURUSD", "DAX"]) {
  TH.symbols[s] = JSON.parse(JSON.stringify(TH.symbols.XAUUSD));
  TH.symbols[s].symbol = s;
  TH.summary.push({ symbol: s, signal: null, direction: "short", conviction: 2,
    zone_dist_pct: 1.2, kill_zone: false, veto: false, n_quality: 2, ok: true });
  TH.breadth.short.push(s);
}
TH.breadth.total = TH.summary.length;

const VD_OK = { ok: true, cached: false, provider: "neuroapi", model: "gemini-3.7-flash",
  tokens_in: 5023, tokens_out: 2598, cost_rub: 1.737, attempts: 1,
  generated: new Date().toISOString(),
  market_read: "Рынок демонстрирует синхронное медвежье движение по всем шести инструментам — системное давление, а не независимые сетапы.",
  total_risk_note: "Широта максимальна (6 из 6 в одном направлении). Риск на портфель не должен превышать 1-2%.",
  symbols: { GBPJPY: TH.symbols.GBPJPY.ai } };

const VD_FAIL = { ok: false, cached: false, model: "gemini-3.7-flash", attempts: 6,
  error: "ни одна модель не дала пригодный JSON (попыток: 6) — см. failures",
  failures: ["neuroapi/gemini-3.7-flash/max_tokens#1: HTTP 429: rate limited",
             "openrouter-free/google/gemma-4-31b-it:free/max_tokens#1: пустой content"],
  generated: new Date().toISOString() };

const LG = { stats: {
    A: { n_closed: 0, n_open: 0, n_not_measurable: 0, rr_median: null, wins: 0, losses: 0,
         winrate: null, ci_low: null, ci_high: null,
         expectancy_r: null, maxdd_r: 0, text: "вход: движок дал buy/sell, холдаут пройден, вето нет" },
    B: { n_closed: 3, n_open: 1, n_not_measurable: 0, rr_median: 5.76, wins: 2, losses: 1,
         winrate: 66.7, ci_low: 20.8, ci_high: 93.9,
         expectancy_r: 0.41, maxdd_r: 1.0, text: "точка рядом: зона в 1 ATR, движок ещё молчит" },
    // тираж C не имеет точки входа по построению (зона в 3-8 ATR), и его записи
    // помечаются not_measurable, а не invalid: журнал обязан отличать
    // «мерить нечего» от «сломано»
    C: { n_closed: 12, n_open: 0, n_not_measurable: 2, rr_median: 1.21, wins: 5, losses: 7,
         winrate: 41.7, ci_low: 19.3, ci_high: 68.6,
         expectancy_r: -0.22, maxdd_r: 3.4, text: "наблюдение: направление есть, зона далеко" },
    D: { n_closed: 0, n_open: 0, n_not_measurable: 0, rr_median: null, wins: 0, losses: 0,
         winrate: null, ci_low: null, ci_high: null,
         expectancy_r: null, maxdd_r: 0, text: "нет картины" },
    _by_symbol: { GBPJPY: { n: 4, wins: 3, winrate: 75.0, expectancy_r: 1.12 },
                  XAUUSD: { n: 11, wins: 4, winrate: 36.4, expectancy_r: -0.31 } },
    _meta: { total: 22, open: 7, invalid: 0, graded_at: new Date().toISOString() },
  },
  recent: [
    { ts: new Date().toISOString(), symbol: "GBPJPY", side: "short", tier: "A", entry: 208.659,
      sl: 209.608, tp: 206.898, status: "open", r: null, rr: 1.6, geometry_source: "engine" },
    { ts: new Date().toISOString(), symbol: "XAUUSD", side: "short", tier: "C", entry: 3557.0,
      sl: null, tp: null, status: "not_measurable", r: null, rr: null,
      geometry_source: "zone", dist_atr: 3.75 },
    { ts: new Date(Date.now() - 86400e3).toISOString(), symbol: "XAUUSD", side: "short", tier: "C",
      entry: 3612.4, sl: 3638.1, tp: 3552.0, status: "win", r: 1.71 },
    { ts: new Date(Date.now() - 172800e3).toISOString(), symbol: "XAUUSD", side: "long", tier: "B",
      entry: 3701.2, sl: 3678.0, tp: 3745.0, status: "loss", r: -1.0 },
  ],
  tiers: { A: "вход", B: "точка рядом", C: "наблюдение", D: "нет картины" } };

// ── DOM-стаб ────────────────────────────────────────────────────────────────
const els = new Map();
function mk(id) {
  const e = {
    id, _html: "", textContent: "", value: "", disabled: false, hidden: false,
    dataset: {}, style: {}, onchange: null,
    classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
    set innerHTML(v) { this._html = String(v); },
    get innerHTML() { return this._html; },
    _listeners: {},
    addEventListener(ev, fn) { (this._listeners[ev] = this._listeners[ev] || []).push(fn); },
    setAttribute() {}, getAttribute: () => null,
    appendChild() {}, insertAdjacentHTML(_p, v) { this._html += String(v); },
    querySelector: () => null, querySelectorAll: () => [],
    // closest() нужен для делегированного клика: страница вешает один слушатель
    // на контейнер и ищет target.closest('.tab'). Без него обход вкладок
    // молча ничего не делает, и тест проверяет только первую вкладку.
    closest(sel) { return sel === ".tab" && this.dataset && this.dataset.tab ? this : null; },
    getBoundingClientRect: () => ({ width: 1200, height: 500 }),
  };
  els.set(id, e);
  return e;
}
["cntSyms", "cntLedger", "updStat", "provStat", "cards", "vtbl", "vcap", "cSym", "aSym", "pSym",
 "btnPyramid", "pyramidBody", "cInt", "banner", "btnRefresh", "btnRecord", "btnGrade", "ledgerBody", "ledgerStat",
 "verdictNote", "btnSaveVerdict", "btnGradeVerdicts", "verdictLogStatus", "verdictLogBody",
  "adviceBody", "chartwrap", "chartMsg", "cStat", "cStats", "tabs", "cLoad", "fSym", "fInt", "fLoad",
  "fStat", "forecastSummary", "forecastChartWrap", "forecastLegend", "forecastLevels", "forecastCaveat", "readBox",
  "breadthBox", "thesisStat", "tab-overview", "tab-chart", "tab-forecast", "tab-ledger", "tab-validation", "tab-advice", "tab-news", "tab-pyramid", "tab-verdict-log",
  "btnNewsLoad", "newsStat", "newsFeeds", "newsCount", "newsItems",
].forEach(mk);
const tabEls = ["overview", "chart", "forecast", "ledger", "validation", "advice", "news", "pyramid", "verdict-log"].map((t) => {
  const e = mk("tabbtn-" + t); e.dataset.tab = t; return e;
});

const errors = [];
const forecastLineTitles = [];
const chartMarkersSeen = [];
const mockLightweightCharts = {
  createChart() {
    return {
      addCandlestickSeries() {
        return { setData() {}, setMarkers(markers) { chartMarkersSeen.push(markers); },
          createPriceLine(line) { forecastLineTitles.push(line.title); } };
      },
      timeScale() { return { fitContent() {} }; },
    };
  },
};
const document = {
  getElementById: (id) => els.get(id) || mk(id),
  querySelectorAll: (sel) => (sel === ".tab" ? tabEls : []),
  querySelector: () => null,
  addEventListener: () => {},
  createElement: () => mk("tmp-" + Math.random()),
  body: mk("body"),
  visibilityState: "visible",
};

// демо «пирамида»: план аддонов по длинному входу, три блока, цель в 3R от входа
const PYR = {
  symbol: "EURUSD", tier: "A", side: "long", engine_signal: "buy",
  entry: 1.1, sl: 1.095, tp: 1.115, price: 1.1012, rr: 3,
  plan: {
    side: "long", r: 0.005, peak_risk_pct: 1.0, tail_risk_r: 6.0,
    tail_risk_pct: 6.0, n_addons: 2,
    size_rule: "лот всех блоков одинаковый: расстояние до стопа = R у каждого",
    blocked: null, preregistered: "правила зафиксированы 24.11.2026 до первой выборки",
    units: [
      { n: 1, price: 1.1, sl: 1.095, sl_initial: 1.095, sl_active: 1.1, risk_pct: 1.0, note: "первый вход" },
      { n: 2, price: 1.105, sl: 1.1, sl_initial: 1.1, sl_active: 1.105, risk_pct: 1.0, note: "аддон 1: стоп предыдущего блока уже в безубыток" },
      { n: 3, price: 1.11, sl: 1.105, sl_initial: 1.105, sl_active: 1.105, risk_pct: 1.0, note: "аддон 2: стоп предыдущего блока уже в безубыток" },
    ],
  },
  averaging: { against_price: 1.0975, risk_if_old_stop: 0.0075, risk_pct_total: 1.5,
    breakeven_price: 1.09875,
    note: "общий исходный стоп есть; два входа дают 1.5R риска вместо 1R. Усреднение само по себе измеримо, но текущий журнал хранит одну ногу — нужен multi-leg учёт" },
  event: { title: null, mins_until: null, locked: false },
  rules: { addon_max: 2, addon_trigger_r: 1.0, tail_mult: 6.0,
    preregistered: "правила зафиксированы 24.11.2026, до первой закрытой выборки" },
};

// fetch: фикстурами (офлайн) или живым сервером (--live)
const realFetch = globalThis.fetch;
const fetchLog = [];
const FIX = {
  "/api/overview": OV, "/api/thesis": TH, "/api/verdict": VD_OK, "/api/ledger": LG,
  "/api/pyramid": PYR,
  "/api/chart": { symbol: "GBPJPY", interval: "1h", candles: [
    { time: 1796140800, open: 208.4, high: 208.6, low: 208.3, close: 208.5 },
    { time: 1796144400, open: 208.5, high: 208.7, low: 208.4, close: 208.6 },
  ] },
  "/api/analysis": { symbol: "GBPJPY", last_price: 208.5 },
  "/api/assistant-forecast/latest": {
    id: "assistant-fixture", created_at: "2026-12-01T19:00:00+00:00", snapshot_at: "2026-12-01T18:00:00+00:00",
    horizon_hours: 36, source: "fixture feed", market_read: "fixture market read",
    symbols: { GBPJPY: {
      price: 208.5, bias: "short", ai_verdict: "wait", ai_conviction: 3,
      scenario_probabilities: { up_pct: 20, down_pct: 55, sideways_pct: 25 },
      ai_reason: "fixture assistant forecast", ai_plan: "wait at resistance",
      ai_invalidates: "hourly close above resistance", candidate_levels: [],
      chart_levels: [{ basis: "price", level: 208.5, title: "Цена снимка", annotation: "Текущая цена." },
        { basis: "zone_above", level: 209.0, title: "Пул ликвидности сверху", annotation: "Верхняя зона.",
          forecast_zone: { direction_after_touch: "down", reaction_probability_pct: 60, condition: "H4 rejection" } }],
      reversal_zones: [{ basis: "zone_above", level: 209.0, direction_after_touch: "down",
        reaction_probability_pct: 60, condition: "H4 rejection",
        outcome: { status: "touched_reacted", horizon_hours: 36, bars_observed: 36, atr_h1: 0.6,
          reaction_band: 0.3, expected_direction: "down", bars_to_touch: 6, bars_to_reaction: 1,
          post_touch_mfe_atr: 1.4, post_touch_mae_atr: 0.2, reaction_hit: true,
          criterion: "реакция = ход 0.5·ATR(H1) = 0.3 в ожидаемую сторону уровня в течение 6 закрытых H1-баров после касания" } }],
      scenario_outcome: { status: "graded", horizon_hours: 36, realized_class: "down",
        delta_price: -1.2, delta_pct: -0.5754, sigma_estimate_price: 1.8, sideways_band_price: 0.9,
        brier_score: 0.135, criterion: "сигма горизонта = ATR(H1)·sqrt(36)/2 = 1.8" },
      hourly_outcome: { status: "graded", horizon_hours: 36, target_at: "2026-12-02T19:00:00+00:00",
        actual_bar_end: "2026-12-02T20:00:00+00:00", bar_end_overshoot_minutes: 60,
        close: 207.3, return_pct: -0.5755, direction_hit: 1, bias_return_pct: 0.5755 },
    }, EURUSD: {
      price: 1.08, bias: "short", ai_verdict: "wait", ai_conviction: 3,
      scenario_probabilities: { up_pct: 20, down_pct: 55, sideways_pct: 25 },
      ai_reason: "fixture assistant forecast", ai_plan: "wait at resistance",
      ai_invalidates: "hourly close above resistance", candidate_levels: [],
      chart_levels: [{ basis: "price", level: 1.08, title: "Цена снимка", annotation: "Текущая цена." },
        { basis: "zone_above", level: 1.10, title: "Пул ликвидности сверху", annotation: "Верхняя зона.",
          forecast_zone: { direction_after_touch: "down", reaction_probability_pct: 60, condition: "H4 rejection" } }],
      reversal_zones: [{ basis: "zone_above", level: 1.10, direction_after_touch: "down",
        reaction_probability_pct: 60, condition: "H4 rejection" }],
    } },
  },
  "/api/news": {
    fetched_at: "2026-12-11T08:30:00+00:00",
    feeds: {
      "FXStreet": { status: "ok", n_items: 3, cached: false, error: null },
      "Investing": { status: "dead", n_items: 1, cached: true, error: "ReadTimeout" },
    },
    items: [
      { title: "Fed holds rates, signals one cut in 2027", feed: "FXStreet", pub_dt: "2026-12-11T08:12:00+00:00" },
      { title: "US CPI cools to 2.6% y/y", feed: "FXStreet", pub_dt: "2026-12-11T07:45:00+00:00" },
    ],
  },
  "/api/entry-markers": { markers: [
    { symbol: "GBPJPY", time: 1796144400, fired: true, direction: "long", marker_type: "zone",
      basis: "zone_below", status: "hit", probability_pct: 55 },
  ] },
  "/api/verdict-log": {
    count: 1, horizons: [1, 3, 5],
    summary: { "1": {}, "3": {}, "5": {} },
    ai_summary: { "1": {}, "3": {}, "5": {} },
    records: [{ id: "ai-fixture", record_type: "ai_verdict", has_snapshot: true, created_at: "2026-12-01T10:00:00+00:00",
      provider: "fixture-provider", model: "fixture-model", market_read: "broad USD strength",
      total_risk_note: "correlated exposure", symbols: { EURUSD: {
        ai_verdict: "short", ai_conviction: 4, price: 1.08,
        ai_reason: "fixture AI reason", ai_plan: "wait for retest", ai_invalidates: "close above level",
        ai_data_trust: "feed fresh", horizons: { "1": { status: "pending" }, "3": { status: "pending" }, "5": { status: "pending" } },
      } },
    }, { id: "assistant-fixture-log", record_type: "assistant_forecast", has_snapshot: true,
      created_at: "2026-12-01T19:00:00+00:00", forecast_horizon_hours: 36,
      provider: "OpenCode assistant (not verdict cascade)", model: "assistant-fixture",
      market_read: "fixture assistant market read", total_risk_note: "fixture assistant risk",
      symbols: { GBPJPY: {
        ai_verdict: "wait", ai_conviction: 3, bias: "short", price: 208.5,
        ai_reason: "fixture assistant journal reason", ai_plan: "wait for rejection",
        ai_invalidates: "hourly close above resistance", ai_data_trust: "fixture data",
        scenario_probabilities: { up_pct: 20, down_pct: 55, sideways_pct: 25 },
        reversal_zones: [{ basis: "zone_above", level: 209, direction_after_touch: "down",
          reaction_probability_pct: 60, condition: "H4 rejection",
          outcome: { status: "touched_reacted", horizon_hours: 36, bars_observed: 36, atr_h1: 0.6,
            reaction_band: 0.3, expected_direction: "down", bars_to_touch: 6, bars_to_reaction: 1,
            post_touch_mfe_atr: 1.4, post_touch_mae_atr: 0.2, reaction_hit: true,
            criterion: "реакция = ход 0.5·ATR(H1) = 0.3 в ожидаемую сторону уровня в течение 6 закрытых H1-баров после касания" } }],
        scenario_outcome: { status: "graded", horizon_hours: 36, realized_class: "down",
          delta_price: -1.2, delta_pct: -0.5754, sigma_estimate_price: 1.8, sideways_band_price: 0.9,
          brier_score: 0.135, criterion: "сигма горизонта = ATR(H1)·sqrt(36)/2 = 1.8" },
        chart_levels: [{ basis: "zone_above", level: 209, title: "Пул ликвидности сверху", annotation: "Верхняя зона." }],
        hourly_outcome: { status: "graded", horizon_hours: 36, target_at: "2026-12-02T19:00:00+00:00",
          actual_bar_end: "2026-12-02T20:00:00+00:00", bar_end_overshoot_minutes: 60,
          close: 207.3, return_pct: -0.5755, direction_hit: 1, bias_return_pct: 0.5755 },
      }, XAUUSD: {
        ai_verdict: "wait", ai_conviction: 2, bias: "short", price: 3632,
        ai_reason: "fixture pending journal reason", ai_plan: "wait", ai_invalidates: "—",
        ai_data_trust: "fixture data",
        scenario_probabilities: { up_pct: 24, down_pct: 42, sideways_pct: 34 },
        reversal_zones: [{ basis: "support", level: 3502.9, direction_after_touch: "up",
          reaction_probability_pct: 52, condition: "H1 close above level", outcome: { status: "pending", horizon_hours: 36, bars_observed: 12 } }],
        chart_levels: [{ basis: "support", level: 3502.9, title: "Поддержка", annotation: "Нижняя зона." }],
        hourly_outcome: { status: "not_measurable", horizon_hours: 36, target_at: "2026-12-03T07:00:00+00:00",
          bars_observed: 12, note: "в источнике нет закрытого H1-бара на горизонте в пределах грации 6 ч (сессионный рынок или разрыв ленты)" },
      } },
    }],
  },
};
const stubFetch = async (url) => {
  const key = String(url).split("?")[0].replace(BASE, "");
  fetchLog.push(key);
  const body = FIX[key];
  if (body === undefined) return { ok: false, status: 404, async json() { return {}; } };
  return { ok: true, status: 200, async json() { return JSON.parse(JSON.stringify(body)); } };
};
const liveFetch = async (url, opt) => {
  const u = String(url).startsWith("http") ? String(url) : BASE + String(url);
  fetchLog.push((opt && opt.method ? opt.method + " " : "") + u.replace(BASE, ""));
  const r = await realFetch(u, opt);
  return { ok: r.ok, status: r.status, async json() { return r.json(); } };
};

const sandbox = {
  document, fetch: LIVE ? liveFetch : stubFetch, window: {},
  console: { log: () => {}, error: (...a) => errors.push("console.error: " + a.join(" ")), warn: () => {} },
  setInterval: () => 0, clearInterval: () => {}, setTimeout, clearTimeout,
  Date, Math, JSON, Number, String, Array, Object, Map, Set, Promise,
  parseInt, parseFloat, isNaN, isFinite, encodeURIComponent, decodeURIComponent, Intl,
  LightweightCharts: mockLightweightCharts,
};
sandbox.window.__lchFail = 0;
vm.createContext(sandbox);

const html = readFileSync(path.join(ROOT, "web", "dashboard.html"), "utf8");
const js = (html.match(/<script(?![^>]*src)[^>]*>([\s\S]*?)<\/script>/) || [])[1];
if (!js) { console.error("инлайн-скрипт не найден"); process.exit(1); }

let fatal = null;
try {
  vm.runInContext(js, sandbox, { filename: "dashboard-inline.js" });
} catch (e) {
  fatal = e.message;
}

// Ждём завершения асинхронных загрузок.
//
// Фиксированных 1.5 с хватает только на фикстуры: живой сервер считает тезис
// десятки секунд (Kraken, 2 запроса на символ), а вердикт может идти минуты.
// Поэтому в живом режиме ждём признаков готовности разметки, а не времени —
// иначе тест показывает красное «данных нет» там, где сервер просто ещё
// работает, и это неотличимо от настоящей поломки.
//
// Признаки: карточки нарисованы (есть бейдж тиража) и readBox непустой —
// renderRead заполняет его и при успехе, и при отказе вердикта, так что
// непустой readBox означает «вердикт определился», а не «вердикт успешен».
const htmlOf = (id) => (els.get(id) || {})._html || "";
const settled = () => /тираж [ABCD]/.test(htmlOf("cards")) && htmlOf("readBox").length > 0;
const WAIT_MAX_MS = LIVE ? 300000 : 4000;
let waitedMs = 0;
while (!settled() && waitedMs < WAIT_MAX_MS) {
  await new Promise((r) => setTimeout(r, 500));
  waitedMs += 500;
}

const text = (id) => (els.get(id) || {})._html || "";
const plain = (id) => text(id).replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();

// Обход вкладок. Журнал, валидация, совет и график грузятся лениво — при клике.
// Это правильное поведение (не спрашивать /api/ledger, если человек туда не
// смотрит), но тест, который не кликает, не проверяет четыре вкладки из пяти.
// Именно так пропущенный renderLedger и дал «нет строки не измеримо» при
// исправном коде: проверка требовала разметки, которая ещё не была запрошена.
async function visitTabs() {
  const tabs = ["overview", "chart", "forecast", "ledger", "validation", "advice", "news", "pyramid", "verdict-log"];
  const seen = {};
  for (const name of tabs) {
    const btn = els.get("tabbtn-" + name);
    const ln = (btn && btn._listeners && btn._listeners.click) || [];
    // страница вешает слушатель на #tabs, а не на кнопку: дёргаем его напрямую
    const root = els.get("tabs");
    const dl = (root && root._listeners && root._listeners.click) || [];
    const ev = { target: btn || { closest: () => null }, currentTarget: btn };
    for (const fn of dl) { try { fn(ev); } catch (e) { errors.push("tab click " + name + ": " + e.message); } }
    for (const fn of ln) { try { fn(ev); } catch (e) { errors.push("tab btn " + name + ": " + e.message); } }
    await new Promise((r) => setTimeout(r, LIVE ? 3000 : 400));
    seen[name] = plain("tab-" + name).slice(0, 120);
  }
  return seen;
}
const tabsSeen = await visitTabs();

const all = ["readBox", "breadthBox", "cards", "vtbl", "vcap", "adviceBody", "ledgerBody"]
  .map(plain).join(" | ");

const out = {
  fatal, errors, fetches: fetchLog,
  updStat: text("updStat"), provStat: text("provStat"), cntSyms: text("cntSyms"),
  readBox_len: text("readBox").length, breadthBox_len: text("breadthBox").length,
  cards_len: text("cards").length,
  cards_plain_head: plain("cards").slice(0, 400),
  ledger_head: plain("ledgerBody").slice(0, 300),
  tabs_seen: tabsSeen,
  forecast_lines: forecastLineTitles,
  chart_markers: chartMarkersSeen,
  forecast_levels: plain("forecastLevels"),
};
console.log(JSON.stringify(out, null, 1));

// ── assertions ──────────────────────────────────────────────────────────────
const bad = [];
const chk = (cond, msg) => { if (!cond) bad.push(msg); };

chk(!fatal, "runtime-фатал: " + fatal);
chk(errors.length === 0, "console.error: " + errors.length + (errors[0] ? " — " + errors[0] : ""));
chk(!/\bundefined\b/.test(all), "«undefined» в разметке");
chk(!/\bNaN\b/.test(all), "«NaN» в разметке");
chk(!/\[object Object\]/.test(all), "«[object Object]» в разметке");
chk(!/\$\{/.test(all), "неинтерполированный шаблон в разметке");

// направление — главный показатель, он обязан быть на экране
chk(/ЛОНГ|ШОРТ|НЕТ НАПРАВЛЕНИЯ/.test(all), "нет ни одного направления в карточках");
chk(/▼|▲/.test(all), "нет стрелок направления");

// тиражи и блокирующие условия
chk(/тираж [ABCD]/.test(text("cards")), "нет бейджа тиража");
chk(/холдаут не пройден|не валидирован/.test(plain("cards")), "нет блокирующего условия");

// holdout-first: вердикты протокола должны быть видны
chk(/переобучен/.test(all), "нет вердикта «переобучен» (XAUUSD holdout_ok=false)");
chk(/holdout ok/.test(all), "нет вердикта «holdout ok» (GBPJPY)");
chk(/-0\.67R/.test(all), "нет холдаут -0.67R у XAUUSD");
chk(/1\.63R/.test(all), "нет холдаут +1.63R у GBPJPY");
chk(/65%/.test(plain("cards")), "карточка не показывает вероятность сценария");
chk(/60% после касания/.test(plain("verdictLogBody")), "архив не показывает условную вероятность реакции");
chk(/98 д/.test(all) || /бэктест/.test(all), "нет возраста бэктеста");

// вердикт ИИ: состояние «считывается» или содержимое, но не пустота
chk(/прогноз/i.test(text("cards")) || /считывается/.test(text("cards")), "нет блока прогноза на карточке");
chk(/чтение рынка|вердикт ИИ|вердикт модели/.test(text("readBox")), "нет блока рыночного чтения (market_read)");
// Сумма не фиксируется: она зависит и от модели, и от длины ответа, а
// рассуждающие модели оплачивают reasoning по ставке выхода (измерено
// 24.11.2026: 3.53 ₽ вместо ожидавших 1.74 ₽). Проверка «есть ли цифра с ₽»
// ловит отказ показа, не падая на законной смене каскада.
chk(/[\d.]+\s?₽/.test(text("readBox")), "нет стоимости запроса ИИ в блоке чтения");

// широта рынка
chk(/лонг \/ .*шорт/.test(plain("breadthBox")), "нет блока широты рынка");

// источник и его точность: страница не имеет права заявлять Yahoo, когда
// цены взяты с замещения, и не имеет права молчать об отсутствующих инструментах.
// Проверяется факт показа, а не конкретное имя источника: список провайдеров
// меняется, и фиксированное «Kraken» упало бы при возврате Yahoo, показав
// исправную работу поломкой.
chk(!/расчёт не запрашивался/.test(text("provStat")),
    "шапка не заменила заглушку на фактический источник после прихода тезиса");
chk(/источник:/.test(text("provStat")), "шапка не показывает источник цен");

// упавший символ обязан быть показан, а не заменён нулями. Требовать текст
// ошибки безусловно можно только там, где упавший есть по построению (фикстура):
// живой Yahoo отдаёт все шесть ok=True, и отсутствие ошибки — исправная работа.
chk(/BTCUSD/.test(plain("cards")), "пропал BTCUSD (должен быть, даже упав)");

// журнал: не измеримое видно и отделено от сломанного
chk(/не измеримо/.test(plain("ledgerBody")), "нет строки «не измеримо» в сводке журнала");
chk(/RR медиана/.test(plain("ledgerBody")), "нет RR медианы по тиражам");

// карточки записей для узкого экрана: вход, стоп и цель обязаны быть в каждой
// карточке, потому что на телефоне таблица скрыта и карточка — единственный
// способ увидеть числа открытия. Разметку проверяет htmlOf: plain() вырезает теги.
chk(/recent-card/.test(htmlOf("ledgerBody")), "нет карточек записей для узкого экрана");
chk(/<span>стоп<\/span>|<span>цель<\/span>/.test(htmlOf("ledgerBody")),
    "в карточке записи нет подписанных стопа и цели");

// демо «пирамида»: страница обязана ответить всегда — либо планом аддонов, либо
// объяснением, почему плана нет (у тиража C точки входа нет по построению).
// Пустой блок означал бы, что /api/pyramid отвалился молча.
const pyr = plain("pyramidBody");
chk(pyr.length > 0, "вкладка «Пирамида» осталась пустой");
chk(/Пирамида по прибыли|Нет геометрии для плана/.test(pyr),
    "на вкладке «Пирамида» нет ни плана аддонов, ни объяснения его отсутствия");
// fetchLog в живом режиме хранит URL со знаком вопроса, в фикстурах — ключ без
// параметров: проверка должна работать в обоих режимах, а не только там, где
// удобнее формату лога
chk(fetchLog.some((f) => f.startsWith("/api/pyramid")),
    "не было запроса /api/pyramid при открытии вкладки");
chk(fetchLog.some((f) => f.startsWith("/api/verdict-log")),
    "не было запроса /api/verdict-log при открытии вкладки прогноза");
chk(fetchLog.some((f) => f.startsWith("/api/entry-markers")),
    "не было запроса архивных стрелок для графика");
chk(fetchLog.some((f) => f.startsWith("/api/news")),
    "не было запроса /api/news при открытии вкладки парсера");
chk(/FXStreet/.test(plain("newsFeeds")) && /Investing/.test(plain("newsFeeds")),
    "вкладка парсера не показывает здоровье фидов");
chk(/dead/.test(plain("newsFeeds")),
    "мёртвый фид не помечен как dead — поломка неотличима от тишины рынка");
chk(/CPI|Fed/.test(plain("newsItems")),
    "вкладка парсера не показывает свежие заголовки");
chk(String((els.get("newsCount") || {}).textContent || "").trim() === "2",
    "счётчик заголовков не показывает число записей");
chk(chartMarkersSeen.some((xs) => xs.some((m) => m.text && m.text.includes("АРХИВ"))),
    "архивная стрелка не передана ни в один график");
// ── проверки содержания ────────────────────────────────────────────────────
chk(/провайдер|модель|архив/.test(plain("verdictLogBody")), "архив вердиктов не показывает прогноз первично");
chk(!/^\s*(wait|skip|ждать|пропустить)\s*$/mi.test(plain("verdictLogBody")), "основной лог содержит заголовок wait/skip");
chk(htmlOf("verdictLogBody").includes('class="b action"'), "wait/skip не показан маленьким бейджем");
chk(/Аудит: точный снимок рынка и исходные данные прогноза/.test(htmlOf("verdictLogBody")),
    "аудит моего прогноза подписан как prompt LLM");
chk(/точный снимок рынка/.test(plain("verdictLogBody")),
    "в архиве нет раскрываемого аудита снимка и prompt");

// все шесть инструментов на экране
for (const s of OV.symbols) chk(new RegExp(s).test(plain("cards")), "нет символа " + s);

// ── проверки содержания, которые имеет смысл только для фикстур ─────────────
// Живой ответ содержит другие числа, другие вердикты и не содержит наших
// сюжетных строк; оставлять их в общем списке означало бы красным показывать
// исправную работу. Сюда же — конкретный провайдер: он меняется вместе с тем,
// жив ли Yahoo.
if (!LIVE) {
  chk(/Единственный инструмент с валидным holdout/.test(plain("cards")),
      "вердикт ИИ не попал в карточку GBPJPY");
  chk(/-0\.67R/.test(all), "нет холдаут -0.67R у XAUUSD");
  chk(/1\.63R/.test(all), "нет холдаут +1.63R у GBPJPY");
  chk(/замещён/.test(text("provStat")), "шапка не показывает число замещённых инструментов");
  chk(/Kraken/.test(text("provStat")), "шапка не показывает фактический источник цен");
  chk(/токенизированное золото/.test(plain("cards")),
      "в карточке XAUUSD нет пометки о замещении цены");
  // Предупреждение об односторонности существует только в одностороннем срезе.
  // Живой рынок между двумя прогонами разошёлся (GBPUSD потерял направление),
  // и требовать от страницы «одно движение» в таком срезе — значит требовать
  // вранья. Проверка остаётся фикстуре, у которой есть свой срез.
  chk(/одно движение/.test(plain("breadthBox")), "нет предупреждения об односторонности");
  // пирамида по фикстуре: три блока, риск гэпа и противопоставление усреднению
  chk(/блок 3/.test(pyr), "в фикстуре не показан третий блок (правило позволяет два аддона)");
  chk(/gap через все стопы к исходному SL/.test(pyr), "не показан стресс-gap до исходного стопа");
  chk(/Усреднение против позиции/.test(pyr), "нет блока сравнения с усреднением по убытку");
  chk(/1\.50%/.test(pyr), "усреднение не показывает рассчитанный рост риска до 1.5%");
  chk((htmlOf("pyramidBody").match(/pyr-mark/g) || []).length >= 5,
      "на линейке меньше пяти меток: блоки и стопы не показаны");
} else {
  // живой контур: вердикт обязан дойти до карточек в любом состоянии, и
  // хотя бы один инструмент получить содержательный план
  chk(htmlOf("breadthBox").length > 0, "--live: блок широты рынка пуст при живом срезе");
  chk(/skip|wait|long|short|прогноз|Воздержаться|Ждать|Исключить|не торгуется|Находиться вне/i
        .test(plain("cards")), "--live: прогноз/вердикт не дошёл до карточек");
  chk(!/ни одна модель не дала пригодный JSON/.test(plain("cards")),
      "--live: вердикт ИИ в отказе каскада — см. failures");
  // Инвариант «упавший символ не скрыт», а не «ошибка обязана существовать»:
  // требование текста ошибки безусловно сломалось, когда Yahoo отпустил бан и
  // все шесть стали ok=True. Требуем его только при реальных упавших в срезе.
  const tj = await (await realFetch(BASE + "/api/thesis")).json();
  const failed = Object.values(tj.symbols || {}).filter((t) => t && t.ok === false);
  if (failed.length) {
    chk(/Max retries|не получен|свечи не получены|нет источника|нет данных/.test(plain("cards")),
        "--live: в срезе " + failed.length + " упавших, но на странице нет текста ошибки");
  }
  // здоровье новостных фидов: если сервер их отдал, шапка обязана показать
  if (Object.keys(tj.news_feeds || {}).length) {
    chk(/фиды:/.test(text("provStat")), "--live: health фидов не дошёл до provStat");
  }
}

console.log("\n=== ASSERTIONS (" + (LIVE ? "живой сервер" : "фикстуры") + ") ===");
console.log(bad.length ? "ПРОВАЛ " + bad.length + ":\n  - " + bad.join("\n  - ")
                       : "OK: все проверки пройдены");
process.exit(bad.length ? 1 : 0);
