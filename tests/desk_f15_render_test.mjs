// F15 runtime smoke test: B6а zone ladder, B6б signals feed, B7 desk
// portfolio tabs with hash deep links (#desk/positions, #desk/risk-limits,
// #desk/trade-history, #desk/capital-flow), honest empty/error states.
import { readFileSync } from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");
const read = (rel) => readFileSync(path.join(ROOT, rel), "utf8");
const inlineCode = (html) =>
  [...html.matchAll(/<script(?![^>]*src)[^>]*>([\s\S]*?)<\/script>/g)]
    .map((m) => m[1]).join("\n");

const B7 = ["positions", "risk-limits", "trade-history", "capital-flow"];
const failures = [];
const chk = (ok, msg) => { if (!ok) failures.push(msg); };

class CustomEventShim {
  constructor(type, init) { this.type = type; this.detail = init && init.detail; }
}

function makeEl(id) {
  const classes = new Set();
  const el = {
    id, innerHTML: "", textContent: "", className: "", value: "",
    style: {}, dataset: {}, attrs: {}, children: [], parentNode: null,
    hidden: true, disabled: false,
    classList: {
      add(c) { classes.add(c); },
      remove(c) { classes.delete(c); },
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
    appendChild(child) { if (child) { this.children.push(child); child.parentNode = this; } return child; },
    removeChild(child) {
      const i = this.children.indexOf(child);
      if (i >= 0) this.children.splice(i, 1);
      if (child) child.parentNode = null;
      return child;
    },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    focus() {}, click() {}, set onclick(fn) { this._onclick = fn; },
    get onclick() { return this._onclick; },
  };
  return el;
}

function makeStorage(seed = {}) {
  const store = new Map(Object.entries(seed).map(([k, v]) => [k, String(v)]));
  return {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k),
  };
}

function forecastFixture() {
  return {
    snapshot_at: new Date(Date.now() - 5 * 60000).toISOString(),
    created_at: new Date().toISOString(), horizon_hours: 36,
    symbols: {
      XAUUSD: {
        bias: "none", engine_signal: "buy", price: 3700,
        holdout_ok: false, veto: true, kill_zone: true,
        entry_rule: { level: null, direction: "long" },
        reversal_zones: [
          { basis: "zone_above", level: 3731.3, direction_after_touch: "down",
            reaction_probability_pct: 62,
            condition: "<img src=x onerror=1> касание" },
          { basis: "zone_below", level: 3662.3, direction_after_touch: "up",
            reaction_probability_pct: 58, condition: "касание и закрытие" },
        ],
        scenario_probabilities: { up_pct: 10, down_pct: 40, sideways_pct: 50 },
      },
      EURUSD: {
        bias: "short", engine_signal: "sell", price: 1.1,
        entry: 1.095, sl: 1.1, tp: 1.085,
        holdout_ok: true, veto: false, kill_zone: false,
        conditional_plan: { entry: 1.095, stop: 1.1, tp: 1.085, dir: "short", conditional: true },
        entry_rule: { level: 1.095, direction: "short" },
        reversal_zones: [],
      },
      GBPJPY: {
        bias: "none", engine_signal: "sell", price: 196,
        holdout_ok: true, veto: false, kill_zone: false,
        entry_rule: { level: null, direction: "short" },
        reversal_zones: [],
      },
      AUDUSD: {
        bias: "none", engine_signal: "neutral", price: 0.67,
        holdout_ok: false, veto: false, kill_zone: false,
        entry_rule: { level: null, direction: "none" },
        reversal_zones: [],
      },
      NZDUSD: {
        bias: "none", engine_signal: "neutral", price: 0.61,
        holdout_ok: false, veto: false, kill_zone: false,
        entry_rule: { level: null, direction: "none" },
        reversal_zones: [],
      },
    },
  };
}

function indicatorFixture() {
  return {
    status: "ok",
    symbols: {
      EURUSD: {
        action: "entry", side: "short", score: 90, engine_signal: "sell",
        holdout_ok: true, gates: { no_veto: true, kill_zone: false },
        plan: { trigger: 1.095, sl: 1.1, tp: 1.085, rr: 2, conditional: true },
      },
      AUDUSD: {
        action: "watch", side: "long", score: 77.5, engine_signal: "neutral",
        holdout_ok: false, gates: { no_veto: true, kill_zone: false },
        plan: { trigger: 0.66, sl: 0.65, tp: 0.68, rr: 2, conditional: true },
      },
      NZDUSD: {
        action: "observe", side: "long", score: 30, engine_signal: "neutral",
        holdout_ok: false, gates: { no_veto: true, kill_zone: false },
        plan: null,
      },
    },
  };
}

function forecastEmpty() {
  return {
    snapshot_at: new Date(Date.now() - 5 * 60000).toISOString(),
    created_at: new Date().toISOString(), horizon_hours: 36,
    symbols: {
      EURUSD: {
        bias: "none", engine_signal: "neutral", price: 1.1,
        holdout_ok: false, veto: false, kill_zone: false,
        entry_rule: { level: null, direction: "none" },
        reversal_zones: [],
      },
    },
  };
}

function seedJournal() {
  return JSON.stringify([
    { id: "c1", at: "2026-12-18T10:00:00Z", symbol: "EURUSD", side: "long",
      entry: 1.1, stop: 1.09, tp: 1.13, lots: 0.1, status: "closed",
      exit: 1.12, closed_at: "2026-12-18T18:00:00Z", pnl: 200, r: 2 },
    { id: "o1", at: "2026-12-19T10:00:00Z", symbol: "XAUUSD", side: "short",
      entry: 3700, stop: 3720, tp: 3640, lots: 0.02, status: "open",
      addons_planned: 2, addons_actual: 0 },
  ]);
}

async function runPage({
  hash = "", journal = seedJournal(), risk = "3", equity = "1500",
  forecast = forecastFixture(), indicator = indicatorFixture(),
  sizing = { limits: { max_risk_pct: 2, min_risk_pct: 0.5, kelly_fraction: 0.25 }, rule: "quarter Kelly" },
  sizingStatus = 200,
} = {}) {
  const els = new Map();
  const get = (id) => { if (!els.has(id)) els.set(id, makeEl(id)); return els.get(id); };
  get("b7Positions").hidden = false;
  get("b7RiskLimits").hidden = true;
  get("b7TradeHistory").hidden = true;
  get("b7CapitalFlow").hidden = true;

  const navButtons = ["plan", "journal", "deep", "desk", "set"].map((tab) => {
    const b = makeEl("nav-" + tab);
    b.dataset.tab = tab;
    return b;
  });
  const b7Buttons = B7.map((slug) => {
    const b = makeEl("b7-" + slug);
    b.dataset.b7 = slug;
    b.className = slug === "positions" ? "act on" : "act";
    if (slug === "positions") b.setAttribute("aria-selected", "true");
    else b.setAttribute("aria-selected", "false");
    return b;
  });
  const documentHandlers = new Map();
  const document = {
    readyState: "complete", title: "", hidden: false,
    activeElement: makeEl("active"), documentElement: makeEl("html"),
    head: makeEl("head"), body: makeEl("body"),
    createElement: (tag) => makeEl(tag),
    getElementById: (id) => get(id),
    querySelector: (sel) => {
      if (typeof sel !== "string") return null;
      if (sel.startsWith("#")) return get(sel.slice(1));
      const m = /^nav button\[data-tab="([^"]+)"\]$/.exec(sel);
      if (m) return navButtons.find((b) => b.dataset.tab === m[1]) || null;
      return null;
    },
    querySelectorAll: (sel) => {
      if (sel === "nav button") return navButtons;
      if (sel === "#b7Tabs button") return b7Buttons;
      return [];
    },
    addEventListener(type, fn) {
      if (!documentHandlers.has(type)) documentHandlers.set(type, []);
      documentHandlers.get(type).push(fn);
    },
    removeEventListener() {},
    dispatchEvent(ev) {
      for (const fn of documentHandlers.get(ev && ev.type) || []) {
        try { fn(ev); } catch (e) {}
      }
      return true;
    },
  };

  const routes = {
    "/api/assistant-forecast/latest": forecast,
    "/api/alerts": { events: [], config: { live_send: false } },
    "/api/health": {
      ok: true, thesis_cache_age_s: 60, provider: "test",
      substituted_count: 0, no_source_count: 0, feeds: { ok: true, alerts: [] },
    },
    "/api/healthz": { ts: new Date().toISOString() },
    "/api/projection": { status: "ok", symbols: {} },
    "/api/indicator": indicator,
    "/api/market/quotes": { quotes: {} },
    "/api/ui-journal": { ok: true, entries: [] },
    "/api/agents": {
      ok: true, mode: "research/demo", read_only: true, orders_sent: false,
      count: 10, events_total: 0, seats_with_events: 0, seats: [],
      source: "agent_events.jsonl", note: "test",
    },
    "/api/desk/events": { events: [], count: 0, source: "agent_events.jsonl" },
    "/api/sizing": sizing,
  };
  let currentSizingStatus = sizingStatus;
  const fetch = async (url, opts) => {
    const clean = String(url).split("?")[0];
    if (clean === "/api/sizing" && currentSizingStatus !== 200) {
      return { ok: false, status: currentSizingStatus, json: async () => ({}) };
    }
    if (clean === "/api/ui-journal" && opts && opts.method === "PUT") {
      let sent = [];
      try { sent = (JSON.parse(opts.body || "{}").entries) || []; } catch (e) {}
      return { ok: true, status: 200, json: async () => ({ ok: true, entries: sent }) };
    }
    if (routes[clean]) return { ok: true, status: 200, json: async () => routes[clean] };
    return { ok: false, status: 404, json: async () => ({}) };
  };

  const location = { pathname: "/", search: "", hash, href: "http://127.0.0.1/" + hash };
  const winHandlers = new Map();
  const localStorage = makeStorage({
    ld_journal_v2: journal, ld_risk: risk, ld_equity: equity,
  });
  const windowObj = {
    document, location, localStorage,
    addEventListener(type, fn) {
      if (!winHandlers.has(type)) winHandlers.set(type, []);
      winHandlers.get(type).push(fn);
    },
  };
  const fastSetTimeout = (fn, ms) => (ms <= 200 ? setTimeout(fn, ms) : 0);
  const sandbox = {
    window: windowObj, document, location, fetch, localStorage,
    URL: { createObjectURL: () => "blob:" }, Blob: class {},
    confirm: () => false, prompt: () => null, alert: () => {},
    setInterval: () => 0, clearInterval: () => {},
    setTimeout: fastSetTimeout, clearTimeout: () => {},
    requestAnimationFrame: () => 0, console, Date, Math, JSON, Number,
    String, Array, Object, Promise, isFinite, URLSearchParams,
    CustomEvent: CustomEventShim,
  };
  vm.createContext(sandbox);
  vm.runInContext(read("web/i18n.js"), sandbox, { filename: "i18n.js" });
  vm.runInContext(read("web/shell.js"), sandbox, { filename: "shell.js" });
  vm.runInContext(inlineCode(read("web/desk_v2.html")), sandbox, { filename: "desk_v2.html" });
  await new Promise((r) => setTimeout(r, 180));

  function dispatchWindow(type) {
    for (const fn of winHandlers.get(type) || []) {
      try { fn({ type }); } catch (e) {}
    }
  }
  return { sandbox, get, navButtons, b7Buttons, routes, location, dispatchWindow,
    setSizingStatus: (v) => { currentSizingStatus = v; } };
}

const text = (get, id) => String(get(id).innerHTML || "") + String(get(id).textContent || "");

/* ── 1. Full desk: hash deep link, zones, signals, B7 panes ─────────── */
{
  const { sandbox, get, navButtons, b7Buttons, location, dispatchWindow } =
    await runPage({ hash: "#desk/risk-limits", risk: "3", equity: "1500" });

  // B7 deep link #desk/risk-limits opens desk tab + risk pane on load.
  chk(get("tabDesk").style.display === "grid", "deep link did not open desk tab");
  chk(get("tabPlan").style.display === "none", "plan tab not hidden on desk deep link");
  chk(get("b7RiskLimits").hidden === false, "risk pane not visible from hash");
  chk(get("b7Positions").hidden === true && get("b7TradeHistory").hidden === true &&
      get("b7CapitalFlow").hidden === true, "other B7 panes must be hidden");
  const riskBtn = b7Buttons.find((b) => b.dataset.b7 === "risk-limits");
  const posBtn = b7Buttons.find((b) => b.dataset.b7 === "positions");
  chk(riskBtn.classList.contains("on") && riskBtn.getAttribute("aria-selected") === "true",
    "risk tab not marked active/selected");
  chk(!posBtn.classList.contains("on") && posBtn.getAttribute("aria-selected") === "false",
    "positions tab still active after deep link");
  chk(navButtons.find((b) => b.dataset.tab === "desk").classList.contains("on"),
    "desk nav button not marked active on hash load");

  // B7 risk limits come from /api/sizing + local settings, no auto-fix.
  const riskHtml = get("b7RiskLimits").innerHTML;
  chk(/текущие настройки/.test(riskHtml) && /депозит 1500 \$ · риск 3\.00%/.test(riskHtml),
    "risk current settings wrong: " + riskHtml);
  chk(/макс\. риск на сделку, %/.test(riskHtml) && />2\.00%</.test(riskHtml),
    "max risk limit not shown");
  chk(/мин\. риск на сделку, %/.test(riskHtml) && />0\.50%</.test(riskHtml),
    "min risk limit not shown");
  chk(/доля Келли/.test(riskHtml) && />0\.25</.test(riskHtml),
    "Kelly limit not shown");
  chk(/Внимание: выбранный риск 3\.00% выше лимита 2\.00%/.test(riskHtml),
    "risk-over-limit warning missing");
  chk(/quarter Kelly/.test(riskHtml), "sizing rule not shown");

  // B6а zone ladder: sorted levels + price, escaped condition, no invention.
  const zoneHtml = get("zonesLadder").innerHTML;
  chk((zoneHtml.match(/class="zrow/g) || []).length === 3,
    "expected 2 zones + price row, got " + (zoneHtml.match(/class="zrow/g) || []).length);
  const iAbove = zoneHtml.indexOf("3731.30");
  const iPrice = zoneHtml.indexOf("3700.00");
  const iBelow = zoneHtml.indexOf("3662.30");
  chk(iAbove >= 0 && iPrice > iAbove && iBelow > iPrice,
    "zone ladder not sorted descending with price in place: " + zoneHtml);
  chk(/усл\. оценка 62% · ↓ вниз/.test(zoneHtml), "down zone estimate missing");
  chk(/усл\. оценка 58% · ↑ вверх/.test(zoneHtml), "up zone estimate missing");
  chk(zoneHtml.includes("&lt;img src=x onerror=1&gt;") && !/<img /.test(zoneHtml),
    "zone condition not escaped");
  chk(/ЦЕНА/.test(zoneHtml), "price marker label missing");
  chk(/2 уровней · XAUUSD/.test(get("zonesMeta").textContent),
    "zones meta wrong: " + get("zonesMeta").textContent);
  const zoneSel = get("zoneSym");
  chk(/<option value="XAUUSD" selected>XAUUSD<\/option>/.test(zoneSel.innerHTML),
    "zone symbol select missing selected XAUUSD: " + zoneSel.innerHTML);

  // Switch to a symbol without zones: honest empty state.
  zoneSel.value = "EURUSD";
  zoneSel.onchange({ target: zoneSel });
  const emptyZones = get("zonesLadder").innerHTML;
  chk(/Уровней нет — лестница не строится, числа не выдумываются\./.test(emptyZones),
    "zone empty state missing");
  chk(!/zrow/.test(emptyZones), "zone empty state invented ladder rows");
  chk(/0 уровней · EURUSD/.test(get("zonesMeta").textContent),
    "empty zones meta wrong: " + get("zonesMeta").textContent);

  // B6б signals feed: engine + indicator, explicit gates/veto/holdout.
  const sigHtml = get("signalsFeed").innerHTML;
  chk((sigHtml.match(/class="sigitem/g) || []).length === 4,
    "expected 4 active signal items, got " + (sigHtml.match(/class="sigitem/g) || []).length);
  chk(!sigHtml.includes('data-signal-sym="NZDUSD"'),
    "observe-only symbol must not appear in signals feed");
  const cardOf = (sym) => {
    const at = sigHtml.indexOf(`data-signal-sym="${sym}"`);
    if (at < 0) return "";
    const next = sigHtml.indexOf('class="sigitem', at + 1);
    return sigHtml.slice(at, next < 0 ? undefined : next);
  };
  const eur = cardOf("EURUSD");
  chk(/сигнал движка: sell/.test(eur), "EURUSD engine signal chip missing: " + eur);
  chk(/индикатор входа: ВХОД · 90\/100/.test(eur), "EURUSD indicator chip missing: " + eur);
  chk(/условия выполнены/.test(eur), "EURUSD should be actionable");
  chk(/вход 1\.09500 · стоп 1\.10000 · цель 1\.08500 · RR 1:2\.00/.test(eur),
    "EURUSD plan line wrong: " + eur);
  chk(/условный план, не ордер/.test(eur), "EURUSD conditional plan label missing");
  const xau = cardOf("XAUUSD");
  chk(/наблюдение: условия входа не выполнены/.test(xau), "XAUUSD blocked state missing");
  chk(/holdout не пройден/.test(xau) && /новостное вето/.test(xau) && /kill-зона/.test(xau),
    "XAUUSD explicit blockers missing: " + xau);
  const gbp = cardOf("GBPJPY");
  chk(/план не задан/.test(gbp) && /уровень входа не задан/.test(gbp),
    "GBPJPY missing-entry blocker missing: " + gbp);
  const aud = cardOf("AUDUSD");
  chk(/индикатор входа: ЖДАТЬ ЗОНУ · 78\/100/.test(aud),
    "AUDUSD indicator watch missing: " + aud);
  chk(/вход 0\.66000 · стоп 0\.65000 · цель 0\.68000 · RR 1:2\.00/.test(aud),
    "AUDUSD indicator plan fallback missing: " + aud);
  chk(/holdout не пройден/.test(aud), "AUDUSD holdout blocker missing");

  // B7 positions pane: open journal plans only.
  const posHtml = get("b7Positions").innerHTML;
  chk(posHtml.includes('data-b7-position="o1"') && !posHtml.includes('data-b7-position="c1"'),
    "positions pane must show open journal entries only");
  chk(/XAUUSD/.test(posHtml) && /ШОРТ/.test(posHtml) && /лот 0\.02/.test(posHtml),
    "open position meta incomplete: " + posHtml);

  // Hash change without reload switches the B7 pane.
  location.hash = "#desk/trade-history";
  dispatchWindow("hashchange");
  chk(get("b7TradeHistory").hidden === false && get("b7RiskLimits").hidden === true,
    "hashchange #desk/trade-history did not switch panes");
  const histBtn = b7Buttons.find((b) => b.dataset.b7 === "trade-history");
  chk(histBtn.classList.contains("on") && histBtn.getAttribute("aria-selected") === "true",
    "history tab not active after hashchange");
  const histHtml = get("b7TradeHistory").innerHTML;
  chk(histHtml.includes('data-b7-history="c1"'), "closed trade missing from history");
  chk(/выход 1\.12000 · P&amp;L \+200\.00 \$ · R \+2\.00/.test(histHtml),
    "history meta wrong: " + histHtml);

  // Clicking a B7 tab updates the deep-link hash.
  const capBtn = b7Buttons.find((b) => b.dataset.b7 === "capital-flow");
  capBtn.onclick();
  chk(location.hash === "#desk/capital-flow", "B7 click did not set hash: " + location.hash);
  chk(get("b7CapitalFlow").hidden === false && get("b7TradeHistory").hidden === true,
    "capital pane not shown after click");
  chk(capBtn.getAttribute("aria-selected") === "true", "capital tab aria-selected wrong");
  const capHtml = get("b7CapitalFlow").innerHTML;
  chk(/накоплено \+200\.00 \$/.test(capHtml), "capital total missing: " + capHtml);
  chk(/сделка #1 · EURUSD · поток \+200\.00 \$ · накоплено \+200\.00 \$/.test(capHtml),
    "capital flow row wrong: " + capHtml);

  // Navigation to plan then back to desk preserves current B7 tab.
  navButtons.find((b) => b.dataset.tab === "plan").onclick();
  chk(get("tabPlan").style.display === "grid" && get("tabDesk").style.display === "none",
    "plan tab did not open from nav");
  navButtons.find((b) => b.dataset.tab === "desk").onclick();
  chk(get("tabDesk").style.display === "grid" && get("b7CapitalFlow").hidden === false,
    "desk nav click did not preserve selected B7 tab");

  // RU -> EN keeps honest data and translates labels.
  zoneSel.value = "XAUUSD";
  zoneSel.onchange({ target: zoneSel });
  sandbox.window.LD_I18N.setLang("en");
  chk(/2 levels · XAUUSD/.test(get("zonesMeta").textContent),
    "EN zones meta wrong: " + get("zonesMeta").textContent);
  const enZones = get("zonesLadder").innerHTML;
  chk(/conditional estimate 62% · ↓ down/.test(enZones), "EN zone label missing: " + enZones);
  const enSig = get("signalsFeed").innerHTML;
  chk(/engine signal: sell/.test(enSig) && /conditions met/.test(enSig),
    "EN signal labels missing");
  chk(/holdout not passed/.test(enSig) && /news veto/.test(enSig),
    "EN signal blockers missing");
  const enRisk = get("b7RiskLimits").innerHTML;
  chk(/current settings/.test(enRisk) && /equity 1500 \$ · risk 3\.00%/.test(enRisk),
    "EN risk labels missing: " + enRisk);
  chk(/Warning: selected risk 3\.00% is above the limit 2\.00%/.test(enRisk),
    "EN risk warning missing");
  chk(!/undefined|NaN/.test(
    text(get, "zonesLadder") + text(get, "signalsFeed") + text(get, "b7Positions") +
    text(get, "b7TradeHistory") + text(get, "b7CapitalFlow") + text(get, "b7RiskLimits")),
    "undefined/NaN leaked into F15 panes");
}

/* ── 2. Empty data: honest empty states, zero invented numbers ──────── */
{
  const { get } = await runPage({
    hash: "#desk/positions", journal: "[]", risk: "0.1", equity: "1000",
    forecast: forecastEmpty(),
    indicator: { status: "ok", symbols: {
      EURUSD: { action: "none", side: "none", score: 0 },
    } },
    sizing: { limits: {} },
  });
  chk(/Уровней нет — лестница не строится, числа не выдумываются\./.test(get("zonesLadder").innerHTML),
    "empty zones state missing");
  chk(/0 уровней · EURUSD/.test(get("zonesMeta").textContent),
    "empty zones meta wrong");
  chk(/Активных сигналов движка нет: сейчас входить некуда\./.test(get("signalsFeed").innerHTML),
    "empty signals state missing");
  chk(!/sigitem/.test(get("signalsFeed").innerHTML), "empty signals invented items");
  chk(/Открытых позиций в журнале нет — данные не выдумываются\. Это журнал планов, не позиции брокера\./.test(get("b7Positions").innerHTML),
    "empty positions state missing");
  chk(/Закрытых сделок в журнале нет — история не выдумывается\./.test(get("b7TradeHistory").innerHTML),
    "empty history state missing");
  chk(/Поток капитала не строится: закрытых сделок нет\./.test(get("b7CapitalFlow").innerHTML),
    "empty capital state missing");
  chk(/Лимиты не заданы — числа не выдумываются\./.test(get("b7RiskLimits").innerHTML),
    "empty limits state missing");
  chk(!/[1-9]/.test(get("b7Positions").innerHTML + get("b7TradeHistory").innerHTML +
    get("b7CapitalFlow").innerHTML), "empty journal panes invented numbers");
  chk(!/undefined|NaN/.test(
    text(get, "zonesLadder") + text(get, "signalsFeed") + text(get, "b7Positions") +
    text(get, "b7TradeHistory") + text(get, "b7CapitalFlow") + text(get, "b7RiskLimits")),
    "empty states leaked undefined/NaN");
}

/* ── 3. Sizing API failure then retry: error, then honest under-min ── */
{
  const run = await runPage({
    hash: "#desk/risk-limits", journal: "[]", risk: "0.1", equity: "1000",
    forecast: forecastEmpty(),
    indicator: { status: "ok", symbols: {} },
    sizingStatus: 503,
  });
  const errHtml = run.get("b7RiskLimits").innerHTML;
  chk(/Лимиты недоступны: HTTP 503/.test(errHtml), "sizing error not shown: " + errHtml);
  chk(!/макс\. риск на сделку/.test(errHtml), "sizing error invented limit cells");

  run.setSizingStatus(200);
  const riskBtn = run.b7Buttons.find((b) => b.dataset.b7 === "risk-limits");
  riskBtn.onclick();
  await new Promise((r) => setTimeout(r, 120));
  const underHtml = run.get("b7RiskLimits").innerHTML;
  chk(/Внимание: выбранный риск 0\.10% ниже минимума 0\.50%/.test(underHtml),
    "risk-under-limit warning missing: " + underHtml);
  chk(!/выше лимита/.test(underHtml), "under-limit case wrongly shows over-limit warning");
}

/* ── 4. F16 a11y / 360px / first-paint contracts ────────────────────── */
{
  const html = read("web/desk_v2.html");
  const css = read("web/components.css");
  const dict = read("web/i18n.js");

  chk(/<a class="ld-skip" href="#main" data-i18n="v2\.a11y\.skip">/.test(html),
    "skip link missing");
  chk(/<main id="main">/.test(html), "main landmark id missing");
  chk(/id="zonesLadder"[^>]*aria-busy="true"/.test(html),
    "zones region not marked busy at first paint");
  chk(/id="signalsFeed"[^>]*aria-busy="true"/.test(html),
    "signals region not marked busy at first paint");
  chk(/id="b7RiskLimits"[^>]*aria-busy="true"/.test(html),
    "risk pane not marked busy at first paint");
  for (const slug of B7) {
    chk(html.includes(`id="b7tab-${slug}"`), `B7 tab ${slug} missing id`);
    chk(html.includes(`aria-controls="b7${
      slug === "positions" ? "Positions" : slug === "risk-limits" ? "RiskLimits" :
      slug === "trade-history" ? "TradeHistory" : "CapitalFlow"}"`),
      `B7 tab ${slug} missing aria-controls`);
    chk(html.includes(`aria-labelledby="b7tab-${slug}"`),
      `B7 pane ${slug} missing aria-labelledby`);
  }
  chk(/<div id="b7Body"[^>]*role="tabpanel"/.test(html) === false,
    "obsolete tabpanel role on B7 body wrapper");
  chk(/data-i18n-aria="v2\.b7\.tablist\.aria"/.test(html),
    "B7 tablist aria label not localized");

  chk(/button:focus-visible, select:focus-visible, a:focus-visible/.test(css),
    "global focus-visible rule missing");
  chk(/\.ld-skip:focus \{ left: 8px; \}/.test(css), "skip link focus style missing");
  chk(/content-visibility: auto/.test(css), "first-paint content-visibility missing");
  chk(/contain-intrinsic-size: auto 320px/.test(css),
    "first-paint intrinsic size missing");
  chk(/@media \(max-width: 360px\)/.test(css), "360px breakpoint missing");
  chk(/\.b7tabs \{\s*flex-wrap: nowrap;\s*overflow-x: auto/.test(css),
    "360px B7 tabs horizontal scroll missing");

  chk(/"v2\.a11y\.skip": "К содержимому"/.test(dict) &&
      /"v2\.a11y\.skip": "Skip to content"/.test(dict),
    "skip link i18n keys missing");
  chk(/"v2\.b7\.tablist\.aria": "Разделы портфеля"/.test(dict) &&
      /"v2\.b7\.tablist\.aria": "Portfolio sections"/.test(dict),
    "tablist aria i18n keys missing");

  const { get, b7Buttons, location } = await runPage({ hash: "#desk/positions" });
  chk(get("zonesLadder").getAttribute("aria-busy") === "false",
    "zones aria-busy not cleared after render");
  chk(get("signalsFeed").getAttribute("aria-busy") === "false",
    "signals aria-busy not cleared after render");
  chk(get("b7RiskLimits").getAttribute("aria-busy") === "false",
    "risk pane aria-busy not cleared after sizing load");
  chk(b7Buttons[0].getAttribute("tabindex") === "0" &&
      b7Buttons.slice(1).every(b => b.getAttribute("tabindex") === "-1"),
    "roving tabindex wrong after deep link");

  let focused = null;
  b7Buttons[1].focus = () => { focused = "risk-limits"; };
  b7Buttons[0].onkeydown({ key: "ArrowRight", preventDefault() {} });
  chk(location.hash === "#desk/risk-limits" && get("b7RiskLimits").hidden === false,
    "ArrowRight did not switch B7 tab");
  chk(focused === "risk-limits", "ArrowRight did not move DOM focus");
  chk(b7Buttons[1].getAttribute("tabindex") === "0" &&
      b7Buttons[0].getAttribute("tabindex") === "-1",
    "roving tabindex not updated after keyboard switch");
  b7Buttons[1].onkeydown({ key: "End", preventDefault() {} });
  chk(location.hash === "#desk/capital-flow" &&
      get("b7CapitalFlow").hidden === false,
    "End key did not jump to last B7 tab");
  b7Buttons[3].onkeydown({ key: "Home", preventDefault() {} });
  chk(location.hash === "#desk/positions" && get("b7Positions").hidden === false,
    "Home key did not jump to first B7 tab");
  b7Buttons[0].onkeydown({ key: "ArrowLeft", preventDefault() {} });
  chk(location.hash === "#desk/capital-flow",
    "ArrowLeft did not wrap to last B7 tab");
  chk(!/undefined|NaN/.test(
    text(get, "zonesLadder") + text(get, "signalsFeed") +
    text(get, "b7RiskLimits") + text(get, "b7CapitalFlow")),
    "keyboard navigation leaked undefined/NaN into panes");
}

if (failures.length) {
  console.error("DESK F15 RENDER FAIL:\n - " + failures.join("\n - "));
  process.exit(1);
}
console.log("DESK F15 RENDER OK");
