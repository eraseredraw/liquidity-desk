// Клик и клавиатура по строке инструмента на «Сейчас»: вся строка tr[data-symbol]
// открывает #/instrument/<symbol>, а вложенные ссылки/кнопки работают как раньше.
import { readFileSync } from "node:fs";
import vm from "node:vm";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");
const JS = ["core.js", "ui.js", "views-now.js"];
const fixture = (name) => JSON.parse(readFileSync(path.join(ROOT, "web", "desk", "fixtures", name), "utf8"));

const handlers = {};
const document = {
  addEventListener(name, fn) { (handlers[name] = handlers[name] || []).push(fn); },
  dispatch(name, ev) { (handlers[name] || []).forEach((fn) => fn(ev)); }
};
const sandbox = {
  console, Date, Math, JSON, Number, String, isFinite, setTimeout, clearTimeout,
  document, location: { hash: "" }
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

function matchPart(el, part) {
  if (!el || !el.tagName) return false;
  part = part.trim();
  if (part.startsWith(".")) {
    return String(el.className || "").split(/\s+/).includes(part.slice(1));
  }
  if (part.startsWith("[") && part.endsWith("]")) {
    const attr = part.slice(1, -1);
    return el.getAttribute(attr) !== null;
  }
  const m = /^([a-z]+)?(\[([a-z-]+)(?:="([^"]*)")?\])?$/.exec(part);
  if (!m) return false;
  if (m[1] && el.tagName.toLowerCase() !== m[1]) return false;
  if (m[3]) {
    const val = el.getAttribute(m[3]);
    if (val === null) return false;
    if (m[4] !== undefined && val !== m[4]) return false;
  }
  return true;
}
function matches(el, selector) {
  return selector.split(",").some((s) => matchPart(el, s));
}
function makeNode(tag, attrs = {}, parent = null) {
  const n = {
    tagName: tag.toUpperCase(), className: attrs.class || "", attrs: Object.assign({}, attrs),
    parentNode: parent, children: [],
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; },
    matches(sel) { return matches(this, sel); },
    closest(sel) {
      let cur = this;
      while (cur) {
        if (cur.matches && cur.matches(sel)) return cur;
        cur = cur.parentNode;
      }
      return null;
    },
    contains(other) {
      let cur = other;
      while (cur) {
        if (cur === this) return true;
        cur = cur.parentNode;
      }
      return false;
    }
  };
  if (parent) parent.children.push(n);
  return n;
}

// 1. Разметка строки: вся строка кликабельна и доступна с клавиатуры.
const nowFx = fixture("now.json");
const html = LD.views.now.render({ now: nowFx, health: fixture("health.json"), nowMs: Date.parse("2027-01-01T10:00:00Z") });
const rowTag = (html.match(/<tr[^>]*data-symbol="BTCUSD"[^>]*>/) || [""])[0];
chk(rowTag.includes('class="ld-row-clickable"'), "row: has ld-row-clickable class: " + rowTag);
chk(rowTag.includes('tabindex="0"'), "row: focusable tabindex=0");
chk(rowTag.includes('role="link"'), "row: role=link");
chk(rowTag.includes('data-open-instrument="1"'), "row: data-open-instrument marker");
chk(rowTag.includes('aria-label="Открыть инструмент BTC/USDT"'), "row: aria-label");
chk(html.includes('<a class="sym-link" href="#/instrument/BTCUSD">'), "row: nested sym-link kept");
chk(LD.views.now.instrumentHref("A/B") === "#/instrument/A%2FB", "instrumentHref encodes symbol");

// 2. Клик по ячейке/тексту строки ведёт на инструмент.
const row = makeNode("tr", { "data-symbol": "BTCUSD", "data-open-instrument": "1", tabindex: "0" });
const tdPrice = makeNode("td", {}, row);
const priceSpan = makeNode("span", { class: "num" }, tdPrice);
const tdName = makeNode("td", {}, row);
const link = makeNode("a", { class: "sym-link", href: "#/instrument/BTCUSD" }, tdName);
const tdAction = makeNode("td", {}, row);
const btn = makeNode("button", { "data-action": "filter", "data-filter": "all" }, tdAction);

const click = (target, extra = {}) => {
  sandbox.location.hash = "";
  let prevented = false;
  document.dispatch("click", Object.assign({
    target, button: 0, defaultPrevented: false,
    preventDefault() { prevented = true; }
  }, extra));
  return { hash: sandbox.location.hash, prevented };
};

chk(click(priceSpan).hash === "#/instrument/BTCUSD", "click on price cell opens instrument");
chk(click(tdPrice).hash === "#/instrument/BTCUSD", "click on td opens instrument");
chk(click(row).hash === "#/instrument/BTCUSD", "click on tr opens instrument");
chk(click(priceSpan, { button: 1 }).hash === "", "middle click ignored");
chk(click(priceSpan, { ctrlKey: true }).hash === "", "ctrl-click ignored");
chk(click(link).hash === "", "click on nested sym-link is left to the anchor");
chk(click(btn).hash === "", "click on nested button is left to its action");

// 3. Клавиатура: Enter/Space на строке; на вложенной ссылке — не перехватываем.
const key = (target, k) => {
  sandbox.location.hash = "";
  let prevented = false;
  document.dispatch("keydown", {
    target, key: k, code: k === " " ? "Space" : k,
    preventDefault() { prevented = true; }
  });
  return { hash: sandbox.location.hash, prevented };
};
chk(key(row, "Enter").hash === "#/instrument/BTCUSD", "Enter on row opens instrument");
chk(key(row, "Enter").prevented === true, "Enter on row prevents default");
chk(key(row, " ").hash === "#/instrument/BTCUSD", "Space on row opens instrument");
chk(key(link, "Enter").hash === "", "Enter on nested link is not hijacked");
chk(key(priceSpan, "Enter").hash === "", "Enter on non-row span does nothing");

if (failures.length) {
  console.error("FAIL desk_now_row_click_test:");
  for (const f of failures) console.error(" - " + f);
  process.exit(1);
}
console.log("ok desk_now_row_click_test (" + 18 + " checks)");
