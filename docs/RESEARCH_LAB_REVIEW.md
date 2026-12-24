# RESEARCH LAB REVIEW

**Дата:** 2026-12-24  
**Scope:** Phase 3 результаты, workflow, reproducibility and safe promotion.
Бюджет `$0`; HOLDOUT не используется; production не меняется автоматически.

## 1. Phase 3 implementation

### `research/research_lab.py`

Version `research-lab-v2`; functions:

- `run_identity()` / `dataset_fingerprint()` produce deterministic SHA-256
  identity from spec + normalized bars + version. Same spec/data/seed gives same
  `run_id`.
- Allowed splits: `paper`, `full`, `dev`, `train`, `oos`, `test`, `validation`;
  `holdout` rejected.
- Chronological dev/oos 70/30 with `data_range` and per-split fingerprint.
- Required provenance: provider from allowed list, exact instrument fidelity,
  `interval=1h`, matching source symbol.
- Experiment kinds:
  - `reversal_payoff` via `reversal_lab.RULES/payoff`;
  - `reversion_forward` via `reversion_lab`;
  - `regime_profile` diagnostic only.
- Metrics include n, expectancy/mean ATR, winrate, bootstrap CI/p, profit factor,
  max drawdown R, recovery factor, consecutive losses, trade frequency per
  1000 bars, 2x cost stress, stability halves, regime/instrument/timeframe
  breakdown.
- Verdicts are honest: `NO_TRADES`, `INSUFFICIENT_SAMPLE`,
  `CANDIDATE_EDGE_PAPER_ONLY_NOT_INDEPENDENTLY_VALIDATED`,
  `NO_EDGE_PROVEN_PAPER_ONLY`, `DIAGNOSTIC_ONLY_NO_TRADING_SIGNAL`.
- Holm-Bonferroni multiple-testing summary.
- Append-only JSONL results, atomic write under lock; corrupt file raises.
- `autonomous_cycle()` opt-in only, idempotent/resumable, saves failed/rejected
  attempts and defers missing data.

### `research/research_orchestrator.py`

- Evidence analysis from read-only paper snapshots, research results and
  attributed bars; missing evidence recorded, not invented.
- Deterministic task prioritization.
- Hypotheses contain ID, question, supporting observations, assumptions,
  expected effect, instruments/timeframes, methodology, required data, metrics,
  confounds, acceptance/rejection criteria.
- Pair design/validate: control/experimental, one-factor-at-a-time, same
  kind/symbol/split/seed/n_boot/strategy.
- Comparison requires same dataset fingerprint; verdicts include
  `INCONCLUSIVE_INSUFFICIENT_SAMPLE`, `IMPROVEMENT_NOT_STATISTICALLY_CREDIBLE`,
  `NO_IMPROVEMENT_PROVEN`, `CANDIDATE_IMPROVEMENT_PAPER_ONLY_NOT_APPROVED`.
- Append-only registry: hypotheses/proposals/recommendations/rejected/audit
  with immutable-field conflict checks.
- Proposals advisory: `production_change_allowed=false`, no automatic activation.
- Challenges record caveats (sample, costs, split/OOS, multiple testing).
- Event triggers use Phase 2 degradation monitor and inconclusive runs.
- Pause/resume control and `max_experiments` limits.
- Full cycle opt-in, resumable; roles/report/overview built deterministically.

### CLI and UI

- `scripts/research_lab.py`: legacy run mode plus `--orchestrate` and
  `--overview`; explicit paths for results/registry/control/snapshots.
- WebUI: `/api/research/results`, `/api/research/overview`,
  `/api/research/control`, `/research`.
- UI distinguishes hypothesis/experiment/finding/recommendation and explicitly
  shows production-approved = 0.

## 2. Safety review

| Rule | Status |
|---|---|
| Offline / no network | pass |
| No paper_engine import for state mutation | pass (read-only snapshots passed by caller) |
| No orders / broker execution | pass |
| Budget $0 | pass |
| HOLDOUT rejected | pass |
| No auto production change | pass |
| Append-only records | pass |
| Failed/inconclusive preserved | pass |
| Opt-in cycles | pass |
| Deterministic identity | pass |

The lab correctly avoids a second live signal engine by reusing
`reversal_lab`/`reversion_lab` and `setups_backtest` statistics.

## 3. Workflow status

Target:

```
Hypothesis → Experiment → Isolated Version → Backtest → Baseline Comparison → OOS → Risk Review → Report → Approval
```

Implemented:

1. Evidence/tasks/hypotheses.
2. Controlled pairs, runs, compare/challenge.
3. Isolated spec/version/design.
4. Backtest through lab.
5. Baseline compare via pair results.
6. OOS split in lab.
7. Risk review via challenges/proposals.
8. Structured report.
9. Approval only via governance registry / human decision, not automatic.

Remaining gaps:

- Agent comparison experiments not implemented as first-class experiment kind.
- Performance degradation is detected, but lifecycle of a found degradation to
  governance task could be more explicit.
- Market regime classification is diagnostic; regime-based strategy switching
  must remain disabled until validated.
- No UI form for launching an experiment (deliberate safety tradeoff).
- Real measured costs not available; all research results remain paper-only.

## 4. Reproducibility assessment

Strengths:

- SHA-256 fingerprint of bars and specs.
- Seed-controlled bootstrap.
- Split and data-range metadata.
- `LAB_VERSION` and orchestrator version fields.
- Audit trail in registry.
- CLI `--now` timestamp for deterministic snapshots.

Limitations:

- The dataset provider must still supply bars; no automatic collection.
- Results depend on provider timestamps/bar-open semantics; finality not fully
  proven.
- Cost model is assumption-based; `cost_mult` stress is not measured cost.
- Bootstrap CI is reproducible, but not a proof of causal edge.

## 5. Safe promotion process

Current path:

1. Research proposal (advisory) in registry.
2. Governance change in `var/strategy_governance.json` with previous/new config,
   reason, supporting experiment, validation result.
3. Allowed activation statuses exclude active production; HOLDOUT references
   rejected.
4. Human review required.

Recommended additions:

- require `supporting_run_id` pair/control + OOS for governance proposal;
- require measured-cost evidence or explicit `costs_measured=false` caveat;
- require no open HOLDOUT reference;
- require test names covering new parameter behavior;
- require explicit rollback config in governance record.

## 6. Priority recommendations

P1:

- Add experiment kind for degradation/challenge retest using existing evidence.
- Add metrics service shared by backtest/research to avoid divergent summaries.
- Add measured-cost provenance field in every research result.

P2:

- Add agent comparison experiment kind.
- Add regime/strategy controlled pair support (still no auto-switching).
- Add experiment approvals view in UI (proposal vs governance).

P3:

- Optional UI run form with strict audit and disabled by default.
- Export research report bundle for external review.
