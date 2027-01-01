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
    if (v === "valid") return "подтверждено — цифры подтверждены";
    if (v === "caveats") return "есть оговорки";
    if (v === "invalid") return "не подтверждено — цифры не подтверждены";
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
    return LD.verdictBadge(v);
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
      var avgCi = LD.fmtRCI(g.avg_r_ci95);
      var badges = verdictBadge(g.verdict);
      if (noTrade && g.verdict !== "no_edge") badges += " " + LD.statusBadge("no_trade");
      if (preliminary && g.verdict !== "probation") badges += " " + LD.statusBadge("preliminary", { label: "предварительно" + (n !== null ? " (n=" + fmtNum(n, 0) + ")" : "") });
      if (oosMissing) badges += " " + LD.statusBadge("stale", { label: "нет OOS" });
      return '<tr data-rule="' + esc(g.rule_id || "") + '">' +
        "<td>" + esc(g.setup_name || g.rule_id || "—") + ' <span class="dim mono">' + esc((g.rule_id || "—") + "·v" + (g.rule_version != null ? g.rule_version : "—")) + "</span></td>" +
        "<td>" + esc(LD.pairLabel(g.symbol)) + "</td>" +
        "<td>" + esc(g.tf || "—") + "</td>" +
        '<td class="num-cell">' + (n !== null ? fmtNum(n, 0) : "—") + "</td>" +
        '<td class="num-cell">' + (isNum(g.hit_rate) ? LD.fmtRate(g.hit_rate) + (ci ? ' <span class="dim">(' + ci + ")</span>" : "") : "—") + "</td>" +
        '<td class="num-cell">' + (oosMissing ? '<span class="dim">нет OOS</span>' : LD.fmtRate(g.oos_hit_rate) + ' <span class="dim">(n=' + fmtNum(g.oos_n, 0) + ")</span>" + (isNum(g.oos_avg_r) ? ' <span class="dim">· ' + esc(LD.fmtR(g.oos_avg_r)) + "</span>" : "")) + "</td>" +
        '<td class="num-cell">' + (isNum(g.avg_r) ? LD.rHtml(g.avg_r) + (avgCi ? ' <span class="dim">(' + esc(avgCi) + ")</span>" : "") : "—") + "</td>" +
        '<td class="num-cell">' + (isNum(g.oos_avg_r) ? LD.rHtml(g.oos_avg_r) : '<span class="dim" title="нет данных">—</span>') + "</td>" +
        '<td class="num-cell">' + (expectancy !== null ? LD.rHtml(expectancy) : "—") + "</td>" +
        '<td class="num-cell">' + (isNum(g.max_dd_r) ? LD.rHtml(g.max_dd_r) : '<span class="dim" title="нет данных">—</span>') + "</td>" +
        '<td><span class="badges">' + badges + "</span></td>" +
        '<td class="dim">' + esc(g.caveat || "—") + "</td></tr>";
    }).join("");
    var srcNote = acc && acc.source ? " · источник: " + esc(LD.sourceLabel(acc.source)) : "";
    return '<div class="ld-table-wrap"><table class="ld-table ld-table-track"><thead><tr>' +
      "<th>Сетап</th><th>Инструмент</th><th>ТФ</th><th>n</th><th>Hit rate (95% ДИ)</th><th>OOS (hit · n · avg R)</th>" +
      "<th>Avg R (95% ДИ)</th><th>OOS avg R</th><th>Expectancy после издержек</th><th>Max DD серии</th><th>Статус</th><th>Оговорка</th>" +
      "</tr></thead><tbody>" + rows + "</tbody></table></div>" +
      (acc && acc.generated_at_utc ? '<div class="hint">статистика рассчитана ' + esc(LD.fmtDateTimeMSK(acc.generated_at_utc) + " MSK") + srcNote + "</div>" : "");
  }

  function slicesPanelHtml(state) {
    var acc = state.accuracy || null;
    var groups = acc && Array.isArray(acc.groups) ? acc.groups.filter(Boolean) : [];
    return LD.slicesListHtml(groups);
  }

  function calibrationHtml(honesty) {
    var raw = honesty && honesty.calibration;
    if (raw && !Array.isArray(raw) && typeof raw === "object") raw = [raw];
    var cal = Array.isArray(raw) ? raw.filter(Boolean) : [];
    if (!cal.length) {
      return '<div class="hint">Калибровка: нет данных — сигналы не делятся по заявленной силе.</div>';
    }
    var legacy = cal.some(function (c) { return c && (c.bucket != null || c.claimed_hit_rate != null || c.claimed != null); });
    if (legacy) {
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
    var rows2 = cal.map(function (c) {
      var strong = isNum(c.strong_hit_rate) ? Number(c.strong_hit_rate) : null;
      var weak = isNum(c.weak_hit_rate) ? Number(c.weak_hit_rate) : null;
      var calib = c.calibrated === true ? LD.statusBadge("active", { label: "калибровка есть" })
        : c.calibrated === false ? LD.statusBadge("error", { label: "калибровки нет" })
          : LD.statusBadge("no_stats", { label: "мало данных" });
      var gap = strong !== null && weak !== null ? strong - weak : null;
      var name = [c.rule_id || c.setup_name || "", c.symbol ? LD.pairLabel(c.symbol) : "", c.tf || ""].filter(Boolean).join(" · ") || "—";
      return "<tr><td>" + esc(name) + "</td>" +
        '<td class="num-cell">' + (isNum(c.n) ? fmtNum(c.n, 0) : "—") + "</td>" +
        '<td class="num-cell">' + (isNum(c.strong_n) ? fmtNum(c.strong_n, 0) : "—") + "</td>" +
        '<td class="num-cell">' + (isNum(c.weak_n) ? fmtNum(c.weak_n, 0) : "—") + "</td>" +
        '<td class="num-cell">' + (strong !== null ? LD.fmtRate(strong) : "—") + "</td>" +
        '<td class="num-cell">' + (weak !== null ? LD.fmtRate(weak) : "—") + "</td>" +
        '<td class="num-cell">' + (gap !== null ? '<span class="tone-' + LD.rTone(gap) + '">' + LD.fmtSigned(gap * 100, 0) + " п.п.</span>" : "—") + "</td>" +
        "<td>" + calib + "</td>" +
        '<td class="dim">' + esc(c.note || (isNum(c.threshold) ? "порог силы " + fmtNum(c.threshold, 2) : "—")) + "</td></tr>";
    }).join("");
    return '<div class="ld-table-wrap"><table class="ld-table ld-table-cal"><thead><tr>' +
      "<th>Правило · инструмент · ТФ</th><th>n</th><th>Сильных</th><th>Слабых</th><th>Сильные: hit rate</th><th>Слабые: hit rate</th><th>Δ сильные − слабые</th><th>Калибровка</th><th>Заметка</th>" +
      "</tr></thead><tbody>" + rows2 + "</tbody></table></div>";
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
      (dh.ok && !warns.length ? LD.statusBadge("active", { label: "данные в порядке" })
        : dh.ok ? LD.statusBadge("preliminary", { label: "есть предупреждения" })
          : LD.statusBadge("error", { label: "есть проблемы с данными" })) +
      ' <span class="dim">предупреждений: ' + warns.length + "</span></div>";
    if (!warns.length) return head + '<div class="hint">Пропусков, дублей и устаревших источников не обнаружено.</div>';
    var rows = warns.map(function (w) {
      var sev = w.severity === "fail" ? LD.statusBadge("error", { label: "проблема" }) : LD.statusBadge("preliminary", { label: "предупреждение" });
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
      var badge = st === "pass" || st === "ok" || st === true ? LD.statusBadge("active", { label: "пройден" })
        : st === "fail" || st === false ? LD.statusBadge("error", { label: "не пройден" })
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
      var badge = LD.verdictBadge(st, { rule: true });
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


  /* ---------- Форвард (HOME-14 §4.3) ---------- */
  function fwdStatusBadge(f) {
    var st = LD.forwardStatus(f);
    var stateKey = st.tone === "good" ? "active" : st.tone === "short" ? "error" : "watching";
    var sym = st.tone === "good" ? "●" : st.tone === "short" ? "!" : "○";
    return '<span class="ld-status" data-state="' + stateKey + '" data-tone="' + st.tone + '"><span class="ld-status-sym" aria-hidden="true">' + sym + "</span>" + esc(st.label) + "</span>";
  }

  function sparkline(points) {
    if (!Array.isArray(points) || !points.length) {
      return '<div class="hint">Кривая R появится после первых закрытых сигналов форварда.</div>';
    }
    var W = 600, H = 120, PAD = 10;
    var vals = points.map(function (p) { return p && isNum(p.cum_r) ? Number(p.cum_r) : 0; });
    var lo = Math.min.apply(null, vals.concat([0]));
    var hi = Math.max.apply(null, vals.concat([0]));
    if (hi === lo) hi = lo + 1;
    function x(i) { return PAD + (points.length === 1 ? (W - 2 * PAD) / 2 : i * (W - 2 * PAD) / (points.length - 1)); }
    function y(v) { return PAD + (hi - v) / (hi - lo) * (H - 2 * PAD); }
    var coords = vals.map(function (v, i) { return x(i).toFixed(1) + "," + y(v).toFixed(1); }).join(" ");
    var zeroY = y(0).toFixed(1);
    var last = vals[vals.length - 1];
    var color = last >= 0 ? "var(--good)" : "var(--short)";
    var dots = points.map(function (p, i) {
      var tip = (p.signal_id || "сигнал") + " · " + LD.fmtDateTimeMSK(p.at_utc) + " MSK · R " + LD.fmtR(p.r) + " · итог " + LD.fmtR(p.cum_r);
      return '<circle cx="' + x(i).toFixed(1) + '" cy="' + y(vals[i]).toFixed(1) + '" r="3" fill="' + (vals[i] >= 0 ? "var(--good)" : "var(--short)") + '"><title>' + esc(tip) + "</title></circle>";
    }).join("");
    return '<div class="ld-spark-wrap">' +
      '<svg class="ld-spark" viewBox="0 0 ' + W + " " + H + '" preserveAspectRatio="none" role="img" aria-label="Кривая R форварда: итог ' + esc(LD.fmtR(last)) + '">' +
      '<line x1="' + PAD + '" y1="' + zeroY + '" x2="' + (W - PAD) + '" y2="' + zeroY + '" stroke="var(--line)" stroke-dasharray="4 4" stroke-width="1" />' +
      '<polyline fill="none" stroke="' + color + '" stroke-width="2" points="' + coords + '" vector-effect="non-scaling-stroke" />' +
      dots + "</svg>" +
      '<div class="ld-spark-labels"><span class="dim">макс ' + esc(LD.fmtR(hi)) + '</span><span class="dim">мин ' + esc(LD.fmtR(lo)) + "</span></div></div>";
  }

  function fwdRuleBadge(v) {
    return LD.verdictBadge(v);
  }

  function forwardSection(state) {
    var f = state.forward || null;
    if (state.errorForward && !f) {
      return U().panel("Форвард",
        U().banner({ kind: "error", text: "Не удалось получить данные форварда: " + (state.errorForward.message || "ошибка сети"), action: "retry" }) +
        U().errorBlock({ title: "Не удалось получить данные форварда", hint: state.errorForward.message || "Проверьте соединение с desk_app.", action: "retry" }),
        { id: "forward", cls: "panel-forward" });
    }
    if (!f) return "";
    var st = LD.forwardStatus(f);
    var sample = f.sample || {};
    var summary = f.summary || {};
    var status = f.status || {};
    var rules = Array.isArray(f.by_rule) ? f.by_rule.filter(Boolean) : [];
    var open = Array.isArray(f.open_positions) ? f.open_positions.filter(Boolean) : [];
    var vs = Array.isArray(f.vs_backtest) ? f.vs_backtest.filter(Boolean) : [];
    var curve = f.equity_curve || {};
    var daily = Array.isArray(f.daily_reports) ? f.daily_reports.filter(Boolean) : [];
    var caveats = Array.isArray(f.caveats) ? f.caveats.filter(Boolean) : [];
    var n = isNum(summary.n) ? Number(summary.n) : (isNum(sample.n_closed) ? Number(sample.n_closed) : 0);
    var nSignals = isNum(sample.n_signals) ? Number(sample.n_signals) : 0;
    var preliminary = f.preliminary === true || (isNum(sample.days) && Number(sample.days) < 30) || n < 30;

    var sampleLine = "выборка ещё не начата";
    if (sample.started_at_utc) {
      sampleLine = "выборка с " + LD.fmtDateMSK(sample.started_at_utc) + " · " + (isNum(sample.days) ? sample.days + " дн" : "—");
    }
    if (status.last_tick_utc) sampleLine += " · последний тик " + LD.fmtTimeMSK(status.last_tick_utc) + " MSK";
    else sampleLine += " · тиков ещё не было";

    var head = '<div class="ld-fwd-head">' +
      '<div class="ld-fwd-title"><span class="panel-title">Форвард</span> ' + fwdStatusBadge(f) +
      (preliminary ? " " + LD.statusBadge("preliminary", { label: "предварительно" }) : "") + "</div>" +
      '<div class="dim ld-fwd-sample">' + esc(sampleLine) + "</div>" +
      "</div>";

    var body = "";
    if (st.tone === "short") {
      body += U().banner({
        kind: "warn",
        text: "Форвард не отвечает: последний успешный тик " + (status.last_tick_utc ? LD.fmtDateTimeMSK(status.last_tick_utc) + " MSK" : "неизвестно") +
          ". Проверьте, что desk_app запущен с LD_DESK_FORWARD=1, или запустите python -m liquidity_desk.desk.forward --loop." +
          (status.last_error ? " Последняя ошибка: " + status.last_error : "")
      });
    }

    if (n === 0 && nSignals === 0 && open.length === 0) {
      body += U().empty({
        title: "Форвард запущен, сигналов пока нет.",
        hint: "Первый сигнал появится после закрытия бара, на котором сработает правило."
      });
      if (caveats.length) body += '<ul class="ld-notes">' + caveats.map(function (c) { return "<li>" + esc(c) + "</li>"; }).join("") + "</ul>";
      return U().panel("", head + body, { id: "forward", cls: "panel-forward" });
    }

    var hitCi = LD.fmtCI(summary.hit_rate_ci);
    var tiles = '<div class="ld-kpi-strip-auto ld-fwd-kpi">' +
      U().kpiTile({ label: "Сигналов", value: isNum(sample.n_signals) ? fmtNum(sample.n_signals, 0) : (isNum(summary.n) ? fmtNum(summary.n, 0) : "—"), hint: "открыто: " + (isNum(sample.n_open) ? fmtNum(sample.n_open, 0) : "—") + " · live " + (isNum(sample.n_live) ? fmtNum(sample.n_live, 0) : "—") + " · late " + (isNum(sample.n_late) ? fmtNum(sample.n_late, 0) : "—") }) +
      U().kpiTile({ label: "Закрыто", value: isNum(sample.n_closed) ? fmtNum(sample.n_closed, 0) : (isNum(summary.n) ? fmtNum(summary.n, 0) : "—"), hint: isNum(sample.days) ? sample.days + " дн выборки" : "—" }) +
      U().kpiTile({ label: "Hit rate", value: isNum(summary.hit_rate) ? LD.fmtRate(summary.hit_rate) : "—", hint: isNum(summary.hit_rate) ? (hitCi ? "95% ДИ " + hitCi : "95% ДИ нет данных") : "нет данных", tone: isNum(summary.hit_rate) ? "mut" : "mut" }) +
      U().kpiTile({ label: "Avg R", html: isNum(summary.avg_r) ? LD.rHtml(summary.avg_r) : "—", hint: isNum(summary.avg_r) ? "после издержек" : "нет данных" }) +
      U().kpiTile({ label: "Сумма R", html: isNum(summary.sum_r) ? LD.rHtml(summary.sum_r) : "—", hint: isNum(summary.sum_r) ? "закрытые сигналы" : "нет данных" }) +
      U().kpiTile({ label: "Max DD серии", html: isNum(summary.max_dd_r) ? LD.rHtml(summary.max_dd_r) : "—", hint: isNum(summary.max_dd_r) ? "по кривой R" : "нет данных" }) +
      U().kpiTile({ label: "Серия промахов", value: isNum(summary.max_losing_streak) ? fmtNum(summary.max_losing_streak, 0) : "—", hint: isNum(summary.max_losing_streak) ? "макс. подряд" : "нет данных" }) +
      "</div>";
    body += tiles;

    body += '<div class="ld-fwd-block"><div class="ld-sec-label">Кривая R</div>' + sparkline(curve.points) +
      '<div class="hint">кривая R по закрытым сигналам, ' + (summary.costs_measured === true ? "издержки измеренные" : "издержки оценочные" + (isNum(status.cost_r) ? "" : "")) + "</div></div>";

    if (rules.length) {
      body += '<div class="ld-fwd-block"><div class="ld-sec-label">По правилу × инструменту</div>' +
        '<div class="ld-table-wrap"><table class="ld-table ld-table-fwd-rules"><thead><tr>' +
        "<th>Правило</th><th>Инструмент</th><th>ТФ</th><th>n</th><th>Открыто</th><th>Hit rate</th><th>Avg R</th><th>Вердикт</th><th>Оговорка</th>" +
        "</tr></thead><tbody>" +
        rules.map(function (r) {
          var rn = isNum(r.n) ? Number(r.n) : null;
          var noTrade = isNum(r.avg_r) && Number(r.avg_r) <= 0;
          var badges = fwdRuleBadge(r.verdict);
          if (rn !== null && rn < 30) badges += " " + LD.statusBadge("preliminary", { label: "предварительно" });
          if (noTrade) badges += " " + LD.statusBadge("no_trade");
          return "<tr><td>" + esc(r.rule_id || "—") + (r.rule_version != null ? ' <span class="dim mono">v' + esc(r.rule_version) + "</span>" : "") + "</td>" +
            "<td>" + esc(LD.pairLabel(r.symbol)) + "</td><td>" + esc(r.tf || "—") + "</td>" +
            '<td class="num-cell">' + (rn !== null ? fmtNum(rn, 0) : "—") + "</td>" +
            '<td class="num-cell">' + (isNum(r.open) ? fmtNum(r.open, 0) : "—") + "</td>" +
            '<td class="num-cell">' + (isNum(r.hit_rate) ? LD.fmtRate(r.hit_rate) : "—") + "</td>" +
            '<td class="num-cell">' + (isNum(r.avg_r) ? LD.rHtml(r.avg_r) : "—") + "</td>" +
            '<td><span class="badges">' + badges + "</span></td>" +
            '<td class="dim">' + esc(r.caveat || "—") + "</td></tr>";
        }).join("") + "</tbody></table></div></div>";
    } else {
      body += '<div class="ld-fwd-block"><div class="ld-sec-label">По правилу × инструменту</div><div class="hint">Форвард запущен, сигналов пока нет. Первый сигнал появится после закрытия бара, на котором сработает правило.</div></div>';
    }

    body += '<div class="ld-fwd-block"><div class="ld-sec-label">Открытые позиции</div>' +
      (open.length
        ? '<div class="ld-table-wrap"><table class="ld-table ld-table-fwd-open"><thead><tr>' +
          "<th>Инструмент</th><th>Правило</th><th>Направление</th><th>Known at (MSK)</th><th>Вход</th><th>Стоп</th><th>Цель</th><th>MFE / MAE</th><th>Баров</th>" +
          "</tr></thead><tbody>" +
          open.map(function (p) {
            var pr = LD.defaultPrecision(p.symbol);
            var e = p.entry && isNum(p.entry.price) ? Number(p.entry.price) : null;
            var s = p.invalidation && isNum(p.invalidation.price) ? Number(p.invalidation.price) : null;
            var t = Array.isArray(p.targets) && p.targets[0] && isNum(p.targets[0].price) ? p.targets[0] : null;
            var dir = p.direction === "long" ? "good" : p.direction === "short" ? "short" : "mut";
            return "<tr><td>" + esc(LD.pairLabel(p.symbol)) + "</td><td>" + esc(p.rule_id || "—") + "</td>" +
              '<td><span class="tone-' + dir + '">' + esc(LD.dirText(p)) + (LD.dirGlyph(p) ? " " + LD.dirGlyph(p) : "") + "</span></td>" +
              '<td class="num-cell">' + esc(LD.fmtDateTimeMSK(p.known_at_utc)) + "</td>" +
              '<td class="num-cell">' + esc(LD.fmtPrice(e, pr)) + "</td>" +
              '<td class="num-cell">' + esc(LD.fmtPrice(s, pr)) + "</td>" +
              '<td class="num-cell">' + (t ? esc(LD.fmtPrice(t.price, pr)) + (isNum(t.r) ? ' <span class="dim">(' + esc(LD.fmtR(t.r)) + ")</span>" : "") : "—") + "</td>" +
              '<td class="num-cell">' + esc(LD.fmtR(p.mfe_r) + " / " + LD.fmtR(p.mae_r)) + "</td>" +
              '<td class="num-cell">' + (isNum(p.bars_open) ? fmtNum(p.bars_open, 0) : "—") + "</td></tr>";
          }).join("") + "</tbody></table></div>"
        : '<div class="hint">Открытых позиций нет.</div>') + "</div>";

    if (vs.length) {
      body += '<div class="ld-fwd-block"><div class="ld-sec-label">Сравнение с бэктестом</div>' +
        '<div class="ld-table-wrap"><table class="ld-table ld-table-fwd-vs"><thead><tr>' +
        "<th>Правило</th><th>Форвард (n · hit · avg R)</th><th>Бэктест OOS (n · hit · avg R)</th><th>Примечание</th>" +
        "</tr></thead><tbody>" +
        vs.map(function (v) {
          var fw = v.forward || {}, bt = v.backtest || {};
          return "<tr><td>" + esc(v.rule_id || "—") + ' <span class="dim">' + esc(LD.pairLabel(v.symbol)) + "</span></td>" +
            '<td class="num-cell">' + (isNum(fw.n) ? fmtNum(fw.n, 0) : "—") + " · " + (isNum(fw.hit_rate) ? LD.fmtRate(fw.hit_rate) : "—") + " · " + (isNum(fw.avg_r) ? LD.fmtR(fw.avg_r) : "—") + "</td>" +
            '<td class="num-cell">' + (isNum(bt.n) ? fmtNum(bt.n, 0) : "—") + " · " + (isNum(bt.hit_rate) ? LD.fmtRate(bt.hit_rate) : "—") + " · " + (isNum(bt.avg_r) ? LD.fmtR(bt.avg_r) : "—") +
            (bt.period ? ' <span class="dim">(' + esc(bt.period) + ")</span>" : "") + "</td>" +
            '<td class="dim">' + esc(v.diff_note || "—") + "</td></tr>";
        }).join("") + "</tbody></table></div>" +
        '<div class="hint">Форвард — не доказательство края; при малой выборке сравнение предварительное.</div></div>';
    }

    if (daily.length) {
      var dRows = daily.slice(0, 14).map(function (d) {
        return "<tr><td>" + esc(d.msk_date || d.date_utc || "—") + "</td>" +
          '<td class="num-cell">' + (isNum(d.signals_created) ? fmtNum(d.signals_created, 0) : "—") + "</td>" +
          '<td class="num-cell">' + (isNum(d.closed) ? fmtNum(d.closed, 0) : "—") + "</td>" +
          '<td class="num-cell">' + (isNum(d.hit_rate) ? LD.fmtRate(d.hit_rate) : "—") + "</td>" +
          '<td class="num-cell">' + (isNum(d.avg_r) ? LD.rHtml(d.avg_r) : "—") + "</td>" +
          '<td class="num-cell">' + (isNum(d.open) ? fmtNum(d.open, 0) : "—") + "</td>" +
          '<td class="num-cell">' + (isNum(d.late) ? fmtNum(d.late, 0) : "—") + "</td></tr>";
      }).join("");
      body += '<details class="ld-details ld-fwd-daily"><summary>Дневные отчёты (' + daily.length + ")</summary>" +
        '<div class="ld-table-wrap"><table class="ld-table"><thead><tr><th>Дата (MSK)</th><th>Создано</th><th>Закрыто</th><th>Hit rate</th><th>Avg R</th><th>Открыто</th><th>Late</th></tr></thead><tbody>' +
        dRows + "</tbody></table></div></details>";
    }

    if (caveats.length) {
      body += '<div class="ld-fwd-block ld-fwd-caveats"><div class="ld-sec-label">Оговорки</div><ul class="ld-notes">' +
        caveats.map(function (c) { return "<li>" + esc(c) + "</li>"; }).join("") + "</ul></div>";
    }
    return U().panel("", head + body, { id: "forward", cls: "panel-forward" });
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
    parts.push(forwardSection(state));
    var slices = slicesPanelHtml(state);
    if (slices) parts.push(U().panel("Где правило работает", slices, { id: "slicesPanel" }));
    parts.push(U().panel("Track record сетапов (бэктест)", trackRecordHtml(state), { id: "trackPanel" }));
    parts.push(U().panel("Калибровка", calibrationHtml(h), { id: "calPanel" }));
    parts.push(U().panel("Paper vs бэктест", paperVsBacktestHtml(h), { id: "paperPanel" }));
    parts.push(U().panel("Здоровье данных", dataHealthHtml(h), { id: "healthPanel" }));
    parts.push(U().panel("Чувствительность к издержкам", costHtml(h), { id: "costPanel" }));
    parts.push(U().panel("Гейты", gatesHtml(h), { id: "gatesPanel" }));
    parts.push(U().panel("Правила (rulebook, бэктест)", rulebookHtml(state), { id: "rulesPanel" }));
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
    verdictText: verdictText,
    forwardSection: forwardSection,
    sparkline: sparkline
  };
})();
