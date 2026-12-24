# PHASE 3 FINAL REPORT

**Дата:** 2026-12-24  
**Вердикт: COMPLETE** (в объёме offline reproducible paper-only research
цикла; полная автоматизация сбора данных и UI-форма запуска — сознательные
ограничения, задокументированные ниже).

## 1. Acceptance criteria — по пунктам

| # | Критерий | Статус | Evidence |
|---|---|---|---|
| 1 | Hypotheses создаются и трекаются | ✅ | `research_orchestrator.generate_hypotheses` — полный набор полей (ID, question, observations, expected effect, instruments/timeframes, methodology, required data, metrics, confounds, acceptance/rejection criteria); append-only registry |
| 2 | Experiments изолированы | ✅ | спеки изолированы от production; `validate_experiment_pair` требует control/experimental с одним изменённым фактором; `production_change_allowed=False` во всех результатах |
| 3 | Configurations reproducible | ✅ | `run_identity()` = SHA-256(spec + dataset_fingerprint + LAB_VERSION); seed-controlled bootstrap; `--now` фиксирует timestamp |
| 4 | Baselines preserved | ✅ | pair design (`design_experiment_pair`), сравнение только при совпадающем `dataset_fingerprint` |
| 5 | Results historically immutable | ✅ | append-only JSONL (`var/research_results.jsonl`, `var/research_registry.jsonl`); конфликт immutable-полей → ValueError; corrupt file → громкий отказ |
| 6 | HOLDOUT protected | ✅ | `ALLOWED_SPLITS` без holdout; любой HOLDOUT-спек → `rejected` + реестр отклонённых; HOLDOUT не тестируется нигде |
| 7 | Reports reproducible | ✅ | результат содержит hypothesis_id, design, data_range, provenance, cost model, bootstrap CI, Holm-Bonferroni, вердикт, limitations |
| 8 | Experimental changes не меняют production | ✅ | lab не импортирует paper_engine для записи; governance registry допускает только `PROPOSED_NOT_APPLIED`/`VALIDATED_NOT_ACTIVATED`/`REJECTED`/`REVERTED`; ACTIVE/HOLDOUT → отказ |
| 9 | Automated tests | ✅ | `tests/test_research_lab.py` (7) + `tests/test_research_orchestrator.py` (10) — все зелёные |
| 10 | Интеграция с существующими движками | ✅ | переиспользует `reversal_lab.payoff`, `reversion_lab`, `setups_backtest.holm_adjust`, `classify_regime`; не создаёт второй сигнальный/бэктест-движок |

## 2. Реализованная функциональность

- **research_lab.py v2** — deterministic `run_id`, chronological dev/oos 70/30
  split с fail-closed повторной валидацией, provenance-требования (allowed
  provider, exact fidelity, interval=1h), enriched metrics (PF, max DD R,
  recovery factor, consecutive losses, frequency, cost 2x stress, stability
  halves, regime/instrument/timeframe breakdown), Holm-Bonferroni, honest
  verdicts (`NO_TRADES`, `INSUFFICIENT_SAMPLE`,
  `CANDIDATE_EDGE_PAPER_ONLY_NOT_INDEPENDENTLY_VALIDATED`,
  `NO_EDGE_PROVEN_PAPER_ONLY`).
- **research_orchestrator.py** — evidence→tasks→hypotheses→pairs→runs→
  compare/challenge→advisory proposals→recommendations; pause/resume control;
  `max_experiments` лимиты; event triggers (через Phase 2
  `degradation_monitor`); roles/report/overview; audit-события.
- **CLI** `scripts/research_lab.py` — legacy режим + `--orchestrate` +
  `--overview`.
- **WebUI** — `/api/research/results|overview|control`, страница `/research`
  (Overview/Tasks/Hypotheses/Experiments/Comparison/Failed/Proposals/
  History/Reports), production-approved = 0 показан явно.

## 3. Ограничения (осознанные, не баги)

- Lab не собирает рыночные данные сам — dataset с атрибуцией подаёт
  вызывающий; авто-сбор/планировщик выключены (opt-in only).
- Cost model — оценка (`measured=false`); измеренный путь добавлен в P0-2
  этой сессии и может питать будущие прогоны.
- UI не имеет формы ручного запуска эксперимента — сознательное
  safety-ограничение (только CLI/API opt-in).
- Agent-comparison experiments — первый-class kind отсутствует
  (recommendation в `NEXT_STAGE_IMPLEMENTATION_PLAN.md`).

## 4. Тесты

`pytest tests/test_research_lab.py tests/test_research_orchestrator.py -q`
→ **17 passed**. Полный suite: 608 passed / 2 skipped / 1 known CRLF fail.
