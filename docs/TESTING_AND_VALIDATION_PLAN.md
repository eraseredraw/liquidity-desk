# TESTING AND VALIDATION PLAN

**Дата:** 2026-12-24  
**Objective:** cover trading correctness, data integrity, signal lifecycle,
strategy independence, risk protection, paper/backtest realism limits, AI
advisory quality and UI/API regressions with deterministic tests.

## 1. Current testing status

- `pytest --collect-only -q` → **600 tests**.
- Full run → **597 passed, 2 skipped, 1 failed**.
- Known unrelated failure:
  `tests/test_ui_shell.py::test_asset_routes_serve_f11_files`
  (Windows CRLF/LF byte compare for UI assets).
- `ruff check .` → clean.
- Node render tests: **11/11 OK**
  (`render_test`, `desk`, `desk_v2`, `desk_agents`, `desk_f15`,
  `chart`, `chart_progressive`, `strip`, `screen`, `soon_pages`,
  `portfolio`, `b2_b3`).
- Existing critical suites:
  - providers/candles: `test_provider_validation.py`, `test_chart_cache.py`;
  - signal/strategy: `test_strategy_intelligence.py`, `test_strategy_research.py`,
    `test_setups.py`, `test_zone_strategy.py`;
  - risk/sizing: `test_sizing.py`, `test_atr_risk_guard.py`,
    `test_hedge_zero_risk.py`, `test_trading_gates.py`;
  - paper: `test_paper_engine.py`, `test_paper_lifecycle.py`,
    `test_paper_trading.py`;
  - research: `test_research_lab.py`, `test_research_orchestrator.py`,
    `test_setups_backtest.py`, `test_f9_validation.py`,
    `test_f9b_validation.py`;
  - AI: `test_assistant_forecast.py`, `test_llm_review_pipeline.py`,
    `test_verdict_archive.py`, `test_calibration.py`;
  - UI/API: `test_ui_shell.py`, `test_ui_modes.py`, `test_routes.py`,
    `test_api_hardening.py`.

## 2. Coverage assessment

| Area | Current | Gap |
|---|---|---|
| Candle structural validation | strong | gap/jump/stale/finality/cross-source discrepancy tests |
| Signal geometry | strong | universal lifecycle transitions not fully covered |
| Strategy independence | good for paper accounts | no strategy state machine / progression tests |
| Risk veto/sizing | strong | venue specs/margin/liquidation missing |
| Paper lifecycle | strong | no shadow mode; partial fill/slippage absent by design |
| Backtest statistics | strong | Sharpe/Sortino/exposure missing |
| Research reproducibility | strong | agent-comparison experiment kind missing |
| AI advisory | good | no with/without-agent A/B regression test |
| UI | render + shell tests | navigation/routes for new pages incomplete; known CRLF fail |
| End-to-end | partial | no full loop fixture (data → signal → risk → paper → research) |

## 3. Required test strategy

### 3.1 Unit tests

Deterministic, no network.

- providers: OHLC validation, duplicate/naive/chronology, volume, provider
  attribution/fidelity, invalid key, broken config.
- strategy_signal: buy/sell/neutral/disabled, trend filter combinations, zone
  geometry, edge cases equal levels, zero ATR.
- risk/sizing: max/min risk, Kelly cap, anti-martingale, lot growth, missing FX,
  invalid geometry, correlation, weekly DD, ATR pause, max concurrent.
- research metrics: PF, max DD, recovery, consecutive losses, bootstrap seed,
  Holm/Bonferroni/BH, split stability.
- regime/diagnostics: 10 classes, confidence boundaries, no-lookahead.
- calibration: Brier, reliability bins, low-data flag, zone reaction.

### 3.2 Integration tests

- provider → thesis → signal → risk → paper order.
- research spec → lab run → registry → overview → governance proposal.
- paper state migration/restart with active position.
- verdict log capture/grade with deterministic fixtures.
- agent_loop routing/plan/trace with stub strategies.
- alerts two-stage lifecycle with deterministic bars.

### 3.3 API tests

- every critical route has: 200, 422 invalid body, fail-closed data state.
- write guard/basic auth/origin behavior.
- append-only registries reject duplicate conflict/HOLDOUT/ACTIVE.
- health endpoint includes service heartbeats and stale states.

### 3.4 Data validation tests

- missing candles: explicit gap count/reason; no silent fill.
- stale candles: no fresh signal.
- non-final candle: no paper settlement.
- abnormal jump: flagged/rejected by configured rule.
- duplicate candles: rejected/dedup with provenance.
- provider substitution: fidelity/proxy/none preserved.
- FX conversion missing: fail closed.

### 3.5 Signal lifecycle tests

For each transition:

- Candidate → Analyzing.
- Analyzing → Approved/Rejected with reasons.
- Approved → Active.
- Active → Completed/Expired/Cancelled/Invalidated.
- Immutable historical snapshot after transitions.
- Duplicate/conflict/expired/missed/rejected signals preserved.

### 3.6 Strategy tests

- single_entry lifecycle from setup to statistics.
- lot_acceleration progression: cap, reset, losing streak, drawdown,
  aggregate exposure, margin reserve; no martingale.
- chain candidate not auto-executing.
- strategy/version snapshot immutability.

### 3.7 Risk engine tests

- max risk per trade.
- aggregate exposure.
- margin/available/free margin when venue specs exist.
- liquidation price/buffer when specs exist.
- daily loss and max drawdown.
- concurrent positions.
- correlation matrix.
- leverage/margin utilization.
- spread/slippage/fee/funding cost impact (assumptions explicitly labeled).
- emergency stop.

### 3.8 Paper/backtest tests

- next-open fills, SL-before-TP, holding time.
- closed H1 bars only; no future bars.
- restart during active simulated trade.
- FX settlement failure retains retry-eligible bar.
- equity update behavior with missing rates.
- cost 2x stress.
- reproducible run_id with same data/spec/version.

### 3.9 Agent evaluation tests

- deterministic assistant forecast skip on no coverage/stale.
- LLM router placeholder → honest skip event.
- bull/bear/judge artifact structure.
- oracle/calibration sample-size gates.
- no AI order creation.

### 3.10 UI tests

- route availability for all public pages.
- shared shell/assets presence.
- no `:root` in new pages.
- error/loading/empty states.
- chart source/freshness badge.
- paper/research advisory labels.
- Node render tests for updated pages.

## 4. Edge-case matrix

- missing market data;
- stale market data;
- disconnected provider;
- sudden volatility;
- invalid instruments;
- insufficient margin (when specs exist);
- stop-loss gap;
- multiple simultaneous signals;
- conflicting strategies;
- conflicting agent assessments;
- daily loss limit reached;
- maximum drawdown reached;
- restart during active paper trade;
- missing FX conversion;
- corrupt JSON registries;
- duplicate experiment/run IDs;
- paused research cycle.

## 5. Validation / statistical criteria

- minimum sample sizes remain explicit (`MIN_SAMPLE`, F9/F9b gates).
- Wilson CI for winrate.
- deterministic bootstrap CI/p-values with fixed seed.
- chronological splits, no lookahead/survivorship audit.
- multiple-testing correction across variants.
- HOLDOUT remains sealed and not tunable.
- costs marked `measured=false` until real measurement.
- no profitability claim from paper/backtest without independent validation.

## 6. Acceptance gates for implementation work

- `ruff check .` clean.
- `python -m py_compile` relevant files.
- targeted tests pass.
- full pytest passes except documented baseline failure.
- Node render tests pass for changed pages.
- no secret/runtime file touched; tests use `tmp_path`.
- append-only artifacts not rewritten.
- rollback path defined.
