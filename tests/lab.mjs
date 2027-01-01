// Tests for the «Лаборатория» page (web/desk/lab.*): pure calc/monte-carlo
// fallbacks, SVG/heatmap builders and section renderers on contract-shaped
// demo payloads. No DOM required.
import { readFileSync } from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");
const JS = [
  path.join(ROOT, "web", "desk", "js", "core.js"),
  path.join(ROOT, "web", "desk", "js", "ui.js"),
  path.join(ROOT, "web", "desk", "lab.js")
];
const sandbox = { console, Date, Math, JSON, Number, String, isFinite, setTimeout, clearTimeout };
sandbox.window = sandbox;
vm.createContext(sandbox);
for (const file of JS) {
  vm.runInContext(readFileSync(file, "utf8"), sandbox, { filename: path.basename(file) });
}
const LD = sandbox.LD;
const Lab = sandbox.Lab;
const clone = (v) => JSON.parse(JSON.stringify(v));

const failures = [];
const chk = (ok, msg) => { if (!ok) failures.push(msg); };
const noJunk = (html, label) => chk(!/undefined|NaN|\[object Object\]/.test(html), "undefined/NaN in " + label);
const noHonesty = (html, label) => chk(!/честн/i.test(html), "word «честность» in " + label);
const near = (a, b, eps) => typeof a === "number" && Math.abs(a - b) <= (eps == null ? 1e-3 : eps);

// ---------- helpers ----------
chk(Lab.buildQuery({ a: 1, b: "", c: null, d: "x y" }) === "a=1&d=x%20y", "buildQuery skips empty: " + Lab.buildQuery({ a: 1, b: "", c: null, d: "x y" }));
chk(Lab.buildQuery(null) === "", "buildQuery null");
chk(Lab.errorMessage({ error: "плохой запрос" }, 400) === "плохой запрос", "errorMessage string");
chk(Lab.errorMessage({ error: { code: "not_found", message: "нет" } }, 404) === "нет", "errorMessage object.message");
chk(Lab.errorMessage({ error: { code: "bad_request" } }, 400) === "bad_request", "errorMessage object.code");
chk(Lab.errorMessage(null, 500) === "HTTP 500", "errorMessage fallback status");
chk(Lab.isUnavailable({ status: 404 }) === true, "isUnavailable 404");
chk(Lab.isUnavailable({ code: "network" }) === true, "isUnavailable network");
chk(Lab.isUnavailable({ code: "timeout" }) === true, "isUnavailable timeout");
chk(Lab.isUnavailable({ status: 400 }) === false, "isUnavailable 400 is not unavailable");
chk(Lab.isUnavailable({ status: 500 }) === false, "isUnavailable 500 is not unavailable");
chk(Lab.fmtRateAuto(0.448, 1) === "44.8%", "fmtRateAuto fraction: " + Lab.fmtRateAuto(0.448, 1));
chk(Lab.fmtRateAuto(44.8, 1) === "+44.8%", "fmtRateAuto percent: " + Lab.fmtRateAuto(44.8, 1));
chk(Lab.fmtRateAuto(null) === "—", "fmtRateAuto null");
chk(Lab.fmtProb(0.83) === "83%", "fmtProb 0.83: " + Lab.fmtProb(0.83));
chk(Lab.fmtProb(0.008) === "0.8%", "fmtProb 0.008: " + Lab.fmtProb(0.008));
chk(Lab.sliceLabel("london") === "Лондон" && Lab.sliceLabel("trend_up") === "тренд вверх", "sliceLabel");
chk(Lab.TABS.length === 7 && Lab.TABS.map((t) => t.id).join(",") === "calc,whatif,heatmap,regime,montecarlo,forward,diag", "7 lab tabs");
chk(Lab.DEMO_BANNER_TEXT === "Лаборатория: API ещё не подключён — показаны демо-данные.", "demo banner text");

// ---------- calc fallback ----------
const calc = Lab.localCalc({ symbol: "BTCUSD", entry: "95000", stop: "94000", target: "97500", deposit: "1000", risk_pct: "1" });
chk(calc.side === "long", "calc side inferred long");
chk(near(calc.r_multiple, 2.5), "calc r_multiple 2.5: " + calc.r_multiple);
chk(near(calc.risk_distance, 1000), "calc risk_distance");
chk(near(calc.reward_distance, 2500), "calc reward_distance");
chk(near(calc.risk_amount, 10), "calc risk_amount");
chk(near(calc.position_units, 0.01), "calc position_units: " + calc.position_units);
chk(near(calc.position_lots, 0.01), "calc position_lots: " + calc.position_lots);
chk(near(calc.position_notional, 950), "calc position_notional: " + calc.position_notional);
chk(calc.costs_measured === false && /demo/.test(calc.costs_source), "calc demo costs source");
chk(near(calc.cost_r, 0.04275, 1e-4), "calc cost_r: " + calc.cost_r);
chk(near(calc.net_r_at_target, 2.45725, 1e-4), "calc net_r_at_target: " + calc.net_r_at_target);
chk(near(calc.breakeven_winrate, 1 / (1 + 2.45725), 1e-3), "calc breakeven_winrate: " + calc.breakeven_winrate);
chk(Array.isArray(calc.warnings) && calc.warnings.length === 0, "calc default has no warnings");
chk(typeof calc.notes === "string" && calc.notes.length > 0, "calc notes present");

const shortCalc = Lab.localCalc({ symbol: "EURUSD", entry: "1.1000", stop: "1.1050", target: "1.0900", deposit: "1000", risk_pct: "1" });
chk(shortCalc.side === "short", "calc side inferred short");
chk(near(shortCalc.r_multiple, 2), "calc short r_multiple: " + shortCalc.r_multiple);
chk(near(shortCalc.position_units, 2000), "calc FX units: " + shortCalc.position_units);
chk(near(shortCalc.position_lots, 0.02), "calc FX lots: " + shortCalc.position_lots);

const noTarget = Lab.localCalc({ symbol: "BTCUSD", entry: "95000", stop: "94000", target: "", deposit: "1000", risk_pct: "1" });
chk(noTarget.r_multiple === null && noTarget.net_r_at_target === null && noTarget.breakeven_winrate === null, "calc without target → nulls");

const tight = Lab.localCalc({ symbol: "BTCUSD", entry: "95000", stop: "94990", target: "97500", deposit: "1000", risk_pct: "1" });
chk(tight.warnings.length >= 1, "calc tight stop warns about costs: " + JSON.stringify(tight.warnings));

const badCalcs = [
  [{ symbol: "BTCUSD", entry: "95000", stop: "95000", deposit: "1000", risk_pct: "1" }, "стоп"],
  [{ symbol: "BTCUSD", entry: "95000", stop: "96000", target: "97500", side: "long", deposit: "1000", risk_pct: "1" }, "long"],
  [{ symbol: "BTCUSD", entry: "95000", stop: "94000", target: "93000", deposit: "1000", risk_pct: "1" }, "цель"],
  [{ symbol: "BTCUSD", entry: "95000", stop: "94000", deposit: "1000", risk_pct: "0" }, "Риск"],
  [{ symbol: "BTCUSD", entry: "-1", stop: "94000", deposit: "1000", risk_pct: "1" }, "входа"],
  [{ symbol: "", entry: "95000", stop: "94000", deposit: "1000", risk_pct: "1" }, "инструмент"]
];
for (const [inp, needle] of badCalcs) {
  let threw = "";
  try { Lab.localCalc(inp); } catch (e) { threw = e.message; }
  chk(threw.toLowerCase().includes(needle.toLowerCase()), "calc rejects " + JSON.stringify(inp) + " → " + threw);
}
const parsed = Lab.parseCalcInputs({ symbol: "btcusd", entry: "95000", stop: "94000", deposit: "1000", risk_pct: "1" });
chk(parsed.ok === true && parsed.symbol === "BTCUSD" && parsed.target === null && parsed.side === "long", "parseCalcInputs normalizes");
chk(Lab.symbolSpec("BTCUSD").cls === "крипта" && Lab.symbolSpec("XAUUSD").cls === "металл" && Lab.symbolSpec("EURUSD").cls === "форекс", "symbolSpec classes");

// ---------- monte carlo fallback ----------
const mcParams = { winrate: 0.45, avg_win_r: 1.5, avg_loss_r: 1.0, n_trades: 100, deposit: 1000, risk_pct: 1, runs: 2000, seed: 42 };
const mc1 = Lab.localMontecarlo(mcParams);
const mc2 = Lab.localMontecarlo(mcParams);
chk(JSON.stringify(mc1) === JSON.stringify(mc2), "monte carlo deterministic for same seed");
const mc3 = Lab.localMontecarlo(Object.assign({}, mcParams, { seed: 7 }));
chk(JSON.stringify(mc1.stats) !== JSON.stringify(mc3.stats), "monte carlo differs for another seed");
chk(mc1.histogram.length === 12, "monte carlo histogram 12 bins: " + mc1.histogram.length);
chk(mc1.histogram.reduce((s, b) => s + b.count, 0) === 2000, "histogram counts sum to runs");
chk(mc1.stats.p_profit >= 0 && mc1.stats.p_profit <= 1, "p_profit in range");
chk(mc1.stats.p_dd_gt_10pct >= 0 && mc1.stats.p_dd_gt_10pct <= 1, "p_dd_gt_10pct in range");
chk(mc1.stats.p_ruin >= 0 && mc1.stats.p_ruin <= 1, "p_ruin in range");
chk(mc1.stats.p5_r <= mc1.stats.median_r && mc1.stats.median_r <= mc1.stats.p95_r, "percentiles ordered");
chk(mc1.stats.mean_r > 8 && mc1.stats.mean_r < 17, "mean_r near theoretical 12.5R: " + mc1.stats.mean_r);
chk(mc1.stats.median_max_dd_pct >= 0, "median_max_dd_pct non-negative");
chk(mc1.params.winrate === 0.45 && mc1.params.seed === 42, "params echoed");
chk(typeof mc1.note === "string" && mc1.note.length > 0, "mc note present");

const ruinous = Lab.localMontecarlo({ winrate: 0.2, avg_win_r: 1, avg_loss_r: 1, n_trades: 100, deposit: 1000, risk_pct: 10, runs: 500, seed: 3 });
chk(ruinous.stats.p_ruin > 0.5, "ruin probability high for 10% risk and negative edge: " + ruinous.stats.p_ruin);
const safe = Lab.localMontecarlo({ winrate: 0.6, avg_win_r: 1.5, avg_loss_r: 1, n_trades: 50, deposit: 1000, risk_pct: 0.5, runs: 500, seed: 3 });
chk(safe.stats.p_ruin < 0.05, "ruin probability low for small risk: " + safe.stats.p_ruin);

const mcParsed = Lab.parseMcInputs({ winrate: "45", avg_win_r: "1.5", avg_loss_r: "1", n_trades: "100", deposit: "1000", risk_pct: "1", runs: "2000", seed: "42" });
chk(mcParsed.ok === true && near(mcParsed.payload.winrate, 0.45), "parseMcInputs converts percent → fraction");
chk(Lab.parseMcInputs({ winrate: "120", avg_win_r: "1", avg_loss_r: "1", n_trades: "10", deposit: "1000", risk_pct: "1" }).ok === false, "parseMcInputs rejects winrate > 100");
chk(Lab.parseMcInputs({ winrate: "45", avg_win_r: "0", avg_loss_r: "1", n_trades: "10", deposit: "1000", risk_pct: "1" }).ok === false, "parseMcInputs rejects avg_win 0");
chk(Lab.parseMcInputs({ winrate: "45", avg_win_r: "1", avg_loss_r: "1", n_trades: "0", deposit: "1000", risk_pct: "1" }).ok === false, "parseMcInputs rejects n_trades 0");
let mcThrew = "";
try { Lab.localMontecarlo(Object.assign({}, mcParams, { winrate: 1.5 })); } catch (e) { mcThrew = e.message; }
chk(/долей/i.test(mcThrew), "localMontecarlo rejects fraction > 1: " + mcThrew);
chk(Lab.percentile([1, 2, 3, 4], 0.5) === 2.5, "percentile median");
chk(Lab.percentile([5], 0.9) === 5, "percentile single");

// ---------- svg / heat helpers ----------
chk(Lab.sparkline([]).includes("lab-spark-empty"), "sparkline empty state");
chk(Lab.sparkline(null).includes("lab-spark-empty"), "sparkline null state");
const onePoint = Lab.sparkline([{ t: "2027-01-01T00:00:00Z", r: 1.2 }]);
chk(onePoint.includes("<svg") && onePoint.includes("<circle") && onePoint.includes("+1.20R"), "sparkline single point");
const curve = Lab.sparkline([{ t: "2027-01-01T00:00:00Z", r: 0.5 }, { t: "2027-01-02T00:00:00Z", r: -0.4 }, { t: "2027-01-03T00:00:00Z", r: 1.1 }]);
chk(curve.includes("<polyline") && curve.includes("<line"), "sparkline polyline + zero line");
chk(curve.includes("var(--short)") && curve.includes("var(--good)"), "sparkline colors both signs");
noJunk(curve, "sparkline");
chk(Lab.heatStyle(0.2, 0.4).includes("rgba(61,220,132"), "heatStyle positive green: " + Lab.heatStyle(0.2, 0.4));
chk(Lab.heatStyle(-0.2, 0.4).includes("rgba(255,59,48"), "heatStyle negative red");
chk(Lab.heatStyle(null, 1) === "", "heatStyle null empty");
chk(Lab.corrStyle(0.5).includes("rgba(61,220,132"), "corrStyle positive");
chk(Lab.corrStyle(-0.5).includes("rgba(255,59,48"), "corrStyle negative");
chk(Lab.corrStyle(1).includes("0.50"), "corrStyle saturates alpha: " + Lab.corrStyle(1));
chk(Lab.corrStyle(null) === "", "corrStyle null");
chk(Lab.histogramHtml([]).includes("Гистограмма пуста"), "histogram empty");
const histHtml = Lab.histogramHtml([{ bin: "-5…0", count: 3 }, { bin: "+0…+5", count: 10 }]);
chk((histHtml.match(/lab-hist-col/g) || []).length === 2, "histogram renders 2 columns");
chk(histHtml.includes("is-neg"), "histogram marks negative bin");
chk(histHtml.includes("height:150px"), "histogram scales tallest bar: " + histHtml);

// ---------- tabs & demo banner ----------
const tabs = Lab.renderTabs("whatif");
chk((tabs.match(/data-lab-tab=/g) || []).length === 7, "renderTabs 7 links");
chk(tabs.includes('href="#whatif" data-lab-tab="whatif" class="on" aria-current="page"'), "renderTabs active tab");
chk(tabs.includes("Калькулятор сделки") && tabs.includes("Форвард-кривая"), "renderTabs labels");

// ---------- calc render ----------
const calcHtml = Lab.renderCalc(calc, { demo: true, inputs: Lab.CALC_DEFAULTS });
noJunk(calcHtml, "renderCalc");
noHonesty(calcHtml, "renderCalc");
chk(calcHtml.includes("Калькулятор сделки"), "calc title");
chk(calcHtml.includes("R-мультипликатор") && calcHtml.includes("2.50"), "calc shows R multiple");
chk(calcHtml.includes("Безубыточный winrate") && calcHtml.includes("28.9%"), "calc shows breakeven: " + (calcHtml.match(/28\.9%/) || [])[0]);
chk(calcHtml.includes("Риск, $") && calcHtml.includes("10.00"), "calc shows risk amount");
chk(calcHtml.includes("Позиция") && calcHtml.includes("950.00"), "calc shows position notional");
chk(calcHtml.includes("демо-данные") && calcHtml.includes(Lab.DEMO_BANNER_TEXT), "calc demo banner");
chk(calcHtml.includes('data-lab-form="calc"') && calcHtml.includes('id="labCalcSymbol"'), "calc form fields");
const liveCalc = clone(calc);
liveCalc.costs_measured = true;
liveCalc.costs_source = "measured:crypto";
liveCalc.warnings = ["Стоп слишком близко к входу"];
liveCalc.notes = "Издержки измеренные.";
const liveCalcHtml = Lab.renderCalc(liveCalc, { inputs: Lab.CALC_DEFAULTS });
chk(liveCalcHtml.includes("измеренные") && liveCalcHtml.includes("measured:crypto"), "calc live costs badge");
chk(liveCalcHtml.includes("Стоп слишком близко к входу"), "calc warnings rendered");
chk(liveCalcHtml.includes("Издержки измеренные."), "calc notes rendered");
chk(!liveCalcHtml.includes(Lab.DEMO_BANNER_TEXT), "calc live has no demo banner");
const calcErr = Lab.renderCalc(null, { error: "Стоп не может равняться входу" });
chk(calcErr.includes("Стоп не может равняться входу") && !calcErr.includes('class="panel-head"') === false, "calc validation error shown");
noJunk(calcErr, "renderCalc error");

// ---------- whatif render ----------
const wf = Lab.demoWhatif({ rule: "orb_m15", symbol: "BTCUSD", session: "london", vol: "mid", regime: "trend_up", tf: "15m", source: "backtest" });
const wfHtml = Lab.renderWhatif(wf, { demo: true, filters: wf.filters });
noJunk(wfHtml, "renderWhatif");
noHonesty(wfHtml, "renderWhatif");
chk(wfHtml.includes("Что если") && wfHtml.includes("Метрики выборки"), "whatif titles");
chk(wfHtml.includes("Средний R net") && wfHtml.includes("+0.08R"), "whatif avg_r_net");
chk(wfHtml.includes("OOS") && wfHtml.includes("27"), "whatif OOS");
chk(wfHtml.includes("CI low (95%)") && wfHtml.includes("Вердикт"), "whatif CI + verdict");
chk(wfHtml.includes("Проверено комбинаций") && wfHtml.includes("64"), "whatif multiple testing warning");
chk(wfHtml.includes("<svg") && wfHtml.includes("<polyline"), "whatif equity sparkline");
chk(wfHtml.includes("в журнале 4") && wfHtml.includes("сигналов"), "whatif journal count aside");
chk(wfHtml.includes('data-lab-auto="whatif"'), "whatif selects auto-submit");
chk(wfHtml.includes('<option value="backtest" selected>'), "whatif source selected");
chk(wfHtml.includes("Лондон") && wfHtml.includes("тренд вверх"), "whatif slice labels");
chk(wfHtml.includes("демо-данные"), "whatif demo badge");
const wfEmpty = clone(wf);
wfEmpty.matched = { n: 0, hit: null, avg_r_gross: null, avg_r_net: null, total_r_net: null, max_dd_r: null, oos_n: 0, oos_avg_r_net: null, verdict: "insufficient", ci_low: null };
const wfEmptyHtml = Lab.renderWhatif(wfEmpty, { filters: wf.filters });
noJunk(wfEmptyHtml, "renderWhatif empty");
chk(wfEmptyHtml.includes("Нет закрытых сигналов"), "whatif empty matched state");
chk(wfEmptyHtml.includes('data-lab-form="whatif"'), "whatif form stays on empty");
const wfBare = Lab.renderWhatif({}, {});
noJunk(wfBare, "renderWhatif bare");
chk(wfBare.includes("Что если"), "whatif bare renders head");

// ---------- heatmap render ----------
const hmHtml = Lab.renderHeatmap(clone(Lab.DEMO.heatmap), { demo: true, filters: { rule: "orb_m15", symbol: "BTCUSD" } });
noJunk(hmHtml, "renderHeatmap");
noHonesty(hmHtml, "renderHeatmap");
chk((hmHtml.match(/class="lab-heat-cell/g) || []).length === 31, "heatmap 24 hour + 7 dow cells");
chk((hmHtml.match(/data-heat="hours"/g) || []).length === 1, "heatmap hours block");
chk(hmHtml.includes("Пн") && hmHtml.includes("Вс"), "heatmap dow labels");
chk(hmHtml.includes("rgba(61,220,132") && hmHtml.includes("rgba(255,59,48"), "heatmap colored cells");
chk(hmHtml.includes("+0.27R") && hmHtml.includes("56% · n=36"), "heatmap cell values");
chk(hmHtml.includes("демо-данные"), "heatmap demo badge");
const hmPartial = { rows: [{ hour: 7, n: 10, hit: 0.5, avg_r_net: 0.2 }], dow: [{ dow: 1, n: 10, hit: 0.5, avg_r_net: 0.2 }], note: "тест" };
const hmPartialHtml = Lab.renderHeatmap(hmPartial, {});
chk((hmPartialHtml.match(/class="lab-heat-cell/g) || []).length === 31, "heatmap pads missing hours");
chk((hmPartialHtml.match(/is-empty/g) || []).length >= 28, "heatmap marks empty cells");
noJunk(hmPartialHtml, "renderHeatmap partial");
const hmEmptyHtml = Lab.renderHeatmap({ rows: [], dow: [] }, {});
chk(hmEmptyHtml.includes("Нет данных для карты"), "heatmap empty state");

// ---------- regime render ----------
const rgHtml = Lab.renderRegime(clone(Lab.DEMO.regime), { demo: true });
noJunk(rgHtml, "renderRegime");
noHonesty(rgHtml, "renderRegime");
chk(rgHtml.includes("Режим рынка") && rgHtml.includes("Risk-on / risk-off"), "regime titles");
chk(rgHtml.includes("58") && rgHtml.includes("умеренный risk-on"), "regime gauge score/label");
chk(rgHtml.includes("VIX") && rgHtml.includes("DXY") && rgHtml.includes("US10Y") && rgHtml.includes("XAU") && rgHtml.includes("BTC"), "regime macro cards");
chk(rgHtml.includes("BTC/USDT") && rgHtml.includes("95") && rgHtml.includes("тренд вверх"), "regime symbol table");
chk(rgHtml.includes("ATR%") && rgHtml.includes("Перцентиль"), "regime table columns");
chk(rgHtml.includes("lab-corr") && rgHtml.includes("0.82") && rgHtml.includes("Окно: 30d · ТФ: H1"), "regime correlations");
chk(rgHtml.includes("снимок"), "regime as_of");
chk(rgHtml.includes("демо-данные"), "regime demo badge");
const rgPartial = clone(Lab.DEMO.regime);
rgPartial.macro[0] = { key: "VIX", label: "VIX", value: null, chg_1d_pct: null, note: "тикер недоступен" };
rgPartial.warnings = ["DXY: нет данных"];
rgPartial.sources[0].stale = true;
rgPartial.sources[0].age_sec = 7200;
const rgPartialHtml = Lab.renderRegime(rgPartial, {});
noJunk(rgPartialHtml, "renderRegime partial");
chk(rgPartialHtml.includes("тикер недоступен") && rgPartialHtml.includes("DXY: нет данных"), "regime missing macro + warnings");
chk(rgPartialHtml.includes("устарело"), "regime stale marker");
const rgEmptyHtml = Lab.renderRegime({}, {});
chk(rgEmptyHtml.includes("Данных о режиме пока нет"), "regime empty state");
noJunk(rgEmptyHtml, "renderRegime empty");

// ---------- monte carlo render ----------
const mcHtml = Lab.renderMontecarlo(mc1, { demo: true, inputs: Lab.MC_DEFAULTS });
noJunk(mcHtml, "renderMontecarlo");
noHonesty(mcHtml, "renderMontecarlo");
chk(mcHtml.includes("Монте-Карло") && mcHtml.includes('data-lab-form="montecarlo"'), "mc title + form");
chk(mcHtml.includes("Медиана R") && mcHtml.includes("Среднее R"), "mc stats KPIs");
chk(mcHtml.includes("P(профит)") && mcHtml.includes("P(DD &gt; 10%)") && mcHtml.includes("P(руина)"), "mc probability KPIs");
chk((mcHtml.match(/lab-hist-col/g) || []).length === 12, "mc histogram 12 bars");
chk(mcHtml.includes("демо-данные") && mcHtml.includes(Lab.DEMO_BANNER_TEXT), "mc demo banner");
chk(mcHtml.includes('id="labMcWinrate"') && mcHtml.includes('id="labMcSeed"'), "mc form fields");
const mcErrHtml = Lab.renderMontecarlo(null, { error: "Winrate должен быть от 0 до 100%" });
chk(mcErrHtml.includes("Winrate должен быть от 0 до 100%"), "mc validation error shown");
noJunk(mcErrHtml, "renderMontecarlo error");

// ---------- forward render ----------
const fwHtml = Lab.renderForward(clone(Lab.DEMO.forwardCurve), { demo: true });
noJunk(fwHtml, "renderForward");
noHonesty(fwHtml, "renderForward");
chk(fwHtml.includes("Форвард-кривая") && fwHtml.includes("Сводка"), "forward titles");
chk(fwHtml.includes("Закрыто") && fwHtml.includes("Открыто") && fwHtml.includes("Итог R"), "forward KPIs");
chk(fwHtml.includes("до стопа") && fwHtml.includes("0.72R") && fwHtml.includes("1.85R"), "forward open distances in R");
chk(fwHtml.includes("orb_m15") && fwHtml.includes("BTC/USDT"), "forward open position card");
chk(fwHtml.includes("lab-open-bar-target"), "forward open progress bar");
chk(fwHtml.includes("Средний R бэктеста") && fwHtml.includes("0.08R"), "forward backtest comparison");
chk(fwHtml.includes("Выборка меньше 30"), "forward small sample caveat");
chk(fwHtml.includes("<svg") && fwHtml.includes("<polyline"), "forward equity sparkline");
chk(fwHtml.includes("демо-данные"), "forward demo badge");
const fwEmpty = Lab.renderForward({ summary: { n_closed: 0, total_r: 0, max_dd_r: 0, n_open: 0 }, closed: [], open: [], equity: [] }, {});
noJunk(fwEmpty, "renderForward empty");
chk(fwEmpty.includes("Открытых форвард-позиций нет") && fwEmpty.includes("Закрытых форвард-сигналов ещё нет"), "forward empty lists");
chk(fwEmpty.includes("lab-spark-empty"), "forward empty sparkline");
const fwBare = Lab.renderForward({}, {});
chk(fwBare.includes("Форвард-данных пока нет"), "forward bare state");

// ---------- diag render ----------
const dgHtml = Lab.renderDiag(clone(Lab.DEMO.diag), { demo: true });
noJunk(dgHtml, "renderDiag");
noHonesty(dgHtml, "renderDiag");
chk(dgHtml.includes("Диагностика") && dgHtml.includes("время сервера"), "diag title");
chk(dgHtml.includes("жив") && dgHtml.includes("настроен"), "diag forward alive + notify");
chk(dgHtml.includes("измеренные") && dgHtml.includes("config/costs_measured.json"), "diag costs");
chk(dgHtml.includes("kraken") && dgHtml.includes("yahoo"), "diag sources table");
chk(dgHtml.includes("var/desk_predictions.jsonl"), "diag journal file");
chk(dgHtml.includes("демо-данные"), "diag demo badge");
const dgBad = clone(Lab.DEMO.diag);
dgBad.forward.alive = false;
dgBad.notify.configured = false;
dgBad.sources[0].stale = true;
const dgBadHtml = Lab.renderDiag(dgBad, {});
noJunk(dgBadHtml, "renderDiag bad");
chk(dgBadHtml.includes("Форвард-цикл не активен"), "diag dead forward warning");
chk(dgBadHtml.includes("Telegram-уведомления не настроены"), "diag notify warning");
chk(dgBadHtml.includes("Устаревшие источники: BTCUSD"), "diag stale warning");
const dgEmpty = Lab.renderDiag({}, {});
chk(dgEmpty.includes("Нет данных диагностики"), "diag empty state");

// ---------- dispatcher / error / loading ----------
chk(Lab.renderSection("calc", calc, { demo: true, inputs: Lab.CALC_DEFAULTS }).includes("Калькулятор сделки"), "renderSection calc");
chk(Lab.renderSection("diag", clone(Lab.DEMO.diag), {}).includes("Диагностика"), "renderSection diag");
const errHtml = Lab.renderError("regime", "сеть недоступна");
noJunk(errHtml, "renderError");
chk(errHtml.includes("Не удалось получить данные") && errHtml.includes("сеть недоступна") && errHtml.includes('data-action="retry"'), "renderError retry block");
const loadHtml = Lab.renderLoading("whatif");
chk(loadHtml.includes("Что если") && loadHtml.includes("ld-skeleton"), "renderLoading skeleton");

// ---------- static files ----------
const labHtml = readFileSync(path.join(ROOT, "web", "desk", "lab.html"), "utf8");
const labCss = readFileSync(path.join(ROOT, "web", "desk", "lab.css"), "utf8");
const labJs = readFileSync(path.join(ROOT, "web", "desk", "lab.js"), "utf8");
const indexHtml = readFileSync(path.join(ROOT, "web", "desk", "index.html"), "utf8");
chk(labHtml.includes('href="/app.css"') && labHtml.includes('href="/lab.css"'), "lab.html loads app.css + lab.css");
chk(labHtml.includes('src="/js/core.js"') && labHtml.includes('src="/js/ui.js"') && labHtml.includes('src="/lab.js"'), "lab.html loads core/ui/lab scripts");
chk(labHtml.includes("← К терминалу") && labHtml.includes('href="/"'), "lab.html back link to terminal");
chk(labHtml.includes("Лаборатория") && labHtml.includes("тест"), "lab.html title + test badge");
chk(!/честн/i.test(labHtml) && !/честн/i.test(labCss) && !/честн/i.test(labJs), "no word «честность» in lab files");
chk(labCss.includes("--good") || labCss.includes("rgba(61,220,132"), "lab.css reuses palette");
chk(indexHtml.includes('href="/lab"') && indexHtml.includes("Лаборатория") && indexHtml.includes("тест"), "index.html has lab link with test badge");
const navKeys = [...indexHtml.matchAll(/data-nav="([a-z]+)"/g)].map((m) => m[1]);
chk(navKeys.join(",") === "now,instrument,journal,trainer,check,risk,settings", "index.html keeps 7 data-nav tabs: " + navKeys.join(","));
chk(!/честн/i.test(indexHtml), "index.html no «честность»");

if (failures.length) {
  console.error("FAIL (" + failures.length + "):");
  for (const f of failures) console.error(" - " + f);
  process.exit(1);
}
console.log("lab.mjs: all checks passed");
