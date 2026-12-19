// F14 runtime smoke test: B5 10-seat roster, B6в event stream, B8 toasts,
// additive /api/agents + /api/desk/events, honest empty/error states.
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

const SEATS = ["CHIEF", "SCOUT", "SIGNAL", "SNIPER", "RISK",
               "EXIT", "WHALE", "RUG", "VERIFY", "JOURNAL"];
const failures = [];
const chk = (ok, msg) => { if (!ok) failures.push(msg); };

class CustomEventShim {
  constructor(type, init) { this.type = type; this.detail = init && init.detail; }
}

function makeEl(id) {
  const classes = new Set();
  return {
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
    appendChild(child) {
      if (child) { this.children.push(child); child.parentNode = this; }
      return child;
    },
    removeChild(child) {
      const i = this.children.indexOf(child);
      if (i >= 0) this.children.splice(i, 1);
      child.parentNode = null;
      return child;
    },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    focus() {}, click() {}, set onclick(fn) { this._onclick = fn; },
    get onclick() { return this._onclick; },
  };
}

function makeStorage() {
  const store = new Map();
  return {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k),
  };
}

function makeAgents({ active = ["CHIEF", "SNIPER"], total = 3 } = {}) {
  const seats = SEATS.map((seat) => {
    if (seat === "CHIEF" && active.includes("CHIEF"))
      return { seat, events_count: 2, state: "events_recorded",
        last_event: { ts: "2026-12-19T12:00:00+00:00", kind: "llm_review",
          text: "bull/bear/judge" } };
    if (seat === "SNIPER" && active.includes("SNIPER"))
      return { seat, events_count: 1, state: "events_recorded",
        last_event: { ts: "2026-12-19T11:00:00+00:00", kind: "chain_candidate",
          text: "candidate" } };
    if (seat === "RISK" && active.includes("RISK"))
      return { seat, events_count: 1, state: "events_recorded",
        last_event: { ts: "2026-12-19T13:00:00+00:00", kind: "risk_note",
          text: "<b>new</b> risk" } };
    return { seat, events_count: 0, state: "no_events", last_event: null };
  });
  return {
    ok: true, mode: "research/demo", read_only: true, orders_sent: false,
    count: 10, events_total: total, seats_with_events: active.length,
    seats, source: "agent_events.jsonl",
    note: "Seat activity is derived only from recorded agent events; no orders are placed.",
  };
}

const forecast = {
  snapshot_at: new Date(Date.now() - 5 * 60000).toISOString(),
  created_at: new Date().toISOString(), horizon_hours: 36,
  symbols: {
    EURUSD: {
      bias: "none", engine_signal: "neutral", price: 1.1,
      entry: null, sl: null, tp: null, holdout_ok: false, veto: true,
      kill_zone: false, entry_rule: { level: null, direction: "long" },
      reversal_zones: [],
      scenario_probabilities: { up_pct: 33, down_pct: 33, sideways_pct: 34 },
    },
  },
};

async function runPage({ agents, events, eventsStatus = 200, agentsStatus = 200 } = {}) {
  const els = new Map();
  const get = (id) => {
    if (!els.has(id)) els.set(id, makeEl(id));
    return els.get(id);
  };
  const navButtons = ["plan", "journal", "deep", "desk", "set"].map((tab) => {
    const b = makeEl("nav-" + tab);
    b.dataset.tab = tab;
    return b;
  });
  const documentHandlers = new Map();
  const document = {
    readyState: "complete",
    title: "",
    hidden: false,
    activeElement: makeEl("active"),
    documentElement: makeEl("html"),
    head: makeEl("head"),
    body: makeEl("body"),
    createElement: (tag) => makeEl(tag),
    getElementById: (id) => get(id),
    querySelector: (sel) => {
      if (typeof sel !== "string") return null;
      if (sel.startsWith("#")) return get(sel.slice(1));
      const m = /^nav button\[data-tab="([^"]+)"\]$/.exec(sel);
      if (m) return navButtons.find((b) => b.dataset.tab === m[1]) || null;
      if (sel === "header") return get("header");
      return null;
    },
    querySelectorAll: (sel) => (sel === "nav button" ? navButtons : []),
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
      substituted_count: 0, no_source_count: 0,
      feeds: { ok: true, alerts: [] },
    },
    "/api/healthz": { ts: new Date().toISOString() },
    "/api/projection": { status: "empty" },
    "/api/indicator": { status: "empty", symbols: {}, summary: { order: [] } },
    "/api/market/quotes": { quotes: {} },
    "/api/ui-journal": { ok: true, entries: [] },
    "/api/agents": agents,
    "/api/desk/events": events,
  };
  const failRoutes = {};
  if (agentsStatus !== 200) failRoutes["/api/agents"] = agentsStatus;
  if (eventsStatus !== 200) failRoutes["/api/desk/events"] = eventsStatus;

  const fetch = async (url) => {
    const clean = String(url).split("?")[0];
    if (failRoutes[clean]) {
      return { ok: false, status: failRoutes[clean], json: async () => ({}) };
    }
    if (routes[clean]) {
      return { ok: true, status: 200, json: async () => routes[clean] };
    }
    return { ok: false, status: 404, json: async () => ({}) };
  };

  const location = { pathname: "/", search: "", hash: "", href: "http://127.0.0.1/" };
  const winHandlers = new Map();
  const windowObj = {
    document, location, localStorage: makeStorage(),
    addEventListener(type, fn) {
      if (!winHandlers.has(type)) winHandlers.set(type, []);
      winHandlers.get(type).push(fn);
    },
  };
  const fastSetTimeout = (fn, ms) => (ms <= 200 ? setTimeout(fn, ms) : 0);
  const sandbox = {
    window: windowObj, document, location, fetch,
    localStorage: windowObj.localStorage,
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
  vm.runInContext(inlineCode(read("web/desk_v2.html")), sandbox,
    { filename: "desk_v2.html" });
  await new Promise((r) => setTimeout(r, 180));
  return { sandbox, document, get, navButtons, routes, windowObj };
}

const text = (get, id) => String(get(id).innerHTML || "") + String(get(id).textContent || "");

/* ── 1. Seats + event stream + refresh toast ────────────────────────── */
{
  const events = {
    events: [
      { ts: "2026-12-19T12:00:00+00:00", seat: "CHIEF", kind: "llm_review",
        text: "ok <img src=x onerror=1>" },
      { ts: "2026-12-19T11:00:00+00:00", seat: "SNIPER", kind: "chain_candidate",
        text: "leg A candidate" },
    ],
    count: 2, source: "agent_events.jsonl",
  };
  const { sandbox, get, navButtons, routes } = await runPage({
    agents: makeAgents(), events,
  });

  // Desk tab is reachable and activates from the nav button.
  const deskBtn = navButtons.find((b) => b.dataset.tab === "desk");
  deskBtn.onclick();
  chk(get("tabDesk").style.display === "grid", "desk tab did not open");
  chk(get("tabPlan").style.display === "none", "plan tab did not hide");
  chk(deskBtn.classList.contains("on"), "desk nav button not marked active");

  // B5: exactly the 10 seats, status only from recorded events.
  const agentsHtml = get("agentsList").innerHTML;
  chk((agentsHtml.match(/class="seat-card/g) || []).length === 10,
    "expected 10 seat cards, got " + (agentsHtml.match(/class="seat-card/g) || []).length);
  chk((agentsHtml.match(/data-seat-card=/g) || []).length === 10,
    "seat cards miss stable data-seat-card keys");
  for (const seat of SEATS) {
    chk(agentsHtml.includes(`data-seat-card="${seat}"`), "missing seat card " + seat);
    chk(agentsHtml.includes(`data-seat="${seat}"`), "missing seat chip " + seat);
  }
  chk(/2 из 10 мест с событиями · всего событий 3/.test(get("agentsSummary").textContent),
    "agents summary wrong: " + get("agentsSummary").textContent);
  const cardOf = (seat) => {
    const start = agentsHtml.indexOf(`data-seat-card="${seat}"`);
    const next = agentsHtml.indexOf("data-seat-card=", start + 1);
    return agentsHtml.slice(start, next < 0 ? undefined : next);
  };
  chk(/2 соб\./.test(cardOf("CHIEF")) && /llm_review/.test(cardOf("CHIEF")),
    "CHIEF card misses event count/kind");
  chk(/class="seat-card off"/.test(cardOf("SCOUT")) && /нет событий/.test(cardOf("SCOUT")),
    "SCOUT must be honestly marked no events");
  chk(/class="seat off"/.test(cardOf("SCOUT")), "SCOUT chip must be dimmed");

  // B6в: escaped event stream, honest count.
  const evHtml = get("eventsList").innerHTML;
  chk((evHtml.match(/class="evitem"/g) || []).length === 2,
    "expected 2 event rows");
  chk(evHtml.includes('data-seat="CHIEF"') && evHtml.includes('data-seat="SNIPER"'),
    "event rows miss seat chips");
  chk(evHtml.includes("&lt;img src=x onerror=1&gt;") && !/<img /.test(evHtml),
    "event text not escaped: " + evHtml);
  chk(/2026-12-19 12:00:00 UTC/.test(evHtml), "event UTC timestamp missing");
  chk(/показано 2 из 2/.test(get("eventsSummary").textContent),
    "events summary wrong: " + get("eventsSummary").textContent);

  // B8: no toast on initial load.
  chk((get("ldToasts").children || []).length === 0, "toast fired on initial load");

  // Refresh with one new event -> one new row + one toast.
  routes["/api/desk/events"] = {
    events: [
      { ts: "2026-12-19T13:00:00+00:00", seat: "RISK", kind: "risk_note",
        text: "<b>new</b> risk" },
      ...events.events,
    ],
    count: 3, source: "agent_events.jsonl",
  };
  routes["/api/agents"] = makeAgents({ active: ["CHIEF", "SNIPER", "RISK"], total: 4 });
  get("eventsRefresh").onclick();
  await new Promise((r) => setTimeout(r, 120));

  const evHtml2 = get("eventsList").innerHTML;
  chk((evHtml2.match(/class="evitem"/g) || []).length === 3,
    "refresh did not add the new event row");
  chk(evHtml2.includes("&lt;b&gt;new&lt;/b&gt; risk"), "new event HTML leaked");
  chk(/показано 3 из 3/.test(get("eventsSummary").textContent),
    "events summary not refreshed: " + get("eventsSummary").textContent);
  chk(/3 из 10 мест с событиями · всего событий 4/.test(get("agentsSummary").textContent),
    "agents summary not refreshed: " + get("agentsSummary").textContent);
  const toasts = get("ldToasts").children || [];
  chk(toasts.length === 1, "expected one toast for new event, got " + toasts.length);
  if (toasts.length) {
    chk(/toast/.test(toasts[0].className) && /ok/.test(toasts[0].className),
      "toast class wrong: " + toasts[0].className);
    chk(toasts[0].textContent === "Новые события деска: 1",
      "toast text wrong: " + toasts[0].textContent);
    chk(toasts[0].getAttribute("role") === "status", "toast role wrong");
  }

  // Same refresh again: no duplicate toast.
  get("eventsRefresh").onclick();
  await new Promise((r) => setTimeout(r, 120));
  chk((get("ldToasts").children || []).length === 1,
    "duplicate toast for already seen events");
  chk(!/undefined|NaN/.test(text(get, "agentsList") + text(get, "eventsList")),
    "undefined/NaN leaked into desk agents/events");

  // RU/EN rerender keeps the same honest data.
  sandbox.window.LD_I18N.setLang("en");
  chk(/3 of 10 seats have events · total events 4/.test(get("agentsSummary").textContent),
    "English agents summary missing: " + get("agentsSummary").textContent);
  chk(/showing 3 of 3/.test(get("eventsSummary").textContent),
    "English events summary missing: " + get("eventsSummary").textContent);
  chk(/no events/.test(get("agentsList").innerHTML),
    "English no-events label missing");
}

/* ── 2. Empty data: honest empty states, zero invented activity ─────── */
{
  const { get } = await runPage({
    agents: makeAgents({ active: [], total: 0 }),
    events: { events: [], count: 0, source: "agent_events.jsonl" },
  });
  const agentsHtml = get("agentsList").innerHTML || "";
  const eventsHtml = get("eventsList").innerHTML || "";
  const combined = text(get, "agentsList") + text(get, "eventsList");
  const allOff = (agentsHtml.match(/class="seat-card off"/g) || []).length;
  chk(allOff === 10, "all 10 seats must be off without events, got " + allOff);
  chk(/0 из 10 мест с событиями · всего событий 0/.test(get("agentsSummary").textContent),
    "empty agents summary wrong: " + get("agentsSummary").textContent);
  chk(/Событий нет/.test(eventsHtml), "events empty state missing");
  chk(!/evitem/.test(eventsHtml), "empty event stream invented rows");
  chk(!/[1-9]/.test(get("eventsSummary").textContent || ""),
    "empty events summary invented numbers");
  chk(!/undefined|NaN/.test(combined), "empty state leaked undefined/NaN");
  chk(get("eventsSummary").textContent === "", "empty event count should be blank");
}

/* ── 3. API failures: explicit error, no invented roster/events ─────── */
{
  const { get } = await runPage({ agentsStatus: 500, eventsStatus: 503 });
  chk(/Не удалось получить список мест: HTTP 500/.test(get("agentsList").innerHTML),
    "agents API error not shown");
  chk(!/seat-card/.test(get("agentsList").innerHTML),
    "agents API error must not invent seats");
  chk(/События недоступны: HTTP 503/.test(get("eventsList").innerHTML),
    "events API error not shown");
  chk(!/evitem/.test(get("eventsList").innerHTML),
    "events API error must not invent rows");
  chk(get("agentsSummary").textContent === "" &&
      get("eventsSummary").textContent === "",
    "API error must not show numeric summaries");
}

if (failures.length) {
  console.error("DESK AGENTS RENDER FAIL:\n - " + failures.join("\n - "));
  process.exit(1);
}
console.log("DESK AGENTS RENDER OK");
