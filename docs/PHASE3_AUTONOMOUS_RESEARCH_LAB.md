# Phase 3 — Autonomous Research Lab

**Дата:** 2026-12-24  
**Статус:** завершена в объёме paper-only offline research-цикла, оркестратора,
гипотез, дизайна экспериментов, оценки, реестров, предложений и Research UI.
Master System Audit этим документом не запускался.

## Назначение

Phase 3 добавляет офлайн-оркестратор воспроизводимых paper-only исследований
поверх существующих движков (`reversal_lab`, `reversion_lab`,
`setups_backtest`, `strategy_intelligence.classify_regime`), не создавая второй
сигнальный или бэктест-движок.

Жёсткие ограничения соблюдены:

- **Только офлайн.** Модули не делают сетевых запросов и не импортируют
  `paper_engine` (кроме read-only WebUI-маршрута, который передаёт снимки);
  данные и атрибуцию передаёт вызывающая сторона.
- **Нулевой бюджет.** `budget_usd=0.0` в каждом результате, summary, overview и
  отчёте; платные API/подписки/внешняя инфраструктура не используются.
- **Fail-closed.** Нужны валидные последовательные 1h OHLC-бары (>=120),
  положительные конечные значения, корректная геометрия high/low и
  подтверждённая атрибуция (`provider` из разрешённого списка,
  `instrument_fidelity=exact`, `interval=1h`, совпадающий символ источника).
  Иначе — `invalid_data`/`invalid_provenance`, без подстановок.
- **HOLDOUT sealed.** Любой `split`, содержащий `holdout`, отклоняется
  (`rejected`), включая реестр отклонённых экспериментов.
- **Никакой торговли.** Модули не пишут ордера, не меняют
  `var/paper_state.json`, production-стратегии или лимиты риска; в результате
  `paper_only=true`, `auto_order_execution=false`, `broker_execution=false`.
- **Opt-in.** `autonomous_cycle()` / `research_cycle()` выключены по умолчанию;
  включаются явным `enabled=True` или `LD_RESEARCH_LAB=1`; явный `enabled=False`
  переопределяет env. CLI-запуск — сам по себе явный выбор оператора.

## Реализовано

### `liquidity_desk/research/research_lab.py`

- **`run_identity` / `dataset_fingerprint`** — SHA-256 отпечаток нормализованных
  баров и `run_id = hash(spec + dataset_fingerprint + LAB_VERSION)`; одинаковые
  спека, данные и seed дают одинаковый `run_id`.
- **Хронологические split'ы**: `paper`/`full`, `dev`/`train` (первые 70% баров)
  и `oos`/`test`/`validation` (последние 30%); после split'а бары повторно
  валидируются fail-closed (минимум 120), в результате фиксируются
  `data_range` (start/end/bars/source_bars/timeframe) и отдельный
  `dataset_fingerprint`; `HOLDOUT` запрещён.
- **Стратегии и дизайн**: `strategy` (`single_entry` / `lot_acceleration`),
  `hypothesis_id`, `design` (`role=control|experimental|exploratory`, `pair_id`,
  `factor`) входят в спеку и `run_id`; `strategy_version` берётся из
  `paper_engine.STRATEGY_VERSIONS` без импорта движка.
- **Виды экспериментов (`SUPPORTED_KINDS`)**:
  - `reversal_payoff` — правило из `reversal_lab.RULES` + канонический
    `reversal_lab.payoff`; метрики: `n`, `exp_atr`, `med_atr`, `win_pct`,
    `avg_win_atr`, `avg_loss_atr`, bootstrap 95% ДИ, односторонний bootstrap
    p-value, `profit_factor`, `max_drawdown_r`, `recovery_factor`,
    `consecutive_losses_max`, `trade_frequency_per_1000_bars`, cost stress 2x,
    стабильность по половинам, диагностика по режимам, `by_instrument`,
    `by_timeframe`.
  - `reversion_forward` — `reversion_lab.events` + `reversion_lab.forward` с тем
    же набором метрик риска/издержек/стабильности.
  - `regime_profile` — диагностическое распределение режимов по окнам
    `classify_regime`; вердикт `DIAGNOSTIC_ONLY_NO_TRADING_SIGNAL`.
- **Честные вердикты**: `NO_TRADES`, `INSUFFICIENT_SAMPLE` (<30),
  `CANDIDATE_EDGE_PAPER_ONLY_NOT_INDEPENDENTLY_VALIDATED` (n>=30, оценка >0 и
  нижняя граница bootstrap >0), `NO_EDGE_PROVEN_PAPER_ONLY`; для режимов —
  `DIAGNOSTIC_ONLY_NO_TRADING_SIGNAL`. В каждом результате `note` прямо
  указывает, что это не независимая валидация и не заявление о прибыльности;
  F9/F9b остаются NO-GO.
- **Издержки**: `costs_measured=false`, `cost_model` фиксирует spread+commission
  из `lock_grid.SPECS`, swap не применяется; `cost_mult=2.0` — стресс-тест.
- **Append-only JSONL** (`var/research_results.jsonl`, env
  `LD_RESEARCH_RESULTS`): атомарная дозапись под локом, `load_results()`
  игнорирует дубликаты `run_id`, но падает громко (`ValueError`) на битом JSON
  или неверной схеме.
- **`autonomous_cycle(specs, bars, provenance, ...)`** — возобновляемый цикл:
  сортирует спеки по `experiment_id`, валидирует, пропускает уже выполненные
  `run_id`, отклоняет невалидные спеки, откладывает отсутствующие/невалидные
  данные для повторной попытки, собирает `errors` без проглатывания.
- **`results_summary`** — агрегаты по вердиктам/видам/стратегиям, список
  failed/inconclusive `run_id`, Holm-Bonferroni поправка на множественное
  тестирование через `setups_backtest.holm_adjust`, `budget_usd=0.0`.

### `liquidity_desk/research/research_orchestrator.py`

- **Evidence analysis** (`analyze_evidence`): наблюдаемые факты и weaknesses
  только из переданных read-only снимков, research-результатов и атрибутированных
  баров; отсутствие снимка/данных фиксируется как факт `ok=false/observed=false`,
  а не домысливается; сравнение счетов — только на общем окне.
- **Приоритизация задач** (`prioritize_tasks`): детерминированный
  `priority_score` из severity, expected information value и practical relevance.
- **Генерация гипотез** (`generate_hypotheses`): каждая гипотеза содержит
  `hypothesis_id`, research question, supporting observations/observed facts,
  assumptions, expected effect, instruments, timeframes, methodology, required
  data, evaluation metrics, confounds, acceptance/rejection criteria,
  `production_change_allowed=false`, `validation_required=true`.
- **Experiment design engine** (`design_experiment_pair`,
  `validate_experiment_pair`, `compare_runs`, `compare_paired_results`): pair
  control/experimental, проверка изменения ровно одного фактора и одинаковых
  kind/symbol/split/seed/strategy; сравнение только при совпадающем
  `dataset_fingerprint`; вердикты `INCONCLUSIVE_INSUFFICIENT_SAMPLE`,
  `IMPROVEMENT_NOT_STATISTICALLY_CREDIBLE`, `NO_IMPROVEMENT_PROVEN`,
  `CANDIDATE_IMPROVEMENT_PAPER_ONLY_NOT_APPROVED`; production change запрещён.
- **Append-only registry** (`JSONL`: `var/research_registry.jsonl`): гипотезы,
  предложения, рекомендации, отклонённые эксперименты и audit-события; конфликт
  неизменяемых полей → `ValueError`; corrupt file → громкий отказ.
- **Proposals / challenges / recommendations / reports**:
  `build_proposals` для обеих стратегий отдельно (evidence ids, run ids,
  `PROPOSED_NOT_APPLIED`, `production_change_allowed=false`), `challenge_results`
  (caveats по sample, costs, split/OOS, множественному тестированию),
  `recommend_next_experiments` (untested / insufficient / candidate → OOS),
  `build_report` (structured JSON + markdown, production-approved=0).
- **Event triggers**: `detect_research_triggers` — значимая деградация
  стратегии (из Phase 2 `degradation_monitor`) и inconclusive прогоны.
- **Pause/resume и лимиты**: `load_control` / `set_research_paused` (атомарный
  control JSON), `research_cycle(..., max_experiments=1..20)`; paused → цикл
  ничего не запускает; over-limit спеки попадают в `deferred_over_limit`.
- **`research_cycle`** — полный цикл observe→hypothesize→design→run→evaluate→
  challenge→save→recommend, с audit-событиями, идемпотентным повтором и
  сохранением отказов.

### `scripts/research_lab.py`

Явный офлайн-CLI: `--dataset` (JSON с `data` + `provenance`), `--specs`
(список или `{"specs": [...]}`), `--results`, `--registry`, `--control`,
`--single-snapshot` / `--lot-snapshot` (read-only JSON),
`--max-experiments`, `--now`, `--orchestrate` (полный цикл оркестратора),
`--overview` (read-only JSON overview + report). Exit 0 при `ok`, 1 при ошибках.

### WebUI

- `GET /api/research/results` — результаты и summary из append-only файла;
  битый файл → HTTP 422.
- `GET /api/research/overview` — read-only overview: control state, summary,
  evidence, tasks, hypotheses, experiments, comparisons, challenges, failed &
  rejected experiments, proposals, recommendations, history/audit, triggers,
  roles, reports, limitations. Read-only paper snapshots; ошибки снимков
  возвращаются как `snapshot_error`, не скрываются.
- `POST /api/research/control` — явная pause/resume оператора с audit-записью;
  невалидное тело → HTTP 422.
- `GET /research` — `web/research.html`: Overview, Tasks, Hypotheses,
  Experiments, Comparison/Challenges, Failed & Rejected, Proposals,
  Recommendations, Audit/History, Reports, Limitations; различает
  Hypothesis / Experiment / Finding / Recommendation / Production-approved (0).
- Ссылки на `/research` добавлены в `/paper` и `/strategy`.

## Тесты

- `tests/test_research_lab.py` — 7 тестов: детерминизм/идемпотентность,
  reversion/regime, fail-closed/HOLDOUT, opt-in/resume/deferred, corrupt file,
  HTTP-маршрут, CLI.
- `tests/test_research_orchestrator.py` — 10 тестов: evidence/hypotheses,
  registry append-only/audit, dev/oos split и безопасность spec'ов,
  риск-метрики/cost stress/Holm, controlled pair/compare/challenges,
  advisory proposals, opt-in/pause/limits/resume/fail-closed cycle, overview
  page/control route/corrupt file, CLI `--orchestrate`/`--overview`.

## Проверка

- `pytest tests/test_research_orchestrator.py tests/test_research_lab.py
  tests/test_strategy_research.py tests/test_strategy_intelligence.py
  tests/test_paper_lifecycle.py tests/test_paper_engine.py -q` →
  **70 passed** (на момент обновления доков; финальный прогон — ниже в отчёте).
- `ruff check` по `research_lab.py`, `research_orchestrator.py`,
  `strategy_research.py`, `webui.py`, `scripts/research_lab.py` и тестам →
  **All checks passed**.

## Остаточные ограничения

- Лаб не собирает рыночные данные сам: датасет с атрибуцией подаётся
  вызывающей стороной; автоматический сбор/обновление данных и встроенный
  планировщик не включены (расписание — внешний вызов CLI/API, только opt-in).
- Профиль издержек — модель `lock_grid.SPECS` без swap и без измеренных
  bid/ask/slippage; `cost_mult` позволяет стресс-тест, но не заменяет
  измеренные издержки.
- Результаты — исследовательские paper-only сигналы; независимой OOS-валидации
  нет, прибыльность не заявляется. Lot Acceleration bar-эксперименты в
  `suggest_experiment_specs` не генерируются автоматически (исследуется через
  paper snapshot/weaknesses/proposals).
- `research_orchestrator` использует `reversal_lab`/`reversion_lab` как
  существующий бэктест-слой; tick-level partial fills, intrabar path и
  realistic slippage не моделируются.
- UI не имеет формы ручного запуска эксперимента (запуск только CLI/API opt-in);
  это сознательное ограничение безопасности.
