/* liquidity-desk SPA — screen «Риск» (#/risk). */
(function () {
  var root = typeof window !== "undefined" ? window : globalThis;
  var LD = (root.LD = root.LD || {});
  var esc = LD.esc, isNum = LD.isNum, fmtNum = LD.fmtNum;
  var U = function () { return LD.ui; };

  var CHAIN_STATE = {
    candidate: { label: "кандидат", badge: "watching" },
    active: { label: "активна", badge: "active" },
    positive_risk: { label: "положительный риск", badge: "triggered" },
    closed: { label: "закрыта", badge: "closed_timeout" },
    terminated: { label: "прекращена", badge: "closed_invalidated" }
  };
  var LEG_STATE = {
    open: { label: "открыта", badge: "active" },
    closed_be: { label: "безубыток", badge: "closed_timeout" },
    closed_sl: { label: "стоп", badge: "closed_sl" },
    closed_tp: { label: "тейк", badge: "closed_tp" }
  };

  function computeUsage(risk) {
    return LD.riskUsage(risk);
  }

  function calcSymbols(settings) {
    var out = [], seen = {};
    function add(list) {
      (Array.isArray(list) ? list : []).forEach(function (x) {
        if (!x) return;
        var sym = typeof x === "string" ? x : x.symbol;
        if (!sym || seen[sym]) return;
        seen[sym] = 1;
        out.push({ symbol: sym, name: typeof x === "object" && x.name ? x.name : sym, precision: typeof x === "object" && isNum(x.precision) ? Number(x.precision) : LD.defaultPrecision(sym) });
      });
    }
    if (settings) { add(settings.watchlist); add(settings.available_symbols); }
    return out;
  }

  function calcState(state) {
    var form = state.calc || {};
    var symbols = calcSymbols(state.settings);
    var sym = form.symbol || (symbols[0] ? symbols[0].symbol : "");
    var precision = LD.precisionOf(sym, symbols);
    var res = LD.positionSize({
      equity: form.equity, riskPct: form.riskPct, entry: form.entry, stop: form.stop, target: form.target
    });
    return { symbol: sym, precision: precision, result: res, symbols: symbols };
  }

  function limitsPanel(state) {
    var risk = state.risk || {};
    var account = risk.account || {};
    var form = state.form || {};
    var usage = computeUsage(risk);
    var cur = account.currency || "USD";
    var equityVal = form.equity != null ? form.equity : (isNum(account.equity) ? account.equity : "");
    var riskVal = form.riskPct != null ? form.riskPct : (isNum(account.risk_per_trade_pct) ? account.risk_per_trade_pct : "");
    var limitVal = form.dailyLimitPct != null ? form.dailyLimitPct : (isNum(account.daily_loss_limit_pct) ? account.daily_loss_limit_pct : "");
    var maxVal = form.maxPositions != null ? form.maxPositions : (isNum(account.max_open_positions) ? account.max_open_positions : "");
    var body = '<div class="ld-form-grid">' +
      '<label class="ld-field"><span class="ld-field-label">Капитал, ' + esc(cur) + ' <span class="dim">(локально для калькулятора)</span></span>' +
      '<input class="ld-input num" type="number" inputmode="decimal" step="any" min="0" data-risk-field="equity" value="' + esc(equityVal) + '" /></label>' +
      '<label class="ld-field"><span class="ld-field-label">Риск на сделку, %</span>' +
      '<input class="ld-input num" type="number" inputmode="decimal" step="0.1" min="0" data-risk-field="riskPct" value="' + esc(riskVal) + '" /></label>' +
      '<label class="ld-field"><span class="ld-field-label">Дневной лимит убытка, %</span>' +
      '<input class="ld-input num" type="number" inputmode="decimal" step="0.1" min="0" data-risk-field="dailyLimitPct" value="' + esc(limitVal) + '" /></label>' +
      '<label class="ld-field"><span class="ld-field-label">Макс. открытых позиций</span>' +
      '<input class="ld-input num" type="number" inputmode="numeric" step="1" min="1" data-risk-field="maxPositions" value="' + esc(maxVal) + '" /></label>' +
      "</div>";
    body += '<div class="ld-usage">' +
      '<div class="ld-sec-label">Использовано сегодня</div>' +
      U().meter({
        pct: usage.pct,
        label: usage.pct !== null
          ? "использовано " + fmtNum(usage.pct, 0) + "% дневного лимита (" + fmtNum(usage.usedR, 2) + " из " + fmtNum(usage.limitR, 2) + "R)"
          : "использование лимита: нет данных"
      }) +
      '<div class="ld-kv-grid">' +
      U().kv("Реализовано сегодня", isNum(usage.realizedR) ? LD.rHtml(usage.realizedR) : "—") +
      U().kv("Открытый риск", isNum(usage.openRiskR) ? esc(fmtNum(usage.openRiskR, 2) + "R") : "—") +
      U().kv("Осталось дневного лимита", isNum(usage.remainingR) ? esc(fmtNum(usage.remainingR, 2) + "R") : "—") +
      U().kv("Сделок закрыто", usage.tradesClosed !== null ? fmtNum(usage.tradesClosed, 0) : "—") +
      "</div>" +
      '<div class="hint">Использование = (убыток за сегодня + открытый риск) / дневной лимит; положительный PnL не увеличивает использование.</div></div>';
    if (usage.overOpen) {
      body += U().banner({ kind: "warn", text: "Открытый риск превышает дневной лимит: новые входы заблокированы." });
    } else if (usage.blocked) {
      body += U().banner({ kind: "warn", text: "Дневной лимит достигнут: новые входы заблокированы до завтра." });
    }
    if (state.saveError) {
      body += '<div class="ld-inline-error" role="alert">Не удалось сохранить: ' + esc(state.saveError) + ". Попробуйте ещё раз.</div>";
    } else if (state.saved) {
      body += '<div class="ld-inline-ok" role="status">Лимиты сохранены.</div>';
    }
    body += '<div class="ld-form-actions"><button class="btn btn-primary" type="button" data-action="save-risk"' +
      (state.saving ? " disabled" : "") + ">" + esc(state.saving ? LD.t("btn.saving") : "Сохранить лимиты") + "</button>" +
      '<span class="hint">депозит/плечо — не ядро, только калькулятор</span></div>';
    return U().panel("Капитал и лимиты", body, { id: "limitsPanel", cls: "panel-limits" });
  }

  function calcPanel(state) {
    var cs = calcState(state);
    var form = state.calc || {};
    var res = cs.result;
    var symbols = cs.symbols;
    var pr = cs.precision;
    var symOpts = symbols.length
      ? symbols.map(function (s) {
        return '<option value="' + esc(s.symbol) + '"' + (s.symbol === cs.symbol ? " selected" : "") + ">" + esc(LD.pairLabel(s.symbol) + " — " + s.name) + "</option>";
      }).join("")
      : '<option value="">нет инструментов в настройках</option>';
    var err = res.errors || {};
    function field(label, key, val, step, errKey) {
      var ekey = errKey || key;
      var shown = err[ekey] && val !== undefined && val !== null && val !== "" ? err[ekey] : null;
      return '<label class="ld-field' + (shown ? " has-error" : "") + '"><span class="ld-field-label">' + esc(label) + "</span>" +
        '<input class="ld-input num" type="number" inputmode="decimal" step="' + (step || "any") + '" data-calc-field="' + key + '" value="' + esc(val != null ? val : "") + '" />' +
        (shown ? '<span class="ld-field-error">' + esc(shown) + "</span>" : "") + "</label>";
    }
    var hasInputs = isNum(form.entry) && isNum(form.stop);
    var body = '<div class="ld-form-grid">' +
      '<label class="ld-field"><span class="ld-field-label">Инструмент</span><select class="ld-input" data-calc-field="symbol">' + symOpts + "</select></label>" +
      field("Вход", "entry", form.entry, "any", "entry") +
      field("Стоп", "stop", form.stop, "any", "stop") +
      field("Цель (необязательно)", "target", form.target, "any", "target") +
      field("Риск, %", "riskPct", form.riskPct, "0.1", "riskPct") +
      field("Капитал", "equity", form.equity, "any", "equity") +
      "</div>";
    if (!symbols.length && !hasInputs) {
      body += U().empty({ title: "Укажите капитал и риск на сделку, чтобы считать размер позиции.", hint: "Инструменты появятся из настроек watchlist." });
    } else if (!res.ok) {
      body += '<div class="hint">Заполните вход, стоп, риск и капитал — размер посчитается автоматически.</div>';
    } else {
      body += '<div class="ld-calc-result">' +
        '<div class="ld-calc-main"><div class="ld-kpi-label">Размер позиции</div>' +
        '<div class="ld-calc-size num">' + esc(fmtNum(res.size, 4)) + " " + esc(String(cs.symbol || "").slice(0, 3)) + "</div>" +
        '<div class="hint">' + (res.direction === "long" ? "LONG ▲" : "SHORT ▼") + " · риск 1R = " + esc(fmtNum(res.riskUsd, 2)) + "</div></div>" +
        '<div class="ld-kv-grid">' +
        U().kv("Стоимость позиции", esc(fmtNum(res.cost, 2))) +
        U().kv("Риск в деньгах", esc(fmtNum(res.riskUsd, 2))) +
        U().kv("Риск в R", "1.00R") +
        U().kv("R:R", res.rr !== null ? esc(fmtNum(res.rr, 2)) : "—") +
        U().kv("Вход", esc(LD.fmtPrice(form.entry, pr))) +
        U().kv("Стоп", esc(LD.fmtPrice(form.stop, pr))) +
        "</div></div>";
    }
    body += '<div class="hint">Центовый счёт: минимальный лот 0.01. Если расчётный размер меньше 0.01 — вход не открыть; точный размер с мин. лотом, издержками и маржой — в «Плане сделки» на сигнале.</div>';
    return U().panel("Калькулятор размера позиции", body, { id: "calcPanel", cls: "panel-calc" });
  }

  function rampPanel(state) {
    var ramp = state.ramp || null;
    if (state.errorRamp && !ramp) {
      return U().panel("Разгон лота / положительный риск",
        U().banner({ kind: "error", text: "Не удалось получить данные разгона: " + (state.errorRamp.message || "ошибка сети"), action: "retry" }), { id: "rampPanel" });
    }
    var summary = ramp && ramp.summary ? ramp.summary : {};
    var chains = ramp && Array.isArray(ramp.chains) ? ramp.chains.filter(Boolean) : [];
    var body = '<div class="ld-kpi-strip ld-kpi-strip-4">' +
      U().kpiTile({ label: "Активных цепочек", value: isNum(summary.chains_active) ? fmtNum(summary.chains_active, 0) : "—" }) +
      U().kpiTile({ label: "С положительным риском", value: isNum(summary.positive_risk_chains) ? fmtNum(summary.positive_risk_chains, 0) : "—" }) +
      U().kpiTile({ label: "Зафиксировано (locked R)", html: isNum(summary.locked_r_total) ? LD.rHtml(summary.locked_r_total) : "—" }) +
      U().kpiTile({ label: "Худший случай", html: isNum(summary.worst_case_r) ? LD.rHtml(summary.worst_case_r) : "—" }) +
      "</div>";
    var rst = ramp && ramp.stats && typeof ramp.stats === "object" ? ramp.stats : null;
    if (rst) {
      var noEdge = rst.verdict === "no_edge" || (isNum(rst.avg_r) && Number(rst.avg_r) <= 0);
      var statsHints = [];
      if (isNum(rst.median_r)) statsHints.push("медиана " + LD.fmtR(rst.median_r));
      if (isNum(rst.worst_r)) statsHints.push("худший " + LD.fmtR(rst.worst_r));
      if (isNum(rst.max_dd_r)) statsHints.push("max DD " + LD.fmtR(rst.max_dd_r));
      body += '<div class="ld-ramp-stats"><div class="ld-sec-label">Статистика replay разгона ' +
        (rst.verdict ? LD.verdictBadge(rst.verdict) : "") + "</div>" +
        '<div class="ld-kpi-strip-auto">' +
        U().kpiTile({ label: "Сигналов в replay", value: isNum(rst.n) ? fmtNum(rst.n, 0) : "—", hint: "исторический прогон" }) +
        U().kpiTile({ label: "Доля разгона", value: isNum(rst.ramp_rate) ? LD.fmtRate(rst.ramp_rate, 1) : "—", hint: "сделок с разгоном" }) +
        U().kpiTile({ label: "Avg R разгона", html: isNum(rst.avg_r) ? LD.rHtml(rst.avg_r) : "—", hint: statsHints.join(" · ") || "на сделку" }) +
        U().kpiTile({ label: "Доля положительного риска", value: isNum(rst.positive_risk_share) ? LD.fmtRate(rst.positive_risk_share, 1) : "—", hint: "сделок с положительным риском" }) +
        "</div>" +
        (noEdge ? U().banner({ kind: "warn", text: "Разгон лота: исторический replay без края (вердикт «не торговать») — не торговать по этому блоку." }) : "") +
        (rst.caveat ? '<div class="hint">' + esc(rst.caveat) + "</div>" : "") +
        "</div>";
    }
    if (!chains.length) {
      var noteText = ramp && ramp.note ? String(ramp.note) : "";
      var emptyHint = noteText.replace(/^Активных цепочек разгона нет[.\s]*/i, "").trim() || "Кандидаты появятся после первого сигнала цепочки.";
      body += U().empty({ title: "Активных цепочек разгона нет.", hint: emptyHint });
    } else {
      body += chains.map(function (c) {
        var st = CHAIN_STATE[c.state] || { label: c.state || "—", badge: "watching" };
        var legs = Array.isArray(c.legs) ? c.legs.filter(Boolean) : [];
        var lim = c.limits || {};
        var pr = LD.defaultPrecision(c.symbol);
        var legsRows = legs.map(function (l) {
          var ls = LEG_STATE[l.status] || { label: l.status || "—", badge: "watching" };
          return '<tr><td class="num-cell">' + (isNum(l.leg) ? fmtNum(l.leg, 0) : "—") + "</td>" +
            '<td class="num-cell">' + esc(LD.fmtPrice(l.entry, pr)) + "</td>" +
            '<td class="num-cell">' + esc(LD.fmtPrice(l.stop, pr)) + "</td>" +
            '<td class="num-cell">' + (isNum(l.size) ? fmtNum(l.size, 4) : "—") + "</td>" +
            '<td class="num-cell">' + (isNum(l.locked_r) ? LD.rHtml(l.locked_r) : "—") + "</td>" +
            "<td>" + LD.statusBadge(ls.badge, { label: ls.label }) + "</td></tr>";
        }).join("");
        return '<article class="ld-chain">' +
          '<div class="ld-chain-head"><span class="ld-chain-sym">' + esc(LD.pairLabel(c.symbol)) + "</span>" +
          '<span class="mono dim">' + esc(c.id || "—") + "</span> " +
          LD.statusBadge(st.badge, { label: st.label }) +
          (c.positive_risk ? " " + LD.statusBadge("triggered", { label: "положительный риск" }) : "") + "</div>" +
          '<div class="ld-kv-grid">' +
          U().kv("Locked R", isNum(c.locked_r) ? LD.rHtml(c.locked_r) : "—") +
          U().kv("Worst case R", isNum(c.worst_case_r) ? LD.rHtml(c.worst_case_r) : "—") +
          U().kv("Лимиты", esc("глубина " + (isNum(lim.max_depth) ? lim.max_depth : "—") + " · рост " + (isNum(lim.growth_cap) ? lim.growth_cap : "—") + " · резерв " + (isNum(lim.margin_reserve) ? lim.margin_reserve : "—"))) +
          "</div>" +
          (legs.length
            ? '<div class="ld-table-wrap"><table class="ld-table ld-table-legs"><thead><tr><th>Нога</th><th>Вход</th><th>Стоп</th><th>Размер</th><th>Locked R</th><th>Статус</th></tr></thead><tbody>' + legsRows + "</tbody></table></div>"
            : '<div class="hint">Ног пока нет.</div>') +
          (c.note ? '<div class="hint">' + esc(c.note) + "</div>" : "") +
          "</article>";
      }).join("");
    }
    var rules = ramp && ramp.rules ? ramp.rules : null;
    if (rules) {
      body += '<div class="ld-ramp-rules"><div class="ld-sec-label">Правила разгона</div>' +
        (rules.mechanism ? '<p class="ld-text">' + esc(rules.mechanism) + "</p>" : "") +
        (rules.be_rules ? '<p class="ld-text">' + esc(rules.be_rules) + "</p>" : "") + "</div>";
    }
    if (ramp && ramp.note && chains.length) body += '<div class="hint">' + esc(ramp.note) + "</div>";
    return U().panel("Разгон лота / положительный риск", body, { id: "rampPanel", cls: "panel-ramp" });
  }

  function render(state) {
    state = state || {};
    if (state.loading) {
      return '<div class="ld-page-head"><h1 class="ld-h1">Риск</h1></div>' +
        '<div class="ld-loading" aria-busy="true"><div class="ld-loading-note">' + esc(LD.t("state.loading")) + "</div>" +
        U().skeleton({ kind: "blocks", blocks: 3 }) + "</div>";
    }
    var parts = [];
    parts.push('<div class="ld-page-head"><h1 class="ld-h1">Риск</h1><span class="dim">Лимиты, размер позиции и разгон лота</span></div>');
    if (state.error && !state.risk && !state.ramp) {
      return parts.join("") + U().banner({ kind: "error", text: "Не удалось получить данные риска: " + (state.error.message || "ошибка сети"), action: "retry" }) +
        U().errorBlock({ title: "Не удалось получить данные риска", hint: state.error.message || "Проверьте соединение с desk_app.", action: "retry" });
    }
    if (state.error) {
      parts.push(U().banner({ kind: "error", text: "Не удалось получить часть данных: " + (state.error.message || "ошибка сети"), action: "retry" }));
    }
    var risk = state.risk || null;
    if (!risk || !risk.account || !isNum(risk.account.equity)) {
      parts.push(U().banner({ kind: "info", text: "Укажите капитал и риск на сделку, чтобы считать размер позиции." }));
    }
    parts.push('<div class="ld-risk-grid">' +
      '<div class="ld-risk-left">' + limitsPanel(state) + "</div>" +
      '<div class="ld-risk-right">' + calcPanel(state) + "</div>" +
      "</div>");
    parts.push(rampPanel(state));
    return parts.join("");
  }

  LD.views = LD.views || {};
  LD.views.risk = {
    CHAIN_STATE: CHAIN_STATE,
    LEG_STATE: LEG_STATE,
    computeUsage: computeUsage,
    calcSymbols: calcSymbols,
    calcState: calcState,
    render: render
  };
})();
