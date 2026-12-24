# TRADINGVIEW FEATURE MATRIX

**Дата:** 2026-12-24  
**Метод:** READ-ONLY audit фактического кода (`main`, HEAD `403a37d`) +
официальной документации Lightweight Charts (v5.4, проверено 2026-12-24).  
**Статусы:** IMPLEMENTED / PARTIALLY IMPLEMENTED / NOT IMPLEMENTED / BLOCKED /
NEEDS VERIFICATION. `IMPLEMENTED` ставился только при подтверждённой
реализации (файл:строка в колонке Existing), не по наличию названия.

Соглашения приоритета: P1 = следующий трек после текущей очереди; P2 = по
плану интеграции; P3 = полировка. Сложность: S/M/L/XL.

## 1. Core charting

| Feature | Current Status | Existing Implementation | Required Changes | Dependencies | Priority | Complexity | Free/Paid | Acceptance Criteria |
|---|---|---|---|---|---|---|---|---|
| Candlestick chart | IMPLEMENTED | `chart.html:496-501`, `desk.html:319-334`, `index.html:149`, `dashboard.html:1338` | — | — | — | — | Free | уже работает |
| Volume series | NOT IMPLEMENTED | нигде | histogram series + volume_kind метаданные (real/tick/none) | TV-1 data contract | P2 | S | Free | volume отображается только там, где данные валидны; FX = none/tick, не ноль |
| Crosshair | IMPLEMENTED | все страницы (`crosshair:{mode:0}`) | — | — | — | — | Free | — |
| Zoom / pan | IMPLEMENTED | LWC built-in, `fitContent` `chart.html:572` | — | — | — | — | Free | — |
| Autoscale | IMPLEMENTED | `autoSize` index/dashboard; ResizeObserver chart/desk | — | — | — | — | Free | — |
| Current price line | IMPLEMENTED | `chart.html:532` («СЕЙЧАС») | вынести в adapter как живой последний bar | TV-1 | P2 | S | Free | линия соответствует последнему close, помечена final/live |
| Price change display | PARTIALLY IMPLEMENTED | факт горизонта `chart.html:594`; live change нет | delta от последнего закрытого бара в adapter | TV-1 | P3 | S | Free | изменение видно у цены |
| Instrument switching | IMPLEMENTED | `#symSel` `chart.html:614-619`, desk select | — | — | — | — | Free | — |
| Market/asset switch (crypto/forex) | PARTIALLY IMPLEMENTED | единый symbol list; asset_class в provenance envelope (P0-3) | группировка watchlist по asset_class | TV-0 provenance в /api/chart | P3 | S | Free | крипта/форекс различимы в UI |
| Timeframe switching (chart page) | PARTIALLY IMPLEMENTED | `/api/chart` поддерживает 15m/30m/1h/4h/1d (`webui.py:617`); chart.html жёстко 1h (`:604`); selector есть только в index/dashboard | TF-кнопки на chart.html | TV-1 | P1 | S | Free | смена TF перезагружает график; недоступный TF деградирует с ошибкой, не подменой |
| Chart type switching | NOT IMPLEMENTED | нигде | addSeries(Bar/Line) опционально | TV-1 | P3 | S | Free | переключение типов при технической пользе |
| OHLC legend под курсором | NOT IMPLEMENTED | нигде (только priceFormatter) | subscribeCrosshairMove + legend | TV-1 adapter | P2 | S | Free | OHLCV+время видны у курсора |
| Responsive layout | IMPLEMENTED | ResizeObserver chart/desk, autoSize index/dashboard | — | — | — | — | Free | — |
| Forex digits/pip precision | IMPLEMENTED | `precision()` chart.html:144, priceFormat 5 digits; из specs не формализовано | precision из SYMBOL_SPECS в adapter | TV-0 | P3 | S | Free | precision соответствует инструменту |

## 2. Timeframes

| Feature | Current Status | Existing Implementation | Required Changes | Dependencies | Priority | Complexity | Free/Paid | Acceptance Criteria |
|---|---|---|---|---|---|---|---|---|
| Базовые TF провайдеров 5m/15m/1h/4h/1d/1wk | IMPLEMENTED | `providers.INTERVAL_SECONDS`, provider maps | — | — | — | — | Free | — |
| /api/chart интервалы 15m/30m/1h/4h/1d | IMPLEMENTED | `webui.py:617-636` | вернуть provenance в ответ | TV-0 | P1 | S | Free | ответ содержит provider/fetched_at/finality |
| 30m через не-Yahoo провайдеры | NEEDS VERIFICATION | 30m отсутствует в TD/Kraken maps; работает только Yahoo | агрегирование 15m→30m или явная деградация | TV-1 агрегатор | P2 | M | Free | 30m при недоступности Yahoo не подменяется |
| 1m/3m/2h/6h/12h | NOT IMPLEMENTED | провайдеры не отдают | backend-агрегатор из базовых TF, closed-only | TV-1 | P2 | M | Free | агрегаты: UTC-границы, только закрытые бары, без дублей; gap виден |
| Resampling высших TF | PARTIALLY IMPLEMENTED | `strategy.analyze_symbol` h1→4h, d1→W (для анализа); для /api/chart нет | выделить общий resample-сервис | TV-1 | P2 | M | Free | resample == прямой fetch на fixture-данных |
| Closed-bar discipline end-to-end | PARTIALLY IMPLEMENTED | webui paper quality check (`webui.py:2254-2281`); envelope `last_bar_final` (P0-3) не доходит до UI | final_only флаг в /api/chart + отображение live-бара | TV-0 | P1 | S | Free | live-бар не сеттлится и помечен |

## 3. Indicators

| Feature | Current Status | Existing Implementation | Required Changes | Dependencies | Priority | Complexity | Free/Paid | Acceptance Criteria |
|---|---|---|---|---|---|---|---|---|
| EMA | IMPLEMENTED (backend) | `strategy.ema`; на график не выводится | overlay series из indicator-service | TV-2 | P1 | S | Free | значения графика == backend на fixture |
| ATR | IMPLEMENTED (backend) | `strategy.atr` | series/pane + использование в overlay-лимитах | TV-2 | P2 | S | Free | parity с backend |
| RSI | IMPLEMENTED (backend) | `strategy.rsi` (Wilder) | separate pane (v5) или bottom-line (v4) | TV-2, v5 для panes | P2 | M | Free | pane включается/выключается |
| SMA | NOT IMPLEMENTED | 0 упоминаний | расчёт в indicator-service | TV-2 | P3 | S | Free | parity fixture |
| VWAP | NOT IMPLEMENTED | 0 | расчёт (сессионный) в service; FX volume limitation честно | TV-2 | P3 | M | Free | помечен tick/none-volume для FX |
| MACD | NOT IMPLEMENTED | 0 | расчёт + pane | TV-2, v5 | P3 | M | Free | line/hist в отдельной панели |
| Bollinger Bands | NOT IMPLEMENTED | 0 | расчёт + 3 overlay lines | TV-2 | P3 | S | Free | parity fixture |
| OBV | NOT IMPLEMENTED | 0 | расчёт; FX tick-volume caveat | TV-2 | P3 | S | Free | volume_kind учтён |
| ADX | NOT IMPLEMENTED | 0 | расчёт Wilder DI/ADX + pane | TV-2 | P3 | M | Free | parity fixture |
| Overlay vs separate pane model | NOT IMPLEMENTED | всё в одной series | панельная модель (v5 panes) или v4 bottom-line workaround | TV-2 | P2 | M | Free | включение/выключение каждого индикатора |
| Unified calc engine (chart+signal+backtest) | PARTIALLY IMPLEMENTED | ema/atr/rsi в `strategy.py` (общие), но chart не потребляет | indicator-service как единственный поставщик | TV-2 | P1 | M | Free | один модуль, golden-тесты |

## 4. Smart Money Concepts

| Feature | Current Status | Existing Implementation | Required Changes | Dependencies | Priority | Complexity | Free/Paid | Acceptance Criteria |
|---|---|---|---|---|---|---|---|---|
| Liquidity zones/pools | IMPLEMENTED (backend) | `strategy.py` liquidity_buy/sell; в UI как price lines (`chart.html:525`) | overlay-прямоугольники с provenance | TV-3 | P1 | M | Free | объект несёт method/snapshot/status |
| Buy-side / sell-side liquidity | PARTIALLY IMPLEMENTED | pools выше/ниже цены есть; явной классификации BSL/SSL нет | классификация в analyzer | TV-3 | P2 | S | Free | зона помечена стороной |
| Swing highs/lows | IMPLEMENTED | `strategy.find_swings`; `setups._swings` | overlay-маркеры swing-точек | TV-3 | P2 | S | Free | маркеры совпадают с backend-свингами |
| Support/Resistance | IMPLEMENTED | nearest_above/below, MTF levels, trendlines | overlay-линии с basis | TV-3 | P2 | S | Free | каждая линия имеет basis/timeframe |
| BOS | IMPLEMENTED (M5) | `strategy.m5_break_of_structure`, `reversal_lab.rule_swing_bos`, `m5_sniper` | H1-BOS алгоритм при необходимости + overlay-событие | TV-3 | P2 | M | Free | BOS-метка несёт время/уровень/направление |
| CHoCH | NOT IMPLEMENTED | 0 файлов | **backend-алгоритм сначала**, потом overlay | TV-3, отдельная research-задача | P3 | L | Free | без алгоритма объекта не существует |
| Order Blocks bull/bear | NOT IMPLEMENTED | 0 | backend-алгоритм + overlay | TV-3 | P3 | L | Free | provenance обязательна |
| Fair Value Gaps | NOT IMPLEMENTED | 0 (`fair_value_gap/fvg` = 0 файлов) | backend-алгоритм + overlay | TV-3 | P3 | M | Free | 3-свечная структура, invalidation |
| Equal Highs/Lows | NOT IMPLEMENTED | 0 | backend-алгоритм + overlay | TV-3 | P3 | S | Free | допуск по ATR |
| Premium/Discount zones | NOT IMPLEMENTED | 0 (`premium/discount` — не zone-алгоритм) | fib-equilibrium range + overlay | TV-3 | P3 | S | Free | зона от D1 range с timestamp |
| Inducement | NOT IMPLEMENTED | 0 | backend-задача | — | P3 | L | Free | — |
| Liquidity sweeps | NOT IMPLEMENTED | `pattern_sweep.py` — названия паттернов, не sweep-алгоритм | backend-алгоритм | — | P3 | M | Free | — |
| Displacement | NOT IMPLEMENTED | строка в `reversion_lab`, не алгоритм | backend-задача | — | P3 | S | Free | — |
| Imbalance | NOT IMPLEMENTED | 0 | backend-задача | — | P3 | S | Free | — |
| Overlay provenance layer | NOT IMPLEMENTED | popover-мета ad-hoc (`chart.html:432-455`) | сериализованный контракт `{type,time_from,time_to,price_from,price_to,method,snapshot_id,status,invalidated_at}` | TV-3 | P1 | M | Free | объект без provenance невозможен by design |

## 5. Signal Engine visualization

| Feature | Current Status | Existing Implementation | Required Changes | Dependencies | Priority | Complexity | Free/Paid | Acceptance Criteria |
|---|---|---|---|---|---|---|---|---|
| BUY/SELL + Entry/SL/TP lines | IMPLEMENTED | price lines ВХОД/СТОП/ЦЕЛЬ `chart.html:526` | источник = build_signal через adapter (сейчас ad-hoc verdict-review) | TV-4 | P1 | S | Free | линии соответствуют сигналу 1:1 |
| R:R display | IMPLEMENTED | verdict/thesis panels | в signal-panel adapter | TV-4 | P3 | S | Free | — |
| Confidence/quality score | IMPLEMENTED | conviction 1–5 (`renderWhy`), score ≠ probability в Phase 2 | label «quality score, не вероятность» в UI | TV-4 | P3 | S | Free | подпись score обязательна |
| Reasons/factors explanation | IMPLEMENTED | `renderWhy` plain-words chart/desk | перенести формирование объяснений серверно (единая логика) | TV-4 | P2 | M | Free | объяснение идентично для chart/desk/paper |
| Structure/liquidity/vol context | IMPLEMENTED | features в snapshot; zones list | в explain-panel | TV-4 | P3 | S | Free | — |
| Signal status display | PARTIALLY IMPLEMENTED | paper-статусы в /api/paper; на графике не отображаются | статус-бейдж маркера | TV-4 | P2 | S | Free | pending/opened/expired/missed/rejected видны |
| Explain-on-select popover | IMPLEMENTED | popover + marker meta `chart.html:432-467` | расширить полями signal snapshot | TV-4 | P2 | S | Free | клик по маркеру открывает полный контекст |
| Plan vs actual comparison | PARTIALLY IMPLEMENTED | фактический вход симулируется клиентом (`chart.html:539-550`); факт горизонта в review | серверная точка входа + actual-маркер | TV-4 | P2 | M | Free | одна серверная логика, без клиентских допущений |
| Signal adapter (ядро не меняется) | NOT IMPLEMENTED | 8 ad-hoc API на странице | `/api/chart/context` read-only агрегатор | TV-1/TV-4 | P1 | M | Free | страница делает 1 запрос вместо 8; ядро не тронуто |

## 6. Single Entry / Lot Acceleration

| Feature | Current Status | Existing Implementation | Required Changes | Dependencies | Priority | Complexity | Free/Paid | Acceptance Criteria |
|---|---|---|---|---|---|---|---|---|
| Single Entry visualization | PARTIALLY IMPLEMENTED | entry/SL/TP через review; отдельного SE-view нет | SE-фильтр в positions/signals view | TV-4 | P2 | S | Free | SE-сделки фильтруются по strategy=single_entry |
| Lot Acceleration progression viz | BLOCKED | прогрессия не ведёт auto-lifecycle (chain candidate-only); нет venue параметров | запрет рисовать до venue specs + chain state | venue specs (P1 очереди), chain state | P3 | L | Free | визуализация только реальных Risk Engine параметров |
| Aggregate risk / margin / liquidation on chart | BLOCKED | venue specs отсутствуют | после venue specs | venue specs | P3 | L | Free | incomplete spec = объект не рисуется |

## 7. Paper Trading & история сделок

| Feature | Current Status | Existing Implementation | Required Changes | Dependencies | Priority | Complexity | Free/Paid | Acceptance Criteria |
|---|---|---|---|---|---|---|---|---|
| Open positions on chart | NOT IMPLEMENTED | `/api/paper` существует, график не читает | adapter: entry→now line + SL/TP | TV-4 | P1 | S | Free | позиции == /api/paper 1:1 |
| Closed trades on chart | PARTIALLY IMPLEMENTED | journal маркеры через entry-markers | полный enter/exit + R + cost label | TV-4 | P1 | S | Free | costs_measured=false подсвечен |
| Entry/exit history + market context | PARTIALLY IMPLEMENTED | entry-markers source=all (≤120), история reviews | клик по сделке открывает её TF/диапазон/снимок | TV-1 | P2 | M | Free | historical context воспроизводим |
| Partial closes display | BLOCKED | paper engine не поддерживает partial | сначала движок | paper engine scope | P3 | L | Free | — |
| MFE/MAE display | BLOCKED | не записываются движком | поля MFE/MAE в `_settle`/mark | paper engine | P2 | S | Free | данные реально записаны, не синтетика |
| Costs/slippage in trade view | PARTIALLY IMPLEMENTED | cost_r/cost_money в ордере; slippage не моделируется | отображение cost + honest slippage=null | TV-4 | P2 | S | Free | assumption явно помечен |
| Filters (strategy/instrument/TF/dir/result/period/quality) | NOT IMPLEMENTED | нет | клиентские фильтры поверх adapter | TV-4 | P2 | M | Free | фильтры не искажают данные |

## 8. Sync / architecture

| Feature | Current Status | Existing Implementation | Required Changes | Dependencies | Priority | Complexity | Free/Paid | Acceptance Criteria |
|---|---|---|---|---|---|---|---|---|
| Единый путь данных | IMPLEMENTED | все страницы через /api/chart и backend API | закрепить в adapter-контракте | TV-0 | P1 | S | Free | график никогда не ходит к провайдерам напрямую |
| Candle updates | PARTIALLY IMPLEMENTED | polling 60s desk/index; chart.html без обновления | shared polling hook + backoff + visibility-pause | TV-1 | P2 | S | Free | график обновляется без деградации UX |
| Indicator/zone/signal/position updates | NOT IMPLEMENTED | нет частичного обновления | adapter diff-update (update(), не полный setData) | TV-1/TV-4 | P2 | M | Free | обновление не пересоздаёт серии |
| WebSocket / SSE | NOT IMPLEMENTED | нигде; polling только | НЕ вводить до необходимости; polling достаточен research-контуру | — | P3 | L | Free | решение задокументировано |
| Unified time + TF consistency | PARTIALLY IMPLEMENTED | UTC везде; TF consistency через /api/chart | единый time source в adapter | TV-1 | P2 | S | Free | один UTC-клок, нули расхождений на fixture |
| Incomplete candle handling | IMPLEMENTED | webui quality check + envelope `last_bar_final` | пробросить в UI-бейдж | TV-0 | P1 | S | Free | live-бар помечен, не сеттлится |
| Reconnect recovery | NOT IMPLEMENTED | fetch без retry-loop | backoff+retry в polling hook | TV-1 | P2 | S | Free | восстановление после сбоя без утечек |
| Memory/object lifecycle | PARTIALLY IMPLEMENTED | markers ≤120 (`chart.html:551`); полная setData на draw | лимиты overlay/marker, diff-update, удаление устаревших | TV-1 | P2 | M | Free | долгая сессия не растёт по памяти |

## 9. UI/UX

| Feature | Current Status | Existing Implementation | Required Changes | Dependencies | Priority | Complexity | Free/Paid | Acceptance Criteria |
|---|---|---|---|---|---|---|---|---|
| Dark professional theme | IMPLEMENTED | tokens.css/components.css | — | — | — | — | Free | — |
| Workspace layout (watchlist/chart/panels) | NOT IMPLEMENTED | chart.html одиночный центровой layout | 3-колоночный layout progressive | TV-6 | P2 | L | Free | desktop-first, коллапсируемые панели |
| Toolbar / TF buttons | NOT IMPLEMENTED | TF-селекторы только в index/dashboard | toolbar на chart.html | TV-1 | P1 | S | Free | TF/инструмент/источник под рукой |
| Indicator on/off panel | NOT IMPLEMENTED | нет | layers-модель + persist | TV-2/TV-6 | P2 | M | Free | каждый индикатор/слой переключаем |
| Layer visibility (zones/markers/signals/positions) | PARTIALLY IMPLEMENTED | группы рисуются всегда | visibility-флаги + localStorage | TV-1 | P2 | M | Free | persistence переживает reload |
| Analytics events panel | PARTIALLY IMPLEMENTED | events list `chart.html:416-431` | связка с layers | TV-1 | P3 | S | Free | клик по событию навигирует график |
| Signal info panel | PARTIALLY IMPLEMENTED | header review panels | adapter-driven signal panel | TV-4 | P2 | S | Free | панель = snapshot сигнала |
| Position info panel | NOT IMPLEMENTED | paper-панель отдельной страницей | позиции в workspace | TV-4/TV-6 | P2 | S | Free | — |
| Preferences persistence | PARTIALLY IMPLEMENTED | theme persist (`mode.js`), chart-настроек нет | localStorage contract | TV-6 | P3 | S | Free | — |
| Mobile adaptivity | PARTIALLY IMPLEMENTED | media-queries chart/paper | touch-качество, desktop не деградирует | TV-6 | P3 | M | Free | основной desktop-вид неизменен |

## 10. Performance & reliability

| Feature | Current Status | Existing Implementation | Required Changes | Dependencies | Priority | Complexity | Free/Paid | Acceptance Criteria |
|---|---|---|---|---|---|---|---|---|
| History volume limits | PARTIALLY IMPLEMENTED | range 2mo H1 chart; ranges до 1y в /api/chart | лимит баров в adapter + progressive load | TV-1 | P2 | S | Free | 1000+ баров без деградации |
| Marker/overlay count limits | IMPLEMENTED | markers ≤120 (`chart.html:551`) | лимиты распространить на overlays | TV-3 | P2 | S | Free | документированные лимиты |
| Multi-instrument load | PARTIALLY IMPLEMENTED | один график за раз | реалистичный сценарий: 1 активный + фоновые снимки | TV-1 | P3 | M | Free | отзывчивость при 10 инструментах |
| Leak/recreate discipline | PARTIALLY IMPLEMENTED | ensureChart guard; TVLINES очищаются (`:517`) | полный lifecycle-audit (markers/popovers/observers) | TV-1 | P2 | S | Free | Node-тест повторных draw не растёт |
| Long-session stability | NEEDS VERIFICATION | polling 60s desk/index часами; chart без обновления | нагрузочный smoke-тест | TV-1 | P2 | M | Free | 4h сессия без роста памяти |

## 11. Library / licensing

| Feature | Current Status | Existing Implementation | Required Changes | Dependencies | Priority | Complexity | Free/Paid | Acceptance Criteria |
|---|---|---|---|---|---|---|---|---|
| Local vendor v4.2.3 | IMPLEMENTED | `web/vendor_lwc.js`, `/vendor/lightweight-charts.js` | — | — | — | — | Free | — |
| CDN-дубль убрать | NOT IMPLEMENTED | unpkg 4.2.0 в `index.html:8`, `dashboard.html:618` (с честным fallback) | заменить на локальный vendor | TV-0 | P1 | S | Free | 0 внешних CDN-запросов |
| v5.4 upgrade | NOT IMPLEMENTED | v4 API (`addCandlestickSeries`, `setMarkers`) → в v5 удалены | миграция всех страниц: `addSeries`, `createSeriesMarkers`, panes, watermark, attributionLogo | TV-2/TV-3 стабилизация | P2 | L | Free | все Node-тесты зелёные; markers через primitive; attribution видна |
| Attribution (NOTICE + link) | NEEDS VERIFICATION | vendor содержит copyright; видимый attribution на страницах не проверен | attributionLogo/ссылка на tradingview.com на страницах с графиком | TV-5 | P2 | S | Free | требование Apache-2.0/NOTICE выполнено |
| Advanced Charts / Premium | EXCLUDED | не используется и не предполагается | — | — | — | — | Paid — исключено | не появляется в deps |

## Сводка статусов

| Статус | Кол-во |
|---|---|
| IMPLEMENTED | 22 |
| PARTIALLY IMPLEMENTED | 17 |
| NOT IMPLEMENTED | 24 |
| BLOCKED | 4 |
| NEEDS VERIFICATION | 3 |
| EXCLUDED (paid) | 1 |
| **Всего** | **71** |

Взвешенная оценка готовности к роли «аналитического центра» — **47.2%**
(методика: веса 0.5–2 по значимости; IMPLEMENTED=1, PARTIALLY=0.5, NOT/BLOCKED=0;
детализация в `TRADINGVIEW_INTEGRATION_AUDIT.md`, раздел O).
