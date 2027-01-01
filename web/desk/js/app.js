/* liquidity-desk SPA — router, data loading, events. */
(function () {
  var root = typeof window !== "undefined" ? window : globalThis;
  var LD = (root.LD = root.LD || {});
  var isNum = LD.isNum;

  var state = {
    route: { name: "now", params: {} },
    seq: 0,
    screens: {},
    chartHandle: null,
    lastHealth: null,
    lastSymbol: null,
    prefs: { lang: "ru", theme: "oxide", staleMin: 5 }
  };
  var TABS = ["now", "instrument", "journal", "check", "risk", "settings"];
  var PREF_KEYS = { lang: "ld_desk_lang", theme: "ld_desk_theme", staleMin: "ld_desk_stale_min", symbol: "ld_desk_last_symbol" };

  function readPref(key) {
    try { return root.localStorage ? root.localStorage.getItem(PREF_KEYS[key]) : null; } catch (e) { return null; }
  }
  function writePref(key, val) {
    try { if (root.localStorage) root.localStorage.setItem(PREF_KEYS[key], String(val)); } catch (e) {}
  }
  function normalizeErr(e) {
    if (!e) return { message: "неизвестная ошибка" };
    if (e instanceof Error) return { message: e.message || "ошибка", status: e.status || null, code: e.code || null };
    return { message: String(e.message || e), status: e.status || null, code: e.code || null };
  }

  function api(path, opts) {
    opts = opts || {};
    var url = "/api/desk" + path;
    var timeoutMs = opts.timeout || 10000;
    var ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    var timer = ctrl ? setTimeout(function () { try { ctrl.abort(); } catch (e) {} }, timeoutMs) : null;
    var init = { method: opts.method || "GET", headers: {} };
    if (opts.body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(opts.body);
    }
    if (ctrl) init.signal = ctrl.signal;
    return fetch(url, init).then(function (res) {
      return res.json().catch(function () { return null; }).then(function (data) {
        if (!res.ok) {
          var err = new Error((data && data.error && data.error.message) || ("HTTP " + res.status));
          err.status = res.status;
          err.code = data && data.error ? data.error.code : null;
          throw err;
        }
        return data;
      });
    }, function (e) {
      if (e && e.name === "AbortError") {
        var te = new Error("таймаут " + Math.round(timeoutMs / 1000) + " с");
        te.code = "timeout";
        throw te;
      }
      var ne = new Error("сеть недоступна");
      ne.code = "network";
      throw ne;
    }).finally(function () { if (timer) clearTimeout(timer); });
  }
  LD.api = api;

  /* --- header --- */
  function applyTheme() {
    try {
      if (document.documentElement) document.documentElement.setAttribute("data-theme", state.prefs.theme);
    } catch (e) {}
  }
  function applyLang() {
    LD.setLang(state.prefs.lang);
    try {
      if (document.documentElement) document.documentElement.setAttribute("lang", LD.lang);
      var nodes = document.querySelectorAll("[data-i18n]");
      for (var i = 0; i < nodes.length; i++) {
        var k = nodes[i].getAttribute("data-i18n");
        nodes[i].textContent = LD.t(k, nodes[i].textContent);
      }
      var langBtn = document.getElementById("btnLang");
      if (langBtn) langBtn.textContent = LD.lang === "en" ? "RU" : "EN";
    } catch (e) {}
  }
  function updateHeader() {
    try {
      var route = state.route.name;
      var navs = document.querySelectorAll("[data-nav]");
      for (var i = 0; i < navs.length; i++) {
        var n = navs[i];
        var isActive = n.getAttribute("data-nav") === route;
        if (isActive) { n.setAttribute("aria-current", "page"); n.classList.add("on"); }
        else { n.removeAttribute("aria-current"); n.classList.remove("on"); }
        if (n.getAttribute("data-nav") === "instrument") {
          var sym = state.lastSymbol || "BTCUSD";
          n.setAttribute("href", "#/instrument/" + encodeURIComponent(sym));
        }
      }
      var dot = document.getElementById("sentinelDot");
      var stext = document.getElementById("sentinelText");
      var h = state.lastHealth;
      var sent = h && h.sentinel ? h.sentinel : null;
      if (dot && stext) {
        if (!sent) {
          dot.setAttribute("data-tone", "mut");
          stext.textContent = "sentinel —";
        } else if (sent.alive === false) {
          dot.setAttribute("data-tone", "short");
          stext.textContent = "sentinel " + LD.t("sentinel.dead", "мёртв") +
            (isNum(sent.age_sec) ? " " + LD.fmtShortAge(sent.age_sec) : "");
        } else {
          dot.setAttribute("data-tone", "good");
          stext.textContent = "sentinel " + LD.t("sentinel.alive", "жив") +
            (sent.last_beat_utc ? " · " + LD.fmtTimeMSK(sent.last_beat_utc) + " MSK" : "");
        }
      }
      var fb = document.getElementById("freshBadge");
      if (fb) {
        var fi = LD.freshnessInfo(h, state.prefs.staleMin * 60);
        fb.setAttribute("data-tone", fi.level === "fresh" ? "mut" : fi.level === "unknown" ? "mut" : "acc");
        fb.textContent = fi.level === "fresh" ? "обновлено " + LD.fmtTimeMSK(h && h.server_time_utc) + " MSK · " + (fi.ageSec !== null ? LD.fmtShortAge(fi.ageSec) + " назад" : "—") : fi.text;
      }
    } catch (e) {}
  }

  function toast(text, kind) {
    try {
      var box = document.getElementById("toasts");
      if (!box) return;
      var el = document.createElement("div");
      el.className = "toast " + (kind === "err" ? "err" : "ok");
      el.setAttribute("role", "status");
      el.textContent = text;
      box.appendChild(el);
      setTimeout(function () { if (el.parentNode) el.parentNode.removeChild(el); }, 4200);
    } catch (e) {}
  }

  /* --- focus preservation across re-renders --- */
  var FOCUS_ATTRS = ["data-search", "data-journal-filter", "data-calc-field", "data-risk-field", "data-setting-field", "data-add-query"];
  function captureFocus() {
    try {
      var a = document.activeElement;
      if (!a || !a.getAttribute) return null;
      for (var i = 0; i < FOCUS_ATTRS.length; i++) {
        var attr = FOCUS_ATTRS[i];
        if (a.hasAttribute && a.hasAttribute(attr)) {
          var sel = "[" + attr + '="' + String(a.getAttribute(attr)).replace(/"/g, '\\"') + '"]';
          return { sel: sel, start: a.selectionStart, end: a.selectionEnd };
        }
      }
    } catch (e) {}
    return null;
  }
  function restoreFocus(f) {
    if (!f) return;
    try {
      var el = document.querySelector(f.sel);
      if (!el) return;
      el.focus();
      if (typeof el.setSelectionRange === "function" && f.start != null) {
        try { el.setSelectionRange(f.start, f.end); } catch (e) {}
      }
    } catch (e) {}
  }

  function renderView(opts) {
    opts = opts || {};
    var el = document.getElementById("view");
    if (!el) return;
    var name = state.route.name;
    var vs = state.screens[name];
    if (!vs) return;
    vs.staleSec = state.prefs.staleMin * 60;
    var html;
    try {
      html = LD.views[name].render(vs);
    } catch (e) {
      html = LD.ui.errorBlock({ title: "Ошибка отрисовки экрана", hint: String(e && e.message || e), action: "retry" });
    }
    var f = opts.preserveFocus ? captureFocus() : null;
    el.innerHTML = html;
    if (f) restoreFocus(f);
    updateHeader();
  }

  function mountChart() {
    var vs = state.screens.instrument;
    if (state.route.name !== "instrument" || !vs || !vs.data || vs.chartError) return;
    var container = document.getElementById("chart");
    if (!container) return;
    if (state.chartHandle) {
      try { state.chartHandle.destroy(); } catch (e) {}
      state.chartHandle = null;
    }
    var plan = LD.views.instrument.pickPlanSignal(vs.data);
    var model = LD.views.instrument.chartModel(vs.data, plan);
    var res = LD.chart.mount(container, model);
    if (!res || !res.ok) {
      vs.chartError = (res && res.error) || "ошибка отрисовки графика";
      renderView();
    } else {
      state.chartHandle = res;
    }
  }

  /* --- loaders --- */
  function loadNow() {
    var seq = ++state.seq;
    var prev = state.screens.now || {};
    var vs = state.screens.now = {
      loading: true,
      now: prev.now || null, health: prev.health || null,
      closed: prev.closed !== undefined ? prev.closed : null,
      honesty: prev.honesty || null, risk: prev.risk || null,
      filter: prev.filter || "all", query: prev.query || "",
      sort: prev.sort || { key: "default", dir: "asc" },
      error: null, nowMs: Date.now()
    };
    renderView();
    return Promise.allSettled([
      api("/now"), api("/health"),
      api("/signals?status=closed_tp,closed_sl,closed_timeout,closed_invalidated&limit=5"),
      apiValidation(), api("/risk")
    ]).then(function (res) {
      if (seq !== state.seq || state.route.name !== "now") return;
      vs.loading = false; vs.nowMs = Date.now();
      if (res[0].status === "fulfilled") vs.now = res[0].value;
      else vs.error = normalizeErr(res[0].reason);
      if (res[1].status === "fulfilled") { vs.health = res[1].value; state.lastHealth = res[1].value; }
      else if (!vs.error) vs.error = normalizeErr(res[1].reason);
      if (res[2].status === "fulfilled" && res[2].value && Array.isArray(res[2].value.items)) vs.closed = res[2].value.items;
      if (res[3].status === "fulfilled") vs.honesty = res[3].value;
      if (res[4].status === "fulfilled") vs.risk = res[4].value;
      renderView();
    });
  }

  function loadInstrument(symbol) {
    var seq = ++state.seq;
    state.lastSymbol = symbol;
    writePref("symbol", symbol);
    var prev = state.screens.instrument || {};
    var same = prev.symbol === symbol;
    var vs = state.screens.instrument = {
      loading: true, symbol: symbol,
      data: same ? prev.data || null : null,
      accuracy: same ? prev.accuracy || null : null,
      risk: prev.risk || null,
      error: null, chartError: null, nowMs: Date.now()
    };
    renderView();
    return Promise.allSettled([
      api("/instruments/" + encodeURIComponent(symbol)),
      api("/accuracy?symbol=" + encodeURIComponent(symbol)),
      api("/risk"),
      api("/health")
    ]).then(function (res) {
      if (seq !== state.seq || state.route.name !== "instrument" || state.route.params.symbol !== symbol) return;
      vs.loading = false; vs.nowMs = Date.now();
      if (res[0].status === "fulfilled") vs.data = res[0].value;
      else vs.error = normalizeErr(res[0].reason);
      if (res[1].status === "fulfilled") vs.accuracy = res[1].value;
      if (res[2].status === "fulfilled") vs.risk = res[2].value;
      if (res[3] && res[3].status === "fulfilled") state.lastHealth = res[3].value;
      renderView();
      mountChart();
    });
  }

  function loadJournal() {
    var seq = ++state.seq;
    var prev = state.screens.journal || {};
    var vs = state.screens.journal = {
      loading: true,
      items: prev.items || [], total: prev.total != null ? prev.total : null,
      filters: prev.filters || LD.views.journal.defaultFilters(),
      expanded: prev.expanded || {},
      error: null, nowMs: Date.now()
    };
    renderView();
    return Promise.allSettled([api("/signals?limit=200"), api("/health")]).then(function (res) {
      if (seq !== state.seq || state.route.name !== "journal") return;
      vs.loading = false; vs.nowMs = Date.now();
      if (res[1] && res[1].status === "fulfilled") state.lastHealth = res[1].value;
      if (res[0].status === "fulfilled") {
        var v = res[0].value || {};
        vs.items = Array.isArray(v.items) ? v.items : [];
        vs.total = isNum(v.total) ? Number(v.total) : vs.items.length;
      } else vs.error = normalizeErr(res[0].reason);
      renderView();
    });
  }

  function apiValidation() {
    return api("/validation").catch(function (e) {
      if (e && (e.status === 404 || e.status === 405)) return api("/honesty");
      throw e;
    });
  }

  function loadCheck() {
    var seq = ++state.seq;
    var prev = state.screens.check || {};
    var vs = state.screens.check = {
      loading: true,
      accuracy: prev.accuracy || null, rulebook: prev.rulebook || null, honesty: prev.honesty || null,
      errorAccuracy: null, errorRulebook: null, errorHonesty: null, nowMs: Date.now()
    };
    renderView();
    return Promise.allSettled([api("/accuracy"), api("/rulebook"), apiValidation(), api("/health")]).then(function (res) {
      if (seq !== state.seq || state.route.name !== "check") return;
      vs.loading = false; vs.nowMs = Date.now();
      if (res[3] && res[3].status === "fulfilled") state.lastHealth = res[3].value;
      if (res[0].status === "fulfilled") vs.accuracy = res[0].value; else vs.errorAccuracy = normalizeErr(res[0].reason);
      if (res[1].status === "fulfilled") vs.rulebook = res[1].value; else vs.errorRulebook = normalizeErr(res[1].reason);
      if (res[2].status === "fulfilled") vs.honesty = res[2].value; else vs.errorHonesty = normalizeErr(res[2].reason);
      renderView();
    });
  }

  function loadRisk() {
    var seq = ++state.seq;
    var prev = state.screens.risk || {};
    var vs = state.screens.risk = {
      loading: true,
      risk: prev.risk || null, ramp: prev.ramp || null, settings: prev.settings || null,
      form: prev.form || {}, calc: prev.calc || {},
      saving: false, saved: false, saveError: null,
      error: null, errorRamp: null, nowMs: Date.now()
    };
    renderView();
    return Promise.allSettled([api("/risk"), api("/ramp"), api("/settings"), api("/health")]).then(function (res) {
      if (seq !== state.seq || state.route.name !== "risk") return;
      vs.loading = false; vs.nowMs = Date.now();
      if (res[3] && res[3].status === "fulfilled") state.lastHealth = res[3].value;
      if (res[0].status === "fulfilled") vs.risk = res[0].value; else vs.error = normalizeErr(res[0].reason);
      if (res[1].status === "fulfilled") vs.ramp = res[1].value; else vs.errorRamp = normalizeErr(res[1].reason);
      if (res[2].status === "fulfilled") vs.settings = res[2].value;
      var acc = (vs.risk && vs.risk.account) || {};
      if (!vs.form || vs.form.equity === undefined) {
        vs.form = {
          equity: isNum(acc.equity) ? acc.equity : "",
          riskPct: isNum(acc.risk_per_trade_pct) ? acc.risk_per_trade_pct : "",
          dailyLimitPct: isNum(acc.daily_loss_limit_pct) ? acc.daily_loss_limit_pct : "",
          maxPositions: isNum(acc.max_open_positions) ? acc.max_open_positions : ""
        };
      }
      if (!vs.calc || !vs.calc.symbol) {
        var syms = LD.views.risk.calcSymbols(vs.settings);
        vs.calc = {
          symbol: syms.length ? syms[0].symbol : "",
          entry: "", stop: "", target: "",
          riskPct: isNum(acc.risk_per_trade_pct) ? acc.risk_per_trade_pct : "",
          equity: isNum(acc.equity) ? acc.equity : ""
        };
      }
      renderView();
    });
  }

  function loadSettings() {
    var seq = ++state.seq;
    var prev = state.screens.settings || {};
    var vs = state.screens.settings = {
      loading: true,
      settings: prev.settings || null, form: prev.form || null,
      addQuery: prev.addQuery || "", dirty: !!prev.dirty,
      saving: false, saved: false, saveError: null,
      theme: state.prefs.theme, staleMin: state.prefs.staleMin,
      error: null
    };
    renderView();
    return Promise.allSettled([api("/settings"), api("/health")]).then(function (res) {
      if (seq !== state.seq || state.route.name !== "settings") return;
      vs.loading = false;
      if (res[1] && res[1].status === "fulfilled") state.lastHealth = res[1].value;
      if (res[0].status === "fulfilled") {
        vs.settings = res[0].value || {};
        if (!vs.dirty) vs.form = LD.views.settings.formFromSettings(vs.settings);
      } else vs.error = normalizeErr(res[0].reason);
      renderView();
    });
  }

  function reloadCurrent() {
    var r = state.route;
    if (r.name === "now") return loadNow();
    if (r.name === "instrument") return loadInstrument(r.params.symbol);
    if (r.name === "journal") return loadJournal();
    if (r.name === "check") return loadCheck();
    if (r.name === "risk") return loadRisk();
    if (r.name === "settings") return loadSettings();
  }

  function onRouteChange() {
    var hash = (root.location && root.location.hash) || "";
    var route = LD.parseRoute(hash);
    if (state.route.name === "settings" && state.screens.settings && state.screens.settings.dirty && route.name !== "settings") {
      var ok = true;
      try { if (typeof root.confirm === "function") ok = root.confirm("Изменения в настройках не сохранены. Уйти без сохранения?"); } catch (e) {}
      if (!ok) {
        try { root.location.hash = "#/settings"; } catch (e) {}
        return;
      }
    }
    if (state.chartHandle) {
      try { state.chartHandle.destroy(); } catch (e) {}
      state.chartHandle = null;
    }
    state.route = route;
    updateHeader();
    reloadCurrent();
  }

  /* --- actions --- */
  function saveRisk() {
    var vs = state.screens.risk;
    if (!vs || vs.saving) return Promise.resolve();
    var form = vs.form || {};
    var r = Number(form.riskPct), d = Number(form.dailyLimitPct), m = Number(form.maxPositions);
    vs.saveError = null; vs.saved = false;
    if (!isFinite(r) || r <= 0) { vs.saveError = "риск на сделку должен быть больше 0"; renderView({ preserveFocus: true }); return Promise.resolve(); }
    if (!isFinite(d) || d <= 0) { vs.saveError = "дневной лимит должен быть больше 0"; renderView({ preserveFocus: true }); return Promise.resolve(); }
    if (!isFinite(m) || m < 1 || Math.floor(m) !== m) { vs.saveError = "макс. позиций должно быть целым числом ≥ 1"; renderView({ preserveFocus: true }); return Promise.resolve(); }
    vs.saving = true;
    renderView({ preserveFocus: true });
    return api("/settings", { method: "POST", body: { risk: { risk_per_trade_pct: r, daily_loss_limit_pct: d, max_open_positions: m } } })
      .then(function (resp) {
        if (state.route.name !== "risk") return;
        vs.saving = false; vs.saved = true;
        if (resp && resp.risk && vs.risk && vs.risk.account) {
          if (isNum(resp.risk.risk_per_trade_pct)) vs.risk.account.risk_per_trade_pct = Number(resp.risk.risk_per_trade_pct);
          if (isNum(resp.risk.daily_loss_limit_pct)) vs.risk.account.daily_loss_limit_pct = Number(resp.risk.daily_loss_limit_pct);
          if (isNum(resp.risk.max_open_positions)) vs.risk.account.max_open_positions = Number(resp.risk.max_open_positions);
        }
        toast("Лимиты сохранены", "ok");
        renderView();
      }, function (e) {
        vs.saving = false;
        vs.saveError = (e && e.message) || "ошибка сети";
        renderView({ preserveFocus: true });
      });
  }

  function saveSettings() {
    var vs = state.screens.settings;
    if (!vs || vs.saving) return Promise.resolve();
    var form = vs.form;
    var payload = {
      watchlist: (form.watchlist || []).map(function (w) { return w.symbol; }),
      timeframes: (form.timeframes || []).slice(),
      locale: form.locale,
      risk: {
        risk_per_trade_pct: Number(form.risk.risk_per_trade_pct),
        daily_loss_limit_pct: Number(form.risk.daily_loss_limit_pct),
        max_open_positions: Number(form.risk.max_open_positions)
      },
      alert_channels: (form.alert_channels || []).slice()
    };
    vs.saving = true; vs.saveError = null; vs.saved = false;
    renderView();
    return api("/settings", { method: "POST", body: payload }).catch(function (e) {
      if (e && e.status === 400 && payload.alert_channels) {
        var p2 = {};
        Object.keys(payload).forEach(function (k) { if (k !== "alert_channels") p2[k] = payload[k]; });
        return api("/settings", { method: "POST", body: p2 });
      }
      throw e;
    }).then(function (resp) {
      if (state.route.name !== "settings") return;
      vs.saving = false; vs.dirty = false; vs.saved = true;
      if (resp && typeof resp === "object") {
        vs.settings = resp;
        vs.form = LD.views.settings.formFromSettings(resp);
        if (resp.locale === "ru" || resp.locale === "en") {
          state.prefs.lang = resp.locale;
          writePref("lang", resp.locale);
          applyLang();
        }
      }
      toast("Настройки сохранены", "ok");
      renderView();
    }, function (e) {
      vs.saving = false;
      vs.saveError = (e && e.message) || "ошибка сети";
      renderView();
    });
  }

  function exportCsv() {
    var vs = state.screens.journal;
    if (!vs) return;
    var items = LD.views.journal.filterItems(vs.items, vs.filters, vs.nowMs || Date.now());
    var csv = LD.views.journal.toCSV(items);
    try {
      var blob = new Blob(["\uFEFF" + csv], { type: "text/csv;charset=utf-8" });
      var url = URL.createObjectURL(blob);
      var a = document.createElement("a");
      a.href = url;
      a.download = "desk-signals-" + new Date().toISOString().slice(0, 10) + ".csv";
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      setTimeout(function () { try { URL.revokeObjectURL(url); } catch (e) {} }, 1000);
      toast("Экспортировано записей: " + items.length, "ok");
    } catch (e) {
      toast("Не удалось экспортировать CSV: " + (e && e.message || e), "err");
    }
  }

  function handleAction(action, target) {
    var vs = state.screens[state.route.name];
    switch (action) {
      case "skip": {
        var view = document.getElementById("view");
        if (view) view.focus();
        break;
      }
      case "refresh":
      case "retry":
        reloadCurrent();
        break;
      case "retry-chart":
        if (vs) { vs.chartError = null; renderView(); mountChart(); }
        break;
      case "filter":
        if (vs) { vs.filter = target.getAttribute("data-filter") || "all"; renderView(); }
        break;
      case "sort":
        if (vs) {
          var key = target.getAttribute("data-sort");
          var cur = vs.sort || { key: "default", dir: "asc" };
          if (cur.key === key) vs.sort = { key: key, dir: cur.dir === "asc" ? "desc" : "asc" };
          else vs.sort = { key: key, dir: (key === "symbol" || key === "state") ? "asc" : "desc" };
          renderView();
        }
        break;
      case "reset-filters":
        if (vs) { vs.filter = "all"; vs.query = ""; vs.sort = { key: "default", dir: "asc" }; renderView(); }
        break;
      case "open-settings":
        try { root.location.hash = "#/settings"; } catch (e) {}
        break;
      case "toggle-signal":
        if (vs && vs.expanded) {
          var id = target.getAttribute("data-id");
          vs.expanded[id] = !vs.expanded[id];
          renderView({ preserveFocus: true });
        }
        break;
      case "journal-period":
        if (vs) { vs.filters.period = target.getAttribute("data-period") || "all"; renderView(); }
        break;
      case "journal-reset":
        if (vs) { vs.filters = LD.views.journal.defaultFilters(); renderView(); }
        break;
      case "export-csv":
        exportCsv();
        break;
      case "save-risk":
        saveRisk();
        break;
      case "save-settings":
        saveSettings();
        break;
      case "reset-settings":
        if (vs && vs.settings) {
          var ok = true;
          try { if (typeof root.confirm === "function") ok = root.confirm("Сбросить изменения к сохранённым настройкам?"); } catch (e) {}
          if (ok) {
            vs.form = LD.views.settings.formFromSettings(vs.settings);
            vs.dirty = false; vs.saveError = null;
            renderView();
          }
        }
        break;
      case "add-symbol": {
        if (!vs || !vs.form) break;
        var sym = target.getAttribute("data-symbol");
        var avail = (vs.settings && Array.isArray(vs.settings.available_symbols)) ? vs.settings.available_symbols : [];
        var found = avail.filter(function (s) { return s && s.symbol === sym; })[0];
        var item = found
          ? { symbol: found.symbol, name: found.name || found.symbol, precision: isNum(found.precision) ? Number(found.precision) : LD.defaultPrecision(found.symbol) }
          : { symbol: sym, name: sym, precision: LD.defaultPrecision(sym) };
        if (!vs.form.watchlist.some(function (w) { return w.symbol === sym; })) vs.form.watchlist.push(item);
        vs.dirty = true;
        renderView({ preserveFocus: true });
        break;
      }
      case "remove-symbol": {
        if (!vs || !vs.form) break;
        var rs = target.getAttribute("data-symbol");
        vs.form.watchlist = vs.form.watchlist.filter(function (w) { return w.symbol !== rs; });
        vs.dirty = true;
        renderView({ preserveFocus: true });
        break;
      }
      case "toggle-tf": {
        if (!vs || !vs.form) break;
        var tf = target.getAttribute("data-tf");
        var idx = vs.form.timeframes.indexOf(tf);
        if (idx === -1) vs.form.timeframes.push(tf); else vs.form.timeframes.splice(idx, 1);
        vs.dirty = true;
        renderView({ preserveFocus: true });
        break;
      }
      case "toggle-channel": {
        if (!vs || !vs.form) break;
        var ch = target.getAttribute("data-channel");
        var ci = vs.form.alert_channels.indexOf(ch);
        if (ci === -1) vs.form.alert_channels.push(ch); else vs.form.alert_channels.splice(ci, 1);
        vs.dirty = true;
        renderView({ preserveFocus: true });
        break;
      }
      case "set-locale": {
        if (!vs || !vs.form) break;
        var loc = target.getAttribute("data-locale") === "en" ? "en" : "ru";
        vs.form.locale = loc;
        vs.dirty = true;
        state.prefs.lang = loc;
        writePref("lang", loc);
        applyLang();
        renderView();
        break;
      }
      case "set-theme": {
        var th = target.getAttribute("data-theme") === "fable" ? "fable" : "oxide";
        state.prefs.theme = th;
        writePref("theme", th);
        if (vs) vs.theme = th;
        applyTheme();
        renderView();
        break;
      }
      case "toggle-lang": {
        state.prefs.lang = LD.lang === "en" ? "ru" : "en";
        writePref("lang", state.prefs.lang);
        if (state.route.name === "settings" && state.screens.settings && state.screens.settings.form) {
          state.screens.settings.form.locale = state.prefs.lang;
          state.screens.settings.dirty = true;
        }
        applyLang();
        updateHeader();
        renderView();
        break;
      }
    }
  }

  function bindEvents() {
    document.addEventListener("click", function (ev) {
      var t = ev.target;
      var node = t && t.closest ? t.closest("[data-action]") : null;
      if (!node) return;
      var action = node.getAttribute("data-action");
      if (!action) return;
      if (node.tagName === "A" && node.getAttribute("href") && action !== "skip") return;
      ev.preventDefault();
      handleAction(action, node);
    });
    document.addEventListener("input", function (ev) {
      var t = ev.target;
      if (!t || !t.matches) return;
      var vs = state.screens[state.route.name];
      if (!vs) return;
      if (t.matches("[data-search]")) {
        vs.query = t.value;
        renderView({ preserveFocus: true });
      } else if (t.matches("[data-add-query]")) {
        vs.addQuery = t.value;
        renderView({ preserveFocus: true });
      } else if (t.matches("[data-calc-field]")) {
        if (!vs.calc) vs.calc = {};
        vs.calc[t.getAttribute("data-calc-field")] = t.value;
        renderView({ preserveFocus: true });
      } else if (t.matches("[data-risk-field]")) {
        if (!vs.form) vs.form = {};
        vs.form[t.getAttribute("data-risk-field")] = t.value;
        vs.saved = false; vs.saveError = null;
        renderView({ preserveFocus: true });
      } else if (t.matches("[data-setting-field]")) {
        var field = t.getAttribute("data-setting-field");
        if (field === "staleMin") {
          var n = Number(t.value);
          if (isFinite(n) && n >= 1) {
            state.prefs.staleMin = Math.min(120, Math.round(n));
            writePref("staleMin", state.prefs.staleMin);
          }
          vs.staleMin = t.value;
          renderView({ preserveFocus: true });
        }
      }
    });
    document.addEventListener("change", function (ev) {
      var t = ev.target;
      if (!t || !t.matches) return;
      var vs = state.screens[state.route.name];
      if (!vs) return;
      if (t.matches("[data-journal-filter]")) {
        vs.filters[t.getAttribute("data-journal-filter")] = t.value;
        renderView({ preserveFocus: true });
      } else if (t.matches("[data-journal-oos]")) {
        vs.filters.oosOnly = !!t.checked;
        renderView();
      } else if (t.matches("[data-calc-field]")) {
        if (!vs.calc) vs.calc = {};
        vs.calc[t.getAttribute("data-calc-field")] = t.value;
        renderView({ preserveFocus: true });
      }
    });
    document.addEventListener("keydown", function (ev) {
      var t = ev.target;
      var tag = t && t.tagName ? t.tagName.toLowerCase() : "";
      var typing = tag === "input" || tag === "textarea" || tag === "select";
      if (ev.key === "/" && !typing) {
        var s = document.querySelector("[data-search]");
        if (s) { ev.preventDefault(); s.focus(); }
      } else if (ev.key === "Escape") {
        if (typing && t.blur) t.blur();
        var opened = document.querySelectorAll("#view details[open]");
        for (var i = 0; i < opened.length; i++) opened[i].removeAttribute("open");
      }
    });
    root.addEventListener("hashchange", onRouteChange);
    root.addEventListener("beforeunload", function (ev) {
      var vs = state.screens.settings;
      if (vs && vs.dirty) {
        ev.preventDefault();
        ev.returnValue = "";
        return "";
      }
    });
  }

  function init() {
    var lang = readPref("lang");
    state.prefs.lang = lang === "en" ? "en" : "ru";
    var theme = readPref("theme");
    state.prefs.theme = theme === "fable" ? "fable" : "oxide";
    var sm = Number(readPref("staleMin"));
    state.prefs.staleMin = isFinite(sm) && sm >= 1 ? Math.min(120, Math.round(sm)) : 5;
    var lastSym = readPref("symbol");
    if (lastSym) state.lastSymbol = lastSym;
    LD.setLang(state.prefs.lang);
    applyTheme();
    applyLang();
    bindEvents();
    onRouteChange();
  }

  LD.app = {
    state: state,
    init: init,
    onRouteChange: onRouteChange,
    reloadCurrent: reloadCurrent,
    renderView: renderView,
    handleAction: handleAction,
    saveRisk: saveRisk,
    saveSettings: saveSettings,
    exportCsv: exportCsv,
    mountChart: mountChart,
    toast: toast
  };

  if (typeof document !== "undefined") {
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
    else init();
  }
})();
