# PAPER TRADING AND BACKTEST REVIEW

**Дата:** 2026-12-24  
**Scope:** simulation correctness, execution assumptions, costs, validation and
statistical reliability. Do not claim realistic execution or profitability.

## 1. Modes status

| Mode | Status | Module |
|---|---|---|
| Backtesting | WORKING | `setups_backtest.py`, `research/backtest.py`, `grid_backtest.py`, labs |
| Paper Trading | WORKING, manual/opt-in auto | `paper_engine.py` |
| Shadow Mode | MISSING | no observation-only ledger |
| Automatic candidate paper loop | unwired | `paper_trading.py` removed 31.12.2026 (was archived candidate) |

## 2. Paper Engine v2

### Contract

- Independent accounts: `single_entry` and `lot_acceleration`.
- State v2 with in-memory migration from v1, no rewrite until save.
- Manual order only; AI no order authority; Risk Engine authoritative.
- Opt-in automatic lifecycle through `process_signal`, default off
  (`LD_PAPER_AUTO`).
- Orders store immutable strategy/version, signal snapshot, data quality, cost
  source.

### Execution assumptions

- Entry/close prices are explicit request or provider price.
- SL/TP settled only from closed H1 bars.
- Entry bar and earlier bars ignored; bars stamped at open conservatively.
- If both SL/TP touched in a bar: SL first (pessimistic).
- FX settlement fail-closed: missing USDJPY/USDCHF/EURUSD blocks USD PnL.
- Costs: `core.costs.cost_r`, `measured=false` assumption; gross/net separate.

### Honest limitations

- No bid/ask spread simulation at fill.
- No slippage, latency, partial fills.
- No swap/funding.
- No intrabar path; H1 high/low cannot distinguish order of touches.
- Equity updates only when all FX rates available; otherwise equity not
  guaranteed fresh.
- Paper state is file-based, with locking within process; cross-process
  writer coordination is by file operations, not DB transactions.

## 3. Backtesting engine

### Correct design decisions

- Only closed bars; window `df.iloc[:i+1]`.
- Swing confirmation delayed by k bars, no future leak.
- Entry at next bar open.
- Geometry validated.
- Conservative SL before TP.
- gross/net separated; net only basis for GO.
- 70/30 chronological split; 12m train / 3m test walk-forward.
- Wilson CI, bootstrap CI/p-value, deterministic seed.
- kill/go criteria require sample size and positive net expectancy.
- Buy & Hold benchmark.
- Bonferroni/Holm/BH multiple testing.

### Limitations

- Costs are assumptions; no measured broker/spread/slippage/swap.
- No Sharpe/Sortino/exposure in core summaries (Research Lab adds PF/DD/
  recovery/consecutive losses).
- Intrabar path is not modeled.
- No venue margin/liquidation.
- Backtest grid snapshot is stale (`reports/backtest_grid.json` generated
  2026-08-18) and current gates/overrides diverge from it.
- No cross-source discrepancy audit inside validation.

## 4. F9 / F9b validation evidence

Machine reports and README agree on NO-GO:

- F9: 10 symbols × 2 setups, 20 cells; 0 GO cells; H70 rejected; lookahead
  audit passed 20/20; survivorship passed.
- F9b: 40 fallback cells; 0 GO; combined F9+F9b multiple testing 0 rejections.
- Costs: `source=assumption`, `measured=false`.

Therefore paper/backtest cannot be used to declare profitability.

## 5. Research Lab experiments

Phase 3 `research/research_lab.py` adds reproducible research layer:

- deterministic `run_id` from spec + dataset fingerprint + lab version;
- chronological paper/full/dev/train/oos/test/validation splits (70/30 where
  applicable), HOLDOUT rejected;
- provenance required: provider, exact fidelity, interval, source symbol;
- reversal/reversion/regime experiment kinds;
- enriched metrics: n, exp/mean ATR, win%, PF, max DD R, recovery factor,
  consecutive losses, frequency, 2x cost stress, stability halves, regime/
  instrument/timeframe breakdown;
- Holm-Bonferroni correction in summary;
- append-only results JSONL, honest verdicts and `budget_usd=0`.

This is research, not realistic execution; it is the right boundary.

## 6. Priorities

P0:

1. Make provider candle finality explicit and refuse settling on non-final bars.
2. Preserve measured-cost path: optional MT5/broker export, then rerun F9-like
   validation without touching HOLDOUT.
3. Keep stale `backtest_grid` results from silently enabling decisions; add
   snapshot age warning in UI.

P1:

4. Add shadow mode ledger.
5. Add paper fill quality metadata: bid/ask unavailable → `fill_model="closed_h1"`.
6. Add Sharpe/Sortino/exposure metrics in a shared metrics service.
7. Add cross-source discrepancy audit.

P2:

8. Optional intrabar path simulation, clearly labeled as synthetic.
9. Margin/liquidation shadow checks once venue specs exist.
10. Partial fills/slippage model with explicit assumptions.

P3:

11. UI distinction of backtest/paper/shadow rows.
12. Data export for external verification.

## 7. Acceptance criteria

- Paper orders cannot open/settle without explicit data-quality and risk pass.
- Every paper/backtest record has strategy/version, data provenance, cost
  source, assumptions and fill model.
- Missing FX conversion, non-final data or invalid geometry fails closed.
- No GO/positive profitability claim without measured costs and independent
  OOS/HOLDOUT evidence.
- Historical paper state and journals are never rewritten.
