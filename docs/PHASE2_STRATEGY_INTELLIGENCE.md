# Phase 2 — Strategy Intelligence & Profitability Optimization

**Дата:** 2026-12-24  
**Статус:** завершена в объёме paper-only research-диагностики, симуляций и
управляемого реестра; Phase 3 выполнена отдельно; Master System Audit не
запускался.

## Цель и границы

Phase 2 добавляет измеримый слой вокруг существующего сигнального движка,
не создавая второй сигнальный движок и не заявляя прибыльность:

- `strategy.analyze_symbol` → `signal_from_features()` остаются единственным
  источником сигнала и уровней SL/TP.
- Ни одна настройка не использует sealed HOLDOUT и не меняет production-параметры,
  лимиты риска, исторические журналы или результаты F9/F9b (NO-GO).
- Режим рынка, confidence, degradation state, entry quality и exposure — только
  диагностика, не вето, не автоматический сигнал и не изменение лимитов.
- Автоматическое исполнение, broker/live и ИИ-инициатива ордеров отсутствуют;
  бюджет исследований — `$0`.

## Базовый слой (`liquidity_desk/trading/strategy_intelligence.py`)

1. **`classify_regime(bars)`** — детерминированная классификация закрытых H1-баров
   (`trend_up` / `trend_down` / `range` / `volatile` / `unknown`) по EMA20/EMA50,
   ATR14 и медианной волатильности. Валидирует OHLC-геометрию, положительные
   конечные значения, строгую хронологию; при недостатке/повреждении данных
   возвращает `unknown`. Поле `diagnostic_only=True`.
2. **`build_signal(analysis, ...)`** — конвертирует результат существующего
   `analyze_symbol` в неизменяемый paper-сигнал: `signal_id`, `strategy`,
   `strategy_version`, `symbol`, `side`, `entry`, `stop`, `tp`, `expires_at`,
   `params_fingerprint`, `params`, `features` (включая `regime`). Повторно вызывает
   `signal_from_features()` и сверяет направление и геометрию:
   `stop < entry < tp` для buy и `tp < entry < stop` для sell. Для `neutral` /
   `disabled` / `tradable=False` / несовпадения фич возвращает `None`
   (`WAIT / NO TRADE` сохраняется). Сигнал передаётся в
   `paper_engine.process_signal()` (opt-in, по умолчанию выключен).
3. **`account_diagnostics(snapshot, window=...)`** — статистика одного paper-счёта:
   `n`, `wins/losses`, `winrate_pct`, Wilson 95% ДИ, `avg_r`, bootstrap 95% ДИ
   среднего R, `net_r_sum`, `gross_r_sum`, `avg_win_r`, `avg_loss_r`, profit factor,
   денежные gross/cost/net USD, `costs_source`/`costs_measured`, плюс
   cost-sensitivity: `avg_gross_r`, `avg_cost_r`, `breakeven_cost_r` (порог
   средних издержек, при котором net expectancy обращается в ноль) и
   `stress_2x_cost_net_r` (net R при удвоении издержек). Verdict честный:
   `NO_TRADES`, `INSUFFICIENT_SAMPLE` (<30 закрытых сделок),
   `CANDIDATE_EDGE_PAPER_ONLY_NOT_INDEPENDENTLY_VALIDATED`,
   `NO_EDGE_PROVEN_PAPER_ONLY`.
4. **`compare_accounts(single_snapshot, lot_snapshot, ...)`** — сравнение
   `single_entry` и `lot_acceleration` только на пересекающемся временном окне
   закрытых сделок, с проверкой совпадения множеств символов; при недостатке
   данных — `INSUFFICIENT_DATA`; иначе
   `PAPER_ONLY_COMPARISON_NO_PROFITABILITY_CLAIM`. Никогда не объявляет
   независимую валидность или прибыльность.
5. **Append-only реестр экспериментов** (`load_experiments`,
   `register_experiment`): атомарная запись, идемпотентный повтор того же
   `experiment_id` + payload, отказ при конфликте содержимого, запрет
   `split=HOLDOUT`, фиксация версии стратегии/отпечатка параметров.
   Хранилище по умолчанию `var/strategy_experiments.json` (переопределяется
   `LD_STRATEGY_EXPERIMENTS`).

## Расширение (`liquidity_desk/trading/strategy_research.py`)

1. **Детальная модель режима** — `classify_regime_detailed` поддерживает 10
   диагностических классов (`strong_bullish_trend`, `strong_bearish_trend`,
   `weak_trend`, `sideways_range`, `high_volatility`, `low_volatility`,
   `volatility_expansion`, `volatility_compression`, `liquidity_driven`,
   `unstable_unclear`) плюс итоговый `unclear` при слабом/противоречивом
   сигнале. Confidence — детерминированная эвристика из разделения EMA,
   согласия структуры и волатильности (`confidence_is_heuristic=True`,
   `confidence_is_probability=False`); классификация использует только
   переданные закрытые бары (`avoid_future_information=True`).
   `regime_transitions` считает наблюдаемые переходы по скользящим прошлым
   окнам.
2. **Degradation monitor** — `degradation_monitor(snapshot)` возвращает
   `HEALTHY`, `WARNING`, `DEGRADED`, `SUSPENDED` или `RESEARCH_REQUIRED` по
   rolling winrate/expectancy/PF/drawdown/серии убытков, sample size и скачку
   издержек; фиксирует `reasons`/`flags`, `sample_sufficient`,
   `no_auto_change=True`, `production_change_allowed=False`. Ничего не
   останавливает и не меняет автоматически.
3. **Portfolio / exposure intelligence** — `portfolio_exposure` считает
   совокупный риск в R, концентрацию по валютам/направлениям/символам,
   дубликаты, корреляционные кластеры по переданным барам, флаги и
   `would_reject` для предлагаемой позиции; отсутствие `risk_r` трактуется
   консервативно как 1R с пометкой `assumed_1R`. Только advisory, Risk Engine
   не заменяется.
4. **Entry quality / calibration** — `entry_quality_report(snapshot)` даёт
   winrate/Wilson/avg R по RR-корзинам и выравниванию тренда. Brier,
   reliability diagram и expected calibration error считаются только при
   наличии объявленной вероятности в сигнале и выборке ≥30; эвристический
   score не считается вероятностью. При отсутствии данных возвращает
   `calibration_possible=False` и причину.
5. **Capital growth study** — `simulate_capital_growth(trades, ...)` сравнивает
   5 политик (`fixed_fractional`, `conservative_equity`,
   `volatility_adjusted`, `drawdown_adjusted`, `profit_retention`) на одной
   последовательности сделок и разных стартовых балансах. Без спецификаций
   инструмента (risk/lot per lot, min lot, lot step, margin) результат явно
   помечается `complete=False`/`approximate=True`; мартингейл запрещён.
   Детерминированный ruin — факт пути, не вероятность.
6. **Trade management comparison** — `compare_exit_policies` сравнивает на
   одних и тех же входах `fixed_tp_sl`, `trailing_stop` и `time_based_exit`
   через существующий `reversal_lab.payoff`; partial TP, несколько целей,
   break-even, structure/volatility exits явно перечислены как неподдерживаемые.
7. **Governance registry** — `load_governance` / `register_governance_change`
   ведут append-only `var/strategy_governance.json` (`LD_STRATEGY_GOVERNANCE`):
   версия, стратегия, previous/new config, причина, подтверждающий эксперимент,
   validation result и статус. Разрешены только `PROPOSED_NOT_APPLIED`,
   `VALIDATED_NOT_ACTIVATED`, `REJECTED`, `REVERTED`; `HOLDOUT` запрещён,
   production-активация невозможна.
8. **Oracle research feedback** — `oracle_feedback` формирует категории
   `observed_facts`, `statistical_findings`, `hypotheses`, `recommendations`,
   `unverified_assumptions` с `evidence_ids`; authority остаётся у
   детерминированного движка (`ai_order_authority=False`,
   `production_change_allowed=False`). Отслеживание улучшений работает только
   при переданных метриках before/after.

## WebUI API и страница (`liquidity_desk/webui.py`, `web/strategy.html`)

- `GET /api/strategy/regime?symbol=...` — базовый режим по валидным закрытым
  H1-барам; проходит `_paper_data_quality`; при плохом качестве `unknown`.
- `GET /api/strategy/regime/detailed?symbol=...` — 10-классовая диагностика,
  heuristic confidence и transitions; fail-closed при плохом качестве данных.
- `GET /api/strategy/paper` — диагностика/сравнение двух paper-счетов.
- `GET /api/strategy/research` — read-only сводка: degradation, entry quality,
  Oracle feedback, comparison, governance, experiments, ограничения.
- `GET /api/strategy/degradation`, `GET /api/strategy/quality`,
  `GET /api/strategy/exposure` — отдельные диагностические срезы.
- `GET /api/strategy/experiments`, `POST /api/strategy/experiments` — реестр;
  `HOLDOUT` и невалидные тела отклоняются с HTTP 422.
- `GET /api/strategy/governance`, `POST /api/strategy/governance` — append-only
  governance; `ACTIVE`/`HOLDOUT`/неполные записи → HTTP 422.
- `GET /strategy` — `web/strategy.html`: общий shell/CSS/strip, панели regime,
  degradation, entry quality, comparison, Oracle feedback, experiments/
  governance и ограничений.

## Тесты

- `tests/test_strategy_intelligence.py` (8 тестов): режим, сигнал/WAIT,
  `process_signal`, verdict'ы, compare_accounts, cost-sensitivity, реестр
  экспериментов, HTTP-маршруты.
- `tests/test_strategy_research.py` (9 тестов): 10 классов/confidence/
  no-lookahead/transitions, degradation states, portfolio exposure/корреляции,
  capital growth policies, entry quality/calibration, exit policies, governance,
  Oracle feedback, HTTP-маршруты и страница `/strategy`.
- Phase 3 оркестратор переиспользует Phase 2 `degradation_monitor` для
  event triggers (`tests/test_research_orchestrator.py`).

## Проверка

- Профильный набор: `pytest tests/test_research_orchestrator.py
  tests/test_research_lab.py tests/test_strategy_research.py
  tests/test_strategy_intelligence.py tests/test_paper_lifecycle.py
  tests/test_paper_engine.py -q` → **70 passed**.
- `ruff check` по research/strategy-модулям, `webui.py`, CLI и тестам →
  **All checks passed**; `py_compile` → **exit 0**; `git diff --check` → чисто.
- Полный `pytest -q` → **597 passed, 2 skipped, 1 failed** — только известный
  независимый Windows CRLF/LF тест
  `tests/test_ui_shell.py::test_asset_routes_serve_f11_files`.

## Остаточные ограничения

- Издержки остаются оценочными (`measured=false`, `source=assumption`); spread,
  slippage и swap не измерены. Cost-sensitivity показывает порог, а не
  измеренную доходность. Прибыльность не заявлена; F9/F9b остаются NO-GO.
- Разбивка метрик по торговым сессиям не реализована; диагностика по режимам
  есть в Phase 3 `research_lab` (`by_regime_diagnostic`), по инструментам —
  `by_instrument`/`by_symbol_r`, по стратегиям — `by_strategy`.
- Cap growth без спецификаций инструмента приблизителен; portfolio exposure
  не заменяет Risk Engine и не блокирует заявки; governance только фиксирует
  предложения и не активирует изменения.
- Trade management покрывает только три exit-политики на H1 OHLC; partial TP,
  intrabar path, break-even, structure/volatility exits не доказаны.
- Автоматический фоновый цикл генерации/исполнения сигналов отсутствует:
  Phase 1 opt-in контракт, запуск только явный. Автоматический research-цикл
  Phase 3 по умолчанию выключен.
- Chain E5b/E5c остаётся кандидатным генератором; сравнение `lot_acceleration`
  идёт по его paper-счету, а не по автоматическому исполнению цепочки.
