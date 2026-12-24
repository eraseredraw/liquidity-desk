# TRADINGVIEW INTEGRATION REPORT

**Дата:** 2026-12-24  
**Budget:** `$0`. Цель — TradingView-oriented charting без зависимости движка от
TradingView и без платных/недоступных библиотек.

## 1. Verified licensing and availability

- **TradingView Lightweight Charts** is the only assumed foundation.
- Official repository license (master, fetched 2026-12-24) is **Apache License
  2.0**, copyright 2023 TradingView, Inc. Redistribution/modification is allowed
  under Apache-2.0 terms including preserving license/notices.
- Current vendored file in repo is `web/vendor_lwc.js`, header:
  `TradingView Lightweight ChartsT v4.2.3`, copyright `2025 TradingView, Inc.`
- **Advanced Charts / Trading Platform** are private/licensed products and are
  **not assumed available**. No repo license, no paid access, no undocumented
  endpoint, no widget scraping.
- **TradingView widgets are not a market data API**; current project does not
  use widget data as price source.

## 2. Current implementation

### Local vendor

- `web/vendor_lwc.js` v4.2.3 served locally at
  `/vendor/lightweight-charts.js` (`webui.py`).
- `web/chart.html:127` and `web/desk.html:117` load it locally.
- `web/chart.html:488-505` uses `LightweightCharts.createChart`, candlestick,
  price lines, markers; `web/chart.html:516` `setData`, `:571` `setMarkers`.

### External CDN usage

- `web/index.html:8` loads `lightweight-charts@4.2.0` from unpkg.
- `web/dashboard.html:618` also loads unpkg with fallback behavior.
- This contradicts zero-network/offline chart ideal and duplicates delivery.

### Pages

- `/chart` is the most complete instrument page (candles, levels, markers,
  entry/SL/TP, events).
- `/` (`desk_v2.html`) is decision-first, not full chart workspace.
- `/tv` (`web/tradingview.html`) is misnamed: it is a market watch dashboard with
  a snapshot image, not TradingView integration.
- `/classic` legacy dashboard has chart code and forecast chart, but is legacy.

## 3. Charting objectives vs current

| Objective | Current status |
|---|---|
| Candlestick chart | yes in chart/desk/dashboard/index |
| Volume | basic OHLC/summary; not full volume series chart on all pages |
| Crosshair | Lightweight Charts default/used |
| Zoom/scroll | yes |
| Timeframe switching | yes on chart pages |
| Instrument switching | yes |
| Price scales | yes |
| Current price line | partial |
| Historical navigation | partial |
| Responsive layout | yes |
| Persistent chart preferences | partial/local |
| Data source indicator | health/strip exposes source, but chart panel not always displays provider per bar |
| Data freshness indicator | strip/health yes; chart-specific freshness partial |
| Signal-to-chart navigation | partial: markers/entry history; no universal signal-id deep link |
| Trade history chart context | partial |

## 4. Liquidity Desk overlays

Current overlays are mostly lines/markers, not fully analytical objects:

- entry/SL/TP price lines (`chart.html:526`);
- projection/indicator level lines;
- alert/desk/journal markers;
- zones as text/tables.

Missing or not fully implemented chart overlays:

- Fair Value Gaps;
- Order Blocks;
- BOS/CHoCH as objects;
- Liquidity pools as rectangles/zones;
- Equal highs/lows;
- Swing high/low labels;
- premium/discount zones;
- traceable overlay provenance (timestamp/timeframe/method/object id).

The calculation base exists partially in `strategy.py` (swings, liquidity,
zones, fib, trendlines), `strategy_research.py` (regimes) and
`research/patterns.py`, but no shared chart overlay serializer exists.

## 5. Adapter boundary target

Current chart pages fetch APIs and manipulate LightweightCharts directly.
Target boundary:

```
Trading Core (signals, analysis, paper)
        ↓
Chart Data Contract API
   ├─ candles + provenance
   ├─ analytical overlays
   ├─ markers/signals
   └─ preferences/events
        ↓
Chart Adapter
   ├─ Lightweight Charts Adapter (current)
   └─ future replacement adapter
        ↓
UI page
```

Adapter responsibilities:

1. map normalized candle records to chart library format;
2. render/serialize overlays with IDs, time, timeframe, source, method;
3. expose selection events (`symbol`, `timeframe`, `timestamp`, `signal_id`);
4. persist preferences in local storage;
5. show source/freshness/staleness;
6. never call provider-specific or widget APIs directly from core.

## 6. Zero-budget integration design

1. Keep vendored Apache-2.0 Lightweight Charts as the official base.
2. Remove external unpkg CDN from `index.html`/`dashboard.html` or replace with
   local vendor to avoid third-party network dependency.
3. Create `web/js/chart_adapter.js` (or shared module) between page logic and
   `LightweightCharts`.
4. Add overlay serializer API, e.g. `/api/chart/overlays?symbol=...&interval=...`
   returning:
   - `object_id`, `type`, `time`, `end_time`, `price`, `method`,
     `source_snapshot_id`, `symbol`, `timeframe`.
5. Link markers to `signal_id`/`record_id` so signal selection can:
   - select instrument/timeframe;
   - navigate timestamp;
   - render entry/SL/TP;
   - show rationale/agent assessment/risk warnings.
6. Preserve existing page behavior; migrate pages incrementally behind adapter.

## 7. Constraints

- No paid TradingView product is required for current scope.
- No widget scraping and no undocumented endpoints.
- Free market data limitations remain: no guaranteed real-time bid/ask, no tick
  history; charts must clearly label delayed/historical/simulated data.
- TradingView logo/attribution requirements from Lightweight Charts v4/v5 must
  be preserved if the default attribution is used.
