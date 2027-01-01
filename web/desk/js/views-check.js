/* liquidity-desk SPA — screen «Проверка» (#/check). Data: /api/desk/validation. */
(function () {
  var root = typeof window !== "undefined" ? window : globalThis;
  var LD = (root.LD = root.LD || {});
  var esc = LD.esc, isNum = LD.isNum, fmtNum = LD.fmtNum;
  var U = function () { return LD.ui; };

  var GATES = [
    "backtest-audit", "lookahead-audit", "market-data-hygiene",
    "overfitting-control", "performance-metrics", "signal-evaluation"
  ];

  function verdictTone(v) {
    if (v === "valid") return "good";
    if (v === "caveats") return "acc";
    if (v === "invalid") return "short";
    return "mut";
  }
  function verdictText(v) {
    if (v === "valid") return "valid — цифры подтверждены";
    if (v === "caveats") return "caveats — есть оговорки";
    if (v === "invalid") return "invalid — цифры не подтверждены";
    return "вердикт: нет данных";
  }

  function verdictBoard(state) {
    var h = state.honesty || null;
    if (state.errorHonesty || !h) {
      return U().banner({ kind: "error", text: "Гейты не запускались: цифры не подтверждены.", action: "retry" }) +
        U().errorBlock({
          title: "Гейты не запускались: цифры не подтверждены",
          hint: state.errorHonesty && state.errorHonesty.message ? state.errorHonesty.message : "Ответ /api/desk/validation не получен.",
          action: "retry"
        });
    }
    var v = h.verdict;
    var reason = "";
    if (Array.isArray(h.notes) && h.notes.length) reason = h.notes[0];
    if (v === "invalid") reason = "Гейты не пройдены: цифры не подтверждены.";
    if (v === "valid" && !reason) reason = "Гейты пройдены, выборка достаточна.";
    if (v === "caveats" && !reason) reason = "Есть оговорки по выборке или данным — смотрите блоки ниже.";
    return '<div class="ld-verdict" data-tone="' + verdictTone(v) + '" id="verdictBoard">' +
      '<div class="ld-verdict-line tone-' + verdictTone(v) + '">Сводка проверки: ' + esc(verdictText(v)) + "</div>" +
      (reason ? '<div class="ld-verdict-sub">' + esc(reason) + "</div>" : "") + "</div>";
  }

  function verdictBadge(v) {
    if (v === "active") return LD.statusBadge("active", { label: "active" });
    if (v === "probation") return LD.statusBadge("preliminary", { label: "probation" });
    if (v === "retired") return LD.statusBadge("closed_invalidated", { label: "retired" });
    if (v === "no_edge") return LD.statusBadge("no_trade", { label: "no_edge" });
    if (v === "insufficient") return LD.statusBadge("no_stats", { label: "insufficient" });
    return '<span class="dim">' + esc(v || "—") + "</span>";
  }

  function trackRecordHtml(state) {
    var acc = state.accuracy || null;
    if (state.errorAccuracy && !acc) {
      return U().banner({ kind: "error", text: "Не удалось получить статистику сетапов: " + (state.errorAccuracy.message || "ошибка сети"), action: "retry" });
    }
    var groups = acc && Array.isArray(acc.groups) ? acc.groups.filter(Boolean) : [];
    if (!groups.length) {
      return U().empty({
        title: "Доска заполнится после первых закрытых сигналов и прогона гейтов.",
        hint: "Статистика появится после первых 30 закрытых сигналов этого сетапа."
      });
    }
    var rows = groups.map(function (g) {
      var n = isNum(g.n) ? Number(g.n) : null;
      var oosMissing = !isNum(g.oos_hit_rate) || !isNum(g.oos_n) || Number(g.oos_n) === 0;
      var expectancy = isNum(g.expectancy_net_r) ? Number(g.expectancy_net_r) : (isNum(g.avg_r) ? Number(g.avg_r) : null);
      var noTrade = (expectancy !== null && expectancy <= 0) || g.verdict === "no_edge";
      var preliminary = (n !== null && n < 30) || (isNum(g.oos_n) && Number(g.oos_n) < 10) || g.verdict === "probation" || g.verdict === "insufficient";
      var ci = LD.fmtCI(g.hit_rate_ci);
      var badges = verdictBadge(g.verdict);
      if (noTrade) badges += " " + LD.statusBadge("no_trade");
      if (preliminary) badges += " " + LD.statusBadge("preliminary", { label: "предварительно" + (n !== null ? " (n=" + fmtNum(n, 0) + ")" : "") });
      if (oosMissing) badges += " " + LD.statusBadge("stale", { label: "нет OOS" });
      return '<tr data-rule="' + esc(g.rule_id || "") + '">' +
        "<td>" + esc(g.setup_name || g.rule_id || "—") + ' <span class="dim mono">' + esc((g.rule_id || "—") + "·v" + (g.rule_version != null ? g.rule_version : "—")) + "</span></td>" +
        "<td>" + esc(LD.pairLabel(g.symbol)) + "</td>" +
        "<td>" + esc(g.tf || "—") + "</td>" +
        '<td class="num-cell">' + (n !== null ? fmtNum(n, 0) : "—") + "</td>" +
        '<td class="num-cell">' + (isNum(g.hit_rate) ? LD.fmtRate(g.hit_rate) + (ci ? ' <span class="dim">(' + ci + ")</span>" : "") : "—") + "</td>" +
        '<td class="num-cell">' + (oosMissing ? '<span class="dim">нет OOS</span>' : LD.fmtRate(g.oos_hit_rate) + ' <span class="dim">(n=' + fmtNum(g.oos_n, 0) + ")</span>") + "</td>" +
        '<td class="num-cell">' + (isNum(g.avg_r) ? LD.rHtml(g.avg_r) : "—") + "</td>" +
        '<td class="num-cell">' + (expectancy !== null ? LD.rHtml(expectancy) : "—") + "</td>" +
        '<td class="num-cell">' + (isNum(g.max_dd_r) ? LD.rHtml(g.max_dd_r) : '<span class="dim" title="нет данных">—</span>') + "</td>" +
        '<td><span class="badges">' + badges + "</span></td>" +
        '<td class="dim">' + esc(g.caveat || "—") + "</td></tr>";
    }).join("");
    return '<div class="ld-table-wrap"><table class="ld-table ld-table-track"><thead><tr>' +
      "<th>Сетап</th><th>Инструмент</th><th>ТФ</th><th>n</th><th>Hit rate (95% ДИ)</th><th>OOS</th>" +
      "<th>Avg R</th><th>Expectancy после издержек</th><th>Max DD серии</th><th>Статус</th><th>Оговорка</th>" +
      "</tr></thead><tbody>" + rows + "</tbody></table></div>" +
      (acc && acc.generated_at_utc ? '<div class="hint">статистика рассчитана ' + esc(LD.fmtDateTimeMSK(acc.generated_at_utc) + " MSK") + "</div>" : "");
  }

  function calibrationHtml(honesty) {
    var cal = honesty && Array.isArray(honesty.calibration) ? honesty.calibration.filter(Boolean) : null;
    if (!cal || !cal.length) {
      return '<div class="hint">Калибровка: нет данных — сигналы не делятся по заявленной силе.</div>';
    }
    var rows = cal.map(function (c) {
      var claimed = isNum(c.claimed_hit_rate) ? Number(c.claimed_hit_rate) : (isNum(c.claimed) ? Number(c.claimed) : null);
      var actual = isNum(c.actual_hit_rate) ? Number(c.actual_hit_rate) : (isNum(c.actual) ? Number(c.actual) : null);
      var gap = claimed !== null && actual !== null ? actual - claimed : null;
      return "<tr><td>" + esc(c.bucket || c.label || "—") + "</td>" +
        '<td class="num-cell">' + (isNum(c.n) ? fmtNum(c.n, 0) : "—") + "</td>" +
        '<td class="num-cell">' + (claimed !== null ? LD.fmtRate(claimed) : "—") + "</td>" +
        '<td class="num-cell">' + (actual !== null ? LD.fmtRate(actual) : "—") + "</td>" +
        '<td class="num-cell">' + (gap !== null ? '<span class="tone-' + LD.rTone(gap) + '">' + LD.fmtSigned(gap * 100, 0) + " п.п.</span>" : "—") + "</td>" +
        '<td class="ld-meter-cell">' + (actual !== null ? U().meter({ pct: actual * 100, tone: gap !== null && gap < -0.05 ? "short" : "good", label: LD.fmtRate(actual) }) : "—") + "</td></tr>";
    }).join("");
    return '<div class="ld-table-wrap"><table class="ld-table ld-table-cal"><thead><tr>' +
      "<th>Заявленная сила</th><th>n</th><th>Заявлено</th><th>Факт</th><th>Расхождение</th><th>Фактический hit rate</th>" +
      "</tr></thead><tbody>" + rows + "</tbody></table></div>";
  }

  function paperVsBacktestHtml(honesty) {
    var list = honesty && Array.isArray(honesty.backtest_vs_paper) ? honesty.backtest_vs_paper.filter(Boolean) : [];
    if (!list.length) return '<div class="hint">Нет данных для сверки paper с бэктестом.</div>';
    var rows = list.map(function (r) {
      var bt = r.backtest || {}, pp = r.paper || {};
      var diffHit = isNum(bt.hit_rate) && isNum(pp.hit_rate) ? (Number(pp.hit_rate) - Number(bt.hit_rate)) : null;
      return "<tr><td>" + esc(r.strategy || "—") + '</td><td class="dim">' + esc(r.period || "—") + "</td>" +
        '<td class="num-cell">' + (isNum(bt.trades) ? fmtNum(bt.trades, 0) : "—") + " · " + (isNum(bt.hit_rate) ? LD.fmtRate(bt.hit_rate) : "—") + " · " + (isNum(bt.avg_r) ? LD.fmtR(bt.avg_r) : "—") + "</td>" +
        '<td class="num-cell">' + (isNum(pp.trades) ? fmtNum(pp.trades, 0) : "—") + " · " + (isNum(pp.hit_rate) ? LD.fmtRate(pp.hit_rate) : "—") + " · " + (isNum(pp.avg_r) ? LD.fmtR(pp.avg_r) : "—") + "</td>" +
        '<td class="num-cell">' + (diffHit !== null ? '<span class="tone-' + LD.rTone(diffHit) + '">' + LD.fmtSigned(diffHit * 100, 0) + " п.п.</span>" : "—") + "</td>" +
        '<td class="dim">' + esc(r.diff_note || "—") + "</td></tr>";
    }).join("");
    return '<div class="ld-table-wrap"><table class="ld-table ld-table-paper"><thead><tr>' +
      "<th>Стратегия</th><th>Период</th><th>Бэктест (сделки · hit · avg R)</th><th>Paper (сделки · hit · avg R)</th><th>Δ hit</th><th>Заметка</th>" +
      "</tr></thead><tbody>" + rows + "</tbody></table></div>";
  }

  function dataHealthHtml(honesty) {
    var dh = honesty && honesty.data_health ? honesty.data_health : null;
    if (!dh) return '<div class="hint">Нет данных о здоровье источников.</div>';
    var warns = Array.isArray(dh.warnings) ? dh.warnings.filter(Boolean) : [];
    var head = '<div class="ld-health-head">' +
      (dh.ok ? LD.statusBadge("active", { label: "данные в порядке" }) : LD.statusBadge("error", { label: "есть проблемы с данными" })) +
      ' <span class="dim">предупреждений: ' + warns.length + "</span></div>";
    if (!warns.length) return head + '<div class="hint">Пропусков, дублей и устаревших источников не обнаружено.</div>';
    var rows = warns.map(function (w) {
      var sev = w.severity === "fail" ? LD.statusBadge("error", { label: "fail" }) : LD.statusBadge("preliminary", { label: "warn" });
      return "<tr><td>" + esc(w.symbol ? LD.pairLabel(w.symbol) : "—") + "</td><td>" + esc(w.issue || "—") + "</td><td>" + sev + "</td></tr>";
    }).join("");
    return head + '<div class="ld-table-wrap"><table class="ld-table ld-table-health"><thead><tr><th>Инструмент</th><th>Проблема</th><th>Уровень</th></tr></thead><tbody>' + rows + "</tbody></table></div>";
  }

  function costHtml(honesty) {
    var cs = honesty && honesty.cost_sensitivity ? honesty.cost_sensitivity : null;
    if (!cs) return '<div class="hint">Нет данных по чувствительности к издержкам.</div>';
    var gross = isNum(cs.gross_avg_r) ? Number(cs.gross_avg_r) : null;
    var net = isNum(cs.net_avg_r) ? Number(cs.net_avg_r) : null;
    var cost = gross !== null && net !== null ? gross - net : null;
    var html = '<div class="ld-kv-grid">' +
      U().kv("Gross avg R", gross !== null ? LD.rHtml(gross) : "—") +
      U().kv("Net avg R (после издержек)", net !== null ? LD.rHtml(net) : "—") +
      U().kv("Издержки на сделку (оценка)", cost !== null ? LD.rHtml(-cost) : "—") +
      U().kv("Breakeven cost, bps", isNum(cs.breakeven_cost_bps) ? esc(fmtNum(cs.breakeven_cost_bps, 1)) : "—") +
      "</div>";
    if (net !== null && net <= 0) html += U().banner({ kind: "warn", text: "Не торговать: expectancy ≤ 0 после издержек." });
    if (Array.isArray(cs.scenarios) && cs.scenarios.length) {
      html += '<div class="ld-table-wrap"><table class="ld-table"><thead><tr><th>Сценарий издержек</th><th>Avg R</th></tr></thead><tbody>' +
        cs.scenarios.map(function (s) {
          return "<tr><td>" + esc(s.label || "—") + '</td><td class="num-cell">' + (isNum(s.avg_r) ? LD.rHtml(s.avg_r) : "—") + "</td></tr>";
        }).join("") + "</tbody></table></div>";
    }
    return html;
  }

  function gatesHtml(honesty) {
    var list = honesty && Array.isArray(honesty.gates) ? honesty.gates.filter(Boolean) : null;
    if (!list || !list.length) {
      return '<div class="ld-table-wrap"><table class="ld-table ld-table-gates"><thead><tr><th>Гейт</th><th>Статус</th><th>Проверен</th></tr></thead><tbody>' +
        GATES.map(function (g) {
          return "<tr><td>" + esc(g) + "</td><td>" + LD.statusBadge("no_stats", { label: "нет данных" }) + '</td><td class="dim">—</td></tr>';
        }).join("") + "</tbody></table></div>" +
        '<div class="hint">Гейты не публикуются в /api/desk/honesty — статус появится, когда сервер начнёт их отдавать.</div>';
    }
    var rows = list.map(function (g) {
      var st = g.status || g.result;
      var badge = st === "pass" || st === "ok" || st === true ? LD.statusBadge("active", { label: "pass" })
        : st === "fail" || st === false ? LD.statusBadge("error", { label: "fail" })
          : LD.statusBadge("no_stats", { label: "нет данных" });
      return "<tr><td>" + esc(g.name || g.id || "—") + "</td><td>" + badge + '</td><td class="dim num">' +
        esc(g.checked_at_utc ? LD.fmtDateTimeMSK(g.checked_at_utc) + " MSK" : "—") + "</td></tr>";
    }).join("");
    return '<div class="ld-table-wrap"><table class="ld-table ld-table-gates"><thead><tr><th>Гейт</th><th>Статус</th><th>Проверен</th></tr></thead><tbody>' + rows + "</tbody></table></div>";
  }

  function rulebookHtml(state) {
    var rb = state.rulebook || null;
    if (state.errorRulebook && !rb) {
      return U().banner({ kind: "error", text: "Не удалось получить rulebook: " + (state.errorRulebook.message || "ошибка сети"), action: "retry" });
    }
    var rules = rb && Array.isArray(rb.rules) ? rb.rules.filter(Boolean) : [];
    if (!rules.length) return '<div class="hint">Правила ещё не заведены в rulebook.</div>';
    return rules.map(function (r) {
      var st = r.status || "—";
      var badge = st === "active" ? LD.statusBadge("active", { label: "active" })
        : st === "retired" ? LD.statusBadge("closed_invalidated", { label: "retired" })
          : st === "probation" ? LD.statusBadge("preliminary", { label: "probation" })
            : '<span class="dim">' + esc(st) + "</span>";
      var stats = r.stats || {};
      var s = r.stats || null;
      var noTrade = isNum(stats.avg_r) && Number(stats.avg_r) <= 0;
      return '<article class="ld-rule-card">' +
        '<div class="ld-rule-head"><span class="ld-rule-name">' + esc(r.name || r.id || "—") + "</span>" +
        '<span class="mono dim">' + esc((r.id || "—") + " · v" + (r.version != null ? r.version : "—")) + "</span> " + badge +
        (noTrade ? " " + LD.statusBadge("no_trade") : "") + "</div>" +
        '<div class="ld-kv-grid">' +
        U().kv("Гипотеза", esc(r.hypothesis || "—")) +
        U().kv("Механизм", esc(r.mechanism || "—")) +
        U().kv("Условия входа", esc(r.conditions || "—")) +
        U().kv("Цель", esc(r.target_rule || "—")) +
        U().kv("Инвалидация", esc(r.invalidation_rule || "—")) +
        U().kv("Окно / ТФ", esc((isNum(r.window_bars) ? r.window_bars + " бар." : "—") + " · " + (r.tf || "—"))) +
        U().kv("Статистика", esc(s ? LD.statsLine(s) : "нет статистики")) +
        "</div></article>";
    }).join("");
  }

  function render(state) {
    state = state || {};
    if (state.loading) {
      return '<div class="ld-page-head"><h1 class="ld-h1">Проверка</h1></div>' +
        '<div class="ld-loading" aria-busy="true"><div class="ld-loading-note">' + esc(LD.t("state.loading")) + "</div>" +
        U().skeleton({ kind: "blocks", blocks: 4 }) + "</div>";
    }
    var h = state.honesty || null;
    var parts = [];
    parts.push('<div class="ld-page-head"><h1 class="ld-h1">Проверка</h1>' +
      '<span class="dim">Сигнал — проверяемый прогноз, а не гарантия. Точность считается автоматически по закрытым сигналам.</span></div>');
    parts.push(verdictBoard(state));
    parts.push(U().panel("Track record сетапов", trackRecordHtml(state), { id: "trackPanel" }));
    parts.push(U().panel("Калибровка", calibrationHtml(h), { id: "calPanel" }));
    parts.push(U().panel("Paper vs бэктест", paperVsBacktestHtml(h), { id: "paperPanel" }));
    parts.push(U().panel("Здоровье данных", dataHealthHtml(h), { id: "healthPanel" }));
    parts.push(U().panel("Чувствительность к издержкам", costHtml(h), { id: "costPanel" }));
    parts.push(U().panel("Гейты", gatesHtml(h), { id: "gatesPanel" }));
    parts.push(U().panel("Правила (rulebook)", rulebookHtml(state), { id: "rulesPanel" }));
    if (h && Array.isArray(h.notes) && h.notes.length) {
      parts.push(U().panel("Заметки", '<ul class="ld-notes">' + h.notes.map(function (n) { return "<li>" + esc(n) + "</li>"; }).join("") + "</ul>", { id: "notesPanel" }));
    }
    return parts.join("");
  }

  LD.views = LD.views || {};
  LD.views.check = {
    GATES: GATES,
    render: render,
    verdictTone: verdictTone,
    verdictText: verdictText
  };
})();
