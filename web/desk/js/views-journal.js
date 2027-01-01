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

  function rowHtml(sig, state, pr, showOos) {
    var o = sig.outcome || null;
    var r = o && isNum(o.r) ? o.r : null;
    var reasonMap = { tp: "тейк", sl: "стоп", timeout: "истёк", invalidated: "отменён" };
    var t1 = LD.targetsOf(sig)[0];
    var expanded = !!(state.expanded && state.expanded[sig.id]);
    var oosCell = sig.oos === undefined ? '<span class="dim">—</span>' : (sig.oos ? "да" : "нет");
    var exitTime = o && o.exit_at_utc ? LD.fmtTimeMSK(o.exit_at_utc) : "—";
    var bars = o && isNum(o.bars_to_target) ? o.bars_to_target + " бар." : "—";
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
      "<td>" + LD.statusBadge(sig.status) + " " + compactVerdictBadge(sig) + "</td>" +
      "<td>" + (o ? esc(reasonMap[o.reason] || o.reason || "—") : '<span class="dim">—</span>') + "</td>" +
      '<td class="num-cell">' + (r !== null ? LD.rHtml(r) : '<span class="dim">—</span>') + "</td>" +
      '<td class="num-cell" title="' + esc(exitTime + " MSK") + '">' + esc(bars) + "</td>" +
      (showOos ? "<td>" + oosCell + "</td>" : "") + "</tr>";
    var detail = "";
    if (expanded) {
      detail = '<tr class="ld-detail-row"><td colspan="' + (showOos ? 13 : 12) + '">' + U().briefHtml(sig, {
        precision: pr, expandable: true, outcome: true, immutable: true
      }) + "</td></tr>";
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
    parts.push(U().panel("", filterBarHtml(state, items, filtered.length, total) +
      (filtered.length
        ? '<div class="ld-table-wrap ld-table-scroll"><table class="ld-table ld-table-journal"><thead><tr>' +
          '<th class="num-cell">Время (MSK)</th><th>Инструмент</th><th>ТФ</th><th>Сетап</th><th>Направление</th>' +
          '<th>Вход</th><th>Стоп</th><th>Цель</th><th>Состояние</th><th>Исход</th><th>R</th><th>До исхода</th>' +
          (showOos ? "<th>OOS</th>" : "") +
          "</tr></thead><tbody>" +
          filtered.map(function (s) { return rowHtml(s, state, LD.defaultPrecision(s.symbol), showOos); }).join("") +
          "</tbody></table></div>" + more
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
    defaultFilters: defaultFilters,
    filterItems: filterItems,
    filtersActive: filtersActive,
    toCSV: toCSV,
    render: render
  };
})();
