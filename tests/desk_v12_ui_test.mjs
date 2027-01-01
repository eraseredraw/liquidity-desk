// UI checks for the HOME-17 audit delta v1.2:
// source badges & immutable notes, journal pagination, risk meter + ramp.stats,
// check calibration/Max DD/Russian enums, training banners, backtest/forward split.
import { readFileSync } from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");
const JS = ["core.js", "ui.js", "views-now.js", "views-instrument.js", "views-journal.js",
  "views-trainer.js", "views-check.js", "views-risk.js", "views-settings.js"];
const fixture = (name) => JSON.parse(readFileSync(path.join(ROOT, "web", "desk", "fixtures", name), "utf8"));
const clone = (v) => JSON.parse(JSON.stringify(v));

const nowFx = fixture("now.json");
const healthFx = fixture("health.json");
const signalsFx = fixture("signals.json");
const accuracyFx = fixture("accuracy.json");
const rulebookFx = fixture("rulebook.json");
const honestyFx = fixture("validation.json");
const riskFx = fixture("risk.json");
const rampFx = fixture("ramp.json");
const rampEmptyFx = fixture("ramp_empty.json");
const settingsFx = fixture("settings.json");
const instFx = fixture("instrument_BTCUSD.json");
const forwardFx = fixture("forward.json");
const replayStatsFx = fixture("replay_stats.json");
const NOW_MS = Date.parse("2027-01-01T10:00:00Z");

function loadPure() {
  const sandbox = { console, Date, Math, JSON, Number, String, isFinite, setTimeout, clearTimeout };
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  for (const f of JS) {
    vm.runInContext(readFileSync(path.join(ROOT, "web", "desk", "js", f), "utf8"), sandbox, { filename: f });
  }
  return sandbox.LD;
}
const LD = loadPure();
const U = LD.ui;

const failures = [];
const chk = (ok, msg) => { if (!ok) failures.push(msg); };
const noJunk = (html, label) => chk(!/undefined|NaN|\[object Object\]/.test(html), "undefined/NaN in " + label);
const norm = (v) => String(v).replace(/\u00A0/g, " ");
const textOf = (html) => norm(html).replace(/<[^>]+>/g, " ");
const cleanHealth = () => {
  const h = clone(healthFx);
  h.data.sources.forEach((s) => { s.age_sec = 60; s.stale = false; });
  h.data.stale = false;
  return h;
};
const cleanNow = () => {
  const n = clone(nowFx);
  n.instruments.forEach((i) => {
    if (i.symbol === "ETHUSD") { i.stale = false; i.data_age_sec = 120; }
    if (i.symbol === "USDJPY") { i.stale = false; i.price = 150.123; i.change_24h_pct = 0.12; i.data_age_sec = 120; }
  });
  return n;
};
const journalState = (over) => Object.assign({
  items: clone(signalsFx.items), total: signalsFx.total,
  filters: LD.views.journal.defaultFilters(), expanded: {}, nowMs: NOW_MS
}, over || {});
const nowState = (over) => Object.assign({
  now: cleanNow(), health: cleanHealth(), honesty: honestyFx, risk: riskFx,
  closed: signalsFx.items.filter((s) => LD.isClosedStatus(s.status)),
  forward: clone(forwardFx), filter: "all", query: "", sort: { key: "default", dir: "asc" }, nowMs: NOW_MS
}, over || {});
const checkState = (over) => Object.assign({
  accuracy: clone(accuracyFx), rulebook: clone(rulebookFx), honesty: clone(honestyFx),
  forward: clone(forwardFx), closed: [], nowMs: NOW_MS
}, over || {});

// ======================= 1. source badges & immutable notes =======================
{
  const live = signalsFx.items.find((s) => s.source === "live");
  const fwd = signalsFx.items.find((s) => s.source === "forward");
  const bt = signalsFx.items.find((s) => s.source === "backtest");
  const paper = signalsFx.items.find((s) => s.source === "paper");
  chk(!!live && !!fwd && !!bt && !!paper, "fixture carries live/forward/backtest/paper sources");

  const briefLive = U.briefHtml(live, { immutable: true, outcome: true });
  const briefFwd = U.briefHtml(fwd, { immutable: true, outcome: true });
  const briefBt = U.briefHtml(bt, { immutable: true, outcome: true });
  const briefPaper = U.briefHtml(paper, { immutable: true, outcome: true });
  noJunk(briefLive + briefFwd + briefBt + briefPaper, "briefs");
  chk(briefLive.includes(">живой<") && briefLive.includes("запись зафиксирована до исхода, не редактируется"), "brief: live badge + fixed-before-outcome note");
  chk(briefFwd.includes(">форвард<") && briefFwd.includes("запись зафиксирована до исхода, не редактируется"), "brief: forward badge + fixed-before-outcome note");
  chk(briefBt.includes(">бэктест<") && !briefBt.includes("запись зафиксирована до исхода") && briefBt.includes("исторический бэктест: запись создана бэкфиллом по прошлым барам"), "brief: backtest badge + backfill note (no fixed-before-outcome)");
  chk(briefPaper.includes(">бумажный<") && !briefPaper.includes("запись зафиксирована до исхода") && briefPaper.includes("запись журнала, не редактируется"), "brief: paper badge + journal note");
  chk(briefLive.includes("Статистика (бэктест)") && briefFwd.includes("Статистика (бэктест)"), "brief: stats labeled as backtest");
  chk(U.briefHtml(Object.assign({}, bt, { source: undefined }), { immutable: true }).includes("запись журнала, не редактируется"), "brief: missing source does not claim fixed-before-outcome");

  // journal table badges
  const jHtml = LD.views.journal.render(journalState());
  noJunk(jHtml, "journal v12");
  chk(jHtml.includes(">живой<") && jHtml.includes(">форвард<") && jHtml.includes(">бумажный<") && jHtml.includes(">бэктест<"), "journal: source badges in setup cells");
  chk(jHtml.includes(">До исхода<") && !jHtml.includes(">Источник<"), "journal: source badge does not add a column");

  // now: source badge in signal card + row, stats labeled as backtest
  const fwdSig = Object.assign({}, fwd, { status: "triggered" });
  const nowSt = nowState({ now: Object.assign(cleanNow(), { active_signals: [fwdSig] }) });
  const nowHtml = LD.views.now.render(nowSt);
  noJunk(nowHtml, "now v12");
  chk(nowHtml.includes(">форвард<") && nowHtml.includes("Статистика (бэктест)"), "now: signal card/row show forward badge and backtest-labeled stats");
  const rowSig = cleanNow();
  rowSig.instruments[0].last_signal = Object.assign({}, rowSig.instruments[0].last_signal, { source: "forward" });
  const rowHtml = LD.views.now.render(nowState({ now: rowSig }));
  chk(rowHtml.includes(">форвард<") && rowHtml.includes("Статистика (бэктест)"), "now: instrument row shows source badge and backtest stats label");

  // instrument: plan aside badge, signals table source column, stats title
  const instData = clone(instFx);
  instData.signals[0].source = "forward";
  const instHtml = LD.views.instrument.render({ symbol: "BTCUSD", data: instData, accuracy: clone(accuracyFx), risk: riskFx, nowMs: NOW_MS });
  noJunk(instHtml, "instrument v12");
  chk(instHtml.includes(">Источник<") && instHtml.includes(">форвард<") && instHtml.includes(">бумажный<"), "instrument: signals table source column");
  chk(instHtml.includes("Статистика сетапа (бэктест)"), "instrument: stats panel labeled as backtest");
  chk(norm(instHtml).includes("+0.14R…+0.28R") && norm(instHtml).includes("OOS avg R"), "instrument: stats panel shows avg_r CI and oos_avg_r from accuracy group");
}

// ======================= 2. journal pagination =======================
{
  const html = LD.views.journal.render(journalState({ total: 7157 }));
  noJunk(html, "journal paginated");
  chk(norm(html).includes("показано 12 из 7157"), "journal: «показано N из M» counter");
  chk(norm(html).includes("загружено 12 из 7157") && html.includes('data-action="journal-more"') && html.includes("Показать ещё"), "journal: «показать ещё» button with loaded counter");
  chk(!html.includes("синхронизация задерживается"), "journal: old sync-delay banner removed");
  chk(!html.includes('data-action="journal-more"') || !html.includes("Загружаю…"), "journal: not loading state by default");

  const filtered = LD.views.journal.render(journalState({ total: 7157, filters: Object.assign({}, LD.views.journal.defaultFilters(), { status: "closed_tp" }) }));
  chk(norm(filtered).includes("показано 3 из 7157") && norm(filtered).includes("загружено 12 из 7157"), "journal: filtered shown vs loaded counters");

  const complete = LD.views.journal.render(journalState({ total: 12 }));
  chk(!complete.includes('data-action="journal-more"') && norm(complete).includes("показано 12 из 12"), "journal: no more button when all loaded");

  const loading = LD.views.journal.render(journalState({ total: 7157, loadingMore: true }));
  chk(loading.includes("Загружаю…") && loading.includes("disabled"), "journal: loadingMore disables button");
  const err = LD.views.journal.render(journalState({ total: 7157, errorMore: { message: "HTTP 500" } }));
  chk(err.includes("Не удалось загрузить следующую порцию: HTTP 500") && err.includes("Повторить"), "journal: errorMore banner with retry");
}

// ======================= 3. risk meter + ramp.stats =======================
{
  const form = { equity: 1000, riskPct: 0.5, dailyLimitPct: 2, maxPositions: 3 };
  const calc = { symbol: "BTCUSD", entry: 87350, stop: 87100, target: 87800, riskPct: 0.5, equity: 1000 };
  const rHtml = (risk, ramp) => LD.views.risk.render({ risk, ramp: ramp || clone(rampFx), settings: settingsFx, form, calc, nowMs: NOW_MS });

  // audit case: positive realized PnL must not consume the daily limit
  const pos = clone(riskFx);
  pos.today = { realized_r: 3.1616, open_risk_r: 0.5, remaining_daily_r: 4, trades_closed: 4 };
  const posHtml = rHtml(pos);
  noJunk(posHtml, "risk positive");
  chk(posHtml.includes("использовано 13% дневного лимита (0.50 из 4.00R)") && posHtml.includes("width:12.5%"), "risk: positive PnL → only open risk counts");
  chk(!posHtml.includes("Дневной лимит достигнут"), "risk: positive PnL not blocked");
  chk(posHtml.includes("положительный PnL не увеличивает использование"), "risk: formula hint rendered");

  const neg = clone(riskFx);
  neg.today = { realized_r: -1, open_risk_r: 0.5, remaining_daily_r: 3, trades_closed: 1 };
  const negHtml = rHtml(neg);
  chk(negHtml.includes("использовано 38% дневного лимита (1.50 из 4.00R)"), "risk: realized loss + open risk");

  const blocked = clone(riskFx);
  blocked.today = { realized_r: -4, open_risk_r: 0, remaining_daily_r: 0, trades_closed: 3 };
  const blockedHtml = rHtml(blocked);
  chk(blockedHtml.includes("использовано 100% дневного лимита (4.00 из 4.00R)") && blockedHtml.includes("Дневной лимит достигнут: новые входы заблокированы до завтра."), "risk: daily limit reached");

  const overOpen = clone(riskFx);
  overOpen.today = { realized_r: 0, open_risk_r: 5, remaining_daily_r: 0, trades_closed: 0 };
  chk(rHtml(overOpen).includes("Открытый риск превышает дневной лимит: новые входы заблокированы."), "risk: open risk over limit warning");

  // ramp.stats block
  const rampHtml = rHtml(clone(riskFx));
  const rn = norm(rampHtml);
  chk(rn.includes("Статистика replay разгона") && rn.includes("7 000") && rn.includes("21.0%") && rn.includes("−0.21R") && rn.includes("31.0%"), "risk: ramp.stats n/ramp_rate/avg_r/positive_risk_share");
  chk(rn.includes("не торговать") && rampHtml.includes("Разгон лота: исторический replay без края (вердикт «не торговать») — не торговать по этому блоку."), "risk: ramp no_edge verdict + explicit warning");
  chk(rn.includes("расчётный replay, BE/аддоны fail-closed") && rn.includes("медиана −1.00R"), "risk: ramp stats caveat/hints");
  const noStatsRamp = clone(rampFx);
  delete noStatsRamp.stats;
  const noStatsHtml = rHtml(clone(riskFx), noStatsRamp);
  noJunk(noStatsHtml, "risk ramp without stats");
  chk(!noStatsHtml.includes("Статистика replay разгона") && noStatsHtml.includes("Разгон лота / положительный риск"), "risk: ramp.stats absent → block omitted without breaking panel");
  const goodRamp = clone(rampFx);
  goodRamp.stats = Object.assign({}, goodRamp.stats, { verdict: "active", avg_r: 0.12 });
  const goodHtml = rHtml(clone(riskFx), goodRamp);
  chk(goodHtml.includes("можно торговать") && !goodHtml.includes("исторический replay без края"), "risk: positive ramp stats no no_edge warning");
}

// ======================= 4. check: calibration, Max DD, CI, Russian enums =======================
{
  const html = LD.views.check.render(checkState());
  noJunk(html, "check v12");
  const txt = textOf(html);
  chk(!/\b(active|probation|insufficient|no_edge|retired)\b/.test(txt), "check: no English verdict enums in text: " + (txt.match(/\b(active|probation|insufficient|no_edge|retired)\b/) || [])[0]);
  chk(html.includes("Track record сетапов (бэктест)") && html.includes("Правила (rulebook, бэктест)"), "check: backtest blocks labeled");
  chk(html.includes("источник: бэктест") && html.includes(">бэктест<") === false, "check: accuracy source note");
  chk(html.includes("можно торговать") && html.includes("предварительно") && html.includes("не торговать"), "check: Russian verdict labels");
  chk(norm(html).includes("+0.21R") && norm(html).includes("+0.14R…+0.28R") && norm(html).includes("+0.19R"), "check: avg_r with 95% CI and oos_avg_r");
  chk(html.includes("Max DD серии") && norm(html).includes("−3.40R"), "check: Max DD from accuracy.groups[].max_dd_r");

  // calibration: validation schema (strong/weak) and legacy schema
  chk(html.includes("orb_m15 · BTC/USDT · 15m") && html.includes("65%") && html.includes("51%") && html.includes("+14 п.п.") && html.includes("калибровка есть"), "check: calibration strong/weak from validation");
  chk(html.includes("d1_breakout · EUR/USD · 1d") && html.includes("38%") && html.includes("45%") && html.includes("−7 п.п.") && html.includes("калибровки нет"), "check: calibration weak group");
  chk(html.includes("сильные сигналы чаще доходят до цели") && html.includes("сильные сигналы хуже слабых"), "check: calibration notes");
  const legacy = clone(honestyFx);
  legacy.calibration = [{ bucket: "сильные", n: 30, claimed: 0.65, actual: 0.58 }];
  const legacyHtml = LD.views.check.render(checkState({ honesty: legacy }));
  chk(legacyHtml.includes("сильные") && legacyHtml.includes("65%") && legacyHtml.includes("58%") && legacyHtml.includes("−7 п.п."), "check: calibration legacy bucket schema");
  const noCal = clone(honestyFx);
  noCal.calibration = null;
  chk(LD.views.check.render(checkState({ honesty: noCal })).includes("Калибровка: нет данных"), "check: calibration missing → honest hint");
  const singleCal = clone(honestyFx);
  singleCal.calibration = { rule_id: "orb_m15", symbol: "BTCUSD", tf: "15m", n: 40, strong_n: 20, weak_n: 20, strong_hit_rate: 0.6, weak_hit_rate: 0.5, calibrated: true };
  chk(LD.views.check.render(checkState({ honesty: singleCal })).includes("калибровка есть"), "check: calibration object accepted");

  // data health and gates in Russian
  chk(html.includes("есть предупреждения") && html.includes("предупреждение") && !/>warn</.test(html), "check: health warnings in Russian");
  const gates = clone(honestyFx);
  gates.gates = [{ name: "backtest-audit", status: "pass", checked_at_utc: "2027-01-01T03:00:00Z" }, { name: "lookahead-audit", status: "fail", checked_at_utc: "2027-01-01T03:05:00Z" }];
  const gatesHtml = LD.views.check.render(checkState({ honesty: gates }));
  chk(gatesHtml.includes("пройден") && gatesHtml.includes("не пройден") && !/>pass</.test(gatesHtml) && !/>fail</.test(gatesHtml), "check: gates in Russian");

  // rulebook statuses in Russian
  const rb = clone(rulebookFx);
  rb.rules.forEach((r, i) => { r.status = ["active", "probation", "retired", "no_edge"][i % 4]; });
  const rbHtml = LD.views.check.render(checkState({ rulebook: rb }));
  chk(rbHtml.includes("активно") && rbHtml.includes("на испытании") && rbHtml.includes("выведено") && rbHtml.includes("не торговать"), "check: rulebook statuses in Russian");
  chk(!/>probation</.test(rbHtml) && !/>retired</.test(rbHtml) && !/>no_edge</.test(rbHtml) && !/>active</.test(rbHtml), "check: rulebook has no raw English badges");

  // forward block stays separate and Russian
  const fwdHtml = LD.views.check.forwardSection({ forward: clone(forwardFx) });
  chk(fwdHtml.includes('id="forward"') && textOf(fwdHtml).includes("предварительно") && textOf(fwdHtml).includes("мало данных") && textOf(fwdHtml).includes("не торговать"), "forward: block separate, verdict badges in Russian");
  chk(!/\b(active|probation|insufficient|no_edge|retired)\b/.test(textOf(fwdHtml)), "forward: no English enums");

  // verdict board in Russian
  chk(LD.views.check.render(checkState()).includes("Сводка проверки: есть оговорки"), "check: verdict board in Russian");
}

// ======================= 5. training banners =======================
{
  const train = { active: true, session_id: "rps_train_1", cursor_bar_utc: "2026-12-29T13:45:00Z" };

  const nowTop = cleanNow();
  nowTop.training = train;
  const nowHtml = LD.views.now.render(nowState({ now: nowTop }));
  noJunk(nowHtml, "now training");
  chk(nowHtml.includes("Тренировка: данные обрезаны по курсору") && norm(nowHtml).includes("до 29.12 16:45 MSK") && nowHtml.includes("rps_train_1"), "now: training banner from top-level training");

  const nowPer = cleanNow();
  nowPer.instruments[2].training = train;
  const nowPerHtml = LD.views.now.render(nowState({ now: nowPer }));
  chk(nowPerHtml.includes("Тренировка: данные обрезаны по курсору"), "now: training banner from per-instrument training");

  const nowOff = cleanNow();
  nowOff.training = { active: false, session_id: "x" };
  chk(!LD.views.now.render(nowState({ now: nowOff })).includes("Тренировка: данные обрезаны по курсору"), "now: inactive training → no banner");

  const inst = clone(instFx);
  inst.training = train;
  const instHtml = LD.views.instrument.render({ symbol: "BTCUSD", data: inst, accuracy: clone(accuracyFx), risk: riskFx, nowMs: NOW_MS });
  noJunk(instHtml, "instrument training");
  chk(instHtml.includes("Тренировка: данные обрезаны по курсору") && instHtml.includes("rps_train_1"), "instrument: training banner");
  const instOff = clone(instFx);
  instOff.training = { active: false };
  chk(!LD.views.instrument.render({ symbol: "BTCUSD", data: instOff, accuracy: clone(accuracyFx), risk: riskFx, nowMs: NOW_MS }).includes("Тренировка: данные обрезаны по курсору"), "instrument: inactive training → no banner");

  const jHtml = LD.views.journal.render(journalState({ training: train }));
  chk(jHtml.includes("Тренировка: данные обрезаны по курсору") && norm(jHtml).includes("29.12 16:45 MSK"), "journal: training banner");
  chk(!LD.views.journal.render(journalState()).includes("Тренировка: данные обрезаны по курсору"), "journal: no training banner when inactive");
}

// ======================= 6. app: pagination, training, source=backtest =======================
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
    readyState: "complete", activeElement: null,
    documentElement: makeEl("html"), body: makeEl("body"), title: "",
    getElementById(id) { if (!elements.has(id)) elements.set(id, makeEl(id)); return elements.get(id); },
    querySelector() { return null; }, querySelectorAll() { return []; },
    createElement(tag) { return makeEl(tag); },
    addEventListener(name, fn) { (handlers[name] = handlers[name] || []).push(fn); },
    dispatch(name, ev) { (handlers[name] || []).forEach((fn) => fn(ev)); }
  };
  const extraItem = Object.assign({}, clone(signalsFx.items[0]), { id: "sig_page2_1", source: "backtest", status: "watching", outcome: null });
  const train = { active: true, session_id: "rps_live_train", cursor_bar_utc: "2026-12-29T13:45:00Z" };
  const routes = {
    "/api/desk/now": Object.assign(cleanNow(), { training: train }),
    "/api/desk/health": cleanHealth(),
    "/api/desk/signals?status=closed_tp,closed_sl,closed_timeout,closed_invalidated&limit=5": { items: signalsFx.items.filter((s) => LD.isClosedStatus(s.status)) },
    "/api/desk/signals?limit=200&offset=0": Object.assign(clone(signalsFx), { total: 25, training: train }),
    "/api/desk/signals?limit=200&offset=12": { items: [extraItem], total: 25 },
    "/api/desk/accuracy?source=backtest": clone(accuracyFx),
    "/api/desk/accuracy?symbol=BTCUSD&source=backtest": clone(accuracyFx),
    "/api/desk/rulebook": clone(rulebookFx),
    "/api/desk/validation": clone(honestyFx),
    "/api/desk/risk": clone(riskFx),
    "/api/desk/ramp": clone(rampFx),
    "/api/desk/settings": clone(settingsFx),
    "/api/desk/forward": clone(forwardFx),
    "/api/desk/instruments/BTCUSD": Object.assign(clone(instFx), { training: train })
  };
  const calls = [];
  let failMore = false;
  const fetchMock = async (url, opts) => {
    const method = (opts && opts.method) || "GET";
    calls.push({ url: String(url), method, body: opts && opts.body ? JSON.parse(opts.body) : null });
    const key = String(url);
    if (method === "GET" && key === "/api/desk/signals?limit=200&offset=12" && failMore) {
      return { ok: false, status: 500, json: async () => ({ error: { code: "boom", message: "HTTP 500" } }) };
    }
    if (routes[key]) return { ok: true, status: 200, json: async () => clone(routes[key]) };
    return { ok: false, status: 404, json: async () => ({ error: { code: "not_found", message: "нет данных" } }) };
  };
  const store = new Map();
  const sandbox = {
    console, Date, Math, JSON, Number, String, isFinite, setTimeout, clearTimeout, AbortController,
    document, fetch: fetchMock, confirm: () => true,
    location: { hash: "#/now" },
    localStorage: { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)) },
    addEventListener() {}, removeEventListener() {},
    URL: { createObjectURL: () => "blob:x", revokeObjectURL() {} }, Blob: class {}
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  for (const f of JS.concat(["chart.js", "app.js"])) {
    vm.runInContext(readFileSync(path.join(ROOT, "web", "desk", "js", f), "utf8"), sandbox, { filename: f });
  }
  const tick = (ms) => new Promise((r) => setTimeout(r, ms || 40));
  const app = sandbox.LD.app;
  await tick(60);
  const view = () => String(elements.get("view").innerHTML || "");
  const nview = () => norm(view());

  chk(view().includes("Тренировка: данные обрезаны по курсору") && nview().includes("29.12 16:45 MSK") && view().includes("rps_live_train"), "app: now shows training banner from /now");

  sandbox.location.hash = "#/journal";
  app.onRouteChange();
  await tick(80);
  chk(calls.some((c) => c.url === "/api/desk/signals?limit=200&offset=0"), "app: journal first page offset=0");
  chk(nview().includes("показано 12 из 25") && nview().includes("загружено 12 из 25"), "app: journal counters");
  chk(view().includes("Тренировка: данные обрезаны по курсору") && view().includes("rps_live_train"), "app: journal training banner from signals response");
  chk(view().includes(">живой<") && view().includes(">форвард<") && view().includes(">бэктест<"), "app: journal source badges");

  failMore = true;
  app.handleAction("journal-more", { getAttribute: () => null });
  await tick(60);
  chk(nview().includes("Не удалось загрузить следующую порцию") && (view().match(/ld-row-expandable/g) || []).length === 12, "app: journal-more error keeps existing rows");
  failMore = false;
  app.handleAction("journal-more", { getAttribute: () => null });
  await tick(60);
  chk((view().match(/ld-row-expandable/g) || []).length === 13 && view().includes("sig_page2_1") && nview().includes("показано 13 из 25"), "app: journal-more appends page and updates counter");
  chk(!view().includes("синхронизация задерживается"), "app: no sync-delay banner");

  sandbox.location.hash = "#/instrument/btcusd";
  app.onRouteChange();
  await tick(100);
  chk(calls.some((c) => c.url === "/api/desk/accuracy?symbol=BTCUSD&source=backtest"), "app: instrument requests accuracy source=backtest");
  chk(view().includes("Тренировка: данные обрезаны по курсору") && view().includes("rps_live_train"), "app: instrument training banner");
  chk(view().includes("Статистика сетапа (бэктест)"), "app: instrument stats labeled backtest");

  sandbox.location.hash = "#/check";
  app.onRouteChange();
  await tick(100);
  chk(calls.some((c) => c.url === "/api/desk/accuracy?source=backtest"), "app: check requests accuracy source=backtest");
  chk(view().includes("Track record сетапов (бэктест)") && view().includes("калибровка есть") && view().includes("пройден") === false, "app: check renders backtest block and calibration");
  chk(!/\b(active|probation|insufficient|no_edge|retired)\b/.test(textOf(view())), "app: check text has no English enums");

  sandbox.location.hash = "#/risk";
  app.onRouteChange();
  await tick(100);
  chk(nview().includes("Статистика replay разгона") && nview().includes("7 000") && view().includes("Разбор") === false, "app: risk renders ramp.stats");
  chk(view().includes("Разгон лота: исторический replay без края"), "app: risk no_edge warning");
}

// ======================= 5. accuracy slices (session / volatility / regime) =======================
{
  const html = LD.views.check.render(checkState());
  noJunk(html, "check slices");
  chk(html.includes("Где правило работает") && html.includes('id="slicesPanel"'), "check: slices panel rendered");
  chk((html.match(/ld-slices-card/g) || []).length === 4, "check: slices cards only for active/probation groups");
  chk(html.includes("Лондон") && html.includes("Азия") && html.includes("Нью-Йорк") && html.includes("Тихоокеанский переход"), "check: session labels in Russian");
  chk(html.includes("62%") && html.includes("n=34") && html.includes("+0.21R"), "check: slice chip shows hit, n, avg R");
  chk(html.includes("мало данных (n=6)") && html.includes("мало данных (n=5)"), "check: low sample bucket → мало данных");
  chk(html.includes("Волатильность (ATR/цена)") && html.includes("Низкая") && html.includes("Средняя") && html.includes("Высокая"), "check: volatility slice labels");
  chk(html.includes("Режим рынка") && html.includes("Тренд вверх") && html.includes("Диапазон"), "check: regime slice labels when present");
  chk(html.includes("Волатильность — тертили ATR/цены внутри группы"), "check: slice basis hint");
  chk(!/честн/i.test(html), "check: slices no «честность»");
  const txt = textOf(html);
  chk(!/\b(active|probation|insufficient|no_edge|retired)\b/.test(txt), "check: slices text no English enums");

  // no_edge группа без срезов не выводит карточку срезов
  const onlyNoEdge = clone(accuracyFx);
  onlyNoEdge.groups = onlyNoEdge.groups.filter((g) => g.verdict === "no_edge");
  const noEdgeHtml = LD.views.check.render(checkState({ accuracy: onlyNoEdge }));
  chk(!noEdgeHtml.includes('id="slicesPanel"'), "check: no slices panel when no active/probation groups");

  // группа без поля slices не ломает рендер
  const noSlices = clone(accuracyFx);
  delete noSlices.groups[0].slices;
  const noSlicesHtml = LD.views.check.render(checkState({ accuracy: noSlices }));
  noJunk(noSlicesHtml, "check without slices field");
  chk(noSlicesHtml.includes("Где правило работает"), "check: other groups still render slices");

  // срез без low_sample (старый/частичный payload) → n<10 всё равно «мало данных»
  const oldBucket = { n: 7, hit: 0.4, avg_r_net: -0.1, oos_n: 2, oos_avg_r_net: -0.2 };
  const g2 = { rule_id: "r", symbol: "BTCUSD", tf: "15m", verdict: "active", slices: { by_session: { london: oldBucket } } };
  const partHtml = LD.slicesHtml(g2);
  chk(partHtml.includes("мало данных (n=7)") && !partHtml.includes("40%"), "slices: low_sample inferred from n<10");
  chk(LD.slicesHtml(Object.assign({}, g2, { verdict: "no_edge" })) === "", "slices: no_edge hidden by default");
  chk(LD.slicesHtml(Object.assign({}, g2, { verdict: "no_edge" }), { anyVerdict: true }).includes("мало данных"), "slices: anyVerdict option");

  // карточка инструмента: срезы в «Статистика сетапа»
  const instData = clone(instFx);
  const instHtml = LD.views.instrument.render({ symbol: "BTCUSD", data: instData, accuracy: clone(accuracyFx), risk: riskFx, nowMs: NOW_MS });
  noJunk(instHtml, "instrument slices");
  chk(instHtml.includes("Где работает") && instHtml.includes("Лондон") && instHtml.includes("62%"), "instrument: stats panel shows slices for matched active group");
}

if (failures.length) {
  console.error("FAIL (" + failures.length + "):");
  for (const f of failures) console.error(" -", f);
  process.exit(1);
}
console.log("DESK V1.2 UI OK (source badges, journal pagination, risk meter/ramp, check calibration, training banners)");
