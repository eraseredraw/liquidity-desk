# POSITION MANAGEMENT SPEC — Phase J (design only, not activated)

Status: **DESIGN-ONLY — NOT IN ACTIVE BACKLOG**. This is a specification
draft, not an implementation task and not a scheduled item; no execution-
simulation behavior, risk limit, S3/risk reservation logic, partial TP,
trailing stop, or production default is changed or planned by this document.
Implementation would require the owner to explicitly promote it from design
to the active backlog, approve this spec, and provide the external inputs
listed in §3.

## 1. Scope and invariants

Applies to `liquidity_desk/trading/paper_engine.py` only (virtual account,
closed H1 bars, no broker, no real orders).

Hard invariants (unchanged):
- `signal_from_features()` remains the single canonical signal contract.
- Risk Engine (`core/risk_guard.py`, `core/sizing.py`, `core/trading_gates.py`)
  remains authoritative. No position-management action may bypass a gate or
  increase initial risk.
- `LD_PAPER_AUTO` stays unset by default; AI agents never create, approve, or
  modify orders.
- `var/paper_state.json`, paper journals, append-only records, F9/F9b reports
  and sealed HOLDOUT artifacts are never overwritten.
- Costs stay `measured=false` until a validated operator export is supplied via
  `LD_MEASURED_COSTS`.
- No intra-bar path knowledge. All triggers and exits are evaluated on closed
  H1 OHLC bars only.

## 2. Verified current behavior (baseline)

- Entry: market at explicit entry; limit/stop pending fill via S2 `fill_plan`
  with penetration buffer and slippage (`assumption`, `measured=false`).
- Exit: fixed SL and single fixed TP, conservative same-bar tie-break (adverse
  barrier wins when both are touched in one closed H1 bar).
- Settlement: `_settle()` computes `gross_r`, `cost_r`, `closed_r`,
  `gross_pnl_usd`, `cost_money`, `pnl_usd`, `holding_days`, `swap_pct`;
  `measured=false` unless operator cost data supplied.
- Observed excursions: `marked_bars` stores post-entry closed-bar OHLC
  (`{"time", "high", "low"}`), pre-entry and entry bars are epoch ints.
  Closed orders record `mfe_r`, `mae_r`, `mfe_pct`, `mae_pct`,
  `mfe_mae_bars`, `mfe_mae_source` — positive magnitudes in R / %,
  matching `trading/shadow_mode.py` and `core/metrics.py`. Missing bars yield
  `None` / `"unavailable"`, never fabricated zeros.
- Read-only diagnostics: `research/lifecycle_audit.py` (coverage/invariants),
  `core/exit_diagnostics.py` (giveback / MFE capture / bounds anomalies),
  `core/metrics.py` (shared summaries), `/api/metrics`.

## 3. Preconditions before any implementation

1. Validated MT5/broker measured-cost export (`LD_MEASURED_COSTS`).
2. Real venue specifications (contract size, lot step, min lot, stop level,
   swap/commission) — current layer is `incomplete=conservative`.
3. Clean final H1 candle feeds for all symbols (R15 FX frozen/holiday flat bars,
   XAUUSD `instrument_fidelity != exact`, BTCUSD jump flags resolved).
4. Independent versioned OOS validation of the base strategy (F9/F9b currently
   NO-GO). Position management must not be tuned to compensate for an unproven
   entry edge.
5. Explicit owner approval of this spec and of any S3 margin-reservation change
   (separate formal spec required for reservation changes).

## 4. Proposed features (all opt-in, disabled by default)

### 4.1 Partial take-profit (TP ladder)

- Per-order immutable `tp_ladder`: ordered list of
  `{"r": float, "close_fraction": float}` with `0 < close_fraction <= 1`,
  sum `<= 1`, strictly increasing `r`. Maximum 2 partial closes + 1 final.
- On a closed H1 bar, evaluate targets chronologically against the conservative
  bar path. If the bar also touches SL, **SL wins in full** (no partial-profit
  assumption inside a single bar). Otherwise close the fraction at each reached
  target price, releasing corresponding margin reservation only for closed lots.
- Lot quantization: floor to venue lot step; residual lots stay in the position.
  If venue spec is incomplete, refuse the ladder (conservative fallback to fixed
  TP) — never invent a lot step.
- Attribution: each partial close emits a distinct `order_close` event with its
  own `gross_r`, `cost_r`, `closed_r`, `pnl_usd`, `close_reason="partial_tp"`,
  and cumulative closed fraction; account-level `closed_r` remains the weighted
  sum of closed portions, never double-counted.

### 4.2 Break-even stop

- Trigger only after a **closed H1 bar** whose observed `mfe_r >= be_trigger_r`
  (preregistered constant, default candidate `1.0R`, not tuned on HOLDOUT).
- New stop = `entry + cost_buffer_r * risk` for buys (`entry - ...` for sells),
  where `cost_buffer_r >= measured cost_r + spread buffer`; if costs are
  unmeasured (`measured=false`), the action is **disabled** (fail closed).
- Ratchet only: new stop may never be worse than the current stop and may never
  increase total risk beyond the initial `risk_money`. Each move emits an
  immutable `stop_moved` event with bar time, trigger R, previous/new stop, and
  `measured` flag.

### 4.3 Trailing stop

- Trigger after a closed H1 bar with `mfe_r >= trail_activation_r`.
- Stop = `extreme_favorable_price ∓ trail_distance_r * risk`, ratcheted:
  `new_stop >= current_stop` (buy) / `<= current_stop` (sell).
- Uses only observed closed-bar high/low (no tick path, no intra-bar trailing).
- Same-bar SL tie-break remains conservative: when a bar touches both the
  trailing stop and a TP target, SL wins.

### 4.4 Order-level MFE/MAE

Already implemented in `07afab9` and harmonized in `7878407`. Future partial
closes must preserve cumulative excursion across the whole order lifetime
(never reset MFE/MAE on a partial close).

## 5. Required deterministic acceptance tests (before activation)

1. Partial TP ladder with exact lot steps and cost/margin release per close;
   no double counting of `closed_r` or `pnl_usd`.
2. Same-bar SL + partial TP → SL wins in full, zero partial closes.
3. Incomplete venue spec → ladder refused, fixed TP used.
4. Break-even disabled while `costs_measured=false`; when enabled, stop never
   widens and never exceeds initial `risk_money`.
5. Trailing ratchet monotonicity over synthetic chronological H1 bars;
   no look-ahead from pre-entry or entry bars.
6. MFE/MAE continuity across partial closes; unavailable bars → `None`.
7. Replay of identical closed H1 bars is idempotent (no duplicate events).
8. Full regression suite, ruff, and all render checks green; isolated `tmp_path`
   state only; `var/paper_state.json` byte-identical.

## 6. Explicit non-goals

- No martingale, no loss-averaging, no lot acceleration on losers.
- No auto-tuning of triggers/distances on HOLDOUT or on F9/F9b artifacts.
- No live broker adapter, no paid market data, no real order routing.
- No profitability or trading-effectiveness claim from deterministic fixtures.
