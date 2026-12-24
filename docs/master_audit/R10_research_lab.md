# REPORT 10 — AUTONOMOUS RESEARCH LAB

**Полные версии:** [`docs/PHASE3_FINAL_REPORT.md`](../PHASE3_FINAL_REPORT.md) (вердикт
**COMPLETE**, все 10 acceptance criteria), [`docs/RESEARCH_LAB_REPORT.md`](../RESEARCH_LAB_REPORT.md).

## Что уже существует (аудит модулей)

| Требование roadmap | Статус | Механизм |
|---|---|---|
| Automated hypothesis generation | ✅ | `research_orchestrator.generate_hypotheses` (полные поля, append-only) |
| Strategy variant creation | ✅ | spec: strategy/hypothesis_id/design (role/pair_id/factor), `design_experiment_pair` |
| Controlled parameter experiments | ✅ | one-factor-at-a-time, `validate_experiment_pair` |
| Market regime analysis | ✅ | `regime_profile` kind + Phase 2 10-классовые режимы |
| Independent experiment execution | ✅ | `autonomous_cycle` / `research_cycle` (opt-in, resumable) |
| Walk-forward testing | ✅ | `setups_backtest.walk_forward` (12m/3m) + chronological dev/oos split в lab |
| Statistical evaluation | ✅ | bootstrap CI/p, Wilson, PF/DD/recovery/streak/cost-stress, Holm-Bonferroni |
| Experiment versioning | ✅ | `run_id = SHA256(spec+dataset_fingerprint+LAB_VERSION)`, seeds |
| Results comparison | ✅ | `compare_runs`/`compare_paired_results` (same fingerprint) |
| Reproducibility | ✅ | fingerprint баров+спеки, `--now`, append-only JSONL |
| Automatic rejection of failed hypotheses | ✅ | honest verdicts; failed/inconclusive preserved; registry |
| Promotion only after validation | ✅ | governance registry; AUTO-деплой невозможен (`ACTIVE` rejected; `production_change_allowed=False`) |
| HOLDOUT protection | ✅ | HOLDOUT спеки → rejected + реестр |

## Что остаётся missing (честно)

1. **Agent-comparison experiment kind** — A/B агентов не first-class (P2-5).
2. **Degradation→governance автосвязь** — triggers детектируют деградацию, но
   lifecycle «degradation → governance task» не формализован end-to-end.
3. **Автоматический сбор данных** — dataset подаёт вызывающий (opt-in только).
4. **UI-форма запуска** — сознательно отсутствует (safety), CLI/API only.
5. **Measured costs в результатах** — после P0-2 механика готова; прогоны с
   measured данными ещё не выполнялись (данных нет).

## Когда переходить к Lab-расширению

Lab базовая инфраструктура **завершена и верифицирована** (17 тестов). Расширение
(агентные A/B, regime-strategy pairs) целесообразно **после** появления
measured costs — иначе все новые эксперименты упрутся в тот же
assumption-costs потолок. Приоритет поэтому: measured costs → market gaps →
venue specs → signal registry → затем Lab-расширение (P2-5).
