// Tests for the forward block (HOME-14 §4.4): KPI «Форвард» on «Сейчас»
// and the forward section on «Проверка» (#/check), on the forward fixtures,
// plus app loading/retry/navigation with a DOM stub + fetch mock.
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

const forwardFx = fixture("forward.json");
const forwardEmpty = fixture("forward_empty.json");
const nowFx = fixture("now.json");
const healthFx = fixture("health.json");
const signalsFx = fixture("signals.json");
const accuracyFx = fixture("accuracy.json");
const rulebookFx = fixture("rulebook.json");
const honestyFx = fixture("validation.json");
const riskFx = fixture("risk.json");
const rampFx = fixture("ramp.json");
const settingsFx = fixture("settings.json");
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

const failures = [];
const chk = (ok, msg) => { if (!ok) failures.push(msg); };
const noJunk = (html, label) => chk(!/undefined|NaN|\[object Object\]/.test(html), "undefined/NaN in " + label);
const norm = (v) => String(v).replace(/\u00A0/g, " ");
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
const deadForward = () => {
  const f = clone(forwardFx);
  f.status.alive = false;
  f.status.age_sec = 7200;
  f.status.last_error = "bybit timeout";
  return f;
};
const checkState = (over) => Object.assign({
  now: cleanNow(), health: cleanHealth(), honesty: honestyFx, accuracy: accuracyFx,
  rulebook: rulebookFx, forward: clone(forwardFx), errorForward: null,
  closed: signalsFx.items.filter((s) => LD.isClosedStatus(s.status)), nowMs: NOW_MS
}, over || {});

// ======================= 1. KPI «Форвард» on «Сейчас» =======================
{
  let html = LD.views.now.forwardTile({ forward: clone(forwardFx) });
  noJunk(html, "forward tile live");
  chk(html.includes('class="ld-kpi ld-kpi-link"') && html.includes('href="#/check"') && html.includes('data-action="go-forward"'), "tile: clickable link to check");
  chk(html.includes('data-tone="good"') && norm(html).includes("жив") && norm(html).includes("12 дн · 37 сигналов · 3 в работе"), "tile: live state: " + norm(html));
  chk(html.includes(">Форвард<"), "tile: label «Форвард»");

  html = LD.views.now.forwardTile({ forward: deadForward() });
  noJunk(html, "forward tile dead");
  chk(html.includes('data-tone="short"') && norm(html).includes("мёртв 2 ч"), "tile: dead state label: " + norm(html));
  chk(norm(html).includes("12 дн · 37 сигналов") && !norm(html).includes("в работе"), "tile: dead hint omits open count");

  html = LD.views.now.forwardTile({ forward: clone(forwardEmpty) });
  noJunk(html, "forward tile empty");
  chk(html.includes('data-tone="mut"') && norm(html).includes("не запущен") && norm(html).includes("форвард ещё не запускался"), "tile: not started state: " + norm(html));

  html = LD.views.now.forwardTile({ forward: null });
  noJunk(html, "forward tile null");
  chk(html.includes('data-tone="mut"') && norm(html).includes("нет данных") && norm(html).includes("нет данных"), "tile: no data state: " + norm(html));
  chk(LD.views.now.forwardTile({}) === LD.views.now.forwardTile({ forward: null }), "tile: missing forward treated as no data");

  const nowHtml = LD.views.now.render({
    now: cleanNow(), health: cleanHealth(), forward: clone(forwardFx),
    closed: signalsFx.items.filter((s) => LD.isClosedStatus(s.status)),
    honesty: honestyFx, risk: riskFx, nowMs: NOW_MS, filter: "all", query: "", sort: { key: "default", dir: "asc" }
  });
  noJunk(nowHtml, "now with forward");
  const kpis = nowHtml.match(/class="ld-kpi[ "]/g) || [];
  chk(kpis.length === 6, "now: 6 KPI tiles (5 base + forward), got " + kpis.length);
  const strip = nowHtml.slice(nowHtml.indexOf('ld-kpi-strip'), nowHtml.indexOf('ld-kpi-strip') + 9000);
  const lastKpi = strip.lastIndexOf("ld-kpi ");
  chk(strip.slice(lastKpi).includes("Форвард") && strip.slice(lastKpi).includes("go-forward"), "now: forward tile is the 6th KPI");
  chk(nowHtml.includes("Вход: LONG BTC/USDT 15m · ORB M15"), "now: verdict hero still rendered");
  chk(!/честн/i.test(nowHtml), "now: no word «честность»");
}

// ======================= 2. forward section on «Проверка» =======================
{
  // live fixture
  let html = LD.views.check.forwardSection({ forward: clone(forwardFx) });
  noJunk(html, "forward live");
  chk(!/честн/i.test(html), "forward live: no word «честность»");
  chk(html.includes('id="forward"') && html.includes("panel-forward"), "forward: anchor id and panel class");
  chk(html.includes(">Форвард<") && norm(html).includes("жив") && norm(html).includes("предварительно"), "forward: head title, live badge, preliminary badge");
  chk(norm(html).includes("выборка с 20.12.2026 · 12 дн · последний тик 08:29 MSK"), "forward: sample line: " + norm(html).slice(0, 400));
  const kpiCount = (html.match(/class="ld-kpi[ "]/g) || []).length;
  chk(kpiCount === 7, "forward: 7 KPI tiles, got " + kpiCount);
  const n = norm(html);
  chk(n.includes("Сигналов") && n.includes(">37<") && n.includes("открыто: 3 · live 30 · late 7"), "forward: signals KPI uses sample.n_signals with open/live/late hint");
  chk(n.includes("Закрыто") && n.includes(">34<") && n.includes("12 дн выборки"), "forward: closed KPI");
  chk(n.includes("Hit rate") && n.includes("41%") && n.includes("95% ДИ 26–58%"), "forward: hit rate KPI with CI");
  chk(n.includes("Avg R") && n.includes("+0.08R") && n.includes("после издержек"), "forward: avg R KPI");
  chk(n.includes("Сумма R") && n.includes("+2.72R"), "forward: sum R KPI");
  chk(n.includes("Max DD серии") && n.includes("−2.10R"), "forward: max DD KPI");
  chk(n.includes("Серия промахов") && n.includes(">4<") && n.includes("макс. подряд"), "forward: losing streak KPI");
  chk(html.includes('class="ld-spark"') && (html.match(/<circle /g) || []).length === 8, "forward: sparkline with 8 curve points");
  chk(html.includes('aria-label="Кривая R форварда: итог +2.72R"') && html.includes("<polyline"), "forward: sparkline aria + polyline");
  chk(n.includes("sig_a1 · ") && n.includes("итог +1.00R"), "forward: sparkline point tooltip");
  chk(html.includes("издержки оценочные"), "forward: costs assumption hint");
  chk(html.includes("ld-table-fwd-rules") && (html.match(/ld-table-fwd-rules[\s\S]*?<\/tbody>/)[0].match(/<tr>/g) || []).length === 4, "forward: by_rule table with 3 rows");
  chk(n.includes("orb_m15") && n.includes("v1") && n.includes("d1_breakout") && n.includes("ema_pullback_m15"), "forward: by_rule rows");
  chk(n.includes("предварительно") && n.includes("мало данных") && n.includes("не торговать"), "forward: verdict badges in Russian");
  chk(!/\b(active|probation|insufficient|no_edge|retired)\b/.test(n.replace(/<[^>]+>/g, " ")), "forward: no raw English enum tokens");
  chk(n.includes("предварительно") && n.includes("не торговать"), "forward: preliminary + no-trade badges");
  chk(n.includes("expectancy −0.06R после издержек (n=8)"), "forward: rule caveat rendered");
  chk(html.includes("ld-table-fwd-open") && (html.match(/ld-table-fwd-open[\s\S]*?<\/tbody>/)[0].match(/<tr>/g) || []).length === 4, "forward: open positions table with 3 rows");
  chk(n.includes("BTC/USDT") && n.includes("LONG ▲") && n.includes("SHORT ▼"), "forward: open positions direction");
  chk(n.includes("49 210.00") && n.includes("49 050.00") && n.includes("49 530.00") && n.includes("(+2.00R)") && n.includes("+0.60R / −0.10R"), "forward: open position levels/MFE/MAE");
  chk(html.includes("ld-table-fwd-vs") && (html.match(/ld-table-fwd-vs[\s\S]*?<\/tbody>/)[0].match(/<tr>/g) || []).length === 3, "forward: vs_backtest table with 2 rows");
  chk(n.includes("22 · 41% · +0.10R") && n.includes("351 · 44% · +0.09R") && n.includes("(OOS)"), "forward: vs_backtest values");
  chk(n.includes("выборка форварда 22 сделки — сравнение предварительное") && n.includes("Форвард — не доказательство края"), "forward: vs_backtest notes");
  chk(html.includes('<details class="ld-details ld-fwd-daily">') && html.includes("Дневные отчёты (4)"), "forward: daily reports collapsed details");
  chk(n.includes("2026-12-31") && n.includes("2026-12-30") && n.includes("2026-12-29") && n.includes("2026-12-28"), "forward: daily rows dates");
  chk(html.includes("ld-fwd-caveats") && (html.match(/<li>/g) || []).length >= 3, "forward: caveats list");
  chk(n.includes("Выборка форварда 12 дней, n=34; по правилам n&lt;30 — предварительно") && n.includes("7 сигналов записаны с опозданием"), "forward: caveat texts");
  chk(!html.includes("ld-fwd-head") || !html.includes("Форвард не отвечает"), "forward: live has no dead banner");

  // preliminary logic: large sample without flag
  const headOf = (h) => {
    const i = h.indexOf("ld-fwd-head");
    return h.slice(i, h.indexOf("</div>", i));
  };
  chk(headOf(html).includes("предварительно"), "forward: small sample head carries preliminary badge");
  const mature = clone(forwardFx);
  mature.preliminary = false;
  mature.sample.days = 45;
  html = LD.views.check.forwardSection({ forward: mature });
  chk(!headOf(html).includes("предварительно"), "forward: mature sample drops preliminary badge: " + headOf(html));
  const stillSmall = clone(forwardFx);
  stillSmall.preliminary = false;
  html = LD.views.check.forwardSection({ forward: stillSmall });
  chk(headOf(html).includes("предварительно"), "forward: preliminary computed from sample days/n even without flag");

  // dead forward
  html = LD.views.check.forwardSection({ forward: deadForward() });
  noJunk(html, "forward dead");
  chk(html.includes("ld-banner") && html.includes("Форвард не отвечает") && norm(html).includes("мёртв 2 ч"), "forward: dead status + warn banner");
  chk(html.includes("LD_DESK_FORWARD=1") && html.includes("python -m liquidity_desk.desk.forward --loop"), "forward: dead banner gives run instructions");
  chk(html.includes("Последняя ошибка: bybit timeout"), "forward: dead banner includes last_error");
  chk(norm(html).includes("Сигналов") && norm(html).includes("12 дн"), "forward: dead still renders sample KPIs");

  // empty forward
  html = LD.views.check.forwardSection({ forward: clone(forwardEmpty) });
  noJunk(html, "forward empty");
  chk(html.includes('id="forward"') && html.includes("Форвард запущен, сигналов пока нет."), "forward: empty state text");
  chk(norm(html).includes("не запущен") && norm(html).includes("выборка с 01.01.2027 · 0 дн"), "forward: empty badge/sample line");
  chk(html.includes("Сигналов ещё нет — форвард только запущен"), "forward: empty caveats rendered");
  chk(!html.includes("ld-spark") && !html.includes("ld-table-fwd-rules"), "forward: empty hides curve/rules tables");

  // zero closed but signals exist → partial state
  const partial = clone(forwardFx);
  partial.sample = { started_at_utc: "2026-12-31T05:00:00Z", days: 1, n_signals: 2, n_open: 2, n_closed: 0, n_live: 2, n_late: 0, rules: ["orb_m15"] };
  partial.summary = { n: 0, hit_rate: null, hit_rate_ci: null, avg_r: null, expectancy_r: null, sum_r: null, max_dd_r: null, max_losing_streak: null, costs_measured: false };
  partial.by_rule = []; partial.open_positions = []; partial.vs_backtest = []; partial.daily_reports = [];
  partial.equity_curve = { points: [], max_dd_r: null };
  partial.caveats = [];
  html = LD.views.check.forwardSection({ forward: partial });
  noJunk(html, "forward partial");
  chk(norm(html).includes("Сигналов") && norm(html).includes(">2<") && norm(html).includes("открыто: 2 · live 2 · late 0"), "forward: partial signals KPI");
  chk(norm(html).includes("Hit rate") && norm(html).includes("нет данных"), "forward: partial KPI shows «нет данных» instead of invented numbers");
  chk(html.includes("Кривая R появится после первых закрытых сигналов форварда."), "forward: partial empty curve hint");
  chk(html.includes("Форвард запущен, сигналов пока нет. Первый сигнал появится после закрытия бара"), "forward: partial empty rules hint");
  chk(html.includes("Открытых позиций нет."), "forward: partial no open positions hint");
  chk(!html.includes("ld-table-fwd-vs") && !html.includes("ld-fwd-daily"), "forward: partial hides vs/daily blocks");

  // error and absent states
  html = LD.views.check.forwardSection({ errorForward: { message: "HTTP 500" } });
  noJunk(html, "forward error");
  chk(html.includes('id="forward"') && norm(html).includes("Не удалось получить данные форварда: HTTP 500") && html.includes("Повторить"), "forward: error state with retry");
  chk(html.includes('data-action="retry"'), "forward: retry action wired");
  chk(LD.views.check.forwardSection({}) === "", "forward: absent without error renders nothing");
  html = LD.views.check.forwardSection({ forward: clone(forwardFx), errorForward: { message: "stale timeout" } });
  chk(norm(html).includes("Сигналов") && !norm(html).includes("Не удалось получить данные форварда"), "forward: stale data wins over error when present");

  // full check screen
  const checkHtml = LD.views.check.render(checkState());
  noJunk(checkHtml, "check with forward");
  chk(checkHtml.includes("Сводка проверки") && checkHtml.includes('id="forward"') && checkHtml.includes("ld-table-fwd-rules"), "check: forward block sits inside the screen");
  chk(checkHtml.indexOf('id="forward"') > checkHtml.indexOf("ld-verdict") && checkHtml.indexOf('id="forward"') < checkHtml.indexOf('id="trackPanel"'), "check: forward block is placed after verdict board and before track record");
  chk(!/честн/i.test(checkHtml), "check: no word «честность»");
  const checkErrHtml = LD.views.check.render(checkState({ forward: null, errorForward: { message: "timeout" } }));
  noJunk(checkErrHtml, "check forward error");
  chk(checkErrHtml.includes("Сводка проверки") && norm(checkErrHtml).includes("Не удалось получить данные форварда: timeout"), "check: forward error does not break other panels");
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
  const routes = {
    "/api/desk/now": cleanNow(),
    "/api/desk/health": cleanHealth(),
    "/api/desk/signals?limit=5": { items: signalsFx.items.filter((s) => LD.isClosedStatus(s.status)) },
    "/api/desk/signals?limit=200": signalsFx,
    "/api/desk/accuracy": accuracyFx,
    "/api/desk/rulebook": rulebookFx,
    "/api/desk/validation": honestyFx,
    "/api/desk/risk": riskFx,
    "/api/desk/ramp": rampFx,
    "/api/desk/settings": settingsFx,
    "/api/desk/forward": clone(forwardFx)
  };
  const calls = [];
  const fetchMock = async (url, opts) => {
    const method = (opts && opts.method) || "GET";
    calls.push({ url: String(url), method });
    const key = String(url);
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
  const normView = () => norm(view());

  chk(calls.some((c) => c.url === "/api/desk/forward"), "app: now boot requests /api/desk/forward");
  chk(view().includes('data-action="go-forward"') && normView().includes("12 дн · 37 сигналов · 3 в работе"), "app: now renders live forward KPI");
  chk(app.state.screens.now.forward && app.state.screens.now.forward.sample.n_signals === 37, "app: now keeps forward payload in state");

  app.handleAction("go-forward", {});
  chk(sandbox.location.hash === "#/check", "app: go-forward switches hash to #/check");
  chk(app.state.scrollAnchor === "forward", "app: go-forward sets scroll anchor to forward");
  app.onRouteChange();
  await tick(80);
  chk(calls.some((c) => c.url === "/api/desk/forward" && c.method === "GET"), "app: check requests /api/desk/forward");
  chk(view().includes('id="forward"') && view().includes("ld-table-fwd-rules") && view().includes("ld-spark"), "app: check renders forward block");
  chk(normView().includes("Сигналов") && normView().includes(">37<"), "app: forward signals KPI rendered in app");
  chk(app.state.scrollAnchor === null, "app: scroll anchor consumed after check render");
  chk(!/честн/i.test(view()), "app: check with forward has no word «честность»");

  // forward endpoint fails on check: other panels survive, retry recovers
  const saved = routes["/api/desk/forward"];
  delete routes["/api/desk/forward"];
  app.state.screens.check.forward = null;
  app.state.screens.check.errorForward = null;
  app.onRouteChange();
  await tick(80);
  chk(view().includes("Сводка проверки") && normView().includes("Не удалось получить данные форварда"), "app: forward failure shows error block without breaking check");
  routes["/api/desk/forward"] = saved;
  const beforeRetry = calls.length;
  app.handleAction("retry", { getAttribute: () => null });
  await tick(100);
  chk(calls.slice(beforeRetry).some((c) => c.url === "/api/desk/forward"), "app: retry re-requests forward");
  chk(view().includes("ld-table-fwd-rules") && !normView().includes("Не удалось получить данные форварда"), "app: retry recovers forward block");

  // forward endpoint fails on now: KPI degrades to no data, screen still works
  delete routes["/api/desk/forward"];
  sandbox.location.hash = "#/now";
  app.state.screens.now.forward = null;
  app.state.screens.now.errorForward = null;
  app.onRouteChange();
  await tick(80);
  chk(view().includes("ld-table-now") && view().includes('data-action="go-forward"') && normView().includes("нет данных"), "app: now without forward shows no-data KPI and keeps table");
  routes["/api/desk/forward"] = saved;

  // dead forward on now and check
  routes["/api/desk/forward"] = deadForward();
  app.onRouteChange();
  await tick(80);
  chk(normView().includes("мёртв 2 ч") && view().includes('data-tone="short"'), "app: now shows dead forward KPI");
  sandbox.location.hash = "#/check";
  app.onRouteChange();
  await tick(80);
  chk(normView().includes("Форвард не отвечает") && view().includes("LD_DESK_FORWARD=1"), "app: check shows dead forward banner with run hint");
}

if (failures.length) {
  console.error("FAIL (" + failures.length + "):");
  for (const f of failures) console.error(" -", f);
  process.exit(1);
}
console.log("DESK FORWARD OK (KPI on now, forward block on check, app load/retry)");
