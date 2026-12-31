# TARGET SYSTEM ARCHITECTURE

**Дата:** 2026-12-24  
**Principle:** preserve working components; add authority boundaries only where
existing modules already prove the need. This is not a rewrite plan. Budget:
`$0` by default; broker/live execution can be connected only with owner-supplied credentials and explicit activation; no paid infrastructure by default.

## 1. Desired flow

```
Market Data Providers
        ↓
Unified Market Data Layer
        ↓
Data Validation & Canonical Market State
        ↓
Market Structure / Liquidity / Feature Service
        ↓
Unified Signal Engine
        ↓
Independent Strategy Engines (single_entry, lot_acceleration, other research)
        ↓
Risk Validation (Capital Protection Engine)
        ↓
Signal Review / Approval (deterministic gates + optional advisory reviews)
        ↓
Paper Trading / Shadow Mode
        ↓
Journal, Analytics, Research Lab, Reports
```

The existing code already has pieces of every layer. The target is to make
each layer authoritative and explicit, not to add more engines.

## 2. Layer responsibilities

### 2.1 Market Data Layer

- Existing base: `data/providers.py`, `data/thesis.py`, `core/symbols.py`.
- Target: adapter modules for Kraken/Yahoo/TwelveData/Finnhub/MT5, a canonical
  provenance envelope and validation service.
- No adapter may silently substitute a different instrument. Fidelity
  (`exact/proxy/none`) must survive to UI and research.

### 2.2 Canonical Market State

- Store normalized OHLCV series plus provenance (event/receive time, finality,
  validation status, fallback chain).
- Serve a single API consumed by analysis, webui and research.
- Keep existing file/cache approach; do not add mandatory DB/microservices.

### 2.3 Feature / Structure Service

- Existing: `strategy.py` swings/EMA/ATR/RSI/liquidity, `research/trendlines.py`,
  `research/patterns.py`, `strategy_research.py` regimes.
- Target: one feature service exposing levels, structure, liquidity,
  volatility, sessions and regimes with provenance and diagnostic-only labels.
- `strategy_research.classify_regime_detailed()` remains diagnostic; confidence
  is heuristic, not probability.

### 2.4 Unified Signal Engine

- Existing truth: `strategy_signal.signal_from_features()`.
- Add a registry/lifecycle around it:
  `candidate → analyzing → approved / rejected → active → completed / expired / canceled / invalidated`.
- Every signal persists immutable: signal_id, strategy, strategy_version,
  algorithm version, provider/source, timeframe, direction, reference price,
  entry conditions, SL/TP, RR, structure/liquidity/volatility context, data
  quality, reviews, validation result, approval/rejection reason.
- Scores are clearly labeled quality scores; calibrated probabilities only when
  calibration/OOS exists.

### 2.5 Independent Strategy Engines

Two first-class strategies remain independent:

**single_entry**

- entry logic, setup validation, sizing, SL/TP, lifecycle, statistics.
- Current paper contract in `paper_engine.ACCOUNTS` +
  `paper_engine.STRATEGY_BY_ACCOUNT`.

**lot_acceleration**

- independent progression state, max size/risk/exposure/daily loss, streak and
  drawdown restrictions, reset/stop conditions.
- Current paper ledger independent; chain candidate code
  (`trading/chain.py`) stays advisory until independently validated.

Shared infrastructure is allowed: data, structure analysis, risk validation,
paper execution, journaling. Strategy state and decision logic must not merge.

### 2.6 Capital Protection Engine

Extend existing authoritative modules rather than replacing them:

- `risk_guard.pre_trade_check()` — user/platform/strategy/venue precedence;
- `sizing.size_trade()` — venue spec aware sizing;
- new venue spec store: leverage, margin mode, fees, swaps/funding, min lot,
  lot step, precision, margin/liquidation rules;
- controls: risk per trade, aggregate exposure, daily loss, drawdown,
  concurrent positions, correlation, margin level, liquidation buffer,
  spread/slippage limits, emergency stop.
- Paper/exposure diagnostics in `strategy_research.portfolio_exposure()` remain
  advisory; Risk Engine remains authoritative.

### 2.7 Review / Approval

- Deterministic gates must veto first: trading gates, holdout status, risk
  guard, data quality.
- Advisory AI reviews can annotate, never approve risk bypass.
- Every approval/rejection reason is persisted.

### 2.8 Paper / Shadow

- Paper Trading: current `paper_engine` remains the canonical virtual terminal.
- Backtesting: existing backtest/research engines remain reproducible.
- Shadow Mode: new observation-only ledger for signals without virtual fills,
  distinct from paper orders and journal history.
- Fill assumptions must be explicit; current closed-H1, SL-before-TP, assumption
  costs are not realistic execution proof.

### 2.9 Journal / Analytics / Research

- Existing: `verdict_log.py`, `signals_log.py`, `journal.py`, `ui_journal.py`,
  `research_lab.py`, `research_orchestrator.py`.
- Target: append-only records; no silent mutation; experiments reproducible;
  research proposals never auto-activate production.
- Governance registry (`var/strategy_governance.json`) remains the safe route
  from proposal to explicit human decision.

## 3. Ownership map

| Authority | Source of truth | Consumers |
|---|---|---|
| Symbols/specs | `core/symbols.py` | providers, strategy, sizing, webui |
| Signal geometry | `strategy_signal.signal_from_features` | live, backtest, paper |
| Trading gates | `core/trading_gates.py` | strategy, advice, alerts, paper |
| Risk veto/sizing | `core/risk_guard.py`, `core/sizing.py` | paper, alerts, advice, research |
| Costs | `core/costs.py` + measured source when available | paper, backtest, F9/F9b |
| Paper state | `paper_engine` | WebUI, Phase 2/3 diagnostics |
| Research registry | `research_lab`, `research_orchestrator` | research UI, proposals, reports |
| Market state | proposed `data/market_state.py` around providers | all consumers |

## 4. Process boundaries

- **AI never has order authority.** Existing property preserved
  (`paper_engine.py:3`, `strategy_research.oracle_feedback`).
- **HOLDOUT remains sealed.** Rejected in research/experiment registries.
- **WAIT/NO TRADE is valid.** No signal-count pressure.
- **Fail closed** on missing/stale/non-final/misattributed data and missing
  FX conversion.
- **No auto-production promotion** without versioning, independent validation,
  review and explicit authorization.

## 5. Migration principles

1. Wrap, then consolidate. Add adapters/services before deleting legacy paths.
2. Keep JSON artifacts backward-compatible where UI/tests depend on them.
3. Every refactor step has deterministic tests and rollback.
4. No reformat-only diffs; no behavior changes without stated problem and tests.
5. Remove code only after duplicate/unused dependency is proven.
