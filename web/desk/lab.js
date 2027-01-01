/* Лаборатория — тестовая страница экспериментальных фич поверх /api/desk/lab/*.
 * Чистые функции рендера и расчётов экспортируются в window.Lab (тестируются в Node).
 * Браузерная обвязка (fetch/DOM) запускается только при наличии document. */
(function () {
  var root = typeof window !== "undefined" ? window : globalThis;
  var LD = root.LD || {};
  var esc = LD.esc, isNum = LD.isNum, fmtNum = LD.fmtNum, fmtSigned = LD.fmtSigned,
    fmtR = LD.fmtR, fmtPrice = LD.fmtPrice, fmtPct = LD.fmtPct, fmtRate = LD.fmtRate,
    fmtDateTimeMSK = LD.fmtDateTimeMSK, fmtAge = LD.fmtAge, fmtDuration = LD.fmtDuration;
  var NB = "\u00A0";
  var MINUS = "\u2212";

  var DEMO_BANNER_TEXT = "Лаборатория: API ещё не подключён — показаны демо-данные.";

  var TABS = [
    { id: "calc", label: "Калькулятор сделки" },
    { id: "whatif", label: "Что если" },
    { id: "heatmap", label: "Часы и дни" },
    { id: "regime", label: "Режим рынка" },
    { id: "montecarlo", label: "Монте-Карло" },
    { id: "forward", label: "Форвард-кривая" },
    { id: "diag", label: "Диагностика" }
  ];

  var CALC_DEFAULTS = {
    symbol: "BTCUSD", side: "", entry: "95000", stop: "94000",
    target: "97500", deposit: "1000", risk_pct: "1"
  };
  var MC_DEFAULTS = {
    winrate: "45", avg_win_r: "1.5", avg_loss_r: "1", n_trades: "100",
    deposit: "1000", risk_pct: "1", runs: "2000", seed: "42"
  };

  var DEMO_OPTIONS = {
    rules: ["orb_m15", "d1_breakout", "sweep_reclaim_m15"],
    symbols: ["BTCUSD", "ETHUSD", "EURUSD", "XAUUSD", "USDJPY"]
  };

  var SLICE_LABELS = {
    asia: "Азия", london: "Лондон", ny: "Нью-Йорк", off: "вне сессий",
    low: "низкая", mid: "средняя", high: "высокая",
    trend_up: "тренд вверх", trend_down: "тренд вниз", range: "боковик",
    backtest: "бэктест", forward: "форвард", all: "все"
  };
  var DOW_LABELS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];

  /* ---------- базовые утилиты ---------- */

  function merge() {
    var out = {};
    for (var i = 0; i < arguments.length; i++) {
      var src = arguments[i];
      if (!src || typeof src !== "object") continue;
      for (var k in src) if (Object.prototype.hasOwnProperty.call(src, k)) out[k] = src[k];
    }
    return out;
  }

  function clone(v) {
    return v == null ? v : JSON.parse(JSON.stringify(v));
  }

  function round(v, d) {
    if (v === null || v === undefined || !isFinite(Number(v))) return null;
    var p = Math.pow(10, d == null ? 4 : d);
    return Math.round(Number(v) * p) / p;
  }

  function toNum(v) {
    if (v === null || v === undefined || typeof v === "boolean") return null;
    if (typeof v === "string") {
      v = v.trim().replace(",", ".");
      if (v === "") return null;
    }
    var n = Number(v);
    return isFinite(n) ? n : null;
  }

  function pad2(n) { return n < 10 ? "0" + n : String(n); }

  function fmtRateAuto(v, digits) {
    if (!isNum(v)) return "—";
    var n = Number(v);
    var d = digits == null ? 0 : digits;
    if (n >= 0 && n <= 1) return fmtRate(n, d);
    return fmtPct(n, d);
  }

  function fmtProb(v) {
    if (!isNum(v)) return "—";
    var n = Number(v);
    return fmtRateAuto(n, Math.abs(n) < 0.1 ? 1 : 0);
  }

  function sliceLabel(v) {
    var k = String(v == null ? "" : v);
    return SLICE_LABELS[k] || k;
  }

  function regimeLabel(v) {
    return sliceLabel(v);
  }

  function precisionOf(symbol) {
    if (typeof LD.defaultPrecision === "function") {
      try { return LD.defaultPrecision(symbol); } catch (e) { return 2; }
    }
    return 2;
  }

  function fmtPriceAuto(v, symbol) {
    return fmtPrice(v, precisionOf(symbol));
  }

  function pairLabel(symbol) {
    if (typeof LD.pairLabel === "function") {
      try { return LD.pairLabel(symbol); } catch (e) { return String(symbol || "—"); }
    }
    return String(symbol || "—");
  }

  function buildQuery(params) {
    if (!params) return "";
    var parts = [];
    Object.keys(params).forEach(function (k) {
      var v = params[k];
      if (v === undefined || v === null || v === "") return;
      parts.push(encodeURIComponent(k) + "=" + encodeURIComponent(String(v)));
    });
    return parts.join("&");
  }

  function errorMessage(data, status) {
    if (data && typeof data === "object") {
      var e = data.error;
      if (typeof e === "string" && e) return e;
      if (e && typeof e === "object") {
        if (e.message) return String(e.message);
        if (e.code) return String(e.code);
      }
      if (data.message) return String(data.message);
      if (data.detail) return typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    }
    return status ? "HTTP " + status : "неизвестная ошибка";
  }

  function isUnavailable(err) {
    if (!err) return true;
    if (err.status === 404 || err.status === 405 || err.status === 501) return true;
    return err.code === "network" || err.code === "timeout" || err.code === "bad_json";
  }

  /* ---------- SVG-спарклайн ---------- */

  function sparkline(points, opts) {
    opts = opts || {};
    var list = Array.isArray(points) ? points.filter(function (p) { return p && isNum(p.r); }) : [];
    if (!list.length) {
      return '<div class="lab-spark-empty">' + esc(opts.empty || "Данных для кривой пока нет.") + "</div>";
    }
    var W = 600, H = 120, PAD = 10;
    var vals = list.map(function (p) { return Number(p.r); });
    var lo = Math.min.apply(null, vals.concat([0]));
    var hi = Math.max.apply(null, vals.concat([0]));
    if (hi === lo) hi = lo + 1;
    function x(i) { return PAD + (list.length === 1 ? (W - 2 * PAD) / 2 : i * (W - 2 * PAD) / (list.length - 1)); }
    function y(v) { return PAD + (hi - v) / (hi - lo) * (H - 2 * PAD); }
    var coords = vals.map(function (v, i) { return x(i).toFixed(1) + "," + y(v).toFixed(1); }).join(" ");
    var zeroY = y(0).toFixed(1);
    var last = vals[vals.length - 1];
    var color = last >= 0 ? "var(--good)" : "var(--short)";
    var dots = list.map(function (p, i) {
      var tip = (p.t ? fmtDateTimeMSK(p.t) + " MSK · " : "") + "итог " + fmtR(vals[i]);
      return '<circle cx="' + x(i).toFixed(1) + '" cy="' + y(vals[i]).toFixed(1) + '" r="3" fill="' +
        (vals[i] >= 0 ? "var(--good)" : "var(--short)") + '"><title>' + esc(tip) + "</title></circle>";
    }).join("");
    return '<div class="ld-spark-wrap">' +
      '<svg class="ld-spark" viewBox="0 0 ' + W + " " + H + '" preserveAspectRatio="none" role="img" aria-label="' +
      esc(opts.label || "Кривая R") + ": итог " + esc(fmtR(last)) + '">' +
      '<line x1="' + PAD + '" y1="' + zeroY + '" x2="' + (W - PAD) + '" y2="' + zeroY +
      '" stroke="var(--line)" stroke-dasharray="4 4" stroke-width="1" />' +
      '<polyline fill="none" stroke="' + color + '" stroke-width="2" points="' + coords + '" vector-effect="non-scaling-stroke" />' +
      dots + "</svg>" +
      '<div class="ld-spark-labels"><span class="dim">макс ' + esc(fmtR(hi)) + '</span><span class="dim">мин ' + esc(fmtR(lo)) + "</span></div></div>";
  }

  /* ---------- общие строители HTML ---------- */

  function panel(title, body, opts) {
    return LD.ui.panel(title, body, opts || {});
  }

  function kpi(label, value, opts) {
    opts = opts || {};
    return LD.ui.kpiTile({ label: label, value: value, tone: opts.tone, hint: opts.hint, html: opts.html, stale: opts.stale });
  }

  function demoBadge() {
    return '<span class="ld-status" data-tone="acc">демо-данные</span>';
  }

  function demoBanner() {
    return LD.ui.banner({
      kind: "stale",
      html: '<span class="lab-demo-badge">демо-данные</span>' + esc(DEMO_BANNER_TEXT)
    });
  }

  function sectionHead(title, note) {
    return '<div class="lab-head"><h1>' + esc(title) + "</h1>" +
      (note ? '<span class="lab-head-note">' + esc(note) + "</span>" : "") + "</div>";
  }

  function field(label, inputHtml, hint) {
    return '<label class="ld-field"><span class="ld-field-label">' + esc(label) + "</span>" + inputHtml +
      (hint ? '<span class="lab-field-hint">' + esc(hint) + "</span>" : "") + "</label>";
  }

  function textInput(id, value, attrs) {
    return '<input class="ld-input" id="' + esc(id) + '" name="' + esc(id) + '" type="text" inputmode="decimal" autocomplete="off" value="' +
      esc(value == null ? "" : value) + '"' + (attrs || "") + ">";
  }

  function selectInput(id, value, options, attrs) {
    var cur = value == null ? "" : String(value);
    var html = '<select class="ld-input" id="' + esc(id) + '" name="' + esc(id) + '"' + (attrs || "") + ">";
    (options || []).forEach(function (o) {
      var val = o && typeof o === "object" ? o.value : o;
      var label = o && typeof o === "object" ? o.label : o;
      html += '<option value="' + esc(val) + '"' + (String(val) === cur ? " selected" : "") + ">" + esc(label) + "</option>";
    });
    return html + "</select>";
  }

  function selectOptions(values, current, allLabel) {
    var out = [{ value: "", label: allLabel || "все" }];
    var seen = {};
    (Array.isArray(values) ? values : []).forEach(function (v) {
      if (v === "" || v == null) return;
      var s = String(v);
      if (seen[s]) return;
      seen[s] = 1;
      out.push({ value: s, label: sliceLabel(s) });
    });
    if (current && !seen[String(current)]) out.push({ value: String(current), label: sliceLabel(current) });
    return out;
  }

  function kvItem(label, valueHtml) {
    return LD.ui.kv(label, valueHtml);
  }

  function rToneOf(v) {
    return LD.rTone ? LD.rTone(v) : (isNum(v) ? (Number(v) > 0 ? "good" : Number(v) < 0 ? "short" : "mut") : "mut");
  }

  /* ---------- расчёт сделки (демо-режим, без сервера) ---------- */

  function parseCalcInputs(inp) {
    inp = inp || {};
    var symbol = String(inp.symbol || "").trim().toUpperCase();
    if (!symbol) return { ok: false, error: "Укажите инструмент" };
    var entry = toNum(inp.entry), stop = toNum(inp.stop), target = toNum(inp.target);
    var deposit = toNum(inp.deposit), riskPct = toNum(inp.risk_pct);
    if (entry === null || entry <= 0) return { ok: false, error: "Укажите цену входа больше нуля" };
    if (stop === null || stop <= 0) return { ok: false, error: "Укажите стоп больше нуля" };
    if (stop === entry) return { ok: false, error: "Стоп не может равняться входу" };
    if (deposit === null || deposit <= 0) return { ok: false, error: "Депозит должен быть больше нуля" };
    if (riskPct === null || riskPct <= 0) return { ok: false, error: "Риск в % должен быть больше нуля" };
    if (riskPct > 100) return { ok: false, error: "Риск в % не может быть больше 100" };
    var side = inp.side === "long" || inp.side === "short" ? inp.side : (stop < entry ? "long" : "short");
    if (side === "long" && stop > entry) return { ok: false, error: "Для long стоп должен быть ниже входа" };
    if (side === "short" && stop < entry) return { ok: false, error: "Для short стоп должен быть выше входа" };
    if (target !== null) {
      if (target <= 0) return { ok: false, error: "Цель должна быть больше нуля" };
      if (side === "long" && target <= entry) return { ok: false, error: "Для long цель должна быть выше входа" };
      if (side === "short" && target >= entry) return { ok: false, error: "Для short цель должна быть ниже входа" };
    }
    return { ok: true, symbol: symbol, entry: entry, stop: stop, target: target, deposit: deposit, riskPct: riskPct, side: side };
  }

  function symbolSpec(symbol) {
    var s = String(symbol || "").toUpperCase();
    if (/^(BTC|ETH|SOL|XRP|DOGE|ADA|BNB|LTC|DOT|AVAX|LINK|MATIC|TRX)/.test(s)) {
      return { lot: 1, minLot: 0.001, unit: "монета", cls: "крипта" };
    }
    if (/^(XAU|XAG)/.test(s)) return { lot: 100, minLot: 0.01, unit: "унция", cls: "металл" };
    if (/^[A-Z]{6}$/.test(s) && /(USD|JPY|EUR|GBP|AUD|NZD|CAD|CHF)/.test(s)) {
      return { lot: 100000, minLot: 0.01, unit: "ед. базы", cls: "форекс" };
    }
    return { lot: 1, minLot: 0.01, unit: "ед.", cls: "инструмент" };
  }

  function localCalc(input) {
    var p = parseCalcInputs(input);
    if (!p.ok) throw new Error(p.error);
    var spec = symbolSpec(p.symbol);
    var riskDistance = Math.abs(p.entry - p.stop);
    var rewardDistance = p.target !== null ? Math.abs(p.target - p.entry) : null;
    var rMultiple = rewardDistance !== null ? rewardDistance / riskDistance : null;
    var riskAmount = p.deposit * p.riskPct / 100;
    var units = riskAmount / riskDistance;
    var bps = 4.5;
    var costPrice = p.entry * bps / 10000;
    var costR = costPrice / riskDistance;
    var netR = rMultiple !== null ? rMultiple - costR : null;
    var breakeven = netR !== null && netR > 0 ? 1 / (1 + netR) : null;
    var lots = units / spec.lot;
    var warnings = [];
    if (costR > 0.1) warnings.push("Издержки съедают " + fmtNum(costR, 2) + "R — стоп слишком близко к входу.");
    if (lots < spec.minLot) warnings.push("Позиция меньше минимального лота (" + fmtNum(spec.minLot, 4) + ") — округление вверх увеличит риск.");
    return {
      symbol: p.symbol,
      entry: p.entry,
      stop: p.stop,
      target: p.target,
      side: p.side,
      risk_distance: round(riskDistance, 8),
      risk_pct_of_price: round(riskDistance / p.entry * 100, 4),
      reward_distance: rewardDistance !== null ? round(rewardDistance, 8) : null,
      r_multiple: rMultiple !== null ? round(rMultiple, 4) : null,
      cost_bps: bps,
      cost_price: round(costPrice, 8),
      cost_r: round(costR, 4),
      costs_measured: false,
      costs_source: "demo",
      breakeven_winrate: breakeven !== null ? round(breakeven, 4) : null,
      net_r_at_target: netR !== null ? round(netR, 4) : null,
      deposit: p.deposit,
      risk_pct: p.riskPct,
      risk_amount: round(riskAmount, 2),
      position_units: round(units, 6),
      position_lots: round(lots, 4),
      position_notional: round(units * p.entry, 2),
      warnings: warnings,
      notes: "Демо-расчёт в браузере: издержки приняты 4.5 bps, спецификация лота упрощена. Серверный расчёт недоступен."
    };
  }

  /* ---------- Монте-Карло (демо-режим, без сервера) ---------- */

  function mulberry32(seed) {
    var a = (Number(seed) >>> 0) || 1;
    return function () {
      a = (a + 0x6D2B79F5) >>> 0;
      var t = a;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function percentile(sorted, q) {
    if (!sorted || !sorted.length) return null;
    if (sorted.length === 1) return sorted[0];
    var idx = q * (sorted.length - 1);
    var lo = Math.floor(idx), hi = Math.ceil(idx);
    if (lo === hi) return sorted[lo];
    return sorted[lo] + (sorted[hi] - sorted[lo]) * (idx - lo);
  }

  function fmtBin(v) {
    var n = Number(v);
    var s = Math.abs(n).toFixed(1);
    return (n < 0 ? MINUS : "+") + s;
  }

  function parseMcInputs(inp) {
    inp = inp || {};
    var winPct = toNum(inp.winrate);
    var avgWin = toNum(inp.avg_win_r), avgLoss = toNum(inp.avg_loss_r);
    var nTrades = toNum(inp.n_trades), deposit = toNum(inp.deposit), riskPct = toNum(inp.risk_pct);
    var runs = toNum(inp.runs), seed = toNum(inp.seed);
    if (winPct === null || winPct < 0 || winPct > 100) return { ok: false, error: "Winrate должен быть от 0 до 100%" };
    if (avgWin === null || avgWin <= 0) return { ok: false, error: "Средний выигрыш должен быть больше 0R" };
    if (avgLoss === null || avgLoss <= 0) return { ok: false, error: "Средний проигрыш должен быть больше 0R" };
    if (nTrades === null || nTrades < 1 || Math.round(nTrades) !== nTrades) return { ok: false, error: "Число сделок — целое больше нуля" };
    if (nTrades > 10000) return { ok: false, error: "Число сделок — не больше 10" + NB + "000" };
    if (deposit === null || deposit <= 0) return { ok: false, error: "Депозит должен быть больше нуля" };
    if (riskPct === null || riskPct <= 0 || riskPct > 100) return { ok: false, error: "Риск в % — от 0 до 100" };
    if (runs === null) runs = 2000;
    if (runs < 1 || Math.round(runs) !== runs || runs > 50000) return { ok: false, error: "Прогонов — целое от 1 до 50" + NB + "000" };
    if (seed === null) seed = 42;
    if (Math.round(seed) !== seed) return { ok: false, error: "Seed — целое число" };
    return {
      ok: true,
      winrate_pct: winPct,
      payload: {
        winrate: winPct / 100, avg_win_r: avgWin, avg_loss_r: avgLoss, n_trades: nTrades,
        deposit: deposit, risk_pct: riskPct, runs: runs, seed: seed
      }
    };
  }

  function localMontecarlo(input) {
    input = input || {};
    var winrate = toNum(input.winrate);
    if (winrate === null || winrate < 0 || winrate > 1) throw new Error("Winrate должен быть долей от 0 до 1");
    var avgWin = toNum(input.avg_win_r);
    if (avgWin === null || avgWin <= 0) throw new Error("Средний выигрыш должен быть больше 0R");
    var avgLoss = toNum(input.avg_loss_r);
    if (avgLoss === null || avgLoss <= 0) throw new Error("Средний проигрыш должен быть больше 0R");
    var nTrades = toNum(input.n_trades);
    if (nTrades === null || nTrades < 1 || Math.round(nTrades) !== nTrades || nTrades > 10000) {
      throw new Error("Число сделок — целое от 1 до 10" + NB + "000");
    }
    var deposit = toNum(input.deposit);
    if (deposit === null || deposit <= 0) throw new Error("Депозит должен быть больше нуля");
    var riskPct = toNum(input.risk_pct);
    if (riskPct === null || riskPct <= 0 || riskPct > 100) throw new Error("Риск в % — от 0 до 100");
    var runs = toNum(input.runs);
    if (runs === null) runs = 2000;
    if (runs < 1 || Math.round(runs) !== runs || runs > 50000) throw new Error("Прогонов — целое от 1 до 50" + NB + "000");
    var seed = toNum(input.seed);
    if (seed === null) seed = 42;
    if (Math.round(seed) !== seed) throw new Error("Seed — целое число");

    var rng = mulberry32(seed);
    var finals = [], maxDds = [];
    var ruinR = 100 / riskPct;
    var ruinCount = 0, dd10 = 0;
    for (var run = 0; run < runs; run++) {
      var eq = 0, peak = 0, maxDd = 0;
      for (var i = 0; i < nTrades; i++) {
        var win = rng() < winrate;
        eq += win ? avgWin : -avgLoss;
        if (eq > peak) peak = eq;
        var dd = peak - eq;
        if (dd > maxDd) maxDd = dd;
      }
      finals.push(eq);
      maxDds.push(maxDd);
      if (maxDd >= ruinR) ruinCount++;
      if (maxDd * riskPct > 10) dd10++;
    }
    var sorted = finals.slice().sort(function (a, b) { return a - b; });
    var sortedDd = maxDds.slice().sort(function (a, b) { return a - b; });
    var sum = 0;
    for (var s = 0; s < finals.length; s++) sum += finals[s];
    var mean = sum / finals.length;
    var profitCount = 0;
    for (var p = 0; p < finals.length; p++) if (finals[p] > 0) profitCount++;

    var binsCount = 12;
    var hist = [];
    var minF = sorted[0], maxF = sorted[sorted.length - 1];
    if (maxF === minF) {
      hist.push({ bin: fmtBin(minF), count: runs });
    } else {
      var step = (maxF - minF) / binsCount;
      var counts = [];
      for (var b = 0; b < binsCount; b++) counts.push(0);
      for (var f = 0; f < finals.length; f++) {
        var idx = Math.floor((finals[f] - minF) / step);
        if (idx >= binsCount) idx = binsCount - 1;
        if (idx < 0) idx = 0;
        counts[idx]++;
      }
      for (var b2 = 0; b2 < binsCount; b2++) {
        var lo = minF + step * b2, hi = minF + step * (b2 + 1);
        hist.push({ bin: fmtBin(lo) + "…" + fmtBin(hi), count: counts[b2] });
      }
    }

    return {
      params: {
        winrate: winrate, avg_win_r: avgWin, avg_loss_r: avgLoss, n_trades: nTrades,
        deposit: deposit, risk_pct: riskPct, runs: runs, seed: seed
      },
      stats: {
        mean_r: round(mean, 4),
        median_r: round(percentile(sorted, 0.5), 4),
        p5_r: round(percentile(sorted, 0.05), 4),
        p95_r: round(percentile(sorted, 0.95), 4),
        p_profit: round(profitCount / runs, 4),
        p_dd_gt_10pct: round(dd10 / runs, 4),
        p_ruin: round(ruinCount / runs, 4),
        median_max_dd_pct: round(percentile(sortedDd, 0.5) * riskPct, 4)
      },
      histogram: hist,
      note: "Демо-расчёт в браузере: независимые сделки, фиксированный риск на сделку."
    };
  }

  /* ---------- демо-данные ---------- */

  function makeEquity(values) {
    var out = [];
    var t0 = Date.parse("2026-12-01T08:00:00Z");
    for (var i = 0; i < values.length; i++) {
      out.push({ t: new Date(t0 + i * 36 * 3600 * 1000).toISOString().replace(".000Z", "Z"), r: values[i] });
    }
    return out;
  }

  var DEMO = {
    whatif: {
      filters: { rule: "orb_m15", symbol: "BTCUSD", session: "london", vol: "mid", regime: "trend_up", tf: "15m", source: "backtest" },
      available: {
        rules: ["orb_m15", "d1_breakout", "sweep_reclaim_m15"],
        symbols: ["BTCUSD", "ETHUSD", "EURUSD", "XAUUSD", "USDJPY"],
        sessions: ["asia", "london", "ny", "off"],
        vol: ["low", "mid", "high"],
        regimes: ["trend_up", "trend_down", "range"],
        tfs: ["15m", "1h", "4h", "1d"]
      },
      total_in_journal: 4702,
      matched: {
        n: 87, hit: 0.448, avg_r_gross: 0.121, avg_r_net: 0.083, total_r_net: 7.22,
        max_dd_r: -1.85, oos_n: 27, oos_avg_r_net: 0.051, verdict: "probation", ci_low: -0.012
      },
      combos_tested: 64,
      multiple_testing_note: "Перебрано 64 комбинации фильтров: часть лучших результатов может быть случайной.",
      equity: makeEquity([0.6, 1.4, 0.4, 1.9, 1.2, 2.6, 2.1, 3.0, 2.4, 3.8, 3.1, 4.4, 4.0, 5.1, 4.6, 5.9, 5.2, 6.4, 6.0, 7.22])
    },
    heatmap: {
      rows: [
        { hour: 0, n: 18, hit: 0.39, avg_r_net: -0.08 },
        { hour: 1, n: 16, hit: 0.38, avg_r_net: -0.10 },
        { hour: 2, n: 14, hit: 0.36, avg_r_net: -0.12 },
        { hour: 3, n: 15, hit: 0.40, avg_r_net: -0.04 },
        { hour: 4, n: 12, hit: 0.42, avg_r_net: 0.02 },
        { hour: 5, n: 10, hit: 0.40, avg_r_net: 0.01 },
        { hour: 6, n: 14, hit: 0.43, avg_r_net: 0.05 },
        { hour: 7, n: 26, hit: 0.50, avg_r_net: 0.18 },
        { hour: 8, n: 34, hit: 0.53, avg_r_net: 0.22 },
        { hour: 9, n: 38, hit: 0.47, avg_r_net: 0.12 },
        { hour: 10, n: 30, hit: 0.43, avg_r_net: 0.04 },
        { hour: 11, n: 24, hit: 0.42, avg_r_net: 0.02 },
        { hour: 12, n: 22, hit: 0.41, avg_r_net: -0.02 },
        { hour: 13, n: 28, hit: 0.50, avg_r_net: 0.16 },
        { hour: 14, n: 36, hit: 0.56, avg_r_net: 0.27 },
        { hour: 15, n: 33, hit: 0.48, avg_r_net: 0.11 },
        { hour: 16, n: 29, hit: 0.45, avg_r_net: 0.07 },
        { hour: 17, n: 21, hit: 0.38, avg_r_net: -0.09 },
        { hour: 18, n: 18, hit: 0.39, avg_r_net: -0.06 },
        { hour: 19, n: 16, hit: 0.44, avg_r_net: 0.03 },
        { hour: 20, n: 14, hit: 0.36, avg_r_net: -0.11 },
        { hour: 21, n: 15, hit: 0.40, avg_r_net: -0.03 },
        { hour: 22, n: 17, hit: 0.35, avg_r_net: -0.09 },
        { hour: 23, n: 19, hit: 0.42, avg_r_net: 0.01 }
      ],
      dow: [
        { dow: 1, n: 58, hit: 0.41, avg_r_net: 0.02 },
        { dow: 2, n: 64, hit: 0.47, avg_r_net: 0.09 },
        { dow: 3, n: 61, hit: 0.49, avg_r_net: 0.11 },
        { dow: 4, n: 55, hit: 0.45, avg_r_net: 0.05 },
        { dow: 5, n: 49, hit: 0.43, avg_r_net: 0.03 },
        { dow: 6, n: 22, hit: 0.36, avg_r_net: -0.07 },
        { dow: 7, n: 20, hit: 0.35, avg_r_net: -0.08 }
      ],
      note: "Час входа указан в UTC. Ячейки с малой выборкой (n < 5) — серая зона."
    },
    regime: {
      as_of: "2027-01-01T10:00:00Z",
      symbols: [
        { symbol: "BTCUSD", price: 95000, chg_1d_pct: -1.2, chg_1w_pct: 3.4, atr_pct: 2.1, atr_percentile: 68, regime: "trend_up" },
        { symbol: "ETHUSD", price: 3320.5, chg_1d_pct: -0.8, chg_1w_pct: 2.1, atr_pct: 2.8, atr_percentile: 61, regime: "range" },
        { symbol: "EURUSD", price: 1.0842, chg_1d_pct: 0.15, chg_1w_pct: -0.4, atr_pct: 0.52, atr_percentile: 44, regime: "range" },
        { symbol: "XAUUSD", price: 2650.5, chg_1d_pct: 0.42, chg_1w_pct: 1.3, atr_pct: 1.05, atr_percentile: 57, regime: "trend_up" },
        { symbol: "USDJPY", price: 150.12, chg_1d_pct: 0.22, chg_1w_pct: 0.9, atr_pct: 0.61, atr_percentile: 39, regime: "trend_up" }
      ],
      macro: [
        { key: "VIX", label: "VIX", value: 17.4, chg_1d_pct: 1.2, note: "" },
        { key: "DXY", label: "DXY", value: 101.2, chg_1d_pct: -0.3, note: "" },
        { key: "US10Y", label: "US10Y", value: 4.32, chg_1d_pct: 0.02, note: "" },
        { key: "XAU", label: "XAU", value: 2650.5, chg_1d_pct: 0.42, note: "" },
        { key: "BTC", label: "BTC", value: 95000, chg_1d_pct: -1.2, note: "" }
      ],
      risk_gauge: {
        score: 58,
        label: "умеренный risk-on",
        components: [
          { name: "VIX", contribution: 14 },
          { name: "DXY", contribution: -6 },
          { name: "US10Y", contribution: 4 },
          { name: "Крипта", contribution: 12 },
          { name: "Золото", contribution: 8 },
          { name: "Корреляции", contribution: 26 }
        ]
      },
      correlations: {
        window: "30d", tf: "H1",
        symbols: ["BTCUSD", "ETHUSD", "XAUUSD", "EURUSD"],
        matrix: [
          [1, 0.82, 0.12, -0.05],
          [0.82, 1, 0.18, -0.08],
          [0.12, 0.18, 1, 0.35],
          [-0.05, -0.08, 0.35, 1]
        ]
      },
      sources: [
        { symbol: "BTCUSD", provider: "kraken", stale: false, age_sec: 45 },
        { symbol: "ETHUSD", provider: "kraken", stale: false, age_sec: 48 },
        { symbol: "EURUSD", provider: "yahoo", stale: false, age_sec: 180 },
        { symbol: "XAUUSD", provider: "yahoo", stale: false, age_sec: 180 },
        { symbol: "USDJPY", provider: "yahoo", stale: false, age_sec: 180 }
      ],
      warnings: []
    },
    forwardCurve: {
      closed: [
        { t: "2026-12-20T14:00:00Z", rule: "orb_m15", symbol: "BTCUSD", r: 1.6 },
        { t: "2026-12-22T09:30:00Z", rule: "orb_m15", symbol: "ETHUSD", r: -1.0 },
        { t: "2026-12-23T15:15:00Z", rule: "d1_breakout", symbol: "XAUUSD", r: 0.8 },
        { t: "2026-12-25T10:00:00Z", rule: "orb_m15", symbol: "BTCUSD", r: 1.5 },
        { t: "2026-12-27T16:45:00Z", rule: "sweep_reclaim_m15", symbol: "EURUSD", r: -1.0 },
        { t: "2026-12-29T08:30:00Z", rule: "orb_m15", symbol: "BTCUSD", r: 0.7 },
        { t: "2026-12-30T13:20:00Z", rule: "d1_breakout", symbol: "USDJPY", r: 1.9 },
        { t: "2026-12-31T18:10:00Z", rule: "orb_m15", symbol: "ETHUSD", r: -0.3 }
      ],
      equity: makeEquity([1.6, 0.6, 1.4, 2.9, 1.9, 2.6, 4.5, 4.2]),
      open: [
        {
          rule: "orb_m15", symbol: "BTCUSD", entry: 95000, stop: 94000, target: 97500,
          side: "long", dist_to_stop_r: 0.72, dist_to_target_r: 1.85, opened_utc: "2027-01-01T08:15:00Z"
        },
        {
          rule: "d1_breakout", symbol: "XAUUSD", entry: 2650.5, stop: 2618.0, target: 2720.0,
          side: "long", dist_to_stop_r: 0.35, dist_to_target_r: 2.15, opened_utc: "2027-01-01T00:05:00Z"
        }
      ],
      summary: { n_closed: 8, total_r: 4.2, max_dd_r: -1.6, n_open: 2 },
      backtest_avg_r_net: 0.083,
      note: "Форвард — небольшая выборка: сравнивать с бэктестом можно только после 30 закрытых сигналов."
    },
    diag: {
      server_time_utc: "2027-01-01T10:00:00Z",
      forward: { alive: true, last_tick_utc: "2027-01-01T09:55:00Z", interval_sec: 300 },
      sources: [
        { symbol: "BTCUSD", provider: "kraken", stale: false, age_sec: 45 },
        { symbol: "ETHUSD", provider: "kraken", stale: false, age_sec: 48 },
        { symbol: "EURUSD", provider: "yahoo", stale: false, age_sec: 180 },
        { symbol: "XAUUSD", provider: "yahoo", stale: false, age_sec: 180 }
      ],
      costs: { measured: true, symbols_measured: ["BTCUSD", "ETHUSD", "SOLUSD"], source: "config/costs_measured.json" },
      notify: { configured: true },
      journal: { n: 4702, backtest: 4702, forward: 0, file: "var/desk_predictions.jsonl" }
    }
  };

  function demoWhatif(filters) {
    var d = clone(DEMO.whatif);
    d.filters = merge(d.filters, filters || {});
    return d;
  }

  /* ---------- калькулятор: рендер ---------- */

  function calcResultHtml(d) {
    var warnings = Array.isArray(d.warnings) ? d.warnings.filter(Boolean) : [];
    var measured = d.costs_measured === true;
    var costBadge = measured
      ? '<span class="ld-status" data-tone="good">измеренные</span>'
      : '<span class="ld-status" data-tone="dim">допущение</span>';
    var costSource = d.costs_source != null ? String(d.costs_source) : "—";
    var kpis = '<div class="ld-kpi-strip-auto">' +
      kpi("R-мультипликатор", isNum(d.r_multiple) ? fmtNum(d.r_multiple, 2) : "—", { hint: "цель / риск" }) +
      kpi("Риск, $", isNum(d.risk_amount) ? fmtNum(d.risk_amount, 2) : "—", { hint: isNum(d.risk_pct) ? fmtNum(d.risk_pct, 2) + "% от депозита" : "" }) +
      kpi("Безубыточный winrate", fmtRateAuto(d.breakeven_winrate, 1), { hint: "с издержками" }) +
      kpi("Чистый R на цели", fmtR(d.net_r_at_target), { tone: rToneOf(d.net_r_at_target), hint: "после издержек" }) +
      kpi("Издержки, R", isNum(d.cost_r) ? fmtNum(d.cost_r, 3) : "—", { hint: (isNum(d.cost_bps) ? fmtNum(d.cost_bps, 1) + " bps" : "—") + " · " + costSource }) +
      kpi("Позиция", isNum(d.position_units) ? fmtNum(d.position_units, 4) : "—", { hint: "лоты: " + (isNum(d.position_lots) ? fmtNum(d.position_lots, 4) : "—") }) +
      "</div>";
    var kv = '<div class="ld-kv-grid lab-kv">' +
      kvItem("Инструмент", esc(d.symbol || "—") + (d.side ? ' <span class="unit">' + esc(d.side) + "</span>" : "")) +
      kvItem("Вход / стоп", esc(fmtPriceAuto(d.entry, d.symbol)) + " / " + esc(fmtPriceAuto(d.stop, d.symbol))) +
      kvItem("Цель", isNum(d.target) ? esc(fmtPriceAuto(d.target, d.symbol)) : "—") +
      kvItem("Дистанция риска", isNum(d.risk_distance) ? esc(fmtNum(d.risk_distance, precisionOf(d.symbol))) : "—") +
      kvItem("Риск от цены", isNum(d.risk_pct_of_price) ? esc(fmtNum(d.risk_pct_of_price, 2)) + "%" : "—") +
      kvItem("Дистанция цели", isNum(d.reward_distance) ? esc(fmtNum(d.reward_distance, precisionOf(d.symbol))) : "—") +
      kvItem("Депозит", isNum(d.deposit) ? esc(fmtNum(d.deposit, 2)) + " $" : "—") +
      kvItem("Цена издержек", isNum(d.cost_price) ? esc(fmtNum(d.cost_price, precisionOf(d.symbol))) : "—") +
      kvItem("Лоты", isNum(d.position_lots) ? esc(fmtNum(d.position_lots, 4)) : "—") +
      kvItem("Номинал", isNum(d.position_notional) ? esc(fmtNum(d.position_notional, 2)) + " $" : "—") +
      kvItem("Издержки", costBadge + " " + esc(costSource)) +
      "</div>";
    var warnHtml = warnings.length
      ? '<div class="ld-banner warn" role="status"><span class="ld-banner-text"><ul class="lab-warn-list">' +
        warnings.map(function (w) { return "<li>" + esc(w) + "</li>"; }).join("") + "</ul></span></div>"
      : "";
    var noteHtml = d.notes ? '<div class="ld-note">' + esc(d.notes) + "</div>" : "";
    return kpis + warnHtml + kv + noteHtml;
  }

  function renderCalc(data, opts) {
    opts = opts || {};
    data = data || {};
    var inp = merge(CALC_DEFAULTS, opts.inputs || {});
    var form = '<form class="lab-section-form" data-lab-form="calc" autocomplete="off">' +
      '<div class="lab-form-grid">' +
      field("Инструмент", textInput("labCalcSymbol", inp.symbol, ' list="labCalcSymbols" placeholder="BTCUSD"')) +
      field("Сторона", selectInput("labCalcSide", inp.side, [
        { value: "", label: "авто" }, { value: "long", label: "long" }, { value: "short", label: "short" }
      ])) +
      field("Вход", textInput("labCalcEntry", inp.entry)) +
      field("Стоп", textInput("labCalcStop", inp.stop)) +
      field("Цель", textInput("labCalcTarget", inp.target, ' placeholder="необязательно"')) +
      field("Депозит, $", textInput("labCalcDeposit", inp.deposit)) +
      field("Риск, %", textInput("labCalcRisk", inp.risk_pct)) +
      "</div>" +
      '<datalist id="labCalcSymbols">' + DEMO_OPTIONS.symbols.map(function (s) { return '<option value="' + esc(s) + '"></option>'; }).join("") + "</datalist>" +
      '<div class="lab-filter-actions"><button class="btn btn-primary" type="submit">Рассчитать</button>' +
      '<span class="lab-form-note">R:R, издержки, безубыточный winrate и размер позиции.</span></div>' +
      "</form>";
    var out = sectionHead("Калькулятор сделки", "R-мультипликатор, издержки и размер позиции");
    if (opts.demo) out += demoBanner();
    out += panel("Параметры сделки", form);
    if (opts.error) out += LD.ui.banner({ kind: "error", html: esc(opts.error) });
    var hasResult = data && (data.r_multiple != null || data.risk_distance != null || data.symbol);
    if (hasResult) out += panel("Результат", calcResultHtml(data), { aside: opts.demo ? demoBadge() : "" });
    return out;
  }

  /* ---------- «Что если»: рендер ---------- */

  function renderWhatif(data, opts) {
    opts = opts || {};
    data = data || {};
    var filters = merge({ rule: "", symbol: "", session: "", vol: "", regime: "", tf: "", source: "all" },
      data.filters || {}, opts.filters || {});
    var avail = data.available || {};
    var ruleOpts = selectOptions(Array.isArray(avail.rules) ? avail.rules : DEMO_OPTIONS.rules, filters.rule, "все правила");
    var symOpts = selectOptions(Array.isArray(avail.symbols) ? avail.symbols : DEMO_OPTIONS.symbols, filters.symbol, "все инструменты");
    var sessOpts = selectOptions(Array.isArray(avail.sessions) && avail.sessions.length ? avail.sessions : ["asia", "london", "ny", "off"], filters.session, "все сессии");
    var volOpts = selectOptions(Array.isArray(avail.vol) && avail.vol.length ? avail.vol : ["low", "mid", "high"], filters.vol, "любая");
    var regOpts = selectOptions(Array.isArray(avail.regimes) && avail.regimes.length ? avail.regimes : ["trend_up", "trend_down", "range"], filters.regime, "любой");
    var tfOpts = selectOptions(Array.isArray(avail.tfs) && avail.tfs.length ? avail.tfs : ["15m", "1h", "4h", "1d"], filters.tf, "все ТФ");
    var srcOpts = selectOptions(["backtest", "forward"], filters.source === "all" ? "" : filters.source, "все источники");
    var auto = ' data-lab-auto="whatif"';
    var form = '<form class="lab-section-form" data-lab-form="whatif" autocomplete="off">' +
      '<div class="lab-filter-row">' +
      field("Правило", selectInput("labWhatifRule", filters.rule, ruleOpts, auto)) +
      field("Инструмент", selectInput("labWhatifSymbol", filters.symbol, symOpts, auto)) +
      field("Сессия", selectInput("labWhatifSession", filters.session, sessOpts, auto)) +
      field("Волатильность", selectInput("labWhatifVol", filters.vol, volOpts, auto)) +
      field("Режим", selectInput("labWhatifRegime", filters.regime, regOpts, auto)) +
      field("ТФ", selectInput("labWhatifTf", filters.tf, tfOpts, auto)) +
      field("Источник", selectInput("labWhatifSource", filters.source === "all" ? "" : (filters.source || ""), srcOpts, auto)) +
      "</div>" +
      '<div class="lab-filter-actions"><button class="btn btn-primary" type="submit">Применить</button>' +
      '<span class="lab-form-note">Срез по закрытым сигналам журнала: фильтры пересчитывают выборку на сервере.</span></div>' +
      "</form>";
    var out = sectionHead("Что если", "фильтры журнала и метрики выборки");
    if (opts.demo) out += demoBanner();
    out += panel("Фильтры", form);
    if (opts.error) out += LD.ui.banner({ kind: "error", html: esc(opts.error) });
    var m = data.matched;
    if (!m) return out;
    var n = toNum(m.n);
    var aside = isNum(data.total_in_journal) ? "в журнале " + fmtNum(data.total_in_journal, 0) + " сигналов" : "";
    var body = "";
    if (n === null || n === 0) {
      body += LD.ui.empty({ title: "Нет закрытых сигналов под выбранный фильтр", hint: "Снимите часть фильтров или расширьте выборку." });
    } else {
      body += '<div class="ld-kpi-strip-auto">' +
        kpi("Сделок", fmtNum(m.n, 0), { hint: "закрытых сигналов" }) +
        kpi("Hit rate", fmtRateAuto(m.hit, 1), { hint: "доля прибыльных" }) +
        kpi("Средний R gross", fmtR(m.avg_r_gross), { tone: rToneOf(m.avg_r_gross), hint: "до издержек" }) +
        kpi("Средний R net", fmtR(m.avg_r_net), { tone: rToneOf(m.avg_r_net), hint: "после издержек" }) +
        kpi("Итог R net", fmtR(m.total_r_net), { tone: rToneOf(m.total_r_net), hint: "сумма по выборке" }) +
        kpi("Макс. просадка", fmtR(m.max_dd_r), { tone: rToneOf(m.max_dd_r), hint: "в R" }) +
        kpi("OOS", isNum(m.oos_n) ? fmtNum(m.oos_n, 0) : "—", { hint: "avg_r_net " + fmtR(m.oos_avg_r_net) }) +
        kpi("CI low (95%)", fmtR(m.ci_low), { tone: rToneOf(m.ci_low), hint: "нижняя граница среднего R" }) +
        kpi("Вердикт", "", { html: LD.verdictBadge ? LD.verdictBadge(m.verdict) : esc(m.verdict || "—") }) +
        "</div>";
      if (isNum(data.combos_tested) && Number(data.combos_tested) > 1) {
        body += '<div style="margin-top:12px">' + LD.ui.banner({
          kind: "warn",
          html: "Проверено комбинаций: <strong>" + esc(fmtNum(data.combos_tested, 0)) + "</strong>. " +
            esc(data.multiple_testing_note || "При переборе многих фильтров часть лучших результатов может быть случайной.")
        }) + "</div>";
      }
      body += '<div class="lab-subhead">Кривая накопленного R</div>' +
        sparkline(data.equity, { label: "Кривая R «что если»", empty: "Кривая появится, когда в выборке будут закрытые сигналы." });
    }
    out += panel("Метрики выборки", body, { aside: aside + (opts.demo ? " " + demoBadge() : "") });
    return out;
  }

  /* ---------- теплокарта: рендер ---------- */

  function heatStyle(v, maxAbs) {
    if (!isNum(v)) return "";
    var n = Number(v);
    var m = isNum(maxAbs) && Number(maxAbs) > 0 ? Number(maxAbs) : Math.max(Math.abs(n), 0.0001);
    var a = Math.min(0.55, 0.08 + 0.47 * Math.abs(n) / m);
    return n >= 0
      ? "background:rgba(61,220,132," + a.toFixed(2) + ")"
      : "background:rgba(255,59,48," + a.toFixed(2) + ")";
  }

  function heatCell(row, label, maxAbs) {
    var has = row && isNum(row.n);
    var v = has ? toNum(row.avg_r_net) : null;
    var hit = has ? toNum(row.hit) : null;
    var n = has ? toNum(row.n) : null;
    var style = has && v !== null ? heatStyle(v, maxAbs) : "";
    var tip = label + " · " + (has
      ? "n=" + fmtNum(n, 0) + ", hit " + fmtRateAuto(hit, 0) + ", avg " + fmtR(v)
      : "нет данных");
    return '<div class="lab-heat-cell' + (has ? "" : " is-empty") + '"' + (style ? ' style="' + style + '"' : "") +
      ' title="' + esc(tip) + '">' +
      '<span class="lab-heat-h">' + esc(label) + "</span>" +
      '<span class="lab-heat-v' + (v !== null ? " tone-" + rToneOf(v) : "") + '">' + (v !== null ? esc(fmtR(v)) : "—") + "</span>" +
      '<span class="lab-heat-sub">' + (has ? esc(fmtRateAuto(hit, 0) + " · n=" + fmtNum(n, 0)) : "нет данных") + "</span>" +
      "</div>";
  }

  function renderHeatmap(data, opts) {
    opts = opts || {};
    data = data || {};
    var filters = merge({ rule: "", symbol: "" }, opts.filters || {});
    var form = '<form class="lab-section-form" data-lab-form="heatmap" autocomplete="off">' +
      '<div class="lab-filter-row">' +
      field("Правило", textInput("labHeatRule", filters.rule, ' placeholder="все правила" list="labHeatRules"')) +
      field("Инструмент", textInput("labHeatSymbol", filters.symbol, ' placeholder="все инструменты" list="labHeatSymbols"')) +
      "</div>" +
      '<datalist id="labHeatRules">' + DEMO_OPTIONS.rules.map(function (r) { return '<option value="' + esc(r) + '"></option>'; }).join("") + "</datalist>" +
      '<datalist id="labHeatSymbols">' + DEMO_OPTIONS.symbols.map(function (s) { return '<option value="' + esc(s) + '"></option>'; }).join("") + "</datalist>" +
      '<div class="lab-filter-actions"><button class="btn btn-primary" type="submit">Показать</button>' +
      '<span class="lab-form-note">Час входа — UTC; день недели: 1 = понедельник.</span></div>' +
      "</form>";
    var out = sectionHead("Карта часов и дней", "hit и средний R по часу входа (UTC) и дню недели");
    if (opts.demo) out += demoBanner();
    var rows = Array.isArray(data.rows) ? data.rows.filter(Boolean) : [];
    var dow = Array.isArray(data.dow) ? data.dow.filter(Boolean) : [];
    var byHour = {}, byDow = {};
    var maxAbs = 0;
    rows.forEach(function (r) {
      if (isNum(r.hour)) byHour[Math.round(Number(r.hour))] = r;
      if (isNum(r.avg_r_net)) maxAbs = Math.max(maxAbs, Math.abs(Number(r.avg_r_net)));
    });
    dow.forEach(function (r) {
      if (isNum(r.dow)) byDow[Math.round(Number(r.dow))] = r;
      if (isNum(r.avg_r_net)) maxAbs = Math.max(maxAbs, Math.abs(Number(r.avg_r_net)));
    });
    var body = "";
    if (!rows.length && !dow.length) {
      body = LD.ui.empty({ title: "Нет данных для карты", hint: "В журнале нет закрытых сигналов под этот фильтр." });
    } else {
      var hourCells = "";
      for (var h = 0; h < 24; h++) hourCells += heatCell(byHour[h], pad2(h), maxAbs);
      var dowCells = "";
      for (var d = 1; d <= 7; d++) dowCells += heatCell(byDow[d], DOW_LABELS[d - 1], maxAbs);
      var legend = '<div class="lab-legend">' +
        '<span><i class="lab-legend-sw" style="background:rgba(61,220,132,.45)"></i>avg R &gt; 0</span>' +
        '<span><i class="lab-legend-sw" style="background:rgba(255,59,48,.45)"></i>avg R &lt; 0</span>' +
        '<span>в ячейке: avg_r_net · hit · n</span></div>';
      body = '<div class="lab-subhead">Часы входа (UTC)</div>' +
        '<div class="lab-heat-grid" data-heat="hours">' + hourCells + "</div>" +
        '<div class="lab-subhead">Дни недели</div>' +
        '<div class="lab-heat-grid lab-heat-grid-dow" data-heat="dow">' + dowCells + "</div>" +
        legend + (data.note ? '<div class="lab-form-note">' + esc(data.note) + "</div>" : "");
    }
    out += panel("Карта", form + body, { aside: opts.demo ? demoBadge() : "" });
    return out;
  }

  /* ---------- режим рынка: рендер ---------- */

  function corrStyle(v) {
    if (!isNum(v)) return "";
    var n = Math.max(-1, Math.min(1, Number(v)));
    var a = (0.06 + 0.44 * Math.abs(n)).toFixed(2);
    return n >= 0 ? "background:rgba(61,220,132," + a + ")" : "background:rgba(255,59,48," + a + ")";
  }

  function renderRegime(data, opts) {
    opts = opts || {};
    data = data || {};
    var out = sectionHead("Режим рынка", data.as_of ? "снимок " + fmtDateTimeMSK(data.as_of) + " MSK" : "");
    if (opts.demo) out += demoBanner();
    if (opts.error) out += LD.ui.banner({ kind: "error", html: esc(opts.error) });
    var warnings = Array.isArray(data.warnings) ? data.warnings.filter(Boolean) : [];
    warnings.forEach(function (w) { out += LD.ui.banner({ kind: "warn", text: String(w) }); });
    if (!data.symbols && !data.macro && !data.risk_gauge && !data.correlations) {
      out += panel("Режим рынка", LD.ui.empty({ title: "Данных о режиме пока нет", hint: "API лаборатории вернул пустой ответ." }));
      return out;
    }
    var g = data.risk_gauge;
    if (g && typeof g === "object") {
      var score = toNum(g.score);
      var clamped = score === null ? null : Math.max(0, Math.min(100, score));
      var tone = clamped === null ? "mut" : clamped >= 60 ? "good" : clamped >= 40 ? "acc" : "short";
      var comps = Array.isArray(g.components) ? g.components.filter(Boolean) : [];
      var compMax = 1;
      comps.forEach(function (c) { var v = Math.abs(toNum(c.contribution) || 0); if (v > compMax) compMax = v; });
      var compHtml = comps.map(function (c) {
        var v = toNum(c.contribution) || 0;
        var w = Math.min(100, Math.abs(v) / compMax * 100);
        return '<div class="lab-comp"><span class="lab-comp-name">' + esc(c.name || "—") +
          '</span><span class="lab-comp-track"><span class="lab-comp-fill' + (v < 0 ? " is-neg" : "") +
          '" style="width:' + w.toFixed(1) + '%"></span></span>' +
          '<span class="lab-comp-val tone-' + (v >= 0 ? "good" : "short") + '">' + esc(fmtSigned(v, 1)) + "</span></div>";
      }).join("");
      var gauge = '<div class="lab-gauge"><div class="lab-gauge-score tone-' + tone + '">' +
        (clamped === null ? "—" : esc(fmtNum(clamped, 0))) + "</div>" +
        '<div class="lab-gauge-main"><div class="lab-gauge-label">' + esc(g.label || "—") + "</div>" +
        LD.ui.meter({ pct: clamped, tone: tone, label: "шкала 0–100" }) + "</div></div>" +
        (comps.length ? '<div class="lab-comp-list">' + compHtml + "</div>" : "");
      out += panel("Risk-on / risk-off", gauge, { aside: opts.demo ? demoBadge() : "" });
    }
    var macro = Array.isArray(data.macro) ? data.macro.filter(Boolean) : [];
    if (macro.length) {
      var cards = macro.map(function (m) {
        var val = m.value;
        var has = val !== null && val !== undefined && val !== "";
        var chg = toNum(m.chg_1d_pct);
        var valText = !has ? "—" : (typeof val === "number"
          ? fmtNum(val, Math.abs(val) >= 1000 && Math.round(val) === val ? 0 : 2)
          : String(val));
        return '<div class="lab-macro-card"><span class="lab-macro-label">' + esc(m.label || m.key || "—") +
          '</span><span class="lab-macro-value">' + esc(valText) + "</span>" +
          '<span class="lab-macro-chg ' + (chg === null ? "dim" : "tone-" + rToneOf(chg)) + '">' +
          (chg === null ? esc(m.note || "нет данных") : esc(fmtPct(chg, 2))) + "</span>" +
          (has && m.note ? '<span class="lab-macro-note">' + esc(m.note) + "</span>" : "") + "</div>";
      }).join("");
      out += panel("Макро", '<div class="lab-macro-grid">' + cards + "</div>");
    }
    var staleMap = {};
    (Array.isArray(data.sources) ? data.sources : []).forEach(function (s) {
      if (s && s.symbol) staleMap[String(s.symbol).toUpperCase()] = s;
    });
    var syms = Array.isArray(data.symbols) ? data.symbols.filter(Boolean) : [];
    if (syms.length) {
      var symRows = syms.map(function (s) {
        var sym = String(s.symbol || "").toUpperCase();
        var src = staleMap[sym];
        var stale = (src && src.stale === true) || s.stale === true;
        var age = src && isNum(src.age_sec) ? fmtAge(src.age_sec) : (isNum(s.age_sec) ? fmtAge(s.age_sec) : "");
        var ch1 = toNum(s.chg_1d_pct), ch7 = toNum(s.chg_1w_pct);
        var tip = (src && src.provider ? "источник " + src.provider : "") + (age ? " · " + age : "");
        return '<tr' + (stale ? ' data-stale="1"' : "") + (tip ? ' title="' + esc(tip) + '"' : "") + ">" +
          '<td><span class="sym-link">' + esc(pairLabel(sym)) + "</span></td>" +
          '<td class="num-cell">' + esc(fmtPriceAuto(s.price, sym)) + "</td>" +
          '<td class="num-cell ' + (ch1 === null ? "dim" : "tone-" + rToneOf(ch1)) + '">' + esc(ch1 === null ? "—" : fmtPct(ch1, 2)) + "</td>" +
          '<td class="num-cell ' + (ch7 === null ? "dim" : "tone-" + rToneOf(ch7)) + '">' + esc(ch7 === null ? "—" : fmtPct(ch7, 2)) + "</td>" +
          '<td class="num-cell">' + (isNum(s.atr_pct) ? esc(fmtNum(s.atr_pct, 2)) + "%" : "—") + "</td>" +
          '<td class="num-cell">' + (isNum(s.atr_percentile) ? esc(fmtNum(s.atr_percentile, 0)) : "—") + "</td>" +
          "<td>" + esc(regimeLabel(s.regime)) + (stale ? ' <span class="ld-status" data-tone="acc">устарело</span>' : "") + "</td></tr>";
      }).join("");
      out += panel("Инструменты",
        '<div class="ld-table-wrap"><table class="ld-table"><thead><tr>' +
        '<th>Инструмент</th><th class="num-cell">Цена</th><th class="num-cell">1д</th><th class="num-cell">1н</th>' +
        '<th class="num-cell">ATR%</th><th class="num-cell">Перцентиль</th><th>Режим</th></tr></thead><tbody>' +
        symRows + "</tbody></table></div>",
        { aside: opts.demo ? demoBadge() : "" });
    }
    var corr = data.correlations;
    if (corr && Array.isArray(corr.symbols) && Array.isArray(corr.matrix)) {
      var cs = corr.symbols;
      var head = "<tr><th></th>" + cs.map(function (s) {
        return "<th>" + esc(String(s).replace(/USD$/, "")) + "</th>";
      }).join("") + "</tr>";
      var bodyRows = corr.matrix.map(function (row, i) {
        var cells = (Array.isArray(row) ? row : []).map(function (v, j) {
          var n = toNum(v);
          var style = n === null ? "" : corrStyle(n);
          return "<td" + (i === j ? ' class="is-diag"' : "") + (style ? ' style="' + style + '"' : "") + ">" +
            (n === null ? "—" : esc(fmtNum(n, 2))) + "</td>";
        }).join("");
        return "<tr><th>" + esc(String(cs[i] || "").replace(/USD$/, "")) + "</th>" + cells + "</tr>";
      }).join("");
      out += panel("Корреляции",
        '<div class="lab-corr-wrap"><table class="lab-corr"><thead>' + head + "</thead><tbody>" + bodyRows + "</tbody></table></div>" +
        '<div class="lab-form-note">Окно: ' + esc(corr.window || "30d") + " · ТФ: " + esc(corr.tf || "H1") + "</div>",
        { aside: opts.demo ? demoBadge() : "" });
    }
    return out;
  }

  /* ---------- Монте-Карло: рендер ---------- */

  function histogramHtml(hist) {
    var bins = Array.isArray(hist) ? hist.filter(Boolean) : [];
    if (!bins.length) return '<div class="lab-empty-note">Гистограмма пуста.</div>';
    var maxCount = 0;
    bins.forEach(function (b) { if (isNum(b.count)) maxCount = Math.max(maxCount, Number(b.count)); });
    if (maxCount <= 0) maxCount = 1;
    var cols = bins.map(function (b) {
      var count = toNum(b.count) || 0;
      var h = Math.max(2, Math.round(count / maxCount * 150));
      var bin = String(b.bin != null ? b.bin : "");
      var neg = /^\s*[-−]/.test(bin);
      return '<div class="lab-hist-col' + (neg ? " is-neg" : "") + '" title="' + esc(bin + ": " + fmtNum(count, 0)) + '">' +
        '<span class="lab-hist-count">' + esc(fmtNum(count, 0)) + "</span>" +
        '<span class="lab-hist-bar" style="height:' + h + 'px"></span></div>';
    }).join("");
    var labels = bins.map(function (b) {
      return '<span class="lab-hist-label">' + esc(String(b.bin != null ? b.bin : "")) + "</span>";
    }).join("");
    return '<div class="lab-hist-wrap"><div class="lab-hist">' + cols + "</div>" +
      '<div class="lab-hist-labels">' + labels + "</div></div>";
  }

  function mcResultHtml(d) {
    var st = d.stats || {};
    var kpis = '<div class="ld-kpi-strip-auto">' +
      kpi("Медиана R", fmtR(st.median_r), { tone: rToneOf(st.median_r) }) +
      kpi("Среднее R", fmtR(st.mean_r), { tone: rToneOf(st.mean_r) }) +
      kpi("P5 / P95", esc(fmtR(st.p5_r)) + " … " + esc(fmtR(st.p95_r)), { hint: "5% и 95% перцентили" }) +
      kpi("P(профит)", fmtProb(st.p_profit), { tone: rToneOf(st.p_profit), hint: "доля прибыльных прогонов" }) +
      kpi("P(DD > 10%)", fmtProb(st.p_dd_gt_10pct), { hint: "просадка глубже 10% депозита" }) +
      kpi("P(руина)", fmtProb(st.p_ruin), { hint: "потеря депозита" }) +
      kpi("Медианная макс. DD", isNum(st.median_max_dd_pct) ? fmtNum(st.median_max_dd_pct, 1) + "%" : "—", { hint: "в % депозита" }) +
      "</div>";
    var hist = histogramHtml(d.histogram);
    var note = d.note ? '<div class="ld-note">' + esc(d.note) + "</div>" : "";
    return kpis + '<div class="lab-subhead">Распределение итогового R</div>' + hist + note;
  }

  function renderMontecarlo(data, opts) {
    opts = opts || {};
    data = data || {};
    var inp = merge(MC_DEFAULTS, opts.inputs || {});
    var form = '<form class="lab-section-form" data-lab-form="montecarlo" autocomplete="off">' +
      '<div class="lab-form-grid">' +
      field("Winrate, %", textInput("labMcWinrate", inp.winrate)) +
      field("Выигрыш, R", textInput("labMcAvgWin", inp.avg_win_r)) +
      field("Проигрыш, R", textInput("labMcAvgLoss", inp.avg_loss_r)) +
      field("Сделок", textInput("labMcNTrades", inp.n_trades)) +
      field("Депозит, $", textInput("labMcDeposit", inp.deposit)) +
      field("Риск, %", textInput("labMcRisk", inp.risk_pct)) +
      field("Прогонов", textInput("labMcRuns", inp.runs)) +
      field("Seed", textInput("labMcSeed", inp.seed)) +
      "</div>" +
      '<div class="lab-filter-actions"><button class="btn btn-primary" type="submit">Симулировать</button>' +
      '<span class="lab-form-note">Независимые сделки, фиксированный риск на сделку; при фиксированном seed результат детерминирован.</span></div>' +
      "</form>";
    var out = sectionHead("Монте-Карло", "распределение итогового R и риск просадки");
    if (opts.demo) out += demoBanner();
    out += panel("Параметры симуляции", form);
    if (opts.error) out += LD.ui.banner({ kind: "error", html: esc(opts.error) });
    if (data && data.stats) {
      var params = data.params || {};
      var aside = (isNum(params.runs) ? fmtNum(params.runs, 0) + " прогонов" : "") + (opts.demo ? " " + demoBadge() : "");
      out += panel("Результат", mcResultHtml(data), { aside: aside });
    }
    return out;
  }

  /* ---------- форвард-кривая: рендер ---------- */

  function renderForward(data, opts) {
    opts = opts || {};
    data = data || {};
    var out = sectionHead("Форвард-кривая", "закрытые форвард-сигналы и открытые позиции");
    if (opts.demo) out += demoBanner();
    if (opts.error) out += LD.ui.banner({ kind: "error", html: esc(opts.error) });
    var closed = Array.isArray(data.closed) ? data.closed.filter(Boolean) : [];
    var open = Array.isArray(data.open) ? data.open.filter(Boolean) : [];
    var summary = data.summary || {};
    if (!data.summary && !closed.length && !open.length) {
      out += panel("Форвард-кривая", LD.ui.empty({ title: "Форвард-данных пока нет", hint: "Форвард-цикл ещё не записал сигналы." }));
      return out;
    }
    var nClosed = isNum(summary.n_closed) ? Number(summary.n_closed) : closed.length;
    var totalR = toNum(summary.total_r);
    var maxDd = toNum(summary.max_dd_r);
    var nOpen = isNum(summary.n_open) ? Number(summary.n_open) : open.length;
    var fwdAvg = nClosed > 0 && totalR !== null ? totalR / nClosed : null;
    var btAvg = toNum(data.backtest_avg_r_net);
    var kpis = '<div class="ld-kpi-strip-auto">' +
      kpi("Закрыто", fmtNum(nClosed, 0), { hint: "форвард-сигналов" }) +
      kpi("Итог R", fmtR(totalR), { tone: rToneOf(totalR), hint: "накопленный результат" }) +
      kpi("Макс. просадка", fmtR(maxDd), { tone: rToneOf(maxDd), hint: "в R" }) +
      kpi("Открыто", fmtNum(nOpen, 0), { hint: "позиций в работе" }) +
      kpi("Средний R форварда", fmtR(fwdAvg), { tone: rToneOf(fwdAvg), hint: "на закрытую сделку" }) +
      kpi("Средний R бэктеста", fmtR(btAvg), { tone: rToneOf(btAvg), hint: "ориентир по журналу" }) +
      "</div>";
    var compare = '<div class="lab-compare">Форвард: <strong>' + esc(fmtR(fwdAvg)) +
      '</strong> R/сделку · Бэктест: <strong>' + esc(fmtR(btAvg)) + "</strong> R/сделку." +
      (nClosed < 30 ? " Выборка меньше 30 закрытых сигналов — сравнение предварительное." : "") + "</div>";
    var curve = '<div class="lab-subhead">Кривая накопленного R</div>' +
      sparkline(data.equity, {
        label: "Кривая R форварда",
        empty: "Закрытых форвард-сигналов ещё нет — кривая появится после первых закрытий."
      });
    out += panel("Сводка", kpis + '<div style="margin-top:12px">' + compare + "</div>" + curve,
      { aside: opts.demo ? demoBadge() : "" });

    var openBody;
    if (!open.length) {
      openBody = '<div class="lab-empty-note">Открытых форвард-позиций нет.</div>';
    } else {
      openBody = '<div class="lab-open-pos">' + open.map(function (p) {
        var side = String(p.side || "").toLowerCase();
        var sideTone = side === "short" ? "short" : "good";
        var dStop = toNum(p.dist_to_stop_r);
        var dTarget = toNum(p.dist_to_target_r);
        var bar = "";
        if (dStop !== null && dTarget !== null && dStop + dTarget > 0) {
          var pct = Math.max(0, Math.min(100, dStop / (dStop + dTarget) * 100));
          bar = '<div class="lab-open-bar" title="от стопа до цели: ' + esc(fmtR(dStop)) + " / " + esc(fmtR(dTarget)) +
            '"><span class="lab-open-bar-target" style="width:' + pct.toFixed(1) + '%"></span></div>';
        }
        return '<div class="lab-open-card">' +
          '<div class="lab-open-head"><span class="sym-link">' + esc(pairLabel(p.symbol)) + "</span>" +
          ' <span class="mono dim">' + esc(p.rule || "—") + "</span>" +
          ' <span class="ld-status" data-tone="' + sideTone + '">' + esc(side || "—") + "</span>" +
          (p.opened_utc ? ' <span class="dim">открыта ' + esc(fmtDateTimeMSK(p.opened_utc)) + " MSK</span>" : "") + "</div>" +
          '<div class="lab-open-dist">' +
          "<span>вход <span class=\"num\">" + esc(fmtPriceAuto(p.entry, p.symbol)) + "</span></span>" +
          "<span>стоп <span class=\"num\">" + esc(fmtPriceAuto(p.stop, p.symbol)) + '</span> · до стопа <span class="num tone-' + rToneOf(dStop) + '">' + esc(fmtR(dStop)) + "</span></span>" +
          "<span>цель <span class=\"num\">" + esc(fmtPriceAuto(p.target, p.symbol)) + '</span> · до цели <span class="num tone-' + rToneOf(dTarget) + '">' + esc(fmtR(dTarget)) + "</span></span>" +
          "</div>" + bar + "</div>";
      }).join("") + "</div>";
    }
    out += panel("Открытые позиции", openBody, { aside: opts.demo ? demoBadge() : "" });

    var closedBody;
    if (!closed.length) {
      closedBody = '<div class="lab-empty-note">Закрытых форвард-сигналов ещё нет.</div>';
    } else {
      var recent = closed.slice().reverse().slice(0, 30);
      var rowsHtml = recent.map(function (c) {
        return "<tr><td class=\"num\">" + esc(fmtDateTimeMSK(c.t) + " MSK") + "</td>" +
          '<td class="mono">' + esc(c.rule || "—") + "</td>" +
          "<td>" + esc(pairLabel(c.symbol)) + "</td>" +
          '<td class="num-cell">' + (LD.rHtml ? LD.rHtml(c.r) : esc(fmtR(c.r))) + "</td></tr>";
      }).join("");
      closedBody = '<div class="ld-table-wrap"><table class="ld-table"><thead><tr>' +
        '<th>Закрыт</th><th>Правило</th><th>Инструмент</th><th class="num-cell">R</th></tr></thead><tbody>' +
        rowsHtml + "</tbody></table></div>" +
        (closed.length > recent.length ? '<div class="lab-form-note">Показаны последние ' + recent.length + " из " + closed.length + ".</div>" : "");
    }
    out += panel("Закрытые сигналы", closedBody);
    if (data.note) out += '<div class="ld-note">' + esc(data.note) + "</div>";
    return out;
  }

  /* ---------- диагностика: рендер ---------- */

  function renderDiag(data, opts) {
    opts = opts || {};
    data = data || {};
    var out = sectionHead("Диагностика", data.server_time_utc ? "время сервера " + fmtDateTimeMSK(data.server_time_utc) + " MSK" : "");
    if (opts.demo) out += demoBanner();
    if (opts.error) out += LD.ui.banner({ kind: "error", html: esc(opts.error) });
    if (!data || (!data.forward && !data.sources && !data.costs && !data.notify && !data.journal && !data.server_time_utc)) {
      out += panel("Диагностика", LD.ui.empty({ title: "Нет данных диагностики", hint: "API лаборатории вернул пустой ответ." }));
      return out;
    }
    var fwd = data.forward || {};
    var costs = data.costs || {};
    var notify = data.notify || {};
    var journal = data.journal || {};
    var sources = Array.isArray(data.sources) ? data.sources.filter(Boolean) : [];
    var alive = fwd.alive === true ? "жив" : fwd.alive === false ? "мёртв" : "—";
    var aliveTone = fwd.alive === true ? "good" : fwd.alive === false ? "short" : "mut";
    var notifyConfigured = notify.configured === true;
    var kpis = '<div class="ld-kpi-strip-auto">' +
      kpi("Форвард", alive, { tone: aliveTone, hint: isNum(fwd.interval_sec) ? "интервал " + fmtDuration(fwd.interval_sec) : "" }) +
      kpi("Последний тик", fwd.last_tick_utc ? fmtDateTimeMSK(fwd.last_tick_utc) : "—", { hint: "MSK" + (isNum(fwd.interval_sec) ? " · каждые " + fmtDuration(fwd.interval_sec) : "") }) +
      kpi("Telegram", notifyConfigured ? "настроен" : "не настроен", { tone: notifyConfigured ? "good" : "acc", hint: "уведомления о сигналах" }) +
      kpi("Издержки", costs.measured === true ? "измеренные" : costs.measured === false ? "допущение" : "—", { tone: costs.measured === true ? "good" : "mut", hint: costs.source != null ? String(costs.source) : "" }) +
      kpi("Журнал", isNum(journal.n) ? fmtNum(journal.n, 0) : "—", { hint: "бэктест " + (isNum(journal.backtest) ? fmtNum(journal.backtest, 0) : "—") + " · форвард " + (isNum(journal.forward) ? fmtNum(journal.forward, 0) : "—") }) +
      "</div>";
    out += panel("Сводка", kpis, { aside: opts.demo ? demoBadge() : "" });
    if (fwd.alive === false) out += LD.ui.banner({ kind: "warn", text: "Форвард-цикл не активен — новые сигналы не записываются." });
    if (data.notify && notify.configured === false) {
      out += LD.ui.banner({ kind: "info", text: "Telegram-уведомления не настроены — алерты не отправляются." });
    }
    var staleSyms = sources.filter(function (s) { return s.stale === true; }).map(function (s) { return String(s.symbol || "—"); });
    if (staleSyms.length) {
      out += LD.ui.banner({ kind: "warn", text: "Устаревшие источники: " + staleSyms.join(", ") });
    }
    if (sources.length) {
      var srcRows = sources.map(function (s) {
        var stale = s.stale === true;
        return "<tr" + (stale ? ' data-stale="1"' : "") + ">" +
          "<td>" + esc(pairLabel(s.symbol || "—")) + "</td>" +
          '<td class="mono">' + esc(s.provider || "—") + "</td>" +
          "<td>" + (stale ? '<span class="ld-status" data-tone="acc">устарело</span>' : '<span class="ld-status" data-tone="good">свежий</span>') + "</td>" +
          '<td class="num-cell">' + esc(isNum(s.age_sec) ? fmtAge(s.age_sec) : "—") + "</td></tr>";
      }).join("");
      out += panel("Источники данных",
        '<div class="ld-table-wrap"><table class="ld-table"><thead><tr>' +
        "<th>Инструмент</th><th>Провайдер</th><th>Статус</th><th class=\"num-cell\">Возраст</th></tr></thead><tbody>" +
        srcRows + "</tbody></table></div>");
    }
    var costsKv = '<div class="ld-kv-grid">' +
      kvItem("Издержки измеренные", costs.measured === true ? "да" : costs.measured === false ? "нет" : "—") +
      kvItem("Инструменты с измерениями", esc(Array.isArray(costs.symbols_measured) && costs.symbols_measured.length ? costs.symbols_measured.join(", ") : "—")) +
      kvItem("Источник", esc(costs.source != null ? String(costs.source) : "—")) +
      "</div>";
    var journalKv = '<div class="ld-kv-grid">' +
      kvItem("Всего записей", isNum(journal.n) ? esc(fmtNum(journal.n, 0)) : "—") +
      kvItem("Бэктест", isNum(journal.backtest) ? esc(fmtNum(journal.backtest, 0)) : "—") +
      kvItem("Форвард", isNum(journal.forward) ? esc(fmtNum(journal.forward, 0)) : "—") +
      kvItem("Файл", esc(journal.file != null ? String(journal.file) : "—")) +
      "</div>";
    out += '<div class="lab-stack">' + panel("Издержки", costsKv) + panel("Журнал", journalKv) + "</div>";
    return out;
  }

  /* ---------- диспетчер секций ---------- */

  function tabTitle(tab) {
    for (var i = 0; i < TABS.length; i++) if (TABS[i].id === tab) return TABS[i].label;
    return "Лаборатория";
  }

  function renderTabs(active) {
    return TABS.map(function (t) {
      return '<a href="#' + t.id + '" data-lab-tab="' + t.id + '"' +
        (t.id === active ? ' class="on" aria-current="page"' : "") + ">" + esc(t.label) + "</a>";
    }).join("");
  }

  function renderSection(tab, data, opts) {
    if (tab === "calc") return renderCalc(data, opts);
    if (tab === "whatif") return renderWhatif(data, opts);
    if (tab === "heatmap") return renderHeatmap(data, opts);
    if (tab === "regime") return renderRegime(data, opts);
    if (tab === "montecarlo") return renderMontecarlo(data, opts);
    if (tab === "forward") return renderForward(data, opts);
    if (tab === "diag") return renderDiag(data, opts);
    return renderCalc(data, opts);
  }

  function renderError(tab, message) {
    var title = tabTitle(tab);
    return sectionHead(title, "") + panel(title, LD.ui.errorBlock({
      title: "Не удалось получить данные",
      hint: message || "Ошибка сети или сервера.",
      action: "retry",
      actionLabel: "Повторить"
    }));
  }

  function renderLoading(tab) {
    var title = tabTitle(tab);
    return sectionHead(title, "загрузка…") + panel(title, LD.ui.skeleton({ kind: "rows", rows: 6 }));
  }

  /* ---------- браузерная обвязка ---------- */

  var state = {
    tab: "calc",
    data: {},
    mode: {},
    loading: {},
    error: {},
    calcError: null,
    mcError: null,
    whatifError: null,
    inputs: null
  };

  function request(path, params, opts) {
    opts = opts || {};
    var url = "/api/desk/lab" + path + (function () { var q = buildQuery(params); return q ? "?" + q : ""; })();
    var timeoutMs = opts.timeout || 15000;
    var ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    var timer = ctrl ? setTimeout(function () { try { ctrl.abort(); } catch (e) {} }, timeoutMs) : null;
    var init = { method: opts.method || "GET", headers: {} };
    if (opts.body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(opts.body);
    }
    if (ctrl) init.signal = ctrl.signal;
    return fetch(url, init).then(function (res) {
      return res.text().then(function (txt) {
        var data = null;
        try { data = txt ? JSON.parse(txt) : null; } catch (e) { data = null; }
        if (!res.ok) {
          var err = new Error(errorMessage(data, res.status));
          err.status = res.status;
          err.code = data && data.error && typeof data.error === "object" ? data.error.code : null;
          throw err;
        }
        if (data === null) {
          var pe = new Error("ответ не JSON");
          pe.code = "bad_json";
          throw pe;
        }
        return data;
      });
    }, function (e) {
      var ne = new Error(e && e.name === "AbortError" ? "таймаут " + Math.round(timeoutMs / 1000) + " с" : "сеть недоступна");
      ne.code = e && e.name === "AbortError" ? "timeout" : "network";
      throw ne;
    }).finally(function () { if (timer) clearTimeout(timer); });
  }

  function valOf(id, fallback) {
    var el = document.getElementById(id);
    if (!el) return fallback == null ? "" : fallback;
    return String(el.value == null ? "" : el.value).trim();
  }

  function readCalcInputs() {
    var cur = state.inputs.calc;
    return {
      symbol: valOf("labCalcSymbol", cur.symbol),
      side: valOf("labCalcSide", cur.side),
      entry: valOf("labCalcEntry", cur.entry),
      stop: valOf("labCalcStop", cur.stop),
      target: valOf("labCalcTarget", cur.target),
      deposit: valOf("labCalcDeposit", cur.deposit),
      risk_pct: valOf("labCalcRisk", cur.risk_pct)
    };
  }

  function readWhatifFilters() {
    var cur = state.inputs.whatif;
    return {
      rule: valOf("labWhatifRule", cur.rule),
      symbol: valOf("labWhatifSymbol", cur.symbol),
      session: valOf("labWhatifSession", cur.session),
      vol: valOf("labWhatifVol", cur.vol),
      regime: valOf("labWhatifRegime", cur.regime),
      tf: valOf("labWhatifTf", cur.tf),
      source: valOf("labWhatifSource", cur.source) || "all"
    };
  }

  function readHeatFilters() {
    var cur = state.inputs.heatmap;
    return { rule: valOf("labHeatRule", cur.rule), symbol: valOf("labHeatSymbol", cur.symbol) };
  }

  function readMcInputs() {
    var cur = state.inputs.montecarlo;
    return {
      winrate: valOf("labMcWinrate", cur.winrate),
      avg_win_r: valOf("labMcAvgWin", cur.avg_win_r),
      avg_loss_r: valOf("labMcAvgLoss", cur.avg_loss_r),
      n_trades: valOf("labMcNTrades", cur.n_trades),
      deposit: valOf("labMcDeposit", cur.deposit),
      risk_pct: valOf("labMcRisk", cur.risk_pct),
      runs: valOf("labMcRuns", cur.runs),
      seed: valOf("labMcSeed", cur.seed)
    };
  }

  function setApiState(mode) {
    var el = document.getElementById("labApiState");
    var txt = document.getElementById("labApiText");
    if (!el || !txt) return;
    if (mode === "live") { el.setAttribute("data-tone", "good"); txt.textContent = "API подключён"; }
    else if (mode === "demo") { el.setAttribute("data-tone", "acc"); txt.textContent = "демо-данные"; }
    else if (mode === "error") { el.setAttribute("data-tone", "short"); txt.textContent = "ошибка API"; }
    else { el.setAttribute("data-tone", "mut"); txt.textContent = "API —"; }
  }

  function demoFor(tab) {
    if (tab === "whatif") return demoWhatif(state.inputs.whatif);
    if (tab === "heatmap") return clone(DEMO.heatmap);
    if (tab === "regime") return clone(DEMO.regime);
    if (tab === "forward") return clone(DEMO.forwardCurve);
    if (tab === "diag") return clone(DEMO.diag);
    return null;
  }

  function render(tab) {
    if (tab !== state.tab) return;
    var view = document.getElementById("labSection");
    if (!view) return;
    var nav = document.getElementById("labTabs");
    if (nav) nav.innerHTML = renderTabs(state.tab);
    if (state.loading[tab]) {
      view.innerHTML = renderLoading(tab);
      return;
    }
    if (state.mode[tab] === "error" && !state.data[tab]) {
      view.innerHTML = renderError(tab, state.error[tab]);
      return;
    }
    var opts = { demo: state.mode[tab] === "demo" };
    if (tab === "calc") {
      opts.inputs = state.inputs.calc;
      opts.error = state.calcError;
    } else if (tab === "whatif") {
      opts.filters = state.inputs.whatif;
      opts.error = state.whatifError;
    } else if (tab === "heatmap") {
      opts.filters = state.inputs.heatmap;
    } else if (tab === "montecarlo") {
      opts.inputs = state.inputs.montecarlo;
      opts.error = state.mcError;
    }
    view.innerHTML = renderSection(tab, state.data[tab] || null, opts);
  }

  function fetchCalc() {
    var raw = state.inputs.calc;
    var parsed = parseCalcInputs(raw);
    if (!parsed.ok) {
      state.calcError = parsed.error;
      render("calc");
      return;
    }
    state.calcError = null;
    state.loading.calc = true;
    render("calc");
    var params = {
      symbol: parsed.symbol, entry: parsed.entry, stop: parsed.stop,
      target: parsed.target, deposit: parsed.deposit, risk_pct: parsed.riskPct, side: parsed.side
    };
    request("/calc", params).then(function (data) {
      state.loading.calc = false;
      state.data.calc = data;
      state.mode.calc = "live";
      setApiState("live");
      render("calc");
    }, function (e) {
      state.loading.calc = false;
      if (isUnavailable(e)) {
        try {
          state.data.calc = localCalc(raw);
          state.mode.calc = "demo";
          setApiState("demo");
        } catch (le) {
          state.data.calc = null;
          state.calcError = le.message || "Не удалось рассчитать";
        }
        render("calc");
      } else if (e.status === 400) {
        state.calcError = e.message || "Проверьте параметры сделки";
        setApiState("live");
        render("calc");
      } else {
        state.mode.calc = "error";
        state.error.calc = e.message;
        state.data.calc = null;
        setApiState("error");
        render("calc");
      }
    });
  }

  function fetchWhatif() {
    var f = state.inputs.whatif;
    state.whatifError = null;
    state.loading.whatif = true;
    render("whatif");
    var params = {
      rule: f.rule, symbol: f.symbol, session: f.session, vol: f.vol,
      regime: f.regime, tf: f.tf, source: f.source || "all"
    };
    request("/whatif", params).then(function (data) {
      state.loading.whatif = false;
      state.data.whatif = data;
      state.mode.whatif = "live";
      setApiState("live");
      render("whatif");
    }, function (e) {
      state.loading.whatif = false;
      if (isUnavailable(e)) {
        var hasAny = !!(params.rule || params.symbol || params.session || params.vol || params.regime || params.tf || (params.source && params.source !== "all"));
        var demo = demoWhatif(hasAny || state.mode.whatif === "demo" ? params : null);
        state.data.whatif = demo;
        state.inputs.whatif = merge(state.inputs.whatif, demo.filters);
        state.mode.whatif = "demo";
        setApiState("demo");
        render("whatif");
      } else if (e.status === 400) {
        state.whatifError = e.message || "Проверьте фильтры";
        setApiState("live");
        render("whatif");
      } else {
        state.mode.whatif = "error";
        state.error.whatif = e.message;
        state.data.whatif = null;
        setApiState("error");
        render("whatif");
      }
    });
  }

  function fetchHeatmap() {
    var f = state.inputs.heatmap;
    state.loading.heatmap = true;
    render("heatmap");
    request("/heatmap", { rule: f.rule, symbol: f.symbol }).then(function (data) {
      state.loading.heatmap = false;
      state.data.heatmap = data;
      state.mode.heatmap = "live";
      setApiState("live");
      render("heatmap");
    }, function (e) {
      state.loading.heatmap = false;
      if (isUnavailable(e)) {
        state.data.heatmap = clone(DEMO.heatmap);
        state.mode.heatmap = "demo";
        setApiState("demo");
        render("heatmap");
      } else {
        state.mode.heatmap = "error";
        state.error.heatmap = e.message;
        state.data.heatmap = null;
        setApiState("error");
        render("heatmap");
      }
    });
  }

  function fetchMc() {
    var parsed = parseMcInputs(state.inputs.montecarlo);
    if (!parsed.ok) {
      state.mcError = parsed.error;
      render("montecarlo");
      return;
    }
    state.mcError = null;
    state.loading.montecarlo = true;
    render("montecarlo");
    request("/montecarlo", null, { method: "POST", body: parsed.payload }).then(function (data) {
      state.loading.montecarlo = false;
      state.data.montecarlo = data;
      state.mode.montecarlo = "live";
      setApiState("live");
      render("montecarlo");
    }, function (e) {
      state.loading.montecarlo = false;
      if (isUnavailable(e)) {
        try {
          state.data.montecarlo = localMontecarlo(parsed.payload);
          state.mode.montecarlo = "demo";
          setApiState("demo");
        } catch (le) {
          state.data.montecarlo = null;
          state.mcError = le.message || "Не удалось выполнить симуляцию";
        }
        render("montecarlo");
      } else if (e.status === 400) {
        state.mcError = e.message || "Проверьте параметры симуляции";
        setApiState("live");
        render("montecarlo");
      } else {
        state.mode.montecarlo = "error";
        state.error.montecarlo = e.message;
        state.data.montecarlo = null;
        setApiState("error");
        render("montecarlo");
      }
    });
  }

  function fetchSimple(tab, path) {
    state.loading[tab] = true;
    state.error[tab] = null;
    render(tab);
    request(path, null).then(function (data) {
      state.loading[tab] = false;
      state.data[tab] = data;
      state.mode[tab] = "live";
      setApiState("live");
      render(tab);
    }, function (e) {
      state.loading[tab] = false;
      if (isUnavailable(e)) {
        state.data[tab] = demoFor(tab);
        state.mode[tab] = "demo";
        setApiState("demo");
        render(tab);
      } else {
        state.mode[tab] = "error";
        state.error[tab] = e.message;
        state.data[tab] = null;
        setApiState("error");
        render(tab);
      }
    });
  }

  function loadTab(tab) {
    if (tab === "calc") return fetchCalc();
    if (tab === "whatif") return fetchWhatif();
    if (tab === "heatmap") return fetchHeatmap();
    if (tab === "montecarlo") return fetchMc();
    if (tab === "regime") return fetchSimple("regime", "/regime");
    if (tab === "forward") return fetchSimple("forward", "/forward-curve");
    if (tab === "diag") return fetchSimple("diag", "/diag");
  }

  function tabFromHash() {
    var h = String(root.location && root.location.hash || "").replace(/^#\/?/, "");
    for (var i = 0; i < TABS.length; i++) if (TABS[i].id === h) return h;
    return "calc";
  }

  function onHash() {
    var raw = String(root.location && root.location.hash || "").replace(/^#\/?/, "");
    if (raw === "labSection") {
      var sec = document.getElementById("labSection");
      if (sec && typeof sec.focus === "function") sec.focus();
      return;
    }
    var tab = tabFromHash();
    state.tab = tab;
    if (typeof document !== "undefined") document.title = tabTitle(tab) + " — Лаборатория — LIQUIDITY DESK";
    render(tab);
    loadTab(tab);
  }

  function init() {
    if (typeof document === "undefined") return;
    if (!document.getElementById("labSection")) return;
    state.inputs = {
      calc: merge(CALC_DEFAULTS),
      whatif: { rule: "", symbol: "", session: "", vol: "", regime: "", tf: "", source: "all" },
      heatmap: { rule: "", symbol: "" },
      montecarlo: merge(MC_DEFAULTS)
    };
    var view = document.getElementById("labSection");
    var nav = document.getElementById("labTabs");
    if (nav) nav.innerHTML = renderTabs(state.tab);
    view.addEventListener("submit", function (ev) {
      var form = ev.target && ev.target.closest ? ev.target.closest("form[data-lab-form]") : null;
      if (!form) return;
      ev.preventDefault();
      var kind = form.getAttribute("data-lab-form");
      if (kind === "calc") { state.inputs.calc = readCalcInputs(); fetchCalc(); }
      else if (kind === "whatif") { state.inputs.whatif = readWhatifFilters(); fetchWhatif(); }
      else if (kind === "heatmap") { state.inputs.heatmap = readHeatFilters(); fetchHeatmap(); }
      else if (kind === "montecarlo") { state.inputs.montecarlo = readMcInputs(); fetchMc(); }
    });
    view.addEventListener("change", function (ev) {
      var t = ev.target;
      if (!t || !t.getAttribute || t.getAttribute("data-lab-auto") !== "whatif") return;
      state.inputs.whatif = readWhatifFilters();
      fetchWhatif();
    });
    view.addEventListener("click", function (ev) {
      var btn = ev.target && ev.target.closest ? ev.target.closest('[data-action="retry"]') : null;
      if (btn) loadTab(state.tab);
    });
    if (document.addEventListener) {
      document.addEventListener("click", function (ev) {
        var skip = ev.target && ev.target.closest ? ev.target.closest("a.ld-skip") : null;
        if (!skip) return;
        ev.preventDefault();
        if (view && typeof view.focus === "function") view.focus();
      });
    }
    var refresh = document.getElementById("labRefresh");
    if (refresh) refresh.addEventListener("click", function () { loadTab(state.tab); });
    root.addEventListener("hashchange", onHash);
    onHash();
  }

  var Lab = {
    TABS: TABS,
    DEMO: DEMO,
    DEMO_BANNER_TEXT: DEMO_BANNER_TEXT,
    CALC_DEFAULTS: CALC_DEFAULTS,
    MC_DEFAULTS: MC_DEFAULTS,
    buildQuery: buildQuery,
    errorMessage: errorMessage,
    isUnavailable: isUnavailable,
    fmtRateAuto: fmtRateAuto,
    fmtProb: fmtProb,
    sliceLabel: sliceLabel,
    sparkline: sparkline,
    heatStyle: heatStyle,
    corrStyle: corrStyle,
    parseCalcInputs: parseCalcInputs,
    localCalc: localCalc,
    symbolSpec: symbolSpec,
    parseMcInputs: parseMcInputs,
    localMontecarlo: localMontecarlo,
    percentile: percentile,
    histogramHtml: histogramHtml,
    renderTabs: renderTabs,
    renderCalc: renderCalc,
    renderWhatif: renderWhatif,
    renderHeatmap: renderHeatmap,
    renderRegime: renderRegime,
    renderMontecarlo: renderMontecarlo,
    renderForward: renderForward,
    renderDiag: renderDiag,
    renderSection: renderSection,
    renderError: renderError,
    renderLoading: renderLoading,
    demoWhatif: demoWhatif
  };
  root.Lab = Lab;

  if (typeof document !== "undefined") {
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
    else init();
  }
})();
