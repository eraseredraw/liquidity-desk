# TRADINGVIEW INTEGRATION AUDIT

**Дата:** 2026-12-24  
**Режим:** READ-ONLY AUDIT (код не изменялся, commit/push не выполнялись).  
**Источники:** фактический код ветки `main` (HEAD `403a37d`), официальные
документы TradingView Lightweight Charts (GitHub master + docs v5.4, проверено
2026-12-24), локальный vendor-файл.

---

## A. Executive Summary

- Текущая интеграция — **работающий, но одиночный (single-series) слой**:
  свечи + price lines + markers + один SVG-overlay поверх. Оценка готовности к
  роли «аналитического центра» — **47.2%** (методика и расчёт — раздел O и
  `TRADINGVIEW_FEATURE_MATRIX.md`).
- Сильные стороны: локальный vendor без CDN в основных страницах, честная
  attribution provenance данных на backend (`fetch()` envelope), готовый
  контракт маркеров с explain-on-select (popover), уже работающая связка
  verdict-review/entry-markers/paper-snapshot, fail-closed финальность H1-баров.
- Главные пробелы: нет volume/indicator-серий, нет слоя overlays (SMC-объекты
  как прямоугольники/зоны), timeframe-переключение отсутствует на главной
  странице графика, нет Signal-adapter (данные тянутся ad-hoc из 8 API), нет
  связки с paper-позициями, SMC-алгоритмы FVG/OB/CHoCH/EQH/premium-discount
  **отсутствуют в backend целиком** (grep = 0 файлов) — рисовать их сейчас
  запрещено принципом «no fake analytics».
- Версия: vendored **v4.2.3** (API v4: `addCandlestickSeries`,
  `series.setMarkers`). Актуальная официальная — **v5.4** (`addSeries(Type)`,
  `createSeriesMarkers`, panes, plugin typings). Обновление возможно, но это
  breaking-change для всех 4 страниц — отдельный этап, не «пока трогаем».
- Вывод: **полноценный аналитический терминал на бесплатном Lightweight Charts
  достижим** без Premium и без переписывания ядра (честные ограничения —
  раздел N).

---

## B. Existing Implementation

### B.1 Использование Lightweight Charts (все страницы)

| Страница | Vendor | API-поколение | Timeframe | Что рисует | Обновление |
|---|---|---|---|---|---|
| `web/chart.html` (642 строки) | локальный `/vendor/lightweight-charts.js` **v4.2.3** | v4 (`addCandlestickSeries`, `setMarkers`) | **жёстко `1h`, range 2mo** (строка 604) | свечи; price lines: ЗОНА/ВХОД/СТОП/ЦЕЛЬ/УСЛ/СЕЙЧАС (525–532); markers: simulated entry (539–550), архив/реплей ≤120 (551–566), alert/desk events (567–569); popover с provenance (432–455); projection SVG-overlay (307–337); история verdict-reviews (577–586) | **нет** (one-shot load) |
| `web/desk.html` (legacy desk) | локальный v4.2.3 | v4 | H1 | свечи; price lines; «почему»-объяснение plain words; архив-статистика hit/miss | polling 60 s (строка 441) |
| `web/index.html` (standalone) | **unpkg CDN 4.2.0** (строка 8) | v4 | selector + tabs | только свечи | polling 60 s |
| `web/dashboard.html` (classic) | **unpkg CDN 4.2.0** + честный fail-fallback (1310–1316) | v4 | RANGES map 15m/1h/4h/1d | свечи + /api/analysis + archive markers | по действию |
| `web/vendor_lwc.js` | v4.2.3, header «TradingView Lightweight Charts v4.2.3, Copyright 2025 TradingView, Inc.» | — | — | отдаётся как `/vendor/lightweight-charts.js` | — |

### B.2 Backend-эндпойнты, питающие график

| Endpoint | Что отдаёт | Используют |
|---|---|---|
| `/api/chart` (`webui.py:622–636`) | `{symbol, interval, candles[]}`; `CHART_INTERVALS = (15m, 30m, 1h, 4h, 1d)`, `CHART_RANGES = (5d…1y)`; disk+memory cache с `fetched_at/provider/source_symbol/instrument_fidelity`; **provenance envelope до UI не доходит** — маршрут его обрезает | chart, dashboard, index |
| `/api/verdict-review(s)` | тезис (entry/sl/tp), зоны с probability, факты горизонта, rationale | chart |
| `/api/entry-markers?source=all` | journal/replay/alert/desk маркеры (limit 120) | chart, dashboard |
| `/api/projection`, `/api/indicator`, `/api/alerts`, `/api/desk/events`, `/api/paper` | условные входы; компоненты; алерты; события; позиции | chart (projection), desk (индиректно) |
| `/api/analysis` | полный analyze_symbol (уровни, тренды, mtf, fib, tline) | dashboard |

### B.3 Backend-расчёты, потенциально пригодные для overlays

- **Есть:** liquidity pools (`strategy.py`), swings/свинг-структура, fib,
  MTF-уровни (`mtf_levels`), trendlines (`research/trendlines.py`), зоны
  setups (`setups.build_swing_zones`), BOS (M5 `strategy.m5_break_of_structure`,
  `reversal_lab.rule_swing_bos`, `m5_sniper`), паттерны
  (`research/patterns.py`), 10-классовые режимы
  (`strategy_research.classify_regime_detailed`), калибровка зон.
- **Отсутствуют полностью** (grep по `liquidity_desk/**.py`, 0 файлов):
  `fair_value_gap/fvg`, `order_block`, `choch`, `equal_high/equal_low`,
  `premium_zone/discount_zone`, `inducement`, `imbalance`; `sweep` — только
  названия паттернов (`pattern_sweep.py`), не алгоритм снятия ликвидности;
  `displacement` — строка в `reversion_lab`, не алгоритм.
- Индикаторы backend: **только EMA/ATR/RSI** (`strategy.py`); SMA/VWAP/MACD/
  Bollinger/OBV/ADX — 0 упоминаний.

### B.4 Связи с Signal Engine / Oracle / Paper

- Signal: `strategy_intelligence.build_signal` создаёт полный reproducible
  snapshot (strategy/version/params/features/regime), но **график его не
  читает** — chart.html собирает картину из verdict-review + forecast + alert
  событий ad-hoc.
- Oracle: `calibration.py` и `oracle.py` отдают качество прогнозов; в UI график
  показывает verdict/факты, но не калибровочные веса.
- Paper: `/api/paper` отдаёт позиции/сделки/-costs; **на график позиции не
  наносятся**; MFE/MAE/partial closes не записываются движком.

---

## C. Technology Assessment

| Вопрос | Факт (проверено 2026-12-24) |
|---|---|
| Версия в проекте | **v4.2.3** (локальный vendor; v4 API) |
| Актуальная стабильная | **v5.4** (официальные docs; npm master) |
| Лицензия | **Apache-2.0**; обязательна attribution: NOTICE-текст + ссылка на tradingview.com; опция `attributionLogo` в v5 удовлетворяет требование. В v4.2.3 attribution-логотип также присутствует в layout по умолчанию |
| Series types | Candlestick/Line/Area/Bar/Baseline/Histogram/Custom — доступны в обеих версиях |
| Markers | v4: `series.setMarkers()` (используется нами); **v5: удалено** → `createSeriesMarkers(series, ...)` primitive |
| Panes | v4: нет полноценных panes; **v5: поддерживаются** (`chart.panes()`) → RSI/MACD в отдельных панелях становятся официально возможными |
| Plugins | Официальный Plugin API + catalog + `@tradingview/lwc-toolkit` + plugin-examples (Apache-2.0) → прямоугольники зон, FVG-объекты, drawing — реализуемо бесплатно как series/primitive-плагины |
| Watermark | v5 — pane-primitive (`createTextWatermark`) |
| Время | UTC-seconds/D1-time; локальное отображение через `localization` — совместимо с нашей UTC-политикой |
| Чего НЕТ и не будет бесплатно | полноценный drawing-toolbar как в TV Terminal, многооконный workspace, встроенные индикаторы, chart-alerts, platform-фичи Advanced Charts |
| Ограничение данных | LWC — только рендер; данные — наша инфраструктура (так и должно быть) |

**Классификация возможностей (по требованию промпта):**
- A (официальные): свечи/линии/histogram/custom series, markers, price lines,
  panes (v5), time/price scale control, autoscale, crosshair, plugin API.
- B (свой код): SMC-объекты как плагины, drawing tools, layers-менеджер,
  explain-поповеры, legend под курсором.
- C (бесплатные плагины/тулкит): `lwc-toolkit` helpers, plugin-examples
  (напр. price-range/rectangle примитивы) — использовать как базу.
- D (платные/исключено): Advanced Charts, Trading Platform, TV Terminal
  функциональность, любые виджеты как источник данных.

---

## D. Architecture Assessment

Фактическая схема данных графика:

```
providers.fetch() [provenance envelope: provider/fidelity/fetched_at/last_bar_final]
   ↓
webui._candles_get() [disk+memory cache]  ── /api/chart ──→ 4 страницы (каждая парсит сама)
   ↳ НО: envelope обрезается в /api/chart ответе
verdict_log / signals_log / paper_engine / alerts → 8 ad-hoc API → chart.html сам собирает картину
```

Проблемы архитектуры:

1. **Нет chart-adapter слоя** — каждая страница дублирует `createChart` +
   series + marker-логику; контракт маркеров неформализован (popover-мета
   собирается по месту).
2. **Provenance не доезжает** — backend честно маркирует
   provider/fidelity/finality (P0-3), `/api/chart` это отбрасывает → UI не
   может показать источник/свежесть у самого графика.
3. **8 разрозненных API на одну страницу** — собирать «состояние мира» для
   графика из 8 источников в JS — хрупко; нет единого read-only
   `/api/chart/context` (данные+аналитика+сигналы+позиции одним снимком).
4. **Нет overlay-контракта** — зоны сейчас это price lines; прямоугольники
   (liquidity-зоны, будущие OB/FVG) требуют отдельного сериализованного
   объекта с provenance, которого не существует.
5. **Realtime отсутствует** — polling 60 s на desk/index, chart не обновляется
   вообще; WS/SSE нет нигде. Для research-графика polling достаточен; для
   live-наблюдения — нет.
6. **CDN-дубль** — index/dashboard тянут unpkg (4.2.0) при наличии локального
   vendor 4.2.3 → расхождение версий и офлайн-риск.

---

## E. Missing Features (для роли аналитического центра)

1. Volume-histogram series (данные есть для crypto/DAX/BTC; для FX — tick
   volume, помечать honestly).
2. Indicator-серии: EMA/ATR/RSI (backend есть), SMA/VWAP/MACD/BB/OBV/ADX
   (backend нет — отдельная задача расчётного сервиса, не «рисование»).
3. Separate-pane рендер (RSI/MACD) — требует v5 panes.
4. Overlay-объекты с provenance: liquidity-зоны как прямоугольники; будущие
   OB/FVG/EQH/premium-discount — **после** появления алгоритмов в backend.
5. TF-переключение на chart.html (backend /api/chart уже поддерживает 5
   интервалов; chart.html их не использует).
6. Безопасное агрегирование 1m/3m/2h/6h/12h из базовых TF (сейчас providers
   поддерживают только 5m/15m/1h/4h/1d/1wk; 30m работает только через Yahoo).
7. Signal-adapter: единый снимок «мир для графика» (candles+zones+signals+
   positions+quality) вместо 8 ad-hoc запросов.
8. Позиции/сделки paper на графике + фильтры по стратегии/символу/TF/направ/
   результату/качеству.
9. MFE/MAE/partial closes в paper-движке (вопрос данных, не графика).
10. Legend/OHLC под курсором, drawing tools, layers-панель, preferences
    persistence.
11. Обновление живого графика (controlled polling или SSE) + reconnect +
    lifecycle-лимиты.

---

## F. Integration Opportunities (без второго графика)

1. **Переиспользовать chart.html как основу** — он уже closest к терминалу
   (маркеры+popover+проекция+история). desk/index/dashboard постепенно
   редиректить/выносить, не удаляя.
2. `/api/chart` → вернуть provenance envelope (одна строка в route) + опция
   `include=provenance`.
3. Новый `/api/chart/context?symbol&interval&range` — агрегированный снимок
   (candles + provenance + zones + signals + paper + quality) из уже
   существующих сервисов; страницы мигрируют по одной.
4. Marker-контракт формализовать как объект `{id, source, kind, time, price?,
   level?, direction, status, text, provenance{snapshot_id, method}}` —
   текущий popover уже почти это хранит.
5. Layers-модель поверх существующих групп (zones/entry/markers/projection) —
   visibility-флаги без нового движка.
6. Polling-хук shared (как desk 60 s) для chart.html + backoff + visibility
   API pause — минимальный realtime без WS на первом этапе.

---

## G. Data Architecture

- **Один путь данных:** `providers.fetch()` → canonical cache → `/api/chart*`
  → adapter. График никогда не ходит к провайдерам сам. Это уже так —
  закрепить в adapter-контракте.
- **Timeframes:** базовые TF провайдеров `5m/15m/1h/4h/1d/1wk`; `/api/chart`
  допускает 15m/30m/1h/4h/1d (30m — только Yahoo; Kraken/TD не имеют 30m →
  сейчас это скрытая зависимость). Правило: любые 1m/3m/2h/6h/12h —
  агрегирование из базового TF в backend-сервисе с проверкой: граница часа/
  дня по UTC, только закрытые бары, gap-видимость, volume=Σ где валиден, для
  FX volume=null (не 0).
- **Закрытые/живые бары:** envelope `last_bar_final` (P0-3) — adapter обязан
  отдавать `final_only=true` по умолчанию; live-бар рисуется только с пометкой.
- **FX vs Crypto:** tick-volume FX ≠ real volume crypto; в series metadata
  всегда `volume_kind: real|tick|none`. Forex precision: `priceFormat`
  precision/minMove из `SYMBOL_SPECS` (chart.html уже делает precision по цене
  — формализовать из specs).
- **Расхождения источников:** при смене провайдера между запросами разных TF —
  падение не допускается; envelope.provider в каждом ответе, UI показывает
  source-бейдж (есть в strip — привязать к графику).

---

## H. Trading Intelligence Visualization

### Signal Engine (не меняя ядро)

- Adapter `/api/chart/context` читает `strategy_intelligence.build_signal`
  (уже immutable snapshot) → BUY/SELL-метка, entry/SL/TP lines, RR,
  confidence/quality (score ≠ probability — label), features/regime — в
  explain-панель.
- Explain-on-select: текущий popover маркера расширить полями
  `features`, `params_fingerprint`, `strategy_version`, `data_quality`.
- Plan vs actual: verdict-review уже хранит факт горизонта — рисовать
  исходный plan-линии + actual-маркер (сейчас фактический вход
  симулируется на клиенте 539–550 — перенести в adapter, чтобы логика была
  серверной и единой).

### SMC — только реальные расчёты

Правило: **overlay без provenance-алгоритма запрещён.** Матрица готовности
backend: liquidity pools ✅, swings ✅, S/R ✅, BOS ✅ (M5), всё остальное
(FVG/OB/CHoCH/EQH/premium-discount/inducement/sweep/displacement/imbalance)
— **NOT IMPLEMENTED в backend** → в roadmap как backend-задачи (приоритет
ниже data/strategy), рисовать запрещено до алгоритма. Overlay-сервис
проектируется так, чтобы новый алгоритм автоматически получал рендер
(сериализация `{type, time_from, time_to, price_from, price_to, method,
snapshot_id, status, invalidated_at}`).

### Single Entry / Lot Acceleration

- Single Entry: точки входа/SL/TP/факт R уже почти есть (verdict-review +
  paper) — недостающее: сигнал-adapter.
- Lot Acceleration: **сейчас отображать нечего безопасно** — прогрессия не
  ведёт auto-lifecycle (chain candidate-only); рисовать прогрессию без
  Risk Engine-параметров (плечо/маржа/liquidation) запрещено. Данный блок —
  BLOCKED до venue specs (см. NEXT_STAGE_IMPLEMENTATION_PLAN).

### Paper Trading

- `/api/paper` snapshot → позиции линиями entry→now + SL/TP; закрытые сделки —
  маркерами enter/exit с R и cost-меткой (costs_measured=false подсветить).
- Историческая сделка → график открывается на её TF/диапазоне с
  provenance-снимком (entry-markers уже частично даёт это).
- Фильтры: клиентские поверх `/api/paper` + `/api/entry-markers` на первом
  этапе; серверные — при объёме.

---

## I. UI/UX Roadmap

1. Тема: уже профессиональная тёмная (tokens.css) — приводить chart.html к
   shared-shell (сейчас у него header без NAV).
2. Layout: watchlist (слева, из `/api/symbols` + gates) / chart (центр) /
   signal+risk (справа) / positions (низ) — desktop-first, progressive.
3. Панели: TF-кнопки, индикаторы on/off, layers (zones/markers/projection/
   signals/positions), events panel — все с persist в localStorage.
4. Source/finality badge у графика (provider, fidelity, fetched_at,
   last_bar_final) — данные уже есть в envelope.
5. Мобильная адаптация — сохранение desktop-функциональности, не деградация.
6. Legacy (index/dashboard/desk) — помечать legacy, редиректы после
   функционального паритета, удаления — только после ревью.

---

## J. Free Technology Stack

| Компонент | Лицензия | Роль |
|---|---|---|
| Lightweight Charts v5.4 (или продолжение на v4.2.3) | Apache-2.0 (+NOTICE attribution) | рендер |
| `@tradingview/lwc-toolkit` + plugin-examples | Apache-2.0 (репо) | база для zone/rectangle/drawing примитивов |
| Собственный chart-adapter + overlay-сериализатор | — | граница ядро↔график |
| Собственный indicator-service (ema/sma/vwap/macd/bb/adx/obv) | — | расчёты, переиспользуемые chart+signal+backtest |
| Vendor-файл локально (без CDN) | — | офлайн/версионная стабильность |
| **Исключено:** TV Premium/Advanced Charts/Trading Platform/виджеты-как-данные | платно/закрыто | — |

---

## K. Implementation Roadmap (последовательность с зависимостями)

Ворота: **не смещать очередь** `NEXT_STAGE_IMPLEMENTATION_PLAN.md`
(measured costs → market gaps → venue specs → signal registry → shadow →
metrics). TradingView-этапы встают **параллельным треком P2** и не стартуют
до подтверждения, что P0/P1-очередь не блокируется.

- **TV-0. Adapter foundation (низкий риск, высокий выигрыш):**
  `/api/chart` возвращает provenance; формализация marker-контракта; убрать
  unpkg из index/dashboard (локальный vendor). *Зависимости: нет.*
- **TV-1. Chart context API + TF-переключение:** `/api/chart/context`
  (candles+provenance+zones+signals+quality одним снимком); TF-кнопки на
  chart.html через уже поддерживаемые интервалы; безопасный агрегатор TF
  (backend, closed-only). *Зависимости: TV-0.*
- **TV-2. Indicators service:** общие ema/sma/vwap/rsi/atr/macd/bb расчёты
  (backend) + overlay/pane серии на графике; единые значения с signal/backtest
  (один модуль, не три). *Зависимости: TV-1; для panes — решение об обновлении
  до v5.*
- **TV-3. SMC overlay layer (только по мере появления алгоритмов):**
  overlay-сериализатор + liquidity-зоны прямоугольниками (алгоритм уже есть)
  + provenance; OB/FVG/EQH/… — каждый только после его backend-реализации и
  тестов. *Зависимости: TV-1.*
- **TV-4. Signals & paper on chart:** build_signal через adapter; позиции/
  сделки/фильтры; plan-vs-actual серверно. *Зависимости: TV-1; частично
  signal registry (P1-2 очереди).*
- **TV-5. v5 upgrade (отдельный этап):** v4→v5 миграция всех страниц
  (`addSeries`, `createSeriesMarkers`, panes, watermark), attributionLogo,
  Node-тесты обновить. *Зависимости: TV-2/TV-3 на паузе или после — breaking.*
- **TV-6. Workspace UI + drawing tools:** layout, layers, preferences,
  drawing-плагины (trend/rect/fib) на toolkit. *Зависимости: TV-5.*

---

## L. Acceptance Criteria (по этапам)

- **TV-0:** `/api/chart` содержит `provider/source_symbol/normalized_symbol/
  asset_class/instrument_fidelity/fetched_at/last_bar_final`; обе CDN-страницы
  используют локальный vendor; Node-тесты зелёные; поведение визуально
  идентично.
- **TV-1:** один запрос `/api/chart/context` даёт всё для рендера chart.html;
  TF-переключение 15m/30m/1h/4h/1d работает, 30m при недоступности Yahoo
  честно деградирует с ошибкой, не подменой; агрегатор: закрытые бары only,
  UTC-границы, без дублей.
- **TV-2:** значения EMA/RSI/ATR на графике == значениям backend-сервиса на
  тех же барах (golden-фикстуры); panes/overlay включаются-выключаются.
- **TV-3:** каждый нарисованный объект имеет `method/snapshot_id/status`;
  отсутствие алгоритма ⇒ объекта нет; invalidation отображается.
- **TV-4:** выбор сигнала/сделки открывает его контекст (символ/TF/время/
  entry/SL/TP/объяснение); позиции совпадают с `/api/paper` 1:1.
- **TV-5:** все Node-тесты зелёные после миграции; markers работают через
  `createSeriesMarkers`; attribution присутствует.
- **TV-6:** состояние панелей переживает reload; рисование не пишется в
  торговые данные (client-only, persist локально).

---

## M. Risks and Technical Debt

1. **Version skew** 4.2.0 (CDN) vs 4.2.3 (vendor) vs v5.4 (официальная) —
  migration-риск копится. Mitigation: TV-0 убирает CDN; TV-5 плановый.
2. **Дублирование chart-кода** в 4 страницах — bugfix-разрывы. Mitigation:
   adapter/модуль.
3. **Фейковая аналитика** — величайший риск доверия: рисовать OB/FVG без
   алгоритмов нельзя (grep подтверждает их отсутствие). Mitigation:
   provenance-gate в overlay-слое.
4. **Provenance обрезается** на `/api/chart` — UI не может показать источник.
   Mitigation: TV-0.
5. **Performance:** markers ≤120 уже лимитированы; fitContent на каждый draw;
   полная setData на каждое обновление — при росте объектов нужен diff/лимиты.
   Mitigation: лимиты в adapter, метрики в Node-тестах.
6. **Realtime:** polling 60 s скрывает latency; WS/SSE — новая инфраструктура,
   вводить только по необходимости (research-графику хватает polling).
7. **FX tick-volume** нельзя подмешивать к real volume — иначе визуальная
   ложь о ликвидности.
8. **Scope-крип:** TradingView не должен съесть очередь прибыльности —
   ворота из раздела K.

---

## N. Recommendations

**Дальше делать (в порядке):** TV-0 → TV-1 (дешёво, на существующих данных и
API, усиливает честность provenance) → TV-2 (indicator-service полезен и
сигнальному ядру). **Не трогать пока:** SMC-объекты без алгоритмов (backend
пуст — подтверждено grep'ом), lot-acceleration визуализацию (BLOCKED до
venue specs), v5-миграцию (отдельным этапом), realtime-WS (не нужен
research-контуру сейчас), удаление legacy-страниц (только редиректы).

---

## O. Оценка готовности: методика и результат

**Методика:** матрица 85 взвешенных фич (10 категорий, веса 0.5–2 по
значимости для «аналитического центра»), статус каждой: IMPLEMENTED=1 /
PARTIALLY=0.5 / NOT=0; присвоение только по фактическому коду (файл:строка
в матрице) и официальной документации; никакие «названия в UI» не считались
реализацией.

| Категория | Score |
|---|---|
| Core charting | 77% |
| Timeframes | 60% |
| Indicators | 32% |
| Smart Money Concepts | 32% |
| Signal Engine viz | 75% |
| Strategy viz (SE/LA) | 17% |
| Paper/history viz | 25% |
| Sync/architecture | 44% |
| UI/UX | 30% |
| Performance/reliability | 60% |
| **Итог** | **47.2%** (42.5/90) |

Интерпретация: основа (свечи/уровни/маркеры/объяснения) крепкая; терминальные
слои (индикаторы, overlays, позиции, layout) отсутствуют; SMC-визуализация
нереализуема до backend-алгоритмов — и это правильно.

---

## P. Финальный ответ на ключевой вопрос промпта

**Если следовать предложенной архитектуре, сможем ли мы получить полноценный
профессиональный аналитический терминал на базе бесплатного Lightweight
Charts, не покупая TradingView Premium и не переписывая торговое ядро?**

**Да — с явными ограничениями.** Достижимо бесплатно: свечи+volume,
timeframes с честным агрегированием, индикаторы (свои расчёты) в overlay и
panes (v5), SMC-объекты с provenance как plugin-примитивы, сигнал/позиции/
сделки с объяснениями, drawing tools (свой код/toolkit), layers, workspace.
Ограничения, которые нельзя обойти бесплатно: (1) никаких встроенных
drawing/indicator/UI-фич TV Terminal — всё своё; (2) один легаси-набор
series-типов без TV-стилизаций Advanced Charts; (3) realtime-глубина зависит
от наших данных, не от библиотеки; (4) intrabar/bid-ask-картинка ограничена
нашими источниками (закрытые H1/агрегаты); (5) лицензия требует attribution
(NOTICE/`attributionLogo`) — обязателен к сохранению. Ядро (signal, risk,
paper) при этом не меняется — adapter-слой изолирует график полностью.
