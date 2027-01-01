/* liquidity-desk SPA — lightweight-charts mounting (vendored /vendor_lwc.js). */
(function () {
  var root = typeof window !== "undefined" ? window : globalThis;
  var LD = (root.LD = root.LD || {});

  var FALLBACK = {
    bg: "#0e161a", text: "#9fb3b8", grid: "#16242a", border: "#1d3038",
    dom: "#4cc9f0", good: "#3ddc84", short: "#ff3b30", mut: "#9fb3b8", acc: "#ffb703", surface2: "#132026"
  };
  function cssVar(name, fb) {
    try {
      var v = getComputedStyle(document.documentElement).getPropertyValue(name);
      v = v ? String(v).trim() : "";
      return v || fb;
    } catch (e) { return fb; }
  }
  function palette() {
    return {
      bg: cssVar("--chart-bg", FALLBACK.bg),
      text: cssVar("--chart-text", FALLBACK.text),
      grid: cssVar("--chart-grid", FALLBACK.grid),
      border: cssVar("--chart-border", FALLBACK.border),
      dom: cssVar("--dom", FALLBACK.dom),
      good: cssVar("--good", FALLBACK.good),
      short: cssVar("--short", FALLBACK.short),
      mut: cssVar("--mut", FALLBACK.mut),
      acc: cssVar("--acc", FALLBACK.acc)
    };
  }
  function rgba(hex, alpha) {
    var h = String(hex || "").replace("#", "");
    if (h.length === 3) h = h[0] + h[0] + h[1] + h[1] + h[2] + h[2];
    if (h.length !== 6 || !/^[0-9a-fA-F]{6}$/.test(h)) return "rgba(159,179,184," + alpha + ")";
    var r = parseInt(h.slice(0, 2), 16), g = parseInt(h.slice(2, 4), 16), b = parseInt(h.slice(4, 6), 16);
    return "rgba(" + r + "," + g + "," + b + "," + alpha + ")";
  }

  function mount(container, model) {
    if (!container) return { ok: false, error: "контейнер графика не найден" };
    var LWC = root.LightweightCharts;
    if (!LWC || typeof LWC.createChart !== "function") {
      return { ok: false, error: "библиотека графика не загружена (/vendor_lwc.js)" };
    }
    if (!model || !Array.isArray(model.bars) || !model.bars.length) {
      return { ok: false, error: "нет баров" };
    }
    var C = palette();
    var chart = null;
    try {
      chart = LWC.createChart(container, {
        width: container.clientWidth || 600,
        height: Math.max(300, container.clientHeight || 420),
        layout: {
          background: { type: LWC.ColorType ? LWC.ColorType.Solid : "solid", color: C.bg },
          textColor: C.text, fontFamily: "Inter, system-ui, sans-serif", fontSize: 12
        },
        grid: { vertLines: { color: C.grid }, horzLines: { color: C.grid } },
        rightPriceScale: { borderColor: C.border, scaleMargins: { top: 0.08, bottom: 0.22 } },
        timeScale: { borderColor: C.border, timeVisible: true, secondsVisible: false, rightOffset: 4 },
        crosshair: { mode: 0 },
        handleScroll: true, handleScale: true,
        localization: { locale: "ru-RU" }
      });
      var pr = model.precision != null ? model.precision : 2;
      var linePrices = (model.lines || []).map(function (l) { return l.price; }).filter(function (p) { return isFinite(p); });
      var candles = chart.addCandlestickSeries({
        upColor: C.good, downColor: C.short, borderUpColor: C.good, borderDownColor: C.short,
        wickUpColor: C.good, wickDownColor: C.short,
        priceFormat: { type: "price", precision: pr, minMove: Math.pow(10, -pr) },
        autoscaleInfoProvider: function (original) {
          var res = original();
          if (!res || !res.priceRange || !linePrices.length) return res;
          var min = res.priceRange.minValue, max = res.priceRange.maxValue;
          for (var i = 0; i < linePrices.length; i++) {
            if (linePrices[i] < min) min = linePrices[i];
            if (linePrices[i] > max) max = linePrices[i];
          }
          return { priceRange: { minValue: min, maxValue: max } };
        }
      });
      candles.setData(model.bars.map(function (b) {
        return { time: b.time, open: b.open, high: b.high, low: b.low, close: b.close };
      }));
      if (typeof chart.addHistogramSeries === "function") {
        var volBars = model.bars.filter(function (b) { return b.volume !== null && b.volume !== undefined; });
        if (volBars.length) {
          var vol = chart.addHistogramSeries({
            priceFormat: { type: "volume" }, priceScaleId: "vol", lastValueVisible: false, priceLineVisible: false
          });
          try { chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } }); } catch (e) {}
          vol.setData(volBars.map(function (b) {
            var up = b.close >= b.open;
            return { time: b.time, value: b.volume, color: rgba(up ? C.good : C.short, 0.3) };
          }));
        }
      }
      var lineTone = { dom: C.dom, short: C.short, good: C.good, mut: C.mut, acc: C.acc };
      (model.lines || []).forEach(function (l) {
        if (!isFinite(l.price)) return;
        try {
          candles.createPriceLine({
            price: l.price,
            color: lineTone[l.tone] || C.mut,
            lineWidth: l.dashed ? 2 : 1,
            lineStyle: l.dashed ? (LWC.LineStyle ? LWC.LineStyle.Dashed : 2) : (LWC.LineStyle ? LWC.LineStyle.Solid : 0),
            axisLabelVisible: true,
            title: l.title || ""
          });
        } catch (e) {}
      });
      var markerTone = { good: C.good, short: C.short, mut: C.mut, dom: C.dom };
      var markers = (model.markers || []).map(function (m) {
        return {
          time: m.time, position: m.position, shape: m.shape,
          color: markerTone[m.tone] || C.mut, text: m.text
        };
      });
      if (markers.length && typeof candles.setMarkers === "function") candles.setMarkers(markers);
      chart.timeScale().fitContent();

      var readout = document.createElement("div");
      readout.className = "ld-chart-readout";
      container.appendChild(readout);
      if (typeof chart.subscribeCrosshairMove === "function") {
        chart.subscribeCrosshairMove(function (param) {
          if (!param || !param.time || !param.seriesData) {
            readout.textContent = "";
            return;
          }
          var d = param.seriesData.get ? param.seriesData.get(candles) : null;
          if (!d) { readout.textContent = ""; return; }
          var v = model.bars.filter(function (b) { return b.time === param.time; })[0];
          readout.textContent = LD.fmtDateTimeMSK(new Date(param.time * 1000).toISOString()) + " · O " +
            LD.fmtPrice(d.open, pr) + " H " + LD.fmtPrice(d.high, pr) + " L " + LD.fmtPrice(d.low, pr) +
            " C " + LD.fmtPrice(d.close, pr) + (v && v.volume !== null ? " · V " + LD.fmtNum(v.volume, 0) : "");
        });
      }
      var ro = null;
      if (typeof ResizeObserver !== "undefined") {
        ro = new ResizeObserver(function () {
          if (!chart) return;
          try {
            chart.applyOptions({ width: container.clientWidth || 600, height: Math.max(300, container.clientHeight || 420) });
          } catch (e) {}
        });
        ro.observe(container);
      }
      return {
        ok: true,
        destroy: function () {
          try { if (ro) ro.disconnect(); } catch (e) {}
          try { chart.remove(); } catch (e) {}
          chart = null;
        }
      };
    } catch (e) {
      try { if (chart) chart.remove(); } catch (e2) {}
      return { ok: false, error: (e && e.message) ? e.message : "ошибка отрисовки графика" };
    }
  }


  function mountTrainer(container, model) {
    if (!container) return { ok: false, error: "контейнер графика не найден" };
    var LWC = root.LightweightCharts;
    if (!LWC || typeof LWC.createChart !== "function") {
      return { ok: false, error: "библиотека графика не загружена (/vendor_lwc.js)" };
    }
    if (!model || !Array.isArray(model.bars) || !model.bars.length) {
      return { ok: false, error: "нет видимых баров" };
    }
    var C = palette();
    var chart = null, candles = null, vol = null, lines = [], ro = null;
    var barsByTime = {};
    (model.bars || []).forEach(function (b) { barsByTime[b.time] = b; });
    try {
      chart = LWC.createChart(container, {
        width: container.clientWidth || 600,
        height: Math.max(300, container.clientHeight || 420),
        layout: {
          background: { type: LWC.ColorType ? LWC.ColorType.Solid : "solid", color: C.bg },
          textColor: C.text, fontFamily: "Inter, system-ui, sans-serif", fontSize: 12
        },
        grid: { vertLines: { color: C.grid }, horzLines: { color: C.grid } },
        rightPriceScale: { borderColor: C.border, scaleMargins: { top: 0.08, bottom: 0.22 } },
        timeScale: { borderColor: C.border, timeVisible: true, secondsVisible: false, rightOffset: 4 },
        crosshair: { mode: 0 },
        handleScroll: true, handleScale: true,
        localization: { locale: "ru-RU" }
      });
      var pr = model.precision != null ? model.precision : 2;
      var linePrices = (model.lines || []).map(function (l) { return l.price; }).filter(function (p) { return isFinite(p); });
      candles = chart.addCandlestickSeries({
        upColor: C.good, downColor: C.short, borderUpColor: C.good, borderDownColor: C.short,
        wickUpColor: C.good, wickDownColor: C.short,
        priceFormat: { type: "price", precision: pr, minMove: Math.pow(10, -pr) },
        autoscaleInfoProvider: function (original) {
          var res = original();
          if (!res || !res.priceRange || !linePrices.length) return res;
          var min = res.priceRange.minValue, max = res.priceRange.maxValue;
          for (var i = 0; i < linePrices.length; i++) {
            if (linePrices[i] < min) min = linePrices[i];
            if (linePrices[i] > max) max = linePrices[i];
          }
          return { priceRange: { minValue: min, maxValue: max } };
        }
      });
      candles.setData(model.bars.map(function (b) {
        return { time: b.time, open: b.open, high: b.high, low: b.low, close: b.close };
      }));
      var volBars = model.bars.filter(function (b) { return b.volume !== null && b.volume !== undefined; });
      if (volBars.length && typeof chart.addHistogramSeries === "function") {
        vol = chart.addHistogramSeries({
          priceFormat: { type: "volume" }, priceScaleId: "vol", lastValueVisible: false, priceLineVisible: false
        });
        try { chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } }); } catch (e) {}
        vol.setData(volBars.map(function (b) {
          return { time: b.time, value: b.volume, color: rgba(b.close >= b.open ? C.good : C.short, 0.3) };
        }));
      }
      var lineTone = { dom: C.dom, short: C.short, good: C.good, mut: C.mut, acc: C.acc };
      function applyLines(list) {
        lines.forEach(function (l) { try { candles.removePriceLine(l); } catch (e) {} });
        lines = [];
        (list || []).forEach(function (l) {
          if (!isFinite(l.price)) return;
          try {
            lines.push(candles.createPriceLine({
              price: l.price,
              color: lineTone[l.tone] || C.mut,
              lineWidth: l.dashed ? 2 : 1,
              lineStyle: l.dashed ? (LWC.LineStyle ? LWC.LineStyle.Dashed : 2) : (LWC.LineStyle ? LWC.LineStyle.Solid : 0),
              axisLabelVisible: true,
              title: l.title || ""
            }));
          } catch (e) {}
        });
      }
      applyLines(model.lines);
      var markerTone = { good: C.good, short: C.short, mut: C.mut, dom: C.dom, acc: C.acc };
      function applyMarkers(list) {
        if (typeof candles.setMarkers !== "function") return;
        try {
          candles.setMarkers((list || []).map(function (m) {
            return { time: m.time, position: m.position, shape: m.shape, color: markerTone[m.tone] || C.mut, text: m.text };
          }));
        } catch (e) {}
      }
      applyMarkers(model.markers);
      chart.timeScale().fitContent();

      var readout = document.createElement("div");
      readout.className = "ld-chart-readout";
      container.appendChild(readout);
      if (typeof chart.subscribeCrosshairMove === "function") {
        chart.subscribeCrosshairMove(function (param) {
          if (!param || !param.time) { readout.textContent = ""; return; }
          var b = barsByTime[param.time];
          if (!b) { readout.textContent = ""; return; }
          readout.textContent = LD.fmtDateTimeMSK(new Date(param.time * 1000).toISOString()) + " MSK · O " +
            LD.fmtPrice(b.open, pr) + " H " + LD.fmtPrice(b.high, pr) + " L " + LD.fmtPrice(b.low, pr) +
            " C " + LD.fmtPrice(b.close, pr) + (b.volume !== null && b.volume !== undefined ? " · V " + LD.fmtNum(b.volume, 0) : "");
        });
      }
      if (typeof ResizeObserver !== "undefined") {
        ro = new ResizeObserver(function () {
          if (!chart) return;
          try {
            chart.applyOptions({ width: container.clientWidth || 600, height: Math.max(300, container.clientHeight || 420) });
          } catch (e) {}
        });
        ro.observe(container);
      }
      return {
        ok: true,
        updateBar: function (bar) {
          if (!chart || !bar) return;
          var t = typeof bar.time === "number" ? bar.time : Math.floor(Date.parse(bar.time) / 1000);
          var o = Number(bar.open), h = Number(bar.high), l = Number(bar.low), c = Number(bar.close);
          if (!isFinite(t) || !isFinite(o) || !isFinite(h) || !isFinite(l) || !isFinite(c)) return;
          barsByTime[t] = { time: t, open: o, high: h, low: l, close: c, volume: bar.volume !== null && bar.volume !== undefined && isFinite(Number(bar.volume)) ? Number(bar.volume) : null };
          try { candles.update({ time: t, open: o, high: h, low: l, close: c }); } catch (e) {}
          if (vol && barsByTime[t].volume !== null && barsByTime[t].volume > 0) {
            try { vol.update({ time: t, value: barsByTime[t].volume, color: rgba(c >= o ? C.good : C.short, 0.3) }); } catch (e) {}
          }
          try { chart.timeScale().scrollToRealTime(); } catch (e) {}
        },
        setLines: applyLines,
        setMarkers: applyMarkers,
        destroy: function () {
          try { if (ro) ro.disconnect(); } catch (e) {}
          try { chart.remove(); } catch (e) {}
          chart = null;
        }
      };
    } catch (e) {
      try { if (chart) chart.remove(); } catch (e2) {}
      return { ok: false, error: (e && e.message) ? e.message : "ошибка отрисовки графика" };
    }
  }

  LD.chart = { mount: mount, mountTrainer: mountTrainer, palette: palette, rgba: rgba };
})();
