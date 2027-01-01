// Tests for the «Тренажёр» screen (#/trainer) of web/desk SPA:
// pure replay helpers (setup/order validation, step payload, reveal rules,
// chart model, CSV), render states on the replay fixtures, and app flow
// (start/step/play/order/modify/finish/reveal) with a DOM stub + fetch mock.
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

const optionsFx = fixture("replay_options.json");
const sessionFx = fixture("replay_session.json");
const stepFx = fixture("replay_step.json");
const sessionsFx = fixture("replay_sessions.json");
const sessionsEmptyFx = fixture("replay_sessions_empty.json");
const statsFx = fixture("replay_stats.json");
const journalFx = fixture("replay_journal.json");
const healthFx = fixture("health.json");
const nowFx = fixture("now.json");
const signalsFx = fixture("signals.json");
const accuracyFx = fixture("accuracy.json");
const rulebookFx = fixture("rulebook.json");
const honestyFx = fixture("validation.json");
const riskFx = fixture("risk.json");
const rampFx = fixture("ramp.json");
const settingsFx = fixture("settings.json");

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
const T = LD.views.trainer;

const failures = [];
const chk = (ok, msg) => { if (!ok) failures.push(msg); };
const noJunk = (html, label) => chk(!/undefined|NaN|\[object Object\]/.test(html), "undefined/NaN in " + label);
const norm = (v) => String(v).replace(/\u00A0/g, " ");

function cleanSession() {
  const s = clone(sessionFx.session);
  s.trades = s.trades.filter((t) => t.status !== "pending" && t.status !== "open");
  s.bot = Object.assign({}, s.bot, { trades: [] });
  return s;
}

function botOpenSession() {
  const s = cleanSession();
  s.bot.trades.push({ id: "trd_b3", source: "bot", status: "open", side: "long", entry_fill: 49000, stop: 48900 });
  return s;
}

function trainerState(over) {
  const s = (over && over.session) || clone(sessionFx.session);
  const base = {
    loading: false, options: clone(optionsFx), sessions: clone(sessionsFx), session: s,
    cursor: sessionFx.cursor, cursor_bar_utc: sessionFx.cursor_bar_utc,
    can_step: true, finished: false, bars: clone(sessionFx.bars),
    levels: clone(sessionFx.levels), zones: clone(sessionFx.zones), warnings: [],
    chartError: null, stepping: false, orderBusy: false, actionBusy: false, finishing: false, setupBusy: false,
    order: T.defaultOrder(s), orderError: null, actionError: null, setupError: null,
    playing: false, speed: 1, revealModal: false, revealedBanner: null, finishedSummary: null,
    setup: T.defaultSetup(optionsFx),
    aggregate: { stats: clone(statsFx), journal: clone(journalFx) },
    statsPeriod: "30d", aggError: null, selectedTradeId: null,
    error: null, errorOptions: null, errorSessions: null
  };
  return Object.assign(base, over || {});
}

// ======================= 1. pure helpers =======================
{
  chk(T.TF_SECONDS["15m"] === 900 && T.TF_SECONDS["1h"] === 3600 && T.TF_SECONDS["4h"] === 14400 && T.TF_SECONDS["1d"] === 86400, "TF_SECONDS table");
  chk(T.SPEEDS.join(",") === "0.5,1,2,4,8", "SPEEDS");
  chk(T.playIntervalMs("15m", 1) === 900000, "playIntervalMs 15m 1x");
  chk(T.playIntervalMs("15m", 8) === 112500, "playIntervalMs 15m 8x");
  chk(T.playIntervalMs("1h", 4) === 900000, "playIntervalMs 1h 4x");
  chk(T.playIntervalMs("1d", 8) === 10800000, "playIntervalMs 1d 8x");
  chk(T.playIntervalMs("15m", 0) === 900000 && T.playIntervalMs("15m", null) === 900000, "playIntervalMs invalid speed falls back to 1x");
  chk(T.playIntervalMs("bogus", 1) === 900000, "playIntervalMs unknown tf falls back to 15m");
  chk(T.playIntervalMs("15m", 0.5) === 1800000, "playIntervalMs 0.5x");

  const setup = T.defaultSetup(optionsFx);
  chk(setup.symbol === "BTCUSD" && setup.tf === "15m" && setup.randomStart === true, "defaultSetup symbol/tf/randomStart: " + JSON.stringify(setup));
  chk(setup.warmupBars === optionsFx.defaults.warmup_bars && setup.riskPct === optionsFx.defaults.risk_pct, "defaultSetup warmup/risk from options defaults");
  chk(setup.botRuleId === "", "defaultSetup bot rule off by default");
  chk(T.defaultSetup(null).tf === "15m" && T.defaultSetup(null).warmupBars === 200, "defaultSetup tolerates missing options");

  const order = T.defaultOrder(sessionFx.session, setup);
  chk(order.side === "long" && order.type === "market" && order.size_r === 1 && order.riskPct === 0.5 && order.expires_bars === 8, "defaultOrder: " + JSON.stringify(order));

  // orderCalc
  let oc = T.orderCalc({ side: "long", type: "market", stop: 49050, target: 49510, size_r: 1, riskPct: 0.5, expires_bars: 8 }, sessionFx.session, optionsFx);
  chk(oc.ok && oc.riskUsd === 5 && oc.rr === null && oc.lots === null, "orderCalc market long (no entry before fill → no R:R): " + JSON.stringify(oc));
  oc = T.orderCalc({ side: "short", type: "limit", entry: 49450, stop: 49600, target: 49150, size_r: 0.5, riskPct: 0.5, expires_bars: 8 }, sessionFx.session, optionsFx);
  chk(oc.ok && Math.abs(oc.rr - 2) < 1e-9 && oc.riskUsd === 2.5 && Math.abs(oc.lots - 2.5 / 150) < 1e-9, "orderCalc limit short: " + JSON.stringify(oc));
  oc = T.orderCalc({ side: "long", type: "market", size_r: 1 }, sessionFx.session, optionsFx);
  chk(!oc.ok && !!oc.errors.stop && !!oc.errors.target, "orderCalc requires stop/target");
  oc = T.orderCalc({ side: "long", type: "limit", entry: 49450, stop: 49500, target: 49600, size_r: 1 }, sessionFx.session, optionsFx);
  chk(!oc.ok && /Для LONG нужно: стоп < вход < цель/.test(oc.errors.stop), "orderCalc long ordering: " + JSON.stringify(oc.errors));
  oc = T.orderCalc({ side: "short", type: "limit", entry: 49450, stop: 49300, target: 49150, size_r: 1 }, sessionFx.session, optionsFx);
  chk(!oc.ok && /Для SHORT нужно: цель < вход < стоп/.test(oc.errors.stop), "orderCalc short ordering: " + JSON.stringify(oc.errors));
  oc = T.orderCalc({ side: "long", type: "limit", stop: 49050, target: 49510, size_r: 1 }, sessionFx.session, optionsFx);
  chk(!oc.ok && !!oc.errors.entry && /Укажите цену входа/.test(oc.errors.entry), "orderCalc limit needs entry");
  oc = T.orderCalc({ side: "long", type: "market", stop: 49050, target: 49510, size_r: 0.1 }, sessionFx.session, optionsFx);
  chk(!oc.ok && !!oc.errors.size_r, "orderCalc size_r lower bound");
  oc = T.orderCalc({ side: "long", type: "market", stop: 49050, target: 49510, size_r: 11 }, sessionFx.session, optionsFx);
  chk(!oc.ok && !!oc.errors.size_r, "orderCalc size_r upper bound");
  oc = T.orderCalc({ side: "long", type: "market", stop: 49050, target: 49510, size_r: 1, expires_bars: 0 }, sessionFx.session, optionsFx);
  chk(!oc.ok && !!oc.errors.expires_bars, "orderCalc expires_bars bounds");

  // active trades / currentR
  const userActive = T.userActiveTrades(sessionFx.session.trades);
  chk(userActive.length === 2 && userActive.every((t) => t.source !== "bot"), "userActiveTrades: open+pending of user only");
  chk(T.userActiveTrades(sessionFx.session.trades.concat([{ id: "x", source: "bot", status: "open" }])).length === 2, "userActiveTrades ignores bot trades");
  chk(T.botActiveTrades(sessionFx.session).length === 0, "botActiveTrades empty when bot trades closed");
  const botOpen = botOpenSession();
  chk(T.botActiveTrades(botOpen).length === 1, "botActiveTrades finds open bot trade");
  const dupBot = clone(botOpen);
  dupBot.bot.trades.push(Object.assign({}, dupBot.bot.trades[0]));
  chk(T.botActiveTrades(dupBot).length === 1, "botActiveTrades dedupes bot trades by id");
  const rLong = T.currentR({ side: "long", entry_fill: 49210, stop: 49050 }, 49343);
  chk(Math.abs(rLong - 0.83125) < 1e-9, "currentR long: " + rLong);
  const rShort = T.currentR({ side: "short", entry_fill: 49450, stop: 49600 }, 49300);
  chk(Math.abs(rShort - 1) < 1e-9, "currentR short: " + rShort);
  chk(T.currentR({ side: "long", entry_fill: 100, stop: 100 }, 110) === null, "currentR zero risk → null");
  chk(T.currentR(null, 100) === null, "currentR null trade");

  // canReveal
  let rv = T.canReveal({ session: sessionFx.session });
  chk(!rv.ok && /закройте позицию и отмените заявки/.test(rv.reason), "canReveal blocked by user active trades: " + JSON.stringify(rv));
  rv = T.canReveal({ session: botOpen });
  chk(!rv.ok && /бот/.test(rv.reason), "canReveal blocked by bot open trade: " + JSON.stringify(rv));
  rv = T.canReveal({ session: cleanSession() });
  chk(rv.ok, "canReveal ok on clean session: " + JSON.stringify(rv));
  rv = T.canReveal({ session: cleanSession(), finished: true });
  chk(!rv.ok && /завершена/.test(rv.reason), "canReveal blocked when finished");
  const revealed = cleanSession(); revealed.revealed = true;
  rv = T.canReveal({ session: revealed });
  chk(!rv.ok && /завершена/.test(rv.reason), "canReveal blocked when revealed");
  chk(!T.canReveal({}).ok, "canReveal without session");

  // applyStepPayload
  const baseState = { session: clone(sessionFx.session), bars: clone(sessionFx.bars), cursor: 487, can_step: true, finished: false };
  const next = T.applyStepPayload(baseState, clone(stepFx));
  chk(baseState.bars.length === 488 && next.bars.length === 489, "applyStepPayload appends exactly one bar");
  chk(next.cursor === 488 && next.session.data.cursor === 488, "applyStepPayload advances cursor");
  chk(next.can_step === stepFx.can_step && next.finished === false, "applyStepPayload can_step/finished");
  const lastBar = next.bars[next.bars.length - 1];
  chk(lastBar.time === stepFx.bars[0].time, "applyStepPayload appended bar is the step bar");
  chk(next.lastStep && next.lastStep.newBars === 1, "applyStepPayload lastStep.newBars");
  const trd4 = next.session.trades.find((t) => t.id === "trd_4");
  chk(trd4 && trd4.mfe_r === 1.3 && trd4.status === "open", "applyStepPayload upserts positions from step");
  const finResp = Object.assign(clone(stepFx), { finished: true, can_step: false });
  const finState = T.applyStepPayload(clone(baseState), finResp);
  chk(finState.finished === true && finState.can_step === false && finState.session.status === "finished", "applyStepPayload finished marks session finished");
  const evResp = {
    cursor: 488, bars: [], can_step: true, finished: false,
    fills: [{ trade_id: "trd_5", status: "open", price: 49450, fill_bar_utc: "2026-12-29T14:00:00Z" }],
    closed: [{ id: "trd_4", status: "closed", r: 1.95, exit: { price: 49510, reason: "tp", bar_utc: "2026-12-29T14:00:00Z" } }],
    cancelled: ["trd_1"],
    stats: { user: { trades: 5, closed: 4, open: 1 } },
    bot: { trades: [{ id: "trd_b3", status: "open" }], new_action: "open trd_b3" }
  };
  const evState = T.applyStepPayload(clone(baseState), evResp);
  const trd5 = evState.session.trades.find((t) => t.id === "trd_5");
  chk(trd5.status === "open" && trd5.entry_fill === 49450 && trd5.fill_bar_utc === "2026-12-29T14:00:00Z", "applyStepPayload fill patches pending trade");
  const closed4 = evState.session.trades.find((t) => t.id === "trd_4");
  chk(closed4.status === "closed" && closed4.r === 1.95 && closed4.exit.price === 49510, "applyStepPayload closed upsert");
  const canc1 = evState.session.trades.find((t) => t.id === "trd_1");
  chk(canc1.status === "cancelled" && canc1.close_reason === "cancelled", "applyStepPayload cancelled by id");
  chk(evState.session.stats.user.closed === 4, "applyStepPayload stats replaced");
  chk(evState.session.bot.last_action === "open trd_b3" && evState.session.bot.trades.length === 1, "applyStepPayload bot action/trades");
  chk(evState.lastStep.fills.length === 1 && evState.lastStep.closed.length === 1 && evState.lastStep.cancelled.length === 1, "applyStepPayload lastStep events");
  chk(evState.bars.length === 488, "applyStepPayload with empty bars keeps bar list");

  // chartModel
  const cmState = { session: clone(sessionFx.session), bars: clone(sessionFx.bars), levels: clone(sessionFx.levels), zones: [], selectedTradeId: null };
  const cm = T.chartModel(cmState);
  chk(cm.bars.length === sessionFx.bars.length, "chartModel keeps visible bar count (no future bars)");
  chk(cm.bars.every((b) => typeof b.time === "number" && b.time > 0), "chartModel converts bar time to epoch seconds");
  chk(cm.bars[0].time < cm.bars[cm.bars.length - 1].time, "chartModel sorts ascending");
  chk(cm.precision === sessionFx.session.precision, "chartModel precision from session");
  const entryLine = cm.lines.find((l) => /вход 49 210/.test(norm(l.title)));
  const stopLine = cm.lines.find((l) => /стоп 49 050/.test(norm(l.title)));
  const targetLine = cm.lines.find((l) => /цель 49 510/.test(norm(l.title)) && l.dashed === true);
  chk(!!entryLine && !!stopLine && !!targetLine, "chartModel lines for active trade: " + JSON.stringify(cm.lines.map((l) => l.title)));
  chk(cm.lines.some((l) => /сопротивление 49 600 · H1 high/.test(norm(l.title))) && cm.lines.some((l) => /поддержка 49 150 · H1 low/.test(norm(l.title))), "chartModel adds level lines");
  chk(cm.markers.length >= 1 && cm.markers[0].shape === "arrowUp" && /LONG · вход/.test(cm.markers[0].text), "chartModel entry marker: " + JSON.stringify(cm.markers));
  const noDup = cm.lines.map((l) => l.price);
  chk(new Set(noDup).size === noDup.length, "chartModel dedupes line prices");
  const cmSel = T.chartModel({ session: cleanSession(), bars: clone(sessionFx.bars), levels: {}, zones: [], selectedTradeId: "trd_1" });
  chk(cmSel.lines.some((l) => /выход/.test(l.title)) && cmSel.lines.some((l) => /цель/.test(l.title)), "chartModel selected closed trade adds exit/entry/stop/target lines: " + JSON.stringify(cmSel.lines.map((l) => l.title)));
  chk(cmSel.markers.some((m) => m.shape === "circle" && m.text === "выход"), "chartModel selected closed trade adds exit marker");
  const cmBad = T.chartModel({ session: null, bars: [{ time: "bad", open: 1, high: 2, low: 0, close: 1 }, { time: "2026-12-29T13:00:00Z", open: 0, high: 0, low: 0, close: 0 }, { time: "2026-12-29T13:15:00Z", open: 10, high: 12, low: 9, close: 11, volume: 5 }] });
  chk(cmBad.bars.length === 1 && cmBad.bars[0].volume === 5, "chartModel drops invalid bars");

  // CSV
  const csv = T.sessionTradesCSV(sessionFx.session.trades);
  const csvLines = csv.trim().split("\n");
  chk(csvLines.length === sessionFx.session.trades.length + 1, "sessionTradesCSV row count");
  chk(csvLines[0].startsWith("id,source,rule_id,side,type,entry,entry_fill,stop,target"), "sessionTradesCSV header");
  chk(csv.includes("trd_4") && csv.includes("49210") && csv.includes("1.2"), "sessionTradesCSV carries trade values");
  const jcsv = T.journalCSV(journalFx.items);
  const jLines = jcsv.trim().split("\n");
  chk(jLines.length === journalFx.items.length + 1, "journalCSV row count");
  chk(jLines[0].startsWith("session_id,trade_id,source,symbol,tf,side,type,entry,exit,reason,r"), "journalCSV header");
  chk(T.journalCSV([{ session_id: "s,1", trade_id: "t\"1", r: 1 }]).includes('"s,1"') && T.journalCSV([{ session_id: "s,1", trade_id: "t\"1" }]).includes('"t""1"'), "journalCSV quotes commas and quotes");
}

// ======================= 2. render states =======================
{
  // loading
  let html = T.render({ loading: true });
  noJunk(html, "trainer loading");
  chk(html.includes("Тренажёр") && html.includes("ld-loading") && html.includes("ld-skeleton"), "trainer: loading skeleton");

  // error without options
  html = T.render({ loading: false, error: { message: "HTTP 500" }, options: null });
  noJunk(html, "trainer error");
  chk(html.includes("Не удалось получить данные тренажёра") && html.includes("HTTP 500") && html.includes("Повторить"), "trainer: fatal error state");

  // setup screen (no session)
  const setupState = trainerState({ session: null, bars: [], cursor: null, can_step: false, order: null, aggregate: {}, sessions: clone(sessionsEmptyFx) });
  html = T.render(setupState);
  noJunk(html, "trainer setup");
  chk(!/честн/i.test(html), "trainer setup: no word «честность»");
  chk(html.includes("Новая сессия") && html.includes('data-action="trainer-start"') && html.includes("Начать"), "trainer setup: panel + start button");
  chk(html.includes('data-trainer-setup="symbol"') && html.includes("BTC/USDT — Bitcoin") && html.includes("XAU/USD — Золото"), "trainer setup: instruments");
  chk(["15m", "1h", "4h", "1d"].every((tf) => html.includes('data-action="trainer-set-tf" data-tf="' + tf + '"')), "trainer setup: 4 timeframe chips");
  chk(html.includes('data-tf="15m" aria-pressed="true"'), "trainer setup: 15m selected by default");
  chk(html.includes("выкл — торгую сам") && html.includes("ORB M15 · на испытании · предварительно (n=0)"), "trainer setup: bot rule list in Russian with preliminary note");
  chk(html.includes("D1 Breakout · на испытании · предварительно (n=0) · недоступно на 15m"), "trainer setup: d1_breakout disabled on 15m");
  chk(!html.includes(">probation<") && !html.includes(" · probation"), "trainer setup: no raw probation enum");
  chk(norm(html).includes("Доступно 5 000 баров") && html.includes("источник: cache"), "trainer setup: availability line");
  chk(html.includes("Будущее скрыто: свечи приходят только по шагу") && html.includes("не доказательство края"), "trainer setup: hidden-future hint");
  chk(html.includes("Сессий ещё нет."), "trainer setup: empty sessions state");
  const setupErrHtml = T.render(Object.assign({}, setupState, { setupError: "Warmup должен быть не меньше 50 баров" }));
  chk(setupErrHtml.includes("Warmup должен быть не меньше 50 баров"), "trainer setup: validation error inline");
  const setupBusyHtml = T.render(Object.assign({}, setupState, { setupBusy: true }));
  chk(setupBusyHtml.includes("Создаю сессию…") && setupBusyHtml.includes("disabled"), "trainer setup: busy state");
  const solSetup = Object.assign({}, setupState, { setup: Object.assign({}, setupState.setup, { symbol: "SOLUSD", tf: "1d" }) });
  chk(T.render(solSetup).includes("Нет истории для SOL/USDT · 1d"), "trainer setup: missing history hint");

  // active session
  const st = trainerState();
  html = T.render(st);
  noJunk(html, "trainer active");
  chk(!/честн/i.test(html), "trainer active: no word «честность»");
  chk(html.includes("BTC/USDT · 15m · бар 487/520") && html.includes("16:45 MSK"), "trainer: chip shows symbol/tf/cursor/time");
  chk(html.includes("пауза"), "trainer: paused status badge");
  chk(html.includes("издержки оценочные (0.05R)") && html.includes("без проскальзывания"), "trainer: costs assumption hint");
  chk(html.includes('data-action="trainer-step"') && html.includes("Следующий бар") && html.includes("Плей"), "trainer: step/play controls");
  chk([0.5, 1, 2, 4, 8].every((sp) => html.includes('data-action="trainer-speed" data-speed="' + sp + '"')), "trainer: speed chips");
  chk(html.includes("бар 487 из 520"), "trainer: cursor counter");
  chk(html.includes("Space — шаг · P — пауза/плей · C — закрыть · B — БУ") && html.includes("интервал 900 с/бар на 1×"), "trainer: hotkey + interval hint");
  chk(/data-action="trainer-reveal"[^>]*disabled/.test(html) && /Сначала закройте позицию и отмените заявки/.test(html), "trainer: reveal disabled while user trade active");
  chk(html.includes("LONG ▲") && html.includes("в сделке") && html.includes("SHORT ▼") && html.includes("заявка"), "trainer: active trade cards");
  chk(norm(html).includes("49 210") && norm(html).includes("49 050") && norm(html).includes("49 510") && html.includes("2.00"), "trainer: trade levels and R:R");
  chk(html.includes("Текущий R") && html.includes("+0.83R"), "trainer: current R on open trade");
  chk(html.includes("MFE / MAE") && html.includes("+1.20R"), "trainer: MFE/MAE");
  chk(/data-action="trainer-be" data-id="trd_4"(?![^>]*disabled)/.test(html), "trainer: BE enabled at mfe >= 1R");
  chk(html.includes('data-action="trainer-close" data-id="trd_4"') && html.includes('data-action="trainer-cancel" data-id="trd_5"'), "trainer: close/cancel buttons");
  chk(html.includes("График тренажёра BTC/USDT, 15m") && html.includes("видимый бар") && html.includes('id="trainerChart"'), "trainer: chart container + aria label");
  chk(html.includes("Данные таблицей") && html.includes("ld-table-bars"), "trainer: bars data table");
  const rows = html.match(/<tr data-time="[^"]+"/g) || [];
  chk(rows.length === 20, "trainer: bars table shows last 20 visible bars, got " + rows.length);
  chk(rows[0].includes(sessionFx.bars[sessionFx.bars.length - 1].time), "trainer: bars table newest row is last visible bar");
  chk(!html.includes('data-time="' + stepFx.bars[0].time + '"'), "trainer: future bar not rendered before step");
  chk(html.includes("Статистика сессии") && html.includes("Win rate") && html.includes("Max DD") && html.includes("предварительно (n=3)"), "trainer: session stats panel");
  chk(html.includes("Журнал сделок") && html.includes("trd_1"), "trainer: session journal panel");
  chk(html.includes("Журнал тренировок и статистика") && html.includes("Я vs система") && html.includes("30 дней"), "trainer: aggregate panel");
  chk(html.includes("ORB M15") && html.includes("на испытании") && html.includes("не доказательство края") && !html.includes(">probation<"), "trainer: aggregate by_rule in Russian + caveats");
  chk(html.includes("Сессии") && html.includes("rps_20270101T050000Z_BTCUSD_15m_a1b2") && html.includes("trainer-delete-session"), "trainer: sessions panel");
  chk(html.includes("trainer-open-session"), "trainer: session open action");

  // BE disabled when mfe < 1
  const lowMfe = clone(sessionFx.session);
  lowMfe.trades.find((t) => t.id === "trd_4").mfe_r = 0.4;
  html = T.render(trainerState({ session: lowMfe }));
  chk(/data-action="trainer-be" data-id="trd_4"[^>]*disabled/.test(html) && html.includes("БУ доступен после +1R"), "trainer: BE disabled below 1R");

  // bot open trade blocks reveal
  const botSt = trainerState({ session: botOpenSession() });
  html = T.render(botSt);
  noJunk(html, "trainer bot");
  chk(/data-action="trainer-reveal"[^>]*disabled/.test(html) && /У бота открыта позиция/.test(html), "trainer: reveal blocked by bot trade");
  chk(html.includes("Бот") || html.includes("бот"), "trainer: bot info rendered");

  // clean session allows reveal modal
  const cleanSt = trainerState({ session: cleanSession(), revealModal: true });
  html = T.render(cleanSt);
  noJunk(html, "trainer reveal modal");
  chk(html.includes("Раскрыть будущее?") && html.includes('role="dialog"') && html.includes('data-action="trainer-reveal-confirm"') && html.includes('data-action="trainer-reveal-cancel"'), "trainer: reveal modal markup");
  chk(html.includes("не войдёт в чистую статистику") && html.includes("Торговля в сессии станет недоступна"), "trainer: reveal modal warning text");
  const cleanHtml = T.render(trainerState({ session: cleanSession() }));
  chk(/data-action="trainer-reveal"(?![^>]*disabled)/.test(cleanHtml), "trainer: reveal enabled on clean session");

  // finished session
  const finSess = clone(sessionFx.session);
  finSess.status = "finished";
  finSess.trades = finSess.trades.filter((t) => t.status !== "open" && t.status !== "pending");
  html = T.render(trainerState({ session: finSess, finished: true, can_step: false, finishedSummary: "Сессия завершена: 3 сделки · 33% · +0.85R · max DD −1.05R" }));
  noJunk(html, "trainer finished");
  chk(html.includes("Сессия завершена: 3 сделки") && html.includes("завершена"), "trainer: finished verdict + chip");
  chk(/data-action="trainer-step"[^>]*disabled/.test(html) && /data-action="trainer-finish"[^>]*disabled/.test(html) && /data-action="trainer-reveal"[^>]*disabled/.test(html), "trainer: controls disabled when finished");
  chk(html.includes("Сессия завершена. Начните новую"), "trainer: trade panel locked after finish");
  chk(html.includes("Открыть журнал тренировок"), "trainer: verdict link to journal");

  // revealed session
  const revSess = cleanSession();
  revSess.revealed = true; revSess.status = "finished";
  revSess.stats = Object.assign({}, revSess.stats, { peeked: true, clean: false });
  html = T.render(trainerState({ session: revSess, finished: true, can_step: false, revealedBanner: "Будущее раскрыто — сессия помечена «с подсмотром» и не входит в чистую статистику" }));
  noJunk(html, "trainer revealed");
  chk(html.includes("с подсмотром") && html.includes("Будущее раскрыто"), "trainer: revealed banner/badge");
  chk(html.includes("в чистую статистику не входит") && html.includes("Сессия с подсмотром — торговля недоступна"), "trainer: revealed verdict + trade lock");
  chk(html.includes("будущее") && /data-action="trainer-reveal"[^>]*disabled/.test(html), "trainer: reveal disabled after reveal");

  // no visible bars + chart error
  html = T.render(trainerState({ bars: [] }));
  noJunk(html, "trainer no bars");
  chk(html.includes("Нет видимых баров."), "trainer: empty bars hint");
  html = T.render(trainerState({ chartError: "библиотека графика не загружена (/vendor_lwc.js)" }));
  noJunk(html, "trainer chart error");
  chk(html.includes("График не загрузился: библиотека графика не загружена (/vendor_lwc.js)") && html.includes('data-action="trainer-retry-chart"'), "trainer: chart error with retry");
  chk(html.includes("Данные таблицей") && html.includes("ld-table-bars"), "trainer: bars table remains after chart error");

  // error banners
  html = T.render(trainerState({ orderError: "Стоп должен быть больше 0", actionError: "Не удалось сделать шаг: HTTP 500" }));
  noJunk(html, "trainer errors");
  chk(html.includes("Стоп должен быть больше 0") && html.includes("Не удалось сделать шаг: HTTP 500"), "trainer: inline order/action errors");
  html = T.render(trainerState({ aggregate: {}, aggError: { message: "HTTP 503" } }));
  chk(html.includes("Не удалось получить статистику тренажёра: HTTP 503"), "trainer: aggregate error banner");
  html = T.render(trainerState({ sessions: null, errorSessions: { message: "timeout" } }));
  chk(html.includes("Не удалось получить список сессий: timeout"), "trainer: sessions error banner");
  html = T.render(trainerState({ warnings: ["баров мало — статистика предварительная"] }));
  chk(html.includes("баров мало — статистика предварительная"), "trainer: warnings banner");

  // setup with selected bot rule / startAt
  const botSetup = Object.assign({}, setupState.setup, { botRuleId: "orb_m15", randomStart: false, startAt: "2026-12-01" });
  html = T.render(Object.assign({}, setupState, { setup: botSetup }));
  chk(html.includes('value="orb_m15" selected') && html.includes('value="2026-12-01"'), "trainer setup: selected rule and start date");
  const oneBarHtml = T.render(trainerState({ session: (() => { const s = clone(sessionFx.session); s.trades = []; s.stats = {}; return s; })() }));
  noJunk(oneBarHtml, "trainer empty stats");
  chk(oneBarHtml.includes("Нет сделок. Откройте первую сделку"), "trainer: empty journal state");
}

// ======================= 3. app flow with DOM stub =======================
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

  const activeId = sessionsFx.active_session_id;
  const routes = {
    "/api/desk/now": nowFx,
    "/api/desk/health": healthFx,
    "/api/desk/signals?limit=5": { items: signalsFx.items.filter((s) => LD.isClosedStatus(s.status)) },
    "/api/desk/signals?limit=200": signalsFx,
    "/api/desk/accuracy": accuracyFx,
    "/api/desk/rulebook": rulebookFx,
    "/api/desk/validation": honestyFx,
    "/api/desk/risk": riskFx,
    "/api/desk/ramp": rampFx,
    "/api/desk/settings": settingsFx,
    "/api/desk/forward": fixture("forward.json"),
    "/api/desk/replay/options": optionsFx,
    "/api/desk/replay/sessions": clone(sessionsFx),
    ["/api/desk/replay/sessions/" + activeId + "?bars=1"]: clone(sessionFx),
    "/api/desk/replay/stats?period=30d": statsFx,
    "/api/desk/replay/stats?period=7d": Object.assign(clone(statsFx), { period: "7d" }),
    "/api/desk/replay/journal?limit=50": journalFx
  };
  const calls = [];
  let stepCalls = 0;
  let stepConflict = false;
  const newTrade = {
    id: "trd_6", source: "user", rule_id: null, created_at_utc: "2027-01-01T05:31:00Z",
    created_bar_utc: "2026-12-29T14:00:00Z", side: "long", type: "market", entry: 49361, entry_fill: 49361,
    fill_bar_utc: "2026-12-29T14:00:00Z", stop: 49161, target: 49761, target2: null, size_r: 1, risk_money: 5, lots: 0.02,
    rr: 2, expires_bars: 8, expires_at_bar: 496, be_moved: false, be_at_bar_utc: null, status: "open",
    mfe_r: 0, mae_r: 0, mfe_mae_bars: 0, exit: null, r: null, r_gross: null, cost_r: null, closed_at_utc: null,
    close_reason: null, note: "", peeked: false
  };
  const fetchMock = async (url, opts) => {
    const method = (opts && opts.method) || "GET";
    const body = opts && opts.body ? JSON.parse(opts.body) : null;
    calls.push({ url: String(url), method, body });
    const key = String(url);
    const ok = (payload) => ({ ok: true, status: 200, json: async () => clone(payload) });
    if (method === "POST" && key === "/api/desk/replay/sessions") {
      return ok(clone(sessionFx));
    }
    if (method === "POST" && key === "/api/desk/replay/sessions/" + activeId + "/step") {
      stepCalls++;
      if (stepConflict) { stepConflict = false; return { ok: false, status: 409, json: async () => ({ error: { code: "cursor_mismatch", message: "cursor mismatch" } }) }; }
      if (stepCalls === 1) return ok(clone(stepFx));
      const nxt = clone(stepFx);
      nxt.cursor = 489;
      nxt.bars = [{ time: "2026-12-29T14:15:00Z", open: 49361, high: 49401, low: 49341, close: 49380, volume: 110 }];
      nxt.cursor_bar_utc = "2026-12-29T14:15:00Z";
      return ok(nxt);
    }
    if (method === "POST" && key === "/api/desk/replay/sessions/" + activeId + "/orders") {
      return ok({ trade: newTrade, positions: [newTrade], stats: { user: { trades: 6, closed: 3, open: 3 } } });
    }
    if (method === "POST" && key === "/api/desk/replay/sessions/" + activeId + "/trades/trd_4/modify") {
      if (body && body.action === "be") {
        return ok({ trade: { id: "trd_4", status: "open", stop: 49210, be_moved: true }, stats: { user: { trades: 5, closed: 3, open: 2 } } });
      }
      return ok({ trade: { id: "trd_4", status: "closed", r: 0.5, close_reason: "manual", exit: { price: 49290, reason: "manual", bar_utc: "2026-12-29T14:00:00Z" } } });
    }
    if (method === "POST" && key === "/api/desk/replay/sessions/" + activeId + "/trades/trd_5/modify") {
      return ok({ trade: { id: "trd_5", status: "cancelled", close_reason: "cancelled" } });
    }
    if (method === "POST" && key === "/api/desk/replay/sessions/" + activeId + "/finish") {
      return ok({ stats: { user: { trades: 5, closed: 3, wins: 1, win_rate: 0.333, avg_r: 0.283, sum_r: 0.85, max_dd_r: -1.05, max_losing_streak: 1 }, bot: { trades: 2, closed: 2 } }, summary_text: "Сессия завершена: 3 сделки · 33% · +0.85R · max DD −1.05R" });
    }
    if (method === "POST" && key === "/api/desk/replay/sessions/" + activeId + "/reveal") {
      return ok({ revealed_at_utc: "2027-01-01T05:32:00Z", banner: "Будущее раскрыто — сессия помечена «с подсмотром» и не входит в чистую статистику", bars: [{ time: "2026-12-29T14:00:00Z", open: 49343, high: 49433, low: 49303, close: 49361, volume: 131 }, { time: "2026-12-29T14:15:00Z", open: 49361, high: 49401, low: 49341, close: 49380, volume: 110 }] });
    }
    if (method === "DELETE" && key.startsWith("/api/desk/replay/sessions/")) {
      return ok({ deleted: true });
    }
    if (routes[key]) return ok(routes[key]);
    return { ok: false, status: 404, json: async () => ({ error: { code: "not_found", message: "нет данных" } }) };
  };
  const timers = new Map();
  let nextTimer = 1;
  const store = new Map();
  const sandbox = {
    console, Date, Math, JSON, Number, String, isFinite, setTimeout, clearTimeout, AbortController,
    setInterval(fn, ms) { const id = nextTimer++; timers.set(id, { fn, ms, cleared: false }); return id; },
    clearInterval(id) { const t = timers.get(id); if (t) t.cleared = true; },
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
  sandbox.location.hash = "#/trainer";
  app.onRouteChange();
  await tick(120);
  const view = () => String(elements.get("view").innerHTML || "");
  const vs = () => app.state.screens.trainer;
  const part = (id) => String((elements.get(id) && elements.get(id).innerHTML) || "");

  chk(calls.some((c) => c.url === "/api/desk/replay/options"), "app: trainer requests /replay/options");
  chk(calls.some((c) => c.url === "/api/desk/replay/sessions"), "app: trainer requests /replay/sessions");
  chk(calls.some((c) => c.url.startsWith("/api/desk/replay/stats?period=")), "app: trainer requests /replay/stats");
  chk(calls.some((c) => c.url === "/api/desk/replay/journal?limit=50"), "app: trainer requests /replay/journal");
  chk(calls.some((c) => c.url === "/api/desk/replay/sessions/" + activeId + "?bars=1"), "app: trainer opens active session");
  chk(view().includes("Тренажёр") && view().includes("BTC/USDT · 15m · бар 487/520"), "app: trainer rendered with active session");
  chk(vs().session && vs().session.id === activeId && vs().bars.length === 488, "app: session state loaded with 488 visible bars");
  chk(view().includes("График не загрузился: библиотека графика не загружена (/vendor_lwc.js)"), "app: missing LWC degrades trainer chart with retry");
  chk(view().includes("Данные таблицей") && view().includes("ld-table-bars"), "app: bars table stays after chart error");

  // step by action
  const beforeStep = stepCalls;
  app.handleAction("trainer-step", { getAttribute: () => null });
  await tick(60);
  chk(stepCalls === beforeStep + 1, "app: trainer-step posts to /step");
  const stepCall = calls.filter((c) => c.method === "POST" && c.url.endsWith("/step")).pop();
  chk(stepCall && stepCall.body && stepCall.body.count === 1 && stepCall.body.expected_cursor === 487, "app: step payload count/expected_cursor: " + JSON.stringify(stepCall && stepCall.body));
  chk(vs().cursor === 488 && vs().bars.length === 489, "app: step advances cursor and appends one bar");
  chk(!view().includes('data-time="2026-12-29T14:15:00Z"'), "app: future bar not present after first step");
  const barsHtml = part("trainerBarsData");
  chk(barsHtml.includes('data-time="2026-12-29T14:00:00Z"'), "app: bars table patched with new visible bar");
  chk(!barsHtml.includes('data-time="2026-12-29T14:15:00Z"'), "app: bars table hides next future bar");
  chk((barsHtml.match(/<tr data-time="/g) || []).length === 20, "app: bars table keeps 20 rows after patch");
  chk(part("trainerControls").includes("бар 488 из 520"), "app: controls patched with new cursor");
  chk(vs().session.trades.find((t) => t.id === "trd_4").mfe_r === 1.3, "app: step applies positions upsert");

  // step by Space key
  const beforeKey = stepCalls;
  handlers.keydown.forEach((fn) => fn({ target: { tagName: "BODY" }, key: " ", code: "Space", preventDefault() {} }));
  await tick(60);
  chk(stepCalls === beforeKey + 1 && vs().cursor === 489 && vs().bars.length === 490, "app: Space triggers step");
  chk(vs().bars[vs().bars.length - 1].time === "2026-12-29T14:15:00Z", "app: second step appends next bar");
  chk(!view().includes('data-time="2026-12-29T14:30:00Z"'), "app: no bars beyond cursor");

  // step conflict 409 re-reads session
  stepConflict = true;
  const beforeConflict = calls.length;
  await app.stepOnce();
  await tick(100);
  chk(calls.slice(beforeConflict).some((c) => c.method === "POST" && c.url.endsWith("/step")), "app: 409 step attempted");
  chk(calls.slice(beforeConflict).some((c) => c.url === "/api/desk/replay/sessions/" + activeId + "?bars=1"), "app: 409 re-reads session");
  chk(vs().session.id === activeId && vs().bars.length === 488 && vs().cursor === 487, "app: 409 restores session cursor/bars from server");

  // play/pause + speed
  const timersBefore = timers.size;
  app.handleAction("trainer-play", { getAttribute: () => null });
  chk(vs().playing === true && timers.size === timersBefore + 1, "app: play starts interval");
  let activeTimer = [...timers.values()].pop();
  chk(activeTimer.ms === 900000, "app: play interval matches 15m at 1x, got " + activeTimer.ms);
  chk(part("trainerControls").includes("Пауза"), "app: play button flips to Пауза");
  app.handleAction("trainer-speed", { getAttribute: (k) => (k === "data-speed" ? "8" : null) });
  chk(vs().speed === 8 && activeTimer.cleared === true, "app: speed change restarts timer");
  activeTimer = [...timers.values()].pop();
  chk(activeTimer.ms === 112500, "app: 15m at 8x interval is 112.5s, got " + activeTimer.ms);
  const beforePlayStep = stepCalls;
  activeTimer.fn();
  await tick(60);
  chk(stepCalls === beforePlayStep + 1, "app: play timer fires step");
  handlers.keydown.forEach((fn) => fn({ target: { tagName: "BODY" }, key: "p", code: "KeyP", preventDefault() {} }));
  chk(vs().playing === false && activeTimer.cleared === true, "app: P pauses play and clears timer");

  // order submit validation then success
  app.handleAction("trainer-order-side", { getAttribute: (k) => (k === "data-side" ? "long" : null) });
  app.handleAction("trainer-order-submit", { getAttribute: () => null });
  await tick(30);
  chk(vs().orderError === "Стоп должен быть больше 0", "app: order validation error shown before post");
  chk(part("trainerBanner").includes("Стоп должен быть больше 0"), "app: order error rendered in banner");
  vs().order = { side: "long", type: "market", stop: 49161, target: 49761, size_r: 1, riskPct: 0.5, expires_bars: 8 };
  const beforeOrder = calls.length;
  app.handleAction("trainer-order-submit", { getAttribute: () => null });
  await tick(60);
  const orderCall = calls.slice(beforeOrder).find((c) => c.method === "POST" && c.url.endsWith("/orders"));
  chk(!!orderCall, "app: order submit posts to /orders");
  chk(orderCall.body.side === "long" && orderCall.body.type === "market" && orderCall.body.stop === 49161 && orderCall.body.target === 49761 && orderCall.body.size_r === 1 && !("entry" in orderCall.body), "app: market order body omits entry: " + JSON.stringify(orderCall.body));
  chk(vs().session.trades.some((t) => t.id === "trd_6" && t.status === "open"), "app: submitted order appears in session trades");
  chk(part("trainerTradePanel").includes("trd_6") && norm(part("trainerTradePanel")).includes("49 361"), "app: new trade card rendered");
  chk(!vs().orderError, "app: order error cleared after success");

  // modify BE / close / cancel
  const beforeMod = calls.length;
  app.handleAction("trainer-be", { getAttribute: (k) => (k === "data-id" ? "trd_4" : null) });
  await tick(60);
  const modCall = calls.slice(beforeMod).find((c) => c.method === "POST" && c.url.endsWith("/trades/trd_4/modify"));
  chk(modCall && modCall.body.action === "be", "app: BE posts modify action=be");
  const t4 = vs().session.trades.find((t) => t.id === "trd_4");
  chk(t4.stop === 49210 && t4.be_moved === true, "app: BE moves stop to entry in state");
  app.handleAction("trainer-close", { getAttribute: (k) => (k === "data-id" ? "trd_4" : null) });
  await tick(60);
  chk(vs().session.trades.find((t) => t.id === "trd_4").status === "closed", "app: close marks trade closed");
  app.handleAction("trainer-cancel", { getAttribute: (k) => (k === "data-id" ? "trd_5" : null) });
  await tick(60);
  chk(vs().session.trades.find((t) => t.id === "trd_5").status === "cancelled", "app: cancel marks pending trade cancelled");
  chk(vs().session.trades.find((t) => t.id === "trd_6").status === "open", "app: other trades untouched");

  // keyboard B / C act on open trade
  const beforeKb = calls.length;
  handlers.keydown.forEach((fn) => fn({ target: { tagName: "BODY" }, key: "c", code: "KeyC", preventDefault() {} }));
  await tick(60);
  chk(calls.slice(beforeKb).some((c) => c.method === "POST" && c.url.endsWith("/trades/trd_6/modify")), "app: C closes first open trade");

  // finish
  const beforeFinish = calls.length;
  app.handleAction("trainer-finish", { getAttribute: () => null });
  await tick(100);
  chk(calls.slice(beforeFinish).some((c) => c.method === "POST" && c.url.endsWith("/finish")), "app: finish posts /finish");
  chk(vs().finished === true && vs().can_step === false && vs().session.status === "finished", "app: finish marks session finished");
  chk(part("trainerVerdict").includes("Сессия завершена: 3 сделки · 33% · +0.85R"), "app: finish summary rendered in verdict");
  chk(/data-action="trainer-step"[^>]*disabled/.test(part("trainerControls")), "app: step disabled after finish");
  chk(calls.slice(beforeFinish).some((c) => c.url.startsWith("/api/desk/replay/stats?period=")), "app: finish refreshes aggregate stats");

  // reveal: blocked → modal → confirm
  app.handleAction("trainer-reveal", { getAttribute: () => null });
  chk(vs().revealModal === false && vs().actionError && /завершена/.test(vs().actionError), "app: reveal refused on finished session");
  // open clean session via "new" then start
  app.handleAction("trainer-new", { getAttribute: () => null });
  chk(vs().session === null && view().includes("Новая сессия") && view().includes('data-action="trainer-start"'), "app: trainer-new returns to setup");
  const beforeStart = calls.length;
  app.handleAction("trainer-start", { getAttribute: () => null });
  await tick(100);
  const startCall = calls.slice(beforeStart).find((c) => c.method === "POST" && c.url === "/api/desk/replay/sessions");
  chk(!!startCall, "app: trainer-start posts /replay/sessions");
  chk(startCall.body.symbol === "BTCUSD" && startCall.body.tf === "15m" && startCall.body.warmup_bars === 200 && startCall.body.risk_pct === 0.5 && startCall.body.random_start === true && startCall.body.bot_rule_id === null, "app: start body: " + JSON.stringify(startCall.body));
  chk(vs().session && vs().session.id === activeId && vs().bars.length === 488, "app: new session loaded");
  chk(vs().sessions.items[0].id === activeId, "app: new session prepended to sessions list");

  // make session clean to allow reveal
  vs().session.trades = vs().session.trades.filter((t) => t.status !== "open" && t.status !== "pending");
  vs().session.bot = Object.assign({}, vs().session.bot, { trades: [] });
  app.handleAction("trainer-reveal", { getAttribute: () => null });
  chk(vs().revealModal === true && part("trainerControls").includes("Раскрыть будущее?"), "app: reveal opens confirmation modal");
  handlers.keydown.forEach((fn) => fn({ target: { tagName: "BODY" }, key: "Escape", code: "Escape", preventDefault() {} }));
  chk(vs().revealModal === false && !part("trainerControls").includes("Раскрыть будущее?"), "app: Escape closes reveal modal");
  app.handleAction("trainer-reveal", { getAttribute: () => null });
  const beforeReveal = calls.length;
  app.handleAction("trainer-reveal-confirm", { getAttribute: () => null });
  await tick(80);
  const revCall = calls.slice(beforeReveal).find((c) => c.method === "POST" && c.url.endsWith("/reveal"));
  chk(revCall && revCall.body.confirm === true && revCall.body.bars === "all", "app: reveal posts confirm=true bars=all");
  chk(vs().session.revealed === true && vs().finished === true && vs().can_step === false, "app: reveal marks session revealed/finished");
  chk(vs().bars.length === 490, "app: reveal appends future bars to the chart data");
  chk(view().includes("с подсмотром") && view().includes("Будущее раскрыто"), "app: reveal banner shown");
  chk(view().includes("Сессия с подсмотром — торговля недоступна"), "app: trade panel locked after reveal");

  // period switch refreshes stats
  const beforePeriod = calls.length;
  app.handleAction("trainer-period", { getAttribute: (k) => (k === "data-period" ? "7d" : null) });
  await tick(80);
  chk(calls.slice(beforePeriod).some((c) => c.url === "/api/desk/replay/stats?period=7d"), "app: period switch requests /replay/stats?period=7d");
  chk(part("trainerAggregate").includes("7 дней"), "app: aggregate patched for 7d period");

  // delete session
  const beforeDel = calls.length;
  app.handleAction("trainer-delete-session", { getAttribute: (k) => (k === "data-id" ? activeId : null) });
  await tick(80);
  chk(calls.slice(beforeDel).some((c) => c.method === "DELETE" && c.url === "/api/desk/replay/sessions/" + activeId), "app: delete session sends DELETE");
  chk(vs().session === null && vs().sessions.items.every((x) => x.id !== activeId), "app: deleted session removed from state");

  // setup input changes and tf switching reset incompatible bot rule
  vs().setup = Object.assign({}, vs().setup, { botRuleId: "d1_breakout" });
  app.handleAction("trainer-set-tf", { getAttribute: (k) => (k === "data-tf" ? "15m" : null) });
  chk(vs().setup.botRuleId === "", "app: switching tf clears bot rule not available on it");
  app.handleAction("trainer-set-tf", { getAttribute: (k) => (k === "data-tf" ? "1d" : null) });
  chk(vs().setup.tf === "1d" && view().includes('data-tf="1d" aria-pressed="true"'), "app: tf chip switches to 1d");
  handlers.input.forEach((fn) => fn({ target: { matches: (s) => s === "[data-trainer-setup]", getAttribute: (k) => (k === "data-trainer-setup" ? "warmupBars" : null), value: "20", type: "number" } }));
  chk(vs().setup.warmupBars === "20", "app: setup input updates warmup");
  const beforeBadStart = calls.length;
  app.handleAction("trainer-start", { getAttribute: () => null });
  await tick(30);
  chk(!calls.slice(beforeBadStart).some((c) => c.method === "POST" && c.url === "/api/desk/replay/sessions"), "app: invalid warmup does not post");
  chk(vs().setupError && /Warmup должен быть не меньше 50/.test(vs().setupError) && view().includes("Warmup должен быть не меньше 50"), "app: warmup validation error rendered");

  // CSV export triggers download link click
  let clicked = 0;
  const origCreate = document.createElement;
  document.createElement = function (tag) { const el = origCreate(tag); if (tag === "a") { el.click = function () { clicked++; }; } return el; };
  vs().setup = Object.assign({}, vs().setup, { warmupBars: 200 });
  app.handleAction("trainer-start", { getAttribute: () => null });
  await tick(100);
  app.handleAction("trainer-export-csv", { getAttribute: () => null });
  chk(clicked === 1, "app: session CSV export triggers download");
  app.handleAction("trainer-export-journal", { getAttribute: () => null });
  chk(clicked === 2, "app: journal CSV export triggers download");
}

if (failures.length) {
  console.error("FAIL (" + failures.length + "):");
  for (const f of failures) console.error(" -", f);
  process.exit(1);
}
console.log("DESK REPLAY OK (trainer helpers, render states, app flow)");
