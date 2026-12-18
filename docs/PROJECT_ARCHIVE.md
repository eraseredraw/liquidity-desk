# Liquidity Desk — Project Archive & Session Context

## 📦 1. Project Identity & Scope
- **Purpose:** Personal research & analysis system for manual forex/crypto trading. **No order execution.** The system analyses markets, generates signals, sends alerts, maintains journals, and runs walk-forward backtests.
- **Stack:** Python 3.10+, FastAPI (`webui.py`), Vanilla JS/HTMX-style HTML (`web/*.html`), JSON-only storage (no DB), Yahoo Finance / TwelveData / Finnhub / Kraken (`providers.py`).
- **Deployment:** Runs locally, usually under `tmux` for `webui.py` + `sentinel.py`. Telegram bot (`telegram_bot.py`) + push alerts (`telegram_alert.py`, `alerts.py`). Public repo: `eraseredraw/liquidity-desk`.
- **Status:** Active research tool. 13k+ lines of Python. 216 passing pytest cases. Git workflow with signed commits.

---

## 🧠 2. Core Trading Philosophy & Hard Rules
1. **Analysis without recorded outcome = opinion.** Every substantive market review must end with a written 24–36h forecast saved to archive.
   ```python
   import thesis, verdict, verdict_log
   market = thesis.collect(force=True)
   packed = verdict.market_snapshot(market)
   verdict_log.record_assistant(market, forecast, model="...", horizon_hours=36)
   ```
2. **Forecast ≠ raw LLM response.** Record type `assistant_forecast`, provider `OpenCode assistant`. Model field must reflect actual identity used.
3. **Snapshots must match candidate levels verbatim.** Zones come from `candidate_reversal_levels`; self-generated or rounded prices fail validation.
4. **Scenario probabilities sum to 100.** `up_pct + down_pct + sideways_pct == 100`. Subjective, not calibrated statistics (until we fix that).
5. **Grading window:** Hours bars closed fully within horizon. Checks: `direction_hit`, `zone.outcome`, `scenario.brier_score`. Thresholds fixed ex-ante (`0.5·ATR(H1)`, `ZONE_POST_TOUCH_BARS`, sideband sigma).
6. **`not_measurable` is honest, not a miss.** Session gaps/data holes get graded explicitly, never left `pending`.

**Hard Rule:** Never change grading thresholds retroactively. Archive exists precisely to prevent hindsight tuning.

---

## 🏗️ 3. Architecture & Data Flow
```
data providers (Yahoo/12D/Finnhub/Kraken)
        ↓
strategy.py / strategy_signal.py → pool levels, structure, POI → signal_from_features()
        ↓
consumers:
  - sentinel.py   : background loop (adaptive ATR, M5 BOS, kill-zone, news veto)
  - thesis.py     : multi-symbol consensus snapshot (MTF agreement, sentiment, calendar)
  - verdict.py    : single-call LLM advisory per snapshot (never overrides SL/TP)
  - signals_log.py: tier A/B/C/D logging, Wilson interval WR
  - oracle.py     : tracks advice vs fact 24h later for score calibration
        ↓
outputs:
  - telegram_bot / alerts.py (heads-up + entry/cancel pairs)
  - webui.py (/ desk_v2, /screen, /classic, /chart, /reviews APIs)
  - journal.py / verdict_log.py / replay_journal_*.jsonl
```

**Config-driven:** `risk_guard.json`, `sentinel_config.json`, `atr_baseline.json`. Secrets only in untracked `data_source.json`.

---

## 🔬 4. Empirical Findings & Calibration State

### ✅ What Works (Backtested & Validated)
| Mechanic | Params | Expectancy | WR | PF | t-stat | Sample | Split Quality |
|----------|--------|------------|----|----|--------|--------|---------------|
| **Zone Break Continuation** | SL 1.5 / TP 2.0 | +0.215R | 57% | 1.51 | 2.97 | 225 | train +0.133 / test +0.372 |
| Zone Break | SL 1.5 / TP 3.0 | +0.349R | 52.8% | 1.75 | **3.56** | 193 | train +0.254 / test +0.531 |
| Replay v2 Zone Reaction | — | — | 60.4% reacted | — | — | 1302 zones | Brier 0.234, 123 records |

**Break entry is the tradeable signal.** Mean reversion/rebound off touched zones underperforms (`−0.1R`). Breakout continuation survives costs. M15 and H1 both positive; M15 slightly weaker expectancy but higher frequency.

### ❌ What Failed / Was Rejected
- **Session Filter (KillZone only):** Hypothesis tested → failed. Breaks *outside* KZ yield +0.28R vs +0.17R inside. Treating KZ as required filter would discard profitable trades.
- **Pre-Session Day Move Prediction (daymove_lab.py):** R1 continuation (price ≥0.5 ATR from prev close) → 55.4% hit vs 51.8% baseline. Train 52% / Test 63% → unstable. R2 M15 break → 52.3%. **Conclusion:** pre-session internal data cannot reliably call the main daily move. Reliable edge emerges *after* session open (i.e., the break itself).
- **Scenario Simulation (`scenario_lab.py`):** Works well as probabilistic distribution generator. Hour-of-day bootstrap from history up to T. Calibrated on replay snapshot: simulated `down` 41.4% vs realized `down`; zone react probs 0.79/0.73 both hit; main excursion 6.52 ATR inside p90 (6.96). Not a predictor, a calibration engine.

### ⚠️ Known Weak Points
- **Direction Hit Rate:** Currently `46.4%` (32/69). Worse than coinflip because forced directional bias on neutral/weath states counts as miss. `wait`/`neutral` must be excluded from denominator. Honest metric will sit ~60–65%.
- **Probabilities are Round Numbers:** 30/30/40 and `56%` reaction probability hardcoded from early observation. Must migrate to empirical frequencies from `replay_report.json` and live archive scoring.
- **Alert TP Still 2.0:** Best test-split params show `SL 1.5 / TP 3.0` dominates (t=3.56, test expectancy +0.531). Requires holdout validation before changing alert defaults.

---

## 🔄 5. Active Work Items & Blockers

### In Progress
1. **Fix `stats()` hit-rate denominator** in `verdict_log.py` (~line 760): exclude `wait`/`neutral`/`unevaluable` from direction denominator. Only count explicit `long`/`short` biases with measured outcomes.
2. **Calibrate scenario probabilities** from replay frequencies (`replay_report.json`) instead of round 30/30/40. Apply to `verdict_log.record_assistant()` scoring path.
3. **Instrument-level break entry breakdown**: compute per-symbol expectancy, drop worst performers from alert routing config.
4. **Validate SL 1.5 / TP 3.0 on test split** → if stable, update `alerts.py` default `break_enabled` config.

### Blocked
- **No pre-event snapshot for major moves:** Gap between last archived state and price action leaves no "instantaneous view" showing what the engine actually saw pre-fall. Only retrospective H1/M15 replay available.
- **Decision:** whether to treat `wait` as "neutral prediction not counted" in hit-rate calculation (will lift honest % significantly) or keep as miss. Current plan: exclude from denominator.

### Completed Recently
- Replay v2 with M15 levels, H1/M15 split, fast batch-save (123 records, 1302 zones)
- Merge `/classic` into main dashboard (`/`) with DEEPER tab
- Audit fixes: hero marker, `/tv` redirect, 0 fails
- Break alert event added to `alerts.py` (UI tab implemented)
- Disk cleanup policy + auto-rotation (`journal_cleanup.jsonl`)
- `daymove_lab.py` + `scenario_lab.py` labs committed (`fa6a4b0`)
- New forecast archived: `2790d44dfe90422baf2a910e0a12e6c9` (10 symbols, 14 zones, 36h horizon)
- 216 tests green across all suites

---

## 💻 6. Development Conventions & Runbooks
- **Tests:** `pytest tests/` (216 cases). Node render tests: `node tests/*.mjs`.
- **Git:** Feature branches → squash merge to `main`. Commit msgs follow conventional style. Signed/annotated preferred.
- **Pricing/Providers:** Main provider `neuroapi` (Optimal tariff, RUB billing). Cheap chat <100₽/1M out: `qwen3.7-flash` (4.26₽ in / 18.47₽ out), `hy4-flash` (7.65/30.60), `claude-haiku-5-5` (10.93/54.64), `gpt-6-luna` (10.93/54.64), `qwen3.8-flash` (16.39/51.36), `glm-5.3-flash` (16.39/54.64). Uncensored tariff models exist in catalog but backend temporarily unavailable.
- **Secrets:** `.auth.env`, `data_source.json` → `.gitignore`. Provider cascade order locked by owner consent.
- **Language:** Code/commits/PRs in English. Chat/notes in Russian. Archival docs bilingual where useful.

---

## 📁 7. Critical File Index
| Path | Role |
|------|------|
| `strategy.py` / `strategy_signal.py` | Core signal engine: MTF levels, structure, `signal_from_features()` |
| `verdict_log.py` | Forecast archive schema, `grade_assistant()`, `stats()` function |
| `verdict.py` | One-call LLM advisory per snapshot |
| `thesis.py` | Multi-symbol consensus snapshot aggregator |
| `alerts.py` | Two-stage alert router (heads-up → entry/cancel), default configs |
| `replay_pnl.py` / `replay_pnl_report.json` | Walk-forward PnL grid search results |
| `replay_report.json` | Zone reaction frequencies, Brier scores |
| `replay_journal_m15.json` | Full replay dataset (M15 levels, H1/M15 split) |
| `daymove_lab.py` | Ex-ante daily main move prediction attempt |
| `scenario_lab.py` | Bootstrap Monte Carlo path simulator (hour-of-day) |
| `web/desk_v2.html` | Primary decision UI at `/` |
| `web/dashboard.html` | Classic deep dashboard at `/classic` |
| `webui.py` | FastAPI server + routes/API endpoints |
| `tests/test_verdict_log.py` | Batch-save, range-covers-snapshot tests |
| `docs/TASKS.md` | Active task tracker |
| `docs/ROADMAP.md` | Long-term evolution path |
| `AGENTS.md` | Project operating rules |

---

## 🎯 8. Next Moves (Priority Order)
1. Patch `stats()` in `verdict_log.py` → honest direction hit rate
2. Wire replay frequencies into `scenario_probabilities` payload → lower Brier
3. Per-symbol break expectancy table → prune low-expectancy instruments from alert routing
4. Validate `SL 1.5 / TP 3.0` on independent test split → switch alert defaults if confirmed
5. Commit, run 216+ tests, push
6. Maintain forecast cadence per AGENTS.md rules; schedule automated `grade_assistant(force=True)` post-horizon

---
*Archive generated from live codebase + conversation memory. Last updated: 2026-12-16.*
*When injecting into a new LLM session, paste this entire block as system context. Do not modify grading constants retroactively. Trust holdout > DEV.*
