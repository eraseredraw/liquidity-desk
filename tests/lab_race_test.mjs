// Гонка в лаборатории: ответ старой вкладки не должен затирать текущую,
// а ссылка «К содержанию» не должна сбрасывать вкладку на калькулятор.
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

const failures = [];
const chk = (ok, msg) => { if (!ok) failures.push(msg); };

function makeEl(id) {
  const listeners = {};
  return {
    id, innerHTML: "", textContent: "", title: "", focused: false,
    attrs: {},
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getAttribute(k) { return this.attrs[k] != null ? this.attrs[k] : null; },
    addEventListener(name, fn) { (listeners[name] = listeners[name] || []).push(fn); },
    dispatch(name, ev) { (listeners[name] || []).forEach((fn) => fn(ev)); },
    focus() { this.focused = true; },
    value: ""
  };
}

const elements = {};
const calcValues = {
  labCalcSymbol: "BTCUSD", labCalcSide: "long", labCalcEntry: "95000",
  labCalcStop: "94000", labCalcTarget: "97500", labCalcDeposit: "1000", labCalcRisk: "1"
};
for (const [id, v] of Object.entries(calcValues)) {
  elements[id] = makeEl(id);
  elements[id].value = v;
}
for (const id of ["labSection", "labTabs", "labRefresh", "labApiState", "labApiText"]) elements[id] = makeEl(id);

const rootListeners = {};
const docListeners = {};
const document = {
  readyState: "complete",
  title: "",
  getElementById(id) { return elements[id] || null; },
  addEventListener(name, fn) { (docListeners[name] = docListeners[name] || []).push(fn); }
};
const pending = [];
function fakeFetch(url) {
  let resolve;
  const promise = new Promise((r) => { resolve = r; });
  pending.push({
    url: String(url),
    resolve: (data) => resolve({ ok: true, status: 200, text: async () => JSON.stringify(data) })
  });
  return promise;
}
const sandbox = {
  console, Date, Math, JSON, Number, String, isFinite, setTimeout, clearTimeout,
  document, fetch: fakeFetch, location: { hash: "#calc" },
  addEventListener(name, fn) { (rootListeners[name] = rootListeners[name] || []).push(fn); }
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
for (const file of JS) vm.runInContext(readFileSync(file, "utf8"), sandbox, { filename: path.basename(file) });
const Lab = sandbox.Lab;
const view = elements.labSection;
const nav = elements.labTabs;
const tick = () => new Promise((r) => setTimeout(r, 0));

chk(pending.length === 1 && pending[0].url.startsWith("/api/desk/lab/calc?"), "init requests calc: " + (pending[0] && pending[0].url));
pending[0].resolve(Lab.localCalc({
  symbol: "BTCUSD", entry: "95000", stop: "94000", target: "97500", deposit: "1000", risk_pct: "1"
}));
await tick();
chk(view.innerHTML.includes("Калькулятор сделки") && view.innerHTML.includes("Результат"), "calc renders after response");

function switchHash(hash) {
  sandbox.location.hash = hash;
  (rootListeners.hashchange || []).forEach((fn) => fn());
}

// Переходим на «Режим рынка», запрос ещё в полёте.
switchHash("#regime");
const regimeReq = pending[pending.length - 1];
chk(regimeReq.url === "/api/desk/lab/regime", "regime requested");
chk(view.innerHTML.includes("Режим рынка") && view.innerHTML.includes("загрузка"), "regime loading shown");

// Не дожидаясь ответа, уходим на «Форвард-кривую».
switchHash("#forward");
const forwardReq = pending[pending.length - 1];
chk(forwardReq.url === "/api/desk/lab/forward-curve", "forward requested");
chk(view.innerHTML.includes("Форвард-кривая"), "forward loading shown");
chk(nav.innerHTML.includes('data-lab-tab="forward" class="on"'), "nav highlights forward");

// Старый ответ regime приходит после переключения — не должен затирать экран.
regimeReq.resolve(JSON.parse(JSON.stringify(Lab.DEMO.regime)));
await tick();
chk(!view.innerHTML.includes("Risk-on / risk-off"), "stale regime response does not overwrite forward view");
chk(view.innerHTML.includes("Форвард-кривая"), "forward view stays current after stale regime response");
chk(nav.innerHTML.includes('data-lab-tab="forward" class="on"'), "nav still highlights forward after stale response");

// Текущий ответ forward отрисовывается.
forwardReq.resolve(JSON.parse(JSON.stringify(Lab.DEMO.forwardCurve)));
await tick();
chk(view.innerHTML.includes("Форвард-кривая") && view.innerHTML.includes("Сводка"), "forward renders after its response");
chk(!view.innerHTML.includes("Risk-on / risk-off"), "forward view has no regime leftovers");

// Ссылка «К содержанию» не меняет hash и не сбрасывает вкладку.
let prevented = false;
const skipTarget = {
  closest(sel) {
    if (sel === "a.ld-skip") return { tagName: "A" };
    return null;
  }
};
(docListeners.click || []).forEach((fn) => fn({ target: skipTarget, preventDefault() { prevented = true; } }));
chk(prevented === true, "skip link prevents default");
chk(sandbox.location.hash === "#forward", "skip link keeps current hash");
chk(view.focused === true, "skip link focuses lab section");

if (failures.length) {
  console.error("FAIL lab_race_test:");
  for (const f of failures) console.error(" - " + f);
  process.exit(1);
}
console.log("ok lab_race_test (" + 14 + " checks)");
