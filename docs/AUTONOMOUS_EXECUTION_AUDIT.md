# Autonomous Execution — Architecture Audit

**Phase A of the Autonomous Order Management task** · HEAD: `83a99e7` · дата: 2026-12-24

Назначение: точная карта существующего, список отсутствующего, предлагаемая
архитектура, конфликты с существующим Paper Trading, ограничения симуляции и
поэтапный план. **Реализация в этом аудите не выполнялась** — по условиям задачи
сначала решение о том, какие части внедрять.

---

## 1. Architecture map (что существует)

### 1.1 Signal pipeline (единый источник сигналов)

| Компонент | Файл | Роль |
|---|---|---|
| `signal_from_features()` | `trading/strategy_signal.py:7` | Единственный источник сигналов buy/sell + SL/TP (`zone_lvl * sl_buf`, `nearest_* * tp_buf`). Entry неявно = close последней закрытой свечи. |
| `reversal_setup()` / `breakout_setup()` | `trading/setups.py:107,169` | Два типа сетапов (M5 BOS в зоне, H1 breakout), event-driven, без lookahead; возвращают `{setup, side, entry, sl, tp, rr, atr, ...}`. |
| `strategy_registry.py` | `trading/strategy_registry.py:20` | Реестр research-стратегий (m5_sniper, ny_open): `check()` → `{dir, entry, sl, tp, rr, strategy}`. |
| `chain.py` / `conditional_plan.py` | `trading/` | Цепочки (LOT ACCELERATION, growth_cap 1.25 через `sizing.can_grow_lot`) и условные планы к сигналам. |

### 1.2 Risk Engine (авторитетный, без вето-обходов)

`core/risk_guard.py:119` `pre_trade_check()`:
- weekly DD ≤ −5R veto; ATR spike ≥ 2.5× veto; max_concurrent = 2 veto;
  pairwise corr > 0.7 veto; holdout gate (`trading_gates.is_enabled`).
- sizing cap: `sizing.clamp_risk` (max 2%) + fractional Kelly (¼) при заданном
  winrate; `sizing.size_trade` → лоты с FX-конверсией fail-closed
  (`core/sizing.py:213`), минимальный лот 0.01.
- Anti-martingale: `sizing.check_martingale`, `sizing.next_risk_pct`,
  `can_grow_lot` (E5c cap 1.25).

### 1.3 Paper Trading engine (существующее ядро исполнения)

`trading/paper_engine.py` (853 строки), детерминированный терминал:

- **Счета**: `single_entry` и `lot_acceleration` полностью независимы —
  свои cash/equity/orders/events/signals/stats (`paper_engine.py:48`).
- **`validate_order()`** (`:261`): полный veto-конвейер — whitelist символов,
  геометрия `stop < entry < tp`, RR, holdout-гейт, «не более одной открытой
  вирт-позиции на символ», `risk_guard.pre_trade_check`, `sizing`, costs.
  ИИ ордера не открывает; заявка идёт от владельца или детерминированного
  auto-lifecycle.
- **`place_order()`** (`:403`): ордер открывается **немедленно по entry** —
  семантика market-исполнения по закрытой H1-свече.
- **`mark_to_bars()`** (`:553`): SL/TP только по ЗАКРЫТЫМ H1-барам; entry-bar
  исключён; консервативное intrabar-правило — при касании и SL, и TP в одном
  баре засчитывается **стоп** (пессимистично, `:556-559`); dedup через
  `marked_bars`; USD-конверсия fail-closed (неот settling до появления курса).
- **`_settle()`** (`:459`): `gross_r` / `closed_r` (= gross − cost_r) / 
  `gross_pnl_usd` / `cost_money` / `pnl_usd` раздельно; издержки
  `core.costs.cost_r` с честным `measured=false`.
- **`process_signal()`** (`:832`): автоматический paper-only lifecycle —
  immutable snapshot сигнала, dedup по `signal_id`, TTL (`SIGNAL_TTL_S=3600`),
  гейт качества данных (свежая закрытая H1, entry должен совпадать с close
  подтверждённой свечи), статусы `pending/opened/expired/missed/rejected`.
  **Выключен по умолчанию** (`LD_PAPER_AUTO=1` — явный opt-in).
- **Статистика**: `_stats()` (`:591`) — closed/open/wins/winrate/avg_r/
  gross_pnl_usd/cost_money/net_pnl_usd + счётчики сигналов.

### 1.4 Costs (Phase D — частично готово)

`core/costs.py`:
- **Configured**: `config/costs.json` поверх встроенных консервативных оценок
  (`DEFAULT_SYMBOLS`, спред/комиссия/своп в долях цены).
- **Measured**: `LD_MEASURED_COSTS` opt-in, fail-closed валидация
  (`data.validate_costs`), per-symbol честность (`measured=true/false`,
  coverage в `_meta.coverage`).
- **Gross vs Net**: `net_r()` не подменяет gross (`costs.py:185`).
- Формула в R: `cost_r = entry * total_pct / |entry − stop|`.

### 1.5 API/UI (Phase E — база есть)

| Роут | Функция |
|---|---|
| `GET /api/paper` | снапшот счёта/ордеров/событий (`webui.py:2326`) |
| `POST /api/paper/mark` | SL/TP-проверка по закрытым H1 + quality-гейт (`:2336`) |
| `POST /api/paper/validate` | предпросмотр заявки без открытия (`:2353`) |
| `POST /api/paper/orders` | открытие вирт-ордера (`:2374`) |
| `POST /api/paper/orders/{id}/close` | ручное закрытие (`:2400`) |
| `GET /api/setups`, verdict-log*, journal* | сетапы, вердикты, журнал |

UI-страница `web/paper.html` существует (терминал Paper Trading).

### 1.6 Что происходит «само» (важно для термина «автономный»)

Сегодня **ничего не работает по расписанию**: `process_signal` не имеет ни
одного call-site в webui (только программный вызов, выключен по умолчанию),
`mark_to_bars` дёргается только вручную через `POST /api/paper/mark`. Ни
heartbeat-а, ни планировщика. Система умеет исполнять, но не умеет
**систематически** исполнять.

---

## 2. Existing vs Missing (по фазам задания)

### Phase B — Autonomous Paper Execution

| Требование | Статус |
|---|---|
| Приём одобренного сигнала → Risk Engine → размер | ✅ `process_signal` + `validate_order` |
| Pending-ордера (limit/stop) | ❌ отсутствуют; единственная семантика — немедленный market по entry |
| Статусы ордера pending/filled/cancelled/expired | ❌ только `open/closed` |
| Истечение ордера | ❌ (TTL есть только у сигнала, не у ордера) |
| Отмена ордера | ❌ (есть только ручное закрытие открытой позиции) |
| Несколько TP-уровней | ❌ один tp |
| Partial fills | ❌ и **не реализуемы честно на H1 OHLC** (см. §5) |
| Invalidated setup detection | ❌ |
| Спред/гэп/проскальзывание в fill-симуляции | ❌ частично: спред как cost fraction, но не как fill-фильтр; гэп-исполнение не смоделировано |
| Ambiguous intrabar | ⚠️ консервативное SL-правило есть, явной пометки `ambiguous` нет |
| Traceability сигнал→ордер | ✅ `signal_id` + immutable snapshot в ордере |

### Phase C — качество и объём выборки

- ❌ `setup_id` не существует (есть только `signal_id`; несколько исполнений
  из одного сетапа неотслеживаемы).
- ❌ множественные уровни входа, разные дистанции/экспирации, config-варианты TP.
- ⚠️ fill-rate / rejection / expiration / missed-opportunity статистика:
  счётчики сигналов есть (`pending/opened/expired/missed/rejected`), но это
  статистика **сигналов**, не ордеров.
- ✅ защита от превышения портфельного риска уже частично есть
  (max_concurrent=2, одна позиция на символ) — но pending-ордера в неё
  сегодня не считаются.

### Phase D — Measured Costs без MT5

- ✅ measured/configured разделение per-symbol честно.
- ❌ **Unknown costs**: slippage и swap в paper-пути не выделяются явно
  (`cost_r` вызывается с `days=0.0` → своп фактически игнорируется в
  settlement — существующее ограничение, не новое).
- ❌ cost scenarios (наборы допущений) и sensitivity-анализ отсутствуют:
  сейчас один набор настроенных оценок.
- ⚠️ что реально измеримо без MT5: спред — только там, где провайдер отдаёт
  bid/ask (Kraken ticker — crypto; FX OHLC-источники bid/ask не отдают →
  спред FX остаётся configured). Slippage/комиссия/своп без брокера не
  измеримы в принципе — честная категория unknown.

### Phase E — UI

`web/paper.html` есть; нет отображения pending-ордеров, статуса исполнения,
fill/expiry статистики, cost-статуса по сценариям. Расширение аддитивное.

### Phase F — Live architecture

Слоя adapter нет: исполнение вплетено в `paper_engine`. Но ядро уже
изолировано (no broker, no network, closed-bar only), и Risk Engine уже
авторитетен — архитектурно это правильный каркас для будущего adapter
(`ExecutionAdapter` interface) без переписывания стратегии.

---

## 3. Proposed implementation architecture

Принцип: **расширять `paper_engine` аддитивно, не переписывать**. Ордер —
расширенный dict того же типа, `state` мигрирует через `_normalize_account`
(он уже сохраняет неизвестные поля — legacy-совместимость встроена).

### 3.1 Модель ордера (расширение существующей)

```
order = {
  ...существующие поля...,
  "type": "market" | "limit" | "stop",        # default "market" (back-compat)
  "status": "pending" | "open" | "closed" | "cancelled" | "expired",
  "setup_id": str | None,                      # Phase C
  "execution_seq": int | None,                 # номер исполнения в сетапе
  "expires_at": epoch | None,
  "fill": {price, bar_time, slippage, penetration} | None,
  "tp_levels": [price, ...] | None,            # опционально, Phase C
  "ambiguous_exit": bool | None,               # intrabar SL+TP одновременный
}
```

Back-compat: старые ордера без `type` читаются как `market`, без `status`
изменений — `open/closed` остаются валидными.

### 3.2 Lifecycle pending-ордера

1. `place_order(req, type="limit", ...)` → полный `validate_order` **в момент
   размещения** (Risk Engine авторитетен: лоты и риск закрепляются сразу);
   risk резервируется, pending-ордер **считается** в max_concurrent и
   one-position-per-symbol — иначе перекрывающиеся заявки обходили бы лимиты.
2. `mark_to_bars` расширяется: для pending — проверка fill по закрытым барам:
   - limit buy: fill только если `bar.low <= limit − penetration_buffer`
     (buffer ≥ configured spread fraction — касание цены ≠ гарантированное
     исполнение); fill price = limit − slippage_adverse;
   - gap-через-лимит: fill по `min(open, limit)` (худшая цена), не по limit;
   - после fill ордер становится `open` и обрабатывается существующим
     SL/TP-кодом без изменений;
   - `expires_at` → `expired`; `cancel_order()` → `cancelled` (риск
     освобождается);
   - invalidation: опциональный предикат (например, close за пределами зоны)
     помечает setup invalidated → отмена ещё-pending.
3. Intrabar SL+TP после fill: существующее консервативное SL-правило
   сохраняется + явный флаг `ambiguous_exit=true` для исследовательской
   статистики (не меняет результат — меняет честность отчёта).

### 3.3 Автономный цикл (то, чего сейчас нет)

Единая точка тика: `POST /api/paper/tick` (+ опциональный фоновый поток в
webui с интервалом ≥ 1 закрытой H1-свечи): fetch → integrity gate →
`process_signal` (если `LD_PAPER_AUTO`) → `mark_to_bars` (market + pending).
Без тиков и внутрибаровой реконструкции — те же правила, что сейчас.

### 3.4 Phase C research layer

`setup_id` генерируется при формировании сетапа; executions 1..N ссылаются
на него. Статистика двух уровней: setup-level (n_setups, setup winrate) и
execution-level (n_fills, fill_rate, expiration_rate, rejection_rate,
missed_rate). Правило честности выборки: независимость считается на
setup-уровне; execution-level публикуется отдельно и никогда не суммируется
в «больше сделок» без пометки.

### 3.5 Phase D: scenarios

`costs.py` аддитивно: `cost_scenarios() → {base, pessimistic, optimistic}`
(множители на configured значения, никогда не выдаваемые за measured) +
`expectancy_under_scenarios(trades)` для UI. Existing `measured` флаги не
трогаются.

---

## 4. Potential conflicts with existing Paper Trading

1. **`var/paper_state.json`** — сейчас legacy v1, обе площадки пусты (0 ордеров),
   открытых позиций нет → миграционное окно безопасное. Файл по-прежнему не
   трогается без реальной операции (миграция in-memory сохранена).
2. **Тесты** `tests/test_paper_engine.py` — фикстуры пришлось править в
   250e2a6 (contiguous-требование integrity-гейта); расширение полей ордера
   аддитивно, но exact-keys assertions в тестах нужно проверить и расширять
   аддитивно, не ослабляя.
3. **`process_signal` требует entry == close закрытой H1-свечи** (`:789`) —
   limit-ордера по определению исполняются НЕ по close последней свечи.
   Значит pending-путь не может переиспользовать это правило как есть:
   сигнал одобряет сетап, ордер получает собственный fill-гейт. Это
   **осознанное разделение**, не нарушение single-source: сигнал остаётся от
   `signal_from_features`/`setups`, исполнение — отдельный слой.
4. **max_concurrent / one-position-per-symbol** — pending должен считаться в
   лимиты (резервирование риска), иначе перекрытие ордеров тихо превышает
   портфельный риск. Требует изменения в `validate_order` — это изменение
   Risk-поведения формально; по условиям задачи — стоп и явное одобрение
   пользователя перед этим шагом.
5. **Ночной простой тестов от scheduler'а** — фоновый поток в webui может
   влиять на детерминизм тестов; в тестах тик вызывается явно, поток —
   opt-in флагом окружения.

## 5. Risk & execution-simulation limitations (честные границы)

1. **H1 OHLC без тиков**: внутри бара последовательность событий неизвестна.
   Правило: консервативное допущение (SL раньше TP), явный `ambiguous` флаг.
   Никогда не «угадываем» по форме бара.
2. **Касание limit ≠ исполнение**: реальный market может не коснуться лимита
   на спред-глубине. Митигируется penetration-буфером ≥ configured spread.
   Точный fill-rate всё равно будет систематически завышен/занижен —
   поэтому fill-rate публикуется как research-метрика с пометкой assumption,
   не как факт.
3. **Partial fills не симулируются честно на OHLC** — предлагаю явно НЕ
   реализовывать (в задании: «where realistically simulatable» — здесь
   честный ответ: не реалистично на H1 бары). Фиксируется как ограничение.
4. **Гэпы**: исполнение по открытию бара хуже лимита — консервативно
   реализуемо; weekend-гэп FX после integrity layer уже детектируется.
5. **Спред как cost fraction, а не bid/ask**: без bid/ask данных fill-фильтр
   приближённый. Измеримо только для crypto (Kraken ticker) — кандидат в
   Phase D measured.
6. **Swap = 0 дней** в текущем paper-пути — позиционные сделки держат своп
   бесплатно; для multi-day positions нужно передавать holding days в
   `cost_r` (аддитивное исправление, влияет только на paper-статистику).

## 6. Implementation plan (независимо верифицируемые стадии)

| Стадия | Содержание | Верификация | Риск |
|---|---|---|---|
| **S1** | Модель ордера: `type/status/setup_id/expires_at` + `cancel_order()` + expiration в `mark_to_bars` (pending пока не fill'ится, только истекает/отменяется) | новые тесты; полный pytest; paper_state back-compat тест | низкий |
| **S2** | Limit/stop fill-симуляция по закрытым барам: penetration buffer, gap-fill по open, slippage, `ambiguous_exit`, pending→open→SL/TP | детерминированные тесты fill/gap/ambiguity | средний |
| **S3** | Риск-резервирование pending (учёт в max_concurrent/symbol-limit) + маржа/плечо как настроенное допущение — **одобрено владельцем 25.12, реализовано после S8** | тесты лимитов | средний, gated |
| **S4** | Автономный цикл: `POST /api/paper/tick` + opt-in фоновый поток; integrity gate перед mark | smoke + тесты тика | низкий |
| **S5** | Phase C: setup_id→executions, fill/expiry/missed/rejection статистика, setup-level vs execution-level отчёты | тесты статистики | низкий |
| **S6** | Phase D: cost scenarios + sensitivity в `costs.py` + UI-индикатор | тесты сценариев | низкий |
| **S7** | Phase E: расширение `web/paper.html` (pending/closed/fill-status/cost-status) | Node render tests | низкий |
| **S8** | Phase F: design-only doc `ExecutionAdapter` interface (без кода активации) | ревью | ноль |

Порядок исполнения: S1→S2→(S3 после одобрения)→S4→S5→S6→S7→S8; каждая стадия
коммитится отдельно и не смешивается.

## 7. Verdict

Архитектура готова к расширению аддитивно: Risk Engine авторитетен, сигналы
имеют единственный источник, paper-ядро изолировано и детерминировано, state
мигрирует без разрушения. Критичные отсутствующие блоки — pending-ордера,
жизненный цикл заявки, setup-уровень статистики, cost scenarios и
автономный тик. Наиболее чувствительная точка — S3 (риск-резервирование
pending), которая формально меняет Risk-поведение и требует явного
одобрения до реализации.


---

## 8. Статус реализации (2026-12-25)

- **S1 — реализовано** (`4dc97c8`): типы market/limit/stop, статусы
  pending/open/closed/cancelled/expired, `setup_id`/`execution_seq`,
  `expires_at`, `cancel_order`; pending уже занимает слоты существующих
  лимитов (`max_concurrent`, один ордер на символ), сам Risk Engine не
  менялся. Формальное резервирование маржи (S3) остаётся gated и ждёт
  одобрения владельца.
- **S2 — реализовано (25.12.2026)** в `paper_engine.py`:
  - fill только по закрытым H1-барам после размещения и строго до
    `expires_at`; бар на границе истечения истекает без fill;
  - penetration buffer = `spread_pct * trigger * 1.0`; касание уровня без
    проникновения на буфер не исполняет заявку;
  - limit buy/sell: fill по лимиту; гэп сквозь лимит исполняется по `open`
    (price improvement), лимитная заявка не получает цену хуже лимита;
  - stop buy/sell: гэп — по `open`, иначе по триггеру; adverse slippage =
    `spread_pct * trigger * 1.0`, зажимается в наблюдаемый диапазон
    `high/low` бара. Знак исправлен относительно черновика §3.2: для buy
    adverse slippage увеличивает цену, для sell — уменьшает; лимит не может
    исполниться хуже своего уровня;
  - `fill` хранит `price/bar_time/trigger/requested_entry/penetration/
    penetration_excess/buffer/slippage/spread_pct/model/measured=false`;
    `entry` после fill — фактическая цена, `requested_entry` — исходный
    триггер;
  - после fill SL/TP проверяются со следующего бара (путь внутри бара по
    OHLC неизвестен); при одновременном касании SL и TP в одном баре
    сохраняется консервативный SL и ставится `ambiguous_exit=true`
    (однозначный выход — `false`), в `_stats` добавлен `ambiguous_exits`;
  - `mark_to_bars` возвращает `filled`; `account="all"` суммирует по счетам.
  Проверка: `tests/test_paper_fills.py` (15 тестов), полный `pytest -q` →
  680 passed, ruff clean, node render tests ok. Partial fills остаются
  честным ограничением OHLC-симуляции.
- **S4 — реализовано (25.12.2026)** в `webui.py`:
  - `POST /api/paper/tick` (`_paper_tick_once`) — единая детерминированная
    точка: кэшированные H1-свечи → `_paper_data_quality` (fail-closed
    integrity gate) → opt-in авто-сигнал → `mark_to_bars(account="all")`;
  - тик не ходит в сеть и не выдумывает бары: только закрытые H1-бары из
    кэша; символы с `ok=false` (устаревший снимок, гэп, скачок, плохая
    атрибуция) в `mark_to_bars` не попадают и возвращаются в `data_quality`;
  - опциональный фоновый поток `paper-tick` запускается только при
    `LD_PAPER_TICK_S > 0` (по умолчанию выключен), интервал зажимается
    минимум до одной закрытой H1-свечи (3600 с); перед тиком поток
    асинхронно обновляет кэш H1 (и D1 при включённом `LD_PAPER_AUTO`),
    ждёт 15 с и вызывает тот же `_paper_tick_once`;
  - авто-сигнал (`LD_PAPER_AUTO=1`) использует существующий
    `strategy.analyze_symbol` поверх кэшированных закрытых H1/D1 (fetcher
    только из кэша), затем `strategy_intelligence.build_signal` и
    `paper_engine.process_signal`; `entry` — подтверждённый close закрытой
    H1-свечи, геометрия/направление повторно проверяются `build_signal`,
    WAIT/NO TRADE и вето Risk Engine не обходятся; `signal_id` =
    `paper-tick:<symbol>:<bar_time>` даёт идемпотентность на баре;
  - состояние тика отдаётся в `/api/health` (`paper_tick_interval_s`,
    `paper_tick_min_interval_s`, `last_paper_tick_at`,
    `last_paper_tick_count`, `last_paper_tick_error`); ошибка тика
    записывается в `last_paper_tick_error` и пробрасывается вызывающему.
  Проверка: `tests/test_paper_tick.py` (8 тестов: cache-only mark, integrity
  gate, opt-in open + duplicate replay, WAIT skip, cache-only analysis,
  честные ошибки кэша, route/health, ошибка mark); ruff clean. S3 остаётся
  gated.
- **S5 — реализовано (25.12.2026)** в `paper_engine.py` и
  `strategy_intelligence.py`:
  - `build_signal(..., setup_id=...)` присваивает `setup_id` (по умолчанию
    равен `signal_id`, можно передать общий setup для нескольких исполнений);
  - `process_signal` сохраняет `setup_id` в записи сигнала и передаёт его в
    ордер; без явного id выводит стабильный `setup:<signal_id>`;
  - `execution_seq` теперь присваивается любому ордеру с `setup_id`
    (включая market), а не только limit/stop; `None` у ручных без setup;
  - в `stats` добавлены аддитивные отчёты `setup_level` и `execution_level`:
    setup-level — `n_setups`, `n_with_signal`, `n_with_order`, `n_resolved`,
    `wins`, `winrate`/`setup_winrate`, `avg_closed_r`,
    `unassigned_signals`/`unassigned_orders`; winrate считается по setup
    (сумма `closed_r` исполнений setup > 0), независимая единица — setup;
    execution-level — `n_orders`, `n_fills`, `n_open/pending/closed/expired/
    cancelled`, `n_signals` + статусы сигналов, `fill_rate`,
    `expiration_rate`, `cancel_rate`, `signal_fill_rate`,
    `signal_expiration_rate`, `rejection_rate`, `missed_rate`;
  - у каждого rate явно указана база (`rate_bases`, `percent_0_100`),
    пустая выборка даёт `None`, а не 0; execution-level не смешивается с
    setup-level и помечен как учёт/симуляция, не измеренный факт.
  Проверка: `tests/test_paper_setup_stats.py` (4 теста: build/derived
  setup_id, группировка сигналов и bases, setup winrate при 2 исполнениях
  одного setup, legacy без setup), ruff clean. S3 gated.
- **S6 — реализовано (25.12.2026)** в `costs.py`, `strategy_intelligence.py`,
  `paper_engine.py`, `web/paper.html`:
  - `cost_scenarios()` → `base/pessimistic/optimistic` (множители 1.0×/2.0×/
    0.5× на configured `spread_pct`/`commission_pct`/`swap_pct_per_day` по
    всем символам); `_meta.measured=false`; базовый сценарий сохраняет
    per-symbol measured-флаг исходных значений, масштабированные всегда
    `measured=false`, `source=assumption_scenario`; существующие
    `symbol_costs()/cost_r()/net_r()` и их measured-флаги не изменены;
  - `expectancy_under_scenarios(trades)` считает средний net R (expectancy),
    avg cost/gross, total R, winrate, profit factor по сценариям; принимает
    список сделок или snapshot с `orders`, выводит cost_r из
    `gross_r - closed_r` при отсутствии явного `cost_r`, пропускает
    некорректные строки с явным `skipped_trades`; пустая выборка →
    `status=no_data` и `None`-метрики; все сценарные результаты
    `measured=false`, `base_costs_measured` отдельно;
  - `account_diagnostics` добавляет `cost_scenarios` и берёт
    `stress_2x_cost_net_r` из pessimistic-сценария (согласовано с
    множителем 2×); `paper_engine.snapshot` добавляет аддитивный
    `cost_scenarios` по закрытым ордерам;
  - UI-индикатор в `web/paper.html` (`#costScenarios`) показывает
    оптим./база/пессим. ожидание и явно `assumption, measured=false`; при
    отсутствии закрытых сделок — честное «ожидание не считается».
  Проверка: `tests/test_cost_scenarios.py` (5 тестов: множители и честность
  measured, measured-base → scaled-assumption, математика/пустая выборка,
  выравнивание account_diagnostics, snapshot/API), node soon render ok,
  ruff clean.
- **S7 — реализовано (25.12.2026)** в `webui.py` и `web/paper.html`:
  - аддитивный `POST /api/paper/orders/{order_id}/cancel` (`paper_cancel`):
    отменяет только `pending`-ордер через `cancel_order`, принимает
    опциональный `{reason}` (строка, обрезается до 300 символов), валидирует
    тип body (422), терминальные/открытые статусы возвращают `ok=false` с
    причиной; Risk Engine не задействован;
  - `web/paper.html`: форма получила `type` (market/limit/stop),
    `expires_at` в часах для limit/stop и необязательный `setup_id`; таблица
    ордеров показывает тип, setup_id#execution_seq, статус (pending/expired/
    cancelled/ambiguous), fill/expiry (цена/триггер/slippage или expires_at),
    издержки с флагом measured/assump, и кнопки «закрыть» (open) /
    «отменить» (pending);
  - новые KPI pending/истекло/ambiguous и строка `#execStats` с fill-rate,
    expiration, cancel, missed и явной базой orders/signals (симуляция, не
    факт); cost-индикатор S6 сохранён;
  - отмена из UI: `cancelOrder()` → POST `/cancel` → обновление снапшота,
    ошибки показываются в `#formResult`.
  Проверка: `tests/test_paper_ui_cancel.py` (4 теста: отмена/снапшот/
    статистика, default reason + open/missing, валидация body, наличие
    контролов в HTML), node soon render (17 ok, включая pending/fill/expiry/
    ambiguous/cost-колонки), ruff clean, полный `pytest -q` → 701 passed.
- **S8 — реализовано (25.12.2026, design-only)**: создан
  `docs/EXECUTION_ADAPTER.md` — контракт `ExecutionAdapter` (capabilities,
  submit с idempotency, cancel, get/list_open, reconcile, health, events),
  состояния заявки, разделение ответственности Signal/Risk/Adapter, правила
  crash-recovery и сверки, kill-switch/arming, маппинг на paper-контур,
  definition of done для будущего этапа. Кода адаптера и активации live нет;
  paper-only остаётся единственным включённым режимом. S3 по-прежнему gated
  до явного одобрения владельца и отдельного решения по марже/плечу.
- **S3 — реализовано (25.12.2026, после S8, по явному одобрению владельца
  «давай»)** в `risk_guard.py`, `sizing.py`, `paper_engine.py`,
  `config/risk_guard.json`, `web/paper.html`:
  - `margin_leverage=30` и `max_margin_pct=50.0` добавлены в
    `config/risk_guard.json`/`DEFAULT`/`sizing.DEFAULTS` как **настроенное
    допущение** (`measured=false`, `source=assumption`), не спецификация
    брокера/биржи; `margin_required()` считает
    `notional_usd = lots * contract * price * quote_to_usd`, затем
    `required_usd = notional_usd / leverage`; неточная конверсия
    (USDJPY/USDCHF/EURUSD) или невалидный конфиг — fail-closed без
    выдуманных курсов;
  - `pre_trade_check` проверяет `reserved_margin_usd + required_usd <=
    equity * max_margin_pct / 100`; в ответе `margin` с
    `required/notional/reserved_before/reserved_after/cap/allowed/
    measured=false`; превышение лимита/невалидный конфиг → veto;
  - pending и open ордера теперь вместе занимают `max_concurrent`
    (pending больше не обходит лимит) и резервируют маржу; каждый ордер
    хранит снимок `order["margin"]` как авторитетный резерв на всё время
    жизни (изменение конфига позже не переоценивает старый ордер);
    освобождение резерва происходит автоматически при cancel/expire/close
    (активны только `open`/`pending`);
  - legacy-ордера без сохранённой маржи пересчитываются по
    symbol/lots/entry, при отсутствии конверсии заявка veto-ится
    (`расчёт резерва маржи неполон`), а snapshot показывает
    `margin.status=incomplete`/`unknown_order_ids`; при валидных данных —
    `margin.status=ok`, `reserved_usd`, `pending_reserved_usd`,
    `open_reserved_usd`, `cap_usd`, `leverage`, `complete`, `measured=false`;
  - `web/paper.html`: KPI «маржа $» и строка `#marginInfo` с резервом/
    лимитом/плечом и явной пометкой `assumption, measured=false` /
    «не спецификация брокера»; при неполном расчёте — честное сообщение.
  Проверка: новый `tests/test_paper_margin_reservation.py` (6 тестов:
  assumption-математика и fail-closed, cap/reserved veto, pending-слоты и
  cancel, fill/expiry/close, сохранённый резерв при смене конфига, legacy/
  missing FX); `ruff check .` clean; полный `pytest -q` → **707 passed**;
  node soon render `17 ok` (+ margin assertions); live `/api/paper*` smoke
  выполнен после перезапуска webui. Paper-only и S8 live не активированы.

### S9 — включение автономного paper-контура внутри деска и накопление выборки (25.12.2026)

По прямой просьбе владельца автономный **paper-only** контур включён в
штатном запуске деска (`scripts/restart_webui.sh`):
`LD_PAPER_TICK_S=3600`, `LD_PAPER_AUTO=1` (переопределяются из окружения).
Брокер, реальные деньги, LIVE AUTOPILOT и `1:500` по-прежнему вне скоупа;
`var/paper_state.json` и S3-резервирование маржи не изменены.

- **Накопление выборки**: `liquidity_desk/trading/paper_samples.py` пишет
  append-only JSONL `var/paper_samples.jsonl` (`LD_PAPER_SAMPLES` — override),
  одну строку на тик: `ticked_at`, `seq`, `quality` (атрибуция, бар,
  integrity), `auto_results` / `auto_skipped` (с `d1_source` и
  `d1_integrity`), `mark`, `equity`, `margin`, `stats`, полные `orders` и
  `signals`, последние `events`. Никаких выдуманных данных; ошибка записи
  выборки не теряет уже исполненный тик и честно отражается в
  `result["sample_error"]` / `last_paper_tick_error`.
- **API**: `GET /api/paper/samples?limit=20` (новые сверху, `count`),
  `/api/health` дополнительно отдаёт `paper_samples_count` и
  `paper_samples_path`.
- **Календарь Yahoo FX (`P1-1`)**: `session_calendar(provider, asset_class)`
  и `integrity_check(..., provider=...)` различают фактический каденс
  Yahoo FX (`yahoo_fx`: закрыт Fri ≥22:00 UTC … Mon 00:00 UTC) и
  NY-якорь площадки для остальных провайдеров; `policy="reject"` и все
  пороги гэпов/скачков/сталости не ослаблены. Убирает 16 ложных
  двухчасовых «гэпов» на двухмесячном H1 без подавления реальных
  пропусков (праздничные бары по-прежнему флажатся).
- **D1-фолбэк для анализа**: Yahoo FX D1 системно отдаёт 8 невалидных
  OHLC-баров на 6 мес и отвергается `_validate_candles` (fail-closed).
  `_paper_d1_for_analysis` при отсутствии нативного D1 ресэмплирует
  валидированный `1h/6mo` кеш в дневные OHLC (`d1_source=resampled_h1_6mo`),
  требуя ≥60 дней, свежесть, точную атрибуцию, ≤6 H1-пропусков, без
  аномальных скачков и future-баров; диагностика пишется в выборку.
  Settlement/ордера по-прежнему проходят строгий `policy="reject"` на
  `1h/2mo`.
- **Защита от rate-limit**: фоновый `paper-tick` запускает обновления кеша
  со стаггером 0.5 с и отдельно дожидается H1 и D1-фолбэка до тика.
- **Честное состояние на 25.12**: Yahoo FX H1 для EURUSD/GBPJPY/GBPUSD/
  USDJPY/USDCHF отстаёт на 8–10 ч → reject-gate блокирует эти символы;
  AUDUSD и EURJPY проходят гейт и анализируются каждый тик, но канонический
  `build_signal` сейчас отдаёт WAIT/NO TRADE, поэтому ордеров пока 0.
  Выборка signals/WAIT/quality/equity при этом копится непрерывно.

- **Признаки и сводка выборки (S10)**: `auto_results` / `auto_skipped` теперь
  несут канонический набор признаков `features` (`signal`, `tradable`,
  `gate_mode`, `confluence`, `trend_h1/h4/d1/w1`, `h1_ema200`, `h4_ema50`,
  `atr_h1`, `rsi_h1`, `volume_z_d1`, уровни ликвидности, `d1_source`,
  `d1_integrity`) — только из реального `analyze_symbol`, без выдуманных
  значений. Новый `GET /api/paper/samples/summary` (`paper_samples.summary`)
  агрегирует тики, качество, WAIT/блокировки, дедуплицированные по id
  сигналы/ордера, закрытые сделки, `net_pnl_usd`, диапазон equity и источники
  D1; сам журнал остаётся append-only.

- **Живость автономного контура (S11)**: `/api/health` дополнительно отдаёт
  `last_paper_tick_sample_error` (ошибка записи выборки не роняет уже
  исполненный тик и не маскируется под успех; успешная запись очищает поле).
  `scripts/watchdog_services.sh` проверяет свежесть `last_paper_tick_at`
  (допуск `interval + 300 с` на обновление кеша, стартовый grace 180 с по
  `uptime_s`), `last_paper_tick_error` и `last_paper_tick_sample_error`; при «мёртвом» тике перезапускает `ld`
  (поддерживается `--dry-run`).
- **Целостность самой выборки (S12)**: `paper_samples.summary()` проверяет
  валидность JSONL, обязательные поля и непрерывность `seq`, отдавая
  `integrity` (`ok`, `seq_ok`, `issue_count`, `issues`); `web/paper.html`
  показывает статус журнала. Офлайн-аудит: `python scripts/paper_samples_audit.py`
  (выход 1 при повреждении, без сети и без записи).

Проверка: `ruff check .` clean; `python -m pytest -q` → **725 passed**;
node render-тесты 12/12; live `/api/health` (`paper_tick_interval_s=3600`,
`last_paper_tick_error=None`), `GET /api/paper/samples` и
`var/paper_samples.jsonl` проверены после рестарта деска.
