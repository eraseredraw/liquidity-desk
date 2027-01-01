/* liquidity-desk SPA — screen «Гипотезы» (#/hypotheses). Data: /api/desk/hypotheses*. */
(function () {
  var root = typeof window !== "undefined" ? window : globalThis;
  var LD = (root.LD = root.LD || {});
  var esc = LD.esc, isNum = LD.isNum, fmtNum = LD.fmtNum;
  var U = function () { return LD.ui; };

  var EMPTY_TEXT = "Реестр гипотез ещё не считался — запусти python -m liquidity_desk.desk.hypotheses run";
  var TF_ORDER = ["15m", "1h", "4h", "1d"];
  var HORIZON_ORDER = ["intraday", "swing"];
  var HORIZON_RU = { intraday: "интрадей", swing: "свинг" };
  var STATUS_META = {
    candidate: { label: "кандидат", tone: "acc", sym: "◆", order: 0 },
    promoted: { label: "в форварде", tone: "good", sym: "●", order: 1 },
    insufficient: { label: "недостаточно данных", tone: "dim", sym: "…", order: 2 },
    rejected: { label: "отклонено", tone: "short-outline", sym: "✕", order: 3 }
  };
  var STATUS_ORDER = ["all", "candidate", "promoted", "insufficient", "rejected"];
  var GATE_DEFS = [
    { key: "fdr_q", label: "FDR q ≤ 0.05" },
    { key: "dsr", label: "DSR ≥ 0.95" },
    { key: "pbo", label: "PBO < 0.5" },
    { key: "ci_positive", label: "Нижняя граница 95% CI > 0" },
    { key: "symbols_positive", label: "Положительных символов ≥ 6 из 10" },
    { key: "years_positive", label: "Положительных лет ≥ 50%" }
  ];

  function effectiveStatus(h) {
    if (!h || typeof h !== "object") return "insufficient";
    if (h.promoted_to_forward === true) return "promoted";
    var st = String(h.status || "").toLowerCase();
    if (st === "promoted" || st === "candidate" || st === "rejected" || st === "insufficient") return st;
    return "insufficient";
  }
  function statusMeta(h) {
    var key = effectiveStatus(h);
    return Object.assign({ key: key }, STATUS_META[key]);
  }
  function statusBadge(h) {
    var meta = statusMeta(h);
    return '<span class="ld-status hyp-status" data-hyp-status="' + esc(meta.key) +
      '" data-tone="' + meta.tone + '"><span class="ld-status-sym" aria-hidden="true">' +
      meta.sym + "</span>" + esc(meta.label) + "</span>";
  }
  function horizonLabel(v) {
    var key = String(v || "");
    return HORIZON_RU[key] || key || "—";
  }
  function defaultFilters() {
    return { status: "all", horizon: "all", tf: "all" };
  }
  function filterHypotheses(list, filters) {
    filters = filters || {};
    var items = Array.isArray(list) ? list : [];
    return items.filter(function (h) {
      if (!h || typeof h !== "object") return false;
      if (filters.status && filters.status !== "all" && effectiveStatus(h) !== filters.status) return false;
      if (filters.horizon && filters.horizon !== "all" && String(h.horizon || "") !== filters.horizon) return false;
      if (filters.tf && filters.tf !== "all" && String(h.tf || "") !== filters.tf) return false;
      return true;
    });
  }
  function metricNum(h, key) {
    var m = h && h.metrics && typeof h.metrics === "object" ? h.metrics : {};
    return isNum(m[key]) ? Number(m[key]) : null;
  }
  function sortHypotheses(list, sort) {
    sort = sort || { key: "default", dir: "asc" };
    var arr = (Array.isArray(list) ? list : []).slice();
    var key = sort.key || "default";
    var dir = sort.dir === "desc" ? -1 : 1;
    function idOf(h) { return String(h && h.id != null ? h.id : ""); }
    if (key === "avg_r_net") {
      arr.sort(function (a, b) {
        var av = metricNum(a, "avg_r_net"), bv = metricNum(b, "avg_r_net");
        if (av === null && bv === null) return idOf(a).localeCompare(idOf(b));
        if (av === null) return 1;
        if (bv === null) return -1;
        return ((av - bv) * dir) || idOf(a).localeCompare(idOf(b));
      });
    } else if (key === "status") {
      arr.sort(function (a, b) {
        var ao = STATUS_META[effectiveStatus(a)].order;
        var bo = STATUS_META[effectiveStatus(b)].order;
        return ((ao - bo) * dir) || idOf(a).localeCompare(idOf(b));
      });
    }
    return arr;
  }
  function computeCounts(list, fallback) {
    var items = Array.isArray(list) ? list.filter(function (h) { return h && typeof h === "object"; }) : [];
    var counts = { total: items.length, candidate: 0, rejected: 0, insufficient: 0, promoted: 0 };
    items.forEach(function (h) {
      var st = effectiveStatus(h);
      if (counts[st] !== undefined) counts[st] += 1;
    });
    if (!items.length && fallback && typeof fallback === "object") {
      var out = {};
      Object.keys(counts).forEach(function (k) {
        out[k] = isNum(fallback[k]) ? Number(fallback[k]) : counts[k];
      });
      return out;
    }
    return counts;
  }

  /* ---------- графики (SVG, без DOM) ---------- */
  function cleanPoints(points) {
    if (!Array.isArray(points)) return [];
    return points.filter(function (p) { return p && isNum(p.r); })
      .map(function (p) { return { t: p.t != null ? p.t : null, r: Number(p.r) }; });
  }
  function sparkline(points, opts) {
    opts = opts || {};
    var pts = cleanPoints(points);
    if (!pts.length) return '<span class="dim hyp-spark-empty">—</span>';
    var W = opts.width || 120, H = opts.height || 34, PAD = 3;
    var vals = pts.map(function (p) { return p.r; });
    var last = vals[vals.length - 1];
    var color = last >= 0 ? "var(--good)" : "var(--short)";
    if (vals.length === 1) {
      var cx = (W / 2).toFixed(1), cy = (H / 2).toFixed(1);
      return '<svg class="hyp-spark" viewBox="0 0 ' + W + " " + H +
        '" preserveAspectRatio="none" role="img" aria-label="Equity: ' + esc(LD.fmtR(last)) + '">' +
        '<line x1="' + PAD + '" y1="' + cy + '" x2="' + (W - PAD) + '" y2="' + cy +
        '" stroke="var(--line)" stroke-dasharray="3 3" stroke-width="1" />' +
        '<circle cx="' + cx + '" cy="' + cy + '" r="2.5" fill="' + color + '" /></svg>';
    }
    var lo = Math.min.apply(null, vals.concat([0]));
    var hi = Math.max.apply(null, vals.concat([0]));
    if (hi === lo) hi = lo + 1;
    function x(i) { return PAD + i * (W - 2 * PAD) / (vals.length - 1); }
    function y(v) { return PAD + (hi - v) / (hi - lo) * (H - 2 * PAD); }
    var coords = vals.map(function (v, i) { return x(i).toFixed(1) + "," + y(v).toFixed(1); }).join(" ");
    var zeroY = y(0).toFixed(1);
    return '<svg class="hyp-spark" viewBox="0 0 ' + W + " " + H +
      '" preserveAspectRatio="none" role="img" aria-label="Equity: ' + esc(LD.fmtR(last)) + '">' +
      '<line x1="' + PAD + '" y1="' + zeroY + '" x2="' + (W - PAD) + '" y2="' + zeroY +
      '" stroke="var(--line)" stroke-dasharray="3 3" stroke-width="1" />' +
      '<polyline fill="none" stroke="' + color + '" stroke-width="1.6" points="' + coords +
      '" vector-effect="non-scaling-stroke" /></svg>';
  }
  function equityChart(points) {
    var pts = cleanPoints(points);
    if (!pts.length) return '<div class="hint">Кривая equity появится после первых сделок.</div>';
    var W = 640, H = 150, PAD = 10;
    var vals = pts.map(function (p) { return p.r; });
    var last = vals[vals.length - 1];
    var lo = Math.min.apply(null, vals.concat([0]));
    var hi = Math.max.apply(null, vals.concat([0]));
    if (hi === lo) hi = lo + 1;
    function x(i) { return vals.length === 1 ? W / 2 : PAD + i * (W - 2 * PAD) / (vals.length - 1); }
    function y(v) { return PAD + (hi - v) / (hi - lo) * (H - 2 * PAD); }
    var coords = vals.map(function (v, i) { return x(i).toFixed(1) + "," + y(v).toFixed(1); }).join(" ");
    var zeroY = y(0).toFixed(1);
    var color = last >= 0 ? "var(--good)" : "var(--short)";
    var dots = vals.length <= 40 ? vals.map(function (v, i) {
      return '<circle cx="' + x(i).toFixed(1) + '" cy="' + y(v).toFixed(1) +
        '" r="2.2" fill="' + (v >= 0 ? "var(--good)" : "var(--short)") + '" />';
    }).join("") : "";
    return '<div class="hyp-equity">' +
      '<svg class="hyp-equity-svg" viewBox="0 0 ' + W + " " + H +
      '" preserveAspectRatio="none" role="img" aria-label="Кривая equity: итог ' + esc(LD.fmtR(last)) + '">' +
      '<line x1="' + PAD + '" y1="' + zeroY + '" x2="' + (W - PAD) + '" y2="' + zeroY +
      '" stroke="var(--line)" stroke-dasharray="4 4" stroke-width="1" />' +
      '<polyline fill="none" stroke="' + color + '" stroke-width="2" points="' + coords +
      '" vector-effect="non-scaling-stroke" />' + dots + "</svg>" +
      '<div class="hyp-equity-labels">' +
      '<span class="dim">старт ' + esc(LD.fmtR(vals[0])) + "</span>" +
      '<span class="dim">макс ' + esc(LD.fmtR(hi)) + "</span>" +
      '<span class="dim">мин ' + esc(LD.fmtR(lo)) + "</span>" +
      '<span class="num tone-' + LD.rTone(last) + '">итог ' + esc(LD.fmtR(last)) + "</span></div></div>";
  }

  /* ---------- шапка: счётчики и multiple testing ---------- */
  function countersHtml(counts) {
    var tiles = [
      { key: "total", label: "Всего", value: counts.total, tone: "mut", hint: "в реестре" },
      { key: "candidate", label: "Кандидаты", value: counts.candidate, tone: "acc", hint: "прошли гейты" },
      { key: "promoted", label: "В форварде", value: counts.promoted, tone: "good", hint: "paper-трекинг" },
      { key: "rejected", label: "Отклонено", value: counts.rejected, tone: "short", hint: "не прошли гейты" },
      { key: "insufficient", label: "Недостаточно данных", value: counts.insufficient, tone: "mut", hint: "мало сделок" }
    ];
    return '<div class="ld-kpi-strip-auto hyp-counters" id="hypCounters">' +
      tiles.map(function (t) {
        return U().kpiTile({ label: t.label, value: fmtNum(t.value, 0), hint: t.hint, tone: t.tone });
      }).join("") + "</div>";
  }
  function multipleTestingHtml(state, counts) {
    var mt = state.multiple_testing && typeof state.multiple_testing === "object" ? state.multiple_testing : {};
    var n = isNum(mt.n_tested) ? Number(mt.n_tested) : (isNum(counts.total) ? Number(counts.total) : 0);
    var q = isNum(mt.fdr_q) ? Number(mt.fdr_q) : 0.05;
    var text = "Проверено " + fmtNum(n, 0) + " гипотез; поправка BH-FDR q=" +
      fmtNum(q, 2) + "; кандидат — только прошедшая все гейты";
    var html = '<div class="ld-banner info hyp-mt-banner" role="status" id="hypMultipleTesting">' +
      '<span class="ld-banner-text">' + esc(text) + "</span></div>";
    if (mt.note && typeof mt.note === "string" && mt.note.trim()) {
      html += '<div class="hint hyp-mt-note">' + esc(mt.note) + "</div>";
    }
    return html;
  }

  /* ---------- фильтры и сортировка ---------- */
  function uniqueSorted(list, key, order) {
    var seen = {};
    list.forEach(function (h) {
      var v = h && h[key] != null ? String(h[key]) : "";
      if (v) seen[v] = true;
    });
    var vals = Object.keys(seen);
    vals.sort(function (a, b) {
      var ai = order.indexOf(a), bi = order.indexOf(b);
      if (ai === -1 && bi === -1) return a.localeCompare(b);
      if (ai === -1) return 1;
      if (bi === -1) return -1;
      return ai - bi;
    });
    return vals;
  }
  function filterRow(label, kind, options, current) {
    return '<div class="hyp-filter-row"><span class="ld-sec-label">' + esc(label) +
      '</span><div class="ld-chips hyp-chips">' +
      options.map(function (o) {
        var on = o.value === current;
        return '<button class="ld-chip' + (on ? " on" : "") +
          '" type="button" data-action="hyp-filter" data-filter-kind="' + esc(kind) +
          '" data-filter-value="' + esc(o.value) + '" aria-pressed="' + (on ? "true" : "false") + '">' +
          esc(o.label) + (o.count != null ? ' <span class="dim">' + esc(fmtNum(o.count, 0)) + "</span>" : "") +
          "</button>";
      }).join("") + "</div></div>";
  }
  function filtersHtml(state, all) {
    var filters = Object.assign(defaultFilters(), state.filters || {});
    var statusCounts = computeCounts(all);
    var statusOptions = STATUS_ORDER.map(function (st) {
      if (st === "all") return { value: "all", label: "Все", count: all.length };
      return { value: st, label: STATUS_META[st].label, count: statusCounts[st] };
    });
    var horizons = uniqueSorted(all, "horizon", HORIZON_ORDER);
    var tfs = uniqueSorted(all, "tf", TF_ORDER);
    var horizonOptions = [{ value: "all", label: "Все" }].concat(horizons.map(function (v) {
      return { value: v, label: horizonLabel(v) };
    }));
    var tfOptions = [{ value: "all", label: "Все" }].concat(tfs.map(function (v) {
      return { value: v, label: v };
    }));
    var sort = state.sort || { key: "default", dir: "asc" };
    var sortDefs = [
      { key: "default", label: "По реестру" },
      { key: "avg_r_net", label: "Avg R net" },
      { key: "status", label: "Статус" }
    ];
    var sortHtml = '<div class="hyp-filter-row"><span class="ld-sec-label">Сортировка</span>' +
      '<div class="ld-chips hyp-chips">' + sortDefs.map(function (s) {
        var on = sort.key === s.key;
        var arrow = on ? (sort.dir === "desc" ? " ↓" : " ↑") : "";
        return '<button class="ld-chip' + (on ? " on" : "") +
          '" type="button" data-action="hyp-sort" data-sort="' + esc(s.key) +
          '" aria-pressed="' + (on ? "true" : "false") + '">' + esc(s.label) + arrow + "</button>";
      }).join("") + "</div></div>";
    return '<div class="hyp-filters" id="hypFilters">' +
      filterRow("Статус", "status", statusOptions, filters.status) +
      filterRow("Горизонт", "horizon", horizonOptions, filters.horizon) +
      filterRow("ТФ", "tf", tfOptions, filters.tf) +
      sortHtml + "</div>";
  }

  function ciText(m) {
    if (!m || typeof m !== "object") return "";
    var pair = null;
    if (Array.isArray(m.ci95) && m.ci95.length >= 2 && isNum(m.ci95[0]) && isNum(m.ci95[1])) pair = m.ci95;
    else if (Array.isArray(m.ci) && m.ci.length >= 2 && isNum(m.ci[0]) && isNum(m.ci[1])) pair = m.ci;
    if (pair) return LD.fmtRCI(pair);
    if (isNum(m.ci_low)) return LD.fmtR(m.ci_low);
    return "";
  }

  function renderList(state, all) {
    var filters = Object.assign(defaultFilters(), state.filters || {});
    var filtered = sortHypotheses(filterHypotheses(all, filters), state.sort);
    var body;
    if (!filtered.length) {
      body = '<div class="ld-empty"><div class="ld-empty-title">По выбранному фильтру гипотез нет.</div>' +
        '<div class="ld-empty-actions"><button class="btn btn-primary" type="button" data-action="hyp-reset-filters">Сбросить фильтры</button></div></div>';
    } else {
      var selectedId = state.selectedId || "";
      var rows = filtered.map(function (h) {
        var id = String(h.id != null ? h.id : "");
        var m = h.metrics && typeof h.metrics === "object" ? h.metrics : {};
        var isSel = id && id === selectedId;
        var family = [h.family, horizonLabel(h.horizon), h.tf].filter(Boolean).join(" · ");
        var ci = ciText(m);
        var oos = isNum(m.avg_r_net_oos) ? LD.rHtml(m.avg_r_net_oos) +
          ' <span class="dim">n=' + (isNum(m.n_oos) ? fmtNum(m.n_oos, 0) : "—") + "</span>"
          : '<span class="dim">—</span>';
        return '<tr class="hyp-row' + (isSel ? " is-selected" : "") + '" data-hyp-id="' + esc(id) + '">' +
          '<td class="hyp-cell-title"><button class="hyp-title-btn" type="button" data-action="hyp-select" data-id="' +
          esc(id) + '">' + esc(h.title || id || "—") + "</button>" +
          '<div class="hyp-meta"><span class="mono dim">' + esc(id || "—") + "</span>" +
          (family ? ' <span class="dim">· ' + esc(family) + "</span>" : "") + "</div></td>" +
          "<td>" + statusBadge(h) + "</td>" +
          '<td class="num-cell">' + (isNum(m.n) ? fmtNum(m.n, 0) : "—") + "</td>" +
          '<td class="num-cell">' + (isNum(m.avg_r_net) ? LD.rHtml(m.avg_r_net) : "—") + "</td>" +
          '<td class="num-cell">' + oos + "</td>" +
          '<td class="num-cell">' + (ci ? '<span class="mono">' + esc(ci) + "</span>" : '<span class="dim">—</span>') + "</td>" +
          '<td class="hyp-cell-spark">' + sparkline(h.equity) + "</td></tr>";
      }).join("");
      body = '<div class="ld-table-wrap"><table class="ld-table hyp-table"><thead><tr>' +
        "<th>Гипотеза</th><th>Статус</th><th class=\"num-cell\">n</th><th class=\"num-cell\">Avg R net</th>" +
        "<th class=\"num-cell\">OOS</th><th class=\"num-cell\">CI low (95%)</th><th>Equity</th>" +
        "</tr></thead><tbody>" + rows + "</tbody></table></div>";
    }
    return U().panel("Гипотезы реестра", filtersHtml(state, all) + body, {
      id: "hypList",
      aside: '<span class="dim">' + esc(fmtNum(filtered.length, 0)) + " из " + esc(fmtNum(all.length, 0)) + "</span>"
    });
  }

  /* ---------- детали: определение, гейты, метрики, сделки, форвард ---------- */
  function primitiveText(obj) {
    if (obj === null || obj === undefined) return "—";
    if (typeof obj === "string") return obj;
    if (typeof obj === "number" || typeof obj === "boolean") return String(obj);
    if (Array.isArray(obj)) {
      if (!obj.length) return "—";
      return obj.map(function (x) { return primitiveText(x); }).join(", ");
    }
    if (typeof obj === "object") {
      var type = obj.type != null ? String(obj.type) : "";
      var parts = [];
      Object.keys(obj).forEach(function (k) {
        if (k === "type") return;
        var v = obj[k];
        if (v === null || v === undefined) return;
        parts.push(k + "=" + primitiveText(v));
      });
      return [type].concat(parts).filter(Boolean).join(" · ") || "—";
    }
    return "—";
  }
  function filtersText(f) {
    if (!f || typeof f !== "object") return "без фильтров";
    var parts = [];
    Object.keys(f).forEach(function (k) {
      var v = f[k];
      if (v === null || v === undefined) return;
      if (Array.isArray(v) && !v.length) return;
      parts.push(k + ": " + primitiveText(v));
    });
    return parts.length ? parts.join("; ") : "без фильтров";
  }
  function symbolsText(s) {
    if (!Array.isArray(s) || !s.length) return "—";
    if (s.length === 1 && String(s[0]).toUpperCase() === "ALL") return "все инструменты";
    return s.map(function (x) { return String(x); }).join(", ");
  }
  function directionText(d) {
    if (d === "long") return "только лонг";
    if (d === "short") return "только шорт";
    if (d === "both") return "лонг и шорт";
    return d ? String(d) : "—";
  }
  function executionText(e) {
    if (e === "market") return "маркет";
    if (e === "maker_both") return "maker обе стороны (вход и цель лимитом)";
    return e ? String(e) : "маркет";
  }
  function definitionHtml(def) {
    if (!def || typeof def !== "object" || !Object.keys(def).length) {
      return '<div class="hint">Определение гипотезы не сохранено в реестре.</div>';
    }
    var rows = [
      U().kv("Семейство", esc(def.family || "—")),
      U().kv("Горизонт / ТФ", esc(horizonLabel(def.horizon || "—") + " · " + (def.tf || "—"))),
      U().kv("Инструменты", esc(symbolsText(def.symbols))),
      U().kv("Направление", esc(directionText(def.direction))),
      U().kv("Вход", esc(primitiveText(def.entry))),
      U().kv("Стоп", esc(primitiveText(def.stop))),
      U().kv("Цель", esc(primitiveText(def.target))),
      U().kv("Удержание", isNum(def.hold_bars) ? esc(fmtNum(def.hold_bars, 0) + " бар.") : "—"),
      U().kv("Исполнение", esc(executionText(def.execution))),
      U().kv("Фильтры", esc(filtersText(def.filters)))
    ];
    if (def.registered_at) rows.push(U().kv("Зарегистрирована", esc(String(def.registered_at))));
    var html = '<div class="ld-kv-grid hyp-def-grid">' + rows.join("") + "</div>";
    if (def.notes) {
      html += '<div class="hyp-notes"><div class="ld-sec-label">Обоснование</div><p class="ld-text">' +
        esc(String(def.notes)) + "</p></div>";
    }
    return html;
  }

  function positiveFraction(value, totalMap, minCount) {
    var mapTotal = null;
    if (totalMap && typeof totalMap === "object") {
      mapTotal = Array.isArray(totalMap) ? totalMap.length : Object.keys(totalMap).length;
    }
    var isSymbols = minCount != null;
    var total = isSymbols ? 10 : (mapTotal !== null && mapTotal > 0 ? mapTotal : null);
    var pos = null;
    var fraction = null;
    if (typeof value === "boolean") return { pass: value, display: value ? "порог пройден" : "порог не пройден" };
    if (value && typeof value === "object" && !Array.isArray(value)) {
      var p = isNum(value.positive) ? Number(value.positive) : (isNum(value.count) ? Number(value.count) : null);
      var t = isNum(value.total) ? Number(value.total) : total;
      if (p !== null) {
        pos = p;
        if (t !== null) total = t;
      }
    } else if (typeof value === "string") {
      var m = /(\d+)\s*(?:\/|из)\s*(\d+)/.exec(value);
      if (m) {
        pos = Number(m[1]);
        total = Number(m[2]);
      }
    } else if (isNum(value)) {
      var num = Number(value);
      if (!isSymbols && num > 0 && num < 1) fraction = num;
      else if (!isSymbols && num === 1 && (total === null || total <= 1)) fraction = num;
      else pos = num;
    }
    if (fraction !== null) return { pass: fraction >= 0.5, display: fmtNum(fraction * 100, 0) + "%" };
    if (pos === null) return { pass: null, display: "—" };
    if (total !== null && total > 0) {
      var need = isSymbols ? minCount : Math.ceil(total * 0.5);
      return { pass: pos >= need, display: fmtNum(pos, 0) + "/" + fmtNum(total, 0) };
    }
    return { pass: isSymbols ? pos >= minCount : null, display: fmtNum(pos, 0) };
  }

  function gateResult(key, gates, ctx) {
    var v = gates ? gates[key] : null;
    if (key === "fdr_q") {
      if (typeof v === "boolean") return { pass: v, display: v ? "≤ 0.05" : "> 0.05" };
      if (isNum(v)) return { pass: Number(v) <= 0.05, display: "q=" + fmtNum(v, 3) };
      return { pass: null, display: "—" };
    }
    if (key === "dsr") {
      if (typeof v === "boolean") return { pass: v, display: v ? "≥ 0.95" : "< 0.95" };
      if (isNum(v)) return { pass: Number(v) >= 0.95, display: fmtNum(v, 3) };
      return { pass: null, display: "—" };
    }
    if (key === "pbo") {
      if (typeof v === "boolean") return { pass: v, display: v ? "< 0.5" : "≥ 0.5" };
      if (isNum(v)) return { pass: Number(v) < 0.5, display: fmtNum(v, 3) };
      return { pass: null, display: "—" };
    }
    if (key === "ci_positive") {
      if (typeof v === "boolean") {
        return { pass: v, display: v ? "нижняя граница > 0" : "нижняя граница ≤ 0" };
      }
      if (isNum(v)) return { pass: Number(v) > 0, display: LD.fmtR(v) };
      return { pass: null, display: "—" };
    }
    if (key === "symbols_positive") {
      return positiveFraction(v, ctx && ctx.per_symbol, 6);
    }
    if (key === "years_positive") {
      return positiveFraction(v, ctx && ctx.per_year, null);
    }
    return { pass: null, display: "—" };
  }

  function gatesHtml(d) {
    var gates = d.gates && typeof d.gates === "object" ? d.gates : {};
    var ctx = { metrics: d.metrics || {}, per_symbol: d.per_symbol || {}, per_year: d.per_year || {} };
    var rows = GATE_DEFS.map(function (def) {
      var res = gateResult(def.key, gates, ctx);
      var cls = res.pass === true ? "is-pass" : res.pass === false ? "is-fail" : "is-unknown";
      var mark = res.pass === true ? "✓" : res.pass === false ? "✕" : "?";
      var word = res.pass === true ? "пройден" : res.pass === false ? "не пройден" : "нет данных";
      return '<div class="hyp-gate ' + cls + '" data-gate="' + esc(def.key) + '">' +
        '<span class="hyp-gate-mark" aria-hidden="true">' + mark + "</span>" +
        '<span class="hyp-gate-label">' + esc(def.label) + "</span>" +
        '<span class="hyp-gate-val num">' + esc(res.display) + "</span>" +
        '<span class="hyp-gate-word">' + esc(word) + "</span></div>";
    }).join("");
    return '<div class="hyp-gates" id="hypGates">' + rows + "</div>";
  }

  function metricsHtml(d) {
    var m = d.metrics && typeof d.metrics === "object" ? d.metrics : {};
    var n = isNum(m.n) ? Number(m.n) : null;
    var nOos = isNum(m.n_oos) ? Number(m.n_oos) : (m.oos && isNum(m.oos.n) ? Number(m.oos.n) : null);
    var avgNet = isNum(m.avg_r_net) ? Number(m.avg_r_net) : null;
    var avgOos = isNum(m.avg_r_net_oos) ? Number(m.avg_r_net_oos)
      : (isNum(m.oos_avg_r_net) ? Number(m.oos_avg_r_net)
        : (m.oos && isNum(m.oos.avg_r_net) ? Number(m.oos.avg_r_net) : null));
    var hit = isNum(m.hit_rate) ? Number(m.hit_rate) : null;
    var hitOos = isNum(m.hit_rate_oos) ? Number(m.hit_rate_oos) : null;
    var trainCard = '<div class="hyp-metric-card"><div class="ld-sec-label">Train (вся выборка)</div>' +
      U().kv("Сделок", n !== null ? esc(fmtNum(n, 0)) : "—") +
      U().kv("Avg R net", avgNet !== null ? LD.rHtml(avgNet) : "—") +
      U().kv("Hit rate", hit !== null ? esc(LD.fmtRate(hit)) : "—") + "</div>";
    var oosCard = '<div class="hyp-metric-card"><div class="ld-sec-label">OOS (хвост 30%)</div>' +
      U().kv("Сделок", nOos !== null ? esc(fmtNum(nOos, 0)) : "—") +
      U().kv("Avg R net OOS", avgOos !== null ? LD.rHtml(avgOos) : "—") +
      U().kv("Hit rate OOS", hitOos !== null ? esc(LD.fmtRate(hitOos)) : "—") + "</div>";
    var ci = ciText(m);
    var rows = [
      U().kv("Сделок (n)", n !== null ? esc(fmtNum(n, 0)) : "—"),
      U().kv("OOS сделок (n_oos)", nOos !== null ? esc(fmtNum(nOos, 0)) : "—"),
      U().kv("Hit rate", hit !== null ? esc(LD.fmtRate(hit)) : "—"),
      U().kv("Средний R gross", isNum(m.avg_r_gross) ? LD.rHtml(m.avg_r_gross) : "—"),
      U().kv("Средний R net", avgNet !== null ? LD.rHtml(avgNet) : "—"),
      U().kv("OOS средний R net", avgOos !== null ? LD.rHtml(avgOos) : "—"),
      U().kv("CI low (95%)", ci ? esc(ci) : "—"),
      U().kv("Сумма R net", isNum(m.total_r_net) ? LD.rHtml(m.total_r_net) : "—"),
      U().kv("Max DD, R", isNum(m.max_dd_r) ? LD.rHtml(m.max_dd_r) : "—"),
      U().kv("Издержки, R/сделку", isNum(m.cost_r_avg) ? LD.rHtml(m.cost_r_avg) : "—")
    ];
    return '<div class="hyp-metrics">' +
      '<div class="hyp-metric-cards">' + trainCard + oosCard + "</div>" +
      '<div class="ld-kv-grid hyp-metric-grid">' + rows.join("") + "</div></div>";
  }

  function seriesRows(data, isYear) {
    if (!data) return [];
    var rawRows = [];
    if (Array.isArray(data)) {
      data.forEach(function (x) {
        if (!x || typeof x !== "object") return;
        var key = isYear ? (x.year != null ? x.year : x.key) : (x.symbol != null ? x.symbol : x.key);
        rawRows.push({ key: key != null ? String(key) : "—", raw: x });
      });
    } else if (typeof data === "object") {
      Object.keys(data).forEach(function (k) {
        var v = data[k];
        rawRows.push({ key: k, raw: v && typeof v === "object" && !Array.isArray(v) ? v : { avg_r_net: v } });
      });
    }
    return rawRows.map(function (r) {
      var raw = r.raw || {};
      return {
        key: r.key,
        n: isNum(raw.n) ? Number(raw.n) : null,
        avg_r_net: isNum(raw.avg_r_net) ? Number(raw.avg_r_net) : (isNum(raw.avg_r) ? Number(raw.avg_r) : null),
        total_r_net: isNum(raw.total_r_net) ? Number(raw.total_r_net) : (isNum(raw.sum_r) ? Number(raw.sum_r) : null),
        hit_rate: isNum(raw.hit_rate) ? Number(raw.hit_rate) : null
      };
    });
  }
  function seriesTableHtml(data, isYear, emptyText) {
    var rows = seriesRows(data, isYear);
    if (!rows.length) return '<div class="hint">' + esc(emptyText) + "</div>";
    rows.sort(function (a, b) {
      if (isYear) return a.key.localeCompare(b.key);
      var av = a.avg_r_net === null ? -Infinity : a.avg_r_net;
      var bv = b.avg_r_net === null ? -Infinity : b.avg_r_net;
      return (bv - av) || a.key.localeCompare(b.key);
    });
    var keyLabel = isYear ? "Год" : "Инструмент";
    var body = rows.map(function (r) {
      return "<tr><td>" + esc(isYear ? r.key : LD.pairLabel(r.key)) + "</td>" +
        '<td class="num-cell">' + (r.n !== null ? fmtNum(r.n, 0) : "—") + "</td>" +
        '<td class="num-cell">' + (r.avg_r_net !== null ? LD.rHtml(r.avg_r_net) : "—") + "</td>" +
        '<td class="num-cell">' + (r.total_r_net !== null ? LD.rHtml(r.total_r_net) : "—") + "</td>" +
        '<td class="num-cell">' + (r.hit_rate !== null ? esc(LD.fmtRate(r.hit_rate)) : "—") + "</td></tr>";
    }).join("");
    return '<div class="ld-table-wrap"><table class="ld-table hyp-series-table"><thead><tr>' +
      "<th>" + keyLabel + '</th><th class="num-cell">n</th><th class="num-cell">Avg R net</th>' +
      '<th class="num-cell">Сумма R</th><th class="num-cell">Hit rate</th></tr></thead><tbody>' +
      body + "</tbody></table></div>";
  }

  function exitReasonText(v) {
    if (v === null || v === undefined || v === "") return "—";
    var key = String(v).toLowerCase();
    if (key === "timeout" || key === "closed_timeout" || key === "hold_bars") return "таймаут";
    if (key === "tp" || key === "target" || key === "closed_tp") return "цель";
    if (key === "sl" || key === "stop" || key === "closed_sl") return "стоп";
    if (key === "be" || key === "breakeven") return "безубыток";
    return String(v);
  }
  function tradeTime(v) {
    if (v === null || v === undefined || v === "") return "—";
    if (typeof v === "number") {
      var ms = v > 1e12 ? v : v * 1000;
      try { return LD.fmtDateTimeMSK(new Date(ms).toISOString()); } catch (e) { return "—"; }
    }
    var s = String(v);
    if (isFinite(Date.parse(s))) return LD.fmtDateTimeMSK(s);
    return s;
  }
  function tradesTableHtml(trades) {
    var list = Array.isArray(trades) ? trades.filter(function (t) { return t && typeof t === "object"; }) : [];
    if (!list.length) return '<div class="hint">Сделок пока нет.</div>';
    var rows = list.slice(0, 50).map(function (t) {
      var outcome = t.outcome && typeof t.outcome === "object" ? t.outcome : {};
      var net = isNum(t.net_r) ? t.net_r
        : (isNum(t.r) ? t.r
          : (isNum(outcome.net_r) ? outcome.net_r : (isNum(outcome.r) ? outcome.r : null)));
      var gross = isNum(t.gross_r) ? t.gross_r : (isNum(t.r_gross) ? t.r_gross : null);
      var cost = isNum(t.cost_r) ? t.cost_r : null;
      var when = t.entry_time || t.bar_time || t.entry_at_utc || t.opened_at_utc || t.time || t.t || null;
      var side = t.side || t.direction || "";
      var sideLabel = side === "long" ? "LONG" : side === "short" ? "SHORT" : (side ? String(side) : "—");
      var symbol = t.symbol || t.instrument || "—";
      var reason = t.exit_reason || t.reason || outcome.exit_reason || t.exit || null;
      return "<tr><td class=\"mono\">" + esc(tradeTime(when)) + "</td>" +
        "<td>" + esc(symbol === "—" ? "—" : LD.pairLabel(symbol)) + "</td>" +
        "<td>" + esc(sideLabel) + "</td>" +
        '<td class="num-cell">' + (gross !== null ? LD.rHtml(gross) : "—") + "</td>" +
        '<td class="num-cell">' + (net !== null ? LD.rHtml(net) : "—") + "</td>" +
        '<td class="num-cell">' + (cost !== null ? LD.rHtml(-Math.abs(cost)) : "—") + "</td>" +
        "<td>" + esc(exitReasonText(reason)) + "</td></tr>";
    }).join("");
    return '<div class="ld-table-wrap"><table class="ld-table hyp-trades-table"><thead><tr>' +
      "<th>Время (MSK)</th><th>Инструмент</th><th>Направление</th>" +
      '<th class="num-cell">Gross R</th><th class="num-cell">Net R</th>' +
      '<th class="num-cell">Издержки</th><th>Выход</th></tr></thead><tbody>' +
      rows + "</tbody></table></div>";
  }

  function forwardPaperHtml(fp) {
    if (!fp || typeof fp !== "object") return "";
    var when = fp.promoted_at_utc || fp.started_at_utc || fp.since_utc || null;
    return U().panel("Форвард (paper)",
      '<div class="hyp-forward-head"><span class="ld-status" data-tone="good"><span class="ld-status-sym" aria-hidden="true">●</span>в форварде</span>' +
      (when ? '<span class="dim">с ' + esc(LD.fmtDateTimeMSK(when)) + " MSK</span>" : "") + "</div>" +
      '<div class="ld-kpi-strip-auto hyp-forward-kpi">' +
      U().kpiTile({ label: "Открыто", value: isNum(fp.n_open) ? fmtNum(fp.n_open, 0) : "—", hint: "paper-позиции" }) +
      U().kpiTile({ label: "Закрыто", value: isNum(fp.n_closed) ? fmtNum(fp.n_closed, 0) : "—", hint: "paper-сделки" }) +
      U().kpiTile({ label: "Avg R net", html: isNum(fp.avg_r_net) ? LD.rHtml(fp.avg_r_net) : "—", hint: isNum(fp.avg_r_net) ? "после издержек" : "мало данных" }) +
      "</div>" +
      '<div class="hint">Форвард — отдельный paper-трекинг гипотезы; он не меняет прод-журнал и не служит доказательством края.</div>',
      { id: "hypForward", cls: "panel-forward hyp-forward" });
  }

  function promoteArea(state, d) {
    var id = String(d.id != null ? d.id : "");
    var html = "";
    if (effectiveStatus(d) === "candidate") {
      var busy = state.promotingId === id;
      html += '<div class="hyp-actions">' +
        '<button class="btn btn-primary" type="button" data-action="hyp-promote" data-id="' + esc(id) + '"' +
        (busy ? " disabled" : "") + ">" + (busy ? "Отправляю…" : "В форвард (paper)") + "</button>" +
        '<span class="dim hyp-actions-hint">Paper-трекинг на новых барах; прод-журнал, rulebook и алерты не меняются.</span></div>';
    }
    var err = state.promoteError;
    if (err && (!err.id || err.id === id)) {
      html += U().banner({
        kind: "error",
        text: "Не удалось продвинуть в форвард: " + (err.message || "ошибка сети")
      });
    }
    if (state.promoteOk && state.promoteOk.id === id) {
      html += U().banner({ kind: "info", text: "Гипотеза продвинута в форвард (paper)." });
    }
    return html;
  }

  function renderDetail(state) {
    if (!state.selectedId) {
      return U().panel("Гипотеза",
        '<div class="hint">Выберите гипотезу в таблице — откроются определение, чек-лист гейтов, метрики train/OOS, вклад по символам и последние сделки.</div>',
        { id: "hypDetail" });
    }
    if (state.detailLoading) {
      return U().panel("Гипотеза",
        '<div class="ld-loading-note">Загружаю гипотезу…</div>' + U().skeleton({ kind: "blocks", blocks: 3 }),
        { id: "hypDetail" });
    }
    if (state.detailError) {
      return U().panel("Гипотеза",
        U().errorBlock({
          title: "Не удалось загрузить гипотезу",
          hint: state.detailError.message || "ошибка сети",
          action: "hyp-detail-retry"
        }),
        { id: "hypDetail" });
    }
    var d = state.detail;
    if (!d || typeof d !== "object") {
      return U().panel("Гипотеза", '<div class="hint">Данные гипотезы ещё не загружены.</div>', { id: "hypDetail" });
    }
    var id = String(d.id != null ? d.id : "");
    var meta = [d.family, horizonLabel(d.horizon), d.tf].filter(Boolean).join(" · ");
    var head = '<div class="hyp-detail-head">' +
      '<div class="hyp-detail-title-row"><h2 class="panel-title">' + esc(d.title || id || "—") + "</h2>" +
      statusBadge(d) + "</div>" +
      '<div class="hyp-meta"><span class="mono dim">' + esc(id || "—") + "</span>" +
      (meta ? ' <span class="dim">· ' + esc(meta) + "</span>" : "") +
      (d.definition && d.definition.registered_at ? ' <span class="dim">· реестр от ' + esc(String(d.definition.registered_at)) + "</span>" : "") +
      "</div></div>";
    var body = head + promoteArea(state, d);
    body += '<div class="hyp-section"><div class="ld-sec-label">Определение гипотезы</div>' +
      definitionHtml(d.definition) + "</div>";
    body += '<div class="hyp-section"><div class="ld-sec-label">Чек-лист гейтов</div>' +
      gatesHtml(d) + "</div>";
    body += '<div class="hyp-section"><div class="ld-sec-label">Метрики train / OOS</div>' +
      metricsHtml(d) + "</div>";
    var equity = Array.isArray(d.equity) && d.equity.length ? d.equity
      : (d.metrics && Array.isArray(d.metrics.equity) ? d.metrics.equity : []);
    body += '<div class="hyp-section"><div class="ld-sec-label">Equity (накопленный net R)</div>' +
      equityChart(equity) + "</div>";
    body += '<div class="hyp-section"><div class="ld-sec-label">Вклад по символам</div>' +
      seriesTableHtml(d.per_symbol || (d.metrics && d.metrics.per_symbol), false,
        "Разбивка по символам ещё не рассчитана.") + "</div>";
    body += '<div class="hyp-section"><div class="ld-sec-label">Вклад по годам</div>' +
      seriesTableHtml(d.per_year || (d.metrics && d.metrics.per_year), true,
        "Разбивка по годам ещё не рассчитана.") + "</div>";
    body += '<div class="hyp-section"><div class="ld-sec-label">Последние сделки</div>' +
      tradesTableHtml(d.trades || d.recent_trades) + "</div>";
    return U().panel("", body, { id: "hypDetail", cls: "hyp-detail" }) +
      forwardPaperHtml(d.forward_paper);
  }

  function render(state) {
    state = state || {};
    var head = '<div class="ld-page-head"><h1 class="ld-h1">Гипотезы</h1>' +
      '<span class="dim">Реестр заранее объявленных гипотез: детерминированный бэктест с издержками, строгие гейты и форвард (paper).</span></div>';
    if (state.loading) {
      return head + '<div class="ld-loading" aria-busy="true"><div class="ld-loading-note">Загружаю реестр гипотез…</div>' +
        U().skeleton({ kind: "kpi", count: 5 }) + U().skeleton({ kind: "rows", rows: 6 }) + "</div>";
    }
    var all = Array.isArray(state.hypotheses)
      ? state.hypotheses.filter(function (h) { return h && typeof h === "object"; })
      : [];
    if (state.error && !all.length) {
      return head + U().errorBlock({
        title: "Не удалось получить реестр гипотез",
        hint: state.error.message || "ошибка сети",
        action: "retry"
      });
    }
    var counts = computeCounts(all, state.counts);
    var parts = [head, countersHtml(counts), multipleTestingHtml(state, counts)];
    if (state.error) {
      parts.push(U().banner({
        kind: "warn",
        text: "Показаны последние загруженные данные: " + (state.error.message || "ошибка сети"),
        action: "retry"
      }));
    }
    if (state.updated_at_utc) {
      parts.push('<div class="hint hyp-updated">Реестр обновлён ' +
        esc(LD.fmtDateTimeMSK(state.updated_at_utc)) + " MSK</div>");
    }
    if (!all.length) {
      parts.push(U().panel("Реестр",
        U().empty({
          title: EMPTY_TEXT,
          hint: "Движок гипотез запишет результаты в var/desk_hypotheses.json; экран обновится после перезагрузки."
        }),
        { id: "hypEmpty" }));
      return parts.join("");
    }
    parts.push(renderList(state, all));
    parts.push(renderDetail(state));
    return parts.join("");
  }

  LD.views = LD.views || {};
  LD.views.hypotheses = {
    EMPTY_TEXT: EMPTY_TEXT,
    STATUS_META: STATUS_META,
    GATE_DEFS: GATE_DEFS,
    effectiveStatus: effectiveStatus,
    statusMeta: statusMeta,
    statusBadge: statusBadge,
    horizonLabel: horizonLabel,
    defaultFilters: defaultFilters,
    filterHypotheses: filterHypotheses,
    sortHypotheses: sortHypotheses,
    computeCounts: computeCounts,
    sparkline: sparkline,
    equityChart: equityChart,
    countersHtml: countersHtml,
    multipleTestingHtml: multipleTestingHtml,
    filtersHtml: filtersHtml,
    renderList: renderList,
    renderDetail: renderDetail,
    gatesHtml: gatesHtml,
    metricsHtml: metricsHtml,
    seriesTableHtml: seriesTableHtml,
    tradesTableHtml: tradesTableHtml,
    forwardPaperHtml: forwardPaperHtml,
    render: render
  };
})();
