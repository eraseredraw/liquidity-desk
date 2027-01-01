// Pure-logic test for web/desk SPA: formatting, lifecycle badges, signal
// helpers, freshness, routing, position sizing, journal filters/CSV, risk
// usage, settings helpers and the chart model. No DOM required.
import { readFileSync } from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");
const JS = ["core.js", "ui.js", "views-now.js", "views-instrument.js", "views-journal.js",
  "views-trainer.js", "views-check.js", "views-risk.js", "views-settings.js"];

const sandbox = { console, Date, Math, JSON, Number, String, isFinite, setTimeout, clearTimeout };
sandbox.window = sandbox;
vm.createContext(sandbox);
for (const f of JS) {
  vm.runInContext(readFileSync(path.join(ROOT, "web", "desk", "js", f), "utf8"), sandbox, { filename: f });
}
const LD = sandbox.LD;
const fixture = (name) => JSON.parse(readFileSync(path.join(ROOT, "web", "desk", "fixtures", name), "utf8"));
const now = fixture("now.json");
const health = fixture("health.json");
const signals = fixture("signals.json").items;
const instrument = fixture("instrument_BTCUSD.json");
const accuracy = fixture("accuracy.json");
const rulebook = fixture("rulebook.json");
const honesty = fixture("validation.json");
const risk = fixture("risk.json");
const ramp = fixture("ramp.json");
const settings = fixture("settings.json");
const sig = (id) => signals.find((s) => s.id === id);
const btc = sig("sig_20270101T094500Z_BTCUSD_orb_m15");
const xau = sig("sig_20270101T094000Z_XAUUSD_sweep_reclaim_m15");
const eth = sig("sig_20270101T070000Z_ETHUSD_fvg_retest_m15");
const eur = sig("sig_20270101T090000Z_EURUSD_d1_breakout");
const SOL = sig("sig_20270101T081500Z_SOLUSD_sweep_reclaim_m15");

const failures = [];
const chk = (ok, msg) => { if (!ok) failures.push(msg); };
const NB = "\u00A0";
const MINUS = "\u2212";

// ---------- number formatting ----------
chk(LD.fmtNum(87363.76, 2) === "87" + NB + "363.76", "fmtNum grouping/precision: " + LD.fmtNum(87363.76, 2));
chk(LD.fmtNum(null, 2) === "—" && LD.fmtNum(undefined) === "—" && LD.fmtNum(NaN) === "—", "fmtNum missing → —");
chk(LD.fmtNum(0, 2) === "0.00", "fmtNum zero");
chk(LD.fmtPrice(1.0842, 5) === "1.08420", "fmtPrice precision 5: " + LD.fmtPrice(1.0842, 5));
chk(LD.fmtPrice(null, 2) === "—", "fmtPrice null → —");
chk(LD.fmtSigned(1.4, 2) === "+1.40", "fmtSigned positive: " + LD.fmtSigned(1.4, 2));
chk(LD.fmtSigned(-1.2, 2) === MINUS + "1.20", "fmtSigned negative uses U+2212: " + LD.fmtSigned(-1.2, 2));
chk(LD.fmtSigned(0, 2) === "0.00", "fmtSigned zero without sign");
chk(LD.fmtPct(-1.2, 2) === MINUS + "1.20%", "fmtPct: " + LD.fmtPct(-1.2, 2));
chk(LD.fmtPct(0.05, 2) === "+0.05%", "fmtPct positive: " + LD.fmtPct(0.05, 2));
chk(LD.fmtRate(0.58) === "58%", "fmtRate: " + LD.fmtRate(0.58));
chk(LD.fmtRate(null) === "—", "fmtRate null");
chk(LD.fmtCI([0.49, 0.66]) === "49–66%", "fmtCI: " + LD.fmtCI([0.49, 0.66]));
chk(LD.fmtCI(null) === null, "fmtCI missing → null");
chk(LD.fmtR(1.5) === "+1.50R", "fmtR positive: " + LD.fmtR(1.5));
chk(LD.fmtR(-0.04) === MINUS + "0.04R", "fmtR negative: " + LD.fmtR(-0.04));
chk(LD.fmtR(null) === "—", "fmtR null");
chk(LD.rTone(1) === "good" && LD.rTone(-1) === "short" && LD.rTone(0) === "mut", "rTone mapping");
chk(LD.arrow(2) === "▲" && LD.arrow(-2) === "▼" && LD.arrow(0) === "" && LD.arrow(null) === "", "arrow direction");

// ---------- time ----------
chk(LD.fmtTimeMSK("2027-01-01T09:45:05Z") === "12:45", "fmtTimeMSK UTC+3: " + LD.fmtTimeMSK("2027-01-01T09:45:05Z"));
chk(LD.fmtDateTimeMSK("2027-01-01T09:45:05Z") === "01.01 12:45", "fmtDateTimeMSK: " + LD.fmtDateTimeMSK("2027-01-01T09:45:05Z"));
chk(LD.fmtDateMSK("2027-01-01T22:30:00Z") === "02.01.2027", "fmtDateMSK rolls over to MSK day: " + LD.fmtDateMSK("2027-01-01T22:30:00Z"));
chk(LD.fmtTimeMSK("bad") === "—", "fmtTimeMSK bad → —");
chk(LD.fmtAge(42) === "42 с назад", "fmtAge sec: " + LD.fmtAge(42));
chk(LD.fmtAge(180) === "3 мин назад", "fmtAge min: " + LD.fmtAge(180));
chk(LD.fmtAge(4800) === "1 ч 20 мин назад", "fmtAge hours: " + LD.fmtAge(4800));
chk(LD.fmtShortAge(540) === "9 мин", "fmtShortAge: " + LD.fmtShortAge(540));
chk(LD.fmtDuration(4800) === "1 ч 20 мин", "fmtDuration: " + LD.fmtDuration(4800));
chk(LD.untilText("2027-01-01T11:30:00Z", Date.parse("2027-01-01T10:00:00Z")) === "через 1 ч 30 мин", "untilText future");
chk(LD.untilText("2027-01-01T09:00:00Z", Date.parse("2027-01-01T10:00:00Z")) === "прошло", "untilText past");

// ---------- symbols ----------
chk(LD.pairLabel("BTCUSD") === "BTC/USDT", "pairLabel crypto: " + LD.pairLabel("BTCUSD"));
chk(LD.pairLabel("EURUSD") === "EUR/USD", "pairLabel fx: " + LD.pairLabel("EURUSD"));
chk(LD.pairLabel("XAUUSD") === "XAU/USD", "pairLabel metal: " + LD.pairLabel("XAUUSD"));
chk(LD.instrumentClass("BTCUSD") === "крипта", "class crypto");
chk(LD.instrumentClass("XAUUSD") === "металлы", "class metal");
chk(LD.instrumentClass("EURUSD") === "форекс", "class fx");
chk(LD.defaultPrecision("EURUSD") === 5 && LD.defaultPrecision("USDJPY") === 3 && LD.defaultPrecision("BTCUSD") === 2, "default precision");
chk(LD.precisionOf("EURUSD", settings.watchlist) === 5, "precisionOf from watchlist");

// ---------- lifecycle badges (8 + no_trade/no_stats/preliminary/stale/error) ----------
const allStates = ["watching", "armed", "triggered", "active", "closed_tp", "closed_sl", "closed_timeout", "closed_invalidated"];
for (const st of allStates) chk(!!LD.STATUS[st], "STATUS missing lifecycle state " + st);
const expectedTones = {
  watching: "neutral", armed: "acc", triggered: "dom", active: "good",
  closed_tp: "good", closed_sl: "short", closed_timeout: "neutral", closed_invalidated: "neutral",
  no_trade: "short-outline", no_stats: "dim", preliminary: "acc", stale: "acc", error: "short"
};
const expectedLabels = {
  watching: "наблюдение", armed: "готовься", triggered: "вход", active: "в сделке",
  closed_tp: "тейк", closed_sl: "стоп", closed_timeout: "истёк", closed_invalidated: "отменён",
  no_trade: "не торговать", no_stats: "нет статистики", preliminary: "предварительно", stale: "устарело", error: "ошибка данных"
};
for (const [st, tone] of Object.entries(expectedTones)) {
  const html = LD.statusBadge(st);
  chk(html.includes('data-state="' + st + '"'), "badge data-state for " + st);
  chk(html.includes('data-tone="' + tone + '"'), "badge tone for " + st + " expected " + tone + " got " + html);
  chk(html.includes(expectedLabels[st]), "badge RU label for " + st + ": " + html);
  chk(html.includes("ld-status-sym"), "badge symbol for " + st);
}
chk(LD.statusBadge("preliminary", { label: "предварительно (n=18)" }).includes("предварительно (n=18)"), "badge custom label");
chk(LD.statusBadge("unknown_state").includes("unknown_state"), "badge unknown state degrades");
LD.setLang("en");
chk(LD.statusBadge("triggered").includes("entry"), "EN label triggered");
chk(LD.statusBadge("no_trade").includes("do not trade"), "EN label no_trade");
chk(LD.statusBadge("stale").includes("stale"), "EN label stale");
LD.setLang("ru");
chk(LD.statusBadge("triggered").includes("вход"), "back to RU label");

// ---------- signal helpers ----------
chk(LD.signalVerdict(btc) === "ok", "btc verdict ok: " + LD.signalVerdict(btc));
chk(LD.signalVerdict(xau) === "preliminary", "xau n=18 no OOS → preliminary: " + LD.signalVerdict(xau));
chk(LD.signalVerdict(eth) === "no_trade", "eth avg_r ≤ 0 → no_trade: " + LD.signalVerdict(eth));
chk(LD.signalVerdict(Object.assign({}, btc, { stats: null })) === "no_stats", "no stats → no_stats");
chk(LD.signalVerdict(Object.assign({}, btc, { stats: { n: 0 } })) === "no_stats", "n=0 → no_stats");
chk(LD.signalVerdict(Object.assign({}, eur, { rulebook_status: "retired" })) === "no_trade", "retired rule → no_trade");
chk(LD.signalVerdict(Object.assign({}, btc, { stats: { n: 40, hit_rate: 0.5, oos_hit_rate: null, avg_r: 0.2 } })) === "preliminary", "missing OOS → preliminary");
chk(LD.statsLine(btc.stats) === "n=120 · hit 58% · OOS 55% · +0.21R · 95% ДИ 49–66%", "statsLine: " + LD.statsLine(btc.stats));
chk(LD.statsLine(xau.stats).includes("нет OOS"), "statsLine marks missing OOS");
chk(LD.statsLine(null) === "нет статистики", "statsLine null");
chk(LD.verdictBadges(btc) === "", "ok signal has no verdict badge");
chk(LD.verdictBadges(xau).includes("предварительно (n=18)") && LD.verdictBadges(xau).includes("нет OOS"), "preliminary badge with n and no OOS: " + LD.verdictBadges(xau));
chk(LD.verdictBadges(eth).includes("не торговать"), "no_trade badge");
chk(LD.signalTitle(btc) === "LONG BTC/USDT 15m", "signalTitle: " + LD.signalTitle(btc));
chk(LD.entryPrice(btc) === 87350 && LD.stopPrice(btc) === 87100 && LD.signalRR(btc) === 2, "plan prices from signal");
chk(LD.entryPrice({ entry: { zone: [100, 110] } }) === 105, "entry price from zone midpoint");
const noRr = Object.assign({}, btc); delete noRr.rr;
chk(Math.abs(LD.signalRR(noRr) - 1) < 1e-9, "R:R derived from entry/stop/target: " + LD.signalRR(noRr));
chk(LD.targetSummary(btc, 2).includes("TP1 87" + NB + "600.00 (+1.00R)"), "targetSummary: " + LD.targetSummary(btc, 2));
chk(LD.invalidationText(btc).includes("закрытие 15m бара ниже 87 100") && LD.invalidationText(btc).includes("истечение окна"), "invalidationText");

// ---------- freshness ----------
const freshHealth = JSON.parse(JSON.stringify(health));
freshHealth.data.sources.forEach((s) => { s.age_sec = 60; s.stale = false; });
freshHealth.data.stale = false;
let fi = LD.freshnessInfo(freshHealth);
chk(fi.level === "fresh" && !fi.stale && fi.ageSec === 60, "fresh health: " + JSON.stringify(fi));
const lateHealth = JSON.parse(JSON.stringify(freshHealth));
lateHealth.data.sources[0].age_sec = 180;
fi = LD.freshnessInfo(lateHealth);
chk(fi.level === "late" && !fi.stale && /задержка 3 мин/.test(fi.text), "late health: " + JSON.stringify(fi));
const staleHealth = JSON.parse(JSON.stringify(freshHealth));
staleHealth.data.sources[0].age_sec = 400;
fi = LD.freshnessInfo(staleHealth);
chk(fi.level === "stale" && fi.stale, "stale by age > 5×: " + JSON.stringify(fi));
chk(LD.freshnessInfo(staleHealth, 600).level === "late", "custom stale threshold");
const deadSentinel = JSON.parse(JSON.stringify(freshHealth));
deadSentinel.sentinel.alive = false;
fi = LD.freshnessInfo(deadSentinel);
chk(fi.level === "stale" && fi.text === "sentinel не отвечает", "dead sentinel → stale: " + JSON.stringify(fi));
chk(LD.freshnessInfo(null).level === "unknown", "no health → unknown");
chk(LD.isStaleNow({ instruments: [{ stale: true }] }, freshHealth) === true, "stale instrument marks screen stale");
chk(LD.isStaleNow({ instruments: [{ stale: false }] }, freshHealth) === false, "fresh instruments not stale");

// ---------- source badges / Russian verdict labels / training ----------
chk(LD.sourceLabel("backtest") === "бэктест" && LD.sourceLabel("forward") === "форвард" && LD.sourceLabel("live") === "живой" && LD.sourceLabel("paper") === "бумажный", "sourceLabel ru");
chk(LD.sourceBadge("backtest").includes(">бэктест<") && LD.sourceBadge("forward").includes(">форвард<") && LD.sourceBadge("live").includes(">живой<"), "sourceBadge ru labels");
chk(LD.sourceBadge(null).includes("—"), "sourceBadge missing → dash");
chk(LD.recordedBeforeOutcome({ source: "forward" }) === true && LD.recordedBeforeOutcome({ source: "live" }) === true, "recordedBeforeOutcome forward/live");
chk(LD.recordedBeforeOutcome({ source: "backtest" }) === false && LD.recordedBeforeOutcome({ source: "paper" }) === false && LD.recordedBeforeOutcome({}) === false, "recordedBeforeOutcome not backtest/paper");
chk(LD.verdictLabel("active") === "можно торговать" && LD.verdictLabel("probation") === "предварительно" && LD.verdictLabel("insufficient") === "мало данных" && LD.verdictLabel("no_edge") === "не торговать" && LD.verdictLabel("retired") === "выведено", "verdictLabel ru");
chk(LD.verdictLabel("active", { rule: true }) === "активно" && LD.verdictLabel("probation", { rule: true }) === "на испытании" && LD.verdictLabel("retired", { rule: true }) === "выведено", "rule status labels ru");
for (const v of ["active", "probation", "insufficient", "no_edge", "retired"]) {
  const b = LD.verdictBadge(v);
  chk(!/>\s*(active|probation|insufficient|no_edge|retired)\s*</.test(b) && !/\b(active|probation|insufficient|no_edge|retired)\b/.test(b.replace(/<[^>]+>/g, "")), "verdictBadge ru for " + v + ": " + b);
}
chk(LD.trainingOf({ training: { active: true, session_id: "s1", cursor_bar_utc: "2026-12-29T13:45:00Z" } }).session_id === "s1", "trainingOf top-level");
chk(LD.trainingOf({ instruments: [{ symbol: "BTCUSD" }, { symbol: "SOLUSD", training: { active: true, session_id: "s2" } }] }).session_id === "s2", "trainingOf per-instrument");
chk(LD.trainingOf({ active: true, session_id: "s3" }).session_id === "s3", "trainingOf direct object");
chk(LD.trainingOf({ training: { active: false } }) === null && LD.trainingOf(null) === null && LD.trainingOf({ instruments: [] }) === null, "trainingOf inactive/none");
chk(LD.fmtRCI([0.14, 0.28]) === "+0.14R…+0.28R", "fmtRCI: " + LD.fmtRCI([0.14, 0.28]));
chk(LD.fmtRCI(null) === null && LD.fmtRCI([1]) === null, "fmtRCI invalid");

// ---------- routing ----------
const rNow = LD.parseRoute("#/now");
chk(rNow.name === "now", "route #/now");
chk(LD.parseRoute("").name === "now" && LD.parseRoute("#/").name === "now", "empty hash → now");
chk(LD.parseRoute("#/journal").name === "journal", "route journal");
chk(LD.parseRoute("#/check").name === "check", "route check");
chk(LD.parseRoute("#/honesty").name === "check", "legacy #/honesty alias maps to check");
chk(LD.routeHash("check") === "#/check", "routeHash check");
chk(LD.parseRoute("#/risk").name === "risk", "route risk");
chk(LD.parseRoute("#/settings").name === "settings", "route settings");
const rInst = LD.parseRoute("#/instrument/btcusd");
chk(rInst.name === "instrument" && rInst.params.symbol === "BTCUSD", "route instrument upper-cases symbol");
chk(LD.routeHash("instrument", { symbol: "ethusd" }) === "#/instrument/ETHUSD", "routeHash instrument");
chk(LD.routeHash("journal") === "#/journal", "routeHash journal");
chk(LD.parseRoute("#/bogus").name === "now" && LD.parseRoute("#/bogus").unknown === "bogus", "unknown route falls back to now");
chk(LD.parseRoute("#/trainer").name === "trainer", "route trainer");
chk(LD.routeHash("trainer") === "#/trainer", "routeHash trainer");

// ---------- forward status ----------
let fs = LD.forwardStatus({ status: { alive: true, age_sec: 180 }, sample: { n_signals: 37 } });
chk(fs.tone === "good" && fs.alive === true && fs.started === true && fs.label === "жив", "forwardStatus alive: " + JSON.stringify(fs));
fs = LD.forwardStatus({ status: { alive: false, age_sec: 7200 }, sample: { n_signals: 37 } });
chk(fs.tone === "short" && fs.alive === false && /мёртв/.test(fs.label) && /2 ч/.test(fs.label), "forwardStatus dead: " + JSON.stringify(fs));
fs = LD.forwardStatus({ status: { alive: true, age_sec: 60 }, sample: { n_signals: 0 } });
chk(fs.tone === "mut" && fs.alive === false && fs.started === false && /не запущен/.test(fs.label), "forwardStatus not started: " + JSON.stringify(fs));
fs = LD.forwardStatus(null);
chk(fs.tone === "mut" && /нет данных/.test(fs.label), "forwardStatus null: " + JSON.stringify(fs));

// ---------- 7 tabs in index.html ----------
const indexHtml = readFileSync(path.join(ROOT, "web", "desk", "index.html"), "utf8");
const navKeys = [...indexHtml.matchAll(/data-nav="([a-z]+)"/g)].map((m) => m[1]);
chk(navKeys.join(",") === "now,instrument,journal,trainer,check,risk,settings", "index.html: 7 tabs in order: " + navKeys.join(","));
chk(indexHtml.includes('href="#/trainer"') && indexHtml.includes("Тренажёр"), "index.html: trainer tab link/label");
chk(indexHtml.includes("/js/views-trainer.js"), "index.html: loads views-trainer.js");
chk(!/честн/i.test(indexHtml), "index.html: no word «честность»");

// ---------- position sizing ----------
let ps = LD.positionSize({ equity: 1000, riskPct: 0.5, entry: 100, stop: 90, target: 120 });
chk(ps.ok && ps.riskUsd === 5 && Math.abs(ps.size - 0.5) < 1e-9 && ps.cost === 50 && Math.abs(ps.rr - 2) < 1e-9 && ps.direction === "long", "positionSize long: " + JSON.stringify(ps));
ps = LD.positionSize({ equity: 1000, riskPct: 1, entry: 100, stop: 110, target: 80 });
chk(ps.ok && ps.direction === "short" && Math.abs(ps.rr - 2) < 1e-9, "positionSize short");
ps = LD.positionSize({ equity: 0, riskPct: 0, entry: 100, stop: 90 });
chk(!ps.ok && ps.errors.equity && ps.errors.riskPct, "positionSize validation equity/risk");
ps = LD.positionSize({ equity: 1000, riskPct: 0.5, entry: 100, stop: 100 });
chk(!ps.ok && /не может равняться/.test(ps.errors.stop), "positionSize stop==entry error");
ps = LD.positionSize({ equity: 1000, riskPct: 0.5, entry: 100, stop: 90, target: 95 });
chk(ps.ok && ps.rr === null, "positionSize ignores target on wrong side");

// ---------- journal filters + CSV ----------
const nowMs = Date.parse("2027-01-01T10:00:00Z");
const defF = LD.views.journal.defaultFilters();
chk(LD.views.journal.filterItems(signals, defF, nowMs).length === signals.length, "journal default filter keeps all (30d)");
const withOld = signals.concat([Object.assign({}, btc, { id: "old", known_at_utc: "2026-11-01T00:00:00Z" })]);
chk(LD.views.journal.filterItems(withOld, { period: "30d" }, nowMs).length === signals.length, "30d period drops old record");
chk(LD.views.journal.filterItems(withOld, { period: "7d" }, nowMs).length === signals.length, "7d period keeps last week");
chk(LD.views.journal.filterItems(withOld, { period: "all" }, nowMs).length === signals.length + 1, "all period keeps everything");
chk(LD.views.journal.filterItems(signals, { period: "all", status: "closed_tp" }, nowMs).length === 3, "status filter closed_tp");
chk(LD.views.journal.filterItems(signals, { period: "all", status: "closed_tp" }, nowMs).every((s) => s.status === "closed_tp"), "status filter exact");
chk(LD.views.journal.filterItems(signals, { period: "all", direction: "short" }, nowMs).length === 3, "direction filter short");
chk(LD.views.journal.filterItems(signals, { period: "all", symbol: "XAUUSD" }, nowMs).length === 3, "symbol filter XAUUSD");
chk(LD.views.journal.filterItems(signals, { period: "all", rule: "fvg_retest_m15" }, nowMs).length === 2, "rule filter fvg");
chk(LD.views.journal.filterItems(signals, { period: "all", oosOnly: true }, nowMs).length === 0, "oosOnly without oos field drops all");
chk(LD.views.journal.filterItems(signals.map((s, i) => i === 0 ? Object.assign({}, s, { oos: true }) : s), { period: "all", oosOnly: true }, nowMs).length === 1, "oosOnly keeps oos=true");
chk(LD.views.journal.filtersActive(defF) === false, "default filters not active");
chk(LD.views.journal.filtersActive(Object.assign({}, defF, { status: "closed_tp" })) === true, "status makes filters active");
const csv = LD.views.journal.toCSV(signals);
const csvLines = csv.trim().split("\n");
chk(csvLines.length === signals.length + 1, "CSV row count: " + csvLines.length);
chk(csvLines[0].startsWith("id,known_at_utc,symbol,tf,rule_id,rule_version"), "CSV header");
chk(csvLines[1].includes("sig_20270101T094500Z_BTCUSD_orb_m15") && csvLines[1].includes(",triggered,"), "CSV first row content");
const csvEsc = LD.views.journal.toCSV([Object.assign({}, btc, { setup_name: 'ORB, "M15"' })]);
chk(csvEsc.includes('"ORB, ""M15"""'), "CSV escapes commas and quotes: " + csvEsc.split("\n")[1]);

// ---------- risk usage + calc ----------
const usage = LD.views.risk.computeUsage(risk);
chk(usage.usedR === 1 && usage.limitR === 4 && usage.remainingR === 3 && usage.pct === 25 && !usage.blocked, "usage fixture: " + JSON.stringify(usage));
const positiveRisk = { account: risk.account, today: { realized_r: 3.1616, open_risk_r: 0.5, remaining_daily_r: 4, trades_closed: 4 } };
const uPos = LD.views.risk.computeUsage(positiveRisk);
chk(uPos.limitR === 4 && uPos.usedR === 0.5 && Math.abs(uPos.pct - 12.5) < 1e-9 && !uPos.blocked, "usage: positive PnL does not increase usage: " + JSON.stringify(uPos));
const profitOnly = { account: risk.account, today: { realized_r: 3.1616, open_risk_r: 0, remaining_daily_r: 4, trades_closed: 2 } };
const uProfit = LD.views.risk.computeUsage(profitOnly);
chk(uProfit.usedR === 0 && uProfit.pct === 0 && !uProfit.blocked, "usage: profit only → 0%: " + JSON.stringify(uProfit));
const lossRisk = { account: risk.account, today: { realized_r: -1, open_risk_r: 0.5, remaining_daily_r: 3, trades_closed: 1 } };
const uLoss = LD.views.risk.computeUsage(lossRisk);
chk(uLoss.limitR === 4 && uLoss.usedR === 1.5 && Math.abs(uLoss.pct - 37.5) < 1e-9 && !uLoss.blocked, "usage: realized loss + open risk: " + JSON.stringify(uLoss));
const blockedRisk = { account: risk.account, today: { realized_r: -4, open_risk_r: 0, remaining_daily_r: 0, trades_closed: 3 } };
const uBlocked = LD.views.risk.computeUsage(blockedRisk);
chk(uBlocked.blocked === true && uBlocked.pct === 100 && uBlocked.usedR === 4 && uBlocked.limitR === 4, "usage blocked when loss reaches daily limit: " + JSON.stringify(uBlocked));
const emptyRisk = { account: {}, today: {} };
const uEmpty = LD.views.risk.computeUsage(emptyRisk);
chk(uEmpty.pct === null && !uEmpty.blocked, "usage missing data → null pct");
const calc = LD.views.risk.calcState({
  settings, calc: { symbol: "BTCUSD", entry: 87350, stop: 87100, target: 87800, riskPct: 0.5, equity: 1000 }
});
chk(calc.symbol === "BTCUSD" && calc.precision === 2 && calc.result.ok, "calcState ok");
chk(Math.abs(calc.result.size - 0.02) < 1e-9 && Math.abs(calc.result.cost - 1747) < 1e-6 && calc.result.riskUsd === 5 && Math.abs(calc.result.rr - 1.8) < 1e-9, "calcState numbers: " + JSON.stringify(calc.result));
const calcBad = LD.views.risk.calcState({ settings, calc: { symbol: "BTCUSD", entry: "", stop: "", riskPct: 0.5, equity: 1000 } });
chk(!calcBad.result.ok && calcBad.result.errors.entry && calcBad.result.errors.stop, "calcState inline errors");

// ---------- settings helpers ----------
chk(LD.views.settings.availableToAdd(settings, settings.watchlist, "").length === 3, "availableToAdd excludes watchlist");
chk(LD.views.settings.availableToAdd(settings, settings.watchlist, "jpy").length === 1, "availableToAdd query");
chk(LD.views.settings.normWatchlist(["BTCUSD", { symbol: "BTCUSD" }, { symbol: "ETHUSD", name: "Ethereum" }]).length === 2, "normWatchlist dedupes");
const form = LD.views.settings.formFromSettings(settings);
chk(form.watchlist.length === 5 && form.timeframes.length === 3 && form.locale === "ru" && form.risk.risk_per_trade_pct === 0.5, "formFromSettings");
const formEmpty = LD.views.settings.formFromSettings({});
chk(formEmpty.watchlist.length === 0 && formEmpty.locale === "ru" && formEmpty.risk.max_open_positions === 3, "formFromSettings defaults");

// ---------- instrument model ----------
const plan = LD.views.instrument.pickPlanSignal(instrument);
chk(plan && plan.status === "triggered", "pickPlanSignal prefers triggered");
const bars = LD.views.instrument.validBars(instrument);
chk(bars.length === 32 && bars.every((b, i) => i === 0 || b.time > bars[i - 1].time), "validBars sorted unique");
const dirtyBars = LD.views.instrument.validBars({ candles: { bars: [
  { time: "2027-01-01T00:00:00Z", open: 0, high: 1, low: 0, close: 1, volume: 1 },
  { time: "2027-01-01T00:15:00Z", open: 1, high: 0.5, low: 1, close: 1, volume: 1 },
  { time: "2027-01-01T00:30:00Z", open: 1, high: 2, low: 0.5, close: 1.5, volume: 10 },
  { time: "2027-01-01T00:30:00Z", open: 1, high: 2, low: 0.5, close: 1.5, volume: 10 }
] } });
chk(dirtyBars.length === 1 && dirtyBars[0].close === 1.5, "validBars drops zero/high<low/duplicates");
const model = LD.views.instrument.chartModel(instrument, plan);
chk(model.bars.length === 32 && model.precision === 2, "chartModel bars/precision");
const titles = model.lines.map((l) => l.title).join(" | ");
chk(titles.includes("вход 87" + NB + "350.00") && titles.includes("стоп 87" + NB + "100.00") && titles.includes("TP1 87" + NB + "600.00"), "chartModel plan lines: " + titles);
chk(model.lines.some((l) => l.tone === "dom") && model.lines.some((l) => l.tone === "short") && model.lines.some((l) => l.tone === "good"), "chartModel line tones");
const mutLines = model.lines.filter((l) => l.tone === "mut");
chk(mutLines.length === 1 && /поддержка 87/.test(mutLines[0].title), "chartModel level lines skip duplicates: " + mutLines.map((l) => l.title).join(" | "));
const planPrices = model.lines.filter((l) => l.tone !== "mut").map((l) => l.price);
chk(mutLines.every((l) => !planPrices.some((p) => Math.abs(p - l.price) < 1e-9)), "chartModel levels do not duplicate plan prices");
chk(model.markers.length === 2 && model.markers.every((m) => m.shape === "arrowUp" && /LONG · \d\d:\d\d/.test(m.text)), "chartModel markers: " + JSON.stringify(model.markers));
chk(model.zones.length === 3, "chartModel zones");
const watchingModel = LD.views.instrument.chartModel(instrument, eth);
chk(!watchingModel.lines.some((l) => l.tone === "dom"), "watching signal does not draw entry line");

// ---------- accuracy group matching ----------
const g = LD.views.instrument.findAccuracyGroup(accuracy, btc);
chk(g && g.rule_id === "orb_m15" && g.n === 120, "findAccuracyGroup matches rule+symbol+tf");
chk(LD.views.instrument.findAccuracyGroup(accuracy, Object.assign({}, btc, { symbol: "NOPE" })) === null, "findAccuracyGroup missing → null");

// ---------- rulebook sanity (fixture shape used by honesty screen) ----------
chk(rulebook.rules.length === 4 && honesty.verdict === "caveats", "fixtures parse");
chk(ramp.chains.length === 1 && ramp.chains[0].legs.length === 2, "ramp fixture");

if (failures.length) {
  console.error("FAIL (" + failures.length + "):");
  for (const f of failures) console.error(" -", f);
  process.exit(1);
}
console.log("DESK SPA CORE OK (" + (allStates.length + 5) + " badge states, " + signals.length + " fixture signals)");
