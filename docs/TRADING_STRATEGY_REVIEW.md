# TRADING STRATEGY REVIEW

**Дата:** 2026-12-24  
**Scope:** независимость стратегий, слабые места, validation gaps, improvement
opportunities. Прибыльность не заявляется; F9/F9b остаются NO-GO.

## 1. Статус стратегий

| Стратегия | Реализация | Status | Validation |
|---|---|---|---|
| Single Entry | `strategy.py` + `strategy_signal.py`; paper счёт `single_entry`; paper lifecycle v2 | WORKING architecture; edge not proven | paper diagnostics exist; no independent OOS GO |
| Lot Acceleration | отдельный paper счёт `lot_acceleration`; chain candidate `chain.py` | PARTIALLY WORKING | no independent validated chain lifecycle |
| Breakout / Reversal setups | `setups.py`, `setups_backtest.py`, F9/F9b | WORKING engine, NO-GO edge | F9/F9b 0 GO cells; costs assumption |
| Grid/backtest config | `research/grid_backtest.py` + `reports/backtest_grid.json` | PARTIALLY WORKING | stale 2026-08-18; gate/config inconsistencies |
| Deterministic agent strategies | `strategy_registry.py` (`zone`, `m5`, `ny_open`, `fxssi`) | WORKING advisory | not independently validated per strategy |
| Exit-policy research | `reversal_lab`, `strategy_research.compare_exit_policies` | PARTIALLY WORKING | 3 OHLC exit variants; partial TP/intrabar not proven |

## 2. Single Entry

### Independent boundaries

- Paper account has own equity/cash/orders/events/signals/stats.
- Order geometry only from explicit request/signal; risk engine is authoritative
  (`paper_engine.validate_order`).
- Strategy/version snapshots immutable in orders.

### Weaknesses / gaps

1. **No dedicated strategy state machine.** Signal statuses in paper engine are
   good, but strategy-level setup → entry → management → exit → statistics is
   spread across `strategy.py`, `strategy_intelligence.py`, `paper_engine.py`.
2. **Entry selection is trend/liquidity zone based** (`strategy_signal.py:34-57`).
   F9 validates setups under assumed costs; no live-proven calibration of score.
3. **No session/timeframe-stratified statistics** despite kill-zone rules in
   `strategy.py:26-31`.
4. **Costs are assumptions** (`config/costs.json`), so paper gross/net do not
   prove execution viability.
5. **Trade management limited.** Fixed SL/TP and manual close dominate;
   trailing/partial logic exists in `sizing.py:161` but is not a complete paper
   lifecycle engine.

### Improvement opportunities

- Add strategy-level state machine and per-strategy stats layer over paper
  snapshots, not a new order engine.
- Collect measured costs through optional MT5/user-supplied broker export.
- Add session/regime/instrument stratification to account diagnostics.
- Run preregistered OOS/paper experiments before any parameter change; register
  in governance.

## 3. Lot Acceleration

### Independent boundaries

- Separate `lot_acceleration` ledger with own equity/statistics.
- Chain candidate generator preserves explicit limits: `chain_max_depth`,
  `growth_cap`, `chain_margin_reserve` (`risk_guard.py:21-33`).
- `sizing.check_martingale()` and `can_grow_lot()` enforce anti-martingale and
  capped progression (`sizing.py:110-145`).

### Weaknesses / gaps

1. **Chain candidate not wired to paper lifecycle**; it emits candidates, but
   does not automatically execute/recover as a strategy state machine.
2. **Paper account exists but progression state is not fully visible** from
   current diagnostics; aggregate exposure exists in Phase 2, but venue margin
   rules absent.
3. **F9/F9b do not validate chain progression.**
4. **The term "profit" must not be derived from gross chain results.** Gross
   higher does not imply net better.

### Improvement opportunities

- Formalize chain state transitions: candidate → accepted/rejected → leg open →
  BE stop → closed/terminated → reset, with restart recovery tests.
- Add worst-case aggregate drawdown and margin reserve checks before any chain
  progression, without venue assumptions.
- Compare chain vs single entry on identical data/time windows/costs; register
  as one-factor pair in research lab.

## 4. Independent validated engine layer

### Correctness strengths

- Live/backtest share `signal_from_features`; backtest uses only closed bars,
  next-open entry, validated geometry (`setups_backtest.py:1-15`, `:140-193`).
- Conservative SL-before-TP when both hit (`setups_backtest.py:46-65`).
- Wilson/bootstrap CI, walk-forward, kill/go gates and multiple testing
  (`setups_backtest.py:275-479`).
- F9/F9b lookahead audit passed and survivorship passed in machine reports;
  GO count is 0.

### Weaknesses / gaps

- No Sharpe/Sortino/exposure in older core summaries; Research Lab adds PF/DD/
  recovery/consecutive losses, but still no Sharpe/Sortino.
- Costs model is conservative assumptions: spread/commission/swap from
  `config/costs.json`; slippage/funding/measured broker data absent.
- No cross-source price discrepancy validation in validation protocol.
- No synthetic intrabar path model; that is honest but limits exit conclusions.

## 5. Strategy versioning and safe promotion

- `paper_engine.STRATEGY_VERSIONS` gives `single-entry-v1`,
  `lot-acceleration-v1`.
- `strategy_intelligence.params_fingerprint()` hashes params for reproducible
  signal records.
- Phase 3 research lab requires `hypothesis_id`, design role and `run_id`.
- Governance registry allows only `PROPOSED_NOT_APPLIED`,
  `VALIDATED_NOT_ACTIVATED`, `REJECTED`, `REVERTED`; `ACTIVE` rejected.

Safe promotion path:

1. Hypothesis from observed weakness/evidence.
2. One-factor controlled pair, identical data/provenance.
3. Holm correction and cost-stress in research summary.
4. Explicit governance proposal, no code activation.
5. Human review and authorization before touching production params.

## 6. Multi-market considerations

- Crypto and FX need separate specs. Crypto currently lacks fees/funding/venue
  liquidation; FX lacks bid/ask/spread/swap measured data.
- Index/gold fidelity issue: Kraken gold is proxy; DAX has no free exact source
  in current chain. Strategies must not treat proxy as spot.
- Per-symbol gates are essential and must reflect actual current validation
  results with documented owner overrides.
