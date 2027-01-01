/* liquidity-desk SPA — core: formatting, statuses, signal helpers, i18n, routing.
 * Pure module: no DOM access, safe to load in Node vm tests. */
(function () {
  var root = typeof window !== "undefined" ? window : globalThis;
  var LD = (root.LD = root.LD || {});
  var NBSP = "\u00A0";
  var MINUS = "\u2212";

  function esc(v) {
    return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function isNum(v) {
    return v !== null && v !== undefined && v !== "" && typeof v !== "boolean" && isFinite(Number(v));
  }
  function num(v) { return isNum(v) ? Number(v) : null; }

  function groupInt(s) { return s.replace(/\B(?=(\d{3})+(?!\d))/g, NBSP); }

  function fmtNum(v, digits) {
    if (!isNum(v)) return "—";
    var d = digits == null ? 2 : digits;
    var n = Number(v);
    var fixed = Math.abs(n).toFixed(d);
    var parts = fixed.split(".");
    var zero = Number(fixed) === 0;
    var sign = n < 0 && !zero ? MINUS : "";
    return sign + groupInt(parts[0]) + (parts[1] !== undefined ? "." + parts[1] : "");
  }

  function fmtSigned(v, digits) {
    if (!isNum(v)) return "—";
    var d = digits == null ? 2 : digits;
    var n = Number(v);
    var fixed = Math.abs(n).toFixed(d);
    var parts = fixed.split(".");
    var zero = Number(fixed) === 0;
    var sign = zero ? "" : (n < 0 ? MINUS : "+");
    return sign + groupInt(parts[0]) + (parts[1] !== undefined ? "." + parts[1] : "");
  }

  function fmtPrice(v, precision) {
    if (!isNum(v)) return "—";
    var p = isNum(precision) ? Math.max(0, Math.min(8, Math.round(Number(precision)))) : 2;
    return fmtNum(v, p);
  }

  /* v is already in percent */
  function fmtPct(v, digits) {
    if (!isNum(v)) return "—";
    var s = fmtSigned(v, digits == null ? 1 : digits);
    return s === "—" ? "—" : s + "%";
  }

  /* v is a 0..1 rate */
  function fmtRate(v, digits) {
    if (!isNum(v)) return "—";
    return fmtNum(Number(v) * 100, digits == null ? 0 : digits) + "%";
  }

  function fmtCI(ci) {
    if (!Array.isArray(ci) || ci.length < 2 || !isNum(ci[0]) || !isNum(ci[1])) return null;
    return fmtNum(Number(ci[0]) * 100, 0) + "–" + fmtNum(Number(ci[1]) * 100, 0) + "%";
  }
  function fmtRCI(ci) {
    if (!Array.isArray(ci) || ci.length < 2 || !isNum(ci[0]) || !isNum(ci[1])) return null;
    return fmtR(ci[0]) + "…" + fmtR(ci[1]);
  }

  function fmtR(v, digits) {
    if (!isNum(v)) return "—";
    var s = fmtSigned(v, digits == null ? 2 : digits);
    return s === "—" ? "—" : s + "R";
  }

  function rTone(v) {
    if (!isNum(v)) return "mut";
    var n = Number(v);
    if (n > 0) return "good";
    if (n < 0) return "short";
    return "mut";
  }

  function rHtml(v, digits) {
    return '<span class="num tone-' + rTone(v) + '">' + esc(fmtR(v, digits)) + "</span>";
  }

  function fmtUsd(v, digits) {
    if (!isNum(v)) return "—";
    var d = digits == null ? 2 : digits;
    var n = Number(v);
    var abs = fmtNum(Math.abs(n), d);
    if (Math.abs(n).toFixed(d) === (0).toFixed(d)) return "$" + abs;
    return (n < 0 ? MINUS : "+") + "$" + abs;
  }
  function fmtUsdAbs(v, digits) {
    if (!isNum(v)) return "—";
    return "$" + fmtNum(Math.abs(Number(v)), digits == null ? 2 : digits);
  }
  function usdMapValues(m, field) {
    if (!m || typeof m !== "object") return null;
    var map = m[field];
    if (!map || typeof map !== "object") return null;
    var lots = Array.isArray(m.lots) && m.lots.length ? m.lots : [0.01, 0.03];
    var out = [];
    for (var i = 0; i < lots.length; i++) {
      var lot = Number(lots[i]);
      var v = map[String(lot)];
      if (!isNum(v)) return null;
      out.push({ lots: lot, usd: Number(v) });
    }
    return out.length ? out : null;
  }
  function usdMapText(m, field, signed) {
    var vals = usdMapValues(m, field);
    if (!vals) return "—";
    return vals.map(function (x) {
      return signed ? fmtUsd(x.usd) : fmtUsdAbs(x.usd);
    }).join(" / ");
  }
  function usdMapHtml(m, field, signed) {
    var vals = usdMapValues(m, field);
    if (!vals) return '<span class="dim">—</span>';
    return vals.map(function (x) {
      return '<span class="num tone-' + (signed ? rTone(x.usd) : "mut") + '">' +
        esc(signed ? fmtUsd(x.usd) : fmtUsdAbs(x.usd)) + "</span>";
    }).join(" / ");
  }
  function usdConversionNote(m) {
    var c = m && m.conversion && typeof m.conversion === "object" ? m.conversion : null;
    if (!c) return "";
    if (c.source === "estimated") {
      var pair = c.pair || "USD";
      var pp = isNum(c.pair_price)
        ? " " + fmtNum(c.pair_price, Number(c.pair_price) >= 10 ? 2 : 4)
        : "";
      return "курс " + pair + pp + " оценочный";
    }
    if (c.source !== "fixed") return "курс конвертации недоступен";
    return "";
  }

  function arrow(v) {
    if (!isNum(v)) return "";
    var n = Number(v);
    if (n > 0) return "▲";
    if (n < 0) return "▼";
    return "";
  }

  /* Moscow is UTC+3 all year; format via UTC getters so tests are TZ-independent. */
  function toMskDate(iso) {
    if (!iso) return null;
    var t = Date.parse(iso);
    if (!isFinite(t)) return null;
    return new Date(t + 3 * 3600 * 1000);
  }
  function pad2(n) { return n < 10 ? "0" + n : String(n); }
  function fmtTimeMSK(iso) {
    var d = toMskDate(iso);
    if (!d) return "—";
    return pad2(d.getUTCHours()) + ":" + pad2(d.getUTCMinutes());
  }
  function fmtTimeSecMSK(iso) {
    var d = toMskDate(iso);
    if (!d) return "—";
    return pad2(d.getUTCHours()) + ":" + pad2(d.getUTCMinutes()) + ":" + pad2(d.getUTCSeconds());
  }
  function fmtDateTimeMSK(iso) {
    var d = toMskDate(iso);
    if (!d) return "—";
    return pad2(d.getUTCDate()) + "." + pad2(d.getUTCMonth() + 1) + " " +
      pad2(d.getUTCHours()) + ":" + pad2(d.getUTCMinutes());
  }
  function fmtDateMSK(iso) {
    var d = toMskDate(iso);
    if (!d) return "—";
    return pad2(d.getUTCDate()) + "." + pad2(d.getUTCMonth() + 1) + "." + d.getUTCFullYear();
  }

  function fmtAge(sec) {
    if (!isNum(sec)) return "—";
    var s = Math.max(0, Math.round(Number(sec)));
    if (s < 60) return s + " с назад";
    if (s < 3600) return Math.floor(s / 60) + " мин назад";
    if (s < 86400) {
      var h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
      return h + " ч" + (m ? " " + m + " мин" : "") + " назад";
    }
    return Math.floor(s / 86400) + " дн назад";
  }
  function fmtShortAge(sec) {
    if (!isNum(sec)) return "—";
    var s = Math.max(0, Math.round(Number(sec)));
    if (s < 60) return s + " с";
    if (s < 3600) return Math.floor(s / 60) + " мин";
    if (s < 86400) return Math.floor(s / 3600) + " ч";
    return Math.floor(s / 86400) + " дн";
  }
  function fmtDuration(sec) {
    if (!isNum(sec)) return "—";
    var s = Math.max(0, Math.round(Number(sec)));
    if (s < 60) return s + " с";
    if (s < 3600) return Math.floor(s / 60) + " мин";
    var d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
    if (d > 0) return d + " дн" + (h ? " " + h + " ч" : "");
    return h + " ч" + (m ? " " + m + " мин" : "");
  }

  /* seconds from nowMs (or nowIso) until iso; negative if in the past */
  function secondsUntil(iso, nowRef) {
    if (!iso) return null;
    var t = Date.parse(iso);
    if (!isFinite(t)) return null;
    var now = typeof nowRef === "number" ? nowRef : (nowRef ? Date.parse(nowRef) : Date.now());
    if (!isFinite(now)) return null;
    return Math.round((t - now) / 1000);
  }
  function untilText(iso, nowRef) {
    var s = secondsUntil(iso, nowRef);
    if (s === null) return "—";
    if (s < 0) return "прошло";
    return "через " + fmtDuration(s);
  }

  /* --- symbols --- */
  var QUOTES = ["USDT", "USDC", "USD", "JPY", "EUR", "GBP", "AUD", "CAD", "CHF", "NZD"];
  var CRYPTO_BASE = { BTC: 1, ETH: 1, SOL: 1, XRP: 1, DOGE: 1, ADA: 1, BNB: 1, LTC: 1, DOT: 1, AVAX: 1, LINK: 1 };
  var FX_PAIRS = { EURUSD: 5, GBPUSD: 5, AUDUSD: 5, NZDUSD: 5, USDCAD: 5, USDCHF: 5, USDJPY: 3, EURJPY: 3, GBPJPY: 3 };

  function splitSymbol(symbol) {
    var s = String(symbol || "").toUpperCase().replace(/[^A-Z0-9]/g, "");
    for (var i = 0; i < QUOTES.length; i++) {
      var q = QUOTES[i];
      if (s.length > q.length && s.slice(-q.length) === q) return { base: s.slice(0, -q.length), quote: q };
    }
    return { base: s, quote: "" };
  }
  function pairLabel(symbol) {
    if (!symbol) return "—";
    var p = splitSymbol(symbol);
    if (!p.quote) return String(symbol);
    var q = p.quote === "USD" && CRYPTO_BASE[p.base] ? "USDT" : p.quote;
    return p.base + "/" + q;
  }
  function instrumentClass(symbol) {
    var p = splitSymbol(symbol);
    if (CRYPTO_BASE[p.base]) return "крипта";
    if (p.base === "XAU" || p.base === "XAG") return "металлы";
    if (FX_PAIRS[String(symbol || "").toUpperCase()]) return "форекс";
    if (p.quote) return "инструмент";
    return "—";
  }
  function defaultPrecision(symbol) {
    var s = String(symbol || "").toUpperCase();
    if (FX_PAIRS[s]) return FX_PAIRS[s];
    if (s === "XAUUSD") return 2;
    return 2;
  }
  function precisionOf(symbol, list) {
    if (Array.isArray(list)) {
      for (var i = 0; i < list.length; i++) {
        if (list[i] && list[i].symbol === symbol && isNum(list[i].precision)) return Number(list[i].precision);
      }
    }
    return defaultPrecision(symbol);
  }

  /* --- lifecycle statuses --- */
  var STATUS = {
    watching: { label: "наблюдение", tone: "neutral", sym: "○" },
    armed: { label: "готовься", tone: "acc", sym: "◐" },
    triggered: { label: "вход", tone: "dom", sym: "●" },
    active: { label: "в сделке", tone: "good", sym: "●" },
    closed_tp: { label: "тейк", tone: "good", sym: "✓" },
    closed_sl: { label: "стоп", tone: "short", sym: "✕" },
    closed_timeout: { label: "истёк", tone: "neutral", sym: "—" },
    closed_invalidated: { label: "отменён", tone: "neutral", sym: "⊘" },
    no_trade: { label: "не торговать", tone: "short-outline", sym: "⊘" },
    no_stats: { label: "нет статистики", tone: "dim", sym: "?" },
    preliminary: { label: "предварительно", tone: "acc", sym: "~" },
    stale: { label: "устарело", tone: "acc", sym: "◷" },
    error: { label: "ошибка данных", tone: "short", sym: "!" }
  };
  var CLOSED_STATUSES = ["closed_tp", "closed_sl", "closed_timeout", "closed_invalidated"];
  var OPEN_STATUSES = ["triggered", "active"];
  var ALL_STATUSES = ["watching", "armed", "triggered", "active", "closed_tp", "closed_sl", "closed_timeout", "closed_invalidated"];

  function isClosedStatus(s) { return CLOSED_STATUSES.indexOf(s) !== -1; }
  function statusLabel(state) {
    var m = STATUS[state];
    var key = "status." + state;
    if (m) return LD.t(key, m.label);
    return state ? String(state) : "—";
  }
  function statusBadge(state, opts) {
    opts = opts || {};
    var m = STATUS[state] || { label: state ? String(state) : "—", tone: "neutral", sym: "·" };
    var label = opts.label != null ? opts.label : statusLabel(state);
    var title = opts.title ? ' title="' + esc(opts.title) + '"' : "";
    var extra = opts.extraClass ? " " + opts.extraClass : "";
    return '<span class="ld-status' + extra + '" data-state="' + esc(state || "unknown") +
      '" data-tone="' + m.tone + '"' + title + '><span class="ld-status-sym" aria-hidden="true">' +
      m.sym + "</span>" + esc(label) + "</span>";
  }

  /* --- signal helpers --- */
  function signalDirection(sig) {
    if (!sig) return null;
    if (sig.direction === "long" || sig.direction === "short") return sig.direction;
    return null;
  }
  function dirText(sig) {
    var d = signalDirection(sig);
    return d === "long" ? "LONG" : d === "short" ? "SHORT" : "—";
  }
  function dirGlyph(sig) {
    var d = signalDirection(sig);
    return d === "long" ? "▲" : d === "short" ? "▼" : "";
  }
  function entryPrice(sig) {
    if (!sig || !sig.entry) return null;
    if (isNum(sig.entry.price)) return Number(sig.entry.price);
    if (Array.isArray(sig.entry.zone) && sig.entry.zone.length >= 2 && isNum(sig.entry.zone[0]) && isNum(sig.entry.zone[1])) {
      return (Number(sig.entry.zone[0]) + Number(sig.entry.zone[1])) / 2;
    }
    return null;
  }
  function stopPrice(sig) {
    if (!sig || !sig.invalidation) return null;
    return isNum(sig.invalidation.price) ? Number(sig.invalidation.price) : null;
  }
  function targetsOf(sig) {
    if (!sig || !Array.isArray(sig.targets)) return [];
    return sig.targets.filter(function (t) { return t && isNum(t.price); });
  }
  function signalRR(sig) {
    if (!sig) return null;
    if (isNum(sig.rr)) return Number(sig.rr);
    var e = entryPrice(sig), s = stopPrice(sig), t = targetsOf(sig)[0];
    if (e == null || s == null || !t) return null;
    var risk = Math.abs(e - s);
    if (!risk) return null;
    return Math.abs(Number(t.price) - e) / risk;
  }
  function statsOf(sig) {
    return sig && sig.stats && typeof sig.stats === "object" ? sig.stats : null;
  }
  function signalVerdict(sig) {
    var st = statsOf(sig);
    if (!st || !isNum(st.n) || Number(st.n) <= 0) return "no_stats";
    if (isNum(st.avg_r) && Number(st.avg_r) <= 0) return "no_trade";
    if (sig && sig.rulebook_status === "retired") return "no_trade";
    if (Number(st.n) < 30 || !isNum(st.oos_hit_rate)) return "preliminary";
    return "ok";
  }
  function statsLine(st) {
    if (!st || !isNum(st.n) || Number(st.n) <= 0) return "нет статистики";
    var parts = ["n=" + fmtNum(st.n, 0)];
    if (isNum(st.hit_rate)) parts.push("hit " + fmtRate(st.hit_rate));
    parts.push(isNum(st.oos_hit_rate) ? "OOS " + fmtRate(st.oos_hit_rate) : "нет OOS");
    if (isNum(st.avg_r)) parts.push(fmtR(st.avg_r));
    var ci = fmtCI(st.hit_rate_ci);
    if (ci) parts.push("95% ДИ " + ci);
    return parts.join(" · ");
  }
  function verdictBadges(sig) {
    var v = signalVerdict(sig);
    var st = statsOf(sig);
    if (v === "ok") return "";
    if (v === "preliminary") {
      var lbl = isNum(st.n) ? "предварительно (n=" + fmtNum(st.n, 0) + ")" : "предварительно";
      if (!isNum(st.oos_hit_rate)) lbl += " · нет OOS";
      return statusBadge("preliminary", { label: lbl });
    }
    if (v === "no_trade") {
      return statusBadge("no_trade", { title: "expectancy ≤ 0 после издержек" });
    }
    return statusBadge("no_stats");
  }
  function signalTitle(sig, opts) {
    opts = opts || {};
    var pr = opts.precision != null ? opts.precision : defaultPrecision(sig && sig.symbol);
    var dir = dirText(sig);
    var parts = [dir, pairLabel(sig && sig.symbol)];
    if (sig && sig.tf) parts.push(sig.tf);
    return parts.join(" ");
  }
  function targetSummary(sig, precision) {
    var ts = targetsOf(sig);
    if (!ts.length) return "—";
    return ts.map(function (t) {
      var r = isNum(t.r) ? " (" + fmtR(t.r, 2) + ")" : "";
      return (t.label || "цель") + " " + fmtPrice(t.price, precision) + r;
    }).join(" · ");
  }
  function invalidationText(sig) {
    if (!sig) return "—";
    var parts = [];
    if (sig.rationale && sig.rationale.invalidation_text) parts.push(sig.rationale.invalidation_text);
    else if (sig.invalidation && sig.invalidation.reason) parts.push(sig.invalidation.reason);
    if (sig.expires_at_utc) parts.push("истечение окна " + fmtDateTimeMSK(sig.expires_at_utc) + " MSK");
    return parts.length ? parts.join("; ") : "—";
  }

  /* --- freshness --- */
  function maxSourceAge(health) {
    var src = health && health.data && Array.isArray(health.data.sources) ? health.data.sources : [];
    var max = null;
    for (var i = 0; i < src.length; i++) {
      if (isNum(src[i].age_sec)) {
        var a = Number(src[i].age_sec);
        if (max === null || a > max) max = a;
      }
    }
    return max;
  }
  function freshnessInfo(health, thresholdSec) {
    if (!health) return { level: "unknown", stale: false, ageSec: null, text: "нет данных", label: "нет данных" };
    var th = isNum(thresholdSec) && Number(thresholdSec) > 0 ? Number(thresholdSec) : 300;
    var lateTh = th * 0.4;
    var age = maxSourceAge(health);
    var sentinelDead = !!(health.sentinel && health.sentinel.alive === false);
    var flagged = !!(health.data && health.data.stale === true);
    var anySourceStale = !!(health.data && Array.isArray(health.data.sources) &&
      health.data.sources.some(function (s) { return s && s.stale === true; }));
    var stale = flagged || sentinelDead || anySourceStale || (age !== null && age > th);
    if (stale) {
      var txt = age !== null ? "устарело " + fmtShortAge(age) + " назад" : "устарело";
      if (sentinelDead) txt = "sentinel не отвечает";
      return { level: "stale", stale: true, ageSec: age, text: txt, label: "устарело" };
    }
    if (age !== null && age > lateTh) {
      return { level: "late", stale: false, ageSec: age, text: "задержка " + fmtShortAge(age), label: "задержка " + fmtShortAge(age) };
    }
    return { level: "fresh", stale: false, ageSec: age, text: age !== null ? fmtAge(age) : "свежие данные", label: "свежие" };
  }
  function isStaleNow(nowData, health, thresholdSec) {
    var fi = freshnessInfo(health, thresholdSec);
    if (fi.stale) return true;
    if (nowData && Array.isArray(nowData.instruments) && nowData.instruments.some(function (i) { return i && i.stale === true; })) return true;
    return false;
  }

  /* --- forward status (HOME-14 §4.3) --- */
  function forwardStatus(forward) {
    if (!forward || typeof forward !== "object") return { tone: "mut", label: "нет данных", alive: null, started: false };
    var sample = forward.sample || {};
    var status = forward.status || {};
    var nSignals = isNum(sample.n_signals) ? Number(sample.n_signals) : 0;
    if (!nSignals) return { tone: "mut", label: "не запущен", alive: false, started: false };
    if (status.alive === false) {
      var age = isNum(status.age_sec) ? Number(status.age_sec) : null;
      return { tone: "short", label: "мёртв" + (age !== null ? " " + fmtShortAge(age) : ""), alive: false, started: true };
    }
    return { tone: "good", label: "жив", alive: true, started: true };
  }

  /* --- source / verdict / training / risk helpers (HOME-17 delta v1.2) --- */
  var SOURCE_LABELS = { backtest: "бэктест", forward: "форвард", live: "живой", paper: "бумажный" };
  var SOURCE_STATES = { backtest: "watching", forward: "triggered", live: "active", paper: "preliminary" };
  function sourceKey(sig) {
    if (!sig) return "";
    if (typeof sig === "string") return sig.toLowerCase();
    return String(sig.source || "").toLowerCase();
  }
  function sourceLabel(src) {
    var k = sourceKey(src);
    if (!k) return "—";
    return SOURCE_LABELS[k] || k;
  }
  function sourceBadge(src) {
    var k = sourceKey(src);
    if (!k) return '<span class="dim">—</span>';
    return statusBadge(SOURCE_STATES[k] || "watching", { label: SOURCE_LABELS[k] || k });
  }
  function recordedBeforeOutcome(sig) {
    var k = sourceKey(sig);
    return k === "forward" || k === "live";
  }

  var VERDICT_RU = { active: "можно торговать", probation: "предварительно", insufficient: "мало данных", no_edge: "не торговать", retired: "выведено" };
  var RULE_STATUS_RU = { active: "активно", probation: "на испытании", insufficient: "мало данных", no_edge: "не торговать", retired: "выведено" };
  var VERDICT_STATES = { active: "active", probation: "preliminary", insufficient: "no_stats", no_edge: "no_trade", retired: "closed_invalidated" };
  function verdictLabel(v, opts) {
    var key = String(v || "");
    var map = opts && opts.rule ? RULE_STATUS_RU : VERDICT_RU;
    return map[key] || (key || "—");
  }
  function verdictBadge(v, opts) {
    var key = String(v || "");
    if (!key) return '<span class="dim">—</span>';
    var st = VERDICT_STATES[key];
    if (!st) return '<span class="dim">' + esc(verdictLabel(key, opts)) + "</span>";
    return statusBadge(st, { label: verdictLabel(key, opts) });
  }

  function trainingOf(obj) {
    if (!obj || typeof obj !== "object") return null;
    if (obj.active === true && (obj.session_id != null || obj.cursor_bar_utc != null)) return obj;
    if (obj.training && obj.training.active === true) return obj.training;
    if (Array.isArray(obj.instruments)) {
      for (var i = 0; i < obj.instruments.length; i++) {
        var tr = obj.instruments[i] && obj.instruments[i].training;
        if (tr && tr.active === true) return tr;
      }
    }
    if (Array.isArray(obj.items)) {
      for (var j = 0; j < obj.items.length; j++) {
        var tj = obj.items[j] && obj.items[j].training;
        if (tj && tj.active === true) return tj;
      }
    }
    return null;
  }

  function riskUsage(risk) {
    var account = risk && risk.account ? risk.account : {};
    var today = risk && risk.today ? risk.today : {};
    var realized = isNum(today.realized_r) ? Number(today.realized_r) : null;
    var openRisk = isNum(today.open_risk_r) ? Number(today.open_risk_r) : null;
    var remApi = isNum(today.remaining_daily_r) ? Number(today.remaining_daily_r) : null;
    var riskPct = isNum(account.risk_per_trade_pct) ? Number(account.risk_per_trade_pct) : null;
    var dailyPct = isNum(account.daily_loss_limit_pct) ? Number(account.daily_loss_limit_pct) : null;
    var limitR = riskPct !== null && dailyPct !== null && riskPct > 0 && dailyPct > 0 ? dailyPct / riskPct : null;
    var realizedLoss = realized !== null && realized < 0 ? -realized : 0;
    var usedR = (openRisk !== null ? Math.max(0, openRisk) : 0) + realizedLoss;
    if (limitR === null && remApi !== null) limitR = remApi + usedR;
    var remainingR = limitR !== null ? Math.max(0, limitR - usedR) : remApi;
    var blocked = (limitR !== null && limitR > 0 && usedR >= limitR) || (limitR === null && remApi !== null && remApi <= 0);
    var pct = limitR !== null ? (limitR > 0 ? Math.max(0, Math.min(100, usedR / limitR * 100)) : (blocked ? 100 : 0)) : null;
    var overOpen = openRisk !== null && limitR !== null && openRisk > limitR;
    return {
      usedR: usedR, limitR: limitR, remainingR: remainingR, pct: pct,
      blocked: blocked, overOpen: overOpen,
      realizedR: realized, realizedLossR: realizedLoss, openRiskR: openRisk,
      tradesClosed: isNum(today.trades_closed) ? Number(today.trades_closed) : null,
      maxOpenPositions: isNum(account.max_open_positions) ? Number(account.max_open_positions) : null
    };
  }

  /* --- position sizing --- */
  function positionSize(input) {
    var equity = num(input && input.equity);
    var riskPct = num(input && input.riskPct);
    var entry = num(input && input.entry);
    var stop = num(input && input.stop);
    var target = num(input && input.target);
    var errs = {};
    if (equity === null || equity <= 0) errs.equity = "Капитал должен быть больше 0";
    if (riskPct === null || riskPct <= 0) errs.riskPct = "Риск должен быть больше 0";
    if (entry === null || entry <= 0) errs.entry = "Вход должен быть больше 0";
    if (stop === null || stop <= 0) errs.stop = "Стоп должен быть больше 0";
    if (entry !== null && stop !== null && entry === stop) errs.stop = "Стоп не может равняться входу";
    var out = { ok: false, errors: errs, size: null, cost: null, riskUsd: null, rr: null, riskR: null, direction: null };
    if (Object.keys(errs).length) return out;
    var riskUsd = equity * riskPct / 100;
    var perUnit = Math.abs(entry - stop);
    var size = riskUsd / perUnit;
    out.ok = true;
    out.size = size;
    out.cost = size * entry;
    out.riskUsd = riskUsd;
    out.riskR = 1;
    out.direction = stop < entry ? "long" : "short";
    if (target !== null && target > 0 && target !== entry) {
      var dirOk = (stop < entry && target > entry) || (stop > entry && target < entry);
      if (dirOk) out.rr = Math.abs(target - entry) / perUnit;
      else out.rr = null;
    }
    return out;
  }

  /* --- accuracy slices (session / volatility / regime) --- */
  var SLICE_MIN_N = 10;
  var SLICE_SESSION_RU = { asia: "Азия", london: "Лондон", ny: "Нью-Йорк", off: "Тихоокеанский переход" };
  var SLICE_VOL_RU = { low: "Низкая", mid: "Средняя", high: "Высокая" };
  var SLICE_REGIME_RU = { trend_up: "Тренд вверх", trend_down: "Тренд вниз", range: "Диапазон" };

  function sliceChip(label, b) {
    var n = b && isNum(b.n) ? Number(b.n) : 0;
    var low = n < SLICE_MIN_N || (b && b.low_sample === true);
    var name = '<span class="ld-slice-name">' + esc(label) + "</span>";
    if (low) {
      return '<span class="ld-slice" data-low="true">' + name +
        ' <span class="dim">мало данных (n=' + esc(fmtNum(n, 0)) + ")</span></span>";
    }
    var hit = isNum(b.hit) ? fmtRate(b.hit) : "—";
    var avg = isNum(b.avg_r_net) ? fmtR(b.avg_r_net) : "—";
    var oos = isNum(b.oos_n) && Number(b.oos_n) > 0 && isNum(b.oos_avg_r_net)
      ? " · OOS n=" + fmtNum(b.oos_n, 0) + " · " + fmtR(b.oos_avg_r_net) : "";
    var tip = label + " · n=" + fmtNum(n, 0) + " · hit " + hit + " · avg R " + avg + oos;
    return '<span class="ld-slice" title="' + esc(tip) + '">' + name +
      ' <span class="num">' + esc(hit) + "</span>" +
      ' <span class="dim">n=' + esc(fmtNum(n, 0)) + " · " + rHtml(b.avg_r_net) + "</span></span>";
  }

  function sliceRow(title, map, labels, order) {
    if (!map || typeof map !== "object") return "";
    var keys = order.filter(function (k) { return map[k] && typeof map[k] === "object"; });
    if (!keys.length) return "";
    return '<div class="ld-slices-row"><span class="ld-sec-label">' + esc(title) + "</span>" +
      '<div class="ld-slices-chips">' + keys.map(function (k) {
        return sliceChip(labels[k] || k, map[k]);
      }).join("") + "</div></div>";
  }

  function slicesHtml(group, opts) {
    if (!group || !group.slices || typeof group.slices !== "object") return "";
    var v = group.verdict;
    if (!(opts && opts.anyVerdict === true) && v !== "active" && v !== "probation") return "";
    var sl = group.slices;
    var rows = [
      sliceRow("Сессия входа", sl.by_session, SLICE_SESSION_RU, ["asia", "london", "ny", "off"]),
      sliceRow("Волатильность (ATR/цена)", sl.by_volatility, SLICE_VOL_RU, ["low", "mid", "high"]),
      sliceRow("Режим рынка", sl.by_regime, SLICE_REGIME_RU, ["trend_up", "trend_down", "range"])
    ].filter(Boolean);
    if (!rows.length) return "";
    return '<div class="ld-slices">' + rows.join("") + "</div>";
  }

  function slicesCard(group) {
    var inner = slicesHtml(group);
    if (!inner) return "";
    var title = [group.setup_name || group.rule_id || "—",
      group.symbol ? pairLabel(group.symbol) : "", group.tf || ""].filter(Boolean).join(" · ");
    return '<article class="ld-slices-card">' +
      '<div class="ld-slices-head"><span class="ld-rule-name">' + esc(title) + "</span> " +
      verdictBadge(group.verdict) + "</div>" + inner + "</article>";
  }

  function slicesListHtml(groups) {
    var list = Array.isArray(groups) ? groups.filter(Boolean) : [];
    var cards = list.map(slicesCard).filter(Boolean);
    if (!cards.length) return "";
    return cards.join("") +
      '<div class="hint">Волатильность — тертили ATR/цены внутри группы. При n &lt; 10 — «мало данных», выводы не делаются. Режим рынка показывается, если он записан в контексте сигнала.</div>';
  }

  /* --- routing --- */
  function parseRoute(hash) {
    var h = String(hash || "").replace(/^#/, "");
    if (!h || h === "/") return { name: "now", params: {} };
    var parts = h.replace(/^\/+/, "").split("/");
    var name = parts[0];
    if (name === "honesty") name = "check";
    if (name === "now" || name === "journal" || name === "trainer" || name === "check" || name === "risk" || name === "settings") {
      return { name: name, params: {} };
    }
    if (name === "instrument") {
      var sym = parts[1] ? decodeURIComponent(parts[1]).toUpperCase() : "";
      return { name: "instrument", params: { symbol: sym } };
    }
    return { name: "now", params: {}, unknown: name };
  }
  function routeHash(name, params) {
    if (name === "instrument") return "#/instrument/" + encodeURIComponent(String((params && params.symbol) || "").toUpperCase());
    return "#/" + name;
  }

  /* --- i18n --- */
  var I18N = {
    ru: {
      "app.title": "LIQUIDITY DESK",
      "nav.now": "Сейчас", "nav.instrument": "Инструмент", "nav.journal": "Журнал", "nav.trainer": "Тренажёр",
      "nav.check": "Проверка", "nav.risk": "Риск", "nav.settings": "Настройки",
      "btn.refresh": "Обновить", "btn.retry": "Повторить", "btn.save": "Сохранить",
      "btn.saving": "Сохранение…", "btn.openSettings": "Открыть настройки",
      "btn.resetFilters": "Сбросить фильтры", "btn.exportCsv": "Экспорт CSV",
      "btn.backNow": "← Сейчас", "btn.openJournal": "Весь журнал →",
      "kpi.sentinel": "Sentinel", "kpi.freshness": "Свежесть данных", "kpi.openRisk": "Открытый риск",
      "kpi.dailyPnl": "Дневной PnL", "kpi.nextEvent": "Следующее событие",
      "sentinel.alive": "жив", "sentinel.dead": "мёртв",
      "state.loading": "Загружаю снимок…", "state.saving": "Сохранение…",
      "status.watching": "наблюдение", "status.armed": "готовься", "status.triggered": "вход",
      "status.active": "в сделке", "status.closed_tp": "тейк", "status.closed_sl": "стоп",
      "status.closed_timeout": "истёк", "status.closed_invalidated": "отменён",
      "status.no_trade": "не торговать", "status.no_stats": "нет статистики",
      "status.preliminary": "предварительно", "status.stale": "устарело", "status.error": "ошибка данных"
    },
    en: {
      "app.title": "LIQUIDITY DESK",
      "nav.now": "Now", "nav.instrument": "Instrument", "nav.journal": "Journal", "nav.trainer": "Trainer",
      "nav.check": "Check", "nav.risk": "Risk", "nav.settings": "Settings",
      "btn.refresh": "Refresh", "btn.retry": "Retry", "btn.save": "Save",
      "btn.saving": "Saving…", "btn.openSettings": "Open settings",
      "btn.resetFilters": "Reset filters", "btn.exportCsv": "Export CSV",
      "btn.backNow": "← Now", "btn.openJournal": "Full journal →",
      "kpi.sentinel": "Sentinel", "kpi.freshness": "Data freshness", "kpi.openRisk": "Open risk",
      "kpi.dailyPnl": "Daily PnL", "kpi.nextEvent": "Next event",
      "sentinel.alive": "alive", "sentinel.dead": "dead",
      "state.loading": "Loading snapshot…", "state.saving": "Saving…",
      "status.watching": "watching", "status.armed": "prepare", "status.triggered": "entry",
      "status.active": "in trade", "status.closed_tp": "target hit", "status.closed_sl": "stopped",
      "status.closed_timeout": "expired", "status.closed_invalidated": "invalidated",
      "status.no_trade": "do not trade", "status.no_stats": "no stats",
      "status.preliminary": "preliminary", "status.stale": "stale", "status.error": "data error"
    }
  };
  LD.lang = "ru";
  LD.t = function (key, fallback) {
    var d = I18N[LD.lang] || I18N.ru;
    if (d[key] != null) return d[key];
    if (I18N.ru[key] != null) return I18N.ru[key];
    return fallback != null ? fallback : key;
  };
  LD.setLang = function (lang) {
    LD.lang = lang === "en" ? "en" : "ru";
    return LD.lang;
  };

  LD.esc = esc;
  LD.isNum = isNum;
  LD.num = num;
  LD.fmtNum = fmtNum;
  LD.fmtSigned = fmtSigned;
  LD.fmtPrice = fmtPrice;
  LD.fmtPct = fmtPct;
  LD.fmtRate = fmtRate;
  LD.fmtCI = fmtCI;
  LD.fmtRCI = fmtRCI;
  LD.fmtR = fmtR;
  LD.rTone = rTone;
  LD.rHtml = rHtml;
  LD.fmtUsd = fmtUsd;
  LD.fmtUsdAbs = fmtUsdAbs;
  LD.usdMapValues = usdMapValues;
  LD.usdMapText = usdMapText;
  LD.usdMapHtml = usdMapHtml;
  LD.usdConversionNote = usdConversionNote;
  LD.arrow = arrow;
  LD.fmtTimeMSK = fmtTimeMSK;
  LD.fmtTimeSecMSK = fmtTimeSecMSK;
  LD.fmtDateTimeMSK = fmtDateTimeMSK;
  LD.fmtDateMSK = fmtDateMSK;
  LD.fmtAge = fmtAge;
  LD.fmtShortAge = fmtShortAge;
  LD.fmtDuration = fmtDuration;
  LD.secondsUntil = secondsUntil;
  LD.untilText = untilText;
  LD.pairLabel = pairLabel;
  LD.instrumentClass = instrumentClass;
  LD.defaultPrecision = defaultPrecision;
  LD.precisionOf = precisionOf;
  LD.STATUS = STATUS;
  LD.CLOSED_STATUSES = CLOSED_STATUSES;
  LD.OPEN_STATUSES = OPEN_STATUSES;
  LD.ALL_STATUSES = ALL_STATUSES;
  LD.isClosedStatus = isClosedStatus;
  LD.statusLabel = statusLabel;
  LD.statusBadge = statusBadge;
  LD.signalDirection = signalDirection;
  LD.dirText = dirText;
  LD.dirGlyph = dirGlyph;
  LD.entryPrice = entryPrice;
  LD.stopPrice = stopPrice;
  LD.targetsOf = targetsOf;
  LD.signalRR = signalRR;
  LD.statsOf = statsOf;
  LD.signalVerdict = signalVerdict;
  LD.statsLine = statsLine;
  LD.verdictBadges = verdictBadges;
  LD.signalTitle = signalTitle;
  LD.targetSummary = targetSummary;
  LD.invalidationText = invalidationText;
  LD.maxSourceAge = maxSourceAge;
  LD.freshnessInfo = freshnessInfo;
  LD.isStaleNow = isStaleNow;
  LD.forwardStatus = forwardStatus;
  LD.sourceKey = sourceKey;
  LD.sourceLabel = sourceLabel;
  LD.sourceBadge = sourceBadge;
  LD.recordedBeforeOutcome = recordedBeforeOutcome;
  LD.verdictLabel = verdictLabel;
  LD.verdictBadge = verdictBadge;
  LD.trainingOf = trainingOf;
  LD.riskUsage = riskUsage;
  LD.positionSize = positionSize;
  LD.slicesHtml = slicesHtml;
  LD.slicesCard = slicesCard;
  LD.slicesListHtml = slicesListHtml;
  LD.parseRoute = parseRoute;
  LD.routeHash = routeHash;
  LD.I18N = I18N;
})();
