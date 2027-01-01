/* liquidity-desk SPA — screen «Журнал» (#/journal). */
(function () {
  var root = typeof window !== "undefined" ? window : globalThis;
  var LD = (root.LD = root.LD || {});
  var esc = LD.esc, isNum = LD.isNum, fmtPrice = LD.fmtPrice;
  var U = function () { return LD.ui; };

  var PERIODS = [
    { id: "7d", label: "7 дней", days: 7 },
    { id: "30d", label: "30 дней", days: 30 },
    { id: "all", label: "Всё", days: null }
  ];

  function defaultFilters() {
    return { period: "30d", status: "all", symbol: "all", rule: "all", direction: "all", oosOnly: false };
  }
  function hasOosField(items) {
    return (items || []).some(function (s) { return s && s.oos !== undefined; });
  }
  function filterItems(items, f, nowMs) {
    f = f || {};
    var now = typeof nowMs === "number" && isFinite(nowMs) ? nowMs : Date.now();
    var days = null;
    PERIODS.forEach(function (p) { if (p.id === (f.period || "all")) days = p.days; });
    return (items || []).filter(function (s) {
      if (!s) return false;
      if (days != null) {
        var t = Date.parse(s.known_at_utc || s.created_at_utc || "");
        if (!isFinite(t)) return false;
        if (now - t > days * 86400 * 1000) return false;
      }
      if (f.status && f.status !== "all" && s.status !== f.status) return false;
      if (f.symbol && f.symbol !== "all" && s.symbol !== f.symbol) return false;
      if (f.rule && f.rule !== "all" && s.rule_id !== f.rule) return false;
      if (f.direction && f.direction !== "all" && s.direction !== f.direction) return false;
      if (f.oosOnly && s.oos !== true) return false;
      return true;
    });
  }
  function filtersActive(f) {
    f = f || {};
    return (f.status && f.status !== "all") || (f.symbol && f.symbol !== "all") ||
      (f.rule && f.rule !== "all") || (f.direction && f.direction !== "all") ||
      f.oosOnly === true || (f.period && f.period !== "30d");
  }

  /* --- diary: «взял / пропустил / против системы» + недельная сверка --- */
  var DIARY_ACTIONS = [
    { id: "took", label: "Взял" },
    { id: "skipped", label: "Пропустил" },
    { id: "against", label: "Против системы" }
  ];
  var DIARY_LABELS = { took: "взял", skipped: "пропустил", against: "против" };
  var DIARY_EMPTY_TITLE = "Пока пусто — отмечай сигналы, и здесь появится сверка";

  function diaryData(state) {
    var d = state && state.diary && typeof state.diary === "object" ? state.diary : {};
    var byId = {};
    var list = Array.isArray(d.entries) ? d.entries : [];
    list.forEach(function (e) { if (e && e.signal_id) byId[e.signal_id] = e; });
    if (d.byId && typeof d.byId === "object") {
      Object.keys(d.byId).forEach(function (k) { if (!byId[k] && d.byId[k]) byId[k] = d.byId[k]; });
    }
    return {
      byId: byId,
      summary: d.summary && typeof d.summary === "object" ? d.summary : null,
      weekly: d.weekly && typeof d.weekly === "object" ? d.weekly : null,
      error: d.error || null,
      loading: d.loading === true
    };
  }

  function diaryBadge(entry) {
    if (!entry || !entry.action) return "";
    var lbl = DIARY_LABELS[entry.action] || entry.action;
    var tip = lbl;
    if (entry.note) tip += " · " + entry.note;
    if (isNum(entry.outcome_r)) tip += " · " + LD.fmtR(entry.outcome_r);
    return ' <span class="ld-diary-mark" data-diary-mark="' + esc(entry.action) +
      '" title="' + esc(tip) + '">' + esc(lbl) + "</span>";
  }

  function diaryDraftOf(state, sid) {
    var drafts = state && state.diaryDraft && typeof state.diaryDraft === "object" ? state.diaryDraft : {};
    return drafts[sid] && typeof drafts[sid] === "object" ? drafts[sid] : {};
  }

  function diaryControlsHtml(sig, state) {
    var sid = sig && sig.id;
    if (!sid) return "";
    var entry = diaryData(state).byId[sid] || null;
    var draft = diaryDraftOf(state, sid);
    var active = entry ? entry.action : "";
    var noteVal = draft.note !== undefined ? draft.note : (entry && entry.note != null ? entry.note : "");
    var rVal = draft.outcome_r !== undefined ? draft.outcome_r : (entry && entry.outcome_r != null ? String(entry.outcome_r) : "");
    var saving = !!(state && state.diarySaving === sid);
    var err = state && state.diaryError && state.diaryError.sid === sid ? String(state.diaryError.message || "") : "";
    var btns = DIARY_ACTIONS.map(function (a) {
      var on = active === a.id;
      return '<button class="ld-chip ld-diary-chip' + (on ? " on" : "") + '" type="button" data-action="diary-action" data-id="' +
        esc(sid) + '" data-diary-action="' + esc(a.id) + '" aria-pressed="' + (on ? "true" : "false") + '"' +
        (saving ? " disabled" : "") + ">" + esc(a.label) + "</button>";
    }).join("");
    var extra = "";
    if (entry) {
      extra = '<button class="btn" type="button" data-action="diary-save" data-id="' + esc(sid) + '"' +
        (saving ? " disabled" : "") + ">Сохранить</button>" +
        '<button class="btn btn-ghost" type="button" data-action="diary-reset" data-id="' + esc(sid) + '"' +
        (saving ? " disabled" : "") + ">Сбросить</button>";
    }
    var resultField = active === "skipped" ? "" :
      '<label class="ld-diary-field">Результат, R <input class="ld-input ld-diary-input num" type="number" step="0.01" inputmode="decimal" data-diary-r="' +
      esc(sid) + '" value="' + esc(rVal) + '" placeholder="напр. 1.5" /></label>';
    return '<div class="ld-diary" data-diary-signal="' + esc(sid) + '">' +
      '<div class="ld-diary-head"><span class="ld-sec-label">Дневник</span>' +
      '<span class="ld-diary-actions">' + btns + extra + "</span>" +
      (saving ? '<span class="ld-diary-state dim">Сохранение…</span>' : "") + "</div>" +
      '<div class="ld-diary-fields">' +
      '<label class="ld-diary-field">Заметка <input class="ld-input ld-diary-input" type="text" maxlength="2000" data-diary-note="' +
      esc(sid) + '" value="' + esc(noteVal) + '" placeholder="что сделал и почему" /></label>' +
      resultField + "</div>" +
      (err ? '<div class="ld-diary-error" role="alert">' + esc(err) + "</div>" : "") +
      '<div class="hint">Отметка относится к этому сигналу. Для «Взял» можно указать свой результат в R; если не указать — берётся R сигнала из журнала. Для «Против системы» учитывается только указанный результат.</div>' +
      "</div>";
  }

  function diarySummaryHtml(state) {
    var dd = diaryData(state);
    if (dd.error && !dd.summary) {
      return U().panel("Дневник: система vs ты", U().banner({
        kind: "error",
        text: "Не удалось загрузить дневник: " + (dd.error.message || "ошибка сети"),
        action: "diary-retry"
      }), { cls: "panel-diary", id: "diaryPanel" });
    }
    if (dd.loading && !dd.summary) {
      return U().panel("Дневник: система vs ты",
        U().skeleton({ kind: "kpi", count: 4 }) + U().skeleton({ kind: "rows", rows: 3 }),
        { cls: "panel-diary", id: "diaryPanel" });
    }
    var s = dd.summary || {};
    var weeks = dd.weekly && Array.isArray(dd.weekly.weeks) ? dd.weekly.weeks : [];
    var tookN = isNum(s.took_n) ? Number(s.took_n) : 0;
    var skippedN = isNum(s.skipped_n) ? Number(s.skipped_n) : 0;
    var againstN = isNum(s.against_n) ? Number(s.against_n) : 0;
    var marked = isNum(s.marked_n) ? Number(s.marked_n) : (tookN + skippedN + againstN);
    var totalSignals = isNum(s.total_signals) ? Number(s.total_signals) : 0;
    var hasEntries = marked > 0 || weeks.some(function (w) { return w && isNum(w.marked_n) && Number(w.marked_n) > 0; });
    if (!hasEntries) {
      var hint = "Отмечай сигналы в раскрытии строки: «Взял», «Пропустил» или «Против системы». Здесь появится сверка по неделям: где ты разошёлся с системой и сколько это стоило.";
      if (totalSignals > 0) hint += " Сигналов в журнале за период: " + LD.fmtNum(totalSignals, 0) + ".";
      return U().panel("Дневник: система vs ты", U().empty({
        title: DIARY_EMPTY_TITLE,
        hint: hint
      }), { cls: "panel-diary", id: "diaryPanel" });
    }
    var rCell = function (v) {
      return v === null || v === undefined ? '<span class="dim">—</span>' : LD.rHtml(v);
    };
    var cards = '<div class="ld-kpi-strip ld-kpi-strip-4 ld-diary-kpis">' +
      U().kpiTile({
        label: "Ты, R",
        html: rCell(s.you_r),
        hint: s.you_r == null ? "нет реализованного R" : "сумма по «взял» и «против»"
      }) +
      U().kpiTile({
        label: "Система, R",
        html: rCell(s.system_r),
        hint: "все закрытые сигналы периода"
      }) +
      U().kpiTile({
        label: "Упущено, R",
        html: rCell(s.missed_r),
        hint: "r_net пропущенных закрытых сигналов"
      }) +
      U().kpiTile({
        label: "Разница (ты − система), R",
        html: rCell(s.delta_r),
        hint: s.delta_r == null ? "не заполнено" : "ты минус система"
      }) +
      "</div>";
    var share = isNum(s.discipline_share) ? Number(s.discipline_share) : null;
    var shareDef = s.discipline_share_def || "доля сигналов с отметкой среди всех сигналов периода";
    var counters = '<div class="ld-diary-counters">' +
      '<span class="ld-diary-counter">взял <b class="num">' + esc(LD.fmtNum(tookN, 0)) + "</b></span>" +
      '<span class="ld-diary-counter">пропустил <b class="num">' + esc(LD.fmtNum(skippedN, 0)) + "</b></span>" +
      '<span class="ld-diary-counter">против <b class="num">' + esc(LD.fmtNum(againstN, 0)) + "</b></span>" +
      '<span class="ld-diary-counter">отмечено <b class="num">' + esc(LD.fmtNum(marked, 0)) + "</b> из <b class=\"num\">" +
      esc(LD.fmtNum(totalSignals, 0)) + '</b> сигналов периода · доля с отметкой <b class="num">' +
      esc(share != null ? LD.fmtRate(share, share > 0 && share < 0.1 ? 1 : 0) : "—") + "</b></span>" +
      '<span class="dim">(' + esc(shareDef) + ")</span>" +
      (isNum(s.unspecified_n) && Number(s.unspecified_n) > 0
        ? '<span class="ld-diary-warn">без своего результата: ' + esc(LD.fmtNum(s.unspecified_n, 0)) + "</span>"
        : "") +
      "</div>";
    var weeklyHtml;
    if (weeks.length) {
      var rows = weeks.map(function (w) {
        if (!w) return "";
        var sysR = isNum(w.system_r) ? w.system_r : null;
        var missedR = isNum(w.missed_r) ? w.missed_r : null;
        var againstR = isNum(w.against_r) ? w.against_r : null;
        return "<tr>" +
          '<td class="num-cell">' + esc(w.week_start || "—") + "</td>" +
          '<td class="num-cell">' + rCell(sysR) + "</td>" +
          '<td class="num-cell">' + rCell(w.you_r) + "</td>" +
          '<td class="num-cell">' + rCell(w.delta_r) + "</td>" +
          '<td class="num-cell">' + esc(LD.fmtNum(w.took_n || 0, 0)) + "</td>" +
          '<td class="num-cell">' + esc(LD.fmtNum(w.skipped_n || 0, 0)) + "</td>" +
          '<td class="num-cell">' + esc(LD.fmtNum(w.against_n || 0, 0)) + "</td>" +
          '<td class="num-cell">' + rCell(againstR) + "</td>" +
          '<td class="num-cell">' + rCell(missedR) + "</td>" +
          "</tr>";
      }).join("");
      weeklyHtml = '<div class="ld-table-wrap ld-diary-weekly"><table class="ld-table ld-table-diary"><thead><tr>' +
        '<th class="num-cell">Неделя (пн, UTC)</th><th class="num-cell">Система R</th><th class="num-cell">Ты R</th>' +
        '<th class="num-cell">Разница</th><th class="num-cell">Взял</th><th class="num-cell">Пропустил</th>' +
        '<th class="num-cell">Против</th><th class="num-cell">Против R</th><th class="num-cell">Упущено R</th>' +
        "</tr></thead><tbody>" + rows + "</tbody></table></div>";
    } else {
      weeklyHtml = '<div class="hint">Закрытых сигналов и отметок за последние недели пока нет.</div>';
    }
    var note = dd.weekly && dd.weekly.note
      ? '<div class="hint ld-diary-note">' + esc(dd.weekly.note) + "</div>" : "";
    var errBanner = dd.error ? U().banner({
      kind: "error",
      text: "Не удалось обновить дневник: " + (dd.error.message || "ошибка сети"),
      action: "diary-retry"
    }) : "";
    return U().panel("Дневник: система vs ты",
      cards + counters + errBanner + weeklyHtml + note,
      { cls: "panel-diary", id: "diaryPanel", aside: "по неделям, UTC" });
  }

  function csvCell(v) {
    var s = v === null || v === undefined ? "" : String(v);
    if (/[",\n\r;]/.test(s)) return '"' + s.replace(/"/g, '""') + '"';
    return s;
  }
  function toCSV(items) {
    var cols = ["id", "known_at_utc", "symbol", "tf", "rule_id", "rule_version", "setup_name", "direction",
      "entry", "stop", "target1", "rr", "status", "outcome_reason", "r", "mfe_r", "mae_r", "bars_to_target",
      "source", "rulebook_status"];
    var lines = [cols.join(",")];
    (items || []).forEach(function (s) {
      if (!s) return;
      var o = s.outcome || {};
      var t1 = LD.targetsOf(s)[0];
      var row = [
        s.id, s.known_at_utc || s.created_at_utc, s.symbol, s.tf, s.rule_id, s.rule_version, s.setup_name,
        s.direction, LD.entryPrice(s), LD.stopPrice(s), t1 ? t1.price : null, LD.signalRR(s),
        s.status, o.reason != null ? o.reason : null, o.r != null ? o.r : null,
        o.mfe_r != null ? o.mfe_r : null, o.mae_r != null ? o.mae_r : null,
        o.bars_to_target != null ? o.bars_to_target : null, s.source, s.rulebook_status
      ];
      lines.push(row.map(csvCell).join(","));
    });
    return lines.join("\n") + "\n";
  }

  function filterBarHtml(state, items, shownCount, total) {
    var f = state.filters || defaultFilters();
    var syms = {}, rules = {};
    (items || []).forEach(function (s) {
      if (s && s.symbol) syms[s.symbol] = 1;
      if (s && s.rule_id) rules[s.rule_id] = s.setup_name || s.rule_id;
    });
    var symOpts = '<option value="all">все</option>' + Object.keys(syms).sort().map(function (s) {
      return '<option value="' + esc(s) + '"' + (f.symbol === s ? " selected" : "") + ">" + esc(LD.pairLabel(s)) + "</option>";
    }).join("");
    var ruleOpts = '<option value="all">все</option>' + Object.keys(rules).sort().map(function (r) {
      return '<option value="' + esc(r) + '"' + (f.rule === r ? " selected" : "") + ">" + esc(rules[r]) + "</option>";
    }).join("");
    var statusOpts = '<option value="all">все</option>' + LD.ALL_STATUSES.map(function (s) {
      return '<option value="' + s + '"' + (f.status === s ? " selected" : "") + ">" + esc(LD.statusLabel(s)) + "</option>";
    }).join("");
    var periods = PERIODS.map(function (p) {
      var on = (f.period || "30d") === p.id;
      return '<button class="ld-chip' + (on ? " on" : "") + '" type="button" data-action="journal-period" data-period="' +
        p.id + '" aria-pressed="' + (on ? "true" : "false") + '">' + esc(p.label) + "</button>";
    }).join("");
    var oos = hasOosField(items)
      ? '<label class="ld-check"><input type="checkbox" data-journal-oos="1"' + (f.oosOnly ? " checked" : "") + " /> только OOS</label>"
      : "";
    return '<div class="ld-filters ld-filters-journal">' +
      '<div class="ld-chips" role="group" aria-label="Период">' + periods + "</div>" +
      '<div class="ld-filter-right">' +
      '<label class="ld-select-label">Состояние <select class="ld-input" data-journal-filter="status">' + statusOpts + "</select></label>" +
      '<label class="ld-select-label">Сетап <select class="ld-input" data-journal-filter="rule">' + ruleOpts + "</select></label>" +
      '<label class="ld-select-label">Инструмент <select class="ld-input" data-journal-filter="symbol">' + symOpts + "</select></label>" +
      '<label class="ld-select-label">Направление <select class="ld-input" data-journal-filter="direction">' +
      '<option value="all"' + (f.direction === "all" ? " selected" : "") + '>все</option>' +
      '<option value="long"' + (f.direction === "long" ? " selected" : "") + ">LONG</option>" +
      '<option value="short"' + (f.direction === "short" ? " selected" : "") + ">SHORT</option></select></label>" +
      oos +
      '<span class="ld-count num">показано ' + shownCount + " из " + (isNum(total) ? total : shownCount) + "</span>" +
      (filtersActive(f) ? '<button class="btn btn-ghost" type="button" data-action="journal-reset">' + esc(LD.t("btn.resetFilters")) + "</button>" : "") +
      '<button class="btn" type="button" data-action="export-csv"' + (shownCount ? "" : " disabled") + ">" + esc(LD.t("btn.exportCsv")) + "</button>" +
      "</div></div>";
  }

  function compactVerdictBadge(sig) {
    var v = LD.signalVerdict(sig);
    if (v === "no_trade") return LD.statusBadge("no_trade");
    if (v === "preliminary") return LD.statusBadge("preliminary", { label: "предварительно" });
    return "";
  }

  function usdSubHtml(sig) {
    var dl = sig && sig.dollar_lots && typeof sig.dollar_lots === "object" ? sig.dollar_lots : null;
    if (!dl) return "";
    var note = LD.usdConversionNote(dl);
    var realized = LD.usdMapText(dl, "realized_usd", true);
    var profit = LD.usdMapText(dl, "profit_usd", true);
    var risk = LD.usdMapText(dl, "risk_usd", false);
    if (realized !== "—") {
      return '<div class="ld-usd-sub" title="' + esc("профит в $ для лота 0.01 / 0.03: реализовано, нетто" +
        (note ? "; " + note : "")) + '">' + LD.usdMapHtml(dl, "realized_usd", true) + "</div>";
    }
    if (profit !== "—") {
      return '<div class="ld-usd-sub" title="' + esc("профит в $ для лота 0.01 / 0.03: потенциал у цели" +
        (risk !== "—" ? "; риск " + risk : "") + (note ? "; " + note : "")) + '">' +
        '<span class="dim">→</span> ' + LD.usdMapHtml(dl, "profit_usd", true) + "</div>";
    }
    return "";
  }

  function usdNoteHtml(items) {
    var any = (items || []).some(function (s) {
      var dl = s && s.dollar_lots;
      return dl && dl.conversion && dl.conversion.source === "estimated";
    });
    return '<div class="hint ld-journal-usd-note">Профит в $ — для лота 0.01 и 0.03 по контракту инструмента: ' +
      "у закрытых — реализовано (нетто, как R), у открытых — потенциал у цели." +
      (any ? " Для JPY/CHF/EUR курс конвертации оценочный (текущая котировка, не курс брокера)." : "") +
      "</div>";
  }

  function rowHtml(sig, state, pr, showOos) {
    var o = sig.outcome || null;
    var r = o && isNum(o.r) ? o.r : null;
    var reasonMap = { tp: "тейк", sl: "стоп", timeout: "истёк", invalidated: "отменён" };
    var t1 = LD.targetsOf(sig)[0];
    var expanded = !!(state.expanded && state.expanded[sig.id]);
    var oosCell = sig.oos === undefined ? '<span class="dim">—</span>' : (sig.oos ? "да" : "нет");
    var exitTime = o && o.exit_at_utc ? LD.fmtTimeMSK(o.exit_at_utc) : "—";
    var bars = o && isNum(o.bars_to_target) ? o.bars_to_target + " бар." : "—";
    var diaryEntry = diaryData(state).byId[sig.id] || null;
    var main = '<tr class="ld-row-expandable' + (expanded ? " is-open" : "") + '" data-signal-id="' + esc(sig.id) + '">' +
      '<td class="num-cell"><button class="ld-expand-btn" type="button" data-action="toggle-signal" data-id="' + esc(sig.id) +
      '" aria-expanded="' + (expanded ? "true" : "false") + '">' + (expanded ? "▾" : "▸") + " " +
      esc(LD.fmtDateTimeMSK(sig.known_at_utc || sig.created_at_utc)) + "</button></td>" +
      "<td>" + esc(LD.pairLabel(sig.symbol)) + "</td>" +
      "<td>" + esc(sig.tf || "—") + "</td>" +
      "<td><div>" + esc(sig.setup_name || sig.rule_id || "—") + " " + LD.sourceBadge(sig) + '</div><div class="setup-id dim mono">' + esc((sig.rule_id || "—") + "·v" + (sig.rule_version != null ? sig.rule_version : "—")) + "</div></td>" +
      '<td><span class="tone-' + (LD.signalDirection(sig) === "long" ? "good" : LD.signalDirection(sig) === "short" ? "short" : "mut") + '">' +
      esc(LD.dirText(sig)) + (LD.dirGlyph(sig) ? " " + LD.dirGlyph(sig) : "") + "</span></td>" +
      '<td class="num-cell">' + esc(fmtPrice(LD.entryPrice(sig), pr)) + "</td>" +
      '<td class="num-cell">' + esc(fmtPrice(LD.stopPrice(sig), pr)) + "</td>" +
      '<td class="num-cell">' + (t1 ? esc(fmtPrice(t1.price, pr)) : '<span class="dim">—</span>') + "</td>" +
      "<td>" + LD.statusBadge(sig.status) + " " + compactVerdictBadge(sig) + diaryBadge(diaryEntry) + "</td>" +
      "<td>" + (o ? esc(reasonMap[o.reason] || o.reason || "—") : '<span class="dim">—</span>') + "</td>" +
      '<td class="num-cell">' + (r !== null ? LD.rHtml(r) : '<span class="dim">—</span>') + usdSubHtml(sig) + "</td>" +
      '<td class="num-cell" title="' + esc(exitTime + " MSK") + '">' + esc(bars) + "</td>" +
      (showOos ? "<td>" + oosCell + "</td>" : "") + "</tr>";
    var detail = "";
    if (expanded) {
      detail = '<tr class="ld-detail-row"><td colspan="' + (showOos ? 13 : 12) + '">' + U().briefHtml(sig, {
        precision: pr, expandable: true, outcome: true, immutable: true
      }) + (LD.plan && LD.plan.blockHtml ? LD.plan.blockHtml(sig, state, { diary: false }) : "") +
        diaryControlsHtml(sig, state) + "</td></tr>";
    }
    return main + detail;
  }

  function render(state) {
    state = state || {};
    var items = Array.isArray(state.items) ? state.items : [];
    var total = isNum(state.total) ? Number(state.total) : items.length;
    if (state.loading) {
      return '<div class="ld-page-head"><h1 class="ld-h1">Журнал сигналов</h1></div>' +
        '<div class="ld-loading" aria-busy="true"><div class="ld-loading-note">' + esc(LD.t("state.loading")) + "</div>" +
        U().skeleton({ kind: "rows", rows: 8 }) + "</div>";
    }
    if (state.error && !items.length) {
      return '<div class="ld-page-head"><h1 class="ld-h1">Журнал сигналов</h1></div>' +
        U().banner({ kind: "error", text: "Не удалось загрузить журнал: " + (state.error.message || "ошибка сети"), action: "retry" }) +
        U().errorBlock({ title: "Не удалось загрузить журнал", hint: state.error.message || "Проверьте соединение с desk_app.", action: "retry" });
    }
    var parts = [];
    var todayStart = new Date();
    var nowMs = typeof state.nowMs === "number" ? state.nowMs : Date.now();
    var todayCount = 0;
    items.forEach(function (s) {
      var t = Date.parse(s && (s.known_at_utc || s.created_at_utc) || "");
      if (isFinite(t) && nowMs - t < 86400 * 1000) todayCount++;
    });
    parts.push('<div class="ld-page-head"><h1 class="ld-h1">Журнал сигналов</h1>' +
      '<span class="ld-count num">' + total + " " + "записей" + (todayCount ? " · " + todayCount + " за сегодня" : "") + "</span></div>");
    if (state.error) {
      parts.push(U().banner({ kind: "error", text: "Не удалось загрузить журнал: " + (state.error.message || "ошибка сети") + ". Показаны последние данные.", action: "retry" }));
    }
    var tr = LD.trainingOf(state.training) || LD.trainingOf(state);
    if (tr) parts.push(U().trainingBanner(tr));
    if (!items.length) {
      parts.push(U().panel("", U().empty({
        title: "Сигналов пока нет.",
        hint: "Первый сигнал появится, когда сетап перейдёт в \"вход\".",
        href: "#/now", actionLabel: "Открыть Сейчас"
      }), { cls: "panel-journal" }));
      return parts.join("");
    }
    var f = state.filters || defaultFilters();
    var filtered = filterItems(items, f, nowMs);
    var showOos = hasOosField(items);
    var more = "";
    if (total > items.length) {
      var btn = state.loadingMore
        ? '<button class="btn" type="button" disabled>Загружаю…</button>'
        : '<button class="btn" type="button" data-action="journal-more">Показать ещё</button>';
      more = '<div class="ld-journal-more"><span class="ld-count num">загружено ' + items.length + " из " + total + "</span>" + btn + "</div>" +
        (state.errorMore ? U().banner({ kind: "error", text: "Не удалось загрузить следующую порцию: " + (state.errorMore.message || "ошибка сети") + ".", action: "journal-more", actionLabel: "Повторить" }) : "");
    }
    parts.push(diarySummaryHtml(state));
    parts.push(U().panel("", filterBarHtml(state, items, filtered.length, total) +
      (filtered.length
        ? '<div class="ld-table-wrap ld-table-scroll"><table class="ld-table ld-table-journal"><thead><tr>' +
          '<th class="num-cell">Время (MSK)</th><th>Инструмент</th><th>ТФ</th><th>Сетап</th><th>Направление</th>' +
          '<th>Вход</th><th>Стоп</th><th>Цель</th><th>Состояние</th><th>Исход</th><th title="R и профит в $ для лота 0.01 / 0.03">R · $ 0.01/0.03</th><th>До исхода</th>' +
          (showOos ? "<th>OOS</th>" : "") +
          "</tr></thead><tbody>" +
          filtered.map(function (s) { return rowHtml(s, state, LD.defaultPrecision(s.symbol), showOos); }).join("") +
          "</tbody></table></div>" + more + usdNoteHtml(filtered)
        : U().empty({
          title: "Ничего не найдено по выбранному фильтру.",
          hint: "Измените фильтр или сбросьте его.",
          action: "journal-reset", actionLabel: LD.t("btn.resetFilters")
        })), { cls: "panel-journal", id: "journalPanel" }));
    return parts.join("");
  }

  LD.views = LD.views || {};
  LD.views.journal = {
    PERIODS: PERIODS,
    DIARY_ACTIONS: DIARY_ACTIONS,
    DIARY_EMPTY_TITLE: DIARY_EMPTY_TITLE,
    defaultFilters: defaultFilters,
    filterItems: filterItems,
    filtersActive: filtersActive,
    toCSV: toCSV,
    diaryData: diaryData,
    diaryControlsHtml: diaryControlsHtml,
    diarySummaryHtml: diarySummaryHtml,
    render: render
  };
})();
