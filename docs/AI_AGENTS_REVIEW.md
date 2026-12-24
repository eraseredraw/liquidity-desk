# AI AGENTS REVIEW

**Дата:** 2026-12-24  
**Scope:** actual agent/AI roles, reliability, evidence, evaluation gaps and
optimization opportunities. Budget `$0`; no mandatory paid LLM APIs; no AI order
authority.

## 1. Existing agent/AI surfaces

There is no autonomous multi-agent runtime executing orders. Actual surfaces:

| Surface | Role | Inputs | Outputs | Status |
|---|---|---|---|---|
| `llm/verdict.py` | market-wide advisory verdict over deterministic thesis snapshot | packed thesis symbols/news/sentiment patterns | structured verdict JSON, confidence/probabilities, cached 15m | WORKING advisory |
| `llm/assistant_forecast.py` | deterministic forecast from AnalysisContext | market/trends/RSI/candidate levels | bias, conviction, scenario probs, reversal zones | WORKING, probabilities heuristic |
| `llm/verdict_review.py` | post-mortem of past verdicts | verdict log records | review summaries, rule follow | WORKING |
| `llm/llm_review.py` | bull/bear/judge setup review | formed signal | `{bull, bear, judge}` artifact in agent_events | WORKING if router configured; honest skip otherwise |
| `trading/agent_loop.py` | deterministic strategy orchestration | symbol/config | routing/plan/steps/signals/trace + LLM review | WORKING |
| `trading/strategy_registry.py` | individual strategies (`zone`, `m5`, `ny_open`, `fxssi`) | symbol/features | advisory signal | WORKING advisory |
| `llm/oracle.py` | grades old advice vs actual market | advice markdown + candles | winrate/zone reach/expectancy | WORKING |
| `trading/calibration.py` | prediction calibration | verdict_log assistant forecasts | Brier, reliability, conviction bins | WORKING |
| `trading/replay.py` / `replay_pnl.py` | mechanical replay/PnL | thesis/patterns/bars | deterministic replay stats | WORKING |
| `llm/verdict.py` provider cascade | model routing | env/file keys | NeuroAPI/OpenRouter cascade | PARTIALLY WORKING, latency/cost measured in code |

## 2. Role separation and duplication

Existing roles already approximate the target candidate roles:

- **Market Agent:** `verdict.py`, thesis/assistant forecast.
- **Structure/Setup Agent:** `strategy_registry`, `setups`, M5/NY strategies.
- **Risk/Critic/Reviewer:** `llm_review.judge`, `verdict_review`, `calibration`.
- **Research Agent:** Phase 3 orchestrator + evidence/hypotheses.
- **Data/QA:** provider validation, data quality fields, thesis quality.

Duplication / overlap:

- `verdict.py` and `assistant_forecast.py` can express overlapping bias/scenario.
- `advice.py`, `verdict.py`, `assistant_forecast.py`, `signals_watch.py` build
  separate human-facing summaries from the same data.
- `llm_review` and deterministic `agent_loop` strategies both evaluate setups;
  this is acceptable only as advisory/traceable layer.
- Memory helper `mem_*` duplicated in five modules.

## 3. Evidence and authority

- AI cannot place paper/live orders. `paper_engine.py:3-10` states manual
  ownership; order authority belongs to Risk Engine.
- LLM review skipped honestly when router not configured, event
  `llm_review_skipped/no_llm_router` (`llm_review.py:122-133`).
- Verdict cascade returns stale response rather than hanging; code documents
  503/dead model behavior (`verdict.py:52-83`).
- Assistant forecast refuses to invent forecast for symbols without coverage
  and skips stale/degraded snapshots (`assistant_forecast.py:50-63`,
  `:202-214`).
- Heuristic scenario probabilities are explicitly described as subjective and
  not calibrated (`assistant_forecast.py:197`).

## 4. Reliability and performance

- `verdict.py` has timeout `VERDICT_TIMEOUT=180`, retries, token/max-token
  env tuning and cache TTL 900s.
- `llm_review` uses 40s timeout and structured prompt; local/free router path
  works with placeholder detection.
- No global AI call scheduler; calls are user/sentinel-triggered.
- Latency for market verdict is dominated by external model/router; not part of
  deterministic signal path.

## 5. Evaluation status

Existing measurable evidence:

- Oracle report: zone reach/action winrate/expectancy.
- Calibration: Brier, reliability, conviction bins, low-data flags.
- Replay: mechanical forecast grading, Brier 0.2273 / hit rate in historical
  replay (documented in `docs/TASKS.md`), but not an A/B agent isolation test.
- Verdict log: snapshot fingerprints, forecast grading.

Missing:

- Preregistered with/without-agent experiments.
- Incremental value of each voice (`bull`, `bear`, `judge`) separately.
- False positive/negative contribution and useful rejection rate.
- Long-term model identity/version in every archive is present, but not always
  tied to a model-change A/B cohort.
- No automated agent-quality regression gate in CI.

## 6. Optimization opportunities

1. **Keep deterministic agents as primary layer.** They are cheap, offline,
   testable; LLM only annotates.
2. **One unified forecast artifact.** Avoid separate `verdict`/`assistant`
   outputs disagreeing silently; keep both but link to same snapshot hash.
3. **Preregistered agent A/B.**
   - Baseline: deterministic signal + deterministic risk.
   - Variant: + LLM review, + verdict advisory, + individual strategies.
   - Same OOS/paper window, one-factor-at-a-time, Holm correction.
4. **Quality gate for AI advice.**
   - Only surface verdicts whose historical Brier/reliability passes thresholds.
   - Below threshold: “low reliability”, no buy/sell phrasing.
5. **Memory consolidation.**
   - Move `mem_*` into one optional adapter; remove hardcoded personal paths.
6. **No paid dependency.**
   - Continue OpenRouter/free/local as optional, not mandatory.
   - NeuroAPI remains optional/paid and must not become system requirement.

## 7. Verdict

AI layer is advisory and has honest boundaries. It is not yet proven to improve
signal quality; deterministic/research evidence is stronger. Do not increase
agent count. Measure, simplify, disable low-value paths after impact analysis.
