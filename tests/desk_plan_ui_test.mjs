// «План сделки» UI: блок в Сейчас / Журнале / Инструменте, рендер плана,
// предупреждения, чек-лист, кнопки дневника, локальные дефолты, runtime-фетч.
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
const NOW_MS = Date.parse("2027-01-01T10:00:00Z");

const handlers = {};
const fakeDocument = {
  readyState: "complete",
  addEventListener(name, fn) { (handlers[name] = handlers[name] || []).push(fn); },
  dispatch(name, ev) { (handlers[name] || []).forEach((fn) => fn(ev)); },
  getElementById() { return null; },
  querySelector() { return null; },
  querySelectorAll() { return []; }
};
const store = {};
const sandbox = {
  console, Date, Math, JSON, Number, String, isFinite, setTimeout, clearTimeout,
  Promise, document: fakeDocument,
  localStorage: {
    getItem(k) { return Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null; },
    setItem(k, v) { store[k] = String(v); }
  }
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
for (const f of JS) {
  vm.runInContext(readFileSync(path.join(ROOT, "web", "desk", "js", f), "utf8"), sandbox, { filename: f });
}
const LD = sandbox.LD;

const failures = [];
const chk = (ok, msg) => { if (!ok) failures.push(msg); };
const norm = (v) => String(v).replace(/\u00A0/g, " ");
const textOf = (html) => norm(html).replace(/<[^>]+>/g, " ");
const noJunk = (html, label) => chk(!/undefined|NaN|\[object Object\]/.test(html), "undefined/NaN in " + label);

const sig = fixture("signals.json").items[0];

function basePlan(over) {
  return Object.assign({
    signal_id: sig.id, signal_status: "triggered", symbol: "EURUSD",
    direction: "long", rule_id: "orb_m15", rule_name: "ORB M15",
    rule_status: "active", rule_known: true,
    entry: 1.0552, stop: 1.0532, target: 1.0592, target_label: "TP1", rr: 2.0,
    risk_distance: 0.002, risk_pct_of_price: 0.1895,
    cost_r: 0.0668, costs_measured: false, costs_source: "assumption",
    cost_r_basis: "estimate_window", cost_r_days: 0.3333,
    breakeven_winrate: 0.3556, breakeven_winrate_gross: 0.3333,
    net_r_at_target: 1.9332, deposit: 1000, currency: "USD",
    risk_pct: 0.5, risk_pct_requested: 0.5, risk_pct_clamped: false,
    risk_amount: 5.0,
    position_size: {
      lots: 0.02, min_lot: 0.01, lot_step: 0.01, units: 2000, contract: 100000,
      notional_usd: 2110.4, required_margin_usd: 70.35, leverage: 30,
      margin_source: "assumption", quote_to_usd: 1.0, risk_actual_usd: 4.0,
      risk_at_min_lot_usd: 2.0, min_lot_required_deposit_usd: null,
      veto: false, reason: ""
    },
    sample: {
      n: 40, hit: 0.5, avg_r_net: 0.5, oos_n: 12, oos_avg_r_net: 0.5,
      forward_n_closed: 0, forward_avg_r_net: null,
      costs_measured: false, costs_source: "assumption",
      group: { symbol: "EURUSD", tf: "15m", n: 40, hit: 0.5, avg_r_net: 0.5,
        oos_n: 12, oos_avg_r_net: 0.5, verdict: "active" }
    },
    checklist: [
      { id: "rule_active", label: "Правило active по rulebook", ok: true, text: "статус: active" },
      { id: "costs_measured", label: "Издержки измерены", ok: false, text: "источник: assumption" },
      { id: "sample_size", label: "Выборка бэктеста n≥30 и OOS≥10", ok: true, text: "n=40, OOS=12" },
      { id: "forward_sample", label: "Форвард-выборка есть", ok: false, text: "закрыто: 0" },
      { id: "target_edge", label: "Net R у цели > 0", ok: true, text: "R:R 2.00 − издержки 0.07R = +1.93R" },
      { id: "position_size", label: "Размер позиции ≥ 0.01 лота", ok: true, text: "0.02 лот" },
      { id: "risk_limit", label: "Риск в пределах risk_guard", ok: null, text: "0.5% из 2%" }
    ],
    warnings: [
      "издержки assumption (не измерены): cost_r учтён как оценка",
      "форвард-выборка пуста: 0 закрытых сигналов — реальный трек не подтверждён"
    ],
    diary: null
  }, over || {});
}

// ======================= 1. blockHtml: inputs, defaults, localStorage =======================
{
  const state = { risk: { account: { equity: 2000, risk_per_trade_pct: 1.0 } } };
  delete store["ld_desk_plan_deposit"];
  delete store["ld_desk_plan_risk"];
  const html = LD.plan.blockHtml(sig, state, { diary: true });
  noJunk(html, "plan block");
  chk(html.includes("План сделки"), "block: title");
  chk(html.includes('data-plan-signal="' + sig.id + '"'), "block: signal marker");
  chk(html.includes('data-plan-diary="1"'), "block: diary marker");
  chk(html.includes('data-plan-deposit="' + sig.id + '"') && html.includes('value="2000"'), "block: deposit default from risk account");
  chk(html.includes('data-plan-risk="' + sig.id + '"') && html.includes('value="1"'), "block: risk default from risk account");
  chk(html.includes("Расчёт плана…"), "block: loading placeholder");

  const noState = LD.plan.blockHtml(sig, {}, { diary: false });
  chk(noState.includes('value="1000"') && noState.includes('value="0.5"'), "block: fallback defaults 1000 / 0.5");
  chk(!noState.includes('data-plan-diary="1"'), "block: diary off for journal");

  store["ld_desk_plan_deposit"] = "250";
  store["ld_desk_plan_risk"] = "1.5";
  const saved = LD.plan.blockHtml(sig, state, { diary: true });
  chk(saved.includes('value="250"') && saved.includes('value="1.5"'), "block: localStorage prefs override defaults");
  delete store["ld_desk_plan_deposit"];
  delete store["ld_desk_plan_risk"];

  chk(LD.plan.blockHtml(null, state) === "", "block: no signal -> empty");
}

// ======================= 2. bodyHtml: full active plan =======================
{
  const html = LD.plan.bodyHtml(basePlan(), { diary: true });
  const h = norm(html);
  noJunk(html, "plan body active");
  chk(!/честн/i.test(html), "body: no word «честность»");
  chk(html.includes("Правило:") && html.includes("orb_m15") && html.includes("ORB M15"), "body: rule line");
  chk(html.includes(">активно<"), "body: active status badge");
  chk(h.includes("Размер позиции") && h.includes("0.02 лот"), "body: position size tile");
  chk(h.includes("2 000 ед.") && h.includes("номинал $2 110.40") && h.includes("маржа $70.35 (30×)"), "body: units/notional/margin");
  chk(h.includes("Риск в деньгах") && h.includes("$5.00") && h.includes("0.50% от $1 000.00"), "body: risk money tile");
  chk(html.includes("при лоте $4.00"), "body: actual risk at rounded lot");
  chk(html.includes("1R (до стопа)") && html.includes("0.00200") && html.includes("0.19% от цены"), "body: 1R tile");
  chk(html.includes("Издержки") && html.includes("0.07R") && html.includes("assumption") && html.includes("окно 0.33 дн"), "body: costs tile");
  chk(html.includes("Безубыточный winrate") && html.includes("35.6%") && html.includes("без издержек 33.3%"), "body: breakeven tile");
  chk(html.includes("Net R у цели") && html.includes("+1.93R") && html.includes("R:R 2.00") && html.includes("цель 1.05920 TP1"), "body: net R tile");
  chk(html.includes("Выборка правила") && html.includes("n=40, hit=50%, avg R=+0.50R") && html.includes("OOS n=12") && html.includes("forward n=0 (закрытых нет)"), "body: rule sample");
  chk(html.includes("мало данных"), "body: low sample badge");
  chk(html.includes("Сетап EUR/USD 15m") && html.includes(">можно торговать<"), "body: group sample + verdict badge");
  chk(html.includes("издержки assumption (не измерены)") && html.includes("форвард-выборка пуста"), "body: warnings rendered");
  chk(html.includes("ld-plan-warnings"), "body: warnings list");
  const checks = (html.match(/class="ld-plan-check is-/g) || []).length;
  chk(checks === 7, "body: 7 checklist items, got " + checks);
  chk(html.includes('is-ok"><span class="ld-plan-mark" aria-hidden="true">✓'), "body: ok mark");
  chk(html.includes('is-fail"><span class="ld-plan-mark" aria-hidden="true">✕'), "body: fail mark");
  chk(html.includes('is-unknown"><span class="ld-plan-mark" aria-hidden="true">?'), "body: unknown mark");
  chk(html.includes('data-plan-diary-action="took"') && html.includes('data-plan-diary-action="skipped"') &&
    html.includes('data-plan-diary-action="against"'), "body: diary buttons");
  chk(html.includes('data-plan-diary-signal="' + sig.id + '"'), "body: diary buttons carry diary-signal attr");
  chk(!/data-plan-diary-action="[^"]*"[^>]*data-plan-signal=/.test(html), "body: diary buttons are not plan blocks");
  chk(html.includes("Взял") && html.includes("Пропустил") && html.includes("Против системы"), "body: diary labels");
  chk(!html.includes('ld-plan-diary-chip on'), "body: no active diary chip without entry");
  chk(html.includes("не ордер") && html.includes("Минимальный лот 0.01"), "body: disclaimer");
}

// ======================= 3. probation / unknown / veto =======================
{
  const prob = basePlan({
    rule_status: "probation", rule_name: "D1 Donchian-20", rule_id: "d1_breakout",
    warnings: ["probation — не торговать, только наблюдение"],
    checklist: [{ id: "rule_active", label: "Правило active по rulebook", ok: false, text: "статус: probation" }]
  });
  const html = LD.plan.bodyHtml(prob, { diary: false });
  noJunk(html, "plan probation");
  chk(html.includes(">на испытании<"), "probation: status badge");
  chk(html.includes("probation — не торговать, только наблюдение"), "probation: warning text");
  chk(html.includes('<li class="tone-short">'), "probation: warning tone-short");
  chk(!html.includes("data-plan-diary-action"), "probation: diary hidden when opts.diary=false");

  const unknown = basePlan({ rule_status: "unknown", rule_known: false,
    warnings: ["статус правила неизвестен — не торговать, только наблюдение"] });
  const uHtml = LD.plan.bodyHtml(unknown, { diary: false });
  chk(uHtml.includes("статус неизвестен"), "unknown: status badge");
  chk(uHtml.includes("не торговать, только наблюдение"), "unknown: warning");

  const veto = basePlan({
    deposit: 50, risk_amount: 0.25,
    position_size: {
      lots: null, min_lot: 0.01, lot_step: 0.01, units: null, contract: 100000,
      notional_usd: null, required_margin_usd: null, leverage: 30,
      risk_actual_usd: null, risk_at_min_lot_usd: 2.0,
      min_lot_required_deposit_usd: 400.0, veto: true,
      reason: "минимальный лот 0.01 превышает допустимый риск"
    },
    warnings: ["минимальный лот 0.01 превышает риск: нужен депозит ≥ $400.00 (риск 0.01 лота $2.00)"],
    checklist: [{ id: "position_size", label: "Размер позиции ≥ 0.01 лота", ok: false,
      text: "минимальный лот 0.01 превышает допустимый риск" }]
  });
  const vHtml = LD.plan.bodyHtml(veto, { diary: false });
  noJunk(vHtml, "plan veto");
  chk(vHtml.includes("не рассчитан"), "veto: size not calculated");
  chk(vHtml.includes("нужен депозит ≥ $400.00"), "veto: min deposit hint");
  chk(vHtml.includes("минимальный лот 0.01 превышает допустимый риск"), "veto: reason shown");
  chk(vHtml.includes("tone-short"), "veto: short tone tile");
}

// ======================= 4. diary active state + escaping =======================
{
  const plan = basePlan({ diary: { action: "took", note: "x", outcome_r: 1.2 } });
  const html = LD.plan.bodyHtml(plan, { diary: true });
  noJunk(html, "plan diary active");
  chk(html.includes('data-plan-diary-action="took"') && html.includes('aria-pressed="true"'), "diary: took pressed");
  chk(/ld-plan-diary-chip on"[^>]*data-plan-diary-action="took"/.test(html) ||
    /data-plan-diary-action="took"[^>]*aria-pressed="true"/.test(html), "diary: active chip markup");
  chk(html.includes('data-plan-diary-action="skipped"') && html.includes('aria-pressed="false"'), "diary: skipped not pressed");

  const evil = basePlan({
    rule_name: "<img src=x onerror=1>",
    warnings: ["<script>alert(1)</script>"],
    checklist: [{ id: "x", label: "<b>label</b>", ok: false, text: "<i>text</i>" }],
    sample: null
  });
  const eHtml = LD.plan.bodyHtml(evil, { diary: false });
  noJunk(eHtml, "plan escaping");
  chk(!eHtml.includes("<script>alert(1)</script>"), "escaping: warning escaped");
  chk(!eHtml.includes("<img src=x"), "escaping: rule name escaped");
  chk(!eHtml.includes("<b>label</b>") && !eHtml.includes("<i>text</i>"), "escaping: checklist escaped");
}

// ======================= 5. views integration =======================
{
  const nowFx = fixture("now.json");
  const nowState = {
    now: nowFx, health: fixture("health.json"), closed: [],
    honesty: fixture("validation.json"), risk: fixture("risk.json"),
    forward: fixture("forward.json"), filter: "all", query: "",
    sort: { key: "default", dir: "asc" }, nowMs: NOW_MS
  };
  const nowHtml = LD.views.now.render(nowState);
  noJunk(nowHtml, "now with plan");
  chk(nowHtml.includes("План сделки"), "now: plan block title");
  const activeId = nowFx.active_signals[0].id;
  chk(nowHtml.includes('data-plan-signal="' + activeId + '"'), "now: plan block for active signal");
  chk(nowHtml.includes('data-plan-diary="1"'), "now: diary buttons enabled in plan block");

  const jState = {
    items: clone(fixture("signals.json").items), total: 12,
    filters: LD.views.journal.defaultFilters(), expanded: {}, nowMs: NOW_MS
  };
  const jSig = jState.items[0];
  jState.expanded[jSig.id] = true;
  const jHtml = LD.views.journal.render(jState);
  noJunk(jHtml, "journal with plan");
  chk(jHtml.includes("План сделки"), "journal: plan block in expanded row");
  chk(jHtml.includes('data-plan-signal="' + jSig.id + '"'), "journal: plan block signal id");
  const jDetail = jHtml.slice(jHtml.indexOf('ld-detail-row'));
  chk(!jDetail.includes('data-plan-diary="1"'), "journal: no duplicate plan diary buttons");
  chk(jDetail.includes('data-action="diary-action"'), "journal: existing diary controls kept");

  const instFx = fixture("instrument_BTCUSD.json");
  const iHtml = LD.views.instrument.render({
    symbol: "BTCUSD", data: instFx, accuracy: fixture("accuracy.json"),
    risk: fixture("risk.json"), nowMs: NOW_MS
  });
  noJunk(iHtml, "instrument with plan");
  chk(iHtml.includes("План сделки"), "instrument: plan block in card");
  const planSig = LD.views.instrument.pickPlanSignal(instFx);
  if (planSig) chk(iHtml.includes('data-plan-signal="' + planSig.id + '"'), "instrument: plan block signal id");

  const riskHtml = LD.views.risk.render({
    risk: fixture("risk.json"), ramp: fixture("ramp.json"),
    settings: fixture("settings.json"),
    form: { equity: 1000, riskPct: 0.5, dailyLimitPct: 2, maxPositions: 3 },
    calc: { symbol: "BTCUSD", entry: 87350, stop: 87100, target: 87800, riskPct: 0.5, equity: 1000 },
    nowMs: NOW_MS
  });
  noJunk(riskHtml, "risk cent hint");
  chk(riskHtml.includes("Центовый счёт: минимальный лот 0.01"), "risk: cent account hint");

  const setHtml = LD.views.settings.render({
    settings: fixture("settings.json"), form: LD.views.settings.formFromSettings(fixture("settings.json")),
    theme: "oxide", staleMin: 5, nowMs: NOW_MS
  });
  noJunk(setHtml, "settings alerts hint");
  chk(setHtml.includes("только по правилам со статусом active"), "settings: active-only alerts hint");
}

// ======================= 6. runtime fetch + diary click =======================
{
  const calls = [];
  LD.api = function (url, opts) {
    calls.push({ url: url, opts: opts || {} });
    if (url.indexOf("/diary/entry") === 0) {
      return Promise.resolve({ entry: { signal_id: "s1", action: opts.body.action, note: null, outcome_r: null } });
    }
    return Promise.resolve(basePlan({ signal_id: "s1" }));
  };
  const attrs = { "data-plan-signal": "s1", "data-plan-diary": "1" };
  const bodyEl = { innerHTML: "" };
  const stateEl = { textContent: "" };
  const inputs = {
    "[data-plan-deposit]": { value: "1500" },
    "[data-plan-risk]": { value: "1.25" }
  };
  const buttons = [
    { disabled: false, getAttribute(k) { return k === "data-plan-diary-action" ? "took" : null; } }
  ];
  const block = {
    attrs,
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null; },
    setAttribute(k, v) { attrs[k] = String(v); },
    querySelector(sel) {
      if (sel === "[data-plan-body]") return bodyEl;
      if (sel === "[data-plan-deposit]") return inputs["[data-plan-deposit]"];
      if (sel === "[data-plan-risk]") return inputs["[data-plan-risk]"];
      if (sel === "[data-plan-diary-state]") return stateEl;
      return null;
    },
    querySelectorAll(sel) { return sel === "[data-plan-diary-action]" ? buttons : []; }
  };
  await LD.plan.refresh(block);
  chk(calls.length === 1, "runtime: one plan request");
  chk(calls[0].url === "/plan/s1?deposit=1500&risk_pct=1.25", "runtime: plan url with deposit/risk: " + calls[0].url);
  chk(bodyEl.innerHTML.includes("Размер позиции") && bodyEl.innerHTML.includes("0.02 лот"), "runtime: body rendered");
  chk(block.getAttribute("data-plan-ready") === "1", "runtime: ready flag set");

  const btnNode = {
    getAttribute(k) {
      if (k === "data-plan-diary-signal") return "s1";
      if (k === "data-plan-diary-action") return "skipped";
      return null;
    },
    closest(sel) {
      if (sel === "[data-plan-diary-action]") return btnNode;
      if (sel === "[data-plan-signal]") return block;
      return null;
    }
  };
  fakeDocument.dispatch("click", {
    target: btnNode,
    preventDefault() {}
  });
  await new Promise((r) => setTimeout(r, 0));
  const diaryCall = calls.find((c) => c.url === "/diary/entry");
  chk(!!diaryCall, "runtime: diary POST sent");
  chk(diaryCall && diaryCall.opts.method === "POST", "runtime: diary method POST");
  chk(diaryCall && diaryCall.opts.body.signal_id === "s1" && diaryCall.opts.body.action === "skipped", "runtime: diary body");
  chk(bodyEl.innerHTML.includes('data-plan-diary-action="skipped"') && bodyEl.innerHTML.includes('aria-pressed="true"'), "runtime: diary chip updated after save");
  chk(stateEl.textContent === "Отмечено: пропустил", "runtime: diary state text");

  // ошибка сети в плане
  LD.api = function () { return Promise.reject(new Error("сеть недоступна")); };
  const block2 = {
    attrs: { "data-plan-signal": "s2" },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    querySelector(sel) {
      if (sel === "[data-plan-body]") return bodyEl;
      if (sel === "[data-plan-deposit]") return { value: "1000" };
      if (sel === "[data-plan-risk]") return { value: "0.5" };
      return null;
    },
    querySelectorAll() { return []; }
  };
  bodyEl.innerHTML = "";
  await LD.plan.refresh(block2);
  chk(bodyEl.innerHTML.includes("План не загрузился: сеть недоступна") && bodyEl.innerHTML.includes("Повторить"), "runtime: error with retry");
}

// файлы представлений не содержат слова «честность»
{
  for (const f of ["views-now.js", "views-journal.js", "views-instrument.js", "views-risk.js", "views-settings.js"]) {
    const src = readFileSync(path.join(ROOT, "web", "desk", "js", f), "utf8");
    chk(!/честн/i.test(src), f + ": no word «честность»");
  }
}

if (failures.length) {
  console.error("FAIL desk_plan_ui_test (" + failures.length + "):");
  for (const f of failures) console.error(" - " + f);
  process.exit(1);
}
console.log("DESK PLAN UI OK (block, body, warnings, checklist, diary, runtime)");
