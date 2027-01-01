/* liquidity-desk SPA — screen «Тренажёр» (#/trainer): bar replay + paper trades + bot. */
(function () {
  var root = typeof window !== "undefined" ? window : globalThis;
  var LD = (root.LD = root.LD || {});
  var esc = LD.esc, isNum = LD.isNum, fmtNum = LD.fmtNum, fmtPrice = LD.fmtPrice;
  var U = function () { return LD.ui; };

  var TF_SECONDS = { "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400 };
  var SPEEDS = [0.5, 1, 2, 4, 8];
  var REASON_RU = {
    tp: "тейк", sl: "стоп", be: "безубыток", manual: "вручную",
    timeout: "истечение окна", data_end: "конец данных", cancelled: "отменена", expired: "истекла"
  };

  function defaultSetup(options) {
    var d = (options && options.defaults) || {};
    var syms = options && Array.isArray(options.symbols) ? options.symbols : [];
    var tfs = options && Array.isArray(options.timeframes) ? options.timeframes : ["15m", "1h", "4h", "1d"];
    return {
      symbol: syms.length ? syms[0].symbol : "BTCUSD",
      tf: tfs.indexOf("15m") !== -1 ? "15m" : (tfs[0] || "15m"),
      startAt: "",
      randomStart: true,
      warmupBars: isNum(d.warmup_bars) ? Number(d.warmup_bars) : 200,
      riskPct: isNum(d.risk_pct) ? Number(d.risk_pct) : 0.5,
      botRuleId: d.bot_rule_id || ""
    };
  }
  function defaultOrder(session, setup) {
    var riskPct = session && session.settings && isNum(session.settings.risk_pct) ? Number(session.settings.risk_pct)
      : (setup && isNum(setup.riskPct) ? Number(setup.riskPct) : 0.5);
    return { side: "long", type: "market", entry: "", stop: "", target: "", size_r: 1, riskPct: riskPct, expires_bars: 8 };
  }

  function playIntervalMs(tf, speed) {
    var sec = TF_SECONDS[tf] || TF_SECONDS["15m"];
    var sp = isNum(speed) && Number(speed) > 0 ? Number(speed) : 1;
    return Math.max(150, sec * 1000 / sp);
  }

  function userActiveTrades(trades) {
    return (Array.isArray(trades) ? trades : []).filter(function (t) {
      return t && t.source !== "bot" && (t.status === "pending" || t.status === "open");
    });
  }
  function botActiveTrades(session) {
    if (!session) return [];
    var fromBot = Array.isArray(session.bot && session.bot.trades) ? session.bot.trades : [];
    var fromTrades = Array.isArray(session.trades) ? session.trades.filter(function (t) { return t && t.source === "bot"; }) : [];
    var seen = {};
    return fromBot.concat(fromTrades).filter(function (t) {
      if (!t || (t.status !== "pending" && t.status !== "open")) return false;
      if (t.id && seen[t.id]) return false;
      if (t.id) seen[t.id] = 1;
      return true;
    });
  }
  function canReveal(state) {
    var s = state && state.session;
    if (!s) return { ok: false, reason: "нет активной сессии" };
    if (s.revealed || s.status === "finished" || (state.finished === true)) return { ok: false, reason: "сессия уже завершена" };
    if (userActiveTrades(s.trades).length) return { ok: false, reason: "Сначала закройте позицию и отмените заявки" };
    if (botActiveTrades(s).length) return { ok: false, reason: "У бота открыта позиция — дождитесь её закрытия" };
    return { ok: true, reason: "" };
  }
  function currentR(trade, close) {
    if (!trade || !isNum(close)) return null;
    var entry = isNum(trade.entry_fill) ? Number(trade.entry_fill) : Number(trade.entry);
    var stop = Number(trade.stop);
    if (!isFinite(entry) || !isFinite(stop) || entry === stop) return null;
    var dir = trade.side === "short" ? -1 : 1;
    return (Number(close) - entry) * dir / Math.abs(entry - stop);
  }

  function orderCalc(order, session, options) {
    order = order || {};
    var settings = (session && session.settings) || {};
    var d = (options && options.defaults) || {};
    var equity = isNum(settings.start_equity) ? Number(settings.start_equity) : (isNum(d.start_equity) ? Number(d.start_equity) : 1000);
    var riskPct = isNum(order.riskPct) ? Number(order.riskPct) : (isNum(settings.risk_pct) ? Number(settings.risk_pct) : 0.5);
    var sizeR = isNum(order.size_r) ? Number(order.size_r) : 1;
    var riskUsd = equity * riskPct / 100 * sizeR;
    var bars = null;
    var close = null;
    var entry = isNum(order.entry) ? Number(order.entry) : null;
    if (order.type === "market") entry = null;
    var stop = isNum(order.stop) ? Number(order.stop) : null;
    var target = isNum(order.target) ? Number(order.target) : null;
    var errors = {};
    if (order.type !== "market" && (entry === null || entry <= 0)) errors.entry = "Укажите цену входа для заявки " + (order.type || "");
    if (stop === null || stop <= 0) errors.stop = "Стоп должен быть больше 0";
    if (target === null || target <= 0) errors.target = "Цель должна быть больше 0";
    if (!isNum(order.size_r) || sizeR < 0.25 || sizeR > 10) errors.size_r = "Размер должен быть от 0.25R до 10R";
    if (isNum(order.expires_bars) && (Number(order.expires_bars) < 1 || Number(order.expires_bars) > 100)) errors.expires_bars = "Срок заявки: от 1 до 100 баров";
    if (entry !== null && stop !== null && target !== null && !errors.entry) {
      if (order.side === "short") {
        if (!(target < entry && entry < stop)) errors.stop = "Для SHORT нужно: цель < вход < стоп";
      } else if (!(stop < entry && entry < target)) {
        errors.stop = "Для LONG нужно: стоп < вход < цель";
      }
    }
    var rr = null, lots = null;
    if (entry !== null && stop !== null && target !== null && entry !== stop) {
      var riskPerUnit = Math.abs(entry - stop);
      rr = Math.abs(target - entry) / riskPerUnit;
      lots = riskUsd / riskPerUnit;
    }
    return { ok: Object.keys(errors).length === 0, errors: errors, riskUsd: riskUsd, lots: lots, rr: rr, entry: entry, stop: stop, target: target, sizeR: sizeR, riskPct: riskPct };
  }

  function applyStepPayload(vs, resp) {
    if (!vs || !resp) return vs;
    var out = Object.assign({}, vs);
    var sess = Object.assign({}, vs.session || {});
    var trades = Array.isArray(sess.trades) ? sess.trades.slice() : [];
    function upsert(list) {
      (list || []).forEach(function (t) {
        if (!t || !t.id) return;
        var idx = -1;
        for (var i = 0; i < trades.length; i++) if (trades[i] && trades[i].id === t.id) { idx = i; break; }
        if (idx === -1) trades.push(t); else trades[idx] = Object.assign({}, trades[idx], t);
      });
    }
    if (Array.isArray(resp.positions)) upsert(resp.positions);
    if (Array.isArray(resp.closed)) upsert(resp.closed);
    if (Array.isArray(resp.fills)) {
      resp.fills.forEach(function (f) {
        var id = f && (f.trade_id || f.id);
        if (!id) return;
        for (var i = 0; i < trades.length; i++) {
          if (trades[i] && trades[i].id === id) {
            var patch = { status: f.status || "open" };
            if (f.price != null) patch.entry_fill = f.price;
            if (f.fill_bar_utc) patch.fill_bar_utc = f.fill_bar_utc;
            trades[i] = Object.assign({}, trades[i], patch);
          }
        }
      });
    }
    if (Array.isArray(resp.cancelled)) {
      resp.cancelled.forEach(function (c) {
        var id = typeof c === "string" ? c : (c && (c.id || c.trade_id));
        for (var i = 0; i < trades.length; i++) {
          if (trades[i] && trades[i].id === id) {
            trades[i] = Object.assign({}, trades[i], { status: "cancelled", close_reason: (c && c.reason) || "cancelled" });
          }
        }
      });
    }
    sess.trades = trades;
    if (resp.stats) sess.stats = resp.stats;
    if (resp.bot) {
      var bot = Object.assign({}, sess.bot || {});
      if (Array.isArray(resp.bot.trades)) bot.trades = resp.bot.trades;
      if (resp.bot.new_action) bot.last_action = resp.bot.new_action;
      sess.bot = bot;
    }
    if (resp.cursor != null) {
      sess.data = Object.assign({}, sess.data || {}, { cursor: resp.cursor });
      if (resp.cursor_bar_utc) sess.data.cursor_bar_utc = resp.cursor_bar_utc;
      out.cursor = resp.cursor;
    }
    if (resp.cursor_bar_utc) out.cursor_bar_utc = resp.cursor_bar_utc;
    if (resp.can_step != null) out.can_step = !!resp.can_step;
    if (resp.finished != null) out.finished = !!resp.finished;
    if (resp.finished) { sess.status = "finished"; }
    out.session = sess;
    if (Array.isArray(resp.bars) && resp.bars.length) out.bars = (out.bars || []).concat(resp.bars);
    if (resp.levels) out.levels = resp.levels;
    if (resp.zones) out.zones = resp.zones;
    if (Array.isArray(resp.warnings)) out.warnings = resp.warnings;
    out.lastStep = {
      newBars: Array.isArray(resp.bars) ? resp.bars.length : 0,
      fills: Array.isArray(resp.fills) ? resp.fills : [],
      closed: Array.isArray(resp.closed) ? resp.closed : [],
      cancelled: Array.isArray(resp.cancelled) ? resp.cancelled : []
    };
    return out;
  }

  function tradeStatusBadge(t) {
    if (!t) return "";
    if (t.status === "pending") return '<span class="ld-status" data-state="armed" data-tone="acc"><span class="ld-status-sym" aria-hidden="true">◐</span>заявка</span>';
    if (t.status === "open") return LD.statusBadge("active", { label: "в сделке" });
    if (t.status === "cancelled") return LD.statusBadge("closed_invalidated", { label: "отменена" });
    if (t.status === "expired") return LD.statusBadge("closed_invalidated", { label: "истекла" });
    var reason = (t.exit && t.exit.reason) || t.close_reason || "";
    if (reason === "tp") return LD.statusBadge("closed_tp");
    if (reason === "sl") return LD.statusBadge("closed_sl");
    if (reason === "be") return LD.statusBadge("closed_timeout", { label: "безубыток" });
    return LD.statusBadge("closed_timeout", { label: REASON_RU[reason] || "закрыта" });
  }
  function tradeDir(t) {
    var long = t && t.side === "long";
    return '<span class="tone-' + (long ? "good" : "short") + '">' + (long ? "LONG ▲" : "SHORT ▼") + "</span>";
  }

  /* ---------- pure chart model ---------- */
  function chartModel(state) {
    var precision = state && state.session && isNum(state.session.precision) ? Number(state.session.precision)
      : LD.defaultPrecision(state && state.session && state.session.symbol);
    var bars = (Array.isArray(state && state.bars) ? state.bars : []).map(function (b) {
      if (!b) return null;
      var t = typeof b.time === "number" ? b.time : Math.floor(Date.parse(b.time) / 1000);
      var o = Number(b.open), h = Number(b.high), l = Number(b.low), c = Number(b.close);
      if (!isFinite(t) || !isFinite(o) || !isFinite(h) || !isFinite(l) || !isFinite(c)) return null;
      if (o <= 0 || h <= 0 || l <= 0 || c <= 0 || h < l) return null;
      return { time: t, open: o, high: h, low: l, close: c, volume: isNum(b.volume) && Number(b.volume) > 0 ? Number(b.volume) : null };
    }).filter(Boolean).sort(function (a, b) { return a.time - b.time; });

    var session = state && state.session;
    var active = userActiveTrades(session ? session.trades : []);
    var ref = active[0] || null;
    if (!ref && state && state.selectedTradeId && session) {
      var all = Array.isArray(session.trades) ? session.trades : [];
      for (var i = 0; i < all.length; i++) if (all[i] && all[i].id === state.selectedTradeId) { ref = all[i]; break; }
    }
    var lines = [];
    if (ref) {
      var entry = isNum(ref.entry_fill) ? Number(ref.entry_fill) : (isNum(ref.entry) ? Number(ref.entry) : null);
      var stop = isNum(ref.stop) ? Number(ref.stop) : null;
      var target = isNum(ref.target) ? Number(ref.target) : null;
      if (entry !== null) lines.push({ price: entry, title: "вход " + fmtPrice(entry, precision), tone: "dom", dashed: false });
      if (stop !== null) lines.push({ price: stop, title: "стоп " + fmtPrice(stop, precision), tone: "short", dashed: false });
      if (target !== null) lines.push({ price: target, title: "цель " + fmtPrice(target, precision), tone: "good", dashed: true });
      if (ref.exit && isNum(ref.exit.price)) lines.push({ price: Number(ref.exit.price), title: "выход " + fmtPrice(ref.exit.price, precision), tone: "acc", dashed: true });
    }
    var used = lines.map(function (l) { return l.price; });
    var levels = (state && state.levels) || {};
    function addLevel(lv, prefix) {
      if (!lv || !isNum(lv.price)) return;
      var p = Number(lv.price);
      for (var j = 0; j < used.length; j++) if (Math.abs(used[j] - p) < 1e-9) return;
      used.push(p);
      lines.push({ price: p, title: prefix + " " + fmtPrice(p, precision) + (lv.label ? " · " + lv.label : ""), tone: "mut", dashed: true });
    }
    (Array.isArray(levels.up) ? levels.up.slice(0, 2) : []).forEach(function (lv) { addLevel(lv, "сопротивление"); });
    (Array.isArray(levels.down) ? levels.down.slice(0, 2) : []).forEach(function (lv) { addLevel(lv, "поддержка"); });

    var markers = [];
    if (ref) {
      function mark(iso, shape, tone, text) {
        if (!iso) return;
        var t = Math.floor(Date.parse(iso) / 1000);
        if (!isFinite(t)) return;
        markers.push({ time: t, position: shape === "arrowUp" ? "belowBar" : "aboveBar", shape: shape, tone: tone, text: text });
      }
      if (ref.fill_bar_utc) mark(ref.fill_bar_utc, ref.side === "long" ? "arrowUp" : "arrowDown", ref.side === "long" ? "good" : "short", (ref.side === "long" ? "LONG" : "SHORT") + " · вход");
      if (ref.exit && ref.exit.bar_utc) mark(ref.exit.bar_utc, "circle", "mut", "выход");
    }
    var zones = (Array.isArray(state && state.zones) ? state.zones : []).filter(function (z) {
      return z && isNum(z.from) && isNum(z.to);
    }).map(function (z) {
      return { kind: z.kind || "zone", direction: z.direction || null, from: Number(z.from), to: Number(z.to), label: z.label || "" };
    });
    return { bars: bars, precision: precision, lines: lines, zones: zones, markers: markers, selectedTradeId: state && state.selectedTradeId || null };
  }

  /* ---------- CSV ---------- */
  function csvCell(v) {
    var s = v === null || v === undefined ? "" : String(v);
    if (/[",\n\r;]/.test(s)) return '"' + s.replace(/"/g, '""') + '"';
    return s;
  }
  function sessionTradesCSV(trades) {
    var cols = ["id", "source", "rule_id", "side", "type", "entry", "entry_fill", "stop", "target", "size_r", "status", "exit_price", "reason", "r", "mfe_r", "mae_r", "closed_at_utc", "peeked"];
    var lines = [cols.join(",")];
    (trades || []).forEach(function (t) {
      if (!t) return;
      var ex = t.exit || {};
      lines.push([t.id, t.source, t.rule_id, t.side, t.type, t.entry, t.entry_fill, t.stop, t.target, t.size_r,
        t.status, ex.price, ex.reason || t.close_reason, t.r, t.mfe_r, t.mae_r, t.closed_at_utc || ex.at_utc, t.peeked].map(csvCell).join(","));
    });
    return lines.join("\n") + "\n";
  }
  function journalCSV(items) {
    var cols = ["session_id", "trade_id", "source", "symbol", "tf", "side", "type", "entry", "exit", "reason", "r", "mfe_r", "mae_r", "closed_at_utc", "peeked"];
    var lines = [cols.join(",")];
    (items || []).forEach(function (t) {
      if (!t) return;
      lines.push([t.session_id, t.trade_id || t.id, t.source, t.symbol, t.tf, t.side, t.type, t.entry, t.exit, t.reason, t.r, t.mfe_r, t.mae_r, t.closed_at_utc, t.peeked].map(csvCell).join(","));
    });
    return lines.join("\n") + "\n";
  }

  /* ---------- sub-renderers ---------- */
  function sessionStatus(state) {
    var s = state.session;
    if (!s) return { key: "none", label: "", tone: "mut" };
    if (s.revealed || s.peeked || (s.stats && s.stats.peeked)) return { key: "peeked", label: "с подсмотром", tone: "acc" };
    if (s.status === "finished" || state.finished) return { key: "finished", label: "завершена", tone: "mut" };
    if (state.playing) return { key: "running", label: "идёт", tone: "dom" };
    return { key: "paused", label: "пауза", tone: "mut" };
  }

  function renderChip(state) {
    var s = state.session;
    if (!s) return "";
    var st = sessionStatus(state);
    var total = s.data && isNum(s.data.bars_total) ? s.data.bars_total : "—";
    var cursor = isNum(state.cursor) ? state.cursor : (s.data && isNum(s.data.cursor) ? s.data.cursor : "—");
    var chip = LD.pairLabel(s.symbol) + " · " + s.tf + " · бар " + cursor + "/" + total + " · " + LD.fmtTimeMSK(state.cursor_bar_utc || (s.data && s.data.cursor_bar_utc)) + " MSK";
    var badge = '<span class="ld-status" data-state="' + (st.key === "peeked" ? "stale" : st.key === "running" ? "triggered" : "watching") + '" data-tone="' + st.tone + '"><span class="ld-status-sym" aria-hidden="true">' +
      (st.key === "running" ? "●" : st.key === "peeked" ? "◷" : "○") + "</span>" + esc(st.label) + "</span>";
    return '<span class="ld-trainer-chip num">' + esc(chip) + "</span> " + badge;
  }

  function renderBanner(state) {
    var parts = [];
    var s = state.session;
    if (state.revealedBanner) parts.push(U().banner({ kind: "stale", text: state.revealedBanner }));
    if (state.actionError) parts.push(U().banner({ kind: "error", text: state.actionError }));
    if (state.finished && !state.revealedBanner) parts.push(U().banner({ kind: "info", text: "Данные закончились — сессия завершена." }));
    if (state.orderError) parts.push(U().banner({ kind: "error", text: state.orderError }));
    if (Array.isArray(state.warnings) && state.warnings.length) {
      parts.push(U().banner({ kind: "info", text: state.warnings.map(String).join(" · ") }));
    }
    if (s && s.settings && s.settings.costs_measured === false) {
      parts.push('<div class="hint">издержки оценочные (' + esc(fmtNum(s.settings.cost_r != null ? s.settings.cost_r : 0.05, 2)) + "R) · исполнение по цене заявки, без проскальзывания</div>");
    }
    return parts.join("");
  }

  function renderSetup(state) {
    var o = state.options || {};
    var setup = state.setup || defaultSetup(o);
    var syms = Array.isArray(o.symbols) ? o.symbols : [];
    var tfs = Array.isArray(o.timeframes) && o.timeframes.length ? o.timeframes : ["15m", "1h", "4h", "1d"];
    var rules = Array.isArray(o.rules) ? o.rules : [];
    var symOpts = syms.length
      ? syms.map(function (s) { return '<option value="' + esc(s.symbol) + '"' + (s.symbol === setup.symbol ? " selected" : "") + ">" + esc(LD.pairLabel(s.symbol) + " — " + (s.name || s.symbol)) + "</option>"; }).join("")
      : '<option value="">нет инструментов</option>';
    var tfChips = tfs.map(function (t) {
      var on = setup.tf === t;
      return '<button class="ld-chip' + (on ? " on" : "") + '" type="button" data-action="trainer-set-tf" data-tf="' + esc(t) + '" aria-pressed="' + (on ? "true" : "false") + '">' + esc(t) + "</button>";
    }).join("");
    var ruleOpts = '<option value=""' + (!setup.botRuleId ? " selected" : "") + ">выкл — торгую сам</option>" + rules.map(function (r) {
      var allowed = !Array.isArray(r.tf) || !r.tf.length || r.tf.indexOf(setup.tf) !== -1;
      var n = r.stats && isNum(r.stats.n) ? Number(r.stats.n) : 0;
      var label = (r.name || r.id) + " · " + LD.verdictLabel(r.status || "probation", { rule: true }) + (n < 30 ? " · предварительно (n=" + n + ")" : "");
      if (!allowed) label += " · недоступно на " + setup.tf;
      return '<option value="' + esc(r.id) + '"' + (setup.botRuleId === r.id ? " selected" : "") + (allowed ? "" : " disabled") + ">" + esc(label) + "</option>";
    }).join("");
    var avail = null;
    (Array.isArray(o.availability) ? o.availability : []).forEach(function (a) {
      if (a && a.symbol === setup.symbol && a.tf === setup.tf) avail = a;
    });
    var availText = avail
      ? "Доступно " + fmtNum(avail.bars, 0) + " баров · " + LD.fmtDateMSK(avail.from_utc) + " — " + LD.fmtDateMSK(avail.to_utc) + " · источник: " + (avail.source || "—")
      : "Нет истории для " + LD.pairLabel(setup.symbol) + " · " + setup.tf + " — выберите другой ТФ или инструмент";
    var body = '<div class="ld-trainer-setup">' +
      '<div class="ld-form-grid">' +
      '<label class="ld-field"><span class="ld-field-label">Инструмент</span><select class="ld-input" data-trainer-setup="symbol">' + symOpts + "</select></label>" +
      '<div class="ld-field"><span class="ld-field-label">Таймфрейм</span><div class="ld-chips">' + tfChips + "</div></div>" +
      '<label class="ld-field"><span class="ld-field-label">Старт (дата, опционально)</span><input class="ld-input" type="date" data-trainer-setup="startAt" value="' + esc(setup.startAt || "") + '"' + (setup.randomStart ? " disabled" : "") + " /></label>" +
      '<label class="ld-check ld-field-check"><input type="checkbox" data-trainer-setup="randomStart"' + (setup.randomStart ? " checked" : "") + " /> случайный старт</label>" +
      '<label class="ld-field"><span class="ld-field-label">Warmup, баров</span><input class="ld-input num" type="number" min="' + (isNum(o.defaults && o.defaults.min_warmup_bars) ? o.defaults.min_warmup_bars : 50) + '" step="10" data-trainer-setup="warmupBars" value="' + esc(setup.warmupBars) + '" /></label>' +
      '<label class="ld-field"><span class="ld-field-label">Риск на сделку, %</span><input class="ld-input num" type="number" min="0.1" step="0.1" data-trainer-setup="riskPct" value="' + esc(setup.riskPct) + '" /></label>' +
      '<label class="ld-field ld-field-wide"><span class="ld-field-label">Бот играет за меня</span><select class="ld-input" data-trainer-setup="botRuleId">' + ruleOpts + "</select></label>" +
      "</div>" +
      '<div class="hint">' + esc(availText) + "</div>" +
      (state.setupError ? '<div class="ld-inline-error" role="alert">' + esc(state.setupError) + "</div>" : "") +
      '<div class="ld-form-actions"><button class="btn btn-primary" type="button" data-action="trainer-start"' + (state.setupBusy ? " disabled" : "") + ">" +
      esc(state.setupBusy ? "Создаю сессию…" : "Начать") + "</button>" +
      '<span class="hint">Будущее скрыто: свечи приходят только по шагу. Тренировка на истории — не доказательство края.</span></div>' +
      "</div>";
    return U().panel("Новая сессия", body, { cls: "panel-trainer-setup" });
  }

  function renderControls(state) {
    var s = state.session;
    if (!s) return "";
    var finished = s.status === "finished" || state.finished;
    var revealed = s.revealed || (s.stats && s.stats.peeked);
    var locked = finished || revealed;
    var total = s.data && isNum(s.data.bars_total) ? s.data.bars_total : "—";
    var cursor = isNum(state.cursor) ? state.cursor : "—";
    var canStep = !!state.can_step && !locked && !state.stepping;
    var rev = canReveal(state);
    var speeds = SPEEDS.map(function (sp) {
      var on = Number(state.speed) === sp;
      return '<button class="ld-chip' + (on ? " on" : "") + '" type="button" data-action="trainer-speed" data-speed="' + sp + '" aria-pressed="' + (on ? "true" : "false") + '">' + sp + "×</button>";
    }).join("");
    return '<div class="ld-trainer-controls">' +
      '<div class="ld-controls-row">' +
      '<button class="btn btn-primary" type="button" data-action="trainer-step"' + (canStep ? "" : " disabled") + ">Следующий бар</button>" +
      '<button class="btn" type="button" data-action="trainer-play"' + (canStep ? "" : " disabled") + ">" + esc(state.playing ? "Пауза" : "Плей") + "</button>" +
      '<div class="ld-chips" role="group" aria-label="Скорость">' + speeds + "</div>" +
      '<span class="ld-count num">бар ' + esc(cursor) + " из " + esc(total) + "</span>" +
      "</div>" +
      '<div class="ld-controls-row">' +
      '<button class="btn" type="button" data-action="trainer-finish"' + (locked || state.finishing ? " disabled" : "") + ">Завершить</button>" +
      '<button class="btn btn-danger" type="button" data-action="trainer-reveal"' + (rev.ok ? "" : " disabled") + ' title="' + esc(rev.ok ? "Раскрыть будущее (сессия станет «с подсмотром»)" : rev.reason) + '">Показать будущее</button>' +
      '<span class="hint">Space — шаг · P — пауза/плей · C — закрыть · B — БУ · интервал ' + esc(fmtNum(playIntervalMs(s.tf, state.speed) / 1000, 0)) + " с/бар на " + esc(state.speed) + "×</span>" +
      "</div>" +
      (state.revealModal ? renderModal(state) : "") +
      "</div>";
  }

  function renderModal(state) {
    return '<div class="ld-modal-backdrop"><div class="ld-modal" role="dialog" aria-modal="true" aria-labelledby="revealTitle">' +
      '<h3 id="revealTitle">Раскрыть будущее?</h3>' +
      '<p class="ld-text">Будущее будет показано, сессия пометится «с подсмотром» и не войдёт в чистую статистику. Торговля в сессии станет недоступна.</p>' +
      '<div class="ld-form-actions"><button class="btn btn-danger" type="button" data-action="trainer-reveal-confirm">Раскрыть будущее</button>' +
      '<button class="btn" type="button" data-action="trainer-reveal-cancel">Отмена</button></div>' +
      "</div></div>";
  }

  function renderChartPanel(state) {
    var s = state.session;
    var bars = Array.isArray(state.bars) ? state.bars : [];
    var precision = s && isNum(s.precision) ? Number(s.precision) : LD.defaultPrecision(s && s.symbol);
    var aria = "График тренажёра " + LD.pairLabel(s && s.symbol) + (s && s.tf ? ", " + s.tf : "");
    if (bars.length) {
      var last = bars[bars.length - 1];
      aria += ", видимый бар " + LD.fmtDateTimeMSK(last.time) + " MSK: close " + fmtPrice(last.close, precision);
    }
    var body;
    if (state.chartError) {
      body = '<div class="ld-chart-error" role="alert"><div class="ld-error-title">График не загрузился: ' + esc(state.chartError) + "</div>" +
        '<div class="ld-empty-actions"><button class="btn btn-primary" type="button" data-action="trainer-retry-chart">' + esc(LD.t("btn.retry")) + "</button></div></div>";
    } else if (!bars.length) {
      body = U().empty({ title: "Нет видимых баров.", hint: "Сессия ещё не отдала свечи — сделайте шаг или перезагрузите." });
    } else {
      body = '<div class="ld-chart ld-trainer-chart" id="trainerChart" role="img" aria-label="' + esc(aria) + '"></div>' +
        '<div class="ld-chart-legend" aria-label="Легенда графика">' +
        '<span class="lg"><i class="sw tone-good"></i>рост</span><span class="lg"><i class="sw tone-short"></i>падение</span>' +
        '<span class="lg"><i class="sw tone-mut"></i>объём</span><span class="lg"><i class="ln tone-dom"></i>вход</span>' +
        '<span class="lg"><i class="ln tone-short"></i>стоп</span><span class="lg"><i class="ln dashed tone-good"></i>цель</span>' +
        '<span class="lg"><i class="ln dashed tone-mut"></i>уровни</span></div>';
    }
    var table = barsTableHtml(state);
    return U().panel("График", body + '<details class="ld-details ld-chart-data" id="trainerBarsData"><summary>Данные таблицей</summary>' + table + "</details>", { cls: "panel-chart" });
  }

  function barsTableHtml(state) {
    var bars = Array.isArray(state.bars) ? state.bars : [];
    if (!bars.length) return '<div class="hint">Нет видимых баров.</div>';
    var precision = state.session && isNum(state.session.precision) ? Number(state.session.precision) : LD.defaultPrecision(state.session && state.session.symbol);
    var last = bars.slice(-20).reverse();
    return '<div class="ld-table-wrap"><table class="ld-table ld-table-bars"><thead><tr><th>Время</th><th>Open</th><th>High</th><th>Low</th><th>Close</th><th>Объём</th></tr></thead><tbody>' +
      last.map(function (b) {
        return '<tr data-time="' + esc(b.time) + '"><td class="num-cell">' + esc(LD.fmtDateTimeMSK(b.time) + " MSK") + "</td>" +
          '<td class="num-cell">' + esc(fmtPrice(b.open, precision)) + "</td>" +
          '<td class="num-cell">' + esc(fmtPrice(b.high, precision)) + "</td>" +
          '<td class="num-cell">' + esc(fmtPrice(b.low, precision)) + "</td>" +
          '<td class="num-cell">' + esc(fmtPrice(b.close, precision)) + "</td>" +
          '<td class="num-cell">' + (isNum(b.volume) ? esc(fmtNum(b.volume, 0)) : "—") + "</td></tr>";
      }).join("") + "</tbody></table></div>";
  }

  function renderTradePanel(state) {
    var s = state.session;
    if (!s) return "";
    var finished = s.status === "finished" || state.finished;
    var revealed = s.revealed || (s.stats && s.stats.peeked);
    if (revealed) {
      return U().panel("Сделка", '<div class="hint">Сессия с подсмотром — торговля недоступна. Начните новую сессию.</div>', { cls: "panel-trade" });
    }
    if (finished) {
      return U().panel("Сделка", '<div class="hint">Сессия завершена. Начните новую, чтобы продолжить тренировку.</div>', { cls: "panel-trade" });
    }
    var active = userActiveTrades(s.trades);
    if (active.length) {
      var close = lastClose(state);
      var cards = active.map(function (t) {
        var pr = isNum(s.precision) ? Number(s.precision) : LD.defaultPrecision(s.symbol);
        var entry = isNum(t.entry_fill) ? t.entry_fill : t.entry;
        var cur = t.status === "open" ? currentR(t, close) : null;
        var canBe = t.status === "open" && isNum(t.mfe_r) && Number(t.mfe_r) >= 1.0 && !t.be_moved;
        var expiresIn = t.status === "pending" && isNum(t.expires_at_bar) && isNum(state.cursor) ? Number(t.expires_at_bar) - Number(state.cursor) : null;
        return '<article class="ld-trade-card' + (state.selectedTradeId === t.id ? " is-selected" : "") + '" data-trade-id="' + esc(t.id) + '">' +
          '<div class="ld-trade-head">' + tradeDir(t) + ' <span class="dim">' + esc(t.type || "market") + "</span> " + tradeStatusBadge(t) + "</div>" +
          '<div class="ld-kv-grid">' +
          U().kv("Вход", esc(fmtPrice(entry, pr)) + (t.status === "pending" ? ' <span class="unit">заявка</span>' : "")) +
          U().kv("Стоп", esc(fmtPrice(t.stop, pr))) +
          U().kv("Цель", esc(fmtPrice(t.target, pr))) +
          U().kv("Размер", esc(fmtNum(t.size_r, 2) + "R") + (isNum(t.risk_money) ? ' <span class="unit">' + esc(fmtNum(t.risk_money, 2)) + " " + esc((s.settings && s.settings.currency) || "USD") + "</span>" : "")) +
          U().kv("R:R", isNum(t.rr) ? esc(fmtNum(t.rr, 2)) : "—") +
          (t.status === "open" ? U().kv("Текущий R", cur !== null ? LD.rHtml(cur) : "—") : U().kv("Истекает", expiresIn !== null ? esc("через " + expiresIn + " бар.") : "—")) +
          U().kv("MFE / MAE", esc(LD.fmtR(t.mfe_r) + " / " + LD.fmtR(t.mae_r))) +
          "</div>" +
          '<div class="ld-trade-actions">' +
          (t.status === "open"
            ? '<button class="btn" type="button" data-action="trainer-be" data-id="' + esc(t.id) + '"' + (canBe ? "" : " disabled") + ' title="' + esc(canBe ? "Перенести стоп в безубыток" : "БУ доступен после +1R") + '">В БУ</button>' +
              '<button class="btn btn-primary" type="button" data-action="trainer-close" data-id="' + esc(t.id) + '">Закрыть</button>'
            : '<button class="btn btn-danger" type="button" data-action="trainer-cancel" data-id="' + esc(t.id) + '">Отменить заявку</button>') +
          "</div></article>";
      }).join("");
      return U().panel("Сделка", cards + (state.actionError ? '<div class="ld-inline-error" role="alert">' + esc(state.actionError) + "</div>" : ""), { cls: "panel-trade" });
    }

    var order = state.order || defaultOrder(s, state.setup);
    var calc = orderCalc(order, s, state.options);
    var pr = isNum(s.precision) ? Number(s.precision) : LD.defaultPrecision(s.symbol);
    var closePx = lastClose(state);
    var sideBtns = [["long", "LONG ▲", "good"], ["short", "SHORT ▼", "short"]].map(function (p) {
      var on = order.side === p[0];
      return '<button class="ld-chip' + (on ? " on" : "") + '" type="button" data-action="trainer-order-side" data-side="' + p[0] + '" aria-pressed="' + (on ? "true" : "false") + '">' + p[1] + "</button>";
    }).join("");
    var typeOpts = [["market", "market — по open следующего бара"], ["limit", "limit"], ["stop", "stop"]].map(function (p) {
      return '<option value="' + p[0] + '"' + (order.type === p[0] ? " selected" : "") + ">" + p[1] + "</option>";
    }).join("");
    var sizeChips = [0.5, 1, 2].map(function (v) {
      var on = Number(order.size_r) === v;
      return '<button class="ld-chip' + (on ? " on" : "") + '" type="button" data-action="trainer-size" data-size="' + v + '" aria-pressed="' + (on ? "true" : "false") + '">' + v + "R</button>";
    }).join("");
    var err = calc.errors || {};
    function fieldErr(k) { return err[k] ? '<span class="ld-field-error">' + esc(err[k]) + "</span>" : ""; }
    var calcLine = "риск " + fmtNum(calc.riskUsd, 2) + " " + ((s.settings && s.settings.currency) || "USD");
    if (calc.lots !== null && isFinite(calc.lots)) calcLine += " · " + fmtNum(calc.lots, 4) + " лота (справочно)";
    if (calc.rr !== null && isFinite(calc.rr)) calcLine += " · R:R " + fmtNum(calc.rr, 2);
    var body = '<div class="ld-trainer-order">' +
      '<div class="ld-order-row"><span class="ld-sec-label">Направление</span><div class="ld-chips">' + sideBtns + "</div></div>" +
      '<div class="ld-form-grid">' +
      '<label class="ld-field"><span class="ld-field-label">Тип заявки</span><select class="ld-input" data-trainer-order="type">' + typeOpts + "</select></label>" +
      '<label class="ld-field' + (order.type === "market" ? " is-disabled" : err.entry ? " has-error" : "") + '"><span class="ld-field-label">Вход' + (order.type === "market" ? " (по open след. бара)" : "") + "</span>" +
      '<input class="ld-input num" type="number" inputmode="decimal" step="any" data-trainer-order="entry" value="' + esc(order.entry) + '"' +
      (order.type === "market" ? ' disabled placeholder="' + (closePx !== null ? esc(fmtPrice(closePx, pr)) : "open след. бара") + '"' : "") + " />" + fieldErr("entry") + "</label>" +
      '<label class="ld-field' + (err.stop ? " has-error" : "") + '"><span class="ld-field-label">Стоп</span><input class="ld-input num" type="number" inputmode="decimal" step="any" data-trainer-order="stop" value="' + esc(order.stop) + '" />' + fieldErr("stop") + "</label>" +
      '<label class="ld-field' + (err.target ? " has-error" : "") + '"><span class="ld-field-label">Цель</span><input class="ld-input num" type="number" inputmode="decimal" step="any" data-trainer-order="target" value="' + esc(order.target) + '" />' + fieldErr("target") + "</label>" +
      "</div>" +
      '<div class="ld-order-row"><span class="ld-sec-label">Размер</span><div class="ld-chips">' + sizeChips +
      '<input class="ld-input num ld-input-sm" type="number" min="0.25" max="10" step="0.25" aria-label="Размер в R" data-trainer-order="size_r" value="' + esc(order.size_r) + '" /></div>' + fieldErr("size_r") + "</div>" +
      '<div class="ld-form-grid">' +
      '<label class="ld-field"><span class="ld-field-label">Риск, %</span><input class="ld-input num" type="number" min="0.1" step="0.1" data-trainer-order="riskPct" value="' + esc(order.riskPct) + '" /></label>' +
      '<label class="ld-field"><span class="ld-field-label">Срок заявки, баров</span><input class="ld-input num" type="number" min="1" max="100" step="1" data-trainer-order="expires_bars" value="' + esc(order.expires_bars) + '" /></label>' +
      "</div>" +
      '<div class="ld-order-calc num">' + esc(calcLine) + "</div>" +
      '<div class="hint">Заявка создаётся сейчас и исполняется на следующем шаге; стоп-первый внутри бара, без проскальзывания.</div>' +
      '<div class="ld-form-actions"><button class="btn btn-primary" type="button" data-action="trainer-order-submit"' + (state.orderBusy ? " disabled" : "") + ">" +
      esc(state.orderBusy ? "Отправляю…" : "Открыть сделку") + "</button></div>" +
      "</div>";
    return U().panel("Сделка", body, { cls: "panel-trade" });
  }

  function lastClose(state) {
    var bars = Array.isArray(state.bars) ? state.bars : [];
    if (!bars.length) return null;
    var c = Number(bars[bars.length - 1].close);
    return isFinite(c) ? c : null;
  }

  function renderStatsPanel(state) {
    var s = state.session;
    if (!s) return "";
    var stats = s.stats || {};
    var user = stats.user || {};
    var bot = stats.bot || {};
    var closed = isNum(user.closed) ? Number(user.closed) : 0;
    var preliminary = stats.preliminary === true || closed < 30;
    var botRule = s.bot || {};
    var rules = (state.options && state.options.rules) || [];
    var ruleMeta = null;
    for (var i = 0; i < rules.length; i++) if (rules[i] && rules[i].id === botRule.rule_id) ruleMeta = rules[i];
    var tiles = '<div class="ld-kpi-strip-auto ld-trainer-kpi">' +
      U().kpiTile({ label: "Сделок", value: isNum(user.trades) ? fmtNum(user.trades, 0) : "—", hint: "закрыто: " + (isNum(user.closed) ? fmtNum(user.closed, 0) : "—") + " · открыто: " + (isNum(user.open) ? fmtNum(user.open, 0) : "—") }) +
      U().kpiTile({ label: "Win rate", value: isNum(user.win_rate) ? LD.fmtRate(user.win_rate) : "—", hint: isNum(user.wins) ? "побед: " + fmtNum(user.wins, 0) : "нет данных" }) +
      U().kpiTile({ label: "Avg R", html: isNum(user.avg_r) ? LD.rHtml(user.avg_r) : "—", hint: "на закрытую сделку" }) +
      U().kpiTile({ label: "Сумма R", html: isNum(user.sum_r) ? LD.rHtml(user.sum_r) : "—", hint: "итог сессии" }) +
      U().kpiTile({ label: "Max DD", html: isNum(user.max_dd_r) ? LD.rHtml(user.max_dd_r) : "—", hint: "по кривой R" }) +
      U().kpiTile({ label: "Серия промахов", value: isNum(user.max_losing_streak) ? fmtNum(user.max_losing_streak, 0) : "—", hint: "макс. подряд" }) +
      "</div>";
    var head = '<div class="ld-badges">' + (preliminary ? LD.statusBadge("preliminary", { label: "предварительно (n=" + closed + ")" }) : "") +
      (stats.peeked || s.revealed ? " " + LD.statusBadge("stale", { label: "с подсмотром" }) : "") + "</div>";
    var vs = '<div class="ld-table-wrap"><table class="ld-table ld-table-vsbot"><thead><tr><th>Я vs система</th><th>Сделки</th><th>Hit rate</th><th>Avg R</th><th>Сумма R</th><th>Max DD</th></tr></thead><tbody>' +
      '<tr><td>Я</td><td class="num-cell">' + (isNum(user.trades) ? fmtNum(user.trades, 0) : "—") + '</td><td class="num-cell">' + (isNum(user.win_rate) ? LD.fmtRate(user.win_rate) : "—") + '</td><td class="num-cell">' + (isNum(user.avg_r) ? LD.rHtml(user.avg_r) : "—") + '</td><td class="num-cell">' + (isNum(user.sum_r) ? LD.rHtml(user.sum_r) : "—") + '</td><td class="num-cell">' + (isNum(user.max_dd_r) ? LD.rHtml(user.max_dd_r) : "—") + "</td></tr>" +
      '<tr><td>Бот</td><td class="num-cell">' + (isNum(bot.trades) ? fmtNum(bot.trades, 0) : "—") + '</td><td class="num-cell">' + (isNum(bot.win_rate) ? LD.fmtRate(bot.win_rate) : "—") + '</td><td class="num-cell">' + (isNum(bot.avg_r) ? LD.rHtml(bot.avg_r) : "—") + '</td><td class="num-cell">' + (isNum(bot.sum_r) ? LD.rHtml(bot.sum_r) : "—") + '</td><td class="num-cell">' + (isNum(bot.max_dd_r) ? LD.rHtml(bot.max_dd_r) : "—") + "</td></tr>" +
      "</tbody></table></div>";
    var ruleLine = "";
    if (botRule.rule_id) {
      var st = botRule.status || (ruleMeta && ruleMeta.status) || "probation";
      var rn = ruleMeta && ruleMeta.stats && isNum(ruleMeta.stats.n) ? Number(ruleMeta.stats.n) : null;
      ruleLine = '<div class="hint">Правило: ' + esc((ruleMeta && ruleMeta.name) || botRule.rule_id) + " · " + esc(LD.verdictLabel(st, { rule: true })) +
        (rn !== null && rn < 30 ? " · Правило предварительное: n=" + rn + " < 30" : "") + ".</div>" +
        '<div class="hint">Бот играет по правилу ' + esc((ruleMeta && ruleMeta.name) || botRule.rule_id) + " на тех же скрытых барах.</div>";
    } else {
      ruleLine = '<div class="hint">Бот выключен — вы торгуете сами.</div>';
    }
    var body = head + tiles + vs + ruleLine +
      '<div class="hint">Тренировка на истории — не доказательство края.</div>';
    return U().panel("Статистика сессии", body, { cls: "panel-trainer-stats" });
  }

  function renderJournalPanel(state) {
    var s = state.session;
    if (!s) return "";
    var trades = (Array.isArray(s.trades) ? s.trades : []).slice();
    var closed = trades.filter(function (t) { return t && t.status === "closed"; });
    closed.sort(function (a, b) {
      var ta = Date.parse((a.exit && a.exit.at_utc) || a.closed_at_utc || a.created_at_utc || 0) || 0;
      var tb = Date.parse((b.exit && b.exit.at_utc) || b.closed_at_utc || b.created_at_utc || 0) || 0;
      return tb - ta;
    });
    if (!closed.length) {
      return U().panel("Журнал сделок", U().empty({ title: "Нет сделок. Откройте первую сделку, когда будете готовы.", hint: "Закрытые сделки появятся здесь и в журнале тренировок." }), { cls: "panel-trainer-journal" });
    }
    var pr = isNum(s.precision) ? Number(s.precision) : LD.defaultPrecision(s.symbol);
    var rows = closed.map(function (t) {
      var ex = t.exit || {};
      var sel = state.selectedTradeId === t.id;
      return '<tr class="ld-row-clickable' + (sel ? " is-selected" : "") + '" data-action="trainer-select-trade" data-id="' + esc(t.id) + '">' +
        '<td class="num-cell">' + esc(LD.fmtTimeMSK(ex.at_utc || t.closed_at_utc)) + "</td>" +
        "<td>" + (t.source === "bot" ? "бот" : "я") + "</td>" +
        "<td>" + tradeDir(t) + "</td>" +
        '<td class="num-cell">' + esc(fmtPrice(isNum(t.entry_fill) ? t.entry_fill : t.entry, pr)) + "</td>" +
        '<td class="num-cell">' + (isNum(ex.price) ? esc(fmtPrice(ex.price, pr)) : "—") + "</td>" +
        "<td>" + esc(REASON_RU[ex.reason || t.close_reason] || ex.reason || t.close_reason || "—") + "</td>" +
        '<td class="num-cell">' + (isNum(t.r) ? LD.rHtml(t.r) : "—") + "</td>" +
        '<td class="num-cell">' + esc(LD.fmtR(t.mfe_r) + " / " + LD.fmtR(t.mae_r)) + "</td>" +
        "<td>" + (t.peeked ? LD.statusBadge("stale", { label: "с подсмотром" }) : "") + "</td></tr>";
    }).join("");
    var body = '<div class="ld-table-wrap"><table class="ld-table ld-table-session-trades"><thead><tr>' +
      "<th>Время</th><th>Кто</th><th>Сторона</th><th>Вход</th><th>Выход</th><th>Причина</th><th>R</th><th>MFE/MAE</th><th></th>" +
      "</tr></thead><tbody>" + rows + "</tbody></table></div>" +
      '<div class="rail-link"><button class="btn" type="button" data-action="trainer-export-csv">Экспорт CSV</button></div>';
    return U().panel("Журнал сделок", body, { cls: "panel-trainer-journal" });
  }

  function renderVerdict(state) {
    var s = state.session;
    if (!s) return "";
    if (s.status !== "finished" && !state.finished) return "";
    var stats = s.stats || {};
    var user = stats.user || {};
    var peeked = s.revealed || stats.peeked || s.peeked;
    var text = state.finishedSummary;
    if (!text) {
      var closed = isNum(user.closed) ? Number(user.closed) : 0;
      text = "Сессия завершена: " + closed + " " + "сделок" + " · " + (isNum(user.win_rate) ? LD.fmtRate(user.win_rate) : "—") +
        " · " + (isNum(user.sum_r) ? LD.fmtR(user.sum_r) : "—") + " · max DD " + (isNum(user.max_dd_r) ? LD.fmtR(user.max_dd_r) : "—");
    }
    if (peeked) {
      text = "Сессия с подсмотром — в чистую статистику не входит. " + text;
    }
    return '<div class="ld-verdict" data-tone="' + (peeked ? "acc" : "dom") + '">' +
      '<div class="ld-verdict-line tone-' + (peeked ? "acc" : "dom") + '">' + esc(text) + "</div>" +
      '<div class="ld-verdict-badges">' +
      '<button class="btn btn-primary" type="button" data-action="trainer-new">Новая сессия</button>' +
      '<a class="btn" href="#/trainer" data-action="trainer-focus-journal">Открыть журнал тренировок</a>' +
      "</div></div>";
  }

  function renderAggregate(state) {
    var agg = state.aggregate || {};
    var stats = agg.stats || null;
    var journal = agg.journal || null;
    var period = state.statsPeriod || "30d";
    var periods = [["7d", "7 дней"], ["30d", "30 дней"], ["all", "Всё"]].map(function (p) {
      var on = period === p[0];
      return '<button class="ld-chip' + (on ? " on" : "") + '" type="button" data-action="trainer-period" data-period="' + p[0] + '" aria-pressed="' + (on ? "true" : "false") + '">' + p[1] + "</button>";
    }).join("");
    var body = '<div class="ld-filters"><div class="ld-chips" role="group" aria-label="Период статистики">' + periods + "</div>" +
      '<div class="ld-filter-right"><span class="ld-count">Тренировка на истории — не доказательство края</span></div></div>';
    if (state.aggError && !stats && !journal) {
      return U().panel("Журнал тренировок и статистика", body + U().banner({ kind: "error", text: "Не удалось получить статистику тренажёра: " + (state.aggError.message || "ошибка сети"), action: "retry" }), { cls: "panel-trainer-agg" });
    }
    if (stats) {
      var u = stats.user || {}, b = stats.bot || {};
      var sessions = stats.sessions || {};
      var rows = [["Я", u], ["Бот", b]].map(function (p) {
        var x = p[1];
        return "<tr><td>" + p[0] + (x.preliminary ? " " + LD.statusBadge("preliminary", { label: "предварительно" }) : "") + "</td>" +
          '<td class="num-cell">' + (isNum(x.trades) ? fmtNum(x.trades, 0) : "—") + "</td>" +
          '<td class="num-cell">' + (isNum(x.win_rate) ? LD.fmtRate(x.win_rate) : "—") + "</td>" +
          '<td class="num-cell">' + (isNum(x.avg_r) ? LD.rHtml(x.avg_r) : "—") + "</td>" +
          '<td class="num-cell">' + (isNum(x.sum_r) ? LD.rHtml(x.sum_r) : "—") + "</td>" +
          '<td class="num-cell">' + (isNum(x.max_dd_r) ? LD.rHtml(x.max_dd_r) : "—") + "</td>" +
          '<td class="num-cell">' + (isNum(x.max_losing_streak) ? fmtNum(x.max_losing_streak, 0) : "—") + "</td></tr>";
      }).join("");
      body += '<div class="ld-fwd-block"><div class="ld-sec-label">Я vs система · сессии: ' + (isNum(sessions.total) ? fmtNum(sessions.total, 0) : "—") +
        " (чистых " + (isNum(sessions.clean) ? fmtNum(sessions.clean, 0) : "—") + ", с подсмотром " + (isNum(sessions.peeked) ? fmtNum(sessions.peeked, 0) : "—") + ")</div>" +
        '<div class="ld-table-wrap"><table class="ld-table ld-table-agg-vs"><thead><tr><th>Кто</th><th>Сделки</th><th>Hit rate</th><th>Avg R</th><th>Сумма R</th><th>Max DD</th><th>Серия</th></tr></thead><tbody>' + rows + "</tbody></table></div></div>";
      var byRule = Array.isArray(stats.by_rule) ? stats.by_rule.filter(Boolean) : [];
      if (byRule.length) {
        body += '<div class="ld-fwd-block"><div class="ld-sec-label">По правилам</div><div class="ld-table-wrap"><table class="ld-table"><thead><tr><th>Правило</th><th>n</th><th>Win rate</th><th>Avg R</th><th>Статус</th></tr></thead><tbody>' +
          byRule.map(function (r) {
            return "<tr><td>" + esc(r.rule_id || "—") + '</td><td class="num-cell">' + (isNum(r.n) ? fmtNum(r.n, 0) : "—") + '</td><td class="num-cell">' + (isNum(r.win_rate) ? LD.fmtRate(r.win_rate) : "—") + '</td><td class="num-cell">' + (isNum(r.avg_r) ? LD.rHtml(r.avg_r) : "—") + "</td><td>" + (r.status ? LD.verdictBadge(r.status, { rule: true }) : "—") + "</td></tr>";
          }).join("") + "</tbody></table></div></div>";
      }
      if (Array.isArray(stats.caveats) && stats.caveats.length) {
        body += '<ul class="ld-notes">' + stats.caveats.map(function (c) { return "<li>" + esc(c) + "</li>"; }).join("") + "</ul>";
      }
    }
    var items = journal && Array.isArray(journal.items) ? journal.items.filter(Boolean) : [];
    if (items.length) {
      body += '<div class="ld-fwd-block"><div class="ld-sec-label">Закрытые сделки (' + (isNum(journal.total) ? journal.total : items.length) + ")</div>" +
        '<div class="ld-table-wrap"><table class="ld-table ld-table-agg-journal"><thead><tr>' +
        "<th>Время (MSK)</th><th>Кто</th><th>Инструмент</th><th>ТФ</th><th>Сторона</th><th>Вход</th><th>Выход</th><th>Причина</th><th>R</th><th>MFE/MAE</th><th></th>" +
        "</tr></thead><tbody>" +
        items.map(function (t) {
          var pr = LD.defaultPrecision(t.symbol);
          return '<tr data-trade-id="' + esc(t.trade_id || t.id || "") + '"><td class="num-cell">' + esc(LD.fmtDateTimeMSK(t.closed_at_utc)) + "</td>" +
            "<td>" + (t.source === "bot" ? "бот" : "я") + "</td>" +
            "<td>" + esc(LD.pairLabel(t.symbol)) + "</td><td>" + esc(t.tf || "—") + "</td>" +
            "<td>" + tradeDir(t) + "</td>" +
            '<td class="num-cell">' + esc(fmtPrice(t.entry, pr)) + "</td>" +
            '<td class="num-cell">' + esc(fmtPrice(t.exit, pr)) + "</td>" +
            "<td>" + esc(REASON_RU[t.reason] || t.reason || "—") + "</td>" +
            '<td class="num-cell">' + (isNum(t.r) ? LD.rHtml(t.r) : "—") + "</td>" +
            '<td class="num-cell">' + esc(LD.fmtR(t.mfe_r) + " / " + LD.fmtR(t.mae_r)) + "</td>" +
            "<td>" + (t.peeked ? LD.statusBadge("stale", { label: "с подсмотром" }) : "") + "</td></tr>";
        }).join("") + "</tbody></table></div>" +
        '<div class="rail-link"><button class="btn" type="button" data-action="trainer-export-journal">Экспорт CSV</button></div></div>';
    } else if (stats) {
      body += '<div class="ld-fwd-block"><div class="ld-sec-label">Закрытые сделки</div><div class="hint">Журнал тренировок пуст. Закройте первую сделку в сессии — она появится здесь.</div></div>';
    }
    return U().panel("Журнал тренировок и статистика", body, { cls: "panel-trainer-agg" });
  }

  function renderSessionsPanel(state) {
    var sessions = state.sessions || null;
    if (state.errorSessions && !sessions) {
      return U().panel("Сессии", U().banner({ kind: "error", text: "Не удалось получить список сессий: " + (state.errorSessions.message || "ошибка сети"), action: "retry" }), {});
    }
    var items = sessions && Array.isArray(sessions.items) ? sessions.items.filter(Boolean) : [];
    if (!items.length) {
      return U().panel("Сессии", U().empty({ title: "Сессий ещё нет.", hint: "Настройте первую сессию выше и нажмите «Начать»." }), {});
    }
    var rows = items.map(function (it) {
      var st = it.stats || {};
      var u = st.user || {};
      var active = it.id === sessions.active_session_id;
      var revealed = it.revealed || st.peeked;
      var badge = revealed ? LD.statusBadge("stale", { label: "с подсмотром" })
        : it.status === "active" ? LD.statusBadge("triggered", { label: "активна" })
          : LD.statusBadge("closed_timeout", { label: "завершена" });
      return '<tr' + (active ? ' class="is-selected"' : "") + ' data-session-id="' + esc(it.id) + '">' +
        "<td>" + esc(LD.pairLabel(it.symbol)) + " · " + esc(it.tf || "—") + "</td>" +
        '<td class="num-cell">' + (isNum(it.cursor) ? fmtNum(it.cursor, 0) : "—") + "/" + (isNum(it.bars_total) ? fmtNum(it.bars_total, 0) : "—") + "</td>" +
        "<td>" + badge + (it.preliminary ? " " + LD.statusBadge("preliminary", { label: "предварительно" }) : "") + "</td>" +
        '<td class="num-cell">' + (isNum(u.closed) ? fmtNum(u.closed, 0) : "—") + " · " + (isNum(u.win_rate) ? LD.fmtRate(u.win_rate) : "—") + " · " + (isNum(u.sum_r) ? LD.fmtR(u.sum_r) : "—") + "</td>" +
        '<td class="dim num">' + esc(LD.fmtDateTimeMSK(it.created_at_utc)) + "</td>" +
        '<td class="ld-actions-cell"><button class="btn" type="button" data-action="trainer-open-session" data-id="' + esc(it.id) + '">Открыть</button> ' +
        '<button class="btn btn-ghost" type="button" data-action="trainer-delete-session" data-id="' + esc(it.id) + '" aria-label="Удалить сессию">Удалить</button></td></tr>';
    }).join("");
    return U().panel("Сессии", '<div class="ld-table-wrap"><table class="ld-table ld-table-sessions"><thead><tr>' +
      "<th>Инструмент · ТФ</th><th>Бар</th><th>Статус</th><th>Итог (сделки · hit · R)</th><th>Создана</th><th></th>" +
      "</tr></thead><tbody>" + rows + "</tbody></table></div>", {});
  }

  function render(state) {
    state = state || {};
    if (state.loading) {
      return '<div class="ld-page-head"><h1 class="ld-h1">Тренажёр</h1></div>' +
        '<div class="ld-loading" aria-busy="true"><div class="ld-loading-note">' + esc(LD.t("state.loading")) + "</div>" +
        '<div class="ld-inst-grid"><div>' + U().skeleton({ kind: "chart" }) + "</div>" +
        '<div class="ld-inst-rail">' + U().skeleton({ kind: "blocks", blocks: 2 }) + "</div></div></div>";
    }
    if (state.error && !state.options) {
      return '<div class="ld-page-head"><h1 class="ld-h1">Тренажёр</h1></div>' +
        U().banner({ kind: "error", text: "Не удалось получить данные тренажёра: " + (state.error.message || "ошибка сети"), action: "retry" }) +
        U().errorBlock({ title: "Не удалось получить данные тренажёра", hint: state.error.message || "Проверьте соединение с desk_app.", action: "retry" });
    }
    var parts = [];
    var s = state.session;
    parts.push('<div class="ld-page-head ld-trainer-head"><h1 class="ld-h1">Тренажёр</h1>' +
      '<span id="trainerChip">' + renderChip(state) + "</span>" +
      '<div class="ld-trainer-head-actions">' +
      (s ? '<button class="btn" type="button" data-action="trainer-new">Новая сессия</button>' : "") +
      '<button class="btn" type="button" data-action="refresh">' + esc(LD.t("btn.refresh")) + "</button></div></div>");
    parts.push('<div id="trainerBanner">' + renderBanner(state) + "</div>");
    if (state.error) {
      parts.push(U().banner({ kind: "error", text: "Не удалось получить данные тренажёра: " + (state.error.message || "ошибка сети"), action: "retry" }));
    }
    parts.push('<div id="trainerSetup">' + (s ? "" : renderSetup(state)) + "</div>");
    if (s) {
      parts.push('<div id="trainerVerdict">' + renderVerdict(state) + "</div>");
      parts.push('<div class="ld-inst-grid ld-trainer-grid">' +
        '<div class="ld-trainer-left">' + '<div id="trainerChartPanelWrap">' + renderChartPanel(state) + "</div>" +
        '<div id="trainerControls">' + renderControls(state) + "</div></div>" +
        '<div class="ld-inst-rail">' +
        '<div id="trainerTradePanel">' + renderTradePanel(state) + "</div>" +
        '<div id="trainerStatsPanel">' + renderStatsPanel(state) + "</div>" +
        '<div id="trainerJournalPanel">' + renderJournalPanel(state) + "</div>" +
        "</div></div>");
    }
    parts.push('<div id="trainerAggregate">' + renderAggregate(state) + "</div>");
    parts.push('<div id="trainerSessions">' + renderSessionsPanel(state) + "</div>");
    return parts.join("");
  }

  LD.views = LD.views || {};
  LD.views.trainer = {
    TF_SECONDS: TF_SECONDS,
    SPEEDS: SPEEDS,
    REASON_RU: REASON_RU,
    defaultSetup: defaultSetup,
    defaultOrder: defaultOrder,
    playIntervalMs: playIntervalMs,
    userActiveTrades: userActiveTrades,
    botActiveTrades: botActiveTrades,
    canReveal: canReveal,
    currentR: currentR,
    orderCalc: orderCalc,
    applyStepPayload: applyStepPayload,
    tradeStatusBadge: tradeStatusBadge,
    chartModel: chartModel,
    sessionTradesCSV: sessionTradesCSV,
    journalCSV: journalCSV,
    renderChip: renderChip,
    renderBanner: renderBanner,
    renderSetup: renderSetup,
    renderControls: renderControls,
    renderChartPanel: renderChartPanel,
    renderBarsTable: barsTableHtml,
    renderTradePanel: renderTradePanel,
    renderStatsPanel: renderStatsPanel,
    renderJournalPanel: renderJournalPanel,
    renderVerdict: renderVerdict,
    renderAggregate: renderAggregate,
    renderSessionsPanel: renderSessionsPanel,
    renderModal: renderModal,
    render: render
  };
})();
