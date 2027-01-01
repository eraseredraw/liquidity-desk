/* liquidity-desk SPA — shared UI builders (pure string rendering). */
(function () {
  var root = typeof window !== "undefined" ? window : globalThis;
  var LD = (root.LD = root.LD || {});
  var esc = LD.esc, isNum = LD.isNum, fmtPrice = LD.fmtPrice, fmtNum = LD.fmtNum;

  function panel(title, body, opts) {
    opts = opts || {};
    var head = "";
    if (title || opts.aside) {
      head = '<div class="panel-head">' +
        (title ? '<h2 class="panel-title">' + esc(title) + "</h2>" : "<span></span>") +
        (opts.aside ? '<span class="panel-aside">' + opts.aside + "</span>" : "") +
        "</div>";
    }
    return '<section class="panel' + (opts.cls ? " " + opts.cls : "") + '"' +
      (opts.id ? ' id="' + esc(opts.id) + '"' : "") + ">" + head + body + "</section>";
  }

  function kpiTile(o) {
    o = o || {};
    var tone = o.tone ? ' data-tone="' + esc(o.tone) + '"' : "";
    var stale = o.stale ? ' data-stale="1"' : "";
    return '<div class="ld-kpi"' + tone + stale + ">" +
      '<div class="ld-kpi-label">' + esc(o.label || "—") + "</div>" +
      '<div class="ld-kpi-value num">' + (o.html != null ? o.html : esc(o.value != null ? o.value : "—")) + "</div>" +
      (o.hint ? '<div class="ld-kpi-hint">' + esc(o.hint) + "</div>" : "") +
      "</div>";
  }

  function banner(o) {
    o = o || {};
    var kind = o.kind || "info";
    var btn = o.action ? '<button class="btn' + (o.kind === "error" || o.kind === "stale" ? " btn-primary" : "") +
      '" type="button" data-action="' + esc(o.action) + '">' + esc(o.actionLabel || LD.t("btn.retry")) + "</button>" : "";
    var role = kind === "error" ? "alert" : "status";
    return '<div class="ld-banner ' + esc(kind) + '" role="' + role + '">' +
      '<span class="ld-banner-text">' + (o.html != null ? o.html : esc(o.text || "")) + "</span>" + btn + "</div>";
  }

  function skeletonBars(n) {
    var s = "";
    for (var i = 0; i < n; i++) s += '<div class="ld-skeleton ld-skeleton-line"></div>';
    return s;
  }

  function skeleton(o) {
    o = o || {};
    var kind = o.kind || "rows";
    if (kind === "kpi") {
      var s = '<div class="ld-kpi-strip">';
      for (var i = 0; i < (o.count || 6); i++) {
        s += '<div class="ld-kpi ld-skeleton-kpi"><div class="ld-skeleton ld-skeleton-line w40"></div>' +
          '<div class="ld-skeleton ld-skeleton-line w70 tall"></div><div class="ld-skeleton ld-skeleton-line w50"></div></div>';
      }
      return s + "</div>";
    }
    if (kind === "rows") {
      var n = o.rows || 5;
      var rows = "";
      for (var r = 0; r < n; r++) rows += '<div class="ld-skeleton ld-skeleton-row"></div>';
      return '<div class="ld-skeleton-rows" aria-hidden="true">' + rows + "</div>";
    }
    if (kind === "cards") {
      var c = "";
      for (var k = 0; k < (o.cards || 2); k++) {
        c += '<div class="ld-skeleton ld-skeleton-card"><div class="ld-skeleton ld-skeleton-line w50"></div>' +
          '<div class="ld-skeleton ld-skeleton-line w80"></div><div class="ld-skeleton ld-skeleton-line w60"></div></div>';
      }
      return '<div class="ld-skeleton-cards" aria-hidden="true">' + c + "</div>";
    }
    if (kind === "chart") {
      return '<div class="ld-skeleton ld-skeleton-chart" aria-hidden="true"><span class="ld-skeleton-chart-grid"></span></div>';
    }
    if (kind === "blocks") {
      var b = "";
      for (var j = 0; j < (o.blocks || 3); j++) {
        b += '<div class="ld-skeleton ld-skeleton-card"><div class="ld-skeleton ld-skeleton-line w40"></div>' +
          '<div class="ld-skeleton ld-skeleton-line w90"></div><div class="ld-skeleton ld-skeleton-line w70"></div>' +
          '<div class="ld-skeleton ld-skeleton-line w60"></div></div>';
      }
      return '<div class="ld-skeleton-cards" aria-hidden="true">' + b + "</div>";
    }
    return '<div class="ld-skeleton ld-skeleton-line"></div>';
  }

  function empty(o) {
    o = o || {};
    var cta = "";
    if (o.action && o.actionLabel) {
      cta = '<div class="ld-empty-actions"><button class="btn btn-primary" type="button" data-action="' +
        esc(o.action) + '">' + esc(o.actionLabel) + "</button></div>";
    } else if (o.href && o.actionLabel) {
      cta = '<div class="ld-empty-actions"><a class="btn btn-primary" href="' + esc(o.href) + '">' +
        esc(o.actionLabel) + "</a></div>";
    }
    return '<div class="ld-empty">' +
      (o.title ? '<div class="ld-empty-title">' + esc(o.title) + "</div>" : "") +
      (o.hint ? '<div class="ld-empty-hint">' + esc(o.hint) + "</div>" : "") + cta + "</div>";
  }

  function errorBlock(o) {
    o = o || {};
    var retry = '<div class="ld-empty-actions"><button class="btn btn-primary" type="button" data-action="' +
      esc(o.action || "retry") + '">' + esc(o.actionLabel || LD.t("btn.retry")) + "</button></div>";
    return '<div class="ld-error" role="alert">' +
      '<div class="ld-error-title">' + esc(o.title || "Не удалось получить данные") + "</div>" +
      (o.hint ? '<div class="ld-error-hint">' + esc(o.hint) + "</div>" : "") + retry + "</div>";
  }

  function meter(o) {
    o = o || {};
    var pct = isNum(o.pct) ? Math.max(0, Math.min(100, Number(o.pct))) : null;
    var tone = o.tone || (pct == null ? "mut" : pct < 50 ? "good" : pct <= 80 ? "acc" : "short");
    var width = pct == null ? 0 : pct;
    return '<div class="ld-meter" data-tone="' + esc(tone) + '">' +
      '<div class="ld-meter-track"><div class="ld-meter-fill" style="width:' + width.toFixed(1) + '%"></div></div>' +
      (o.label ? '<div class="ld-meter-label">' + esc(o.label) + "</div>" : "") + "</div>";
  }

  function kv(label, valueHtml) {
    return '<div class="kv"><span class="kv-k">' + esc(label) + '</span><span class="kv-v num">' +
      (valueHtml != null ? valueHtml : "—") + "</span></div>";
  }

  function factsHtml(facts) {
    if (!Array.isArray(facts) || !facts.length) return '<div class="hint">Факты не рассчитаны.</div>';
    var rows = facts.map(function (f) {
      var label = f && f.label != null ? f.label : "—";
      var value = f && f.value != null ? f.value : "—";
      return '<div class="ld-fact"><span class="ld-fact-label">' + esc(label) +
        '</span><span class="ld-fact-value num">' + esc(value) + "</span></div>";
    }).join("");
    return '<div class="ld-facts">' + rows + "</div>";
  }

  function contextKv(ctx, extra) {
    ctx = ctx || {};
    var bias = ctx.htf_bias != null ? String(ctx.htf_bias) : "—";
    var ev = ctx.next_event;
    var evText = "нет данных";
    if (ev === null) evText = "нет событий";
    else if (ev && typeof ev === "object") evText = (ev.title || "событие") + " · " + LD.fmtDateTimeMSK(ev.time_utc) + " MSK";
    else if (ev) evText = String(ev);
    var rows = [
      ["Сессия", ctx.session != null ? ctx.session : "—"],
      ["HTF-bias", bias],
      ["ATR-перцентиль", isNum(ctx.atr_pctile) ? fmtNum(ctx.atr_pctile, 0) : "—"],
      ["Спред, bps", isNum(ctx.spread_bps) ? fmtNum(ctx.spread_bps, 1) : "нет данных"],
      ["Фандинг, %", isNum(ctx.funding_pct) ? fmtNum(ctx.funding_pct, 3) : "нет данных"],
      ["OI изм., %", isNum(ctx.oi_change_pct) ? LD.fmtSigned(ctx.oi_change_pct, 1) : "нет данных"],
      ["Ближайшее событие", evText]
    ];
    if (extra && Array.isArray(extra)) rows = rows.concat(extra);
    return '<div class="ld-kv-grid">' + rows.map(function (r) { return kv(r[0], esc(r[1])); }).join("") + "</div>";
  }

  function rationaleHtml(sig, opts) {
    opts = opts || {};
    var r = sig && sig.rationale ? sig.rationale : null;
    if (!r || (!Array.isArray(r.facts) && !r.mechanism && !r.rule_summary)) {
      return '<div class="hint">Обоснование не рассчитано: нет активного сигнала или не хватает данных.</div>';
    }
    var ruleStatus = sig.rulebook_status || "—";
    var html = '<div class="ld-rationale">';
    html += '<div class="ld-brief-sec"><div class="ld-sec-label">Факты</div>' + factsHtml(r.facts) + "</div>";
    if (r.mechanism) {
      html += '<div class="ld-brief-sec"><div class="ld-sec-label">Механизм</div><p class="ld-text">' + esc(r.mechanism) + "</p></div>";
    }
    html += '<div class="ld-brief-sec"><div class="ld-sec-label">Правило</div>' +
      '<div class="ld-rule-line"><span class="mono">' + esc(sig.rule_id || "—") + " · v" + esc(sig.rule_version != null ? sig.rule_version : "—") + "</span> " +
      LD.verdictBadge(ruleStatus, { rule: true }) +
      "</div>" +
      (r.rule_summary ? '<p class="ld-text">' + esc(r.rule_summary) + "</p>" : "") + "</div>";
    html += '<div class="ld-brief-sec"><div class="ld-sec-label">Что опровергнет</div><p class="ld-text">' +
      esc(LD.invalidationText(sig)) + "</p></div>";
    html += "</div>";
    return html;
  }

  function outcomeHtml(sig, precision) {
    var o = sig && sig.outcome;
    if (!o) return '<div class="hint">Исход ещё не зафиксирован.</div>';
    var reasonMap = { tp: "тейк", sl: "стоп", timeout: "истёк по времени", invalidated: "отменён" };
    var dl = sig && sig.dollar_lots && typeof sig.dollar_lots === "object" ? sig.dollar_lots : null;
    var realizedTxt = dl ? LD.usdMapText(dl, "realized_usd", true) : "—";
    var realizedNote = dl ? LD.usdConversionNote(dl) : "";
    var usdRow = "";
    if (realizedTxt !== "—") {
      usdRow = kv("Профит $ 0.01 / 0.03", LD.usdMapHtml(dl, "realized_usd", true) +
        ' <span class="dim">реализовано, нетто' + (realizedNote ? " · " + esc(realizedNote) : "") + "</span>");
    }
    return '<div class="ld-kv-grid">' +
      kv("Исход", esc(reasonMap[o.reason] || o.reason || "—")) +
      kv("Выход", esc(fmtPrice(o.exit_price, precision))) +
      kv("Время выхода", esc(LD.fmtDateTimeMSK(o.exit_at_utc) + " MSK")) +
      kv("R", LD.rHtml(o.r)) +
      usdRow +
      kv("MFE / MAE", esc(LD.fmtR(o.mfe_r) + " / " + LD.fmtR(o.mae_r))) +
      kv("Баров до исхода", isNum(o.bars_to_target) ? fmtNum(o.bars_to_target, 0) : "—") +
      "</div>";
  }

  function briefHtml(sig, opts) {
    opts = opts || {};
    var precision = opts.precision != null ? opts.precision : LD.defaultPrecision(sig && sig.symbol);
    if (!sig) return empty({ title: "Сигнал не найден" });
    var e = LD.entryPrice(sig), s = LD.stopPrice(sig), rr = LD.signalRR(sig);
    var zone = sig.entry && Array.isArray(sig.entry.zone) && sig.entry.zone.length === 2
      ? " (зона " + fmtPrice(sig.entry.zone[0], precision) + "–" + fmtPrice(sig.entry.zone[1], precision) + ")"
      : "";
    var stopReason = sig.invalidation && sig.invalidation.reason ? sig.invalidation.reason : "";
    var html = '<div class="ld-brief">';
    html += '<div class="ld-brief-head">' +
      '<div class="ld-brief-title">' + esc(LD.signalTitle(sig, { precision: precision })) +
      (sig.setup_name ? ' <span class="ld-brief-setup">' + esc(sig.setup_name) + "</span>" : "") + "</div>" +
      '<div class="ld-brief-meta">' + LD.statusBadge(sig.status) + " " + LD.sourceBadge(sig) + LD.verdictBadges(sig) +
      '<span class="dim">known_at ' + esc(LD.fmtDateTimeMSK(sig.known_at_utc) + " MSK") + "</span></div>" +
      "</div>";
    var dl = sig.dollar_lots && typeof sig.dollar_lots === "object" ? sig.dollar_lots : null;
    var usdRows = "";
    if (dl) {
      var riskTxt = LD.usdMapText(dl, "risk_usd", false);
      var profitTxt = LD.usdMapText(dl, "profit_usd", true);
      var realizedTxt = LD.usdMapText(dl, "realized_usd", true);
      var dlNote = LD.usdConversionNote(dl);
      var usdVal = "—";
      if (realizedTxt !== "—") {
        usdVal = LD.usdMapHtml(dl, "realized_usd", true) + ' <span class="dim">реализовано</span>';
      } else if (profitTxt !== "—") {
        usdVal = LD.usdMapHtml(dl, "profit_usd", true) + ' <span class="dim">к цели</span>';
      }
      if (usdVal !== "—") usdRows += kv("Профит $ 0.01 / 0.03", usdVal);
      if (riskTxt !== "—") {
        usdRows += kv("Риск $ 0.01 / 0.03", esc(riskTxt) +
          (dlNote ? ' <span class="dim">' + esc(dlNote) + "</span>" : ""));
      }
    }
    html += '<div class="ld-kv-grid">' +
      kv("Вход", esc(fmtPrice(e, precision)) + esc(zone)) +
      kv("Стоп / инвалидация", esc(fmtPrice(s, precision)) + (stopReason ? ' <span class="unit">' + esc(stopReason) + "</span>" : "")) +
      kv("Цели", esc(LD.targetSummary(sig, precision))) +
      kv("R:R", isNum(rr) ? esc(fmtNum(rr, 2)) : "—") +
      usdRows +
      "</div>";
    var st = LD.statsOf(sig);
    html += '<div class="ld-brief-stats"><span class="ld-sec-label">Статистика (бэктест)</span> ' +
      '<span class="num">' + esc(LD.statsLine(st)) + "</span>" +
      (st && st.caveat ? '<div class="hint">' + esc(st.caveat) + "</div>" : "") + "</div>";
    html += '<div class="ld-brief-invalidate"><span class="ld-sec-label">Что отменит</span> ' +
      esc(LD.invalidationText(sig)) + "</div>";
    if (opts.outcome) {
      html += '<div class="ld-brief-sec"><div class="ld-sec-label">Исход</div>' + outcomeHtml(sig, precision) + "</div>";
    }
    if (opts.immutable) {
      var srcKey = LD.sourceKey(sig);
      var note = LD.recordedBeforeOutcome(sig)
        ? "запись зафиксирована до исхода, не редактируется"
        : srcKey === "backtest"
          ? "исторический бэктест: запись создана бэкфиллом по прошлым барам, не редактируется"
          : "запись журнала, не редактируется";
      html += '<div class="ld-note">' + esc(note) + ' · id <span class="mono">' +
        esc(sig.id || "—") + "</span></div>";
    }
    if (opts.expandable) {
      html += '<details class="ld-details"><summary>Почему</summary>' + rationaleHtml(sig) + "</details>";
      if (sig.context) html += '<details class="ld-details"><summary>Контекст инструмента</summary>' + contextKv(sig.context) + "</details>";
    } else {
      html += rationaleHtml(sig);
      if (sig.context) {
        html += '<details class="ld-details"><summary>Контекст инструмента</summary>' + contextKv(sig.context) + "</details>";
      }
    }
    if (opts.footer) html += opts.footer;
    html += "</div>";
    return html;
  }

  function trainingBanner(training) {
    if (!training || training.active !== true) return "";
    var cur = training.cursor_bar_utc ? " до " + LD.fmtDateTimeMSK(training.cursor_bar_utc) + " MSK" : "";
    return banner({
      kind: "info",
      html: "Тренировка: данные обрезаны по курсору" + esc(cur) +
        (training.session_id ? ' <span class="dim mono">' + esc(training.session_id) + "</span>" : "")
    });
  }

  function toneClass(tone) { return "tone-" + (tone || "mut"); }

  LD.ui = {
    panel: panel,
    kpiTile: kpiTile,
    banner: banner,
    skeleton: skeleton,
    skeletonBars: skeletonBars,
    empty: empty,
    errorBlock: errorBlock,
    meter: meter,
    kv: kv,
    factsHtml: factsHtml,
    contextKv: contextKv,
    rationaleHtml: rationaleHtml,
    outcomeHtml: outcomeHtml,
    briefHtml: briefHtml,
    trainingBanner: trainingBanner,
    toneClass: toneClass
  };
})();
