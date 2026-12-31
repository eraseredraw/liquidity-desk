// F12 runtime smoke test: B2 instrument strip (screen.html) + B3 chart event
// markers/popover (chart.html) + global symbol focus in shell.js.
// Executes the real inline scripts against deterministic fixtures.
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
    clientWidth: 900, clientHeight: 500, hidden: true,
    style: {}, dataset: {}, attrs: {},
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
    appendChild() {}, insertBefore() {}, focus() {}, click() {},
    querySelector() { return null; }, querySelectorAll() { return []; },
  };
}

function makeDocument(queryAllExtra) {
  const els = new Map();
  const handlers = new Map();
  const get = (id) => {
    if (!els.has(id)) els.set(id, makeEl(id));
    return els.get(id);
  };
  const document = {
    readyState: "complete",
    title: "",
    documentElement: makeEl("html"),
    head: makeEl("head"),
    body: makeEl("body"),
    activeElement: makeEl("active"),
    hidden: false,
    createElement: (tag) => makeEl(tag),
    createElementNS: () => ({ setAttribute() {}, appendChild() {}, textContent: "" }),
    getElementById: (id) => get(id),
    querySelector: (sel) => {
      if (typeof sel === "string" && sel.startsWith("#")) return get(sel.slice(1));
      if (sel === "header") return get("header");
      return null;
    },
    querySelectorAll: (sel) => queryAllExtra ? queryAllExtra(sel, get) : [],
    addEventListener: (type, fn) => {
      if (!handlers.has(type)) handlers.set(type, []);
      handlers.get(type).push(fn);
    },
    removeEventListener: () => {},
    dispatchEvent: (ev) => {
      const list = handlers.get(ev && ev.type) || [];
      for (const fn of list) {
        try { fn(ev); } catch (e) {}
      }
      return true;
    },
  };
  return { document, get, els, handlers };
}

function makeStorage() {
  const store = new Map();
  return {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k),
  };
}

class CustomEventShim {
  constructor(type, init) {
    this.type = type;
    this.detail = init && init.detail;
  }
}

async function waitFor(fn, ms = 1500) {
  const t0 = Date.now();
  while (!fn() && Date.now() - t0 < ms) {
    await new Promise((r) => setTimeout(r, 10));
  }
  return fn();
}

/* ── B2: screen.html badges, sparkline, Δ24h, focusSym navigation ───── */
async function testScreenB2() {
  const sym = (signal, extra) => Object.assign({
    bias: signal, engine_signal: signal, ai_verdict: signal, price: null,
    entry: null, sl: null, tp: null, holdout_ok: true, veto: false, kill_zone: false,
    trends: { trend_w1: "bullish", trend_d1: "bullish", trend_h4: "bullish", trend_h1: "bullish" },
    entry_rule: { level: null, direction: signal === "sell" ? "short" : "long" },
  }, extra);

  const forecast = {
    snapshot_at: new Date().toISOString(),
    symbols: {
      EURUSD: sym("buy", { price: 1.1, entry: 1.098, sl: 1.093, tp: 1.113 }),
      GBPUSD: sym("sell", { price: 1.27, entry: 1.272, sl: 1.277, tp: 1.262 }),
      XAUUSD: sym("neutral", { price: 3700 }),
      USDJPY: sym("neutral", { price: 150 }),
    },
  };

  const overview = {
    generated: Math.floor(Date.now() / 1000),
    symbols: ["EURUSD", "GBPUSD", "XAUUSD", "USDJPY"],
    advice: {
      EURUSD: { engine_enabled: true, watched: true, backtest: { trades_total: 42, expectancy_r: 0.2 } },
      GBPUSD: { engine_enabled: true, watched: true, backtest: { trades_total: 113, expectancy_r: -0.07 } },
      XAUUSD: { engine_enabled: true, watched: true, backtest: { trades_total: 42, expectancy_r: 0.74 } },
      USDJPY: { engine_enabled: true, watched: true, backtest: null },
    },
    validation: {
      EURUSD: { holdout_ok: true, dev: { exp: 0.4, trades: 60 }, oos: { exp: 0.3, trades: 30 }, holdout: { exp: 0.2, trades: 20 } },
      GBPUSD: { holdout_ok: false, dev: { exp: 0.5, trades: 70 }, oos: { exp: 0.2, trades: 35 }, holdout: { exp: -0.1, trades: 20 } },
      XAUUSD: { holdout_ok: null, dev: {}, oos: {}, holdout: {} },
      USDJPY: { holdout_ok: false, dev: {}, oos: {}, holdout: {} },
    },
  };

  const candlesFor = (name) => {
    const base = name === "XAUUSD" ? 3700 : name === "USDJPY" ? 150 : name === "GBPUSD" ? 1.27 : 1.1;
    const step = base * 0.0002;
    const now = Math.floor(Date.now() / 1000);
    return Array.from({ length: 60 }, (_, i) => {
      const close = base + step * (i - 30);
      return {
        time: now - (60 - i) * 3600, timestamp: (now - (60 - i) * 3600) * 1000,
        open: close - step / 2, high: close + step, low: close - step, close,
      };
    });
  };

  const rowNodes = new Map();
  const cardNodes = new Map();
  const { document, get } = makeDocument((sel, byId) => {
    if (sel === "#rows tr") {
      const html = byId("rows").innerHTML;
      const out = [];
      for (const m of html.matchAll(/<tr data-s="([^"]+)"/g)) {
        const s = m[1];
        if (!rowNodes.has(s)) rowNodes.set(s, makeEl("tr-" + s));
        const node = rowNodes.get(s);
        node.dataset.s = s;
        node.onclick = null;
        out.push(node);
      }
      return out;
    }
    if (sel === "#strip [data-symbol]") {
      const html = byId("strip").innerHTML;
      const out = [];
      for (const m of html.matchAll(/<article[^>]*data-symbol="([^"]+)"/g)) {
        const s = m[1];
        if (!cardNodes.has(s)) cardNodes.set(s, makeEl("card-" + s));
        const node = cardNodes.get(s);
        node.dataset.symbol = s;
        node.onclick = null;
        out.push(node);
      }
      return out;
    }
    return [];
  });

  const fetchLog = [];
  const fetch = async (url) => {
    const u = String(url);
    fetchLog.push(u);
    const clean = u.split("?")[0];
    if (clean === "/api/overview") return { ok: true, status: 200, json: async () => overview };
    if (clean === "/api/assistant-forecast/latest") return { ok: true, status: 200, json: async () => forecast };
    if (clean === "/api/market/quotes") return { ok: true, status: 200, json: async () => ({ quotes: {} }) };
    if (clean === "/api/chart") {
      const m = /symbol=([A-Z]+)/.exec(u);
      return { ok: true, status: 200, json: async () => ({ candles: candlesFor(m ? m[1] : "EURUSD") }) };
    }
    return { ok: false, status: 404, json: async () => ({}) };
  };

  const location = { search: "", href: "", pathname: "/screen" };
  const focusCalls = [];
  const windowObj = {};
  const sandbox = {
    document, fetch, window: windowObj, location, localStorage: makeStorage(),
    URL, URLSearchParams, CustomEvent: CustomEventShim, console, Date, Math, JSON,
    Number, String, Array, Object, Set, Map, isFinite, parseFloat, parseInt, isNaN,
    setTimeout, clearTimeout, setInterval: () => 0, clearInterval: () => {},
  };
  vm.createContext(sandbox);
  vm.runInContext(read("web/i18n.js"), sandbox, { filename: "i18n.js" });
  windowObj.LD_SHELL = { focusSym: (s) => { focusCalls.push(String(s || "").toUpperCase()); return s; } };
  vm.runInContext(inlineCode(read("web/screen.html")), sandbox, { filename: "screen.html" });

  await waitFor(() => /polyline/.test(get("rows").innerHTML) && /polyline/.test(get("strip").innerHTML));
  chk(fetchLog.some((u) => u.startsWith("/api/overview")), "screen did not request /api/overview");

  const rowHtml = (s) => {
    const m = get("rows").innerHTML.match(new RegExp(`<tr data-s="${s}">([\\s\\S]*?)</tr>`));
    return m ? m[1] : "";
  };
  const cardHtml = (s) => {
    const m = get("strip").innerHTML.match(new RegExp(`<article[^>]*data-symbol="${s}"[^>]*>([\\s\\S]*?)</article>`));
    return m ? m[1] : "";
  };

  chk(/badge holdout-ok/.test(rowHtml("EURUSD")) && /HOLDOUT OK/.test(rowHtml("EURUSD")),
    "EURUSD row: expected HOLDOUT OK badge");
  chk(/badge overfitted/.test(rowHtml("GBPUSD")) && /ПЕРЕОБУЧЕН/.test(rowHtml("GBPUSD")),
    "GBPUSD row: expected ПЕРЕОБУЧЕН badge");
  chk(/badge no-data/.test(rowHtml("XAUUSD")) && /НЕТ ДАННЫХ/.test(rowHtml("XAUUSD")),
    "XAUUSD row: null holdout must be НЕТ ДАННЫХ");
  chk(/badge no-data/.test(rowHtml("USDJPY")),
    "USDJPY row: false without backtest must be НЕТ ДАННЫХ");

  chk(/badge holdout-ok/.test(cardHtml("EURUSD")) && /HOLDOUT OK/.test(cardHtml("EURUSD")),
    "EURUSD strip: expected HOLDOUT OK badge");
  chk(/badge overfitted/.test(cardHtml("GBPUSD")) && /ПЕРЕОБУЧЕН/.test(cardHtml("GBPUSD")),
    "GBPUSD strip: expected ПЕРЕОБУЧЕН badge");
  chk(/badge no-data/.test(cardHtml("XAUUSD")) && /НЕТ ДАННЫХ/.test(cardHtml("XAUUSD")),
    "XAUUSD strip: expected НЕТ ДАННЫХ badge");

  const all = get("rows").innerHTML + get("strip").innerHTML + get("count").textContent + get("note").textContent;
  chk(!/undefined|NaN/.test(all), "screen leaked undefined/NaN");
  chk(/\+[0-9]+\.[0-9]{2}%/.test(rowHtml("EURUSD")), "Δ24h column not rendered for EURUSD");
  chk(/Δ24Ч/.test(cardHtml("EURUSD")), "strip Δ24h label missing");

  const sparks = [...(get("rows").innerHTML + get("strip").innerHTML).matchAll(/<polyline points="([^"]+)"/g)];
  chk(sparks.length === 8, `expected 8 sparklines (4 symbols × table+strip), got ${sparks.length}`);
  chk(sparks.every((m) => m[1].trim().split(/\s+/).length === 48),
    "sparkline must use exactly last 48 H1 candles");

  const rowGBP = rowNodes.get("GBPUSD");
  chk(!!rowGBP && typeof rowGBP.onclick === "function", "row click handler not attached");
  if (rowGBP && rowGBP.onclick) rowGBP.onclick();
  chk(focusCalls.includes("GBPUSD"), "row click did not call LD_SHELL.focusSym('GBPUSD')");
  chk(location.href === "/chart?symbol=GBPUSD", `row click URL mismatch: ${location.href}`);

  const cardXau = cardNodes.get("XAUUSD");
  chk(!!cardXau && typeof cardXau.onclick === "function", "strip card click handler not attached");
  if (cardXau && cardXau.onclick) cardXau.onclick();
  chk(focusCalls.includes("XAUUSD"), "strip click did not call LD_SHELL.focusSym('XAUUSD')");
  chk(location.href === "/chart?symbol=XAUUSD", `strip click URL mismatch: ${location.href}`);

  const dict = windowObj.LD_I18N && windowObj.LD_I18N.dict;
  for (const k of ["screen.strip.title", "screen.strip.aria", "screen.badge.holdoutOk",
    "screen.badge.overfitted", "screen.badge.noData"]) {
    chk(!!(dict && dict.ru && dict.en && dict.ru[k] && dict.en[k]), `i18n missing ru/en key ${k}`);
  }
  chk(dict && dict.ru["screen.badge.overfitted"] === "ПЕРЕОБУЧЕН" &&
      dict.ru["screen.badge.noData"] === "НЕТ ДАННЫХ",
    "ru badge labels differ from contract");

  windowObj.LD_I18N.setLang("en");
  await Promise.resolve();
  chk(/OVERFIT/.test(rowHtml("GBPUSD")) && /NO DATA/.test(rowHtml("XAUUSD")) &&
      /HOLDOUT OK/.test(rowHtml("EURUSD")),
    "English badge labels not applied after language switch");
  chk(/lot from/.test(get("note").textContent), "English risk note not applied");
}

/* ── B3: chart.html markers, event list, popover toggle, empty state ── */
async function runChartScenario({ markers, alerts, deskEvents }) {
  const now = Math.floor(Date.now() / 1000);
  const candles = Array.from({ length: 60 }, (_, i) => ({
    time: now - (59 - i) * 3600, open: 1.1, high: 1.101, low: 1.099,
    close: 1.1 - i * 0.0005,
  }));

  const review = {
    record_id: "rec1234567890", symbol: "EURUSD", created_at: "2026-12-10T00:00:00+00:00",
    snapshot_at: "2026-12-10T00:00:00+00:00", horizon_hours: 36,
    horizon_end: "2026-12-11T12:00:00+00:00", bars_in_window: 36, verdict: "miss",
    thesis: {
      bias: "long", conviction: 2, probabilities: { up_pct: 40, down_pct: 10, sideways_pct: 50 },
      signal: "buy", entry: 1.105, sl: 1.09, tp: 1.12, reason: "отбой от поддержки",
      plan: "ждать закрытия H1 выше входа", trends: { h1: "up", h4: "down" },
      veto: false, holdout_ok: false, patterns: [],
    },
    actual: {
      status: "graded", realized_class: "down", delta_pct: -1.2, sigma_pct: 0.3,
      brier: 0.52, mfe_pct: 0.2, mae_pct: -1.4, direction_hit: false,
    },
    zone_stats: { total: 2, touched: 1, reacted: 1, failed: 0, untouched: 1 },
    zones: [{ basis: "support", level: 1.1, direction: "up", probability_pct: 55,
      condition: "касание + закрытие H1 выше", status: "touched_reacted", reaction_hit: true }],
    causes: ["направление не совпало: ожидали up, факт down"],
    alternatives: [{ name: "не торговать", return_pct: 0, note: "нулевой риск" }],
    costs_note: "без костов",
  };

  const routes = {
    "/api/assistant-forecast/latest": { symbols: { EURUSD: {} } },
    "/api/chart": { symbol: "EURUSD", interval: "1h", candles },
    "/api/entry-markers": { markers, sources: { live: markers.filter((m) => m.source === "live").length, replay: markers.filter((m) => m.source === "replay").length } },
    "/api/verdict-review": review,
    "/api/verdict-reviews": { count: 1, reviews: [review] },
    "/api/projection": { status: "no_forecast", symbols: {} },
    "/api/indicator": { symbol: "EURUSD", ok: false },
    "/api/alerts": { events: alerts },
    "/api/desk/events": { events: deskEvents, count: deskEvents.length, source: "agent_events.jsonl" },
  };

  const fetch = async (url) => {
    const clean = String(url).split("?")[0];
    if (clean in routes) return { ok: true, status: 200, json: async () => routes[clean] };
    return { ok: false, status: 404, json: async () => ({}) };
  };

  const { document, get } = makeDocument();
  const state = { markersSets: [], clickCb: null };
  const series = {
    setData() {},
    setMarkers(ms) { state.markersSets.push(ms); },
    applyOptions() {}, createPriceLine() { return {}; }, removePriceLine() {},
    priceToCoordinate() { return null; },
  };
  const chartStub = {
    ColorType: { Solid: "solid" }, LineStyle: { Solid: 0, Dashed: 2 },
    createChart: () => ({
      addCandlestickSeries: () => series,
      applyOptions() {},
      timeScale: () => ({
        fitContent() {}, subscribeVisibleLogicalRangeChange() {},
        timeToCoordinate() { return null; }, coordinateToTime() { return null; },
      }),
      subscribeClick(cb) { state.clickCb = cb; },
    }),
  };

  const location = { search: "?symbol=EURUSD", href: "" };
  const windowObj = {};
  const sandbox = {
    document, fetch, window: windowObj, location, localStorage: makeStorage(),
    LightweightCharts: chartStub, URLSearchParams, CustomEvent: CustomEventShim,
    requestAnimationFrame: (cb) => { try { cb(); } catch (e) {} },
    getComputedStyle: () => ({ getPropertyValue: () => "#0e161a" }),
    ResizeObserver: class { observe() {} },
    console, Date, Math, JSON, Number, String, Array, Object, Set, Map,
    isFinite, parseFloat, parseInt, setTimeout, clearTimeout, setInterval: () => 0,
  };
  vm.createContext(sandbox);
  vm.runInContext(read("web/i18n.js"), sandbox, { filename: "i18n.js" });
  vm.runInContext(inlineCode(read("web/chart.html")), sandbox, { filename: "chart.html" });
  await waitFor(() => state.markersSets.length > 0 &&
    get("eventsList").innerHTML.length > 0 &&
    !/загрузка|chart\.loading/.test(get("eventsList").innerHTML));
  return { get, state, sandbox, candles, review, windowObj };
}

async function testChartB3() {
  const now = Math.floor(Date.now() / 1000);
  const candleTime = (i) => now - (59 - i) * 3600;
  const alertTs = new Date((candleTime(30) + 123) * 1000).toISOString();
  const deskTs = new Date(candleTime(50) * 1000).toISOString();
  const markers = [
    { record_id: "r1", symbol: "EURUSD", time: candleTime(40), fired: true, price: 1.101,
      level: 1.099, direction: "long", marker_type: "zone", size_pct: null, conviction: 1,
      basis: "support", status: "hit", probability_pct: 60,
      forecast_at: new Date(candleTime(41) * 1000).toISOString(),
      note: "касание 1.099 и закрытие H1 выше — условие выполнено", source: "live" },
    { record_id: "r2", symbol: "EURUSD", time: candleTime(44), fired: true, price: 1.102,
      level: 1.103, direction: "short", marker_type: "rule", size_pct: 25, conviction: 2,
      basis: "engine", status: "miss", probability_pct: null,
      forecast_at: new Date(candleTime(45) * 1000).toISOString(),
      note: "вход по закрытию H1 ниже 1.103", source: "replay" },
    { record_id: "r3", symbol: "GBPUSD", time: candleTime(41), fired: true, price: 1.27,
      level: 1.271, direction: "long", marker_type: "zone", size_pct: null,
      status: "hit", probability_pct: 50, source: "live" },
  ];
  const alerts = [
    { kind: "go", sym: "EURUSD", sent: false, ts: alertTs,
      text: "<b>EURUSD — ВХОД ЛОНГ</b> цель 1.1200\nЭто план, не ордер." },
    { kind: "pre", sym: "GBPUSD", sent: false, ts: alertTs, text: "другой символ" },
  ];
  const deskEvents = [
    { ts: deskTs, seat: "CHIEF", kind: "validation_f9",
      text: "F9 validation: NO-GO | H70 rejected", artifact: {} },
    { ts: new Date((candleTime(53)) * 1000).toISOString(), seat: "CHIEF", kind: "llm_review_skipped",
      text: "LLM review skipped for EURUSD zone: no LLM router configured" },
    { ts: new Date((candleTime(52)) * 1000).toISOString(), seat: "SIGNAL", kind: "zone",
      symbol: "EURUSD", text: "EURUSD зона у 1.1" },
  ];

  const run = await runChartScenario({ markers, alerts, deskEvents });
  const { get, state, windowObj } = run;

  chk(typeof state.clickCb === "function", "chart did not register subscribeClick");
  const placed = state.markersSets[state.markersSets.length - 1] || [];
  chk(placed.length >= 3, `expected >=3 placed markers, got ${placed.length}`);
  chk(placed.every((m, i) => i === 0 || placed[i - 1].time <= m.time), "markers not sorted chronologically");

  const zoneM = placed.find((m) => /АРХИВ ЗОНА/.test(m.text) && /↑/.test(m.text) && /hit/.test(m.text));
  const ruleM = placed.find((m) => /РЕПЛЕЙ/.test(m.text) && /miss/.test(m.text));
  const goM = placed.find((m) => /GO · EURUSD/.test(m.text));
  const deskM = placed.find((m) => /SIGNAL · zone/.test(m.text));
  chk(!!zoneM, "archive live zone hit marker missing");
  chk(!!ruleM, "archive replay rule miss marker missing");
  chk(!!goM, "alert go event marker missing");
  chk(!deskM, "symbol-specific desk event must not clutter the chart as a marker");
  chk(!placed.some((m) => /CHIEF ·|llm_review_skipped|validation_f9/.test(m.text)),
    "global CHIEF desk event leaked onto the symbol chart");
  chk(!placed.some((m) => /GBPUSD/.test(m.text)), "marker for another symbol leaked into chart");

  const evHtml = get("eventsList").innerHTML;
  chk(/SIGNAL/.test(evHtml) && /zone/.test(evHtml) && /EURUSD зона у 1\.1/.test(evHtml) &&
      /UTC/.test(evHtml), "symbol-specific desk event missing from chart event list");
  chk(!/CHIEF/.test(evHtml) && !/validation_f9/.test(evHtml) && !/llm_review_skipped/.test(evHtml),
    "global CHIEF desk event leaked into the symbol event list");
  chk(/SIGNAL/.test(evHtml) && /EURUSD — ВХОД ЛОНГ/.test(evHtml),
    "alert event text missing from chart event list");
  chk(!/<b>EURUSD/.test(evHtml), "raw alert HTML leaked into event list");
  chk(/JOURNAL/.test(evHtml) && /REPLAY/.test(evHtml), "archive markers missing from event list");

  const pop = get("markerPopover");
  chk(pop.hidden === true, "marker popover must start hidden");
  if (state.clickCb) {
    state.clickCb({ time: zoneM.time, point: { x: 320, y: 180 } });
    chk(pop.hidden === false, "click on marker time did not open popover");
    chk(/JOURNAL/.test(pop.innerHTML) && /zone/.test(pop.innerHTML) &&
        /UTC/.test(pop.innerHTML) && /касание/.test(pop.innerHTML),
      "archive popover missing seat/kind/UTC/text: " + pop.innerHTML);
    chk(/px$/.test(pop.style.left || "") && /px$/.test(pop.style.top || ""),
      "popover position not applied");

    state.clickCb({ time: zoneM.time, point: { x: 320, y: 180 } });
    chk(pop.hidden === true && pop.innerHTML === "", "second click did not toggle popover off");

    const alertTime = Math.floor(Date.parse(alerts[0].ts) / 1000);
    state.clickCb({ time: alertTime, point: { x: 120, y: 90 } });
    chk(pop.hidden === false && /SIGNAL/.test(pop.innerHTML) && /go/.test(pop.innerHTML) &&
        /EURUSD — ВХОД ЛОНГ/.test(pop.innerHTML),
      "alert popover missing seat/kind/UTC/text: " + pop.innerHTML);

    state.clickCb({ time: 0, point: { x: 0, y: 0 } });
    chk(pop.hidden === true, "click away from marker did not close popover");
  }

  const dict = windowObj.LD_I18N && windowObj.LD_I18N.dict;
  for (const k of ["chart.events.title", "chart.events.empty", "chart.events.seat",
    "chart.events.kind", "chart.events.time", "chart.events.text",
    "chart.events.source.alert", "chart.events.source.desk", "chart.events.source.entry",
    "chart.events.popoverAria"]) {
    chk(!!(dict && dict.ru && dict.en && dict.ru[k] && dict.en[k]), `i18n missing ru/en key ${k}`);
  }

  const emptyRun = await runChartScenario({ markers: [], alerts: [], deskEvents: [] });
  const emptyMarkers = emptyRun.state.markersSets[emptyRun.state.markersSets.length - 1] || [];
  chk(emptyMarkers.length === 0, `empty fixture still placed ${emptyMarkers.length} markers`);
  chk(/Событий нет/.test(emptyRun.get("eventsList").innerHTML),
    "empty events state not rendered: " + emptyRun.get("eventsList").innerHTML);
}

/* ── global focusSym in shell.js ────────────────────────────────────── */
async function testShellFocusSym() {
  const { document, get } = makeDocument();
  const cards = [
    makeEl("card-eur"), makeEl("card-gbp"),
  ];
  cards[0].setAttribute("data-symbol", "EURUSD");
  cards[1].setAttribute("data-symbol", "GBPUSD");
  document.querySelectorAll = (sel) => (sel === "[data-symbol]" ? cards : []);

  const historyCalls = [];
  const events = [];
  document.dispatchEvent = (ev) => { events.push(ev); return true; };
  const loc = { pathname: "/screen", search: "?symbol=JPY", hash: "", href: "http://127.0.0.1:8000/screen?symbol=JPY" };
  const windowObj = {
    location: loc,
    history: { replaceState: (...args) => historyCalls.push(args) },
    LD_I18N: { t: (k) => k, apply() {} },
  };
  const sandbox = {
    document, window: windowObj, location: loc, history: windowObj.history,
    localStorage: makeStorage(), fetch: async () => ({ ok: false }),
    URL, URLSearchParams, CustomEvent: CustomEventShim,
    console, Date, Math, JSON, Number, String, Array, Object, Set, Map,
    isFinite, parseFloat, parseInt, setTimeout, clearTimeout,
    setInterval: () => 0, clearInterval: () => {},
  };
  vm.createContext(sandbox);
  vm.runInContext(read("web/shell.js"), sandbox, { filename: "shell.js" });
  const shell = windowObj.LD_SHELL;
  chk(!!shell && typeof shell.focusSym === "function", "LD_SHELL.focusSym missing");
  if (!shell) return;

  chk(shell.getFocusSym() === "JPY", `query symbol not parsed at init: ${shell.getFocusSym()}`);
  const ret = shell.focusSym("eurusd");
  chk(ret === "EURUSD", `focusSym must return upper-case symbol, got ${ret}`);
  chk(shell.getFocusSym() === "EURUSD", "focusSym did not update global selection");
  chk(historyCalls.length > 0 && historyCalls[historyCalls.length - 1][2] === "/screen?symbol=EURUSD",
    `focusSym did not replace URL params: ${JSON.stringify(historyCalls)}`);
  const focusEv = events.filter((e) => e && e.type === "ld:focus-symbol").pop();
  chk(!!focusEv && focusEv.detail && focusEv.detail.symbol === "EURUSD",
    "focusSym did not dispatch ld:focus-symbol");
  chk(cards[0].classList.contains("sel") && !cards[1].classList.contains("sel"),
    "focusSym did not mark selected [data-symbol] card");
  chk(shell.focusSym("  ") === null, "empty symbol must be ignored");
  chk(shell.getFocusSym() === "EURUSD", "empty symbol cleared current focus");
}

await testScreenB2();
await testChartB3();
await testShellFocusSym();

if (failures.length) {
  console.error("FAIL:");
  for (const f of failures) console.error(" -", f);
  process.exit(1);
}
console.log("B2/B3 RENDER OK");
