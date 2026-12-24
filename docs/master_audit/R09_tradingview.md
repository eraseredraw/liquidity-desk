# REPORT 9 — TRADINGVIEW INTEGRATION

**Полные версии (только что выполненный аудит, HEAD `4707912`):**
[`docs/TRADINGVIEW_INTEGRATION_AUDIT.md`](../TRADINGVIEW_INTEGRATION_AUDIT.md) +
[`docs/TRADINGVIEW_FEATURE_MATRIX.md`](../TRADINGVIEW_FEATURE_MATRIX.md).

## Ключевые обновлённые факты (свежее предыдущего аудита)

1. **`/tv` больше не обслуживает `tradingview.html`**: маршрут вернул
   `RedirectResponse("/", 307)` (`webui.py:485-488`). Файл `web/tradingview.html`
   — **осиротевший** (маршрут удалён, файл остался). Ваш ревьюер видел
   устаревшую информацию: legacy-страница уже выведена, интеграционная точка —
   `/chart`.
2. Вендорная версия подтверждена: **v4.2.3** (локальный vendor, Apache-2.0);
   актуальная официальная — **v5.4** (breaking: `addSeries`, `createSeriesMarkers`).
3. Оценка готовности к роли аналитического центра: **47.2%**
   (методика: 71 фича, взвешенная матрица, IMPLEMENTED только по коду).

## Классификация возможностей (по требованию Part IV)

| Возможность | Классификация |
|---|---|
| Candlesticks, crosshair, zoom/pan, autoscale, responsive | **Implemented** |
| Entry/SL/TP + зоны + маркеры + explain-popover + история | **Implemented** |
| Timeframe selection | **Partially** (`/api/chart` 15m/30m/1h/4h/1d; chart.html жёстко 1h) |
| Historical data | **Implemented** (5d…1y) |
| Volume, OHLC-legend, indicator-серии, layers | **Missing** |
| EMA/ATR/RSI | **Partially** (backend есть; на график не выводятся) |
| SMA/VWAP/MACD/BB/OBV/ADX | **Missing** (backend 0 упоминаний) |
| Liquidity zones/S&R/swings/BOS | **Implemented** (backend) / как price lines в UI |
| Order blocks, FVG, CHoCH, EQH, premium/discount, inducement, sweeps, displacement, imbalance | **Missing в backend** (grep 0 файлов) → рисовать запрещено |
| Live signals, paper visualization | **Missing/Partially** (ad-hoc; adapter отсутствует) |
| Historical trade markers | **Implemented** (entry-markers ≤120) |
| Multi-TF context, alerts | **Partially** |
| Drawing tools | **Missing** (реализуемо через lwc-toolkit) |
| Not technically justified | TV Terminal-фичи (встроенный drawing UI, platform widgets) — Free-stack не требует |
| Blocked by data | intrabar/bid-ask картинка (нет данных), 30m не-Yahoo, GBPJPY/DAX (нет провайдера) |

## Consistency chart↔engine

Проверено: единый путь данных (провайдеры → `/api/chart`), единая аналитика
(`strategy.py`), paper-статусы из `/api/paper`. Разрыв: provenance envelope
обрезается в `/api/chart`; marker-контракт неформализован; 8 ad-hoc API на
страницу.

## Phased plan (не disruptive для существующих страниц)

**TV-0** adapter foundation (provenance в /api/chart, kill CDN-дубль,
marker-контракт) → **TV-1** context API + TF-кнопки + безопасный агрегатор →
**TV-2** indicator-service (общий с ядром) → **TV-3** SMC overlay layer
(только по мере появления backend-алгоритмов, provenance-gate) → **TV-4**
signals & paper on chart → **TV-5** v5 upgrade (breaking, отдельный этап) →
**TV-6** workspace UI + drawing tools. Ворота: не смещать очередь
NEXT_STAGE_IMPLEMENTATION_PLAN (measured costs → market gaps → venue specs →
signal registry → shadow mode).

## Licensing

Apache-2.0 подтверждено (GitHub master LICENSE, fetched 2026-12-24);
требование NOTICE + link на tradingview.com; `attributionLogo` в v5
удовлетворяет. Advanced Charts/Trading Platform — платные, не предполагаются.
Виджеты — не источник данных. Pine Script — не dependency (решение сохранено).
