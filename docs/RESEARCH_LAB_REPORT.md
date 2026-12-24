# RESEARCH LAB REPORT

**Дата:** 2026-12-24  
**Задача:** STEP 2–3 verification + интеграция с торговой системой.
Детальный отчёт — `PHASE3_FINAL_REPORT.md`; здесь — фокус на workflow и
промоушен-контролях.

## 1. Research workflow — статус этапов

```
Hypothesis → Experiment Definition → Isolated Experiment → Strategy/Parameter Version
→ Backtest → Baseline Comparison → Validation → OOS → Risk Review → Report → Approval/Rejection
```

| Этап | Статус | Механизм |
|---|---|---|
| Hypothesis | ✅ | `generate_hypotheses` — полные поля, append-only registry |
| Experiment definition | ✅ | spec: experiment_id, kind, symbol, split, seed, strategy, hypothesis_id, design (role/pair_id/factor) |
| Isolation | ✅ | spec изолирован; `validate_experiment_pair` — один фактор; HOLDOUT reject |
| Version | ✅ | strategy_version из `paper_engine.STRATEGY_VERSIONS`, params_fingerprint |
| Backtest | ✅ | `reversal_payoff` / `reversion_forward` / `regime_profile` через существующие движки |
| Baseline comparison | ✅ | control/experimental pair, same dataset_fingerprint; verdicts честные |
| Validation/OOS | ✅ | chronological dev/oos 70/30, split fingerprint, Holm-Bonferroni |
| Risk review | ✅ | `challenge_results` (sample/costs/split/MT caveats) + governance review |
| Report | ✅ | structured JSON + markdown (`build_report`), append-only history |
| Approval | ✅ human-only | governance registry; AUTO-промоушен невозможен |

## 2. Reproducibility

- `run_id = SHA256(spec + dataset_fingerprint + LAB_VERSION)` — тот же вход →
  тот же id; bootstrap seed фиксирован; `--now` фиксирует timestamp.
- Dataset fingerprint покрывает нормализованные бары; provenance обязателен
  (allowed provider, exact fidelity, interval, source symbol).
- Corrupt/несогласованные записи → громкий отказ, не тихий repair.

## 3. Isolation & HOLDOUT protection

- `ALLOWED_SPLITS` не содержит holdout; HOLDOUT-спек → `rejected` + запись в
  реестре отклонённых. Tune по HOLDOUT невозможен конструктивно.
- `production_change_allowed=False` на каждом результате/proposal; governance
  допускает только неактивные статусы.
- Lab не импортирует paper_engine для записи; только read-only snapshots от
  вызывающего.

## 4. Интеграция с trading system

- Переиспользует боевые движки (`reversal_lab`, `reversion_lab`,
  `setups_backtest`) — не параллельная вселенная.
- Event triggers читают Phase 2 `degradation_monitor` по реальным paper
  snapshots → задачи рождаются из наблюдаемых weaknesses.
- Governance registry (`var/strategy_governance.json`) связывает proposal →
  previous/new config → supporting_experiment → validation_result; HOLDOUT
  ссылки отклоняются.

## 5. Промоушен-контроли (safe promotion path)

1. Research proposal (advisory) в registry.
2. Governance запись с reason/experiment/validation.
3. ACTIVE/HOLDOUT → отказ; append-only, конфликт содержимого → отказ.
4. Человек решает; код не активирует.

## 6. Ограничения и следующие шаги

- Agent-comparison experiment kind отсутствует (P2-5 в плане).
- Издержки assumption — результаты всегда paper-only; с P0-2 measured путь
  готов к подключению будущих прогонов.
- Сбор данных/планировщик выключены (opt-in only) — сознательно.
- UI-форма запуска отсутствует (safety tradeoff).

## 7. Тесты

`test_research_lab.py` (7) + `test_research_orchestrator.py` (10) — 17 passed;
включая: reproducibility/idempotency, HOLDOUT rejection, corrupt-file fail
loud, opt-in/pause/limits, CLI orchestrate/overview, overview/roles/reports.
