/* LIQUIDITY DESK — shared UI shell (F11).
 *
 * B1: 1-level dropdown menu with submenus (accordion <=768px), seat pill
 *     «N мест · research/demo», UTC clock + session, language (i18n.js),
 *     theme switch (oxide / fable).
 * B9: status bar — freshness ok/stale (>90 min = stale), source, count of
 *     substituted and source-less symbols, server time.
 *
 * Loaded after i18n.js and mode.js. Styling comes from /tokens.css and
 * /components.css only; this script injects no style rules and no root vars.
 */
(function () {
  "use strict";

  var THEME_KEY = "ld_theme";
  var THEMES = ["oxide", "fable"];
  var SEATS = ["CHIEF", "SCOUT", "SIGNAL", "SNIPER", "RISK",
               "EXIT", "WHALE", "RUG", "VERIFY", "JOURNAL"];
  var STALE_AFTER_S = 90 * 60;

  /* Navigation contract (§7): 2 levels, 1-level dropdown on desktop. Items
     without a route yet stay visibly disabled with a «скоро» tag. */
  var NAV = [
    { key: "shell.nav.overview", href: "/" },
    { key: "shell.nav.market", items: [
      { key: "shell.nav.screen", href: "/screen" },
      { key: "shell.nav.chart", href: "/chart" },
      { key: "shell.nav.zonesMap", href: "/zones-map" },
      { key: "shell.nav.heat", href: "/heat" }
    ] },
    { key: "shell.nav.zones", items: [
      { key: "shell.nav.reversals", href: "/reversals" },
      { key: "shell.nav.breakouts", href: "/breakouts" }
    ] },
    { key: "shell.nav.agents", items: [
      { key: "shell.nav.seats", href: "/#desk" },
      { key: "shell.nav.pipeline", href: "/pipeline" },
      { key: "shell.nav.llmReview", href: "/llm-review" },
      { key: "shell.nav.oracle", href: "/oracle" }
    ] },
    { key: "shell.nav.validation", items: [
      { key: "shell.nav.devOosHoldout", href: "/validation" },
      { key: "shell.nav.wfReplay", href: "/replay" },
      { key: "shell.nav.verdictsBrier", href: "/verdicts" },
      { key: "shell.nav.reviews", href: "/reviews" },
      { key: "shell.nav.calibration", href: "/calibration" }
    ] },
    { key: "shell.nav.journal", items: [
      { key: "shell.nav.paper", href: "/paper" },
      { key: "shell.nav.plans", href: "/plans" },
      { key: "shell.nav.closed", href: "/closed" },
      { key: "shell.nav.export", href: "/export" }
    ] },
    { key: "shell.nav.system", items: [
      { key: "shell.nav.capital", href: "/capital" },
      { key: "shell.nav.alerts", href: "/alerts" },
      { key: "shell.nav.diagnostics", href: "/diagnostics" },
      { key: "shell.nav.sources", href: "/api/health" },
      { key: "shell.nav.faq", href: "/faq" }
    ] }
  ];

  var PAGE_KEYS = {
    "/": "shell.page.overview",
    "/screen": "shell.page.screen",
    "/chart": "shell.page.chart",
    "/reviews": "shell.page.reviews",
    "/faq": "shell.page.faq",
    "/zones-map": "shell.page.zonesMap",
    "/heat": "shell.page.heat",
    "/reversals": "shell.page.reversals",
    "/breakouts": "shell.page.breakouts",
    "/pipeline": "shell.page.pipeline",
    "/llm-review": "shell.page.llmReview",
    "/oracle": "shell.page.oracle",
    "/paper": "shell.page.paper",
    "/validation": "shell.page.validation",
    "/replay": "shell.page.replay",
    "/verdicts": "shell.page.verdicts",
    "/calibration": "shell.page.calibration",
    "/plans": "shell.page.plans",
    "/closed": "shell.page.closed",
    "/export": "shell.page.export",
    "/capital": "shell.page.capital",
    "/alerts": "shell.page.alerts",
    "/diagnostics": "shell.page.diagnostics"
  };

  var theme = "oxide";
  var focusedSymbol = null;
  var lastStatus = null;

  function t(key, vars) {
    if (typeof window !== "undefined" && window.LD_I18N &&
        typeof window.LD_I18N.t === "function") {
      return window.LD_I18N.t(key, vars);
    }
    return key;
  }

  function esc(s) {
    return String(s == null ? "—" : s).replace(/[&<>"]/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c];
    });
  }

  function pad2(n) { return (n < 10 ? "0" : "") + n; }

  function byId(id) {
    return document.getElementById ? document.getElementById(id) : null;
  }

  function setText(id, val) {
    var el = byId(id);
    if (el) el.textContent = val == null ? "" : String(val);
  }

  function setTitle(id, val) {
    var el = byId(id);
    if (el && el.setAttribute) el.setAttribute("title", val == null ? "" : String(val));
  }

  function hasClass(el, cls) {
    return !!(el && el.classList && el.classList.contains && el.classList.contains(cls));
  }

  function setClass(el, cls, on) {
    if (!el || !el.classList) return;
    if (on) { if (el.classList.add) el.classList.add(cls); }
    else if (el.classList.remove) el.classList.remove(cls);
  }

  /* ── theme ─────────────────────────────────────────────────────────── */
  function readTheme() {
    try {
      var saved = localStorage.getItem(THEME_KEY);
      if (THEMES.indexOf(saved) >= 0) return saved;
    } catch (e) {}
    return "oxide";
  }

  function applyThemeAttr(next) {
    var val = THEMES.indexOf(next) >= 0 ? next : "oxide";
    var root = document.documentElement;
    if (root && root.setAttribute) root.setAttribute("data-theme", val);
    return val;
  }

  function updateThemeButton() {
    var btn = byId("ldThemeBtn");
    if (!btn) return;
    btn.textContent = t(theme === "fable" ? "shell.theme.fable" : "shell.theme.oxide");
    if (btn.setAttribute) {
      btn.setAttribute("aria-label", t("shell.theme.aria"));
      btn.setAttribute("title", t("shell.theme.aria"));
    }
  }

  function setTheme(next) {
    theme = applyThemeAttr(next);
    try { localStorage.setItem(THEME_KEY, theme); } catch (e) {}
    updateThemeButton();
    return theme;
  }

  theme = applyThemeAttr(readTheme());

  /* ── clock / session ───────────────────────────────────────────────── */
  function sessionKeyForHour(h) {
    if (h >= 7 && h < 12) return "session.london";
    if (h >= 12 && h < 16) return "session.london_ny";
    if (h >= 16 && h < 21) return "session.newyork";
    if (h >= 21 || h < 1) return "session.late";
    return "session.asia";
  }

  function clockText(date) {
    var d = date || new Date();
    var h = d.getUTCHours();
    var hm = pad2(h) + ":" + pad2(d.getUTCMinutes());
    return t("shell.clock", { hm: hm, session: t(sessionKeyForHour(h)) });
  }

  function updateClock() {
    var el = byId("ldClock");
    if (el) el.textContent = clockText(new Date());
  }

  function updatePill() {
    setText("ldDeskPill", t("shell.pill", { n: SEATS.length }));
  }

  /* ── navigation markup ─────────────────────────────────────────────── */
  function currentPath() {
    try { return String(location.pathname || "/"); } catch (e) { return "/"; }
  }

  function isActive(href) {
    var path = currentPath();
    if (href === "/") return path === "/";
    return path === href || path.indexOf(href + "/") === 0;
  }

  function navHtml() {
    var out = "";
    NAV.forEach(function (entry) {
      if (entry.href) {
        var on = isActive(entry.href);
        out += '<a class="ld-menu-link' + (on ? " on" : "") + '" href="' +
          esc(entry.href) + '"' + (on ? ' aria-current="page"' : "") +
          ' data-i18n="' + entry.key + '">' + esc(t(entry.key)) + "</a>";
        return;
      }
      out += '<div class="ld-menu-group"><button class="ld-menu-group-btn" type="button"' +
        ' aria-expanded="false"><span data-i18n="' + entry.key + '">' +
        esc(t(entry.key)) + '</span><span class="ar" aria-hidden="true">▸</span></button>' +
        '<div class="ld-submenu">';
      (entry.items || []).forEach(function (it) {
        if (it.href) {
          var subOn = isActive(it.href);
          out += '<a href="' + esc(it.href) + '"' + (subOn ? ' class="on" aria-current="page"' : "") +
            ' data-i18n="' + it.key + '">' + esc(t(it.key)) + "</a>";
        } else {
          out += '<span class="ld-nav-disabled" aria-disabled="true">' +
            '<span data-i18n="' + it.key + '">' + esc(t(it.key)) + "</span>" +
            '<span class="soon" data-i18n="shell.nav.soon">' + esc(t("shell.nav.soon")) + "</span></span>";
        }
      });
      out += "</div></div>";
    });
    return out;
  }

  function shellHtml() {
    return '<div class="dropdown" id="ldMenu">' +
      '<button class="ld-menu-btn" id="ldMenuBtn" type="button" aria-haspopup="true"' +
      ' aria-expanded="false" aria-controls="ldMenuPanel" data-i18n="shell.menu">' +
      esc(t("shell.menu")) + "</button>" +
      '<nav class="ld-menu-panel" id="ldMenuPanel" role="navigation" data-i18n-aria="shell.menu.aria"' +
      ' aria-label="' + esc(t("shell.menu.aria")) + '">' + navHtml() + "</nav></div>" +
      '<span class="ld-pill" id="ldDeskPill" role="status"></span>' +
      '<span class="ld-clock" id="ldClock"></span>' +
      '<button class="ld-theme-btn" id="ldThemeBtn" type="button"></button>';
  }

  function mountShellBar() {
    if (byId("ldShellBar")) return;
    var header = document.querySelector("header");
    if (!header) {
      header = document.createElement("header");
      if (document.body && document.body.insertBefore) {
        document.body.insertBefore(header, document.body.firstChild);
      }
    }
    var bar = document.createElement("div");
    bar.id = "ldShellBar";
    bar.className = "ld-shellbar";
    bar.innerHTML = shellHtml();
    if (header && header.appendChild) header.appendChild(bar);
  }

  function mountCrumbs() {
    var pageKey = PAGE_KEYS[currentPath()];
    if (!pageKey || byId("ldCrumbs")) return;
    var crumbs = document.createElement("nav");
    crumbs.id = "ldCrumbs";
    crumbs.className = "ld-crumbs";
    crumbs.setAttribute("data-i18n-aria", "shell.crumbs.aria");
    crumbs.setAttribute("aria-label", t("shell.crumbs.aria"));
    crumbs.innerHTML =
      '<a href="/" data-i18n="brand">' + esc(t("brand")) + "</a>" +
      '<span class="sep" aria-hidden="true">/</span>' +
      '<span class="cur" data-i18n="' + pageKey + '">' + esc(t(pageKey)) + "</span>";
    var header = document.querySelector("header");
    if (header && header.parentNode && header.parentNode.insertBefore) {
      header.parentNode.insertBefore(crumbs, header.nextSibling);
    } else if (document.body && document.body.insertBefore) {
      document.body.insertBefore(crumbs, document.body.firstChild);
    }
  }

  /* ── B9 status bar ─────────────────────────────────────────────────── */
  function serverClock(iso) {
    if (!iso) return "—";
    var d = new Date(iso);
    if (!d || !isFinite(d.getTime())) return "—";
    return pad2(d.getUTCHours()) + ":" + pad2(d.getUTCMinutes()) + ":" +
      pad2(d.getUTCSeconds()) + " UTC";
  }

  function statusSnapshot(health, hz) {
    var hzText = serverClock(hz && hz.ts);
    if (!health || health.ok !== true) {
      return {
        ok: false,
        fresh: t("shell.status.unknown"),
        freshState: "unknown",
        freshAgeMin: null,
        source: t("shell.status.error"),
        substituted: "—",
        noSource: "—",
        server: hzText
      };
    }
    var age = (typeof health.thesis_cache_age_s === "number" &&
      isFinite(health.thesis_cache_age_s)) ? health.thesis_cache_age_s : null;
    var state = age == null ? "unknown" : (age <= STALE_AFTER_S ? "ok" : "stale");
    var fresh = state === "unknown" ? t("shell.status.unknown") : t("shell.status." + state);
    var provider = health.provider != null && String(health.provider) !== ""
      ? String(health.provider) : t("shell.status.unknown");
    return {
      ok: true,
      fresh: fresh,
      freshState: state,
      freshAgeMin: age == null ? null : Math.round(age / 60),
      source: provider,
      substituted: (typeof health.substituted_count === "number" &&
        isFinite(health.substituted_count)) ? String(health.substituted_count) : "—",
      noSource: (typeof health.no_source_count === "number" &&
        isFinite(health.no_source_count)) ? String(health.no_source_count) : "—",
      server: hzText !== "—" ? hzText : serverClock(health.ts)
    };
  }

  function renderStatus(health, hz) {
    lastStatus = { health: health, hz: hz };
    var snap = statusSnapshot(health, hz);
    setText("ldFreshVal", snap.fresh);
    setTitle("ldFreshVal", snap.freshAgeMin == null ? "" :
      t("shell.status.ageMin", { n: snap.freshAgeMin }));
    var dot = byId("ldFreshDot");
    if (dot) {
      dot.className = "ld-status-dot" +
        (snap.freshState === "ok" ? " ok" :
          snap.freshState === "stale" ? " stale" : "");
    }
    var src = snap.source;
    setText("ldSrcVal", src.length > 90 ? src.slice(0, 90) + "…" : src);
    setTitle("ldSrcVal", src);
    setText("ldSubVal", snap.substituted);
    setText("ldNoVal", snap.noSource);
    setText("ldSrvVal", snap.server);
  }

  function fetchJson(url) {
    if (typeof fetch !== "function") return Promise.resolve(null);
    try {
      return fetch(url, { headers: { accept: "application/json" } })
        .then(function (r) {
          if (!r || !r.ok) return null;
          return r.json();
        })
        .catch(function () { return null; });
    } catch (e) {
      return Promise.resolve(null);
    }
  }

  function loadStatus() {
    return Promise.all([fetchJson("/api/health"), fetchJson("/api/healthz")])
      .then(function (res) { renderStatus(res[0], res[1]); });
  }

  function buildStatusBar() {
    if (byId("ldStatusBar")) return;
    var bar = document.createElement("div");
    bar.id = "ldStatusBar";
    bar.className = "ld-statusbar";
    bar.setAttribute("role", "status");
    bar.setAttribute("data-i18n-aria", "shell.status.aria");
    bar.setAttribute("aria-label", t("shell.status.aria"));
    bar.innerHTML =
      '<span class="ld-status-item"><i class="ld-status-dot" id="ldFreshDot"></i>' +
      '<span data-i18n="shell.status.fresh">' + esc(t("shell.status.fresh")) +
      '</span>: <b id="ldFreshVal">…</b></span>' +
      '<span class="ld-status-item"><span data-i18n="shell.status.source">' +
      esc(t("shell.status.source")) + '</span>: <b id="ldSrcVal">…</b></span>' +
      '<span class="ld-status-item"><span data-i18n="shell.status.subst">' +
      esc(t("shell.status.subst")) + '</span>: <b id="ldSubVal">—</b></span>' +
      '<span class="ld-status-item"><span data-i18n="shell.status.nosrc">' +
      esc(t("shell.status.nosrc")) + '</span>: <b id="ldNoVal">—</b></span>' +
      '<span class="ld-status-item"><span data-i18n="shell.status.server">' +
      esc(t("shell.status.server")) + '</span>: <b id="ldSrvVal">—</b></span>';
    var header = document.querySelector("header");
    if (header && header.parentNode && header.parentNode.insertBefore) {
      header.parentNode.insertBefore(bar, header.nextSibling);
    } else if (document.body && document.body.insertBefore) {
      document.body.insertBefore(bar, document.body.firstChild);
    }
  }

  /* ── menu interactions (keyboard + aria) ───────────────────────────── */
  function panelFocusables(panel) {
    if (!panel || !panel.querySelectorAll) return [];
    return Array.prototype.slice.call(
      panel.querySelectorAll('a[href], button:not([disabled])'));
  }

  function closeMenu(restoreFocus) {
    var dd = byId("ldMenu");
    var btn = byId("ldMenuBtn");
    if (!dd) return;
    setClass(dd, "open", false);
    if (btn) {
      btn.setAttribute("aria-expanded", "false");
      if (restoreFocus && btn.focus) btn.focus();
    }
    if (dd.querySelectorAll) {
      Array.prototype.forEach.call(dd.querySelectorAll(".ld-menu-group"), function (g) {
        setClass(g, "open", false);
        var gb = g.querySelector ? g.querySelector(".ld-menu-group-btn") : null;
        if (gb) gb.setAttribute("aria-expanded", "false");
      });
    }
  }

  function bindMenu() {
    var dd = byId("ldMenu");
    var btn = byId("ldMenuBtn");
    var panel = byId("ldMenuPanel");
    if (dd && btn) {
      btn.addEventListener("click", function (e) {
        if (e && e.stopPropagation) e.stopPropagation();
        var open = !hasClass(dd, "open");
        setClass(dd, "open", open);
        btn.setAttribute("aria-expanded", open ? "true" : "false");
        if (open) {
          var first = panelFocusables(panel)[0];
          if (first && first.focus) first.focus();
        }
      });
    }
    if (panel && panel.querySelectorAll) {
      Array.prototype.forEach.call(panel.querySelectorAll(".ld-menu-group-btn"), function (gb) {
        gb.addEventListener("click", function (e) {
          if (e && e.stopPropagation) e.stopPropagation();
          var group = gb.parentNode;
          var open = !hasClass(group, "open");
          setClass(group, "open", open);
          gb.setAttribute("aria-expanded", open ? "true" : "false");
        });
      });
      panel.addEventListener("keydown", function (e) {
        if (!e || (e.key !== "ArrowDown" && e.key !== "ArrowUp")) return;
        var items = panelFocusables(panel);
        if (!items.length) return;
        var idx = -1;
        for (var i = 0; i < items.length; i++) {
          if (items[i] === document.activeElement) idx = i;
        }
        var next = e.key === "ArrowDown" ? (idx + 1) % items.length
          : (idx <= 0 ? items.length - 1 : idx - 1);
        if (items[next] && items[next].focus) items[next].focus();
        if (e.preventDefault) e.preventDefault();
      });
    }
    var themeBtn = byId("ldThemeBtn");
    if (themeBtn) {
      themeBtn.addEventListener("click", function () {
        setTheme(theme === "oxide" ? "fable" : "oxide");
      });
    }
  }

  function syncI18n() {
    if (typeof window !== "undefined" && window.LD_I18N &&
        typeof window.LD_I18N.apply === "function") {
      try { window.LD_I18N.apply(); } catch (e) {}
    }
  }

  /* ── B8 toasts ────────────────────────────────────────────────────── */
  function ensureToastHost() {
    var host = byId("ldToasts");
    if (host) return host;
    host = document.createElement("div");
    host.id = "ldToasts";
    host.className = "ld-toasts";
    if (document.body && document.body.appendChild) document.body.appendChild(host);
    return host;
  }

  function toast(msg, kind, ttl) {
    var host = ensureToastHost();
    if (!host || !host.appendChild) return null;
    var el = document.createElement("div");
    el.className = "toast" + (kind === "ok" ? " ok" : kind === "err" ? " err" : "");
    el.textContent = String(msg == null ? "" : msg);
    if (el.setAttribute) el.setAttribute("role", kind === "err" ? "alert" : "status");
    host.appendChild(el);
    var wait = (typeof ttl === "number" && ttl >= 0) ? ttl : 4200;
    if (typeof setTimeout === "function") {
      setTimeout(function () {
        if (el.parentNode && el.parentNode.removeChild) el.parentNode.removeChild(el);
      }, wait);
    }
    return el;
  }

  /* ── global symbol selection (B2/B3) ─────────────────────────────── */
  function focusSym(sym) {
    var s = String(sym == null ? "" : sym).trim().toUpperCase();
    if (!s) return null;
    focusedSymbol = s;
    try {
      var search = "?symbol=" + encodeURIComponent(s);
      var win = typeof window !== "undefined" ? window : null;
      if (win && win.location && typeof URL === "function") {
        var u = new URL(win.location.href);
        u.searchParams.set("symbol", s);
        search = "?" + u.searchParams.toString();
        if (win.history && typeof win.history.replaceState === "function") {
          win.history.replaceState(null, "", u.pathname + search + u.hash);
        }
      } else if (typeof location !== "undefined" && typeof history !== "undefined" &&
                 history && typeof history.replaceState === "function") {
        history.replaceState(null, "", location.pathname + search + (location.hash || ""));
      }
    } catch (e) {}
    try {
      document.dispatchEvent(new CustomEvent("ld:focus-symbol", { detail: { symbol: s } }));
    } catch (e) {}
    var cards = document.querySelectorAll ? document.querySelectorAll("[data-symbol]") : [];
    Array.prototype.forEach.call(cards, function (el) {
      setClass(el, "sel", el && el.getAttribute && el.getAttribute("data-symbol") === s);
    });
    return s;
  }

  try {
    var qsSym = new URLSearchParams(location.search).get("symbol");
    if (qsSym) focusedSymbol = String(qsSym).trim().toUpperCase();
  } catch (e) {}

  function init() {
    if (!document.body) return;
    mountShellBar();
    buildStatusBar();
    mountCrumbs();
    bindMenu();
    updatePill();
    updateClock();
    updateThemeButton();
    syncI18n();
    loadStatus();
    if (typeof setInterval === "function") {
      setInterval(function () {
        if (document.hidden) return;
        updateClock();
        loadStatus();
      }, 60000);
    }
  }

  if (typeof document !== "undefined" && document.addEventListener) {
    document.addEventListener("click", function (e) {
      var dd = byId("ldMenu");
      if (!dd || !hasClass(dd, "open")) return;
      var node = e && e.target;
      while (node) {
        if (node === dd) return;
        node = node.parentNode;
      }
      closeMenu(false);
    });
    document.addEventListener("keydown", function (e) {
      if (!e || e.key !== "Escape") return;
      var dd = byId("ldMenu");
      if (dd && hasClass(dd, "open")) closeMenu(true);
    });
    document.addEventListener("ld:lang", function () {
      updatePill();
      updateClock();
      updateThemeButton();
      if (lastStatus) renderStatus(lastStatus.health, lastStatus.hz);
    });
  }

  if (typeof window !== "undefined") {
    window.LD_SHELL = {
      seats: SEATS.slice(),
      themes: THEMES.slice(),
      nav: NAV,
      staleAfterS: STALE_AFTER_S,
      navHtml: navHtml,
      shellHtml: shellHtml,
      sessionForHour: sessionKeyForHour,
      clockText: clockText,
      statusSnapshot: statusSnapshot,
      getTheme: function () { return theme; },
      setTheme: setTheme,
      toast: toast,
      focusSym: focusSym,
      getFocusSym: function () { return focusedSymbol; },
      refreshStatus: loadStatus
    };
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
