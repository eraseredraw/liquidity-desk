# SIGNAL ENGINE REVIEW

**Дата:** 2026-12-24  
**Scope:** lifecycle, scoring, historical records, traceability, quality
evaluation. Прибыльность не заявляется; F9/F9b остаются NO-GO.

## 1. Current signal truth

`liquidity_desk/trading/strategy_signal.py:7` `signal_from_features()` is the
single shared entry/SL/TP computation for live analysis and backtests. Inputs:

- last close, EMA200 trend filter, H4/D1/W1 trends,
- liquidity buy/sell zone, nearest support/resistance,
- symbol params from `core/symbols.py`.

Output:

```python
{"signal": "neutral|buy|sell|disabled", "sl": ..., "tp": ..., "zone_lvl": ...}
```

`strategy.analyze_symbol()` builds the full analysis dict and gates through
`trading_gates.is_observable()/is_enabled()` (`strategy.py:325-341`).

## 2. Phase 2 signal snapshot

`strategy_intelligence.build_signal()` wraps engine result into reproducible
paper signal fields:

- `signal_id`, `strategy`, `strategy_version`, `symbol`, `side`,
- `entry`, `stop`, `tp`, `expires_at`,
- `params_fingerprint`, `params`, `features`,
- immutable snapshot and geometry checks: `stop < entry < tp` for buy,
  `tp < entry < stop` for sell;
- `neutral`/disabled/non-tradable → `None` (WAIT/NO TRADE).

Paper Engine accepts these via opt-in `process_signal()` and records statuses:
pending/opened/duplicate/conflict/expired/missed/rejected.

## 3. Current lifecycle coverage

| Concept | Exists | Where |
|---|---|---|
| Candidate | yes | thesis/signal build |
| Analyzing | implicit | thesis/analysis pipeline |
| Approved / Rejected | yes in paper context | `paper_engine.process_signal`, risk guard |
| Active / Completed / Expired | yes | paper order statuses |
| Canceled / Invalidated | partial | manual close/order veto; no universal invalidation event |
| Immutable historical record | yes | order `signal` snapshot, `verdict_log`, `signals_log` append |
| Strategy/version | yes | `strategy_version`, `params_fingerprint` |
| Provider/source metadata | partial | data quality attached to paper orders; raw `signal_from_features` has no provider field |
| Agent assessment | partial | LLM reviews / verdicts can annotate; not part of universal signal object |
| Validation result | yes | gates/backtest/holdout rows |
| Approval/rejection reason | yes | paper signal reasons; risk guard reasons |

Gap: there is no universal Signal Registry object that all consumers (thesis,
alerts, advice, sentinel, agent loop, paper) insert into. Signals exist in
several related but not identical records.

## 4. Scoring and probabilities

- `signals_log.classify()` marks tiers A-D from validation/veto/kill-zone/ATR
  distance; D and `none` not recorded.
- `advice.entry_score()` and indicator score are quality scores, not calibrated
  probabilities.
- `assistant_forecast._probabilities()` produces scenario percentages
  deterministically, but module itself labels them subjective/not calibrated
  (`assistant_forecast.py:197`).
- `calibration.py` computes Brier, reliability rows, conviction bins and zone
  reaction quality from already-recorded forecasts; `MIN_SAMPLE=10` and
  `low_data` flags prevent false precision.
- Phase 2 `entry_quality_report()` computes calibration only when a declared
  probability exists and n>=30; heuristic score is never treated as probability.

Conclusion: score/probability separation exists in newer modules, but older UI
fields must continue to display score, not probability.

## 5. Historical records

- `verdict_log.py` stores market snapshots with SHA-256, outcomes over 1/3/5
  daily closes, assistant forecasts graded by elapsed hourly bars.
- `signals_log.py` records signal tiers and grades by bars; honest WR verdict
  only when Wilson CI and sample size support it (`signals_log.edge_verdict`).
- `paper_engine` stores immutable order snapshots with strategy/version, signal
  snapshot, data quality and cost source.
- Phase 3 experiment registry is append-only JSONL with audit and HOLDOUT
  rejection.

## 6. Quality / contribution evaluation

Current measurement:

- Wilson CI winrate and bootstrap expectancy;
- F9/F9b kill/go/multiple testing;
- calibration of forecasts;
- Oracle grading of old advice vs fact;
- Phase 3 Holm-corrected controlled pairs.

Missing:

- false positive/false negative tracking per validation stage;
- contribution of each filter (kill zone, news veto, FXSSI, M5 BOS, trend filter)
  measured by controlled removal/addition on identical data;
- expiration and invalidation reason analytics;
- signal-to-execution latency/fill quality (paper fill only).

## 7. Target improvements

1. **Unified Signal Registry.**
   - Immutable append-only record for every candidate.
   - Status transitions and reasons.
   - Data quality/provider provenance.
   - Strategy, algorithm version, parameter fingerprint.
2. **Filter contribution tests.**
   - Each filter toggled one at a time.
   - Same data/costs/time windows; Holm correction for multiple variants.
3. **Declared probability only from calibrated model.**
   - Do not feed heuristic score into risk sizing.
4. **Rejected/missed signal preservation.**
   - Already in paper; extend registry to all sources.
5. **Signal expiration/invalidation.**
   - Time-based and structure-based invalidation reasons persisted.
6. **Traceability in UI.**
   - Chart marker must link back to signal_id and provider snapshot.
