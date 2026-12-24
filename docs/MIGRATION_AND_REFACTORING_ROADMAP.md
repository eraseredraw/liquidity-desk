# MIGRATION AND REFACTORING ROADMAP

**Дата:** 2026-12-24  
**Principle:** small reversible steps; preserve working behavior and history;
no destructive rewrite; no production activation; Phase E only after explicit
authorization. Every step has current state, problem, solution, affected files,
dependencies, regression risk, required tests, benefit, acceptance criteria and
rollback.

Priority levels: P0 capital/correctness/data integrity, P1 essential trading
logic/reliability, P2 significant architecture/research/charting/UX, P3 polish.

---

## P0-1 — Reconcile gates, overrides and validation snapshots

- **Current:** `reports/backtest_grid.json` generated 2026-08-18; `holdout_ok`
  true for GBPJPY/EURJPY/USDCHF; `DEFAULT_GATES` only GBPJPY; config enables
  others with explicit override; README says only GBPJPY.
- **Problem:** inconsistent provenance and stale data.
- **Solution:** add snapshot-age/finality check to gates/UI; document overrides
  as owner decisions; do not silently enable/disable symbols.
- **Files:** `core/trading_gates.py`, `data/thesis.py`, `webui.py`,
  `config/sentinel_config.json`, docs.
- **Dependencies:** none.
- **Regression risk:** medium (trading gates visible in UI).
- **Tests:** gates consistency, stale snapshot warning, override preserved.
- **Benefit:** no hidden stale validation.
- **Acceptance:** every gate has reason, source and snapshot age; tests pass.
- **Rollback:** revert gate patch/config only.

## P0-2 — Explicit measured-cost path

- **Current:** costs assumptions, `measured=false`; F9/F9b NO-GO.
- **Problem:** no independent profitability validation possible.
- **Solution:** schema/validation for user-supplied MT5/broker export into
  canonical cost record; no automatic market data assumption.
- **Files:** `data/import_mt5.py`, `core/costs.py`, `data/validate_costs.py`,
  tests/docs.
- **Dependencies:** user-provided export (optional, free).
- **Regression risk:** low if additive.
- **Tests:** parser schema, missing fields fail-closed, measured flag.
- **Benefit:** removes main blocker to honest validation.
- **Acceptance:** costs record has provider/date/fields/measured=true or
  explicitly incomplete.
- **Rollback:** keep old costs.json fallback.

## P0-3 — Provider provenance/finality envelope

- **Current:** DataFrame attrs provider/source/fidelity; no per-bar finality/
  receive time.
- **Problem:** finality/freshness assumptions not explicit.
- **Solution:** add provenance envelope from `fetch()`; mark final/incomplete
  candles; no fallback fill.
- **Files:** `data/providers.py`, `data/thesis.py`, `webui.py`,
  `paper_engine.py` consumers, tests.
- **Dependencies:** P0-1.
- **Regression risk:** medium; consumers must handle envelope.
- **Tests:** provider metadata, finality, missing data, no silent substitution.
- **Benefit:** fail-closed market state.
- **Acceptance:** every dataset carries provider/source/fidelity/finality/freshness.
- **Rollback:** envelope is additive; revert consumers.

## P1-1 — Unified market data service (wrap, not rewrite)

- **Current:** direct provider/thesis imports in many modules.
- **Problem:** duplicate access and inconsistent caching.
- **Solution:** add `data/market_state.py` service around providers with
  canonical record and explicit cache; migrate consumers incrementally.
- **Files:** new `data/market_state.py`, `providers.py`, `thesis.py`, `webui.py`.
- **Dependencies:** P0-3.
- **Regression risk:** medium.
- **Tests:** contract fixtures, cached/fresh/stale, invalid provider.
- **Benefit:** single market source for analysis/UI/research.
- **Acceptance:** old direct calls still work during migration; new service tests.
- **Rollback:** revert import changes module by module.

## P1-2 — Unified signal registry/lifecycle

- **Current:** paper signals statuses + signals_log + verdict_log separate.
- **Problem:** no universal signal lifecycle/audit.
- **Solution:** append-only signal registry with
  candidate/analyzing/approved/rejected/active/completed/expired/canceled/invalidated.
- **Files:** new `core/signal_registry.py`, `paper_engine.py`, `signals_log.py`,
  webui API/UI.
- **Dependencies:** P0-3.
- **Regression risk:** medium; must not change existing signals.
- **Tests:** full transition matrix, immutable records, conflict rejection.
- **Benefit:** traceability and false-positive analysis.
- **Acceptance:** every signal has ID/version/data quality/reason/provider.
- **Rollback:** registry is additive; consumers can be reverted.

## P1-3 — Venue/spec-aware risk layer

- **Current:** risk/sizing have contract/quote but no leverage/margin/fees/funding.
- **Problem:** cannot prove venue-safe risk.
- **Solution:** `core/venue_specs.py`; optional per-symbol/venue specs;
  risk_guard/sizing return spec completeness; incomplete spec = conservative.
- **Files:** new `core/venue_specs.py`, `risk_guard.py`, `sizing.py`,
  `paper_engine.py`, tests.
- **Dependencies:** P0-2.
- **Regression risk:** medium.
- **Tests:** sizing/margin/liquidation buffer, incomplete spec fail-closed.
- **Benefit:** prepares safe multi-venue/multi-user risk.
- **Acceptance:** no venue assumption when specs missing; current paper unchanged.
- **Rollback:** revert consumers/spec flag.

## P1-4 — Shadow mode ledger

- **Current:** paper trading/backtest only.
- **Problem:** no observation-only real-time signal ledger.
- **Solution:** append-only shadow records for signals without virtual orders;
  no impact on paper positions.
- **Files:** new `trading/shadow.py`, webui API/UI, tests.
- **Dependencies:** P1-2.
- **Regression risk:** low (additive).
- **Tests:** signal recorded, no order, restart persistence.
- **Benefit:** measures signal quality without paper fills.
- **Acceptance:** shadow mode distinct from paper/backtest; advisory label.
- **Rollback:** disable feature.

## P1-5 — Strategy state machine

- **Current:** strategy lifecycle scattered.
- **Problem:** hard to reason about entry/management/exit/restart.
- **Solution:** explicit strategy state module over paper engine snapshots;
  single_entry first; lot_acceleration second.
- **Files:** new `trading/strategy_state.py`, `paper_engine.py`, tests.
- **Dependencies:** P1-2, P1-3.
- **Regression risk:** medium.
- **Tests:** setup→entry→management→exit→statistics; restart recovery.
- **Benefit:** deterministic audit and independent strategy stats.
- **Acceptance:** no production param changes; paper behavior unchanged.
- **Rollback:** disable state layer, keep paper engine.

## P2-1 — Chart adapter and overlay serializer

- **Current:** pages directly manipulate LightweightCharts.
- **Problem:** no replaceable chart boundary; overlay provenance absent.
- **Solution:** chart adapter + overlay API with IDs/method/source; no new paid
  library.
- **Files:** `web/js/chart_adapter.js`, `chart.html`, `desk.html`, `webui.py`.
- **Dependencies:** none.
- **Regression risk:** medium-high (UI).
- **Tests:** Node render tests, overlay schema.
- **Benefit:** TradingView-oriented without TradingView dependency.
- **Acceptance:** existing charts work; overlays traceable; local vendor only.
- **Rollback:** keep old pages during migration.

## P2-2 — UI navigation/legacy cleanup

- **Current:** `/strategy`, `/research` absent from shell nav; legacy pages
  duplicate; `/tv` misnamed.
- **Problem:** confusing navigation.
- **Solution:** add routes to NAV; rename/redirect `/tv`; mark legacy pages.
- **Files:** `web/shell.js`, `web/tradingview.html`, `webui.py`, docs.
- **Dependencies:** none.
- **Regression risk:** low.
- **Tests:** UI shell tests, routes.
- **Benefit:** clearer workspace.
- **Acceptance:** old routes preserved/redirected.
- **Rollback:** revert nav/page only.

## P2-3 — Backend split of `webui.py`

- **Current:** 2669-line monolith.
- **Problem:** maintainability.
- **Solution:** split FastAPI routers by domain, preserving exact URL paths and
  response contracts.
- **Files:** `webui.py` plus new `liquidity_desk/api/*.py`.
- **Dependencies:** route tests.
- **Regression risk:** medium-high; do after contract tests.
- **Tests:** full route snapshot, API hardening, UI tests.
- **Benefit:** maintainability.
- **Acceptance:** zero URL/response behavior change.
- **Rollback:** revert to monolith.

## P2-4 — Shared metrics service

- **Current:** metrics implemented in setups_backtest/research/strategy modules.
- **Problem:** possible divergence.
- **Solution:** extract PF/DD/recovery/streak/bootstrap/multiple testing into
  `core/metrics.py` and reuse.
- **Files:** `setups_backtest.py`, `research_lab.py`,
  `strategy_intelligence.py`, `strategy_research.py`.
- **Dependencies:** none.
- **Regression risk:** medium.
- **Tests:** metric parity fixtures before/after.
- **Benefit:** consistent metrics.
- **Acceptance:** numeric parity on fixtures.
- **Rollback:** revert imports.

## P2-5 — Agent A/B evaluation harness

- **Current:** oracle/calibration but no isolated agent impact.
- **Problem:** no evidence AI adds value.
- **Solution:** preregistered experiments comparing deterministic baseline vs
  +agent advisory on identical data; one-factor-at-a-time.
- **Files:** research lab/orchestrator, agent loop, tests.
- **Dependencies:** P2-4.
- **Regression risk:** low.
- **Tests:** experiment kind, no order authority, Holm correction.
- **Benefit:** data-driven agent simplification.
- **Acceptance:** agent results advisory only; no auto signal change.
- **Rollback:** feature flag.

## P3-1 — Documentation consolidation

- **Current:** README/SYSTEM_BRIEF stale; many session docs.
- **Problem:** misleading onboarding.
- **Solution:** update README/SYSTEM_BRIEF; archive superseded docs to
  `docs/archive/` or add header "superseded".
- **Files:** README.md, docs.
- **Dependencies:** none.
- **Regression risk:** low.
- **Tests:** docs link check optional.
- **Benefit:** current truth.
- **Acceptance:** no contradiction with actual routes/stack.
- **Rollback:** git revert.

## P3-2 — Dependency contract cleanup

- **Current:** numpy/matplotlib unlisted; dev tools unlisted.
- **Problem:** install not reproducible.
- **Solution:** add actual runtime dependencies and optional dev extras.
- **Files:** `pyproject.toml`, `requirements.txt`.
- **Dependencies:** none.
- **Regression risk:** low.
- **Tests:** import matrix.
- **Benefit:** reproducibility.
- **Acceptance:** fresh install works offline for tests.
- **Rollback:** revert.

## P3-3 — Memory helper consolidation

- **Current:** five `mem_*` implementations.
- **Problem:** duplicated optional dependency handling.
- **Solution:** `core/mem.py` optional adapter with env config; no behavior
  change.
- **Files:** new `core/mem.py`, journal/advice/llm modules.
- **Dependencies:** none.
- **Regression risk:** medium.
- **Tests:** mempalace absent = no-op; present = same calls.
- **Benefit:** less duplication.
- **Acceptance:** no hardcoded personal path except env default documented.
- **Rollback:** revert.

## P3-4 — Known UI CRLF/LF baseline

- **Current:** 1 UI test byte-compare failure.
- **Problem:** noisy test suite.
- **Solution:** either normalize line endings at read/serve boundary or adjust
  test to compare normalized bytes, without changing UI behavior.
- **Files:** `tests/test_ui_shell.py`, possibly `webui.py`.
- **Dependencies:** none.
- **Regression risk:** low.
- **Tests:** exact failing test.
- **Benefit:** clean suite.
- **Acceptance:** full pytest green.
- **Rollback:** revert test.

## Execution order

1. P0-1, P0-2, P0-3.
2. P1-1, P1-2, P1-3.
3. P1-4, P1-5.
4. P2-1, P2-2, P2-4.
5. P2-3, P2-5.
6. P3 tasks.

Do not combine unrelated changes. Commit only after each step passes tests and
rollback is available.
