# backtest_grid.json — STALE snapshot (do not trust silently)

- File: `reports/backtest_grid.json`
- Generated: **2026-08-18T15:21:07.744485+00:00**
- Status: **STALE** (older than the 45-day threshold in `liquidity_desk/core/trading_gates.py`).
- Why not regenerated here: re-running the grid would rewrite the holdout
  verdicts that the gates and F9/F9b evidence rely on; the protocol
  DEV→OOS→HOLDOUT and the sealed holdout must not be altered by a cleanup
  pass. The file is kept as the immutable snapshot behind `symbol_gates`.
- How staleness is exposed at runtime:
  - `GET /api/gates` returns per-symbol `snapshot_generated`,
    `snapshot_age_days`, `snapshot_stale` (and `trading_gates.status()`
    carries the same fields).
  - `trading_gates.validation_snapshot_status()` reports `available`,
    `generated`, `age_days`, `stale_threshold_days`, `stale`.
- Owner decision (22.12.2026) overrides for XAUUSD/GBPUSD/EURUSD/DAX remain
  recorded in `config/sentinel_config.json` as `holdout_override` and are
  shown separately as `owner_override=true`; the underlying holdout results
  are not edited.
- To refresh honestly: run a new grid validation with the full protocol and
  review the resulting holdout verdicts before updating `symbol_gates`.
