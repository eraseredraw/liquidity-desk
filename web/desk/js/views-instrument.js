/* liquidity-desk SPA — screen «Инструмент» (#/instrument/<SYMBOL>). */
(function () {
  var root = typeof window !== "undefined" ? window : globalThis;
  var LD = (root.LD = root.LD || {});
  var esc = LD.esc, isNum = LD.isNum, fmtPrice = LD.fmtPrice, fmtNum = LD.fmtNum;
  var U = function () { return LD.ui; };
  var TFS = ["5m", "15m", "1h", "4h", "1d"];

  function pickPlanSignal(data) {
    var signals = data && Array.isArray(data.signals) ? data.signals.filter(Boolean) : [];
    var order = ["triggered", "active", "armed", "watching"];
    for (var i = 0; i < order.length; i++) {
      for (var j = 0; j < signals.length; j++) {
        if (signals[j].status === order[i]) return signals[j];
      }
    }
    return signals.length ? signals[0] : null;
  }

  function findAccuracyGroup(accuracy, sig) {
    if (!accuracy || !Array.isArray(accuracy.groups) || !sig) return null;
    for (var i = 0; i < accuracy.groups.length; i++) {
      var g = accuracy.groups[i];
      if (!g) continue;
      if (g.rule_id === sig.rule_id && g.symbol === sig.symbol && (!sig.tf || g.tf === sig.tf) &&
        (!g.rule_version || !sig.rule_version || String(g.rule_version) === String(sig.rule_version))) return g;
    }
    return null;
  }

  function barTimeSec(b) {
    if (!b) return null;
    if (typeof b.time === "number" && isFinite(b.time)) return b.time > 1e12 ? Math.floor(b.time / 1000) : b.time;
    var t = Date.parse(b.time);
    return isFinite(t) ? Math.floor(t / 1000) : null;
  }

  function validBars(data) {
    var raw = data && data.candles && Array.isArray(data.candles.bars) ? data.candles.bars : [];
    var seen = {}, out = [];
    raw.forEach(function (b) {
      if (!b) return;
      var t = barTimeSec(b);
      var o = Number(b.open), h = Number(b.high), l = Number(b.low), c = Number(b.close);
      if (t === null || !isFinite(o) || !isFinite(h) || !isFinite(l) || !isFinite(c)) return;
      if (o <= 0 || h <= 0 || l <= 0 || c <= 0 || h < l) return;
      if (seen[t]) return;
      seen[t] = 1;
      out.push({ time: t, open: o, high: h, low: l, close: c, volume: isNum(b.volume) && Number(b.volume) > 0 ? Number(b.volume) : null });
    });
    out.sort(function (a, b) { return a.time - b.time; });
    return out;
  }

  function chartModel(data, planSig) {
    var bars = validBars(data);
    var precision = data && isNum(data.precision) ? Number(data.precision) : LD.defaultPrecision(data && data.symbol);
    var lines = [];
    var dir = planSig ? LD.signalDirection(planSig) : null;
    var showPlan = planSig && (planSig.status === "triggered" || planSig.status === "active" || planSig.status === "armed");
    if (showPlan) {
      var e = LD.entryPrice(planSig), s = LD.stopPrice(planSig);
      if (e !== null) lines.push({ price: e, title: "вход " + fmtPrice(e, precision), tone: "dom", dashed: false });
      if (s !== null) lines.push({ price: s, title: "стоп " + fmtPrice(s, precision), tone: "short", dashed: false });
      LD.targetsOf(planSig).forEach(function (t) {
        lines.push({ price: Number(t.price), title: (t.label || "цель") + " " + fmtPrice(t.price, precision), tone: "good", dashed: true });
      });
    }
    var levels = data && data.levels ? data.levels : {};
    var usedPrices = lines.map(function (l) { return l.price; });
    function addLevel(lv, prefix) {
      if (!lv || !isNum(lv.price)) return;
      var price = Number(lv.price);
      if (usedPrices.some(function (p) { return Math.abs(p - price) < 1e-9; })) return;
      usedPrices.push(price);
      lines.push({ price: price, title: prefix + " " + fmtPrice(price, precision) + (lv.label ? " · " + lv.label : ""), tone: "mut", dashed: true });
    }
    (Array.isArray(levels.up) ? levels.up.slice(0, 2) : []).forEach(function (lv) { addLevel(lv, "сопротивление"); });
    (Array.isArray(levels.down) ? levels.down.slice(0, 2) : []).forEach(function (lv) { addLevel(lv, "поддержка"); });

    var markers = [];
    var signals = data && Array.isArray(data.signals) ? data.signals : [];
    signals.forEach(function (sig) {
      if (!sig) return;
      var ts = barTimeSec({ time: sig.known_at_utc || sig.created_at_utc });
      if (ts === null) return;
      var d = LD.signalDirection(sig);
      markers.push({
        time: ts,
        position: d === "long" ? "belowBar" : "aboveBar",
        shape: d === "long" ? "arrowUp" : "arrowDown",
        tone: d === "long" ? "good" : d === "short" ? "short" : "mut",
        text: LD.dirText(sig) + " · " + LD.fmtTimeMSK(sig.known_at_utc || sig.created_at_utc)
      });
    });
    markers.sort(function (a, b) { return a.time - b.time; });

    var zones = (data && Array.isArray(data.zones) ? data.zones : []).filter(function (z) {
      return z && isNum(z.from) && isNum(z.to);
    }).map(function (z) {
      return { kind: z.kind || "zone", direction: z.direction || null, from: Number(z.from), to: Number(z.to), label: z.label || "" };
    });

    return { bars: bars, lines: lines, markers: markers, zones: zones, precision: precision, tf: data && data.candles ? data.candles.tf : null, dir: dir };
  }

  function headerHtml(state) {
    var data = state.data || {};
    var pr = isNum(data.precision) ? Number(data.precision) : LD.defaultPrecision(data.symbol);
    var plan = pickPlanSignal(data);
    var fresh = data.freshness || {};
    var stale = fresh.stale === true || (isNum(fresh.age_sec) && Number(fresh.age_sec) > (isNum(state.staleSec) ? state.staleSec : 300));
    var change = data.change_24h_pct;
    var tf = data.candles && data.candles.tf ? data.candles.tf : null;
    var tfs = TFS.slice();
    if (tf && tfs.indexOf(tf) === -1) tfs.push(tf);
    var tfChips = tfs.map(function (t) {
      var on = t === tf;
      return '<span class="ld-chip' + (on ? " on" : " disabled") + '"' + (on ? "" : ' title="Таймфрейм задаётся сервером"') + ">" + esc(t) + "</span>";
    }).join("");
    return '<div class="ld-inst-head">' +
      '<div class="ld-inst-title">' +
      '<div class="ld-inst-name"><h1>' + esc(LD.pairLabel(data.symbol)) + '</h1><span class="sym-class">' + esc(LD.instrumentClass(data.symbol)) + "</span>" +
      (plan ? " " + LD.statusBadge(plan.status) + " " + LD.verdictBadges(plan) : "") + "</div>" +
      '<div class="ld-inst-price"><span class="num' + (stale ? " is-stale" : "") + '">' + esc(fmtPrice(data.price, pr)) + "</span> " +
      (isNum(change)
        ? '<span class="num tone-' + LD.rTone(change) + '">' + LD.arrow(change) + " " + esc(LD.fmtPct(change, 2)) + "</span>"
        : '<span class="dim">—</span>') +
      (stale ? " " + LD.statusBadge("stale") : "") + "</div>" +
      '<div class="ld-inst-fresh dim">обновлено ' + esc(fresh.last_bar_utc ? LD.fmtTimeSecMSK(fresh.last_bar_utc) + " MSK" : "—") +
      " · " + esc(isNum(fresh.age_sec) ? LD.fmtAge(fresh.age_sec) : "нет данных") +
      (fresh.provider ? " · " + esc(fresh.provider) : "") + "</div>" +
      "</div>" +
      '<div class="ld-inst-actions">' +
      '<a class="btn" href="#/now">' + esc(LD.t("btn.backNow")) + "</a>" +
      '<span class="ld-tf-chips" role="group" aria-label="Таймфрейм">' + tfChips + "</span>" +
      '<button class="btn" type="button" data-action="refresh">' + esc(LD.t("btn.refresh")) + "</button>" +
      "</div></div>";
  }

  function legendHtml() {
    return '<div class="ld-chart-legend" aria-label="Легенда графика">' +
      '<span class="lg"><i class="sw tone-good"></i>рост</span>' +
      '<span class="lg"><i class="sw tone-short"></i>падение</span>' +
      '<span class="lg"><i class="sw tone-mut"></i>объём</span>' +
      '<span class="lg"><i class="ln tone-dom"></i>вход</span>' +
      '<span class="lg"><i class="ln tone-short"></i>стоп</span>' +
      '<span class="lg"><i class="ln dashed tone-good"></i>цели</span>' +
      '<span class="lg"><i class="ln dashed tone-mut"></i>уровни</span>' +
      '<span class="lg"><i class="mk tone-good">▲</i>LONG / <i class="mk tone-short">▼</i>SHORT</span>' +
      "</div>";
  }

  function barsTableHtml(data) {
    var bars = validBars(data);
    if (!bars.length) return '<div class="hint">Нет баров для таблицы.</div>';
    var pr = isNum(data.precision) ? Number(data.precision) : LD.defaultPrecision(data.symbol);
    var last = bars.slice(-20);
    var rows = last.map(function (b) {
      return "<tr><td>" + esc(LD.fmtDateTimeMSK(new Date(b.time * 1000).toISOString()) + " MSK") + "</td>" +
        '<td class="num-cell">' + esc(fmtPrice(b.open, pr)) + "</td>" +
        '<td class="num-cell">' + esc(fmtPrice(b.high, pr)) + "</td>" +
        '<td class="num-cell">' + esc(fmtPrice(b.low, pr)) + "</td>" +
        '<td class="num-cell">' + esc(fmtPrice(b.close, pr)) + "</td>" +
        '<td class="num-cell">' + esc(b.volume !== null ? fmtNum(b.volume, 0) : "—") + "</td></tr>";
    }).join("");
    return '<div class="ld-table-wrap"><table class="ld-table ld-table-bars"><thead><tr>' +
      "<th>Время</th><th>Open</th><th>High</th><th>Low</th><th>Close</th><th>Объём</th></tr></thead>" +
      "<tbody>" + rows + "</tbody></table></div>";
  }

  function chartPanelHtml(state) {
    var data = state.data || {};
    var bars = validBars(data);
    var aria = "График " + LD.pairLabel(data.symbol) + (data.candles && data.candles.tf ? ", " + data.candles.tf : "");
    if (bars.length) {
      var last = bars[bars.length - 1];
      aria += ", последний бар " + LD.fmtDateTimeMSK(new Date(last.time * 1000).toISOString()) + " MSK: open " +
        fmtPrice(last.open, data.precision) + ", high " + fmtPrice(last.high, data.precision) + ", low " +
        fmtPrice(last.low, data.precision) + ", close " + fmtPrice(last.close, data.precision);
    }
    var body;
    if (state.chartError) {
      body = '<div class="ld-chart-error" role="alert"><div class="ld-error-title">График не загрузился: ' + esc(state.chartError) + "</div>" +
        '<div class="ld-empty-actions"><button class="btn btn-primary" type="button" data-action="retry-chart">' + esc(LD.t("btn.retry")) + "</button></div></div>";
    } else if (!bars.length) {
      body = U().empty({ title: "Нет данных для графика.", hint: "Свечи по инструменту не получены — план и статистика ниже остаются доступны." });
    } else {
      body = '<div class="ld-chart" id="chart" role="img" aria-label="' + esc(aria) + '"></div>' + legendHtml();
    }
    var details = '<details class="ld-details ld-chart-data"><summary>Данные таблицей</summary>' + barsTableHtml(data) + "</details>";
    return U().panel("График", body + details, { cls: "panel-chart", id: "chartPanel" });
  }

  function planPanelHtml(state) {
    var data = state.data || {};
    var pr = isNum(data.precision) ? Number(data.precision) : LD.defaultPrecision(data.symbol);
    var sig = pickPlanSignal(data);
    if (!sig) {
      return U().panel("План", U().empty({
        title: "По этому инструменту ещё нет сигналов и статистики.",
        hint: "Деск следит за уровнями; первый сигнал появится, когда условие сетапа сработает."
      }), { cls: "panel-plan", id: "planPanel" });
    }
    var st = LD.statsOf(sig);
    var v = LD.signalVerdict(sig);
    var html = '<div class="ld-brief">';
    var status = sig.status;
    if (status === "triggered" || status === "active") {
      var dirCls = LD.signalDirection(sig) === "long" ? "good" : "short";
      html += '<div class="ld-plan-verdict tone-' + dirCls + '">' + esc(LD.dirText(sig)) + " · " + esc(sig.setup_name || sig.rule_id || "сетап") +
        " · " + esc(sig.tf || "—") + "</div>";
    } else if (status === "armed") {
      var zone = sig.entry && Array.isArray(sig.entry.zone) && sig.entry.zone.length === 2
        ? fmtPrice(sig.entry.zone[0], pr) + "–" + fmtPrice(sig.entry.zone[1], pr) : fmtPrice(LD.entryPrice(sig), pr);
      html += '<div class="ld-plan-verdict tone-acc">Готовься: цена подходит к зоне ' + esc(zone) + ".</div>" +
        '<p class="ld-text">Условие входа: ' + esc(sig.rationale && sig.rationale.rule_summary ? sig.rationale.rule_summary : "срабатывание условия сетапа на закрытии бара") + ".</p>" +
        '<div class="ld-badges">' + LD.statusBadge("armed") + '<span class="ld-status" data-state="watching" data-tone="neutral"><span class="ld-status-sym" aria-hidden="true">○</span>не вход</span></div>';
    } else if (v === "no_trade") {
      html += '<div class="ld-plan-verdict tone-short">Не торговать: у сетапа нет подтверждённого края' +
        (st && isNum(st.avg_r) ? " (expectancy " + esc(LD.fmtR(st.avg_r)) + " после издержек, n=" + esc(fmtNum(st.n, 0)) + ")." : ".") + "</div>" +
        '<div class="ld-badges">' + LD.statusBadge("no_trade") + "</div>";
    } else if (v === "no_stats") {
      html += '<div class="ld-plan-verdict tone-mut">Нет статистики: выборка ещё не набрана.</div>' +
        '<div class="ld-badges">' + LD.statusBadge("no_stats") + "</div>";
    } else {
      var up = data.levels && Array.isArray(data.levels.up) ? data.levels.up[0] : null;
      html += '<div class="ld-plan-verdict tone-mut">Наблюдение. Условия ещё не назрели' +
        (up && isNum(up.price) ? ": ближайший уровень " + esc(fmtPrice(up.price, pr)) +
          (isNum(up.dist_pct) ? " (" + esc(LD.fmtPct(up.dist_pct, 2)) : "") +
          (isNum(up.dist_atr) ? " / " + esc(fmtNum(up.dist_atr, 1)) + " ATR)" : ")") : ".") + "</div>" +
        (v === "preliminary" ? '<div class="ld-badges">' + LD.verdictBadges(sig) + "</div>" : "");
    }

    var e = LD.entryPrice(sig), s = LD.stopPrice(sig), rr = LD.signalRR(sig);
    var zoneText = sig.entry && Array.isArray(sig.entry.zone) && sig.entry.zone.length === 2
      ? " (зона " + fmtPrice(sig.entry.zone[0], pr) + "–" + fmtPrice(sig.entry.zone[1], pr) + ")" : "";
    var stopPct = (e !== null && s !== null && e !== 0) ? (s - e) / e * 100 : null;
    html += '<div class="ld-kv-grid">' +
      U().kv("Вход", esc(fmtPrice(e, pr)) + esc(zoneText)) +
      U().kv("Инвалидация", esc(fmtPrice(s, pr)) + (isNum(stopPct) ? ' <span class="unit">' + esc(LD.fmtPct(stopPct, 2)) + "</span>" : "") +
        (sig.invalidation && sig.invalidation.reason ? ' <span class="unit">' + esc(sig.invalidation.reason) + "</span>" : "")) +
      U().kv("Цели", esc(LD.targetSummary(sig, pr))) +
      U().kv("R:R", isNum(rr) ? esc(fmtNum(rr, 2)) : "—") +
      "</div>";

    if (state.risk && state.risk.account && isNum(state.risk.account.equity) && isNum(state.risk.account.risk_per_trade_pct) && e !== null && s !== null && e !== s) {
      var calc = LD.positionSize({
        equity: state.risk.account.equity, riskPct: state.risk.account.risk_per_trade_pct,
        entry: e, stop: s
      });
      if (calc.ok) {
        html += '<div class="ld-size-line">Размер: <span class="num">' + esc(fmtNum(calc.size, 4)) + " " + esc(String(sig.symbol || "").slice(0, 3)) +
          '</span> при риске <span class="num">' + esc(fmtNum(state.risk.account.risk_per_trade_pct, 2)) + '%</span> (' +
          esc(LD.fmtNum(calc.riskUsd, 2)) + " " + esc(state.risk.account.currency || "USD") + ') · <a href="#/risk">калькулятор →</a> <span class="dim">(без мин. лота; лот 0.01 — в плане ниже)</span></div>';
      }
    }
    html += '<div class="ld-brief-invalidate"><span class="ld-sec-label">Что отменит</span> ' + esc(LD.invalidationText(sig)) + "</div>";
    if (LD.plan && LD.plan.blockHtml) html += LD.plan.blockHtml(sig, state, { diary: true });
    html += '<div class="ld-plan-actions"><a class="btn" href="#/journal">Открыть в журнале</a></div>';
    html += "</div>";
    return U().panel("План", html, { cls: "panel-plan", id: "planPanel", aside: LD.statusBadge(status) + " " + LD.sourceBadge(sig) + " " + LD.verdictBadges(sig) });
  }

  function statsPanelHtml(state) {
    var data = state.data || {};
    var sig = pickPlanSignal(data);
    var st = LD.statsOf(sig);
    if (!sig || !st || !isNum(st.n) || Number(st.n) <= 0) {
      return U().panel("Статистика сетапа (бэктест)", U().empty({
        title: "Статистика появится после первых 30 закрытых сигналов этого сетапа.",
        hint: "Пока выборки нет, сигнал не считается подтверждённым."
      }), { cls: "panel-stats", id: "statsPanel" });
    }
    var g = findAccuracyGroup(state.accuracy, sig);
    var v = LD.signalVerdict(sig);
    var ci = LD.fmtCI(st.hit_rate_ci);
    var rows = [
      ["n", fmtNum(st.n, 0)],
      ["Hit rate", isNum(st.hit_rate) ? LD.fmtRate(st.hit_rate) + (ci ? " (95% ДИ " + ci + ")" : "") : "—"],
      ["OOS hit", isNum(st.oos_hit_rate) ? LD.fmtRate(st.oos_hit_rate) + (g && isNum(g.oos_n) ? " (n=" + fmtNum(g.oos_n, 0) + ")" : "") : "нет OOS"],
      ["Avg R", isNum(st.avg_r) ? LD.fmtR(st.avg_r) + (g && LD.fmtRCI(g.avg_r_ci95) ? " (95% ДИ " + LD.fmtRCI(g.avg_r_ci95) + ")" : "") : "—"],
      ["OOS avg R", g && isNum(g.oos_avg_r) ? LD.fmtR(g.oos_avg_r) : "нет OOS"],
      ["Среднее время до цели", g && isNum(g.avg_time_to_target_bars) ? fmtNum(g.avg_time_to_target_bars, 0) + " бар." : "—"],
      ["Доля ложных", g && isNum(g.false_rate) ? LD.fmtRate(g.false_rate) : "—"],
      ["Макс. серия промахов", g && isNum(g.max_losing_streak) ? fmtNum(g.max_losing_streak, 0) : "—"]
    ];
    var body = '<table class="ld-table ld-table-kv"><tbody>' + rows.map(function (r) {
      return '<tr><th scope="row">' + esc(r[0]) + '</th><td class="num-cell">' + esc(r[1]) + "</td></tr>";
    }).join("") + "</tbody></table>";
    if (v !== "ok") {
      body += '<div class="ld-badges ld-stats-badges">' + LD.verdictBadges(sig) +
        (st.caveat ? '<div class="hint">' + esc(st.caveat) + "</div>" : "") + "</div>";
    } else if (st.caveat) {
      body += '<div class="hint">' + esc(st.caveat) + "</div>";
    }
    var slices = LD.slicesHtml(g);
    if (slices) {
      body += '<div class="ld-slices-block"><span class="ld-sec-label">Где работает</span>' + slices +
        '<div class="hint">Волатильность — тертили ATR/цены внутри группы; при n &lt; 10 — «мало данных».</div></div>';
    }
    if (v === "no_trade") {
      body += U().banner({ kind: "warn", text: "Не торговать: expectancy ≤ 0 после издержек." });
    }
    return U().panel("Статистика сетапа (бэктест)", body, { cls: "panel-stats", id: "statsPanel" });
  }

  function whyPanelHtml(state) {
    var data = state.data || {};
    var sig = pickPlanSignal(data);
    var body;
    if (!sig) {
      body = '<div class="hint">Обоснование не рассчитано: нет активного сигнала или не хватает данных.</div>';
    } else {
      body = U().rationaleHtml(sig);
      var st = LD.statsOf(sig);
      if (st) {
        body += '<div class="ld-why-base"><span class="ld-sec-label">База</span> <span class="num">' + esc(LD.statsLine(st)) + "</span> · " +
          '<a href="#statsPanel" data-scroll-to="statsPanel">к статистике ↑</a></div>';
      }
    }
    return U().panel("Почему", body, { cls: "panel-why", id: "whyPanel" });
  }

  function contextPanelHtml(state) {
    var data = state.data || {};
    var reg = data.regime || {};
    var ms = data.microstructure || {};
    var fresh = data.freshness || {};
    var extra = [
      ["Режим рынка", (reg.trend != null ? String(reg.trend) : "—") + " · " + (reg.volatility != null ? String(reg.volatility) : "—")],
      ["ATR-перцентиль (режим)", isNum(reg.atr_pctile) ? fmtNum(reg.atr_pctile, 0) : "—"],
      ["Объём vs среднее", isNum(ms.volume_vs_avg) ? fmtNum(ms.volume_vs_avg, 2) + "×" : "нет данных"],
      ["Kill zone", data.kill_zone != null ? String(data.kill_zone) : "нет"],
      ["Провайдер", fresh.provider != null ? String(fresh.provider) : "—"],
      ["Последний бар", fresh.last_bar_utc ? LD.fmtDateTimeMSK(fresh.last_bar_utc) + " MSK" : "—"],
      ["Свежесть", isNum(fresh.age_sec) ? LD.fmtAge(fresh.age_sec) : "нет данных"]
    ];
    var base = U().contextKv({
      session: data.session, htf_bias: data.htf_bias, atr_pctile: reg.atr_pctile,
      spread_bps: ms.spread_bps, funding_pct: ms.funding_pct, oi_change_pct: ms.oi_change_pct,
      next_event: (pickPlanSignal(data) && pickPlanSignal(data).context) ? pickPlanSignal(data).context.next_event : null
    }, extra);
    var notes = Array.isArray(data.context_notes) && data.context_notes.length
      ? '<ul class="ld-notes">' + data.context_notes.map(function (n) { return "<li>" + esc(n) + "</li>"; }).join("") + "</ul>"
      : "";
    var levelsHtml = "";
    var lv = data.levels || {};
    var pr = isNum(data.precision) ? Number(data.precision) : LD.defaultPrecision(data.symbol);
    function lvRows(arr) {
      if (!Array.isArray(arr) || !arr.length) return '<span class="dim">нет данных</span>';
      return arr.map(function (l) {
        return '<span class="num">' + esc(fmtPrice(l.price, pr)) + "</span> " + esc(l.label || "") +
          (isNum(l.dist_pct) ? ' <span class="dim">(' + esc(LD.fmtPct(l.dist_pct, 2)) + ")</span>" : "");
      }).join("<br>");
    }
    if (lv.up || lv.down) {
      levelsHtml = '<div class="ld-levels"><div><div class="ld-sec-label">Уровни выше</div>' + lvRows(lv.up) +
        '</div><div><div class="ld-sec-label">Уровни ниже</div>' + lvRows(lv.down) + "</div></div>";
    }
    return U().panel("Контекст инструмента",
      '<details class="ld-details" open><summary>Контекст, уровни и свежесть</summary>' + base + levelsHtml + notes + "</details>",
      { cls: "panel-context", id: "contextPanel" });
  }

  function usdCell(s) {
    var dl = s && s.dollar_lots && typeof s.dollar_lots === "object" ? s.dollar_lots : null;
    if (!dl) return '<span class="dim">—</span>';
    var note = LD.usdConversionNote(dl);
    var realized = LD.usdMapText(dl, "realized_usd", true);
    var profit = LD.usdMapText(dl, "profit_usd", true);
    if (realized !== "—") {
      return '<span title="' + esc("реализовано, нетто для лота 0.01 / 0.03" + (note ? "; " + note : "")) + '">' +
        LD.usdMapHtml(dl, "realized_usd", true) + "</span>";
    }
    if (profit !== "—") {
      return '<span title="' + esc("потенциал у цели для лота 0.01 / 0.03" + (note ? "; " + note : "")) + '">' +
        LD.usdMapHtml(dl, "profit_usd", true) + "</span>";
    }
    return '<span class="dim">—</span>';
  }

  function signalsPanelHtml(state) {
    var data = state.data || {};
    var pr = isNum(data.precision) ? Number(data.precision) : LD.defaultPrecision(data.symbol);
    var list = Array.isArray(data.signals) ? data.signals.slice(0, 10) : [];
    var body;
    if (!list.length) {
      body = U().empty({ title: "По этому инструменту сигналов ещё не было.", hint: "Первый сигнал появится, когда сетап перейдёт в «вход»." });
    } else {
      var reasonMap = { tp: "тейк", sl: "стоп", timeout: "истёк", invalidated: "отменён" };
      var rows = list.map(function (s) {
        var o = s.outcome || null;
        var r = o && isNum(o.r) ? o.r : null;
        return '<tr data-symbol="' + esc(data.symbol) + '">' +
          '<td class="num-cell">' + esc(LD.fmtDateTimeMSK(s.known_at_utc || s.created_at_utc)) + "</td>" +
          "<td>" + esc(s.setup_name || s.rule_id || "—") + "</td>" +
          "<td>" + LD.sourceBadge(s) + "</td>" +
          '<td><span class="tone-' + (LD.signalDirection(s) === "long" ? "good" : LD.signalDirection(s) === "short" ? "short" : "mut") + '">' +
          esc(LD.dirText(s)) + (LD.dirGlyph(s) ? " " + LD.dirGlyph(s) : "") + "</span></td>" +
          '<td class="num-cell">' + esc(fmtPrice(LD.entryPrice(s), pr)) + "</td>" +
          "<td>" + (o ? esc(reasonMap[o.reason] || o.reason || "—") : '<span class="dim">—</span>') + "</td>" +
          '<td class="num-cell">' + (r !== null ? LD.rHtml(r) : '<span class="dim">—</span>') + "</td>" +
          '<td class="num-cell">' + usdCell(s) + "</td>" +
          "<td>" + LD.statusBadge(s.status) + "</td></tr>";
      }).join("");
      body = '<div class="ld-table-wrap"><table class="ld-table ld-table-signals"><thead><tr>' +
        "<th>Время (MSK)</th><th>Сетап</th><th>Источник</th><th>Направление</th><th>Вход</th><th>Исход</th><th>R</th><th>Профит $ (0.01/0.03)</th><th>Состояние</th>" +
        "</tr></thead><tbody>" + rows + "</tbody></table></div>" +
        '<div class="rail-link"><a href="#/journal">Все в журнале →</a></div>';
    }
    return U().panel("Сигналы по инструменту", body, { cls: "panel-table", id: "signalsPanel" });
  }

  function render(state) {
    state = state || {};
    var sym = state.symbol || (state.data && state.data.symbol) || "";
    if (state.loading) {
      return '<div class="ld-loading" aria-busy="true"><div class="ld-loading-note">' + esc(LD.t("state.loading")) + "</div>" +
        '<div class="ld-inst-head-skel"><div class="ld-skeleton ld-skeleton-line w30 tall"></div><div class="ld-skeleton ld-skeleton-line w20"></div></div>' +
        '<div class="ld-inst-grid"><div class="ld-inst-chart">' + U().skeleton({ kind: "chart" }) + "</div>" +
        '<div class="ld-inst-rail">' + U().skeleton({ kind: "blocks", blocks: 2 }) + "</div></div></div>";
    }
    var data = state.data || null;
    if (state.error && !data) {
      var notFound = state.error.status === 404;
      return U().banner({ kind: "error", text: "Не удалось получить данные: инструмент " + LD.pairLabel(sym) + ". " + (state.error.message || ""), action: "retry" }) +
        U().errorBlock({
          title: notFound ? "Инструмент " + LD.pairLabel(sym) + " не найден" : "Не удалось получить данные: инструмент " + LD.pairLabel(sym),
          hint: state.error.message || "Проверьте соединение с desk_app.",
          action: "retry"
        });
    }
    var parts = [];
    var fresh = (data && data.freshness) || {};
    var stale = fresh.stale === true || (isNum(fresh.age_sec) && Number(fresh.age_sec) > (isNum(state.staleSec) ? state.staleSec : 300));
    if (state.error) parts.push(U().banner({ kind: "error", text: "Не удалось получить данные: " + (state.error.message || "часть данных недоступна") + ". Показаны последние данные.", action: "retry" }));
    var training = LD.trainingOf(data);
    if (training) parts.push(U().trainingBanner(training));
    if (stale) {
      parts.push(U().banner({
        kind: "stale",
        text: "Данные устарели: последнее обновление " + (fresh.last_bar_utc ? LD.fmtDateTimeMSK(fresh.last_bar_utc) + " MSK" : "неизвестно") +
          (isNum(fresh.age_sec) ? " (" + LD.fmtShortAge(fresh.age_sec) + " назад)" : "") +
          ". Источник: " + (fresh.provider || "неизвестен") + ". Цифры могут не отражать текущую цену.",
        action: "refresh", actionLabel: LD.t("btn.refresh")
      }));
    }
    if (data) {
      parts.push(headerHtml(state));
      parts.push('<div class="ld-inst-grid">' +
        '<div class="ld-inst-chart">' + chartPanelHtml(state) + "</div>" +
        '<div class="ld-inst-rail">' + planPanelHtml(state) + statsPanelHtml(state) + "</div>" +
        "</div>");
      parts.push(whyPanelHtml(state));
      parts.push(contextPanelHtml(state));
      parts.push(signalsPanelHtml(state));
    }
    return parts.join("");
  }

  function bindScrollLinks() {
    if (typeof document === "undefined" || !document.addEventListener) return;
    if (root.__ldScrollLinksBound) return;
    root.__ldScrollLinksBound = true;
    document.addEventListener("click", function (ev) {
      var t = ev.target;
      var link = t && t.closest ? t.closest("[data-scroll-to]") : null;
      if (!link) return;
      ev.preventDefault();
      var id = link.getAttribute("data-scroll-to");
      var el = id && document.getElementById ? document.getElementById(id) : null;
      if (el && typeof el.scrollIntoView === "function") {
        try { el.scrollIntoView({ behavior: "smooth", block: "start" }); } catch (e) { el.scrollIntoView(); }
      }
    });
  }

  bindScrollLinks();

  LD.views = LD.views || {};
  LD.views.instrument = {
    TFS: TFS,
    render: render,
    pickPlanSignal: pickPlanSignal,
    findAccuracyGroup: findAccuracyGroup,
    validBars: validBars,
    chartModel: chartModel
  };
})();
