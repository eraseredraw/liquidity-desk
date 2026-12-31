# Priority correction — Trading Intelligence & Strategy Performance

**Decision date:** 2026-12-24
**Status:** active project direction; supersedes older backlog ordering where it conflicts.

## Primary objective

Make the existing analysis and paper-research system reliable, selective, risk-controlled,
and statistically testable before spending development effort on broker connectivity or
execution. This is a research objective, not a claim that the system is profitable.

`WAIT / NO TRADE` is a valid result. Do not increase signal volume to create activity.
Preserve existing useful UI, but expand it only when required for analysis, paper trading,
or research.

## Priorities, in order

### 1. Market-data quality

- Audit existing providers and record source attribution, freshness, update cadence,
  gaps, duplicate/inconsistent bars, symbol identity, and candle construction.
- State which instruments and trading horizons each source can actually support.
- Keep existing free providers as the primary path; a failed or stale source must be
  visible and must not be reported as fresh/valid data.
- Treat any MT5 feed as optional and broker-specific, never as universal market truth.

### 2. Signal engine

- Audit the existing engine before changing it. `signal_from_features()` remains the
  single source of truth shared by live analysis and backtests.
- Improve setup selectivity and validate existing reversal, breakout, structure,
  liquidity-zone, POI, and multi-timeframe logic against reproducible tests.
- Verify entry/stop/target geometry, conflicting conditions, and risk approval.
- Do not create a duplicate signal engine or tune against OOS/HOLDOUT results.

### 3. SINGLE ENTRY

Complete and independently measure the single-entry strategy's full paper lifecycle:
setup → entry → sizing/risk approval → SL/TP → management → exit → statistics.
Keep risk controls deterministic and preserve gross/net and cost-source attribution.

### 4. LOT ACCELERATION / E5b / E5c / Positive-Risk Chain

- Preserve the documented chain mechanics and existing invariants; no martingale or
  uncontrolled lot growth.
- Complete chain state transitions, candidate-to-paper lifecycle, aggregate exposure,
  worst-case stop outcome, margin reserve, termination, and restart recovery.
- Report chain results separately and compare them with SINGLE ENTRY on identical data,
  costs, and time windows. A chain is not better merely because its gross return is higher.

### 5. Oracle and AI agents

Use the existing Oracle, E3/Bull/Bear/Judge, and analytical agents to test market
understanding, scenarios, forecast calibration, setup assessment, and error detection.
AI may not invent market data, generate unverified prices, or bypass deterministic risk
controls. Measure incremental value on preregistered OOS experiments; retain the baseline.

### 6. Paper trading and research

- Make the existing Paper Engine the reproducible experimental environment for both
  strategies. Preserve full trade lifecycle, costs, partial exits/stop management where
  supported, chain progression, persistent state, event history, and strategy version.
- Audit the current gap before implementation: `trading/paper_engine.py` requires an
  explicit owner-submitted order; the unwired duplicate `trading/paper_trading.py` was
  removed 31.12.2026. Do not describe `paper_engine.py` as automatic strategy simulation today.
- Support configurable starting equity, including $200, without weakening risk gates.
- Keep experiments isolated from historical/live journals and make runs reproducible.

### 7. Statistical validation

- F9 and F9b are **NO-GO**; do not claim profitability or silently alter their results.
- Use chronological DEV/OOS/HOLDOUT, walk-forward, realistic spread/commission/swap
  and slippage assumptions, bootstrap confidence intervals, and multiple-testing
  corrections. Keep HOLDOUT sealed from tuning.
- Publish sample sizes, uncertainty, costs and their provenance, failure cases, and
  strategy/version/data identifiers. Compare strategies on identical samples.
- The success criterion is positive net expectancy that survives independent validation,
  not a favorable development backtest or isolated win rate.

## MT5 and MQL5 Signals clarification

- An optional **MT5 data adapter/export** may later support broker-specific quotes,
  Bid/Ask/spread, historical bars/ticks, data cross-checks, and execution-cost research.
  It must not block the core system, be required for signal generation, or execute trades.
  Preserve a source-independent baseline and test any confirmation/filter OOS.
- [**MQL5 Signals**](https://www.mql5.com/en/signals/mt5) is the MetaTrader copy-trading
  service for third-party providers. Access requires an MQL5.community account; provider
  subscriptions may be paid. It is not an independent quote feed, a strategy-accuracy
  feature, or an integration needed by Liquidity Desk. Do not add Signals subscriptions,
  paid services, trade copying, or broker execution to the current scope. If researched
  later, treat provider histories as external research data with survivorship/selection
  and verification limitations.
- No MQL5 Signals subscription is required to implement or evaluate the optional MT5 data
  export. Do not claim that a second source automatically increases signal accuracy.

## Deferred

- Broker integration, MetaTrader order execution, live automation, and LIVE AUTOPILOT.
- MQL5 Signals subscriptions or copy trading.
- SaaS, subscriptions, payments, mobile apps, and terminal expansion for its own sake.

## Development and reporting rules

1. Inspect the working tree and relevant code before changing it; preserve user work.
2. Work in small phases with a stated problem, affected modules, acceptance criteria, and
   regression tests.
3. Do not rewrite historical reports, optimize against HOLDOUT, or confuse paper results
   with independent validation.
4. Report commands and observed results. If a criterion cannot be verified, say so.

## Current evidence snapshot

- The repository's F9/F9b reports are NO-GO; transaction costs are still marked
  `measured=false` / `source=assumption` in the current reports.
- The MT5 M1 import guide is a future/user-supplied data path, not a completed live bridge.
- The current Paper Engine is manual-order driven; automatic simulation of both strategies
  remains work to design and validate.
