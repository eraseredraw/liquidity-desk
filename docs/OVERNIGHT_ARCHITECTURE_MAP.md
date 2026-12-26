# OVERNIGHT ARCHITECTURE MAP — 2026-12-26

**Starting HEAD:** `e51b333b201e0342b13ad770b2a231f8f670fc8d` (`docs(audit): add R15 handoff report with full change description`)
**Working tree:** clean at start; `main`; remote `https://github.com/eraseredraw/liquidity-desk.git` (no push).
**Method:** reconciliation of live code against `docs/PRIORITY_TRADING_INTELLIGENCE.md`,
`docs/NEXT_STAGE_IMPLEMENTATION_PLAN.md`, `docs/CURRENT_ARCHITECTURE_AUDIT.md`,
`docs/SIGNAL_ENGINE_REVIEW.md`, `docs/PAPER_TRADING_AND_BACKTEST_REVIEW.md`,
`docs/RISK_AND_CAPITAL_PROTECTION_REVIEW.md`, `docs/AI_AGENTS_REVIEW.md`,
`docs/PHASE2_STRATEGY_INTELLIGENCE.md`, `docs/PHASE3_AUTONOMOUS_RESEARCH_LAB.md`,
`docs/master_audit/R15_changes_for_handoff.md`, plus direct inspection of modules.

Several audit documents predate commits `f5d9cbd..584a335` (P1-1 integrity layer and
S1–S14 autonomous paper contour). Where reports and code disagree, **code wins**.

## 1. Actual pipeline (verified in code)

```
data/providers.py  (fetch chain, _validate_candles, integrity_check/integrity_report,
                    cross_source_check, provenance_envelope, session_calendar)
   ↓
data/thesis.py + core/analysis_context.py   (market snapshot, data quality, validation table)
   ↓
trading/strategy.py  (analyze_symbol, features; canonical H1/D1/W1/W4 trends)
   ↓
trading/strategy_signal.py:signal_from_features()   ← SINGLE canonical signal contract
   ↓
trading/strategy_intelligence.py:build_signal()     (immutable paper signal, fingerprint,
                                                     regime, geometry check)
   ↓
core/trading_gates.py + core/risk_guard.py + core/sizing.py + core/costs.py
   ↓
trading/paper_engine.py  (manual order + opt-in process_signal(), Risk Engine authoritative,
                          S1–S7 order types/pending/fill/cancel/margin reservation,
                          independent single_entry / lot_acceleration ledgers)
   ↓
webui.py:_paper_tick_once / _paper_auto_tick / paper_tick_loop (opt-in autonomous tick)
   ↓
trading/paper_samples.py (append-only per-tick observation journal)
   ↓
trading/strategy_intelligence.py + strategy_research.py (diagnostics, 10-class regime,
   degradation, exposure, entry quality, capital growth, governance)
   ↓
research/research_lab.py + research_orchestrator.py (offline controlled experiments,
   HOLDOUT sealed, Holm correction, append-only JSONL)
   ↓
webui.py (117 routes) + web/*.html (29 pages)
```

## 2. Verified implemented (no duplication needed)

| Area | Implementation | Status |
|---|---|---|
| Canonical signal + SL/TP | `trading/strategy_signal.py` | WORKING, single source of truth |
| Provider chain + fail-closed validation | `data/providers.py` | WORKING |
| Gap / jump / stale / future detection | `providers.integrity_check`, `integrity_report`, `policy="reject"` | WORKING (+38 tests) |
| Cross-source discrepancy | `providers.cross_source_check` | WORKING |
| Provenance envelope | `providers.provenance_envelope`, `df.attrs`, chart badge | WORKING |
| Paper Engine v2 + S1–S7 | `trading/paper_engine.py` (1442 lines) | WORKING, manual + opt-in auto |
| Margin reservation | `risk_guard` + `paper_engine` (S3, assumption `measured=false`) | WORKING, paper-only |
| Autonomous paper tick | `webui.py` S9–S14 + `paper_samples.py` | WORKING, opt-in (`LD_PAPER_AUTO=1`, `LD_PAPER_TICK_S=3600`) |
| Strategy Intelligence | `strategy_intelligence.py`, `strategy_research.py` | WORKING, diagnostic-only |
| Research Lab Phase 3 | `research_lab.py`, `research_orchestrator.py` | WORKING, offline, HOLDOUT sealed |
| Cost scenarios / measured-cost path | `core/costs.py`, `data/validate_costs.py`, `LD_MEASURED_COSTS` | WORKING, `measured=false` until operator data |
| F9 / F9b | `validation_f9.py`, `validation_f9b.py` | NO-GO, immutable |

## 3. Verified gaps / incorrect assumptions in older reports

1. **"Shadow Mode MISSING"** — still true. No observation-only ledger recording eligible
   signals and subsequent MFE/MAE/outcomes without virtual orders.
2. **"Unified Signal Registry MISSING"** — still true. `signals_log.json`,
   `paper_engine` `signals`, `paper_samples.jsonl`, `verdict_log`, and `agent_events`
   store related but incompatible records; no universal append-only lifecycle
   `CANDIDATE → ANALYZING → APPROVED/REJECTED → ACTIVE → COMPLETED/EXPIRED/INVALIDATED/CANCELED`.
3. **"Core metrics incomplete"** — still true. No shared metrics service with identical
   Sharpe/Sortino/exposure/MFE/MAE/session definitions across paper/backtest/research.
4. **"Venue specs layer MISSING"** — still true. `core/symbols.py` has contract/quote
   and strategy buffers; `sizing.py` hardcodes min lot `0.01`; S3 margin is an explicit
   paper assumption (`margin_leverage=30`, `measured=false`), not a venue specification.
5. **"Autonomous paper loop unwired"** — **outdated**. S9–S14 wire an opt-in tick
   (`LD_PAPER_AUTO=1`) that builds signals, checks data quality, calls
   `process_signal()` and `mark_to_bars()`, and appends `paper_samples.jsonl`.
   Still missing: multi-scenario selection, position management beyond SL/TP,
   filter-contribution experiments, and measured-cost validation.
6. **"Filter contribution untested"** — still true. No one-factor-at-a-time controlled
   experiment toggling kill zone / news veto / FXSSI / M5 BOS / trend / regime /
   liquidity / volatility / data-quality filters on identical data with Holm correction.
7. **"Agent A/B untested"** — still true. Advisory agents exist; no preregistered
   with/without-agent OOS impact experiment.
8. **"Multi-scenario engine"** — no explicit bull/bear/neutral scenario object with
   supporting/contradicting evidence, regime, liquidity context, invalidation and
   explicit scenario-selection rationale. `assistant_forecast.py` produces heuristic
   scenario probabilities (explicitly not calibrated) over a market snapshot; do not
   duplicate it as a parallel signal engine.
9. **"Position management / partial TP / break-even / trailing"** — still limited to
   market/limit/stop entry, fixed SL/TP, conservative H1 settlement, swap accrual.
   No partial closes, multiple TP targets, break-even, or trailing stop.
10. **"Market-state gaps"** — largely closed by P1-1 (`integrity_check`), but holiday
    calendars, cross-source discrepancy reporting in the live loop, and provider
    capability matrix (M5/M15/H1/H4/D1 per verified provider) remain incomplete.
11. **"Degradation monitor / exposure / portfolio intelligence"** — already exist in
    `strategy_research.py` (advisory). Verify/extend rather than duplicate.
12. **Observed runtime evidence (R15 §5):** 18 ticks, `quality_ok=34`,
    `quality_rejected=136`, `auto_attempts=0`, `signals.total=0`, `orders.total=0`,
    flat equity. Yahoo FX H1 upstream frozen / holiday flat bars; BTCUSD jump flags;
    XAUUSD `instrument_fidelity != exact`; no TwelveData/Finnhub keys.
    This is a data-availability blocker, not a signal-volume bug: **do not relax
    quality/integrity thresholds or `signal_from_features` to manufacture trades.**

## 4. Confirmed invariants (must not break)

- `signal_from_features()` remains the canonical signal contract.
- Risk Engine authoritative; no bypass; S3 reservation behavior unchanged without
  formal specification and owner approval.
- All automatic paper execution opt-in and disabled by default.
- AI agents advisory only: no order creation, no approval, no parameter override.
- F9/F9b NO-GO and sealed HOLDOUT artifacts immutable.
- `measured=false` unless validated operator cost data supplied.
- $0 budget; no paid APIs, no broker integration, no push.
- Preserve `var/paper_state.json`, paper journals, append-only histories.
- Tests use isolated `tmp_path`; no competing processes against the same paper state.

## 5. Ordered execution plan (safely implementable this session)

Priority is verified depth, not breadth. Phases already complete are verified and skipped.

| Phase | Action | Risk |
|---|---|---|
| A | This reconciliation map + baseline verification | none |
| B | Verify P1-1 integrity; add opt-in `core/venue_specs.py` (incomplete = conservative) | low, additive |
| C/D | Verify existing Strategy Intelligence; add non-duplicating market-context/multi-timeframe diagnostics if safe | low, additive |
| G | `core/signal_registry.py`: universal append-only lifecycle | low, additive |
| H | `trading/shadow_mode.py`: observation-only outcomes on top of registry | low, additive |
| M | `core/metrics.py`: shared metrics + session breakdown + deterministic E2E fixture | low, additive |
| K | Filter contribution experiment harness (one-factor, Holm, no HOLDOUT) | low, offline |
| I/J | Autonomous loop / position management: only if earlier phases verified clean | higher, gated |
| N | `docs/OVERNIGHT_MASTER_REPORT.md`, checkpoint, TASKS, minimal UI/API | none |

Blocked by external data (cannot be solved in code): measured costs, real venue specs,
live provider coverage during holidays, independent OOS edge. Documented honestly.
