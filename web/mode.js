/* LIQUIDITY DESK — режим отображения: «Просто» (по умолчанию) и «Детально».
 *
 * Подключается в <head> без defer, чтобы не было вспышки подробностей до
 * применения режима. Правила простые:
 *
 *   html[data-mode="simple"]  ->  .detail-only   скрыто
 *   html[data-mode="detail"]  ->  .simple-only   скрыто
 *
 * Выбор запоминается в localStorage и переносится между страницами; ?mode=
 * перекрывает сохранённое (пригодится для показа/скриншотов).
 */
(function () {
  "use strict";

  var KEY = "ld_mode";
  var qs = new URLSearchParams(location.search).get("mode");
  var saved = null;
  try { saved = localStorage.getItem(KEY); } catch (e) {}
  var mode = qs === "simple" || qs === "detail" ? qs : (saved || "simple");

  function apply(m) {
    document.documentElement.setAttribute("data-mode", m);
    try { localStorage.setItem(KEY, m); } catch (e) {}
    var b = document.getElementById("ldModeToggle");
    if (b) {
      b.querySelectorAll("button").forEach(function (x) {
        x.classList.toggle("on", x.dataset.mode === m);
        x.setAttribute("aria-pressed", x.dataset.mode === m ? "true" : "false");
      });
    }
  }

  document.documentElement.setAttribute("data-mode", mode);

  var CSS = [
    'html[data-mode="simple"] .detail-only{display:none!important}',
    'html[data-mode="detail"] .simple-only{display:none!important}',
    '#ldModeToggle{display:inline-flex;gap:0;border:1px solid var(--line,#1d3038);',
    'border-radius:999px;overflow:hidden;background:var(--surface,#0e161a)}',
    '#ldModeToggle button{border:0;border-radius:0;padding:5px 12px;font-size:12px;',
    'background:transparent;color:var(--mut,#9fb3b8);cursor:pointer}',
    '#ldModeToggle button.on{background:var(--dom,#4cc9f0);color:#04161c;font-weight:700}',
    '.simple-note{font-size:13px;line-height:1.6;color:var(--text,#e8f1f2)}',
    '.simple-note b{color:var(--good,#3ddc84)}',
    '.simple-big{font-size:22px;font-weight:800;letter-spacing:.02em}'
  ].join("");

  function inject() {
    var st = document.createElement("style");
    st.textContent = CSS;
    document.head.appendChild(st);

    var host = document.querySelector("header") || document.body;
    var box = document.createElement("div");
    box.id = "ldModeToggle";
    box.setAttribute("role", "group");
    box.setAttribute("data-i18n-aria", "mode.aria");
    box.setAttribute("aria-label", tr("mode.aria", "Режим отображения"));
    box.innerHTML = '<button data-mode="simple" type="button" data-i18n="mode.simple">Просто</button>' +
                    '<button data-mode="detail" type="button" data-i18n="mode.detail">Детально</button>';
    box.querySelectorAll("button").forEach(function (x) {
      x.onclick = function () { apply(x.dataset.mode); };
    });
    host.appendChild(box);
    apply(document.documentElement.getAttribute("data-mode") || mode);
  }

  function tr(key, fallback) {
    return window.LD_I18N ? window.LD_I18N.t(key) : fallback;
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", inject);
  } else {
    inject();
  }

  document.addEventListener("keydown", function (e) {
    if (e.key === "m" && !e.ctrlKey && !e.metaKey && !e.altKey &&
        !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) {
      apply(document.documentElement.getAttribute("data-mode") === "simple" ? "detail" : "simple");
    }
  });
})();
