/* liquidity-desk SPA — screen «Анализ рынка» (#/scenarios).
   Данные: GET /api/desk/scenarios, POST /api/desk/scenarios/scan.
   Только цена: диапазоны, уровни входа/пробоя, лимит, SL, TP, R:R, вероятность. */
(function () {
  var root = typeof window !== "undefined" ? window : globalThis;
  var LD = (root.LD = root.LD || {});
  var esc = LD.esc, isNum = LD.isNum, fmtNum = LD.fmtNum;
  var U = function () { return LD.ui; };

  var TF_ORDER = ["15m", "1h", "4h", "1d"];
  var REGIME_META = {
    accumulation: { label: "накопление", tone: "acc" },
    breakout_up: { label: "тренд вверх", tone: "good" },
    breakout_down: { label: "тренд вниз", tone: "short" },
    range: { label: "боковик", tone: "mut" },
    no_data: { label: "нет данных", tone: "mut" }
  };
  var STATE_META = {
    triggered: { label: "сейчас: пробой", tone: "acc" },
    at_limit: { label: "сейчас: лимит", tone: "acc" },
    near: { label: "близко", tone: "acc" },
    waiting: { label: "ждать", tone: "mut" },
    watch: { label: "диапазон", tone: "mut" },
    expired: { label: "истёк", tone: "mut" },
    no_data: { label: "нет данных", tone: "mut" }
  };
  var KIND_TONE = { A: "good", B: "short", C: "mut" };
  var RULE_TONE = { active: "good", probation: "acc", retired: "short" };
  var STATUS_RU = {
    waiting: "ожидание", confirmed: "подтверждён", filled: "исполнен",
    tp: "цель", sl: "стоп", expired: "истёк", cancelled: "отменён"
  };

  function fmtPrice(symbol, v, digits) {
    if (!isNum(v)) return "—";
    var d = isNum(digits) ? Number(digits) : (LD.precisionOf ? LD.precisionOf(symbol) : LD.defaultPrecision(symbol));
    return LD.fmtPrice(v, d);
  }
  function regimeMeta(key) {
    return REGIME_META[String(key || "no_data")] || REGIME_META.no_data;
  }
  function stateMeta(key) {
    return STATE_META[String(key || "waiting")] || STATE_META.waiting;
  }
  function probText(prob) {
    if (!prob || typeof prob !== "object") return "мало данных";
    var n = isNum(prob.n) ? Number(prob.n) : 0;
    if (!isNum(prob.p) || n < 10) return "мало данных (n=" + fmtNum(n, 0) + ")";
    var ci = "";
    if (isNum(prob.ci_low) && isNum(prob.ci_high)) {
      ci = ", ДИ " + Math.round(Number(prob.ci_low) * 100) + "–" + Math.round(Number(prob.ci_high) * 100) + "%";
    }
    return Math.round(Number(prob.p) * 100) + "% (n=" + fmtNum(n, 0) + ci + ")";
  }
  function ruleBadge(sc) {
    if (!sc || !sc.mapped_rule) return "";
    var st = String(sc.rule_status || "probation");
    var tone = RULE_TONE[st] || "mut";
    return '<span class="scn-rule" data-tone="' + esc(tone) + '">' + esc(sc.mapped_rule) +
      " · " + esc(st) + "</span>";
  }
  function kindBadge(kind) {
    var k = String(kind || "C").toUpperCase();
    var tone = KIND_TONE[k] || "mut";
    return '<span class="scn-kind" data-tone="' + esc(tone) + '">' + esc(k) + "</span>";
  }
  function stateBadge(sc) {
    var meta = stateMeta(sc && sc.state);
    return '<span class="scn-state" data-tone="' + esc(meta.tone) + '">' + esc(meta.label) + "</span>";
  }
  function usdLineHtml(sc) {
    var dl = sc && sc.dollar_lots && typeof sc.dollar_lots === "object" ? sc.dollar_lots : null;
    if (!dl) return "";
    var risk = LD.usdMapText(dl, "risk_usd", false);
    var profit = LD.usdMapText(dl, "profit_usd", true);
    if (risk === "—" && profit === "—") return "";
    var note = LD.usdConversionNote(dl);
    var parts = [];
    if (risk !== "—") parts.push('<span class="dim">риск</span> <b class="num">' + esc(risk) + "</b>");
    if (profit !== "—") parts.push('<span class="dim">цель</span> <b class="num tone-good">' + esc(profit) + "</b>");
    return '<span class="scn-usd" title="' + esc("суммы для лота 0.01 / 0.03" + (note ? "; " + note : "")) + '">' +
      "<i>0.01 / 0.03 лот</i> " + parts.join(' <span class="dim">→</span> ') + "</span>";
  }
  function ordersHtml(sc, symbol) {
    if (!sc || sc.kind === "C" || !isNum(sc.limit_entry)) {
      return '<span class="dim">без входа · наблюдение за границами</span>';
    }
    return '<span class="scn-orders">' +
      '<span class="scn-ord"><i>лимит</i> <b class="num">' + esc(fmtPrice(symbol, sc.limit_entry)) + "</b></span>" +
      '<span class="scn-ord"><i>SL</i> <b class="num">' + esc(fmtPrice(symbol, sc.sl)) + "</b></span>" +
      '<span class="scn-ord"><i>TP</i> <b class="num">' + esc(fmtPrice(symbol, sc.tp)) + "</b></span>" +
      '<span class="scn-ord"><i>R:R</i> <b class="num">' + esc(isNum(sc.rr) ? fmtNum(sc.rr, 2) : "—") + "</b></span>" +
      "</span>" + usdLineHtml(sc);
  }

  function scenarioRow(sc, symbol) {
    if (!sc || typeof sc !== "object") return "";
    var prob = sc.probability || {};
    var dir = sc.direction === "long" ? "покупка" : sc.direction === "short" ? "продажа" : "наблюдение";
    return '<div class="scn-sc" data-kind="' + esc(sc.kind || "") + '" data-state="' + esc(sc.state || "") + '">' +
      '<div class="scn-sc-head">' + kindBadge(sc.kind) +
      '<span class="scn-sc-title">' + esc(sc.title || sc.variant || "сценарий") + "</span>" +
      '<span class="dim">' + esc(dir) + "</span>" +
      stateBadge(sc) +
      '<span class="scn-prob" title="вероятность по историческим аналогам">p ' + esc(probText(prob)) + "</span>" +
      ruleBadge(sc) +
      "</div>" +
      '<div class="scn-sc-cond">' + esc(sc.condition || "—") + "</div>" +
      '<div class="scn-sc-body">' + ordersHtml(sc, symbol) +
      (sc.now_text ? ' <span class="scn-now">' + esc(sc.now_text) + "</span>" : "") +
      (isNum(sc.rr) && sc.kind !== "C" && prob.tp_given_confirm ? ' <span class="dim">· до TP ' + esc(probText(prob.tp_given_confirm)) + "</span>" : "") +
      "</div></div>";
  }

  function tfBlock(entry, symbol) {
    if (!entry || typeof entry !== "object") return "";
    var tf = String(entry.tf || "");
    if (!isNum(entry.bars) || Number(entry.bars) <= 0) return "";
    var meta = regimeMeta(entry.regime);
    var scs = Array.isArray(entry.scenarios) ? entry.scenarios : [];
    var rows = scs.map(function (sc) { return scenarioRow(sc, symbol); }).join("");
    var now = entry.now && entry.now.text ? entry.now.text : "";
    return '<div class="scn-tf" data-tf="' + esc(tf) + '">' +
      '<div class="scn-tf-head">' +
      '<span class="scn-tfbadge">' + esc(tf) + "</span>" +
      '<span class="scn-regime" data-tone="' + esc(meta.tone) + '">' + esc(meta.label) + "</span>" +
      (isNum(entry.atr_pctile) ? '<span class="dim">ATR-перцентиль ' + esc(fmtNum(entry.atr_pctile, 0)) + "</span>" : "") +
      (now ? '<span class="scn-tfnow">' + esc(now) + "</span>" : "") +
      "</div>" +
      (rows || '<div class="hint scn-nosc">активных сценариев нет — ждать уровень и пересчитать</div>') +
      "</div>";
  }

  function accumulationHtml(inst) {
    var acc = inst && inst.accumulation;
    if (!acc || typeof acc !== "object") {
      return '<div class="scn-accum dim">диапазон накопления не рассчитан: нет данных</div>';
    }
    var label = acc.basis === "day" ? "Диапазон дня 07:00–17:00 UTC" : "Накопление 20:00–07:00 UTC";
    var inside = isNum(acc.bars_after) && Number(acc.bars_after) > 0
      ? "внутри " + fmtNum(acc.bars_inside_after, 0) + "/" + fmtNum(acc.bars_after, 0) + " баров"
      : "баров после окна нет";
    var status = acc.detected
      ? '<span class="scn-regime" data-tone="acc">накопление</span>'
      : '<span class="scn-regime" data-tone="mut">не накопление</span>';
    return '<div class="scn-accum">' +
      '<span class="scn-accum-label">' + esc(label) + "</span> " + status +
      ' <b class="num">' + esc(acc.range_low_text || "—") + "–" + esc(acc.range_high_text || "—") + "</b>" +
      ' <span class="dim">· ширина ' + esc(isNum(acc.width_atr) ? fmtNum(acc.width_atr, 2) + " ATR" : "—") +
      " (" + esc(isNum(acc.width_pct) ? fmtNum(acc.width_pct, 2) + "%" : "—") + ")" +
      " · ATR-перцентиль " + esc(isNum(acc.atr_pctile) ? fmtNum(acc.atr_pctile, 0) : "—") +
      " · " + esc(inside) + "</span></div>";
  }

  function waitHtml(inst) {
    var w = inst && inst.wait;
    if (!w || typeof w !== "object") return "";
    var cond = w.rescan_condition || w.condition || "";
    return '<div class="scn-wait">' +
      '<span class="scn-wait-label">ждать</span> ' +
      '<span class="scn-wait-line">покупка от <b class="num">' + esc(w.buy_level_text || "—") + "</b>" +
      (isNum(w.buy_distance_atr) ? ' <span class="dim">(' + esc(fmtNum(w.buy_distance_atr, 1)) + " ATR / " +
        esc(isNum(w.buy_distance_pct) ? fmtNum(w.buy_distance_pct, 2) + "%" : "—") + ")</span>" : "") +
      " · продажа от <b class=\"num\">" + esc(w.sell_level_text || "—") + "</b>" +
      (isNum(w.sell_distance_atr) ? ' <span class="dim">(' + esc(fmtNum(w.sell_distance_atr, 1)) + " ATR / " +
        esc(isNum(w.sell_distance_pct) ? fmtNum(w.sell_distance_pct, 2) + "%" : "—") + ")</span>" : "") +
      "</span>" +
      (cond ? '<div class="scn-wait-cond">пересчитать: ' + esc(cond) + "</div>" : "") +
      "</div>";
  }

  function signalsHtml(inst) {
    var list = Array.isArray(inst && inst.signals) ? inst.signals : [];
    if (!list.length) return "";
    var rows = list.map(function (s) {
      if (!s || typeof s !== "object") return "";
      return '<div class="scn-sig">' +
        '<span class="mono">' + esc(s.rule_id || "—") + "</span> " +
        '<span class="dim">' + esc(s.direction || "") + "</span> → " +
        (s.scenario_kind ? '<span class="scn-kind" data-tone="' + esc(KIND_TONE[String(s.scenario_kind).toUpperCase()] || "mut") + '">' +
          esc(s.scenario_kind) + "</span> " : "") +
        (s.confirms ? '<span class="scn-state" data-tone="acc">подтверждает</span> ' : "") +
        '<span class="dim">' + esc(s.context_text || "") + "</span></div>";
    }).join("");
    return '<div class="scn-sigs"><div class="scn-sec">Сигналы и сценарий</div>' + rows + "</div>";
  }

  function usdCardNote(inst) {
    var tfs = inst && inst.tfs && typeof inst.tfs === "object" ? inst.tfs : {};
    var tfsKeys = Object.keys(tfs);
    for (var i = 0; i < tfsKeys.length; i++) {
      var scs = tfs[tfsKeys[i]] && Array.isArray(tfs[tfsKeys[i]].scenarios) ? tfs[tfsKeys[i]].scenarios : [];
      for (var j = 0; j < scs.length; j++) {
        var dl = scs[j] && scs[j].dollar_lots && typeof scs[j].dollar_lots === "object" ? scs[j].dollar_lots : null;
        var c = dl && dl.conversion && typeof dl.conversion === "object" ? dl.conversion : null;
        if (c && c.source === "estimated") {
          var pair = c.pair || "USD";
          var pp = isNum(c.pair_price) ? " " + fmtNum(c.pair_price, Number(c.pair_price) >= 10 ? 2 : 4) : "";
          return "суммы в $ — по контракту для лота 0.01 / 0.03; курс " + pair + pp +
            " оценочный (не курс брокера)";
        }
      }
    }
    return "";
  }

  function instrumentCard(inst) {
    if (!inst || typeof inst !== "object") return "";
    var sym = String(inst.symbol || "");
    var meta = regimeMeta(inst.regime);
    var tfs = inst.tfs && typeof inst.tfs === "object" ? inst.tfs : {};
    var tfBlocks = TF_ORDER.map(function (tf) { return tfBlock(tfs[tf], sym); }).join("");
    var closed = inst.market_closed ? ' <span class="scn-state" data-tone="mut">рынок закрыт</span>' : "";
    var inGame = inst.in_game ? '<span class="scn-state" data-tone="acc">в игре</span>' : "";
    var now = inst.now && inst.now.text ? inst.now.text : (inst.recommendation || "");
    var nowKind = inst.now && inst.now.kind ? inst.now.kind : "wait";
    var nowTone = (nowKind === "triggered" || nowKind === "limit" || nowKind === "near" || nowKind === "breakout") ? "acc" : "mut";
    return '<article class="scn-card" data-symbol="' + esc(sym) + '" data-rank="' + esc(inst.rank || "") + '">' +
      '<header class="scn-card-head">' +
      '<div class="scn-sym"><span class="scn-rank">#' + esc(inst.rank != null ? inst.rank : "—") + "</span> " +
      '<b class="scn-symbol">' + esc(sym) + "</b> <span class=\"dim\">" + esc(inst.name || "") + "</span></div>" +
      '<div class="scn-price num">' + esc(inst.price_text || fmtPrice(sym, inst.price)) + "</div>" +
      '<div class="scn-badges"><span class="scn-regime" data-tone="' + esc(meta.tone) + '">' + esc(inst.regime_label || meta.label) + "</span> " +
      '<span class="dim">' + esc(inst.session_short || "") + "</span> " + inGame + closed + "</div>" +
      "</header>" +
      '<div class="scn-nowline" data-tone="' + esc(nowTone) + '">' + esc(now) + "</div>" +
      accumulationHtml(inst) +
      (usdCardNote(inst) ? '<div class="scn-usdnote dim">' + esc(usdCardNote(inst)) + "</div>" : "") +
      '<div class="scn-tfs">' + tfBlocks + "</div>" +
      signalsHtml(inst) +
      waitHtml(inst) +
      "</article>";
  }

  function calibrationHtml(data) {
    var cal = data && data.calibration ? data.calibration : null;
    var pva = cal && cal.predicted_vs_actual ? cal.predicted_vs_actual : null;
    if (!cal) return "";
    var parts = [
      "сценариев " + fmtNum(cal.n_scenarios || 0, 0),
      "подтверждено " + fmtNum(cal.n_confirmed || 0, 0),
      "TP " + fmtNum(cal.tp || 0, 0),
      "SL " + fmtNum(cal.sl || 0, 0),
      "истёк " + fmtNum(cal.expired || 0, 0),
      "итог " + (isNum(cal.total_r) ? (Number(cal.total_r) >= 0 ? "+" : "") + fmtNum(cal.total_r, 2) + "R" : "—")
    ];
    var brier = "Brier: мало данных (n=" + fmtNum(pva && pva.n || 0, 0) + ")";
    if (pva && isNum(pva.brier) && pva.label !== "мало данных") {
      brier = "Brier " + fmtNum(pva.brier, 3) + " (n=" + fmtNum(pva.n, 0) + ")";
    }
    return '<section class="scn-cal panel">' +
      '<div class="panel-head"><h2 class="panel-title">Журнал сценариев и калибровка</h2>' +
      '<span class="panel-aside">' + esc(parts.join(" · ")) + " · " + esc(brier) + "</span></div>" +
      '<div class="hint">Журнал append-only: подтверждения и исходы фиксируются как есть, задним числом не переписываются. n&lt;10 — мало данных.</div>' +
      "</section>";
  }

  function historyUsdCell(it) {
    var dl = it && it.dollar_lots && typeof it.dollar_lots === "object" ? it.dollar_lots : null;
    if (!dl) return '<span class="dim">—</span>';
    var note = LD.usdConversionNote(dl);
    var realized = LD.usdMapText(dl, "realized_usd", true);
    var profit = LD.usdMapText(dl, "profit_usd", true);
    if (realized !== "—") {
      return '<span title="' + esc("реализовано для лота 0.01 / 0.03" + (note ? "; " + note : "")) + '">' +
        LD.usdMapHtml(dl, "realized_usd", true) + "</span>";
    }
    if (profit !== "—") {
      return '<span title="' + esc("потенциал у цели для лота 0.01 / 0.03" + (note ? "; " + note : "")) + '">' +
        '<span class="dim">→</span> ' + LD.usdMapHtml(dl, "profit_usd", true) + "</span>";
    }
    return '<span class="dim">—</span>';
  }

  function historyHtml(data) {
    var items = data && Array.isArray(data.history_today) ? data.history_today : [];
    if (!items.length) {
      return '<section class="scn-hist panel"><div class="panel-head"><h2 class="panel-title">Зафиксировано сегодня</h2></div>' +
        '<div class="hint">За сегодня подтверждений и исходов сценариев пока нет.</div></section>';
    }
    var rows = items.map(function (it) {
      if (!it || typeof it !== "object") return "";
      var st = String(it.status || "");
      var tone = st === "tp" || st === "confirmed" ? "good" : st === "sl" ? "short" : st === "filled" ? "acc" : "mut";
      var out = it.outcome || {};
      var r = isNum(out.r) ? (Number(out.r) >= 0 ? "+" : "") + fmtNum(out.r, 2) + "R" : "—";
      return '<tr data-scenario="' + esc(it.scenario_id || "") + '">' +
        '<td class="dim">' + esc(LD.fmtDateTimeMSK(it.confirmed_at_utc || it.created_at_utc) || "—") + "</td>" +
        "<td>" + esc(it.symbol || "—") + ' <span class="dim">' + esc(it.tf || "") + "</span></td>" +
        "<td>" + esc(it.title || (it.kind || "") + " · " + (it.variant || "")) + "</td>" +
        '<td><span class="scn-state" data-tone="' + tone + '">' + esc(STATUS_RU[st] || st || "—") + "</span></td>" +
        '<td class="num-cell">' + esc(it.limit_text || "—") + " / " + esc(it.sl_text || "—") + " / " + esc(it.tp_text || "—") + "</td>" +
        '<td class="num-cell">' + esc(probText({ p: it.p, n: it.n, ci_low: it.ci_low, ci_high: it.ci_high })) + "</td>" +
        '<td class="num-cell">' + esc(r) + "</td>" +
        '<td class="num-cell">' + historyUsdCell(it) + "</td></tr>";
    }).join("");
    return '<section class="scn-hist panel"><div class="panel-head"><h2 class="panel-title">Зафиксировано сегодня</h2>' +
      '<span class="panel-aside">' + fmtNum(items.length, 0) + " событий</span></div>" +
      '<div class="ld-table-wrap"><table class="ld-table scn-table"><thead><tr>' +
      "<th>Время MSK</th><th>Инструмент</th><th>Сценарий</th><th>Статус</th><th>Лимит / SL / TP</th><th>Вероятность</th><th>R</th>" +
      "<th>Профит $ (0.01/0.03)</th>" +
      "</tr></thead><tbody>" + rows + "</tbody></table></div>" +
      '<div class="hint">$ — для лота 0.01 / 0.03 по контракту: у исполненных — результат, у открытых — потенциал у цели. ' +
      "Для JPY/CHF/EUR курс конвертации оценочный.</div></section>";
  }

  function summaryHtml(data) {
    var s = data && data.summary ? data.summary : {};
    var tiles = [
      { label: "Инструментов", value: fmtNum(s.with_data || 0, 0) + " / " + fmtNum(s.instruments || 0, 0), hint: "есть закрытые бары" },
      { label: "Накопление", value: fmtNum(s.accumulation || 0, 0), hint: "узкий диапазон + низкая волатильность" },
      { label: "Отложенные ордера", value: fmtNum(s.waiting_orders || 0, 0), hint: "лимит/пробой по A/B" },
      { label: "В игре", value: fmtNum(s.in_game || 0, 0), hint: "уровень близко или триггер пройден" },
      { label: "Подтверждено сегодня", value: fmtNum(s.confirmed_today || 0, 0), hint: "записи в журнале" }
    ];
    return '<div class="ld-kpi-strip scn-kpis">' + tiles.map(function (t) {
      return U().kpiTile({ label: t.label, value: t.value, hint: t.hint });
    }).join("") + "</div>";
  }

  function styleBlock() {
    return "<style>" +
      ".scn-head{display:flex;justify-content:space-between;align-items:flex-start;gap:16px;flex-wrap:wrap;margin-bottom:12px}" +
      ".scn-actions{display:flex;align-items:center;gap:10px;flex-wrap:wrap}" +
      ".scn-card{border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin-bottom:12px;background:var(--bg-1,transparent)}" +
      ".scn-card-head{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap}" +
      ".scn-symbol{font-size:15px;letter-spacing:.02em}.scn-rank{color:var(--dim);font-size:11px}" +
      ".scn-price{font-size:17px;font-weight:600;margin-left:auto}" +
      ".scn-badges{display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:11.5px}" +
      ".scn-regime,.scn-kind,.scn-state,.scn-rule,.scn-tfbadge{display:inline-flex;align-items:center;padding:1px 6px;border-radius:4px;font-size:10.5px;letter-spacing:.04em;text-transform:uppercase;border:1px solid var(--line)}" +
      ".scn-regime[data-tone=acc],.scn-kind[data-tone=acc],.scn-state[data-tone=acc],.scn-rule[data-tone=acc],.scn-tfbadge{color:var(--acc);border-color:var(--acc)}" +
      ".scn-regime[data-tone=good],.scn-kind[data-tone=good],.scn-state[data-tone=good],.scn-rule[data-tone=good]{color:var(--good);border-color:var(--good)}" +
      ".scn-regime[data-tone=short],.scn-kind[data-tone=short],.scn-state[data-tone=short],.scn-rule[data-tone=short]{color:var(--short);border-color:var(--short)}" +
      ".scn-regime[data-tone=mut],.scn-kind[data-tone=mut],.scn-state[data-tone=mut],.scn-rule[data-tone=mut]{color:var(--dim);border-color:var(--line)}" +
      ".scn-nowline{margin:6px 0 4px;font-size:13px}.scn-nowline[data-tone=acc]{color:var(--acc)}" +
      ".scn-accum{font-size:12px;margin:4px 0 8px}.scn-accum-label{color:var(--dim);text-transform:uppercase;font-size:10.5px;letter-spacing:.05em}" +
      ".scn-tf{border-top:1px dashed var(--line);padding:8px 0 4px}" +
      ".scn-tf-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-size:12px;margin-bottom:4px}" +
      ".scn-tfnow{color:var(--dim)}" +
      ".scn-sc{padding:5px 0 6px 8px;border-left:2px solid var(--line);margin:4px 0}" +
      ".scn-sc[data-state=triggered],.scn-sc[data-state=at_limit]{border-left-color:var(--acc)}" +
      ".scn-sc-head{display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:12.5px}" +
      ".scn-sc-title{font-weight:600}.scn-prob{color:var(--dim);font-size:11.5px}" +
      ".scn-sc-cond{color:var(--dim);font-size:11.5px;margin:2px 0}" +
      ".scn-sc-body{display:flex;align-items:center;gap:10px;flex-wrap:wrap;font-size:12px}" +
      ".scn-orders{display:inline-flex;gap:10px;flex-wrap:wrap}.scn-ord i{font-style:normal;color:var(--dim);font-size:10.5px;text-transform:uppercase;letter-spacing:.04em;margin-right:3px}" +
      ".scn-usd{display:inline-flex;gap:8px;flex-wrap:wrap;align-items:center;font-size:11.5px}.scn-usd i{font-style:normal;color:var(--dim);font-size:10.5px;text-transform:uppercase;letter-spacing:.04em}" +
      ".scn-usdnote{font-size:11px;margin:2px 0 4px}" +
      ".scn-now{color:var(--acc);font-size:11.5px}" +
      ".scn-wait{margin-top:8px;padding:6px 8px;border:1px solid var(--line);border-radius:6px;font-size:12px}" +
      ".scn-wait-label{color:var(--dim);text-transform:uppercase;font-size:10.5px;letter-spacing:.05em;margin-right:4px}" +
      ".scn-wait-cond{color:var(--dim);font-size:11px;margin-top:2px}" +
      ".scn-sigs{margin-top:8px;font-size:12px}.scn-sec{color:var(--dim);text-transform:uppercase;font-size:10.5px;letter-spacing:.05em;margin-bottom:2px}" +
      ".scn-sig{margin:2px 0}.scn-cal{margin:10px 0}.scn-hist{margin:10px 0}" +
      ".scn-table td,.scn-table th{font-size:12px}" +
      "</style>";
  }

  function render(state) {
    state = state || {};
    var data = state.data || null;
    var head = '<div class="scn-head"><div>' +
      '<h1 class="ld-h1">Анализ рынка</h1>' +
      '<div class="hint">Только цена: накопление 20:00–07:00 UTC → сценарии A/B/C на вечер, утро Лондона и Нью-Йорк; ТФ 15m/1h/4h/1d; лимит, SL, TP, R:R и вероятность по историческим аналогам. ' +
      "$ рядом с TP/SL — справочный пересчёт хода цены для лота 0.01 и 0.03 по контракту инструмента; для JPY/CHF/EUR курс конвертации оценочный.</div>" +
      "</div><div class=\"scn-actions\">" +
      '<button class="btn btn-primary" type="button" data-action="scenarios-scan"' + (state.scanning ? " disabled" : "") + ">" +
      (state.scanning ? "Пересчитываю…" : "Пересчитать анализ") + "</button>" +
      (data && data.generated_at_utc ? '<span class="hint">расчёт ' + esc(LD.fmtDateTimeMSK(data.generated_at_utc)) + " MSK" +
        (data.cache && data.cache.hit ? " · кэш " + esc(fmtNum(data.cache.age_sec || 0, 0)) + " c" : "") + "</span>" : "") +
      "</div></div>";

    if (state.loading && !data) {
      return styleBlock() + head + U().skeleton({ kind: "cards", cards: 3 });
    }
    if (state.error && !data) {
      return styleBlock() + head + U().errorBlock({
        title: "Не удалось получить анализ рынка",
        hint: state.error.message || "ошибка сети",
        action: "scenarios-retry"
      });
    }
    if (!data) {
      return styleBlock() + head + U().empty({
        title: "Снимок анализа ещё не рассчитан",
        hint: "Нажмите «Пересчитать анализ»: движок посчитает диапазоны накопления, сценарии A/B/C и уровни по всем 10 инструментам.",
        action: "scenarios-scan",
        actionLabel: "Пересчитать анализ"
      });
    }
    var instruments = Array.isArray(data.instruments) ? data.instruments.filter(function (i) { return i && typeof i === "object"; }) : [];
    var banners = "";
    if (state.scanning) banners += U().banner({ kind: "info", text: "Пересчитываю анализ по 10 инструментам…" });
    if (state.scanError) banners += U().banner({ kind: "error", text: "Ошибка пересчёта: " + (state.scanError.message || "ошибка сети"), action: "scenarios-scan", actionLabel: "Повторить" });
    if (!instruments.length) {
      return styleBlock() + head + banners + U().empty({
        title: "В снимке пока нет инструментов",
        hint: "Нет закрытых баров или снимок пуст — нажмите «Пересчитать анализ».",
        action: "scenarios-scan",
        actionLabel: "Пересчитать анализ"
      });
    }
    var cards = instruments.map(instrumentCard).join("");
    var focus = instruments.filter(function (i) { return i.in_game; });
    var focusNote = focus.length
      ? '<div class="hint scn-focus">Сейчас в игре: ' + esc(focus.map(function (i) { return i.symbol; }).join(", ")) + " — отсортировано по близости к триггеру и вероятности.</div>"
      : '<div class="hint scn-focus">Сейчас ни один инструмент не у триггера — смотрите уровни «ждать» и условие пересчёта в карточках.</div>';
    return styleBlock() + head + banners +
      summaryHtml(data) + focusNote +
      calibrationHtml(data) +
      historyHtml(data) +
      '<div class="scn-list">' + cards + "</div>" +
      '<div class="hint">Вероятность — частоты исторических аналогов (n&lt;10 — мало данных), не гарантия. Уровни — только по цене; объёмы, лоты и плечо не используются в расчёте сценариев; $ для лота 0.01 / 0.03 — справочно.</div>';
  }

  LD.views = LD.views || {};
  LD.views.scenarios = {
    render: render,
    regimeMeta: regimeMeta,
    stateMeta: stateMeta,
    probText: probText,
    fmtPrice: fmtPrice,
    scenarioRow: scenarioRow,
    tfBlock: tfBlock,
    instrumentCard: instrumentCard,
    accumulationHtml: accumulationHtml,
    waitHtml: waitHtml,
    calibrationHtml: calibrationHtml,
    historyHtml: historyHtml
  };
})();
