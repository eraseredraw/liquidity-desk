# RISK AND CAPITAL PROTECTION REVIEW

**Дата:** 2026-12-24  
**Scope:** текущие риск-контроли, multi-user/venue architecture gaps, crypto/FX
separation, margin/leverage/exposure/capital protection. Прибыльность не
заявляется.

## 1. Текущее состояние

Authoritative risk path:

1. `core/trading_gates.py` decides observable/tradeable by symbol.
2. `core/risk_guard.py` applies veto rules.
3. `core/sizing.py` computes capped lots and anti-martingale.
4. `trading/paper_engine.validate_order()` calls risk guard and stores plan.
5. Phase 2 `strategy_research.portfolio_exposure()` is advisory only.

### Existing controls

| Control | Implementation | Evidence |
|---|---|---|
| max risk per trade | `risk_guard.max_risk_pct=2.0`; sizing clamp | `sizing.py:46-52`, `risk_guard.py:182-188` |
| fractional Kelly cap | 1/4 Kelly, optional | `sizing.py:55-86` |
| anti-martingale | no risk increase after loss | `sizing.py:110-158` |
| lot growth cap | `can_grow_lot`, growth cap 1.25 | `sizing.py:122-145` |
| weekly drawdown veto | max_week_dd_r=-5R | `risk_guard.py:71-84`, `:153-155` |
| ATR volatility pause | 2.5x baseline | `risk_guard.py:54-69`, `:156-158` |
| max concurrent positions | 2 | `risk_guard.py:160-168` |
| correlation veto | pairwise |corr| > 0.7 | `risk_guard.py:170-180` |
| holdout/gate veto | trading gates | `trading_gates.py:105-135` |
| entry/stop/tp geometry | buy/sell strict ordering | `paper_engine.py:301-316` |
| FX conversion fail-closed | missing USDJPY/USDCHF/EURUSD → veto | `sizing.py:241-262`, `paper_engine.quote_to_usd` |
| duplicate symbol paper veto | one open symbol per account | `paper_engine.py:323-325` |
| chain limits | depth/growth/margin reserve | `risk_guard.py:29-32`, chain.py |

### Data quality in risk path

- Paper engine uses only closed H1 bars for SL/TP, conservative SL-first.
- Missing FX rate blocks settlement, not silently fills.
- Costs are explicit assumptions; gross/net separated.

## 2. Gaps vs target Capital Protection Engine

### Multi-user / configurable platform

Current implementation is per-process configuration, not multi-user:

- `config/risk_guard.json` has one global set of limits.
- Account equity/risk passed per call, but no user profile/model.
- No broker/exchange profile or per-user permissions.

Target profiles should configure account balance, currency, risk limits,
leverage, broker/venue, margin mode, instruments, sizing and permissions.
The most restrictive of user/venue/strategy/platform rules must win.

### Venue specifications

`core/symbols.py` has contract/quote and strategy buffers, but not venue rules:

- leverage/margin requirement;
- margin mode (cross/isolated);
- maintenance margin;
- liquidation price/buffer;
- lot min/step/precision (0.01 hardcoded in sizing/paper);
- fees/slippage/spread limits;
- swaps/funding;
- margin closeout.

### Crypto/FX separation

Crypto and FX share the same risk calculations today. Needed:

- **Crypto:** spot/perp distinction, exchange-specific precision, trading fees,
  funding, open interest when legitimately available, contract specs, exchange
  margin/liquidation.
- **Forex:** broker-specific feed, bid/ask/spread, pip value, contract size,
  swaps, sessions/holidays, weekend gaps, margin closeout.

No one universal price/leverage/margin should be assumed.

### Exposure and portfolio

Phase 2 `portfolio_exposure()` measures aggregate R, currency concentration,
direction concentration, duplicates, correlation clusters and proposed-order
flags. It is advisory. Target should integrate:

- actual notional/leverage/margin;
- venue-specific positions;
- cross-account/cross-portfolio aggregation only if user profiles require it;
- liquidation buffer;
- funding/swap projection;
- daily loss and drawdown gates.

### Emergency stop

Current emergency stop is not explicit. Weekly DD veto exists, but there is no
platform-wide kill switch persisted in control file for paper/pipeline. Target:
explicit operator-controlled stop, separate from research pause and holdout
gates.

## 3. Current reliability of calculations

### Strengths

- Deterministic pure functions, tested (`test_sizing.py`, `test_atr_risk_guard.py`,
  `test_hedge_zero_risk.py`, `test_paper_lifecycle.py`).
- No live execution path; paper cannot bypass risk engine.
- Fail closed on missing conversion.
- Cost attribution explicit, gross/net separated.

### Weaknesses

- Risk calculations assume R based on `entry/stop`, not measured bid/ask or
  slippage.
- Fees/funding/swap are assumptions.
- Sizing hardcodes min lot 0.01 (`sizing.py:268-272`), but no instrument
  precision/lot step table.
- Correlation uses provided static pairs; not a full covariance matrix.
- No margin/liquidation modeling, so paper equity cannot prove venue safety.

## 4. Target design (incremental)

```
RiskPolicy Profiles (user/platform/strategy)
        ↓
Venue Spec Store (instrument × venue)
        ↓
Position/Paper State
        ↓
Capital Protection Engine
   ├─ pre-trade checks
   ├─ sizing
   ├─ portfolio/margin checks
   └─ emergency stop
```

Minimal implementation without rewrite:

1. Add `core/venue_specs.py` wrapping `core/symbols.py`, with optional per
   instrument/venue fields and explicit `incomplete=True` when missing.
2. Extend `sizing.size_trade()` to accept venue spec; fallback to current rules
   with `spec_complete=False`.
3. Extend `risk_guard.pre_trade_check()` to return rule source for each veto.
4. Add account profile JSON (not multi-tenant yet), preserving current default.
5. Add shadow margin projection module using spec; mark incomplete specs.
6. Persist emergency stop control and expose operator API.

## 5. Priorities

P0:

- measured costs and explicit venue specs before any live/GO claim;
- reconcile gates/backtest evidence and owner overrides;
- no model of margin/liquidation claims when specs incomplete.

P1:

- venue spec layer + sizing/risk integration;
- profile-based risk policy;
- explicit daily loss/drawdown/emergency stop.

P2:

- correlation/covariance service;
- FX/crypto cost adapters;
- margin/liquidation shadow calculations.

P3:

- multi-user UI/settings, if actually needed.

## 6. Definition of done for risk layer

- Every veto has reason and rule source.
- Every lot calculation returns spec completeness and conversion source.
- Missing specs/stale data/missing rates fail closed.
- No automatic production change.
- Tests cover: max risk, daily loss, drawdown, concurrent positions, correlated
  positions, margin shortfall, liquidation buffer, missing FX rate, invalid
  geometry, venue missing spec, emergency stop.
