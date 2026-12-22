/* LIQUIDITY DESK — shared market strip (B2).
 *
 * Horizontal ribbon of the 10 instruments with 48-bar H1 sparkline, Δ24h,
 * holdout badge and live signal mark. Mounted into any element carrying
 * [data-ld-strip] (overview, chart, reviews, help). Screen keeps its own
 * table and calls the same visual tokens; values and contracts match B2.
 *
 * Uses /tokens.css variables only; injects no :root and no style rules.
 */
(function () {
  "use strict";

  var CLASS = {
    EURUSD: "fx", GBPUSD: "fx", AUDUSD: "fx", USDCHF: "fx",
    USDJPY: "jpy", EURJPY: "jpy", GBPJPY: "jpy",
    XAUUSD: "metal", DAX: "index", BTCUSD: "crypto"
  };
  var FILTERS = ["all", "fx", "jpy", "metal", "index", "crypto"];
  var CANDLE_URL = "/api/chart?symbol=";
  var CANDLE_QS = "&interval=1h&range_=1mo";
  var REFRESH_MS = 120000;
  var CANDLE_TTL_MS = 60000;
  var FALLBACK = {
    "screen.strip.title": "Инструменты",
    "screen.strip.aria": "Лента инструментов",
    "screen.badge.holdoutOk": "HOLDOUT OK",
    "screen.badge.overfitted": "ПЕРЕОБУЧЕН",
    "screen.badge.noData": "НЕТ ДАННЫХ",
    "screen.class.all": "ВСЕ", "screen.class.fx": "FX", "screen.class.jpy": "JPY",
    "screen.class.metal": "МЕТАЛЛ", "screen.class.index": "ИНДЕКС",
    "screen.class.crypto": "КРИПТА",
    "strip.hint": "48 H1 · Δ24Ч",
    "strip.empty": "нет данных",
    "screen.th.chg": "Δ24Ч",
    "tag.long": "ЛОНГ", "tag.short": "ШОРТ", "tag.wait": "ЖДАТЬ"
  };

  function t(key, vars) {
    try {
      if (window.LD_I18N && typeof window.LD_I18N.t === "function") {
        var v = window.LD_I18N.t(key, vars);
        if (v != null && v !== key) return v;
      }
    } catch (e) {}
    return FALLBACK[key] || key;
  }

  function esc(s) {
    return String(s == null ? "—" : s).replace(/[&<>"]/g, function (c) {
      return ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c];
    });
  }

  function num(v, d) {
    return typeof v === "number" && isFinite(v) ? v.toFixed(d == null ? 2 : d) : "—";
  }

  function pricePrecision(p) {
    var a = Math.abs(Number(p) || 0);
    if (a >= 1000) return 1;
    if (a >= 100) return 2;
    if (a >= 10) return 3;
    if (a >= 1) return 4;
    return 5;
  }

  function fmtPrice(p) {
    return typeof p === "number" && isFinite(p) ? p.toFixed(pricePrecision(p)) : "—";
  }

  function badgeFor(sym, state) {
    var ov = state.overview || {};
    var val = (ov.validation || {})[sym];
    var adv = ((ov.advice || {})[sym]) || {};
    if (!val || val.holdout_ok == null) {
      return { cls: "no-data", key: "screen.badge.noData" };
    }
    if (val.holdout_ok === true) {
      return { cls: "holdout-ok", key: "screen.badge.holdoutOk" };
    }
    if (val.holdout_ok === false) {
      var cellHasData = function (c) {
        return !!c && typeof c === "object" && (
          (typeof c.trades === "number" && c.trades > 0) ||
          (typeof c.exp === "number" && isFinite(c.exp))
        );
      };
      var hasBacktest = !!adv.backtest || cellHasData(val.dev) ||
        cellHasData(val.oos) || cellHasData(val.holdout);
      return hasBacktest
        ? { cls: "overfitted", key: "screen.badge.overfitted" }
        : { cls: "no-data", key: "screen.badge.noData" };
    }
    return { cls: "no-data", key: "screen.badge.noData" };
  }

  function metrics(sym, x, state) {
    var cs = (state.candles && state.candles[sym]) || [];
    x = x || {};
    var closes = [];
    for (var i = 0; i < cs.length; i++) {
      var c = Number(cs[i] && cs[i].close);
      if (isFinite(c)) closes.push(c);
    }
    var q = (state.quotes && state.quotes[sym]) || {};
    var live = typeof q.price === "number" ? q.price : x.price;
    var price = isFinite(live) ? live : (closes.length ? closes[closes.length - 1] : null);
    var chg = null;
    if (closes.length >= 25 && closes[closes.length - 25]) {
      chg = (closes[closes.length - 1] - closes[closes.length - 25]) /
        closes[closes.length - 25] * 100;
    }
    var trends = x.trends || {};
    var score = 0;
    ["trend_w1", "trend_d1", "trend_h4", "trend_h1"].forEach(function (k) {
      if (trends[k] === "bullish") score++;
      if (trends[k] === "bearish") score--;
    });
    var sig = x.engine_signal || x.bias || null;
    if (sig !== "buy" && sig !== "sell") sig = null;
    return { price: price, chg: chg, closes: closes, score: score, signal: sig, cs: cs };
  }

  function sparkline(closes, up, sym) {
    var tail = closes.slice(-48);
    if (tail.length < 2) return '<div class="ld-spark-empty" aria-hidden="true"></div>';
    var lo = Math.min.apply(null, tail), hi = Math.max.apply(null, tail);
    var w = 156, h = 42, pad = 4;
    var span = (hi - lo) || 1;
    var pts = tail.map(function (v, i) {
      var x = (i / (tail.length - 1)) * w;
      var y = h - pad - ((v - lo) / span) * (h - pad * 2);
      return x.toFixed(1) + "," + y.toFixed(1);
    });
    var line = pts.join(" ");
    var area = pts[0] + " " + pts.join(" ") + " " + w + "," + h + " 0," + h;
    var gid = "ldsg-" + String(sym || "s").replace(/[^A-Za-z0-9]/g, "") + "-" + (up ? "u" : "d");
    return '<svg class="spark ld-spark ' + (up ? "up" : "dn") + '" viewBox="0 0 ' + w + " " + h +
      '" preserveAspectRatio="none" role="img" aria-hidden="true">' +
      '<defs><linearGradient id="' + gid + '" x1="0" y1="0" x2="0" y2="1">' +
      '<stop offset="0%" stop-color="currentColor" stop-opacity=".28"/>' +
      '<stop offset="100%" stop-color="currentColor" stop-opacity="0"/>' +
      "</linearGradient></defs>" +
      '<polygon points="' + area + '" fill="url(#' + gid + ')"/>' +
      '<polyline points="' + line + '" fill="none" stroke="currentColor" stroke-width="1.5" ' +
      'stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>' +
      "</svg>";
  }

  function openSymbol(sym) {
    var s = String(sym || "").toUpperCase();
    if (!s) return;
    try {
      if (window.LD_SHELL && typeof window.LD_SHELL.focusSym === "function") {
        window.LD_SHELL.focusSym(s);
      }
    } catch (e) {}
    window.location.href = "/chart?symbol=" + encodeURIComponent(s);
  }

  function cardHtml(sym, state, activeSym) {
    var x = ((state.forecast && state.forecast.symbols) || {})[sym] || {};
    var m = metrics(sym, x, state);
    var chgCls = m.chg == null ? "mut" : (m.chg >= 0 ? "up" : "dn");
    var chgTxt = m.chg == null ? "—" : (m.chg >= 0 ? "+" : "") + num(m.chg, 2) + "%";
    var b = badgeFor(sym, state);
    var cls = CLASS[sym] || "fx";
    var sel = activeSym === sym ? " sel" : "";
    var trendTxt = m.score > 0 ? ("↑ +" + m.score) : m.score < 0 ? ("↓ " + m.score) : "→ 0";
    var trendCls = m.score > 0 ? "up" : m.score < 0 ? "dn" : "mut";
    var sigHtml = m.signal
      ? '<span class="ld-sig ' + (m.signal === "buy" ? "long" : "short") + '">' +
        esc(m.signal === "buy" ? t("tag.long") : t("tag.short")) + "</span>"
      : "";
    return '<article class="icard ld-icard' + sel + '" data-symbol="' + esc(sym) +
      '" tabindex="0" role="button" aria-label="' + esc(sym) + '">' +
      '<div class="iname"><span class="isym">' + esc(sym) + '</span>' +
      '<span class="cls">' + esc(String(t("screen.class." + cls)).toUpperCase()) + "</span></div>" +
      '<div class="iprice">' + esc(fmtPrice(m.price)) + "</div>" +
      '<div class="irow"><span class="ichg ' + chgCls + '">' + esc(t("screen.th.chg")) + " " + esc(chgTxt) + "</span>" +
      '<span class="itrend ' + trendCls + '">' + esc(trendTxt) + "</span></div>" +
      sparkline(m.closes, (m.chg == null ? 1 : m.chg) >= 0, sym) +
      '<div class="badges"><span class="badge ' + b.cls + '" data-badge="' + b.cls + '">' +
      esc(t(b.key)) + "</span>" + sigHtml + "</div></article>";
  }

  function render(host, state) {
    var prev = host.querySelector ? host.querySelector(".ld-strip-cards") : null;
    var prevScroll = prev && typeof prev.scrollLeft === "number" ? prev.scrollLeft : 0;
    var syms = state.symbols.filter(function (s) {
      return state.filter === "all" || (CLASS[s] || "fx") === state.filter;
    });
    var active = state.activeSym || "";
    var chips = FILTERS.map(function (c) {
      return '<button type="button" class="ld-strip-chip' + (state.filter === c ? " on" : "") +
        '" data-c="' + c + '" aria-pressed="' + (state.filter === c ? "true" : "false") + '">' +
        esc(t("screen.class." + c)) + "</button>";
    }).join("");
    var cards = syms.length
      ? syms.map(function (s) { return cardHtml(s, state, active); }).join("")
      : '<div class="ld-strip-empty">' + esc(t("strip.empty")) + "</div>";
    var nextHtml =
      '<div class="ld-strip-head">' +
        '<div class="ld-strip-title">' + esc(t("screen.strip.title")) +
          ' <span class="sub">' + esc(t("strip.hint")) + "</span></div>" +
        '<div class="ld-strip-filters" role="group" aria-label="' + esc(t("screen.strip.title")) + '">' +
          chips + "</div>" +
      "</div>" +
      '<section class="strip ld-strip-cards" aria-label="' + esc(t("screen.strip.aria")) + '">' +
        cards + "</section>";
    if (state.lastHtml === nextHtml) return;
    state.lastHtml = nextHtml;
    host.innerHTML = nextHtml;
    if (prevScroll) {
      var nextCards = host.querySelector ? host.querySelector(".ld-strip-cards") : null;
      if (nextCards) nextCards.scrollLeft = prevScroll;
    }
    var cardEls = host.querySelectorAll("[data-symbol]");
    Array.prototype.forEach.call(cardEls, function (card) {
      card.onclick = function () { openSymbol(card.getAttribute("data-symbol")); };
      card.onkeydown = function (e) {
        if (e && (e.key === "Enter" || e.key === " ")) {
          if (e.preventDefault) e.preventDefault();
          openSymbol(card.getAttribute("data-symbol"));
        }
      };
    });
    var chipEls = host.querySelectorAll(".ld-strip-chip");
    Array.prototype.forEach.call(chipEls, function (chip) {
      chip.onclick = function () {
        state.filter = chip.getAttribute("data-c") || "all";
        render(host, state);
      };
    });
  }

  function fetchJson(url) {
    return fetch(url, { cache: "no-store" }).then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    });
  }

  function loadCandles(syms, host, state, force) {
    var now = Date.now();
    var queue = syms.filter(function (s) {
      var c = state.candles[s];
      return !c || force || (now - (state.candleAt[s] || 0)) > CANDLE_TTL_MS;
    });
    state.loading = queue.length;
    function worker() {
      if (!queue.length) return Promise.resolve();
      var s = queue.shift();
      return fetchJson(CANDLE_URL + encodeURIComponent(s) + CANDLE_QS).then(function (j) {
        state.candles[s] = j.candles || [];
        state.candleAt[s] = Date.now();
      }).catch(function () {
        state.candles[s] = state.candles[s] || [];
      }).then(function () {
        state.loading--;
        return worker();
      });
    }
    var workers = [];
    for (var i = 0; i < 4; i++) workers.push(worker());
    return Promise.all(workers).then(function () {
      state.loading = 0;
      render(host, state);
    });
  }

  function load(host, state, force) {
    return Promise.all([
      fetchJson("/api/overview").catch(function () { return null; }),
      fetchJson("/api/assistant-forecast/latest").catch(function () { return null; }),
      fetchJson("/api/market/quotes").catch(function () { return { quotes: {} }; })
    ]).then(function (res) {
      var ov = res[0], fc = res[1], q = res[2] || {};
      state.overview = ov;
      state.forecast = fc;
      state.quotes = q.quotes || {};
      var seen = {}, syms = [];
      function add(s) { if (s && !seen[s]) { seen[s] = true; syms.push(s); } }
      if (ov && Array.isArray(ov.symbols)) ov.symbols.forEach(add);
      if (fc && fc.symbols) Object.keys(fc.symbols).forEach(add);
      if (!syms.length) {
        Object.keys(CLASS).forEach(add);
      }
      state.symbols = syms;
      render(host, state);
      return loadCandles(syms, host, state, !!force);
    }).catch(function () {
      state.lastHtml = null;
      host.innerHTML = '<div class="ld-strip-empty">' + esc(t("strip.empty")) + "</div>";
    });
  }

  function mount(host) {
    if (!host || host.__ldStrip) return host && host.__ldStripState;
    host.__ldStrip = true;
    var active = "";
    try {
      active = (new URLSearchParams(window.location.search).get("symbol") || "").toUpperCase();
    } catch (e) {}
    if (!active) {
      var attr = host.getAttribute("data-active-symbol");
      if (attr) active = String(attr).toUpperCase();
    }
    var state = {
      overview: null, forecast: null, quotes: {}, candles: {}, candleAt: {},
      symbols: [], filter: "all", activeSym: active, loading: 0, lastHtml: null
    };
    host.innerHTML = '<div class="ld-strip-head"><div class="ld-strip-title">' +
      esc(t("screen.strip.title")) + '</div></div>' +
      '<div class="ld-strip-cards ld-strip-skeleton" aria-hidden="true">' +
      Array(7).join('<div class="icard ld-icard ld-icard-skel"></div>') + "</div>";
    load(host, state, false);
    document.addEventListener("ld:lang", function () { render(host, state); });
    document.addEventListener("ld:focus-symbol", function (e) {
      var s = e && e.detail && e.detail.symbol;
      if (s) { state.activeSym = String(s).toUpperCase(); render(host, state); }
    });
    if (!document.__ldStripTimer) {
      document.__ldStripTimer = setInterval(function () {
        if (document.hidden) return;
        Array.prototype.forEach.call(document.querySelectorAll("[data-ld-strip]"), function (el) {
          if (el.__ldStripState) load(el, el.__ldStripState, true);
        });
      }, REFRESH_MS);
    }
    host.__ldStripState = state;
    return state;
  }

  function mountAll() {
    var hosts = document.querySelectorAll("[data-ld-strip]");
    Array.prototype.forEach.call(hosts, mount);
  }

  window.LD_STRIP = { mount: mount, mountAll: mountAll };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mountAll);
  } else {
    mountAll();
  }
})();
