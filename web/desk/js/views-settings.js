/* liquidity-desk SPA — screen «Настройки» (#/settings). */
(function () {
  var root = typeof window !== "undefined" ? window : globalThis;
  var LD = (root.LD = root.LD || {});
  var esc = LD.esc, isNum = LD.isNum;
  var U = function () { return LD.ui; };

  var KNOWN_TFS = ["5m", "15m", "1h", "4h", "1d", "1w"];
  var KNOWN_CHANNELS = ["telegram"];
  var CHANNEL_LABELS = { telegram: "Telegram" };

  function normWatchlist(list) {
    if (!Array.isArray(list)) return [];
    var out = [], seen = {};
    list.forEach(function (x) {
      var item = null;
      if (typeof x === "string") item = { symbol: x, name: x, precision: LD.defaultPrecision(x) };
      else if (x && x.symbol) item = { symbol: x.symbol, name: x.name || x.symbol, precision: isNum(x.precision) ? Number(x.precision) : LD.defaultPrecision(x.symbol) };
      if (item && !seen[item.symbol]) { seen[item.symbol] = 1; out.push(item); }
    });
    return out;
  }
  function formFromSettings(settings) {
    settings = settings || {};
    var wl = normWatchlist(settings.watchlist);
    return {
      watchlist: wl,
      timeframes: Array.isArray(settings.timeframes) ? settings.timeframes.slice() : [],
      alert_channels: Array.isArray(settings.alert_channels) ? settings.alert_channels.slice() : [],
      locale: settings.locale === "en" ? "en" : "ru",
      risk: {
        risk_per_trade_pct: settings.risk && isNum(settings.risk.risk_per_trade_pct) ? Number(settings.risk.risk_per_trade_pct) : 0.5,
        daily_loss_limit_pct: settings.risk && isNum(settings.risk.daily_loss_limit_pct) ? Number(settings.risk.daily_loss_limit_pct) : 2,
        max_open_positions: settings.risk && isNum(settings.risk.max_open_positions) ? Number(settings.risk.max_open_positions) : 3
      }
    };
  }
  function availableToAdd(settings, watchlist, query) {
    var have = {};
    (watchlist || []).forEach(function (x) { if (x && x.symbol) have[x.symbol] = 1; });
    var q = String(query || "").trim().toUpperCase();
    var avail = settings && Array.isArray(settings.available_symbols) ? settings.available_symbols : [];
    return avail.filter(function (s) {
      if (!s || !s.symbol || have[s.symbol]) return false;
      if (!q) return true;
      return String(s.symbol).toUpperCase().indexOf(q) !== -1 ||
        String(s.name || "").toUpperCase().indexOf(q) !== -1 ||
        LD.pairLabel(s.symbol).toUpperCase().indexOf(q) !== -1;
    });
  }

  function watchlistPanel(state) {
    var settings = state.settings || {};
    var form = state.form || formFromSettings(settings);
    var wl = form.watchlist || [];
    var body = "";
    if (!wl.length) {
      body += U().empty({ title: "Watchlist пуст — добавьте первый инструмент.", hint: "Выберите инструмент из доступных ниже." });
    } else {
      body += '<div class="ld-watch-chips">' + wl.map(function (w) {
        return '<span class="ld-watch-chip" data-symbol="' + esc(w.symbol) + '">' +
          '<a href="#/instrument/' + encodeURIComponent(w.symbol) + '">' + esc(LD.pairLabel(w.symbol)) + "</a>" +
          '<button class="ld-chip-remove" type="button" data-action="remove-symbol" data-symbol="' + esc(w.symbol) +
          '" aria-label="Удалить ' + esc(LD.pairLabel(w.symbol)) + '">×</button></span>';
      }).join("") + "</div>";
    }
    var addList = availableToAdd(settings, wl, state.addQuery);
    var allAvail = settings && Array.isArray(settings.available_symbols) ? settings.available_symbols.length : 0;
    body += '<div class="ld-add-symbol"><label class="ld-field"><span class="ld-field-label">Добавить инструмент</span>' +
      '<input class="ld-input" type="search" placeholder="Поиск по символу или названию" aria-label="Поиск инструмента для добавления" data-add-query="1" value="' +
      esc(state.addQuery || "") + '" /></label>';
    if (allAvail === 0) {
      body += '<div class="hint">Список доступных инструментов пуст (нет available_symbols).</div>';
    } else if (!addList.length) {
      body += '<div class="hint">' + (String(state.addQuery || "").trim() ? "Ничего не найдено." : "Все доступные инструменты уже в watchlist.") + "</div>";
    } else {
      body += '<div class="ld-add-list">' + addList.slice(0, 10).map(function (s) {
        return '<button class="btn btn-add" type="button" data-action="add-symbol" data-symbol="' + esc(s.symbol) + '">+ ' +
          esc(LD.pairLabel(s.symbol)) + (s.name && s.name !== s.symbol ? ' <span class="dim">' + esc(s.name) + "</span>" : "") + "</button>";
      }).join("") + "</div>";
    }
    body += "</div>";
    return U().panel("Watchlist", body, { id: "watchPanel", cls: "panel-watch" });
  }

  function togglesPanel(state) {
    var settings = state.settings || {};
    var form = state.form || formFromSettings(settings);
    var tfSet = {};
    (form.timeframes || []).forEach(function (t) { tfSet[t] = 1; });
    var tfs = KNOWN_TFS.slice();
    (form.timeframes || []).forEach(function (t) { if (tfs.indexOf(t) === -1) tfs.push(t); });
    var tfChips = tfs.map(function (t) {
      var on = !!tfSet[t];
      return '<button class="ld-chip' + (on ? " on" : "") + '" type="button" data-action="toggle-tf" data-tf="' + esc(t) +
        '" aria-pressed="' + (on ? "true" : "false") + '">' + esc(t) + "</button>";
    }).join("");

    var chSet = {};
    (form.alert_channels || []).forEach(function (c) { chSet[c] = 1; });
    var channels = KNOWN_CHANNELS.slice();
    (form.alert_channels || []).forEach(function (c) { if (channels.indexOf(c) === -1) channels.push(c); });
    var chChips = channels.map(function (c) {
      var on = !!chSet[c];
      return '<button class="ld-chip' + (on ? " on" : "") + '" type="button" data-action="toggle-channel" data-channel="' + esc(c) +
        '" aria-pressed="' + (on ? "true" : "false") + '">' + esc(CHANNEL_LABELS[c] || c) + "</button>";
    }).join("");

    var locale = form.locale === "en" ? "en" : "ru";
    var langChips = [["ru", "RU"], ["en", "EN"]].map(function (p) {
      var on = locale === p[0];
      return '<button class="ld-chip' + (on ? " on" : "") + '" type="button" data-action="set-locale" data-locale="' + p[0] +
        '" aria-pressed="' + (on ? "true" : "false") + '">' + p[1] + "</button>";
    }).join("");

    var theme = state.theme === "fable" ? "fable" : "oxide";
    var themeChips = [["oxide", "oxide"], ["fable", "fable"]].map(function (p) {
      var on = theme === p[0];
      return '<button class="ld-chip' + (on ? " on" : "") + '" type="button" data-action="set-theme" data-theme="' + p[0] +
        '" aria-pressed="' + (on ? "true" : "false") + '">' + p[1] + "</button>";
    }).join("");

    var staleMin = isNum(state.staleMin) ? state.staleMin : 5;
    var body = '<div class="ld-setting-group"><div class="ld-sec-label">Таймфреймы по умолчанию</div>' +
      '<div class="ld-chips" role="group" aria-label="Таймфреймы">' + tfChips + "</div></div>" +
      '<div class="ld-setting-group"><div class="ld-sec-label">Каналы алертов</div>' +
      '<div class="ld-chips" role="group" aria-label="Каналы алертов">' + chChips + "</div>" +
      '<div class="hint">«Готовься» — не чаще одного раза на сетап; тихие часы задаются в конфиге алертов.</div>' +
      '<div class="hint">Алерты по сигналам — только по правилам со статусом active; probation и retired не алертятся (probation — только наблюдение в дашборде).</div></div>' +
      '<div class="ld-setting-group"><div class="ld-sec-label">Язык интерфейса</div>' +
      '<div class="ld-chips" role="group" aria-label="Язык">' + langChips + "</div></div>" +
      '<div class="ld-setting-group"><div class="ld-sec-label">Тема</div>' +
      '<div class="ld-chips" role="group" aria-label="Тема">' + themeChips + "</div>" +
      '<div class="hint">Тема хранится локально в браузере.</div></div>' +
      '<div class="ld-setting-group"><div class="ld-sec-label">Порог свежести</div>' +
      '<label class="ld-field"><span class="ld-field-label">Устарело, если данных нет дольше (мин)</span>' +
      '<input class="ld-input num" type="number" min="1" max="120" step="1" data-setting-field="staleMin" value="' + esc(staleMin) + '" /></label>' +
      '<div class="hint">Локально в браузере: порог для баннера «устарело» на экранах.</div></div>';
    return U().panel("Алерты, язык и пороги", body, { id: "alertsPanel", cls: "panel-toggles" });
  }

  function saveBar(state) {
    var dirty = !!state.dirty;
    var err = state.saveError;
    return '<div class="ld-save-bar">' +
      '<div class="ld-save-status">' +
      (state.saving ? '<span class="dim">' + esc(LD.t("btn.saving")) + "</span>" : dirty ? '<span class="tone-acc">Изменения не сохранены</span>' : '<span class="dim">Все изменения сохранены</span>') +
      (err ? '<div class="ld-inline-error" role="alert">Не удалось сохранить: ' + esc(err) + ". Попробуйте ещё раз.</div>" : "") +
      "</div>" +
      '<div class="ld-save-actions">' +
      '<button class="btn btn-danger" type="button" data-action="reset-settings"' + (state.saving ? " disabled" : "") + ">Сбросить к умолчаниям</button>" +
      '<button class="btn btn-primary" type="button" data-action="save-settings"' + (state.saving ? " disabled" : "") + ">" +
      esc(state.saving ? LD.t("btn.saving") : LD.t("btn.save")) + "</button>" +
      "</div></div>";
  }

  function render(state) {
    state = state || {};
    if (state.loading) {
      return '<div class="ld-page-head"><h1 class="ld-h1">Настройки</h1></div>' +
        '<div class="ld-loading" aria-busy="true"><div class="ld-loading-note">' + esc(LD.t("state.loading")) + "</div>" +
        U().skeleton({ kind: "blocks", blocks: 3 }) + "</div>";
    }
    if (state.error && !state.settings) {
      return '<div class="ld-page-head"><h1 class="ld-h1">Настройки</h1></div>' +
        U().banner({ kind: "error", text: "Не удалось получить настройки: " + (state.error.message || "ошибка сети"), action: "retry" }) +
        U().errorBlock({ title: "Не удалось получить настройки", hint: state.error.message || "Проверьте соединение с desk_app.", action: "retry" });
    }
    var parts = [];
    parts.push('<div class="ld-page-head"><h1 class="ld-h1">Настройки</h1><span class="dim">Watchlist, алерты и пороги</span></div>');
    if (state.error) {
      parts.push(U().banner({ kind: "error", text: "Не удалось получить часть данных: " + (state.error.message || "ошибка сети"), action: "retry" }));
    }
    parts.push('<div class="ld-settings-grid">' +
      '<div class="ld-settings-left">' + watchlistPanel(state) + "</div>" +
      '<div class="ld-settings-right">' + togglesPanel(state) + "</div>" +
      "</div>");
    parts.push(saveBar(state));
    return parts.join("");
  }

  LD.views = LD.views || {};
  LD.views.settings = {
    KNOWN_TFS: KNOWN_TFS,
    KNOWN_CHANNELS: KNOWN_CHANNELS,
    normWatchlist: normWatchlist,
    formFromSettings: formFromSettings,
    availableToAdd: availableToAdd,
    render: render
  };
})();
