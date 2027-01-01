/* liquidity-desk SPA — screen «Сейчас» (#/now). */
(function () {
  var root = typeof window !== "undefined" ? window : globalThis;
  var LD = (root.LD = root.LD || {});
  var esc = LD.esc, isNum = LD.isNum, U = function () { return LD.ui; };

  var FILTERS = [
    { id: "all", label: "Все" },
    { id: "triggered", label: "Вход" },
    { id: "armed", label: "Готовятся" },
    { id: "active", label: "В работе" },
    { id: "watching", label: "Наблюдение" },
    { id: "no_trade", label: "Не торговать" }
  ];
  var SORTABLE = { symbol: 1, price: 1, change: 1, rr: 1, state: 1 };

  function plural(n, one, few, many) {
    var k = Math.abs(n) % 100, k1 = k % 10;
    if (k > 10 && k < 20) return many;
    if (k1 === 1) return one;
    if (k1 >= 2 && k1 <= 4) return few;
    return many;
  }

  function instState(instr) {
    if (!instr) return "watching";
    if (instr.state === "triggered") return "triggered";
    if (instr.state === "active") return "active";
    if (instr.state === "armed") return "armed";
    if (instr.state === "quiet" || !instr.state) {
      var ls = instr.last_signal;
      if (ls && (ls.status === "triggered" || ls.status === "active" || ls.status === "armed")) return ls.status;
      return "watching";
    }
    return instr.state;
  }
  function isNoTrade(instr) {
    var sig = instr && instr.last_signal;
    return !!(sig && LD.signalVerdict(sig) === "no_trade");
  }
  function matchFilter(instr, filter) {
    if (!filter || filter === "all") return true;
    var st = instState(instr);
    if (filter === "watching") return st === "watching" && !isNoTrade(instr);
    if (filter === "no_trade") return isNoTrade(instr);
    return st === filter;
  }
  function filterInstruments(list, filter, query) {
    var q = String(query || "").trim().toUpperCase();
    return (list || []).filter(function (instr) {
      if (!instr) return false;
      if (!matchFilter(instr, filter)) return false;
      if (!q) return true;
      return String(instr.symbol || "").toUpperCase().indexOf(q) !== -1 ||
        String(instr.name || "").toUpperCase().indexOf(q) !== -1 ||
        LD.pairLabel(instr.symbol).toUpperCase().indexOf(q) !== -1;
    });
  }
  function stateRank(instr) {
    var st = instState(instr);
    if (st === "triggered") return 0;
    if (st === "active") return 1;
    if (st === "armed") return 2;
    if (st === "watching") return 3;
    return 4;
  }
  function sortInstruments(list, sort) {
    var key = sort && sort.key ? sort.key : "default";
    var dir = sort && sort.dir === "desc" ? -1 : 1;
    var arr = (list || []).slice();
    arr.sort(function (a, b) {
      if (key === "default") {
        var d = stateRank(a) - stateRank(b);
        if (d) return d;
        return String(a.symbol || "").localeCompare(String(b.symbol || ""));
      }
      var va, vb;
      if (key === "symbol") { va = String(a.symbol || ""); vb = String(b.symbol || ""); return va.localeCompare(vb) * dir; }
      if (key === "price") { va = isNum(a.price) ? Number(a.price) : -Infinity; vb = isNum(b.price) ? Number(b.price) : -Infinity; }
      else if (key === "change") { va = isNum(a.change_24h_pct) ? Number(a.change_24h_pct) : -Infinity; vb = isNum(b.change_24h_pct) ? Number(b.change_24h_pct) : -Infinity; }
      else if (key === "rr") {
        va = a.last_signal ? LD.signalRR(a.last_signal) : null; vb = b.last_signal ? LD.signalRR(b.last_signal) : null;
        va = isNum(va) ? Number(va) : -Infinity; vb = isNum(vb) ? Number(vb) : -Infinity;
      } else if (key === "state") { va = stateRank(a); vb = stateRank(b); }
      else { return 0; }
      if (va === vb) return String(a.symbol || "").localeCompare(String(b.symbol || ""));
      return (va < vb ? -1 : 1) * dir;
    });
    return arr;
  }

  /* --- «План сделки»: общий блок для Сейчас / Журнала / Инструмента --- */
  var PLAN_KEYS = { deposit: "ld_desk_plan_deposit", risk: "ld_desk_plan_risk" };
  var PLAN_DIARY_ACTIONS = [
    { id: "took", label: "Взял" },
    { id: "skipped", label: "Пропустил" },
    { id: "against", label: "Против системы" }
  ];

  function planNum(v) {
    if (v === null || v === undefined) return null;
    var text = String(v).trim().replace(",", ".");
    if (!text) return null;
    var n = Number(text);
    return isFinite(n) ? n : null;
  }
  function planLsGet(key) {
    try { return root.localStorage ? root.localStorage.getItem(key) : null; } catch (e) { return null; }
  }
  function planLsSet(key, val) {
    try { if (root.localStorage) root.localStorage.setItem(key, String(val)); } catch (e) {}
  }
  function planPrefs(state) {
    var acc = state && state.risk && state.risk.account ? state.risk.account : null;
    var deposit = planNum(planLsGet(PLAN_KEYS.deposit));
    var riskPct = planNum(planLsGet(PLAN_KEYS.risk));
    if (deposit === null || deposit <= 0) {
      deposit = acc && isNum(acc.equity) && Number(acc.equity) > 0 ? Number(acc.equity) : 1000;
    }
    if (riskPct === null || riskPct <= 0) {
      riskPct = acc && isNum(acc.risk_per_trade_pct) && Number(acc.risk_per_trade_pct) > 0
        ? Number(acc.risk_per_trade_pct) : 0.5;
    }
    return { deposit: deposit, riskPct: riskPct };
  }
  function planBlockHtml(sig, state, opts) {
    opts = opts || {};
    if (!sig || !sig.id) return "";
    var prefs = planPrefs(state);
    var sid = esc(sig.id);
    var diary = opts.diary !== false;
    return '<div class="ld-trade-plan" data-plan-signal="' + sid + '"' +
      (diary ? ' data-plan-diary="1"' : "") + ">" +
      '<div class="ld-plan-head"><span class="ld-sec-label">План сделки</span>' +
      '<span class="ld-plan-inputs">' +
      '<label class="ld-plan-field">Депозит, $ <input class="ld-input num ld-plan-input" type="number" inputmode="decimal" min="0" step="100" data-plan-deposit="' +
      sid + '" value="' + esc(String(prefs.deposit)) + '" aria-label="Депозит для плана сделки" /></label>' +
      '<label class="ld-plan-field">Риск, % <input class="ld-input num ld-plan-input" type="number" inputmode="decimal" min="0" step="0.1" data-plan-risk="' +
      sid + '" value="' + esc(String(prefs.riskPct)) + '" aria-label="Риск на сделку, процент" /></label>' +
      "</span></div>" +
      '<div class="ld-plan-body" data-plan-body="' + sid + '"><div class="hint">Расчёт плана…</div></div>' +
      "</div>";
  }
  function planStatusBadge(status) {
    if (!status || status === "unknown") {
      return '<span class="ld-status" data-tone="short"><span class="ld-status-sym" aria-hidden="true">?</span>статус неизвестен</span>';
    }
    return LD.verdictBadge(status, { rule: true });
  }
  function planTile(label, valueHtml, subText, tone) {
    return '<div class="ld-plan-tile' + (tone ? " tone-" + tone : "") + '">' +
      '<div class="ld-plan-tile-label">' + esc(label) + "</div>" +
      '<div class="ld-plan-tile-value num">' + valueHtml + "</div>" +
      (subText ? '<div class="ld-plan-tile-sub">' + esc(subText) + "</div>" : "") +
      "</div>";
  }
  function planSampleHtml(sample) {
    if (!sample || typeof sample !== "object") return "";
    var n = isNum(sample.n) ? Number(sample.n) : 0;
    var oosN = isNum(sample.oos_n) ? Number(sample.oos_n) : 0;
    var fwdN = isNum(sample.forward_n_closed) ? Number(sample.forward_n_closed) : 0;
    var low = n < 30 || oosN < 10 || fwdN < 10;
    var ruleLine = "n=" + LD.fmtNum(n, 0) +
      ", hit=" + (isNum(sample.hit) ? LD.fmtRate(sample.hit) : "—") +
      ", avg R=" + (isNum(sample.avg_r_net) ? LD.fmtR(sample.avg_r_net) : "—") +
      " · OOS n=" + LD.fmtNum(oosN, 0) +
      ", avg R=" + (isNum(sample.oos_avg_r_net) ? LD.fmtR(sample.oos_avg_r_net) : "—") +
      " · forward n=" + LD.fmtNum(fwdN, 0) +
      (isNum(sample.forward_avg_r_net) ? " (" + LD.fmtR(sample.forward_avg_r_net) + ")" : " (закрытых нет)");
    var group = sample.group && typeof sample.group === "object" ? sample.group : null;
    var groupLine = "";
    if (group) {
      var gn = isNum(group.n) ? Number(group.n) : 0;
      var goosN = isNum(group.oos_n) ? Number(group.oos_n) : 0;
      groupLine = '<div class="ld-plan-sample-group dim">Сетап ' + esc(LD.pairLabel(group.symbol)) + " " + esc(group.tf || "") +
        ": n=" + LD.fmtNum(gn, 0) + ", hit=" + (isNum(group.hit) ? LD.fmtRate(group.hit) : "—") +
        ", avg R=" + (isNum(group.avg_r_net) ? LD.fmtR(group.avg_r_net) : "—") +
        " · OOS n=" + LD.fmtNum(goosN, 0) +
        ", avg R=" + (isNum(group.oos_avg_r_net) ? LD.fmtR(group.oos_avg_r_net) : "—") +
        (group.verdict ? " " + LD.verdictBadge(group.verdict) : "") + "</div>";
    }
    return '<div class="ld-plan-sample">' +
      '<div class="ld-plan-sample-line"><span class="ld-sec-label">Выборка правила</span> <span class="num">' + esc(ruleLine) + "</span>" +
      (low ? ' <span class="ld-status" data-tone="acc"><span class="ld-status-sym" aria-hidden="true">~</span>мало данных</span>' : "") +
      "</div>" + groupLine + "</div>";
  }
  function planDiaryHtml(plan) {
    var sid = plan && plan.signal_id ? plan.signal_id : "";
    if (!sid) return "";
    var entry = plan.diary && typeof plan.diary === "object" ? plan.diary : null;
    var active = entry && entry.action ? entry.action : "";
    var btns = PLAN_DIARY_ACTIONS.map(function (a) {
      var on = active === a.id;
      return '<button class="ld-chip ld-plan-diary-chip' + (on ? " on" : "") + '" type="button" data-plan-diary-action="' +
        esc(a.id) + '" data-plan-diary-signal="' + esc(sid) + '" aria-pressed="' + (on ? "true" : "false") + '">' +
        esc(a.label) + "</button>";
    }).join("");
    return '<div class="ld-plan-diary"><span class="ld-sec-label">Дневник</span>' +
      '<span class="ld-plan-diary-actions">' + btns + "</span>" +
      '<span class="ld-plan-diary-state dim" data-plan-diary-state="' + esc(sid) + '"></span>' +
      '<span class="hint">заметка и свой R — в Журнале</span></div>';
  }
  function planBodyHtml(plan, opts) {
    opts = opts || {};
    if (!plan || typeof plan !== "object") return '<div class="hint">План не получен.</div>';
    if (plan.error) {
      return '<div class="hint tone-short">План не рассчитан: ' +
        esc(plan.error.message || String(plan.error)) + "</div>";
    }
    var pr = LD.defaultPrecision(plan.symbol);
    var ps = plan.position_size && typeof plan.position_size === "object" ? plan.position_size : {};
    var lots = isNum(ps.lots) ? Number(ps.lots) : null;
    var warnings = Array.isArray(plan.warnings) ? plan.warnings.filter(Boolean) : [];
    var checks = Array.isArray(plan.checklist) ? plan.checklist.filter(Boolean) : [];
    var html = '<div class="ld-plan-status">' +
      '<span class="ld-plan-rule">Правило: <span class="mono">' + esc(plan.rule_id || "—") + "</span>" +
      (plan.rule_name && plan.rule_name !== plan.rule_id ? " · " + esc(plan.rule_name) : "") + "</span> " +
      planStatusBadge(plan.rule_status) +
      (plan.signal_status ? " " + LD.statusBadge(plan.signal_status) : "") +
      "</div>";
    if (warnings.length) {
      html += '<ul class="ld-plan-warnings">' + warnings.map(function (w) {
        var hard = /не торговать|неизвестен/i.test(String(w));
        return '<li class="' + (hard ? "tone-short" : "tone-acc") + '">' + esc(String(w)) + "</li>";
      }).join("") + "</ul>";
    }
    var sizeVal, sizeSub = "", sizeTone = "";
    if (lots !== null) {
      sizeVal = LD.fmtNum(lots, 2) + " лот";
      var subs = [];
      if (isNum(ps.units)) subs.push(LD.fmtNum(ps.units, 0) + " ед.");
      if (isNum(ps.notional_usd)) subs.push("номинал $" + LD.fmtNum(ps.notional_usd, 2));
      if (isNum(ps.required_margin_usd)) subs.push("маржа $" + LD.fmtNum(ps.required_margin_usd, 2) + " (" + LD.fmtNum(ps.leverage, 0) + "×)");
      sizeSub = subs.join(" · ");
    } else {
      sizeVal = "не рассчитан";
      sizeTone = "short";
      var vetoSubs = [];
      if (ps.reason) vetoSubs.push(String(ps.reason));
      if (isNum(ps.min_lot_required_deposit_usd)) vetoSubs.push("нужен депозит ≥ $" + LD.fmtNum(ps.min_lot_required_deposit_usd, 2));
      sizeSub = vetoSubs.join(" · ");
    }
    var riskSub = (isNum(plan.risk_pct) ? LD.fmtNum(plan.risk_pct, 2) + "%" : "—") +
      " от $" + LD.fmtNum(plan.deposit, 2) +
      (isNum(ps.risk_actual_usd) && lots !== null ? " · при лоте $" + LD.fmtNum(ps.risk_actual_usd, 2) : "");
    var distVal = isNum(plan.risk_distance) ? LD.fmtPrice(plan.risk_distance, pr) : "—";
    var distSub = isNum(plan.risk_pct_of_price) ? LD.fmtNum(plan.risk_pct_of_price, 2) + "% от цены" : "";
    var costVal = isNum(plan.cost_r) ? LD.fmtNum(plan.cost_r, 2) + "R" : "—";
    var costSub = (plan.costs_measured ? "измерены" : "assumption") +
      (plan.cost_r_basis === "outcome" ? " · по исходу"
        : (isNum(plan.cost_r_days) ? " · окно " + LD.fmtNum(plan.cost_r_days, 2) + " дн" : ""));
    var beVal = isNum(plan.breakeven_winrate) ? LD.fmtRate(plan.breakeven_winrate, 1) : "—";
    var beSub = isNum(plan.breakeven_winrate_gross) ? "без издержек " + LD.fmtRate(plan.breakeven_winrate_gross, 1) : "";
    var netVal = isNum(plan.net_r_at_target) ? LD.fmtR(plan.net_r_at_target) : "—";
    var netSub = (isNum(plan.rr) ? "R:R " + LD.fmtNum(plan.rr, 2) : "R:R —") +
      (isNum(plan.target) ? " · цель " + LD.fmtPrice(plan.target, pr) + (plan.target_label ? " " + plan.target_label : "") : "");
    var dl = plan.dollar_lots && typeof plan.dollar_lots === "object" ? plan.dollar_lots : null;
    var convNote = dl ? LD.usdConversionNote(dl) : "";
    var riskLotsTxt = dl ? LD.usdMapText(dl, "risk_usd", false) : "—";
    var profitLotsTxt = dl ? LD.usdMapText(dl, "profit_usd", true) : "—";
    var profitNetTxt = dl ? LD.usdMapText(dl, "profit_net_usd", true) : "—";
    var riskLotsHtml = riskLotsTxt !== "—" ? esc(riskLotsTxt) : "—";
    var profitLotsHtml = profitLotsTxt !== "—" ? LD.usdMapHtml(dl, "profit_usd", true) : '<span class="dim">—</span>';
    var profitLotsSub = "у цели" + (profitNetTxt !== "—" ? " · после издержек " + profitNetTxt : " · до издержек");
    html += '<div class="ld-plan-grid">' +
      planTile("Размер позиции", esc(sizeVal), sizeSub, sizeTone) +
      planTile("Риск в деньгах", "$" + esc(LD.fmtNum(plan.risk_amount, 2)), riskSub) +
      planTile("Риск $ 0.01/0.03", riskLotsHtml, convNote || "лот 0.01 / 0.03") +
      planTile("Профит $ 0.01/0.03", profitLotsHtml, profitLotsSub) +
      planTile("1R (до стопа)", esc(distVal), distSub) +
      planTile("Издержки", esc(costVal), costSub) +
      planTile("Безубыточный winrate", esc(beVal), beSub) +
      planTile("Net R у цели", esc(netVal), netSub) +
      "</div>";
    html += planSampleHtml(plan.sample);
    if (checks.length) {
      html += '<div class="ld-plan-checklist"><div class="ld-sec-label">Чек-лист</div><ul>' +
        checks.map(function (c) {
          var ok = c.ok === true ? "ok" : c.ok === false ? "fail" : "unknown";
          var mark = ok === "ok" ? "✓" : ok === "fail" ? "✕" : "?";
          return '<li class="ld-plan-check is-' + ok + '"><span class="ld-plan-mark" aria-hidden="true">' + mark +
            '</span><span class="ld-plan-check-label">' + esc(String(c.label || c.id || "")) +
            '</span><span class="ld-plan-check-text num">' + esc(String(c.text || "")) + "</span></li>";
        }).join("") + "</ul></div>";
    }
    if (opts.diary !== false) html += planDiaryHtml(plan);
    html += '<div class="hint">Расчёт информационный, не ордер. Минимальный лот 0.01. ' +
      (convNote
        ? "Профит в $ — по контракту инструмента для лота 0.01 и 0.03; " + esc(convNote) + " (не курс брокера)."
        : "Профит в $ — по контракту инструмента для лота 0.01 и 0.03.") + "</div>";
    return html;
  }
  function planEls(scope, sel) {
    return scope && scope.querySelectorAll ? Array.prototype.slice.call(scope.querySelectorAll(sel)) : [];
  }
  function planRefresh(block) {
    if (!block || !LD.api) return;
    var sid = block.getAttribute("data-plan-signal");
    if (!sid) return;
    var depEl = block.querySelector ? block.querySelector("[data-plan-deposit]") : null;
    var riskEl = block.querySelector ? block.querySelector("[data-plan-risk]") : null;
    var prefs = planPrefs(null);
    var deposit = planNum(depEl && depEl.value);
    var riskPct = planNum(riskEl && riskEl.value);
    if (deposit === null || deposit <= 0) deposit = prefs.deposit;
    if (riskPct === null || riskPct <= 0) riskPct = prefs.riskPct;
    var body = block.querySelector ? block.querySelector("[data-plan-body]") : null;
    if (!body) return;
    var seq = Number(block.getAttribute("data-plan-seq") || "0") + 1;
    block.setAttribute("data-plan-seq", String(seq));
    if (!block.getAttribute("data-plan-ready")) body.innerHTML = '<div class="hint">Расчёт плана…</div>';
    var url = "/plan/" + encodeURIComponent(sid) +
      "?deposit=" + encodeURIComponent(String(deposit)) +
      "&risk_pct=" + encodeURIComponent(String(riskPct));
    return LD.api(url).then(function (plan) {
      if (Number(block.getAttribute("data-plan-seq") || "0") !== seq) return;
      block.__ldPlan = plan;
      block.setAttribute("data-plan-ready", "1");
      body.innerHTML = planBodyHtml(plan, { diary: block.getAttribute("data-plan-diary") === "1" });
    }, function (err) {
      if (Number(block.getAttribute("data-plan-seq") || "0") !== seq) return;
      body.innerHTML = '<div class="ld-plan-error" role="alert">План не загрузился: ' +
        esc((err && err.message) || "ошибка сети") +
        ' <button class="btn btn-ghost" type="button" data-plan-retry="' + esc(sid) + '">Повторить</button></div>';
    });
  }
  function planHydrate(view) {
    if (typeof document === "undefined" || !view || !view.querySelectorAll) return;
    planEls(view, "[data-plan-signal]").forEach(function (block) {
      if (!block.getAttribute("data-plan-hydrated")) {
        block.setAttribute("data-plan-hydrated", "1");
        planRefresh(block);
      }
    });
  }
  function planApplyPrefs(scope, prefs) {
    if (typeof document === "undefined") return;
    var s = scope || document;
    planEls(s, "[data-plan-deposit]").forEach(function (el) {
      if (el.value !== String(prefs.deposit)) el.value = String(prefs.deposit);
    });
    planEls(s, "[data-plan-risk]").forEach(function (el) {
      if (el.value !== String(prefs.riskPct)) el.value = String(prefs.riskPct);
    });
    planEls(s, "[data-plan-signal]").forEach(function (block) { planRefresh(block); });
  }
  function bindPlanRuntime() {
    if (typeof document === "undefined" || !document.addEventListener) return;
    if (root.__ldPlanRuntimeBound) return;
    root.__ldPlanRuntimeBound = true;
    document.addEventListener("change", function (ev) {
      var t = ev.target;
      if (!t || !t.matches) return;
      if (!t.matches("[data-plan-deposit], [data-plan-risk]")) return;
      var prefs = planPrefs(null);
      var depEl = document.querySelector ? document.querySelector("[data-plan-deposit]") : null;
      var riskEl = document.querySelector ? document.querySelector("[data-plan-risk]") : null;
      var dep = planNum(depEl ? depEl.value : null);
      var risk = planNum(riskEl ? riskEl.value : null);
      if (dep !== null && dep > 0) { prefs.deposit = dep; planLsSet(PLAN_KEYS.deposit, dep); }
      if (risk !== null && risk > 0) { prefs.riskPct = risk; planLsSet(PLAN_KEYS.risk, risk); }
      planApplyPrefs(document, prefs);
    });
    document.addEventListener("click", function (ev) {
      var t = ev.target;
      var btn = t && t.closest ? t.closest("[data-plan-diary-action]") : null;
      if (btn) {
        ev.preventDefault();
        var sid = btn.getAttribute("data-plan-diary-signal") || btn.getAttribute("data-plan-signal");
        var action = btn.getAttribute("data-plan-diary-action");
        var block = btn.closest ? btn.closest("[data-plan-signal]") : null;
        if (!sid || !action || !block || !LD.api) return;
        var stEl = block.querySelector ? block.querySelector("[data-plan-diary-state]") : null;
        if (stEl) stEl.textContent = "Сохранение…";
        planEls(block, "[data-plan-diary-action]").forEach(function (b) { b.disabled = true; });
        LD.api("/diary/entry", { method: "POST", body: { signal_id: sid, action: action } }).then(function (resp) {
          var plan = block.__ldPlan || {};
          if (resp && resp.entry) plan.diary = resp.entry;
          block.__ldPlan = plan;
          var body = block.querySelector ? block.querySelector("[data-plan-body]") : null;
          if (body) body.innerHTML = planBodyHtml(plan, { diary: true });
          var st = block.querySelector ? block.querySelector("[data-plan-diary-state]") : null;
          if (st) st.textContent = action === "took" ? "Отмечено: взял"
            : action === "skipped" ? "Отмечено: пропустил" : "Отмечено: против системы";
        }, function (err) {
          var st = block.querySelector ? block.querySelector("[data-plan-diary-state]") : null;
          if (st) st.textContent = "Не сохранилось: " + ((err && err.message) || "ошибка сети");
          planEls(block, "[data-plan-diary-action]").forEach(function (b) { b.disabled = false; });
        });
        return;
      }
      var retry = t && t.closest ? t.closest("[data-plan-retry]") : null;
      if (retry) {
        ev.preventDefault();
        var rb = retry.closest ? retry.closest("[data-plan-signal]") : null;
        if (rb) planRefresh(rb);
      }
    });
    var attach = function () {
      var view = document.getElementById ? document.getElementById("view") : null;
      if (view && typeof MutationObserver !== "undefined") {
        var obs = new MutationObserver(function () { planHydrate(view); });
        obs.observe(view, { childList: true, subtree: true });
        planHydrate(view);
      } else if (view) {
        planHydrate(view);
      }
    };
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", attach);
    else attach();
  }
  bindPlanRuntime();

  function openSignals(state) {
    var now = state.now || {};
    var list = Array.isArray(now.active_signals) ? now.active_signals.filter(function (s) {
      return s && (s.status === "triggered" || s.status === "active");
    }) : [];
    if (list.length) return list;
    var out = [];
    (now.instruments || []).forEach(function (instr) {
      var sig = instr && instr.last_signal;
      if (sig && (instr.state === "triggered" || instr.state === "active") && (sig.status === "triggered" || sig.status === "active")) {
        if (!out.some(function (x) { return x.id === sig.id; })) out.push(sig);
      }
    });
    return out;
  }

  function renderKpi(state) {
    var now = state.now || {};
    var summary = now.summary || {};
    var health = state.health || null;
    var fi = LD.freshnessInfo(health, state.staleSec);
    var open = openSignals(state);
    var sent = health && health.sentinel ? health.sentinel : null;

    var sentVal = "—", sentHint = "нет данных", sentTone = "mut";
    if (sent) {
      if (sent.alive === false) {
        sentVal = LD.t("sentinel.dead", "мёртв");
        sentTone = "short";
        sentHint = isNum(sent.age_sec) ? LD.fmtShortAge(sent.age_sec) + " назад" : "нет heartbeat";
      } else {
        sentVal = LD.t("sentinel.alive", "жив");
        sentTone = "good";
        sentHint = (sent.last_beat_utc ? LD.fmtTimeMSK(sent.last_beat_utc) + " MSK" : "—") +
          (isNum(sent.age_sec) ? " · " + LD.fmtAge(sent.age_sec) : "");
      }
    }

    var freshTone = fi.level === "fresh" ? "good" : fi.level === "stale" ? "acc" : fi.level === "late" ? "acc" : "mut";
    var freshValue = fi.level === "stale" ? fi.text : fi.level === "late" ? fi.text : fi.level === "fresh" ? fi.text : "нет данных";
    var freshHint = health && health.server_time_utc ? "снимок " + LD.fmtTimeMSK(health.server_time_utc) + " MSK" : "нет /api/desk/health";

    var activeCount = open.filter(function (s) { return s.status === "active"; }).length;
    var openRisk = summary.open_risk_r;
    var riskVal = activeCount === 0 ? "нет позиций" : (isNum(openRisk) ? LD.fmtNum(openRisk, 2) + "R" : "—");
    var riskHint = activeCount === 0 ? "открытого риска нет" : activeCount + " " + plural(activeCount, "позиция", "позиции", "позиций") + " · риск в R";

    var pnl = summary.today_realized_r;
    var pnlHtml = "—", pnlTone = "mut";
    if (isNum(pnl)) {
      pnlTone = LD.rTone(pnl);
      pnlHtml = '<span class="tone-' + pnlTone + '">' + esc(LD.fmtR(pnl)) + (LD.arrow(pnl) ? " " + LD.arrow(pnl) : "") + "</span>";
    }
    var pnlUsdMap = summary.today_realized_usd && typeof summary.today_realized_usd === "object"
      ? { lots: [0.01, 0.03], today: summary.today_realized_usd } : null;
    var pnlUsdTxt = pnlUsdMap ? LD.usdMapText(pnlUsdMap, "today", true) : "—";
    var pnlHint = "закрыто сегодня: " + (isNum(summary.closed_today) ? summary.closed_today : "—") +
      (pnlUsdTxt !== "—" ? " · $ 0.01/0.03: " + pnlUsdTxt : "");

    var ev = summary.next_event;
    var evVal = "нет событий 24 ч", evHint = "календарь пуст", evTone = "mut";
    if (ev && typeof ev === "object") {
      evVal = (ev.title || "событие") + " " + LD.untilText(ev.time_utc, state.nowMs);
      evHint = (isNum(ev.time_utc) ? "" : LD.fmtDateTimeMSK(ev.time_utc) + " MSK") + (ev.symbol ? " · " + LD.pairLabel(ev.symbol) : "");
      evTone = "acc";
    } else if (ev && typeof ev === "string") {
      evVal = ev;
      evHint = "событие";
    }

    return '<div class="ld-kpi-strip" id="kpiStrip">' +
      U().kpiTile({ label: LD.t("kpi.sentinel"), value: sentVal, hint: sentHint, tone: sentTone, stale: fi.stale }) +
      U().kpiTile({ label: LD.t("kpi.freshness"), value: freshValue, hint: freshHint, tone: freshTone, stale: fi.stale }) +
      U().kpiTile({ label: LD.t("kpi.openRisk"), value: riskVal, hint: riskHint, tone: "mut", stale: fi.stale }) +
      U().kpiTile({ label: LD.t("kpi.dailyPnl"), html: pnlHtml, hint: pnlHint, tone: pnlTone, stale: fi.stale }) +
      U().kpiTile({ label: LD.t("kpi.nextEvent"), value: evVal, hint: evHint, tone: evTone, stale: fi.stale }) +
      forwardTile(state) +
      "</div>";
  }

  function forwardTile(state) {
    var f = state.forward || null;
    var st = LD.forwardStatus(f);
    var sample = (f && f.sample) || {};
    var hint = "нет данных";
    if (st.started) {
      var days = isNum(sample.days) ? sample.days + " дн" : "—";
      var n = isNum(sample.n_signals) ? sample.n_signals + " сигналов" : "—";
      var open = isNum(sample.n_open) ? sample.n_open + " в работе" : "—";
      hint = st.alive ? days + " · " + n + " · " + open : days + " · " + n;
    } else if (f) {
      hint = "форвард ещё не запускался";
    }
    return '<a class="ld-kpi ld-kpi-link" href="#/check" data-action="go-forward" data-tone="' + st.tone + '">' +
      '<div class="ld-kpi-label">Форвард</div>' +
      '<div class="ld-kpi-value num">' + esc(st.label) + "</div>" +
      '<div class="ld-kpi-hint">' + esc(hint) + "</div></a>";
  }

  function renderVerdict(state) {
    var now = state.now || {};
    var stale = LD.isStaleNow(now, state.health, state.staleSec);
    var open = openSignals(state);
    var triggered = open.filter(function (s) { return s.status === "triggered"; });
    var active = open.filter(function (s) { return s.status === "active"; });
    var instruments = now.instruments || [];
    var armedCount = instruments.filter(function (i) { return instState(i) === "armed"; }).length;
    var line = "", tone = "mut", sub = "", badges = "";

    if (triggered.length) {
      var sig = triggered[0];
      var pr = LD.precisionOf(sig.symbol, instruments);
      var v = LD.signalVerdict(sig);
      if (v === "no_trade") {
        line = "Не торговать: сетап без края после издержек";
        tone = "short";
      } else {
        line = "Вход: " + LD.signalTitle(sig, { precision: pr }) + (sig.setup_name ? " · " + sig.setup_name : "");
        tone = "dom";
      }
      var e = LD.entryPrice(sig), s = LD.stopPrice(sig), t = LD.targetsOf(sig)[0], rr = LD.signalRR(sig);
      sub = "вход " + LD.fmtPrice(e, pr) + " · стоп " + LD.fmtPrice(s, pr) +
        (t ? " · цель " + LD.fmtPrice(t.price, pr) : "") + (isNum(rr) ? " · " + LD.fmtNum(rr, 2) + "R" : "");
      badges = LD.sourceBadge(sig) + " " + LD.verdictBadges(sig) + '<span class="ld-stats-inline num">' + esc(LD.statsLine(LD.statsOf(sig))) + "</span>";
      if (triggered.length > 1) sub += " · ещё входов: " + (triggered.length - 1);
    } else if (active.length) {
      line = "В работе: " + active.length + " " + plural(active.length, "сигнал", "сигнала", "сигналов") + " · новых входов нет";
      tone = "good";
      var a = active[0];
      var prA = LD.precisionOf(a.symbol, instruments);
      sub = LD.signalTitle(a, { precision: prA }) + " · " + (a.setup_name || "—") + " · вход " + LD.fmtPrice(LD.entryPrice(a), prA) +
        " · стоп " + LD.fmtPrice(LD.stopPrice(a), prA);
      badges = LD.statusBadge(a.status);
    } else if (armedCount) {
      line = "Входить не в чем. " + armedCount + " " + plural(armedCount, "инструмент готовится", "инструмента готовятся", "инструментов готовятся") + ".";
      tone = "mut";
      sub = "Когда условие сработает на закрытии бара, сигнал появится в «В работе».";
    } else if (instruments.length) {
      line = "Входить не в чем. Нет активных сигналов.";
      tone = "mut";
      sub = "Деск следит за уровнями watchlist.";
    } else {
      line = "Список инструментов пуст.";
      tone = "mut";
      sub = "Добавьте инструменты в Настройках, чтобы деск начал следить за уровнями.";
    }
    if (stale) {
      line = line + " · по устаревшим данным";
      tone = "mut";
    }
    return '<div class="ld-verdict" data-tone="' + tone + '"' + (stale ? ' data-stale="1"' : "") + ">" +
      '<div class="ld-verdict-line tone-' + tone + '">' + esc(line) + "</div>" +
      (sub ? '<div class="ld-verdict-sub num">' + esc(sub) + "</div>" : "") +
      (badges ? '<div class="ld-verdict-badges">' + badges + "</div>" : "") +
      "</div>";
  }

  function renderChips(state, total, shown) {
    var cur = state.filter || "all";
    var chips = FILTERS.map(function (f) {
      var on = cur === f.id;
      return '<button class="ld-chip' + (on ? " on" : "") + '" type="button" data-action="filter" data-filter="' +
        f.id + '" aria-pressed="' + (on ? "true" : "false") + '">' + esc(f.label) + "</button>";
    }).join("");
    var hasFilter = cur !== "all" || !!(state.query && String(state.query).trim());
    return '<div class="ld-filters">' +
      '<div class="ld-chips" role="group" aria-label="Фильтр инструментов">' + chips + "</div>" +
      '<div class="ld-filter-right">' +
      '<input class="ld-input ld-search" type="search" placeholder="Поиск по символу" aria-label="Поиск по символу" data-search="1" value="' +
      esc(state.query || "") + '" />' +
      '<span class="ld-count num">' + shown + " из " + total + "</span>" +
      (hasFilter ? '<button class="btn btn-ghost" type="button" data-action="reset-filters">' + esc(LD.t("btn.resetFilters")) + "</button>" : "") +
      "</div></div>";
  }

  function usdProfitCell(sig) {
    var dl = sig && sig.dollar_lots && typeof sig.dollar_lots === "object" ? sig.dollar_lots : null;
    if (!dl) return '<span class="dim">—</span>';
    var note = LD.usdConversionNote(dl);
    var realized = LD.usdMapText(dl, "realized_usd", true);
    var profit = LD.usdMapText(dl, "profit_usd", true);
    var risk = LD.usdMapText(dl, "risk_usd", false);
    if (realized !== "—") {
      return '<span title="' + esc("реализовано, нетто" + (note ? "; " + note : "")) + '">' +
        LD.usdMapHtml(dl, "realized_usd", true) + "</span>";
    }
    if (profit !== "—") {
      return '<span title="' + esc("потенциал у цели" + (risk !== "—" ? "; риск " + risk : "") +
        (note ? "; " + note : "")) + '">' + LD.usdMapHtml(dl, "profit_usd", true) + "</span>";
    }
    return '<span class="dim">—</span>';
  }

  function statsCell(instr, sig) {
    if (!sig) return '<span class="dim">—</span>';
    var st = LD.statsOf(sig);
    var v = LD.signalVerdict(sig);
    if (v === "no_stats") return LD.statusBadge("no_stats");
    if (v === "no_trade") return LD.statusBadge("no_trade");
    var rate = isNum(st.hit_rate) ? LD.fmtRate(st.hit_rate) : "—";
    var txt = rate + " · n=" + LD.fmtNum(st.n, 0);
    return '<span class="num">' + esc(txt) + "</span>" + (v === "preliminary" ? " " + LD.statusBadge("preliminary", { label: "предварительно" }) : "");
  }

  function renderRow(instr, state) {
    var pr = isNum(instr.precision) ? Number(instr.precision) : LD.defaultPrecision(instr.symbol);
    var sig = instr.last_signal || null;
    var st = instState(instr);
    var stale = instr.stale === true;
    var priceMissing = !isNum(instr.price);
    var change = instr.change_24h_pct;
    var dir = sig ? LD.dirText(sig) : "—";
    var glyph = sig ? LD.dirGlyph(sig) : "";
    var dirCls = sig && LD.signalDirection(sig) === "long" ? "good" : sig && LD.signalDirection(sig) === "short" ? "short" : "mut";
    var rr = sig ? LD.signalRR(sig) : null;
    var stateBadges = LD.statusBadge(st) +
      (isNoTrade(instr) ? " " + LD.statusBadge("no_trade") : "") +
      (stale ? " " + LD.statusBadge("stale") : "");
    var priceHtml = priceMissing
      ? '<span class="dim" title="нет данных">—</span>'
      : '<span class="num' + (stale ? " is-stale" : "") + '">' + esc(LD.fmtPrice(instr.price, pr)) + "</span>";
    var changeHtml = isNum(change)
      ? '<span class="num tone-' + LD.rTone(change) + (stale ? " is-stale" : "") + '">' + LD.arrow(change) + " " + esc(LD.fmtPct(change, 2)) + "</span>"
      : '<span class="dim">—</span>';
    var ageTitle = isNum(instr.data_age_sec) ? "обновлено " + LD.fmtShortAge(instr.data_age_sec) + " назад" : "нет данных о свежести";
    return '<tr class="ld-row-clickable" data-symbol="' + esc(instr.symbol) + '" data-open-instrument="1" tabindex="0" role="link" aria-label="Открыть инструмент ' + esc(LD.pairLabel(instr.symbol)) + '"' + (stale ? ' data-stale="1"' : "") + ">" +
      '<td data-label="Инструмент"><a class="sym-link" href="#/instrument/' + encodeURIComponent(instr.symbol) + '">' +
      esc(LD.pairLabel(instr.symbol)) + '</a> <span class="sym-class">' + esc(LD.instrumentClass(instr.symbol)) + "</span></td>" +
      '<td data-label="Цена" class="num-cell" title="' + esc(ageTitle) + '">' + priceHtml + "</td>" +
      '<td data-label="Δ%" class="num-cell">' + changeHtml + "</td>" +
      '<td data-label="Состояние"><span class="badges">' + stateBadges + "</span></td>" +
      '<td data-label="Сетап">' + (sig ? (esc(sig.setup_name || sig.rule_id || "—") + " " + LD.sourceBadge(sig)) : '<span class="dim">—</span>') + "</td>" +
      '<td data-label="Направление"><span class="num tone-' + dirCls + '">' + esc(dir) + (glyph ? " " + glyph : "") + "</span></td>" +
      '<td data-label="Вход" class="num-cell">' + (sig ? esc(LD.fmtPrice(LD.entryPrice(sig), pr)) : '<span class="dim">—</span>') + "</td>" +
      '<td data-label="Стоп" class="num-cell">' + (sig ? esc(LD.fmtPrice(LD.stopPrice(sig), pr)) : '<span class="dim">—</span>') + "</td>" +
      '<td data-label="R:R" class="num-cell">' + (isNum(rr) ? esc(LD.fmtNum(rr, 2)) : '<span class="dim">—</span>') + "</td>" +
      '<td data-label="Профит $ (0.01/0.03)" class="num-cell">' + usdProfitCell(sig) + "</td>" +
      '<td data-label="Статистика (бэктест)" class="num-cell">' + statsCell(instr, sig) + "</td>" +
      "</tr>";
  }

  function th(label, key, state, cls) {
    var sort = state.sort || {};
    var active = sort.key === key;
    var aria = active ? (sort.dir === "desc" ? "descending" : "ascending") : "none";
    return '<th scope="col" class="' + (cls || "") + '" aria-sort="' + aria + '">' +
      '<button class="th-sort' + (active ? " on" : "") + '" type="button" data-action="sort" data-sort="' + key + '">' +
      esc(label) + (active ? (sort.dir === "desc" ? " ↓" : " ↑") : "") + "</button></th>";
  }

  function renderTable(state) {
    var now = state.now || {};
    var instruments = Array.isArray(now.instruments) ? now.instruments : [];
    if (!instruments.length) {
      return U().empty({
        title: "Список инструментов пуст.",
        hint: "Добавьте инструменты в Настройках, чтобы деск начал следить за уровнями.",
        action: "open-settings", actionLabel: LD.t("btn.openSettings")
      });
    }
    var filtered = filterInstruments(instruments, state.filter, state.query);
    var sorted = sortInstruments(filtered, state.sort);
    var chips = renderChips(state, instruments.length, sorted.length);
    if (!sorted.length) {
      var f = FILTERS.filter(function (x) { return x.id === (state.filter || "all"); })[0];
      return chips + U().empty({
        title: "Ничего не найдено по фильтру «" + (f ? f.label : (state.filter || "")) + "».",
        hint: "Измените фильтр или сбросьте его.",
        action: "reset-filters", actionLabel: LD.t("btn.resetFilters")
      });
    }
    var head = "<tr>" + th("Инструмент", "symbol", state) + th("Цена", "price", state, "num-cell") +
      th("Δ%", "change", state, "num-cell") + th("Состояние", "state", state) +
      "<th scope=\"col\">Сетап</th><th scope=\"col\">Направление</th><th scope=\"col\">Вход</th>" +
      "<th scope=\"col\">Стоп</th>" + th("R:R", "rr", state, "num-cell") +
      "<th scope=\"col\">Профит $ (0.01/0.03)</th><th scope=\"col\">Статистика (бэктест)</th></tr>";
    var rows = sorted.map(function (i) { return renderRow(i, state); }).join("");
    return chips + '<div class="ld-table-wrap"><table class="ld-table ld-table-now"><thead>' + head +
      "</thead><tbody>" + rows + "</tbody></table></div>";
  }

  function renderRail(state) {
    var now = state.now || {};
    var instruments = now.instruments || [];
    var open = openSignals(state);
    var work;
    if (open.length) {
      work = open.map(function (sig) {
        return '<article class="ld-card-signal">' + U().briefHtml(sig, {
          precision: LD.precisionOf(sig.symbol, instruments), expandable: true
        }) + planBlockHtml(sig, state, { diary: true }) + "</article>";
      }).join("");
    } else {
      work = '<div class="hint">Нет открытых сигналов. Когда условие сетапа сработает на закрытии бара, сигнал появится здесь.</div>';
    }

    var closedList = state.closed;
    var outcomes;
    if (Array.isArray(closedList)) {
      var closed = closedList.filter(function (s) { return s && LD.isClosedStatus(s.status); }).slice(0, 5);
      if (closed.length) {
        outcomes = '<ul class="ld-outcomes">' + closed.map(function (s) {
          var pr = LD.precisionOf(s.symbol, instruments);
          var r = s.outcome && isNum(s.outcome.r) ? s.outcome.r : null;
          var dl = s.dollar_lots && typeof s.dollar_lots === "object" ? s.dollar_lots : null;
          var usdTxt = dl ? LD.usdMapText(dl, "realized_usd", true) : "—";
          return '<li><a class="sym-link" href="#/instrument/' + encodeURIComponent(s.symbol) + '">' +
            esc(LD.pairLabel(s.symbol)) + "</a> · <span class=\"tone-" +
            (LD.signalDirection(s) === "long" ? "good" : LD.signalDirection(s) === "short" ? "short" : "mut") + '">' +
            esc(LD.dirText(s)) + "</span> · " + LD.statusBadge(s.status) + " · " + LD.rHtml(r) +
            (usdTxt !== "—" ? ' · <span title="профит $ на лот 0.01 / 0.03">' +
              LD.usdMapHtml(dl, "realized_usd", true) + "</span>" : "") +
            ' · <span class="dim num">' + esc(LD.fmtTimeMSK(s.outcome && s.outcome.exit_at_utc || s.known_at_utc)) + "</span></li>";
        }).join("") + "</ul>";
      } else {
        outcomes = '<div class="hint">Закрытых сигналов пока нет.</div>';
      }
    } else {
      outcomes = '<div class="hint">Нет данных по закрытым сигналам.</div>';
    }
    outcomes += '<div class="rail-link"><a href="#/journal">' + esc(LD.t("btn.openJournal")) + "</a></div>";

    var ev = now.summary && now.summary.next_event;
    var evHtml;
    if (ev && typeof ev === "object") {
      evHtml = '<div class="ld-event"><div class="ld-event-title">' + esc(ev.title || "событие") + "</div>" +
        U().kv("Время", esc(LD.fmtDateTimeMSK(ev.time_utc) + " MSK")) +
        U().kv("Осталось", esc(LD.untilText(ev.time_utc, state.nowMs))) +
        (ev.symbol ? U().kv("Инструмент", esc(LD.pairLabel(ev.symbol))) : "") +
        (ev.importance ? U().kv("Важность", esc(String(ev.importance))) : "") + "</div>";
    } else {
      evHtml = '<div class="hint">Событий в ближайшие 24 часа нет.</div>';
    }

    return U().panel("В работе", work, { cls: "rail-panel", id: "railWork" }) +
      U().panel("Последние исходы", outcomes, { cls: "rail-panel", id: "railOutcomes" }) +
      U().panel("Следующее событие", evHtml, { cls: "rail-panel", id: "railEvent" });
  }

  function renderExtra(state) {
    var honesty = state.honesty || null;
    var risk = state.risk || null;
    var verdict = honesty && honesty.verdict ? String(honesty.verdict) : null;
    var verdictRu = verdict === "valid" ? "подтверждено — цифры подтверждены" : verdict === "caveats" ? "есть оговорки" : verdict === "invalid" ? "не подтверждено — цифры не подтверждены" : "вердикт: нет данных";
    var verdictTone = verdict === "valid" ? "good" : verdict === "caveats" ? "acc" : verdict === "invalid" ? "short" : "mut";
    var usage = "использование лимита: нет данных";
    if (risk && risk.account && risk.today) {
      var ru = LD.riskUsage(risk);
      if (ru.pct !== null) {
        usage = "использовано " + LD.fmtNum(ru.pct, 0) + "% дневного лимита (" + LD.fmtNum(ru.usedR, 2) + " из " + LD.fmtNum(ru.limitR, 2) + "R)";
      }
    }
    return U().panel("Ещё", '<div class="ld-extra">' +
      '<a class="ld-extra-link" href="#/check"><span class="ld-extra-title">Проверка</span><span class="tone-' + verdictTone + '">' + esc(verdictRu) + "</span></a>" +
      '<a class="ld-extra-link" href="#/risk"><span class="ld-extra-title">Риск</span><span>' + esc(usage) + "</span></a>" +
      "</div>", { cls: "panel-extra" });
  }

  function render(state) {
    state = state || {};
    var parts = [];
    if (state.loading) {
      parts.push('<div class="ld-loading" aria-busy="true"><div class="ld-loading-note">' + esc(LD.t("state.loading")) + "</div>" +
        U().skeleton({ kind: "kpi" }) +
        '<div class="ld-now-grid"><div class="ld-now-main">' + U().skeleton({ kind: "rows", rows: 5 }) + "</div>" +
        '<div class="ld-now-rail">' + U().skeleton({ kind: "cards", cards: 2 }) + "</div></div></div>");
      return parts.join("");
    }
    var now = state.now || null;
    var health = state.health || null;
    var fi = LD.freshnessInfo(health, state.staleSec);
    var stale = LD.isStaleNow(now, health, state.staleSec);
    if (state.error && !now) {
      return U().banner({ kind: "error", text: "Не удалось получить данные: снимок «Сейчас». " + (state.error.message || ""), action: "retry" }) +
        U().errorBlock({ title: "Не удалось получить данные: снимок «Сейчас»", hint: state.error.message || "Проверьте соединение с desk_app.", action: "retry" });
    }
    if (state.error) {
      parts.push(U().banner({ kind: "error", text: "Не удалось получить данные: " + (state.error.message || "часть данных недоступна") + ". Показаны последние загруженные данные.", action: "retry" }));
    }
    if (stale) {
      var src = health && health.data && Array.isArray(health.data.sources)
        ? health.data.sources.filter(function (s) { return s && s.stale; }).map(function (s) { return s.provider || s.symbol; }) : [];
      var when = health && health.sentinel && health.sentinel.last_beat_utc ? LD.fmtDateTimeMSK(health.sentinel.last_beat_utc) + " MSK" : (fi.ageSec !== null ? LD.fmtShortAge(fi.ageSec) + " назад" : "неизвестно");
      parts.push(U().banner({
        kind: "stale",
        text: "Данные устарели: последнее обновление " + when + ". Источник: " + (src.length ? src.join(", ") : "часть источников") + ". Цифры могут не отражать текущую цену.",
        action: "refresh", actionLabel: LD.t("btn.refresh")
      }));
    }
    var instruments = now && Array.isArray(now.instruments) ? now.instruments : [];
    var missing = instruments.filter(function (i) { return !i || !isNum(i.price) || i.stale === true; }).length;
    if (instruments.length && missing > 0 && missing < instruments.length) {
      parts.push(U().banner({ kind: "info", text: "Частичные данные: нет свежих данных по " + missing + " из " + instruments.length + " инструментов." }));
    }
    var training = LD.trainingOf(now);
    if (training) parts.push(U().trainingBanner(training));
    if (now) {
      parts.push(renderKpi(state));
      parts.push(renderVerdict(state));
      parts.push('<div class="ld-now-grid">' +
        '<div class="ld-now-main">' + U().panel("Инструменты", renderTable(state), { cls: "panel-table", id: "instPanel" }) + "</div>" +
        '<div class="ld-now-rail">' + renderRail(state) + "</div>" +
        "</div>");
      parts.push(renderExtra(state));
    } else {
      parts.push(U().errorBlock({ title: "Нет данных снимка", hint: "Сервер вернул пустой ответ.", action: "retry" }));
    }
    return parts.join("");
  }

  function instrumentHref(symbol) {
    return "#/instrument/" + encodeURIComponent(symbol);
  }

  function openInstrument(symbol) {
    if (!symbol) return;
    try { root.location.hash = instrumentHref(symbol); } catch (e) {}
  }

  function isRowControl(target, row) {
    var el = target && target.closest
      ? target.closest("a,button,input,select,textarea,label,summary,[data-action]")
      : null;
    return !!(el && row && row.contains && row.contains(el));
  }

  function bindRowActivation() {
    if (typeof document === "undefined" || !document.addEventListener) return;
    if (root.__ldNowRowsBound) return;
    root.__ldNowRowsBound = true;
    document.addEventListener("click", function (ev) {
      if (ev.defaultPrevented) return;
      if (isNum(ev.button) && Number(ev.button) !== 0) return;
      if (ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
      var t = ev.target;
      var row = t && t.closest ? t.closest("tr[data-symbol]") : null;
      if (!row) return;
      if (isRowControl(t, row)) return;
      openInstrument(row.getAttribute("data-symbol"));
    });
    document.addEventListener("keydown", function (ev) {
      var key = ev.key;
      if (key !== "Enter" && key !== " " && key !== "Spacebar") return;
      var t = ev.target;
      if (!t || !t.matches || !t.matches("tr[data-symbol]")) return;
      ev.preventDefault();
      openInstrument(t.getAttribute("data-symbol"));
    });
  }

  bindRowActivation();

  LD.plan = {
    KEYS: PLAN_KEYS,
    DIARY_ACTIONS: PLAN_DIARY_ACTIONS,
    prefs: planPrefs,
    blockHtml: planBlockHtml,
    bodyHtml: planBodyHtml,
    sampleHtml: planSampleHtml,
    diaryHtml: planDiaryHtml,
    statusBadge: planStatusBadge,
    refresh: planRefresh,
    hydrate: planHydrate
  };

  LD.views = LD.views || {};
  LD.views.now = {
    FILTERS: FILTERS,
    render: render,
    filterInstruments: filterInstruments,
    sortInstruments: sortInstruments,
    instState: instState,
    isNoTrade: isNoTrade,
    openSignals: openSignals,
    renderKpi: renderKpi,
    forwardTile: forwardTile,
    renderVerdict: renderVerdict,
    instrumentHref: instrumentHref
  };
})();
