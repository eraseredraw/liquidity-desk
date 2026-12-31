# OVERNIGHT MASTER REPORT — Liquidity Desk (2026-12-26)

Scope: `LIQUIDITY DESK — OVERNIGHT MASTER DEVELOPMENT`, Phase A→N.
Budget: `$0`. No paid API, no subscription, no live broker, no real order execution, no push to remote.

## 1. Starting repository HEAD
`e51b333` (`docs(audit): add R15 handoff report with full change description`), local `main`, clean tree at start.

## 2. Ending repository HEAD
`0c5c68b` (`feat(ui): read-only diagnostics view for local diagnostic APIs`), following
`688c520` (provider capability matrix), `f4a67a5` (ledger comparison),
`fec9321` (open-order excursions), `b3aa8ef` (documentation), `07afab9` and
`7878407` (Phase J/M follow-ups). Local `main`, no push.

## 3. Working tree status
Clean at commit time. `var/paper_state.json` and all user runtime state, paper journals, historical signals, append-only records, F9/F9b reports and sealed HOLDOUT artifacts untouched; tests use `tmp_path` or pure in-memory fixtures.

## 4. Completed phases
Nine independently verified phase commits plus two follow-up Phase J/M commits:

| Commit | Phase | Deliverable |
|---|---|---|
| `74e4eca` | A | `docs/OVERNIGHT_ARCHITECTURE_MAP.md` reconciles actual code vs older audits; 2 wall-clock-dependent tests in `tests/test_data_integrity.py` fixed |
| `59fe33c` | B | `core/venue_specs.py` opt-in `LD_VENUE_SPECS`; `core/sizing.py` `size_trade(..., venue_spec=None)`; incomplete = conservative; `tests/test_venue_specs.py` (8) |
| `f6c02b6` | C/D | `core/scenario_diagnostics.py` explicit bull/bear/neutral supporting/contradicting evidence, H1-close invalidation, MTF confluence, selection rationale, heuristic-only confidence, WAIT default; read-only `/api/scenario/diagnostics`; `tests/test_scenario_diagnostics.py` (5) |
| `5a12382` | E/F | `research/lifecycle_audit.py` read-only SINGLE ENTRY / LOT ACCELERATION field-coverage and invariant audit + bounded win-gated anti-martingale growth comparison with tail-risk/ruin diagnostics; `tests/test_lifecycle_audit.py` (6) |
| `0f44a60` | G | `core/signal_registry.py` append-only `var/signal_registry.jsonl` (`LD_SIGNAL_REGISTRY`, `LD_SIGNAL_REGISTRY_ENABLE`); opt-in `paper_engine.process_signal` mirror; read-only `/api/venue-specs`, `/api/signal-registry`, `/api/signal-registry/{signal_id}`; `tests/test_signal_registry.py` (6) |
| `d443d8d` | H | `trading/shadow_mode.py` observation-only append-only `var/shadow_mode.jsonl` (`LD_SHADOW_MODE`, `LD_SHADOW_MODE_ENABLE`), MFE/MAE in R and %, conservative same-bar SL tie-break, `MIN_SAMPLE=30`; `/api/shadow-mode`; `tests/test_shadow_mode.py` (6) |
| `c64def6` | K | `research/filter_contribution.py` one-factor baseline ± filter contrasts on one shared candidate table, Holm correction, paired bootstrap, stability by symbol/regime, mandatory `data_quality`/`risk_engine`, HOLDOUT rejection; `tests/test_filter_contribution.py` (3) |
| `a714877` | L | `research/agent_ab.py` preregistered advisory agent A/B (baseline / individual / combinations), identical candidates/outcomes, separate DEV/OOS Holm families, latency/cost accounting, no LLM/network calls; `tests/test_agent_ab.py` (3) |
| `f20da91` | M | `core/metrics.py` shared deterministic `session_of`, `max_drawdown`, `sharpe_sortino`, `summarize_trades`, `equity_metrics`, `from_paper_orders`, `from_shadow_observations`, `combined_report`; `/api/metrics`; end-to-end deterministic fixture; `tests/test_metrics.py` (6) |
| `07afab9` | J (follow-up) | Order-level observed post-entry MFE/MAE (`mfe_r`, `mae_r`, `mfe_pct`, `mae_pct`, `mfe_mae_bars`, `mfe_mae_source`) on closed paper orders; recorded `marked_bars` OHLC with legacy-int backwards compatibility; `_stats` aggregates; `tests/test_paper_mfe_mae.py` (5) |
| `7878407` | J/M (follow-up) | Harmonized positive-magnitude MFE/MAE convention across paper, shadow, lifecycle audit and shared metrics; `core/exit_diagnostics.py` giveback / MFE capture / bounds anomalies wired into `/api/metrics`; `tests/test_exit_diagnostics.py` (4) |
| `688c520` | continuation | `data/provider_capabilities.py` read-only provider × symbol × interval capability matrix from actual provider constants (no network, no key leakage); `/api/provider-capabilities`; `tests/test_provider_capabilities.py` (5) |
| `f4a67a5` | continuation | `research/lifecycle_comparison.py` read-only paired `single_entry` vs `lot_acceleration` ledger comparison on shared metrics/exit diagnostics + lifecycle audit; `/api/lifecycle-comparison`; `tests/test_lifecycle_comparison.py` (5) |
| `fec9321` | continuation | `core/exit_diagnostics.py open_order_excursions` read-only running MFE/MAE on open paper orders from real `marked_bars` (no fabrication, no order mutation), wired into `combined_report` / `/api/metrics`; 2 new tests in `tests/test_exit_diagnostics.py` |
| `0c5c68b` | continuation | `/diagnostics` read-only UI page consolidating `/api/provider-capabilities`, `/api/metrics`, `/api/lifecycle-comparison` with shell nav/i18n; `tests/diagnostics_render_test.mjs` + route test |

All new capabilities are additive, opt-in where they touch runtime state, and disabled by default. No production strategy, risk limit, gate, or S3 reservation behavior changed.

## 5. Partially completed phases
- **Phase I (Autonomous Paper Trading research loop):** verified wired only for `single_entry` via `webui._paper_auto_tick` + opt-in `paper_engine.process_signal` (`LD_PAPER_AUTO=1`). `paper_trading.py` (removed 31.12.2026) was unwired; `lot_acceleration` has no autonomous loop; no AI agent creates or approves orders. No code added this session.
- **Phase J (Position management and execution simulation):** verified existing lifecycle (market/limit/stop entry, fixed SL/TP, conservative H1 settlement, swap accrual, pending expiry/cancel). Added order-level MFE/MAE from real post-entry closed-bar OHLC (never fabricated), shared positive-magnitude convention, and read-only exit-efficiency diagnostics. Formal design spec `docs/POSITION_MANAGEMENT_SPEC.md` defines partial TP, break-even, trailing stop with conservative same-bar tie-break and acceptance tests; **no execution simulation or risk-reservation change activated**.
- **Phase N (Documentation and UI integration):** this report, `.opencode/CHECKPOINT.md`, `docs/TASKS.md`, minimal README correction. Read-only API endpoints added in earlier phases; no decorative UI redesign.

## 6. Phases not started
None by name; no new implementation for Phase I or Phase J beyond the verification/diagnostics noted above. Independent validation (F9/F9b GO, measured costs) remains externally blocked, not a new phase.

## 7. Every modified file
```
docs/OVERNIGHT_ARCHITECTURE_MAP.md             (new/updated: gap reconciliation)
docs/OVERNIGHT_MASTER_REPORT.md                (new/updated)
docs/POSITION_MANAGEMENT_SPEC.md               (new)
.opencode/CHECKPOINT.md                        (updated)
docs/TASKS.md                                  (updated)
README.md                                      (verified corrections only)
liquidity_desk/core/exit_diagnostics.py        (new/modified: closed + open excursions)
liquidity_desk/core/metrics.py                 (new/modified)
liquidity_desk/core/scenario_diagnostics.py    (new)
liquidity_desk/core/signal_registry.py         (new)
liquidity_desk/core/sizing.py                  (modified: optional venue_spec)
liquidity_desk/core/venue_specs.py             (new)
liquidity_desk/data/provider_capabilities.py   (new)
liquidity_desk/research/agent_ab.py            (new)
liquidity_desk/research/filter_contribution.py (new)
liquidity_desk/research/lifecycle_audit.py     (new/modified)
liquidity_desk/research/lifecycle_comparison.py (new)
liquidity_desk/trading/paper_engine.py         (modified: opt-in registry mirror, MFE/MAE)
liquidity_desk/trading/shadow_mode.py          (new)
liquidity_desk/webui.py                        (modified: 8 read-only API routes + /diagnostics)
web/diagnostics.html                           (new)
web/i18n.js                                    (modified: diagnostics ru/en)
web/shell.js                                   (modified: diagnostics nav/page key)
tests/test_agent_ab.py                         (new)
tests/test_data_integrity.py                   (modified: deterministic clock)
tests/test_exit_diagnostics.py                 (new/modified)
tests/test_filter_contribution.py              (new)
tests/test_lifecycle_audit.py                  (new/modified)
tests/test_lifecycle_comparison.py             (new)
tests/test_metrics.py                          (new)
tests/test_paper_mfe_mae.py                    (new)
tests/test_provider_capabilities.py            (new)
tests/test_routes.py                           (modified: diagnostics route test)
tests/test_scenario_diagnostics.py             (new)
tests/test_shadow_mode.py                      (new)
tests/test_signal_registry.py                  (new)
tests/test_venue_specs.py                      (new)
tests/diagnostics_render_test.mjs              (new)
```

## 8. Architectural changes
- No duplicate signal engine, no duplicate Market Intelligence Engine, no second execution engine, no second Risk Engine. `signal_from_features()` remains canonical; `risk_guard.py` remains authoritative.
- Added a shared read-only diagnostic layer over existing contracts: `core/metrics.py` (single metric definitions), `core/venue_specs.py` (missing venue facts → conservative), `core/scenario_diagnostics.py` (over `AnalysisContext`), and `research/{filter_contribution,agent_ab,lifecycle_audit}.py` (pure offline harnesses).
- Added two opt-in append-only observation ledgers isolated from paper capital: `core/signal_registry.py` and `trading/shadow_mode.py`; one opt-in `paper_engine.process_signal` mirror into the registry.
- Strategy Degradation Monitor, Missed Opportunity Analysis and Portfolio-Level Intelligence were checked as existing modules; extended via shared metrics rather than duplicated.

## 9. New features
- Venue-spec layer with explicit `incomplete` and conservative fallback; never fabricates Alpari/broker specs.
- Unified append-only signal lifecycle registry with status transitions and traceability IDs.
- Observation-only Shadow Mode with MFE/MAE in R and %, conservative same-bar SL tie-break, `MIN_SAMPLE=30`.
- Shared metrics service with explicit gross/advisory labels, honest sample-size limits, session breakdown, and equity points derived only from closed paper orders.
- Explicit bull/bear/neutral scenario diagnostics with supporting/contradicting evidence, H1-close invalidation, MTF confluence, selection rationale, WAIT default.
- Controlled one-factor filter contribution, advisory agent A/B, and SINGLE ENTRY vs LOT ACCELERATION lifecycle/growth diagnostics — all with Holm correction or bounded deterministic comparison, HOLDOUT rejection, and `production_change_allowed=False`.
- Read-only provider × symbol × interval capability matrix derived from actual provider constants (Yahoo no native H4, Finnhub forex endpoint no crypto, Kraken no GBPJPY, XAUUSD proxy attribution), paired `single_entry` vs `lot_acceleration` ledger comparison on shared definitions, and running open-order excursions from real `marked_bars` only.
- Read-only `/diagnostics` page (with shell nav and RU/EN labels) surfacing capability readiness, shared metrics / exit diagnostics, and ledger comparison without network calls or state mutation.
- Six read-only API routes from the master phases (`/api/venue-specs`, `/api/signal-registry`, `/api/signal-registry/{signal_id}`, `/api/shadow-mode`, `/api/metrics`, `/api/scenario/diagnostics`), plus two continuation routes (`/api/provider-capabilities`, `/api/lifecycle-comparison`), consolidated in the read-only `/diagnostics` page. No decorative UI redesign, no fake real-time or placeholder performance values.

## 10. Removed duplicate code
No production duplicate code removed; no existing user logic deleted. Instead, duplication was avoided by reusing `setups_backtest.holm_adjust`/`bootstrap_ci`/`bootstrap_p_value`, `research_lab._sequence_metrics`, `core/metrics.py`, `filter_contribution._metrics`/`_delta_bootstrap`/`_stability`, and `AnalysisContext`. Two wall-clock-dependent assertions in `tests/test_data_integrity.py` were made deterministic.

## 11. Tests added
New test files: `test_venue_specs.py` (8), `test_signal_registry.py` (6), `test_shadow_mode.py` (6), `test_metrics.py` (6), `test_scenario_diagnostics.py` (5), `test_filter_contribution.py` (3), `test_agent_ab.py` (3), `test_lifecycle_audit.py` (6), `test_paper_mfe_mae.py` (5), `test_exit_diagnostics.py` (6), `test_provider_capabilities.py` (5), `test_lifecycle_comparison.py` (5) = **64 new pytest tests**, plus `tests/diagnostics_render_test.mjs` (Node render smoke) and 1 route test in `tests/test_routes.py`. Includes deterministic end-to-end fixture across market data → signal → risk → paper order → close → journal → research metrics.

## 12. Actual test commands
```
pytest tests/test_<phase>.py -q
pytest -q
ruff check .
for f in tests/*render_test.mjs; do node "$f" >/dev/null || exit 1; done
python3 -c "... audit_paper_lifecycle(read-only var/paper_state.json) ..."
```

## 13. Actual test results
- Final `pytest -q` → **789 passed in 91.49s** (baseline before new work: 758 passed; 767 after initial overnight master report; 772 after MFE/MAE; 776 after convention harmonization and exit diagnostics; 788 after capability matrix, ledger comparison and open-order excursions; 789 after diagnostics UI). Zero failures, zero skips.
- `ruff check .` → **All checks passed!**
- All `tests/*render_test.mjs` → **RENDER OK** (12 files).
- Read-only `audit_paper_lifecycle` on `var/paper_state.json`: `ok=True`, `orders_total=0`, `anomaly_counts={}`, confirming flat account / no runtime orders.

## 14. Ruff results
`ruff check .` → `All checks passed!` (run after every phase commit and final full suite).

## 15. UI checks
All Node render checks pass (12 existing + `tests/diagnostics_render_test.mjs` with success and error-path fixtures). Eight new read-only endpoints surfaced in `webui.py`; new `/diagnostics` page consolidates local read-only diagnostics with explicit caveats; no UI shell redesign, no fake real-time or placeholder performance values.

## 16. Known failures
None in current suite. Earlier `tests/test_data_integrity.py` wall-clock flakiness fixed in Phase A. Known pre-existing environment limitation: `tests/test_ui_shell.py` CRLF/LF asset issue referenced in older checkpoint no longer fails in current suite.

## 17. Remaining risks
- No independent OOS edge validation; all new research harnesses are advisory, `diagnostic_only=True`, `production_change_allowed=False`, `independent_validation=False`.
- Bootstrap assumes fixed candidate pool, not i.i.d. live sessions.
- MFE/MAE are derived only from real `marked_bars`; absent bars → explicitly unavailable, never fabricated.
- Growth comparison is a deterministic bounded path, not ruin probability; win-gated anti-martingale with hard cap and drawdown stop, never martingale.
- Auto paper execution remains opt-in (`LD_PAPER_AUTO`) and off by default; no agent may create or approve orders.

## 18. Missing data
- **Measured costs:** `measured=false`, `source=assumption` until operator supplies validated MT5/broker export via `LD_MEASURED_COSTS`. Blocks any GO/profitability claim.
- **Real venue specs:** `no_builtin_broker_specs=true`; incomplete = conservative/rejection.
- **Market data:** R15 observed Yahoo FX H1 frozen/holiday flat bars, XAUUSD `instrument_fidelity != exact`, BTCUSD jump flags; no TwelveData/Finnhub keys. Data-availability blocker; never relax quality/integrity thresholds.
- **Paper runtime evidence:** `var/paper_state.json` has 0 orders, `auto_attempts=0`, `signals.total=0`, `orders.total=0`, flat equity.

## 19. Paper Trading readiness
**NOT READY for autonomous production use.** Manual order API + opt-in `process_signal()` single-entry loop verified; risk engine authoritative; independent `single_entry`/`lot_acceleration` ledgers; no runtime orders due to data-quality blocker. Keep `LD_PAPER_AUTO` unset.

## 20. SINGLE ENTRY readiness
**Lifecycle fields verified; edge not validated.** Real `paper_engine.py` records strategy/version, signal_id, data_quality, entry/SL/TP, lots, risk_pct/risk_money, gross_r/closed_r, cost_r/cost_money, holding_days, gross_pnl_usd/pnl_usd, close_reason, plus observed post-entry `mfe_r`/`mae_r`/`mfe_pct`/`mae_pct`/`mfe_mae_bars`/`mfe_mae_source` (positive magnitudes in R/%, `None`/`"unavailable"` when no real bars). `audit_paper_lifecycle` confirms contract coverage on fixtures and reports anomalies without mutating anything; `core/exit_diagnostics.py` describes giveback and MFE capture descriptively (no parameter tuning).

## 21. LOT ACCELERATION readiness
**Candidate-only; NOT READY for activation.** `chain.py` E5b/E5c emits `chain_candidate`/`chain_candidate_blocked`/`chain_candidate_expired` only; `sizing.can_grow_lot` enforces `previous <= next <= previous * growth_cap`; no auto-execution wiring. `compare_single_vs_acceleration` enables controlled offline comparison with identical inputs, hard risk cap, drawdown circuit breaker and tail-risk/ruin flags; no claim that larger nominal return proves superiority.

## 22. Market Intelligence readiness
**Diagnostic infrastructure ready; market evidence blocked.** Existing `thesis.py`, `analysis_context.py`, `strategy.py`, `strategy_intelligence.py`, `strategy_research.py` plus new `core/scenario_diagnostics.py` provide multi-timeframe context, explicit bull/bear/neutral scenario evidence and invalidation. Regime scores are heuristic, not calibrated probabilities. Volume/POC only where underlying volume data is suitable; unavailable venue specs and bad candles stay explicit.

## 23. Statistical validation status
**F9/F9b NO-GO** (`reports/f9_validation_report.json`, `reports/f9b_validation_report.json`; H70 rejected, 0 of 60 cells passed combined multiple-testing). Sealed HOLDOUT untouched and rejected by all new harnesses. Costs `measured=false`. New DEV/OOS Holm and paired-bootstrap harnesses are controlled diagnostics, not independent validation. No profitability or trading-effectiveness claims.

## 24. Recommended next development phase
**Phase I/J gated on external inputs, then independent validation.** Concretely:
1. Operator supplies validated MT5/broker measured-cost export (`LD_MEASURED_COSTS`) and real venue specifications, plus clean final H1 candle feeds for FX/XAUUSD/crypto.
2. Only then run a separately versioned F9/F9b validation (never overwriting historical artifacts) with measured costs and deterministic end-to-end paper fixtures.
3. Formal spec now exists (`docs/POSITION_MANAGEMENT_SPEC.md`); order-level MFE/MAE, exit diagnostics, provider capability matrix, ledger comparison and read-only `/diagnostics` UI are implemented. Next code step after owner approval: implement partial TP / break-even / trailing stop per spec with deterministic acceptance tests; separately, wire `lot_acceleration` to the same opt-in autonomous loop. No S3/risk-reservation change without formal spec.
4. Remaining diagnostic gaps recorded in `docs/OVERNIGHT_ARCHITECTURE_MAP.md` §3: real holiday/early-close calendars (only empirical Yahoo FX cadence today) and cross-source discrepancy reporting in the live loop (`providers.cross_source_check` exists and is tested, but is not wired into the auto path).

---
Generated by autonomous phase-by-phase development. Code completion ≠ trading effectiveness.
