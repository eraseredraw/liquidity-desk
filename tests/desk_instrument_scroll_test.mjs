// Ссылка «к статистике ↑» на карточке инструмента прокручивает к панели,
// а не меняет hash (иначе SPA-роутер уводит с экрана на «Сейчас»).
import { readFileSync } from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");
const fixture = (name) => JSON.parse(readFileSync(path.join(ROOT, "web", "desk", "fixtures", name), "utf8"));
const JS = ["core.js", "ui.js", "views-instrument.js"];

const failures = [];
const chk = (ok, msg) => { if (!ok) failures.push(msg); };

const handlers = {};
let scrolled = null;
const statsEl = {
  scrollIntoView(opts) { scrolled = opts || true; }
};
const document = {
  addEventListener(name, fn) { (handlers[name] = handlers[name] || []).push(fn); },
  getElementById(id) { return id === "statsPanel" ? statsEl : null; }
};
const sandbox = { console, Date, Math, JSON, Number, String, isFinite, setTimeout, clearTimeout, document, location: { hash: "#/instrument/BTCUSD" } };
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
for (const f of JS) vm.runInContext(readFileSync(path.join(ROOT, "web", "desk", "js", f), "utf8"), sandbox, { filename: f });
const LD = sandbox.LD;

const html = LD.views.instrument.render({
  symbol: "BTCUSD",
  data: fixture("instrument_BTCUSD.json"),
  accuracy: fixture("accuracy.json"),
  risk: fixture("risk.json"),
  nowMs: Date.parse("2027-01-01T10:00:00Z")
});
chk(html.includes('data-scroll-to="statsPanel"'), "instrument: stats link carries data-scroll-to");
chk(html.includes('href="#statsPanel" data-scroll-to="statsPanel"'), "instrument: stats link markup");
chk(!/href="#statsPanel"(?! data-scroll-to)/.test(html), "instrument: no bare #statsPanel anchors left");

const link = {
  getAttribute(k) { return k === "data-scroll-to" ? "statsPanel" : null; }
};
const target = { closest(sel) { return sel === "[data-scroll-to]" ? link : null; } };
let prevented = false;
for (const fn of handlers.click || []) fn({ target, preventDefault() { prevented = true; } });
chk(prevented === true, "instrument: scroll link prevents default navigation");
chk(scrolled && scrolled.block === "start", "instrument: scrolls statsPanel into view: " + JSON.stringify(scrolled));
chk(sandbox.location.hash === "#/instrument/BTCUSD", "instrument: hash stays on instrument");

if (failures.length) {
  console.error("FAIL desk_instrument_scroll_test:");
  for (const f of failures) console.error(" - " + f);
  process.exit(1);
}
console.log("ok desk_instrument_scroll_test (6 checks)");
