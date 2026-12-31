// Runtime smoke test for web/desk_v2.html: the page must paint a decision
// from the snapshot alone, size the lot, and never leak undefined/NaN.
import { readFileSync } from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");

function el(id) {
  return { id, innerHTML: "", textContent: "", className: "", value: "",
    style: {}, dataset: {}, classList: { toggle() {}, add() {}, remove() {} },
    attrs: {}, setAttribute(k, v) { this.attrs[k] = v; },
    getAttribute(k) { return this.attrs[k]; },
    appendChild() {}, querySelectorAll() { return []; },
    onclick: null, oninput: null, click() {} };
}
const els = new Map();
const get = (id) => { if (!els.has(id)) els.set(id, el(id)); return els.get(id); };
const handlers = {};
const document = {
  querySelector: (s) => (s.startsWith("#") ? get(s.slice(1)) : el("anon")),
  querySelectorAll: () => [],
  createElement: () => el("created"),
  getElementById: (id) => get(id),
  addEventListener: (name, fn) => { handlers[name] = fn; },
  dispatchEvent: (ev) => { if (handlers[ev.type]) handlers[ev.type](ev); return true; },
  title: "",
  head: el("head"),
  body: el("body"),
  documentElement: el("html"),
};
const store = new Map();
store.set("ld_journal_v2", JSON.stringify([
  { id: "c1", at: new Date().toISOString(), symbol: "EURUSD", side: "long",
    entry: 1.1, stop: 1.09, tp: 1.13, lots: 0.1, status: "closed",
    exit: 1.12, closed_at: new Date().toISOString(), pnl: 200, r: 2 },
  { id: "o1", at: new Date().toISOString(), symbol: "XAUUSD", side: "short",
    entry: 3700, stop: 3720, tp: 3640, lots: 0.02, status: "open",
    addons_planned: 2, addons_actual: 0 },
]));
const localStorage = {
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
};

const sym = (bias, signal, extra) => Object.assign({
  bias, engine_signal: signal, ai_verdict: signal, price: 1.1, entry: null, sl: null, tp: null,
  holdout_ok: false, veto: true, kill_zone: false,
  scenario_probabilities: { up_pct: 20, down_pct: 40, sideways_pct: 40 },
  ai_plan: "ждать касания зоны", ai_reason: "уровень и тренд",
  entry_rule: { level: null, direction: signal === "sell" ? "short" : "long" },
  reversal_zones: [],
}, extra);

const forecast = {
  snapshot_at: new Date(Date.now() - 5 * 60000).toISOString(),
  created_at: new Date().toISOString(), horizon_hours: 36,
  symbols: {
    EURUSD: sym("short", "sell", { entry: 1.105, sl: 1.095, tp: 1.135, holdout_ok: true, veto: false, price: 1.1 }),
    XAUUSD: sym("none", "neutral", {}),
    GBPJPY: sym("short", "sell", {
      entry_rule: { level: 195.4, direction: "short" },
      spec: { contract: 100000, quote: "JPY", sl_buf: 0.995, tp_buf: 1.008 },
      conditional_plan: { entry: 196.0, stop: 197.085, tp: 193.5, dir: "short",
        conditional: true, actionable: false, source: "zone" },
    }),
    USDJPY: sym("short", "sell", { price: 150, entry: 150, sl: 140, tp: 170,
      entry_rule: { level: 150, direction: "short" } }),
    BTCUSD: sym("none", "neutral", { ai_verdict: "skip", price: 50000,
      ai_reason: "нет данных для плана" }),
  },
};

const routes = {
  "/api/assistant-forecast/latest": forecast,
  "/api/market/quotes": { quotes: { EURUSD: { price: 1.101 }, XAUUSD: { price: 3733 }, GBPJPY: { price: 195.1 } } },
  "/api/indicator": {
    status: "ok", disclaimer: "не вероятность",
    summary: { order: ["EURUSD", "GBPJPY"] },
    symbols: {
      EURUSD: { action: "watch", side: "short", score: 60,
        plan: { trigger: 1.105, sl: 1.11, tp: 1.095, rr: 2, conditional: true },
        reasons: [{ delta: 25, text: "тренды 4/4" }],
        historical: { verified_edge: false } },
      GBPJPY: { action: "observe", side: "short", score: 35, plan: null,
        reasons: [], historical: { verified_edge: false } },
    },
  },
  "/api/thesis": { ok: true },
  "/api/gates": {
    EURUSD: { enabled: false, reason: "holdout failed", snapshot_stale: true, owner_override: false },
    GBPJPY: { enabled: true, reason: "holdout passed", snapshot_stale: true, owner_override: true },
  },
  "/api/alerts": {
    events: [{ kind: "pre", sym: "XAUUSD", ts: "2026-12-15T23:58:30+00:00",
      text: "⏳ <b>XAUUSD</b> — близко, жди подтверждения" }],
    config: { live_send: false },
  },
  "/api/health": {
    ok: true,
    feeds: { ok: false, alerts: ["yahoo: пробник не отвечает",
      "signals_log: сигналов нет 240 ч"],
      feeds: { yahoo: { alive: false }, calendar: { status: "ok" },
        signals: { age_h: 240, stale: true } } },
  },
};
const calls = [];
const fetch = async (url, opts) => {
  calls.push({ url: String(url), method: (opts && opts.method) || "GET" });
  const clean = String(url).split("?")[0];
  return routes[clean]
    ? { ok: true, status: 200, json: async () => routes[clean] }
    : { ok: false, status: 404, json: async () => ({}) };
};

const html = readFileSync(path.join(ROOT, "web", "desk_v2.html"), "utf8");
const code = [...html.matchAll(/<script(?![^>]*src)[^>]*>([\s\S]*?)<\/script>/g)].map((m) => m[1]).join("\n");
const sandbox = { document, fetch, window: {}, location: { search: "" }, localStorage,
  URL: { createObjectURL: () => "blob:" }, Blob: class {}, confirm: () => false,
  setInterval: () => 0, clearInterval: () => {}, console, Date, Math, JSON, Number,
  String, isFinite, setTimeout, URLSearchParams, CustomEvent,
  prompt: (msg, def) => (def != null && def !== "" ? String(def) : "1.11"), alert: () => {} };
vm.createContext(sandbox);
vm.runInContext(readFileSync(path.join(ROOT, "web", "i18n.js"), "utf8"), sandbox, { filename: "i18n.js" });
vm.runInContext(code, sandbox, { filename: "desk_v2.html" });
await new Promise((r) => setTimeout(r, 120));

const text = (id) => String(get(id).innerHTML || "") + String(get(id).textContent || "");
const failures = [];
const chk = (ok, msg) => { if (!ok) failures.push(msg); };
chk(sandbox.window.LD_I18N.t("v2.calibration.low") === "мало данных", "нет перевода пометки low data");
chk(/Можно входить|некуда/.test(text("heroBig")), "нет решения в hero");
chk(/EURUSD/.test(text("planList")) && /XAUUSD/.test(text("planList")), "список плана пуст");
chk(/лот/.test(text("planList")), "нет размера лота");
chk(/1:/.test(text("planList")), "нет R:R");
chk(/условный план/.test(text("planList")), "wait-карточка без условного плана");
chk(/196\.00000/.test(text("planList")) && /197\.08500/.test(text("planList")),
    "карточка не использует серверный conditional_plan");
chk(!/лот<\/div><b>—<\/b>/.test(text("planList")), "прочерк в лоте при наличии плана");
const cards = text("planList").split('<div class="card').slice(1);
const cardOf = (s) => cards.find(c => c.includes(">" + s + "<")) || "";
chk(/0\.01\*/.test(cardOf("USDJPY")) && /нужен депозит ~\$\d+/.test(cardOf("USDJPY")),
    "для 0.01* не показан необходимый депозит");
chk(/пропуск/.test(cardOf("BTCUSD")) && !/<div class="grid">/.test(cardOf("BTCUSD")),
    "skip-карточка BTCUSD рисует пустую сетку");
chk(/снимок 5 мин|снимок \d+ мин/.test(text("fresh")), "свежесть не показана");
chk(/фиды: 2 пробл\./.test(text("feeds")), "статус фидов из /api/health не показан");
chk(/signals_log/.test(get("feeds").title), "причина тревоги (нет сигналов) не в подсказке бейджа");
chk(calls.some(c => c.url === "/api/health"), "страница не спросила /api/health");
chk(/гейты: 2 предупр\./.test(text("gates")), "статус гейтов не показан в шапке");
chk(/stale: EURUSD, GBPJPY/.test(get("gates").title), "stale-гейты не в подсказке бейджа");
chk(/override: GBPJPY/.test(get("gates").title), "owner override не в подсказке бейджа");
chk(/EURUSD, GBPJPY/.test(text("gatesWarn")) && /owner override/.test(text("gatesWarn")),
    "предупреждение о stale/override не показано");
chk(get("gatesWarn").hidden === false, "блок предупреждения скрыт при stale/override");
chk(calls.some(c => c.url === "/api/gates"), "страница не спросила /api/gates");
await sandbox.refreshSnapshot();
chk(calls.some(c => c.url === "/api/thesis?refresh=1"), "кнопка обновления не запросила свежий снимок");
chk(get("btnRefreshSnap").disabled === false, "кнопка обновления осталась disabled");
chk(/снимок/.test(text("status")), "статус снимка не обновился после refresh");
routes["/api/thesis"] = { stale: true };
await sandbox.refreshSnapshot();
chk(/не записан/.test(text("status")), "stale/degraded refresh не показан честно");
routes["/api/thesis"] = { ok: true };
chk(!/undefined|NaN/.test(text("planList") + text("heroWhy") + text("fresh")), "в разметке undefined/NaN");
chk(/EURUSD/.test(text("indList")) && /60\/100/.test(text("indList")),
    "индикатор входа не отрисован на дашборде");
chk(!/undefined|NaN/.test(text("indList")), "undefined/NaN в индикаторе дашборда");

// journal: closed trade shows the fact (R and money), stats are computed,
// an open trade offers to close at the real exit price
chk(/R \+2/.test(text("jlist")), "закрытая сделка без R");
chk(/\+200/.test(text("jlist")), "закрытая сделка без денег");
chk(/100%/.test(text("stats")), "статистика журнала не посчитана");
chk(/аддоны: план 2 · факт 0/.test(text("jlist")), "план/факт аддонов не показаны");
chk(/\+ аддон/.test(text("jlist")), "нет кнопки ручного аддона");
sandbox.bumpAddon("o1", 1);
chk(/аддоны: план 2 · факт 1/.test(text("jlist")), "ручной аддон не записался");
sandbox.bumpAddon("o1", -1);
chk(/аддоны: план 2 · факт 0/.test(text("jlist")), "уменьшение аддона не записалось");
chk(/Закрыть/.test(text("jlist")), "нет кнопки закрытия открытой сделки");
sandbox.closeJournal("o1");
chk(/выход/.test(text("jlist")) && /\+120/.test(text("jlist")) && /2 записей/.test(text("jcount")), "сделка не закрылась");
chk(calls.some(c => c.url === "/api/ui-journal" && c.method === "PUT"),
    "журнал не синхронизируется с сервером после закрытия");
chk(/через \d+ мин/.test(text("alertNext")), "нет обратного отсчёта до закрытия H1");
chk(/близко/.test(text("alertList")), "лента уведомлений пуста");

// language switch: the page must repaint live, not just store a preference
sandbox.window.LD_I18N.setLang("en");
chk(sandbox.window.LD_I18N.lang === "en", "язык не переключился");
chk(document.documentElement.getAttribute("data-lang") === "en", "data-lang не обновился");
chk(/Can enter|Nothing to enter/.test(text("heroBig")), "hero не переведён на английский");
chk(/lot/.test(text("planList")) && /Add to journal/.test(text("planList")), "карточки не переведены");
chk(/snapshot/.test(text("fresh")), "свежесть не переведена");
chk(/feeds: 2 issues/.test(text("feeds")), "статус фидов не переведён");
chk(/gates: 2 warnings/.test(text("gates")), "статус гейтов не переведён");
chk(sandbox.window.LD_I18N.t("v2.calibration.low") === "low data", "пометка low data не переведена");
chk(/Owner override/.test(text("gatesWarn")), "предупреждение о гейтах не переведено");
chk(/profit factor/.test(text("stats")) && /closed/.test(text("stats")), "статистика не переведена");
chk(/exit/.test(text("jlist")), "факт закрытия не переведён");
chk(/add-ons: planned 2 · actual 0/.test(text("jlist")), "аддоны не переведены");
chk(/in \d+ min/.test(text("alertNext")), "обратный отсчёт не переведён");
chk(/heads-up/.test(text("alertList")), "лента уведомлений не переведена");
sandbox.window.LD_I18N.setLang("ru");
chk(/Можно входить|некуда/.test(text("heroBig")), "обратное переключение на русский не сработало");

// clean gates: no stale/override must hide the warning and show enabled count
routes["/api/gates"] = { GBPJPY: { enabled: true, snapshot_stale: false, owner_override: false } };
await sandbox.loadGates();
chk(/гейты: 1 вкл\./.test(text("gates")), "чистые гейты не показаны как ok");
chk(get("gatesWarn").hidden === true, "предупреждение о гейтах не скрылось");
routes["/api/gates"] = {};
await sandbox.loadGates();
chk(/нет данных/.test(text("gates")), "пустой ответ гейтов не показан честно");

// fresh clone / no forecast: root page must explain how to build the first snapshot
routes["/api/assistant-forecast/latest"] = { symbols: {}, status: "no_forecast" };
await sandbox.load();
chk(/Нет сохранённого снимка/.test(text("heroBig")), "пустой снимок не объяснён на главной");
chk(/Обновить снимок/.test(text("heroWhy")) && /chart/.test(text("heroWhy")), "нет ссылок на сбор первого снимка");
chk(get("heroActions").hidden === false && get("btnHeroRefresh").textContent === "Обновить снимок",
    "пустое состояние не предлагает кнопку обновления снимка");
chk(/снимок ещё не создан/.test(text("status")), "статус пустого снимка не показан");
chk(!/undefined|NaN/.test(text("heroWhy") + text("status")), "undefined/NaN в пустом состоянии");

if (failures.length) {
  console.error("FAIL:");
  for (const f of failures) console.error(" -", f);
  process.exit(1);
}
console.log("DESK V2 RENDER OK");
