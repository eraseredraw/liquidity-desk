# Phase 1 — Repository Audit & Paper Core Stabilization

**Дата:** 2026-12-24  
**База:** `main`, HEAD `5c4ea42`; рабочее дерево было чистым до этого аудита.  
**Статус:** Phase 1 завершена в объёме текущего ТЗ (paper-only ядро и его проверяемый
контракт). Phase 2 не начиналась; Phase 3 не завершена; Master Audit не запускался.
**Объём:** фактический код и тесты данных, signal engine, risk, backtesting,
Paper Trading, chain/lot mechanics, Oracle/AI и UI. Это аудит текущего состояния,
не подтверждение прибыльности.

## Итог

Liquidity Desk — работающий research/dashboard-проект с несколькими торговыми и
валидационными подсистемами. Он **ещё не является автономной торговой системой**:
Paper Engine требует ручную заявку, отдельные счета Single Entry и Lot Acceleration
не реализованы, а E5b/E5c создаёт кандидаты, которые подтверждаются вручную.
Текущие отчёты сохраняют F9/F9b как **NO-GO**; издержки помечены
`assumption` / `measured=false`. Автоматическую paper-торговлю нельзя объявить
готовой или прибыльной.

## Реализовано и подтверждено кодом

| Область | Фактическая реализация | Статус / ограничение |
|---|---|---|
| Рынок и universe | `core/symbols.py` задаёт 10 инструментов; есть FX, crypto, DAX и `GC=F` | Это не полный сканер Forex/Crypto/Indices/Futures; по части инструментов Kraken использует proxy или не имеет пары. |
| Источники данных | `data/providers.py`: TwelveData → Finnhub → Yahoo → Kraken, пропуск placeholder keys, короткий circuit-breaker, структурная проверка OHLC, failover и provider/source/fidelity metadata | Paper gate допускает только exact source; proxy/unknown блокируются. Bid/ask, market latency, исследовательские пропуски/выбросы не измеряются; пригодность для скальпинга не доказана. |
| Signal Engine | `strategy_signal.signal_from_features()` используется `strategy.analyze_symbol()` и `research/backtest.py` | Общая формула существует, но в `strategy_registry.py` также зарегистрированы отдельные M5/NY стратегии; нельзя считать все UI/alerts/backtests одним и тем же потоком сигналов. |
| Качество сигналов | `trading/indicator.py` формирует объяснимый композитный score и помечает его не вероятностью | Веса заданы константами, калибровка entry-score на независимой выборке не доказана. |
| Риск / размер | `core/sizing.py`, `core/risk_guard.py`, `core/trading_gates.py`; holdout gates, hard cap риска, sizing и проверки позиций | Нет полного набора отдельно настроенных daily loss / max equity DD / consecutive-loss / max exposure ограничений для Paper Engine. В legacy risk wrapper некоторые ошибки обработки состояния fail-open. |
| Backtesting | `research/backtest.py`, `trading/setups_backtest.py`, F9/F9b протоколы; DEV/OOS/HOLDOUT, bootstrap/Wilson и multiple-testing артефакты присутствуют в setup validation | Legacy daily backtest не учитывает costs и не является DEV/OOS/HOLDOUT доказательством; выводы нельзя переносить между движками. Существующие зафиксированные F9/F9b — NO-GO. |
| Paper Trading | `trading/paper_engine.py`, `/paper`, `/api/paper/*`; JSON persistence, manual open/close, Risk Engine, cost provenance, fail-closed H1 quality gate, завершённые H1 SL/TP и stop-first при двойном касании | Одна общая equity/order book; стратегия не генерирует заявки автоматически, нет разделения Single Entry/LOT ACCELERATION, missed-signal lifecycle и стратегии/версии в неизменяемом снимке. Старый `paper_trading.py` (удалён 31.12.2026) писал отдельный legacy journal и не был подключён. |
| Lot Acceleration | `trading/chain.py` умеет оценивать/эмитить E5b/E5c кандидаты и проверять формулы/лимиты | В коде явно указано, что chain не открывает legs и не пишет фактические сделки; независимого paper-счёта/статистики нет. Это не завершённая автоматическая система. |
| Oracle / agents | Есть forecast, verdict review, Oracle outcome tooling, agent loop и LLM review | Oracle-модули решают разные задачи; нет доказанного закрытого цикла «сделка → причина → независимая проверка → безопасное предложение изменения». AI не должен быть источником риска/исполнения. |
| UI / API | Desk, screener, chart, reviews, Oracle и Paper terminal имеют маршруты и тесты | Это диагностические страницы; исследовательский dashboard и оба независимых strategy accounts отсутствуют. |

## Приоритетные проблемы

### CRITICAL

1. **Нет автоматического paper lifecycle.** `paper_engine.place_order()` вызывается
   только явным `POST /api/paper/orders`; `paper.html` — ручная форма. Включать
   стратегии без сигнального quality gate и подтверждённой свежести небезопасно.
2. **Добавлен минимальный fail-closed Paper Data Quality Gate; интеграция ещё
   требует проверки.** Он требует свежий cache, известный provider/source ticker,
   exact fidelity и корректные упорядоченные OHLC; выбирает последнюю завершённую
   H1-свечу, а незакрытые бары не участвуют в цене/mark. Остались проверки
   provider timestamp semantics и поведения старых disk cache snapshots.
3. **Нет независимости стратегий.** Текущий paper state один; стратегия, версия,
   сигнал и счёт не формируют обязательный изолированный ключ статистики.
4. **Статистического допуска к реальным заявлениям нет.** Репозиторий сам
   фиксирует F9/F9b NO-GO и оценочные costs; положительная прибыльность не
   подтверждена.

### HIGH

1. **Исправлено в этом этапе:** `mark_to_bars()` мог проверять старую историю,
   включая бары до открытия ордера, и закрыть новую позицию задним числом.
2. **Исправлено в этом этапе:** денежный Paper PnL вычитал cost как долю от
   фактического gross PnL, тогда как net R вычитал cost от начального риска;
   при нулевом gross PnL комиссии в USD фактически исчезали. Теперь gross PnL,
   денежная стоимость издержек и net PnL записываются раздельно.
3. **Устаревшая валидация по движку.** Есть несколько backtest реализаций с
   разными моделями данных/издержек; до автоматизации нужно зафиксировать один
   воспроизводимый evaluation path и не трактовать legacy отчёт как net result.
4. **Защитные лимиты неполны для поставленной LOT ACCELERATION задачи.** В
   конфиге есть недельный DD/max concurrent/risk cap и chain depth/growth cap,
   но полный отдельный paper-control профиль и сравнимый trade lifecycle отсутствуют.

### MEDIUM

1. Universe из 10 символов ограничивает global scan; `GC=F` и крипто/FX proxy
   нельзя без маркировки считать взаимозаменяемыми рынками.
2. `indicator.py` явно называет score эвристикой, но её веса не откалиброваны;
   любые score buckets требуют отдельного OOS исследования.
3. Нет автоматического regime registry и раздельных метрик по regime/session/
   entry pattern для двух стратегий.
4. Paper модель использует H1 OHLC и оценочные costs; нет тиков, bid/ask,
   partial fills, подтверждённых slippage и swap. Денежный результат неполон.

### LOW

1. Некоторые исторические документы/инвентари старше текущих UI и Paper Engine;
   обновлять их нужно точечно, не переписывая архивные результаты.
2. Полный Windows pytest имеет известный независимый тест сравнения asset bytes,
   чувствительный к CRLF/LF.

## Реализовано в Phase 1 (итог)

- **Paper Engine v2 (`liquidity_desk/trading/paper_engine.py`).** Файл состояния
  хранит независимые счета `single_entry` (прежний корневой формат сохранён) и
  `lot_acceleration` (`accounts.lot_acceleration`): собственные cash/equity,
  realized PnL/R, ордера, события, сигналы и статистика. Каждый ордер несёт
  неизменяемые `strategy`, `strategy_version`, `signal_id`, `signal` и снимок
  `data_quality`; метаданные не переписываются при settlement.
- **Безопасная миграция.** v1 `paper_state.json` читается в память без перезаписи
  файла; открытая позиция, ордера и cash сохраняются один-в-один. Запись файла
  происходит только при реальной операции; `lot_acceleration` стартует отдельно
  с собственным equity и пустым журналом.
- **Risk Engine остаётся авторитетом.** Оба счёта проходят
  `risk_guard.pre_trade_check` / `sizing.size_trade`; лимиты (`max_concurrent`,
  недельный DD, holdout gate, минимальный лот, FX-конверсия) считаются по
  выбранному счёту. Чужая стратегия в счёт не маршрутизируется.
- **Opt-in автоматический paper-only lifecycle.** `process_signal()` выключен по
  умолчанию; включается только явным `enabled=True` или `LD_PAPER_AUTO=1`.
  Принимает сигнал только с подтверждённым `_paper_data_quality` (та же закрытая
  H1-свеча, цена входа совпадает с её close), создаёт бумажный ордер через
  Risk Engine. Дубликаты (`opened`/терминальные), конфликт снимка по тому же
  `signal_id`, истёкший сигнал (`expired`), устаревшая свеча (`missed`), плохое
  качество/вето (`rejected`) фиксируются без повторного/ложного входа. Брокер,
  реальные деньги и ИИ-инициатива входа отсутствуют.
- **Восстановление.** Открытые ордера, `marked_bars`, счета и записи сигналов
  переживают перезапуск (читаются из файла); повторный сигнал/бар после
  рестарта — no-op. `mark_to_bars(account="all")` обслуживает оба счёта, а
  ручной/автоматический вход и закрытие находят ордер по его счёту.
- **WebUI.** `/api/paper` принимает `account`; `/api/paper/orders` и
  `/api/paper/validate` маршрутизируют счёт из тела; закрытие находит счёт по
  id ордера; `/api/paper/mark` обслуживает оба счёта. Ручной поток и формат
  ответа по умолчанию (`single_entry`) сохранены.

Остаточные ограничения Phase 1 (не скрываются):
- Автоматический lifecycle — движковый контракт, а не запущенный фоновый
  планировщик; генерация сигналов стратегий и сравнение качества — предмет Phase 2.
- Chain E5b/E5c остаётся генератором кандидатов; автоматическое исполнение
  цепочки в `lot_acceleration` не включено до отдельной проверки риск-лимитов.
- Timestamp H1-свечей по-прежнему трактуется как время открытия бара и
  завершается на `time + 3600`; провайдер не сертифицирует финальность, поэтому
  автоматический режим намеренно выключен по умолчанию.
- Paper-исполнение остаётся H1-моделью с оценочными издержками `measured=false`;
  bid/ask, slippage и swap не измерены. Доходность не заявляется, F9/F9b — NO-GO.

## Исправление текущего этапа и проверка

Файлы изменены:

- `liquidity_desk/trading/paper_engine.py` — v2 счета/миграция, метаданные
  ордера, account-aware API, opt-in `process_signal`, восстановление, статистика
  по каждому счёту.
- `liquidity_desk/webui.py` — account-маршрутизация paper API и mark по всем
  счетам.
- `tests/test_paper_lifecycle.py` — 8 регрессий: миграция без перезаписи,
  изоляция счетов/settlement, неизменяемые снимки, выключенный по умолчанию
  auto, opened/duplicate/conflict, expired/missed/rejected, restart recovery,
  webui account routing.
- `liquidity_desk/trading/paper_engine.py`, `tests/test_paper_engine.py` — ранее:
  pre-entry bars, денежные costs, fail-closed H1 quality gate.
- `liquidity_desk/core/risk_guard.py`, `liquidity_desk/core/sizing.py`,
  `liquidity_desk/trading/alerts.py` — обязательные FX conversion quotes теперь
  передаются в sizing; отсутствующий USDJPY/USDCHF/EURUSD больше не должен
  молча заменяться примерным курсом. Это всё ещё paper/account-currency
  упрощение, не универсальный multi-user capital engine.
- `docs/PHASE1_AUDIT.md` — этот отчёт.

Проверки текущего diff:

- `pytest tests/test_paper_lifecycle.py tests/test_paper_engine.py
  tests/test_provider_validation.py tests/test_chart_cache.py tests/test_routes.py
  tests/test_hedge_zero_risk.py tests/test_sizing.py tests/test_alerts.py -q`
  → **108 passed**.
- `ruff check` по изменённым модулям/тестам → **All checks passed**.
- `python -m py_compile` paper_engine/webui/providers/alerts/sizing/risk_guard →
  **exit 0**.
- Полный `pytest -q` → **562 passed, 2 skipped, 1 failed**.
  Единственный fail: `tests/test_ui_shell.py::test_asset_routes_serve_f11_files`
  сравнивает CSS byte-for-byte и падает из-за CRLF/LF в Windows checkout; UI
  assets не менялись.
- `git diff --check` → чисто (проверено перед коммитом ниже).

## Сохранность и бюджет

- До изменений дерево было чистым на `main`; пользовательский `var/paper_state.json`
  существует и содержит одну открытую позицию. Файл не изменялся этим аудитом;
  тесты используют `tmp_path`.
- Новые зависимости, платные API, подписки и внешняя инфраструктура не добавлялись.
- Никакие F9/F9b/HOLDOUT-артефакты не менялись.

## Следующие шаги (Phase 2, не начата в этом отчёте)

1. Strategy Intelligence & Profitability Optimization: единый генератор сигналов
   из существующего `signal_from_features()`, не создавая второй движок и не
   трогая sealed HOLDOUT / F9/F9b.
2. Сравнивать SINGLE ENTRY и LOT ACCELERATION на одинаковых данных/издержках/
   временных окнах, публиковать размер выборки, неопределённость и версии.
3. Работать только с paper-контуром; никакая оптимизация не является заявлением
   о прибыльности без независимой OOS-валидации.
4. Master System Audit (Phase A–D, 16 отчётов) начинать только после завершения
   Phase 3; крупный рефакторинг — после ревью отчётов и отдельной авторизации.
