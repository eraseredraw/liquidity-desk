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
    trainerChart: null,
    playTimer: null,
    scrollAnchor: null,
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
          var errMsg = null;
          if (data && data.error) {
            errMsg = typeof data.error === "string" ? data.error : (data.error.message || data.error.code);
          }
          var err = new Error(errMsg || ("HTTP " + res.status));
          err.status = res.status;
          err.code = data && data.error ? (data.error.code || data.code || null) : (data && data.code) || null;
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
      var extras = document.querySelectorAll("[data-nav-extra]");
      for (var ei = 0; ei < extras.length; ei++) {
        var en = extras[ei];
        var eActive = en.getAttribute("data-nav-extra") === route;
        if (eActive) { en.setAttribute("aria-current", "page"); en.classList.add("on"); }
        else { en.removeAttribute("aria-current"); en.classList.remove("on"); }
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
  var FOCUS_ATTRS = ["data-search", "data-journal-filter", "data-calc-field", "data-risk-field", "data-setting-field", "data-add-query", "data-trainer-order", "data-trainer-setup"];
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
    if (name === "trainer" && vs.session && !vs.chartError) mountTrainerChart();
    if (name === "check") maybeScrollForward();
    updateHeader();
  }

  function maybeScrollForward() {
    if (state.scrollAnchor !== "forward" || state.route.name !== "check") return;
    state.scrollAnchor = null;
    try {
      var el = document.getElementById("forward");
      if (el && typeof el.scrollIntoView === "function") el.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (e) {}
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
      honesty: prev.honesty || null, risk: prev.risk || null, forward: prev.forward || null,
      filter: prev.filter || "all", query: prev.query || "",
      sort: prev.sort || { key: "default", dir: "asc" },
      error: null, nowMs: Date.now()
    };
    renderView();
    return Promise.allSettled([
      api("/now"), api("/health"),
      api("/signals?status=closed_tp,closed_sl,closed_timeout,closed_invalidated&limit=5"),
      apiValidation(), api("/risk"), api("/forward")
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
      if (res[5] && res[5].status === "fulfilled") vs.forward = res[5].value;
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
      api("/accuracy?symbol=" + encodeURIComponent(symbol) + "&source=backtest"),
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

  var JOURNAL_PAGE = 200;
  function mergeSignals(existing, incoming) {
    var out = Array.isArray(existing) ? existing.slice() : [];
    var seen = {};
    out.forEach(function (x) { if (x && x.id) seen[x.id] = 1; });
    (Array.isArray(incoming) ? incoming : []).forEach(function (x) {
      if (!x) return;
      if (x.id && seen[x.id]) return;
      if (x.id) seen[x.id] = 1;
      out.push(x);
    });
    return out;
  }

  function loadJournal() {
    var seq = ++state.seq;
    var prev = state.screens.journal || {};
    var vs = state.screens.journal = {
      loading: true,
      items: prev.items || [], total: prev.total != null ? prev.total : null,
      filters: prev.filters || LD.views.journal.defaultFilters(),
      expanded: prev.expanded || {},
      training: prev.training || null,
      diary: prev.diary || null,
      diaryDraft: prev.diaryDraft || {},
      diarySaving: null, diaryError: null,
      loadingMore: false, errorMore: null,
      error: null, nowMs: Date.now()
    };
    renderView();
    return Promise.allSettled([
      api("/signals?limit=" + JOURNAL_PAGE + "&offset=0"), api("/health"),
      api("/diary?period=30d&limit=200"), api("/diary/weekly?weeks=8")
    ]).then(function (res) {
      if (seq !== state.seq || state.route.name !== "journal") return;
      vs.loading = false; vs.nowMs = Date.now();
      if (res[1] && res[1].status === "fulfilled") state.lastHealth = res[1].value;
      if (res[0].status === "fulfilled") {
        var v = res[0].value || {};
        vs.items = Array.isArray(v.items) ? v.items : [];
        vs.total = isNum(v.total) ? Number(v.total) : vs.items.length;
        vs.training = v.training || null;
        vs.errorMore = null;
      } else vs.error = normalizeErr(res[0].reason);
      vs.diary = mergeDiary(res[2], res[3]);
      renderView();
    });
  }

  function mergeDiary(diaryRes, weeklyRes) {
    var out = { entries: [], summary: null, weekly: null, loading: false, error: null };
    if (diaryRes && diaryRes.status === "fulfilled") {
      var dv = diaryRes.value || {};
      out.entries = Array.isArray(dv.entries) ? dv.entries : [];
      out.summary = dv.summary || null;
    } else if (diaryRes) {
      out.error = normalizeErr(diaryRes.reason);
    }
    if (weeklyRes && weeklyRes.status === "fulfilled") {
      out.weekly = weeklyRes.value || null;
    } else if (weeklyRes && !out.error) {
      out.error = normalizeErr(weeklyRes.reason);
    }
    return out;
  }

  function loadDiary() {
    var vs = state.screens.journal;
    if (!vs) return Promise.resolve();
    return Promise.allSettled([
      api("/diary?period=30d&limit=200"), api("/diary/weekly?weeks=8")
    ]).then(function (res) {
      var cur = state.screens.journal;
      if (!cur || state.route.name !== "journal") return;
      cur.diary = mergeDiary(res[0], res[1]);
      renderView();
    });
  }

  function diaryDraftFor(vs, sid) {
    if (!vs.diaryDraft || typeof vs.diaryDraft !== "object") vs.diaryDraft = {};
    if (!vs.diaryDraft[sid] || typeof vs.diaryDraft[sid] !== "object") vs.diaryDraft[sid] = {};
    return vs.diaryDraft[sid];
  }

  function diaryEntryFor(vs, sid) {
    var list = vs && vs.diary && Array.isArray(vs.diary.entries) ? vs.diary.entries : [];
    for (var i = 0; i < list.length; i++) {
      if (list[i] && list[i].signal_id === sid) return list[i];
    }
    return null;
  }

  function parseDiaryOutcome(raw) {
    if (raw === null || raw === undefined) return { ok: true, value: null };
    var text = String(raw).trim().replace(",", ".");
    if (!text) return { ok: true, value: null };
    var n = Number(text);
    if (!isFinite(n)) return { ok: false, error: "Результат в R должен быть числом" };
    return { ok: true, value: n };
  }

  function saveDiaryEntry(sid, action, opts) {
    opts = opts || {};
    var vs = state.screens.journal;
    if (!vs || !sid || !action) return Promise.resolve();
    var draft = (vs.diaryDraft && vs.diaryDraft[sid]) || {};
    var prevEntry = diaryEntryFor(vs, sid);
    var note = draft.note !== undefined ? draft.note : (prevEntry && prevEntry.note != null ? prevEntry.note : "");
    var rawR = draft.outcome_r !== undefined ? draft.outcome_r : (prevEntry && prevEntry.outcome_r != null ? String(prevEntry.outcome_r) : "");
    var parsedR = parseDiaryOutcome(rawR);
    if (!parsedR.ok) {
      vs.diaryError = { sid: sid, message: parsedR.error };
      renderView({ preserveFocus: true });
      return Promise.resolve();
    }
    var body = {
      signal_id: sid, action: action,
      note: note === "" || note == null ? null : String(note),
      outcome_r: action === "skipped" ? null : parsedR.value
    };
    vs.diarySaving = sid;
    vs.diaryError = null;
    renderView({ preserveFocus: true });
    return api("/diary/entry", { method: "POST", body: body }).then(function (resp) {
      var cur = state.screens.journal;
      if (!cur) return;
      cur.diarySaving = null;
      var entry = resp && resp.entry ? resp.entry : null;
      if (entry) {
        if (cur.diaryDraft && cur.diaryDraft[sid]) delete cur.diaryDraft[sid];
        var list = cur.diary && Array.isArray(cur.diary.entries) ? cur.diary.entries.slice() : [];
        var replaced = false;
        for (var i = 0; i < list.length; i++) {
          if (list[i] && list[i].signal_id === sid) {
            list[i] = Object.assign({ signal: list[i].signal || null }, entry);
            replaced = true;
            break;
          }
        }
        if (!replaced) list.unshift(entry);
        cur.diary = Object.assign({}, cur.diary || {}, { entries: list, error: null });
      }
      if (opts.toastText) toast(opts.toastText, "ok");
      else if (action === "took") toast("Отмечено: взял", "ok");
      else if (action === "skipped") toast("Отмечено: пропустил", "ok");
      else toast("Отмечено: против системы", "ok");
      renderView({ preserveFocus: true });
      return loadDiary();
    }, function (e) {
      var cur = state.screens.journal;
      if (!cur) return;
      cur.diarySaving = null;
      cur.diaryError = { sid: sid, message: (e && e.message) || "ошибка сети" };
      renderView({ preserveFocus: true });
    });
  }

  function resetDiaryEntry(sid) {
    var vs = state.screens.journal;
    if (!vs || !sid) return Promise.resolve();
    vs.diarySaving = sid;
    vs.diaryError = null;
    renderView({ preserveFocus: true });
    return api("/diary/entry/" + encodeURIComponent(sid), { method: "DELETE" }).then(function () {
      var cur = state.screens.journal;
      if (!cur) return;
      cur.diarySaving = null;
      if (cur.diaryDraft && cur.diaryDraft[sid]) delete cur.diaryDraft[sid];
      var list = cur.diary && Array.isArray(cur.diary.entries)
        ? cur.diary.entries.filter(function (e) { return !(e && e.signal_id === sid); })
        : [];
      cur.diary = Object.assign({}, cur.diary || {}, { entries: list });
      toast("Отметка снята", "ok");
      renderView({ preserveFocus: true });
      return loadDiary();
    }, function (e) {
      var cur = state.screens.journal;
      if (!cur) return;
      cur.diarySaving = null;
      cur.diaryError = { sid: sid, message: (e && e.message) || "ошибка сети" };
      renderView({ preserveFocus: true });
    });
  }

  function loadJournalMore() {
    var vs = state.screens.journal;
    if (!vs || vs.loadingMore || vs.loading) return Promise.resolve();
    if (!(isNum(vs.total) && Number(vs.total) > (vs.items || []).length)) return Promise.resolve();
    var seq = state.seq;
    vs.loadingMore = true; vs.errorMore = null;
    renderView();
    return api("/signals?limit=" + JOURNAL_PAGE + "&offset=" + vs.items.length).then(function (v) {
      var cur = state.screens.journal;
      if (!cur || seq !== state.seq || state.route.name !== "journal") return;
      cur.loadingMore = false;
      var page = v && Array.isArray(v.items) ? v.items : [];
      cur.items = mergeSignals(cur.items, page);
      if (v && isNum(v.total)) cur.total = Number(v.total);
      if (v && v.training) cur.training = v.training;
      if (!page.length) cur.total = cur.items.length;
      renderView();
    }, function (e) {
      var cur = state.screens.journal;
      if (!cur || seq !== state.seq) return;
      cur.loadingMore = false;
      cur.errorMore = normalizeErr(e);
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
      forward: prev.forward || null,
      errorAccuracy: null, errorRulebook: null, errorHonesty: null, errorForward: null, nowMs: Date.now()
    };
    renderView();
    return Promise.allSettled([api("/accuracy?source=backtest"), api("/rulebook"), apiValidation(), api("/health"), api("/forward")]).then(function (res) {
      if (seq !== state.seq || state.route.name !== "check") return;
      vs.loading = false; vs.nowMs = Date.now();
      if (res[3] && res[3].status === "fulfilled") state.lastHealth = res[3].value;
      if (res[0].status === "fulfilled") vs.accuracy = res[0].value; else vs.errorAccuracy = normalizeErr(res[0].reason);
      if (res[1].status === "fulfilled") vs.rulebook = res[1].value; else vs.errorRulebook = normalizeErr(res[1].reason);
      if (res[2].status === "fulfilled") vs.honesty = res[2].value; else vs.errorHonesty = normalizeErr(res[2].reason);
      if (res[4] && res[4].status === "fulfilled") vs.forward = res[4].value; else vs.errorForward = normalizeErr(res[4] && res[4].reason);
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


  /* ---------- Гипотезы (#/hypotheses) ---------- */
  function parseAppRoute(hash) {
    var h = String(hash || "").replace(/^#/, "");
    var m = /^\/+hypotheses(?:\/([^/?#]+))?\/?$/.exec(h);
    if (m) {
      var id = "";
      if (m[1]) {
        try { id = decodeURIComponent(m[1]); } catch (e) { id = m[1]; }
      }
      return { name: "hypotheses", params: { id: id } };
    }
    if (/^\/+scenarios\/?$/.test(h)) {
      return { name: "scenarios", params: {} };
    }
    return LD.parseRoute(hash);
  }

  function loadHypotheses(initialId) {
    var seq = ++state.seq;
    var prev = state.screens.hypotheses || {};
    var wantId = initialId != null ? String(initialId) : String(prev.selectedId || "");
    var vs = state.screens.hypotheses = {
      loading: true,
      hypotheses: Array.isArray(prev.hypotheses) ? prev.hypotheses : [],
      counts: prev.counts || {},
      multiple_testing: prev.multiple_testing || null,
      updated_at_utc: prev.updated_at_utc || null,
      note: prev.note || null,
      error: null,
      filters: prev.filters || LD.views.hypotheses.defaultFilters(),
      sort: prev.sort || { key: "default", dir: "asc" },
      selectedId: wantId,
      detail: wantId && prev.selectedId === wantId ? (prev.detail || null) : null,
      detailLoading: false, detailError: null, detailReq: 0,
      promotingId: null, promoteError: null, promoteOk: null
    };
    renderView();
    return api("/hypotheses").then(function (resp) {
      if (seq !== state.seq || state.route.name !== "hypotheses") return;
      resp = resp && typeof resp === "object" ? resp : {};
      vs.loading = false;
      vs.error = null;
      vs.hypotheses = Array.isArray(resp.hypotheses) ? resp.hypotheses : [];
      vs.counts = resp.counts && typeof resp.counts === "object" ? resp.counts : {};
      vs.multiple_testing = resp.multiple_testing && typeof resp.multiple_testing === "object" ? resp.multiple_testing : null;
      vs.updated_at_utc = resp.updated_at_utc || null;
      vs.note = resp.note || null;
      renderView();
      if (vs.selectedId) loadHypothesisDetail(vs.selectedId);
    }, function (e) {
      if (seq !== state.seq || state.route.name !== "hypotheses") return;
      vs.loading = false;
      vs.error = normalizeErr(e);
      renderView();
    });
  }

  function loadHypothesisDetail(id) {
    var vs = state.screens.hypotheses;
    if (!vs || !id) return Promise.resolve();
    vs.selectedId = String(id);
    vs.detailLoading = true;
    vs.detailError = null;
    vs.promoteError = null;
    vs.promoteOk = null;
    var req = (vs.detailReq = (vs.detailReq || 0) + 1);
    renderView();
    return api("/hypotheses/" + encodeURIComponent(id)).then(function (resp) {
      if (state.route.name !== "hypotheses" || state.screens.hypotheses !== vs || vs.detailReq !== req) return;
      vs.detailLoading = false;
      vs.detail = resp && typeof resp === "object" ? resp : null;
      vs.detailError = null;
      renderView();
    }, function (e) {
      if (state.route.name !== "hypotheses" || state.screens.hypotheses !== vs || vs.detailReq !== req) return;
      vs.detailLoading = false;
      vs.detailError = normalizeErr(e);
      renderView();
    });
  }

  function promoteHypothesis(id) {
    var vs = state.screens.hypotheses;
    if (!vs || !id || vs.promotingId) return Promise.resolve();
    id = String(id);
    vs.promotingId = id;
    vs.promoteError = null;
    vs.promoteOk = null;
    renderView();
    return api("/hypotheses/" + encodeURIComponent(id) + "/promote", { method: "POST" }).then(function (resp) {
      if (state.route.name !== "hypotheses" || state.screens.hypotheses !== vs) return;
      vs.promotingId = null;
      vs.promoteOk = { id: id, forward: resp && resp.forward ? resp.forward : null };
      if (Array.isArray(vs.hypotheses)) {
        for (var i = 0; i < vs.hypotheses.length; i++) {
          var h = vs.hypotheses[i];
          if (h && h.id === id) { h.promoted_to_forward = true; h.status = "promoted"; }
        }
      }
      if (vs.detail && vs.detail.id === id) {
        vs.detail.promoted_to_forward = true;
        vs.detail.status = "promoted";
        var fwd = resp && resp.forward && typeof resp.forward === "object" ? resp.forward : {};
        vs.detail.forward_paper = Object.assign({ promoted: true, n_open: 0, n_closed: 0, avg_r_net: null }, fwd, { promoted: true });
      }
      toast("Гипотеза продвинута в форвард (paper)", "ok");
      renderView();
    }, function (e) {
      if (state.route.name !== "hypotheses" || state.screens.hypotheses !== vs) return;
      vs.promotingId = null;
      var err = normalizeErr(e);
      err.id = id;
      vs.promoteError = err;
      renderView();
    });
  }

  /* ---------- Анализ рынка / сценарии (#/scenarios) ---------- */
  function loadScenarios() {
    var seq = ++state.seq;
    var prev = state.screens.scenarios || {};
    var vs = state.screens.scenarios = {
      loading: true,
      data: prev.data || null,
      error: null,
      scanning: false,
      scanError: null,
      nowMs: Date.now()
    };
    renderView();
    return api("/scenarios", { timeout: 30000 }).then(function (resp) {
      if (seq !== state.seq || state.route.name !== "scenarios") return;
      vs.loading = false;
      vs.error = null;
      vs.data = resp && typeof resp === "object" ? resp : null;
      vs.nowMs = Date.now();
      renderView();
    }, function (e) {
      if (seq !== state.seq || state.route.name !== "scenarios") return;
      vs.loading = false;
      vs.error = normalizeErr(e);
      renderView();
    });
  }

  function scanScenarios() {
    var vs = state.screens.scenarios;
    if (!vs || vs.scanning) return Promise.resolve();
    vs.scanning = true;
    vs.scanError = null;
    renderView();
    return api("/scenarios/scan", { method: "POST", body: {}, timeout: 60000 }).then(function (resp) {
      if (state.route.name !== "scenarios" || state.screens.scenarios !== vs) return;
      vs.scanning = false;
      vs.scanError = null;
      vs.error = null;
      vs.data = resp && typeof resp === "object" ? resp : vs.data;
      vs.nowMs = Date.now();
      toast("Анализ пересчитан", "ok");
      renderView();
    }, function (e) {
      if (state.route.name !== "scenarios" || state.screens.scenarios !== vs) return;
      vs.scanning = false;
      vs.scanError = normalizeErr(e);
      renderView();
    });
  }

  /* ---------- Тренажёр (#/trainer) ---------- */
  function stopPlayTimer() {
    if (state.playTimer) {
      try { clearInterval(state.playTimer); } catch (e) {}
      state.playTimer = null;
    }
  }
  function destroyTrainerChart() {
    if (state.trainerChart) {
      try { state.trainerChart.destroy(); } catch (e) {}
      state.trainerChart = null;
    }
  }

  function applySessionPayload(vs, payload) {
    var s = payload && payload.session ? payload.session : payload;
    vs.session = s && typeof s === "object" ? s : null;
    vs.bars = payload && Array.isArray(payload.bars) ? payload.bars : [];
    vs.cursor = payload && payload.cursor != null ? payload.cursor : (vs.session && vs.session.data ? vs.session.data.cursor : null);
    vs.cursor_bar_utc = payload && payload.cursor_bar_utc ? payload.cursor_bar_utc : (vs.session && vs.session.data ? vs.session.data.cursor_bar_utc : null);
    vs.can_step = payload && payload.can_step != null ? !!payload.can_step : !!(vs.session && vs.session.status === "active");
    vs.finished = !!(vs.session && vs.session.status === "finished") || !!(payload && payload.finished);
    vs.levels = payload && payload.levels ? payload.levels : null;
    vs.zones = payload && payload.zones ? payload.zones : null;
    vs.warnings = payload && Array.isArray(payload.warnings) ? payload.warnings : [];
    vs.revealModal = false;
    vs.orderError = null;
    vs.actionError = null;
    vs.chartError = null;
    vs.finishedSummary = null;
    vs.revealedBanner = null;
    if (vs.session && (vs.session.revealed || (vs.session.stats && vs.session.stats.peeked))) {
      vs.revealedBanner = "Будущее раскрыто — сессия помечена «с подсмотром» и не входит в чистую статистику";
    }
    vs.order = LD.views.trainer.defaultOrder(vs.session, vs.setup);
  }

  function applyTradesResponse(vs, resp) {
    if (!resp || !vs.session) return;
    var sess = Object.assign({}, vs.session);
    var trades = Array.isArray(sess.trades) ? sess.trades.slice() : [];
    function upsert(list) {
      (list || []).forEach(function (t) {
        if (!t || !t.id) return;
        var idx = -1;
        for (var i = 0; i < trades.length; i++) if (trades[i] && trades[i].id === t.id) { idx = i; break; }
        if (idx === -1) trades.push(t); else trades[idx] = Object.assign({}, trades[idx], t);
      });
    }
    if (resp.trade) upsert([resp.trade]);
    if (Array.isArray(resp.positions)) upsert(resp.positions);
    if (Array.isArray(resp.trades)) upsert(resp.trades);
    if (Array.isArray(resp.closed)) upsert(resp.closed);
    sess.trades = trades;
    if (resp.stats) sess.stats = resp.stats;
    vs.session = sess;
    if (Array.isArray(resp.warnings)) vs.warnings = resp.warnings;
  }

  function setElHtml(id, html) {
    try {
      var el = document.getElementById(id);
      if (el) el.innerHTML = html;
    } catch (e) {}
  }

  function renderTrainerParts(opts) {
    opts = opts || {};
    var vs = state.screens.trainer;
    if (!vs) return;
    if (state.route.name !== "trainer" || !vs.session) { renderView(); return; }
    var T = LD.views.trainer;
    var f = opts.preserveFocus ? captureFocus() : null;
    setElHtml("trainerChip", T.renderChip(vs));
    setElHtml("trainerBanner", T.renderBanner(vs));
    setElHtml("trainerVerdict", T.renderVerdict(vs));
    setElHtml("trainerControls", T.renderControls(vs));
    setElHtml("trainerTradePanel", T.renderTradePanel(vs));
    setElHtml("trainerStatsPanel", T.renderStatsPanel(vs));
    setElHtml("trainerJournalPanel", T.renderJournalPanel(vs));
    setElHtml("trainerBarsData", "<summary>Данные таблицей</summary>" + T.renderBarsTable(vs));
    setElHtml("trainerAggregate", T.renderAggregate(vs));
    if (f) restoreFocus(f);
    updateHeader();
  }

  function mountTrainerChart() {
    var vs = state.screens.trainer;
    if (state.route.name !== "trainer" || !vs || !vs.session || !vs.bars || !vs.bars.length) return;
    if (vs.chartError) return;
    var container = document.getElementById("trainerChart");
    if (!container) return;
    destroyTrainerChart();
    var model = LD.views.trainer.chartModel(vs);
    var res = LD.chart.mountTrainer(container, model);
    if (!res || !res.ok) {
      vs.chartError = (res && res.error) || "ошибка отрисовки графика";
      renderView();
    } else {
      state.trainerChart = res;
    }
  }

  function syncTrainerChart(remount) {
    var vs = state.screens.trainer;
    if (!vs || !vs.session) return;
    if (remount || !state.trainerChart || !state.trainerChart.ok || !document.getElementById("trainerChart")) {
      mountTrainerChart();
      return;
    }
    var model = LD.views.trainer.chartModel(vs);
    state.trainerChart.setLines(model.lines);
    state.trainerChart.setMarkers(model.markers);
  }

  function refreshTrainerAggregate() {
    var vs = state.screens.trainer;
    if (!vs) return Promise.resolve();
    var period = vs.statsPeriod || "30d";
    return Promise.allSettled([
      api("/replay/stats?period=" + encodeURIComponent(period)),
      api("/replay/journal?limit=50")
    ]).then(function (res) {
      var cur = state.screens.trainer;
      if (!cur || state.route.name !== "trainer") return;
      var agg = Object.assign({}, cur.aggregate || {});
      if (res[0].status === "fulfilled") { agg.stats = res[0].value; cur.aggError = null; } else cur.aggError = normalizeErr(res[0].reason);
      if (res[1].status === "fulfilled") agg.journal = res[1].value;
      cur.aggregate = agg;
      if (cur.session) renderTrainerParts(); else renderView();
    });
  }

  function loadTrainer() {
    var seq = ++state.seq;
    var prev = state.screens.trainer || {};
    var firstLoad = !prev.options;
    var vs = state.screens.trainer = {
      loading: firstLoad,
      options: prev.options || null, sessions: prev.sessions || null,
      session: prev.session || null, cursor: prev.cursor != null ? prev.cursor : null,
      cursor_bar_utc: prev.cursor_bar_utc || null, can_step: prev.can_step != null ? prev.can_step : false,
      finished: !!prev.finished, bars: prev.bars || [], levels: prev.levels || null, zones: prev.zones || null,
      warnings: prev.warnings || [], chartError: null, stepping: false, orderBusy: false, actionBusy: false,
      finishing: false, setupBusy: false,
      order: prev.order || null, orderError: null, actionError: null, setupError: null,
      playing: false, speed: prev.speed || 1, revealModal: false, revealedBanner: null, finishedSummary: null,
      setup: prev.setup || null, aggregate: prev.aggregate || {}, statsPeriod: prev.statsPeriod || "30d",
      aggError: null, selectedTradeId: null,
      error: null, errorOptions: null, errorSessions: null
    };
    stopPlayTimer();
    destroyTrainerChart();
    renderView();
    return Promise.allSettled([
      api("/replay/options"),
      api("/replay/sessions"),
      api("/replay/stats?period=" + encodeURIComponent(vs.statsPeriod || "30d")),
      api("/replay/journal?limit=50"),
      api("/health")
    ]).then(function (res) {
      if (seq !== state.seq || state.route.name !== "trainer") return;
      vs.loading = false;
      if (res[0].status === "fulfilled") { vs.options = res[0].value || {}; vs.errorOptions = null; }
      else { vs.errorOptions = normalizeErr(res[0].reason); vs.error = vs.errorOptions; }
      if (res[1].status === "fulfilled") vs.sessions = res[1].value || { items: [], total: 0, active_session_id: null };
      else vs.errorSessions = normalizeErr(res[1].reason);
      var agg = Object.assign({}, vs.aggregate || {});
      if (res[2].status === "fulfilled") { agg.stats = res[2].value; vs.aggError = null; } else vs.aggError = normalizeErr(res[2].reason);
      if (res[3].status === "fulfilled") agg.journal = res[3].value;
      vs.aggregate = agg;
      if (res[4] && res[4].status === "fulfilled") state.lastHealth = res[4].value;
      if (vs.options && !vs.errorOptions) {
        if (!vs.setup) vs.setup = LD.views.trainer.defaultSetup(vs.options);
        if (!vs.order) vs.order = LD.views.trainer.defaultOrder(vs.session, vs.setup);
        var activeId = (vs.sessions && vs.sessions.active_session_id) || null;
        if (activeId && (!vs.session || vs.session.id !== activeId)) {
          return openTrainerSession(activeId, seq);
        }
      }
      renderView();
    });
  }

  function openTrainerSession(id, seq) {
    var vs = state.screens.trainer;
    if (!vs) return Promise.resolve();
    var mySeq = seq != null ? seq : ++state.seq;
    stopPlayTimer();
    if (vs) vs.playing = false;
    return api("/replay/sessions/" + encodeURIComponent(id) + "?bars=1").then(function (payload) {
      if (mySeq !== state.seq || state.route.name !== "trainer") return;
      var cur = state.screens.trainer;
      if (!cur) return;
      destroyTrainerChart();
      applySessionPayload(cur, payload);
      cur.finished = !!(cur.session && cur.session.status === "finished") || !!(payload && payload.finished);
      cur.can_step = payload && payload.can_step != null ? !!payload.can_step : !!(cur.session && cur.session.status === "active");
      renderView();
    }, function (e) {
      if (mySeq !== state.seq || state.route.name !== "trainer") return;
      var cur = state.screens.trainer;
      if (!cur) return;
      cur.actionError = "Не удалось открыть сессию: " + ((e && e.message) || "ошибка сети");
      renderView();
    });
  }

  function stepOnce() {
    var vs = state.screens.trainer;
    if (!vs || !vs.session || vs.stepping) return Promise.resolve();
    var s = vs.session;
    if (s.status === "finished" || vs.finished || !vs.can_step) return Promise.resolve();
    vs.stepping = true;
    var sid = s.id;
    renderTrainerParts();
    return api("/replay/sessions/" + encodeURIComponent(sid) + "/step", { method: "POST", body: { count: 1, expected_cursor: vs.cursor } }).then(function (resp) {
      var cur = state.screens.trainer;
      if (!cur || state.route.name !== "trainer" || !cur.session || cur.session.id !== sid) return;
      cur.stepping = false;
      var beforeBars = (cur.bars || []).length;
      var next = LD.views.trainer.applyStepPayload(cur, resp);
      Object.keys(next).forEach(function (k) { cur[k] = next[k]; });
      if (cur.finished || (cur.session && cur.session.status === "finished")) {
        stopPlayTimer();
        cur.playing = false;
      }
      renderTrainerParts();
      if (state.trainerChart && state.trainerChart.ok && (cur.bars || []).length > beforeBars) {
        for (var i = beforeBars; i < cur.bars.length; i++) state.trainerChart.updateBar(cur.bars[i]);
        var model = LD.views.trainer.chartModel(cur);
        state.trainerChart.setLines(model.lines);
        state.trainerChart.setMarkers(model.markers);
      } else {
        syncTrainerChart(true);
      }
    }, function (e) {
      var cur = state.screens.trainer;
      if (!cur) return;
      cur.stepping = false;
      if (e && e.status === 409) {
        cur.actionError = "Курсор сессии изменился (другая вкладка?) — перечитываю сессию.";
        renderTrainerParts();
        openTrainerSession(sid);
      } else {
        cur.actionError = "Не удалось сделать шаг: " + ((e && e.message) || "ошибка сети");
        renderTrainerParts();
      }
    });
  }

  function startPlayTimer() {
    var vs = state.screens.trainer;
    if (!vs || !vs.session) return;
    stopPlayTimer();
    var ms = LD.views.trainer.playIntervalMs(vs.session.tf, vs.speed);
    state.playTimer = setInterval(function () {
      var cur = state.screens.trainer;
      if (!cur || state.route.name !== "trainer" || !cur.session || cur.stepping) return;
      if (cur.finished || cur.session.status === "finished" || !cur.can_step) {
        stopPlayTimer();
        cur.playing = false;
        renderTrainerParts();
        return;
      }
      stepOnce();
    }, ms);
  }

  function trainerStart() {
    var vs = state.screens.trainer;
    if (!vs || vs.setupBusy) return Promise.resolve();
    var setup = vs.setup || LD.views.trainer.defaultSetup(vs.options);
    var o = vs.options || {};
    var d = o.defaults || {};
    var warmup = isNum(setup.warmupBars) ? Math.round(Number(setup.warmupBars)) : (isNum(d.warmup_bars) ? d.warmup_bars : 200);
    var minWarmup = isNum(d.min_warmup_bars) ? Number(d.min_warmup_bars) : 50;
    if (warmup < minWarmup) { vs.setupError = "Warmup должен быть не меньше " + minWarmup + " баров"; renderView({ preserveFocus: true }); return Promise.resolve(); }
    if (!isNum(setup.riskPct) || Number(setup.riskPct) <= 0) { vs.setupError = "Риск на сделку должен быть больше 0"; renderView({ preserveFocus: true }); return Promise.resolve(); }
    var body = {
      symbol: setup.symbol,
      tf: setup.tf,
      start_at_utc: (!setup.randomStart && setup.startAt) ? (setup.startAt + "T00:00:00Z") : null,
      random_start: !!setup.randomStart,
      warmup_bars: warmup,
      start_equity: isNum(d.start_equity) ? Number(d.start_equity) : 1000,
      risk_pct: Number(setup.riskPct),
      bot_rule_id: setup.botRuleId ? setup.botRuleId : null,
      seed: null
    };
    vs.setupBusy = true; vs.setupError = null; vs.error = null;
    renderView({ preserveFocus: true });
    return api("/replay/sessions", { method: "POST", body: body }).then(function (resp) {
      var cur = state.screens.trainer;
      if (!cur || state.route.name !== "trainer") return;
      cur.setupBusy = false;
      destroyTrainerChart();
      applySessionPayload(cur, resp);
      cur.finished = !!(cur.session && cur.session.status === "finished") || !!(resp && resp.finished);
      cur.can_step = resp && resp.can_step != null ? !!resp.can_step : !!(cur.session && cur.session.status === "active");
      if (cur.session && cur.session.id && cur.sessions && Array.isArray(cur.sessions.items)) {
        cur.sessions = Object.assign({}, cur.sessions, {
          active_session_id: cur.session.id,
          items: [{ id: cur.session.id, symbol: cur.session.symbol, tf: cur.session.tf, cursor: cur.cursor, bars_total: cur.session.data ? cur.session.data.bars_total : null, status: cur.session.status, stats: cur.session.stats, revealed: !!cur.session.revealed, preliminary: !!(cur.session.stats && cur.session.stats.preliminary), created_at_utc: cur.session.created_at_utc, updated_at_utc: cur.session.updated_at_utc }].concat(cur.sessions.items.filter(function (x) { return x && x.id !== cur.session.id; }))
        });
      }
      renderView();
      toast("Сессия создана", "ok");
    }, function (e) {
      var cur = state.screens.trainer;
      if (!cur) return;
      cur.setupBusy = false;
      cur.setupError = (e && e.message) || "ошибка сети";
      renderView({ preserveFocus: true });
    });
  }

  function trainerSubmitOrder() {
    var vs = state.screens.trainer;
    if (!vs || !vs.session || vs.orderBusy) return Promise.resolve();
    var s = vs.session;
    if (s.status === "finished" || vs.finished) { vs.orderError = "Сессия завершена — откройте новую"; renderTrainerParts(); return Promise.resolve(); }
    if (s.revealed || (s.stats && s.stats.peeked)) { vs.orderError = "Сессия с подсмотром — торговля недоступна"; renderTrainerParts(); return Promise.resolve(); }
    var order = vs.order || LD.views.trainer.defaultOrder(s, vs.setup);
    var calc = LD.views.trainer.orderCalc(order, s, vs.options);
    if (!calc.ok) {
      var keys = Object.keys(calc.errors);
      vs.orderError = calc.errors[keys[0]];
      renderTrainerParts();
      return Promise.resolve();
    }
    var body = {
      side: order.side === "short" ? "short" : "long",
      type: order.type || "market",
      stop: Number(order.stop),
      target: Number(order.target),
      size_r: Number(order.size_r),
      expires_bars: isNum(order.expires_bars) ? Math.round(Number(order.expires_bars)) : 8,
      note: ""
    };
    if (body.type !== "market") body.entry = Number(order.entry);
    vs.orderBusy = true; vs.orderError = null; vs.actionError = null;
    renderTrainerParts();
    var sid = s.id;
    return api("/replay/sessions/" + encodeURIComponent(sid) + "/orders", { method: "POST", body: body }).then(function (resp) {
      var cur = state.screens.trainer;
      if (!cur || !cur.session || cur.session.id !== sid) return;
      cur.orderBusy = false;
      applyTradesResponse(cur, resp);
      cur.order = LD.views.trainer.defaultOrder(cur.session, cur.setup);
      cur.order = Object.assign({}, cur.order, { side: order.side, type: order.type });
      toast("Заявка создана", "ok");
      renderTrainerParts();
      syncTrainerChart(false);
    }, function (e) {
      var cur = state.screens.trainer;
      if (!cur) return;
      cur.orderBusy = false;
      cur.orderError = (e && e.message) || "ошибка сети";
      renderTrainerParts();
    });
  }

  function modifyTrade(id, action) {
    var vs = state.screens.trainer;
    if (!vs || !vs.session || vs.actionBusy) return Promise.resolve();
    vs.actionBusy = true; vs.actionError = null; vs.orderError = null;
    renderTrainerParts();
    var sid = vs.session.id;
    return api("/replay/sessions/" + encodeURIComponent(sid) + "/trades/" + encodeURIComponent(id) + "/modify", { method: "POST", body: { action: action } }).then(function (resp) {
      var cur = state.screens.trainer;
      if (!cur || !cur.session || cur.session.id !== sid) return;
      cur.actionBusy = false;
      applyTradesResponse(cur, resp);
      renderTrainerParts();
      syncTrainerChart(false);
    }, function (e) {
      var cur = state.screens.trainer;
      if (!cur) return;
      cur.actionBusy = false;
      cur.actionError = (e && e.message) || "ошибка сети";
      renderTrainerParts();
    });
  }

  function finishTrainer() {
    var vs = state.screens.trainer;
    if (!vs || !vs.session || vs.finishing) return Promise.resolve();
    stopPlayTimer();
    vs.playing = false; vs.finishing = true; vs.actionError = null;
    renderTrainerParts();
    var sid = vs.session.id;
    return api("/replay/sessions/" + encodeURIComponent(sid) + "/finish", { method: "POST", body: {} }).then(function (resp) {
      var cur = state.screens.trainer;
      if (!cur || !cur.session || cur.session.id !== sid) return;
      cur.finishing = false; cur.finished = true; cur.can_step = false;
      cur.session = Object.assign({}, cur.session, { status: "finished" });
      if (resp && resp.stats) cur.session.stats = resp.stats;
      cur.finishedSummary = resp && resp.summary_text ? String(resp.summary_text) : null;
      if (resp && (resp.trades || resp.positions)) applyTradesResponse(cur, { trades: resp.trades, positions: resp.positions, stats: resp.stats });
      renderTrainerParts();
      syncTrainerChart(false);
      refreshTrainerAggregate();
    }, function (e) {
      var cur = state.screens.trainer;
      if (!cur) return;
      cur.finishing = false;
      cur.actionError = "Не удалось завершить сессию: " + ((e && e.message) || "ошибка сети");
      renderTrainerParts();
    });
  }

  function revealTrainer() {
    var vs = state.screens.trainer;
    if (!vs || !vs.session) return Promise.resolve();
    stopPlayTimer(); vs.playing = false;
    var sid = vs.session.id;
    vs.revealModal = false;
    return api("/replay/sessions/" + encodeURIComponent(sid) + "/reveal", { method: "POST", body: { bars: "all", confirm: true } }).then(function (resp) {
      var cur = state.screens.trainer;
      if (!cur || !cur.session || cur.session.id !== sid) return;
      var sess = Object.assign({}, cur.session, { revealed: true, status: "finished", revealed_at_utc: (resp && resp.revealed_at_utc) || cur.session.revealed_at_utc || null });
      sess.stats = Object.assign({}, cur.session.stats || {}, { clean: false, peeked: true });
      cur.session = sess;
      cur.finished = true;
      cur.can_step = false;
      if (resp && Array.isArray(resp.bars) && resp.bars.length) {
        cur.bars = (cur.bars || []).concat(resp.bars);
      }
      cur.revealedBanner = (resp && resp.banner) || "Будущее раскрыто — сессия помечена «с подсмотром» и не входит в чистую статистику";
      cur.actionError = null;
      renderView();
    }, function (e) {
      var cur = state.screens.trainer;
      if (!cur) return;
      cur.revealModal = false;
      cur.actionError = (e && e.message) || "ошибка сети";
      renderTrainerParts();
    });
  }

  function trainerExportCSV() {
    var vs = state.screens.trainer;
    if (!vs || !vs.session) return;
    downloadCSV(LD.views.trainer.sessionTradesCSV(vs.session.trades || []), "desk-trainer-session-" + (vs.session.id || "session") + ".csv");
  }
  function trainerExportJournal() {
    var vs = state.screens.trainer;
    if (!vs) return;
    var items = vs.aggregate && vs.aggregate.journal && Array.isArray(vs.aggregate.journal.items) ? vs.aggregate.journal.items : [];
    downloadCSV(LD.views.trainer.journalCSV(items), "desk-trainer-journal-" + new Date().toISOString().slice(0, 10) + ".csv");
  }
  function downloadCSV(csv, filename) {
    try {
      var blob = new Blob(["\uFEFF" + csv], { type: "text/csv;charset=utf-8" });
      var url = URL.createObjectURL(blob);
      var a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      setTimeout(function () { try { URL.revokeObjectURL(url); } catch (e) {} }, 1000);
      toast("CSV экспортирован", "ok");
    } catch (e) {
      toast("Не удалось экспортировать CSV: " + ((e && e.message) || e), "err");
    }
  }

  function reloadCurrent() {
    var r = state.route;
    if (r.name === "now") return loadNow();
    if (r.name === "instrument") return loadInstrument(r.params.symbol);
    if (r.name === "journal") return loadJournal();
    if (r.name === "trainer") return loadTrainer();
    if (r.name === "check") return loadCheck();
    if (r.name === "hypotheses") return loadHypotheses(r.params && r.params.id ? r.params.id : "");
    if (r.name === "scenarios") return loadScenarios();
    if (r.name === "risk") return loadRisk();
    if (r.name === "settings") return loadSettings();
  }

  function onRouteChange() {
    var hash = (root.location && root.location.hash) || "";
    var route = parseAppRoute(hash);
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
    if (state.route.name === "trainer" && route.name !== "trainer") {
      stopPlayTimer();
      destroyTrainerChart();
      if (state.screens.trainer) state.screens.trainer.playing = false;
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
      case "go-forward":
        if (state.route.name === "check") {
          state.scrollAnchor = "forward";
          renderView();
        } else {
          state.scrollAnchor = "forward";
          try { root.location.hash = "#/check"; } catch (e) {}
        }
        break;
      case "hyp-select":
        if (vs && state.route.name === "hypotheses") loadHypothesisDetail(target.getAttribute("data-id"));
        break;
      case "hyp-detail-retry":
        if (vs && vs.selectedId) loadHypothesisDetail(vs.selectedId);
        break;
      case "hyp-promote":
        if (vs && state.route.name === "hypotheses") promoteHypothesis(target.getAttribute("data-id") || vs.selectedId);
        break;
      case "hyp-sort": {
        if (!vs) break;
        var skey = target.getAttribute("data-sort") || "default";
        var scur = vs.sort || { key: "default", dir: "asc" };
        if (scur.key === skey) vs.sort = { key: skey, dir: scur.dir === "asc" ? "desc" : "asc" };
        else vs.sort = { key: skey, dir: skey === "avg_r_net" ? "desc" : "asc" };
        renderView();
        break;
      }
      case "hyp-filter": {
        if (!vs) break;
        var kind = target.getAttribute("data-filter-kind");
        var val = target.getAttribute("data-filter-value");
        if (!vs.filters) vs.filters = LD.views.hypotheses.defaultFilters();
        if (kind === "status" || kind === "horizon" || kind === "tf") vs.filters[kind] = val || "all";
        renderView();
        break;
      }
      case "hyp-reset-filters":
        if (vs) { vs.filters = LD.views.hypotheses.defaultFilters(); renderView(); }
        break;
      case "trainer-set-tf": {
        if (!vs) break;
        var tf = target.getAttribute("data-tf");
        if (!vs.setup) vs.setup = LD.views.trainer.defaultSetup(vs.options);
        vs.setup.tf = tf;
        var rules = (vs.options && vs.options.rules) || [];
        for (var ri = 0; ri < rules.length; ri++) {
          if (rules[ri] && rules[ri].id === vs.setup.botRuleId && Array.isArray(rules[ri].tf) && rules[ri].tf.length && rules[ri].tf.indexOf(tf) === -1) {
            vs.setup.botRuleId = "";
          }
        }
        vs.setupError = null;
        renderView({ preserveFocus: true });
        break;
      }
      case "trainer-start":
        trainerStart();
        break;
      case "trainer-new": {
        if (!vs) break;
        stopPlayTimer();
        destroyTrainerChart();
        vs.playing = false;
        vs.session = null; vs.bars = []; vs.cursor = null; vs.cursor_bar_utc = null;
        vs.can_step = false; vs.finished = false; vs.levels = null; vs.zones = null;
        vs.warnings = []; vs.chartError = null; vs.order = null; vs.orderError = null;
        vs.actionError = null; vs.setupError = null; vs.revealModal = false;
        vs.revealedBanner = null; vs.finishedSummary = null; vs.selectedTradeId = null;
        if (!vs.setup && vs.options) vs.setup = LD.views.trainer.defaultSetup(vs.options);
        renderView();
        break;
      }
      case "trainer-open-session":
        if (!vs) break;
        vs.actionError = null; vs.orderError = null;
        openTrainerSession(target.getAttribute("data-id"));
        break;
      case "trainer-delete-session": {
        if (!vs) break;
        var delId = target.getAttribute("data-id");
        var okDel = true;
        try { if (typeof root.confirm === "function") okDel = root.confirm("Удалить сессию " + delId + "?"); } catch (e) {}
        if (!okDel) break;
        api("/replay/sessions/" + encodeURIComponent(delId), { method: "DELETE" }).then(function () {
          var cur = state.screens.trainer;
          if (!cur) return;
          if (cur.sessions && Array.isArray(cur.sessions.items)) {
            cur.sessions = Object.assign({}, cur.sessions, {
              items: cur.sessions.items.filter(function (x) { return x && x.id !== delId; }),
              total: Math.max(0, (cur.sessions.total || 1) - 1),
              active_session_id: cur.sessions.active_session_id === delId ? null : cur.sessions.active_session_id
            });
          }
          if (cur.session && cur.session.id === delId) {
            stopPlayTimer(); destroyTrainerChart();
            cur.session = null; cur.bars = []; cur.playing = false; cur.finished = false;
          }
          toast("Сессия удалена", "ok");
          renderView();
        }, function (e) {
          var cur = state.screens.trainer;
          if (!cur) return;
          cur.actionError = "Не удалось удалить сессию: " + ((e && e.message) || "ошибка сети");
          renderView();
        });
        break;
      }
      case "trainer-step":
        stepOnce();
        break;
      case "trainer-play": {
        if (!vs || !vs.session) break;
        if (vs.playing) {
          stopPlayTimer(); vs.playing = false; renderTrainerParts();
        } else if (vs.can_step && !vs.finished && vs.session.status !== "finished") {
          vs.playing = true; startPlayTimer(); renderTrainerParts();
        }
        break;
      }
      case "trainer-speed": {
        if (!vs) break;
        var sp = Number(target.getAttribute("data-speed"));
        vs.speed = isFinite(sp) && sp > 0 ? sp : 1;
        if (vs.playing) startPlayTimer();
        renderTrainerParts();
        break;
      }
      case "trainer-finish":
        finishTrainer();
        break;
      case "trainer-reveal": {
        if (!vs) break;
        var chk = LD.views.trainer.canReveal(vs);
        if (!chk.ok) { vs.actionError = chk.reason; renderTrainerParts(); break; }
        vs.revealModal = true;
        renderTrainerParts();
        break;
      }
      case "trainer-reveal-confirm":
        revealTrainer();
        break;
      case "trainer-reveal-cancel":
        if (vs) { vs.revealModal = false; renderTrainerParts(); }
        break;
      case "trainer-order-side": {
        if (!vs || !vs.session) break;
        if (!vs.order) vs.order = LD.views.trainer.defaultOrder(vs.session, vs.setup);
        vs.order.side = target.getAttribute("data-side") === "short" ? "short" : "long";
        vs.orderError = null;
        renderTrainerParts();
        break;
      }
      case "trainer-size": {
        if (!vs || !vs.session) break;
        if (!vs.order) vs.order = LD.views.trainer.defaultOrder(vs.session, vs.setup);
        vs.order.size_r = Number(target.getAttribute("data-size")) || 1;
        vs.orderError = null;
        renderTrainerParts();
        break;
      }
      case "trainer-order-submit":
        trainerSubmitOrder();
        break;
      case "trainer-be":
        modifyTrade(target.getAttribute("data-id"), "be");
        break;
      case "trainer-close":
        modifyTrade(target.getAttribute("data-id"), "close");
        break;
      case "trainer-cancel":
        modifyTrade(target.getAttribute("data-id"), "cancel");
        break;
      case "trainer-select-trade":
        if (vs) {
          vs.selectedTradeId = target.getAttribute("data-id");
          renderTrainerParts();
          syncTrainerChart(false);
        }
        break;
      case "trainer-export-csv":
        trainerExportCSV();
        break;
      case "trainer-export-journal":
        trainerExportJournal();
        break;
      case "trainer-period": {
        if (!vs) break;
        vs.statsPeriod = target.getAttribute("data-period") || "30d";
        renderTrainerParts();
        refreshTrainerAggregate();
        break;
      }
      case "trainer-retry-chart":
        if (vs) { vs.chartError = null; renderView(); }
        break;
      case "trainer-focus-journal": {
        try {
          var j = document.getElementById("trainerJournal");
          if (j && typeof j.scrollIntoView === "function") j.scrollIntoView({ behavior: "smooth", block: "start" });
        } catch (e) {}
        break;
      }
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
      case "scenarios-scan":
        scanScenarios();
        break;
      case "scenarios-retry":
        if (vs) { vs.error = null; vs.scanError = null; }
        loadScenarios();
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
      case "journal-more":
        loadJournalMore();
        break;
      case "diary-action":
        if (state.route.name === "journal") {
          saveDiaryEntry(target.getAttribute("data-id"), target.getAttribute("data-diary-action"));
        }
        break;
      case "diary-save": {
        if (state.route.name === "journal") {
          var dSaveId = target.getAttribute("data-id");
          var dSaveEntry = diaryEntryFor(vs, dSaveId);
          if (dSaveEntry && dSaveEntry.action) saveDiaryEntry(dSaveId, dSaveEntry.action, { toastText: "Заметка сохранена" });
        }
        break;
      }
      case "diary-reset":
        if (state.route.name === "journal") resetDiaryEntry(target.getAttribute("data-id"));
        break;
      case "diary-retry":
        loadDiary();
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
      } else if (t.matches("[data-trainer-order]")) {
        if (!vs.order) vs.order = {};
        vs.order[t.getAttribute("data-trainer-order")] = t.value;
        vs.orderError = null;
        renderTrainerParts({ preserveFocus: true });
      } else if (t.matches("[data-trainer-setup]")) {
        if (!vs.setup) vs.setup = LD.views.trainer.defaultSetup(vs.options);
        var sf = t.getAttribute("data-trainer-setup");
        if (t.type === "checkbox") vs.setup[sf] = !!t.checked;
        else vs.setup[sf] = t.value;
        vs.setupError = null;
        renderView({ preserveFocus: true });
      } else if (t.matches("[data-diary-note]")) {
        diaryDraftFor(vs, t.getAttribute("data-diary-note")).note = t.value;
      } else if (t.matches("[data-diary-r]")) {
        diaryDraftFor(vs, t.getAttribute("data-diary-r")).outcome_r = t.value;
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
      } else if (t.matches("[data-diary-note]")) {
        diaryDraftFor(vs, t.getAttribute("data-diary-note")).note = t.value;
      } else if (t.matches("[data-diary-r]")) {
        diaryDraftFor(vs, t.getAttribute("data-diary-r")).outcome_r = t.value;
      } else if (t.matches("[data-calc-field]")) {
        if (!vs.calc) vs.calc = {};
        vs.calc[t.getAttribute("data-calc-field")] = t.value;
        renderView({ preserveFocus: true });
      } else if (t.matches("[data-trainer-order]")) {
        if (!vs.order) vs.order = {};
        vs.order[t.getAttribute("data-trainer-order")] = t.value;
        vs.orderError = null;
        renderTrainerParts({ preserveFocus: true });
      } else if (t.matches("[data-trainer-setup]")) {
        if (!vs.setup) vs.setup = LD.views.trainer.defaultSetup(vs.options);
        var sf = t.getAttribute("data-trainer-setup");
        if (t.type === "checkbox") vs.setup[sf] = !!t.checked;
        else vs.setup[sf] = t.value;
        if (sf === "symbol" || sf === "tf") {
          var rules = (vs.options && vs.options.rules) || [];
          for (var ri = 0; ri < rules.length; ri++) {
            if (rules[ri] && rules[ri].id === vs.setup.botRuleId && Array.isArray(rules[ri].tf) && rules[ri].tf.length && rules[ri].tf.indexOf(vs.setup.tf) === -1) vs.setup.botRuleId = "";
          }
        }
        vs.setupError = null;
        renderView({ preserveFocus: true });
      }
    });
    document.addEventListener("keydown", function (ev) {
      var t = ev.target;
      var tag = t && t.tagName ? t.tagName.toLowerCase() : "";
      var typing = tag === "input" || tag === "textarea" || tag === "select";
      if (state.route.name === "trainer") {
        var tvs = state.screens.trainer;
        if (ev.key === "Escape" && tvs && tvs.revealModal) {
          ev.preventDefault();
          tvs.revealModal = false;
          renderTrainerParts();
          return;
        }
        if (!typing && tvs && tvs.session) {
          var code = ev.code || "";
          var key = ev.key || "";
          if (code === "Space" || key === " ") {
            ev.preventDefault();
            stepOnce();
            return;
          }
          if (code === "KeyP" || key === "p" || key === "P" || key === "з" || key === "З") {
            ev.preventDefault();
            handleAction("trainer-play", { getAttribute: function () { return null; } });
            return;
          }
          if (code === "KeyC" || key === "c" || key === "C" || key === "с" || key === "С") {
            var act = LD.views.trainer.userActiveTrades(tvs.session.trades);
            var openT = act.filter(function (x) { return x.status === "open"; });
            if (openT.length) modifyTrade(openT[0].id, "close");
            return;
          }
          if (code === "KeyB" || key === "b" || key === "B" || key === "и" || key === "И") {
            var act2 = LD.views.trainer.userActiveTrades(tvs.session.trades);
            var beT = act2.filter(function (x) { return x.status === "open" && isNum(x.mfe_r) && Number(x.mfe_r) >= 1 && !x.be_moved; });
            if (beT.length) modifyTrade(beT[0].id, "be");
            return;
          }
        }
      }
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
    loadTrainer: loadTrainer,
    loadHypotheses: loadHypotheses,
    loadHypothesisDetail: loadHypothesisDetail,
    promoteHypothesis: promoteHypothesis,
    loadScenarios: loadScenarios,
    scanScenarios: scanScenarios,
    parseAppRoute: parseAppRoute,
    loadJournalMore: loadJournalMore,
    loadDiary: loadDiary,
    saveDiaryEntry: saveDiaryEntry,
    resetDiaryEntry: resetDiaryEntry,
    openTrainerSession: openTrainerSession,
    stepOnce: stepOnce,
    trainerStart: trainerStart,
    trainerSubmitOrder: trainerSubmitOrder,
    modifyTrade: modifyTrade,
    finishTrainer: finishTrainer,
    revealTrainer: revealTrainer,
    renderTrainerParts: renderTrainerParts,
    toast: toast
  };

  if (typeof document !== "undefined") {
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
    else init();
  }
})();
