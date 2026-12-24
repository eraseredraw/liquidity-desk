# RISK AND DEPENDENCY REGISTER

**Дата:** 2026-12-24  
**Scope:** technical risks, external dependencies, licensing concerns,
assumptions, mitigations. Budget `$0`; no live/broker execution.

## 1. Risk register

### R-01 — Assumption-based transaction costs

- **Class:** HIGH RISK, capital protection/statistical validity.
- **Evidence:** `config/costs.json` `_meta.measured=false`; F9/F9b reports
  `costs_measured=false`.
- **Impact:** no GO/profitability claim can be trusted; paper/backtest net
  results may be optimistic.
- **Mitigation:** optional MT5/broker export; fail-closed cost schema; explicit
  assumptions; never claim profitability until measured and independently
  validated.

### R-02 — Unrealistic execution model

- **Class:** HIGH RISK, paper realism.
- **Evidence:** paper settles by closed H1 bars, SL-first; no bid/ask/slippage/
  latency/swap/funding.
- **Impact:** paper edge may not transfer.
- **Mitigation:** label fill model; only closed bars; measured costs first;
  optional intrabar model as synthetic, never proof.

### R-03 — Stale validation / gate inconsistency

- **Class:** HIGH RISK consistency.
- **Evidence:** `reports/backtest_grid.json` generated 2026-08-18; gate config/
  defaults/current docs differ.
- **Impact:** users may see decisions based on stale holdout evidence.
- **Mitigation:** snapshot-age warning; document owner overrides; reconcile
  gates; no silent enable.

### R-04 — Missing venue specs (margin/leverage/liquidation)

- **Class:** HIGH RISK for future live, currently paper-only.
- **Evidence:** `risk_guard.py`/`sizing.py` have no venue margin/leverage model;
  min lot 0.01 hardcoded.
- **Impact:** sizing can look valid while venue unsafe.
- **Mitigation:** venue spec store, incomplete spec flag, conservative behavior,
  no live claims until complete.

### R-05 — Provider availability/IP bans and free source limits

- **Class:** operational risk.
- **Evidence:** Yahoo historically IP-banned; TwelveData/Finnhub placeholder
  keys; Kraken free with rate limit; GBPJPY/DAX no Kraken source.
- **Impact:** missing symbols/timeframes; slower fallbacks.
- **Mitigation:** provider chain, TTL failure cache, explicit fidelity/none, no
  synthetic cross.

### R-06 — Data finality/timestamp semantics

- **Class:** HIGH RISK correctness.
- **Evidence:** H1 timestamps conservatively treated as bar-open; provider
  finality not independently proven.
- **Impact:** possible settlement/signal timing bias.
- **Mitigation:** provenance/finality envelope; only final bars for paper; tests
  for non-final rejection.

### R-07 — File-based persistence concurrency

- **Class:** operational.
- **Evidence:** JSON/JSONL state in `var/`; locks/atomic writes used.
- **Impact:** corrupted files or lost writes under multi-process crash.
- **Mitigation:** atomic writes, locks, fail loudly on corrupt registries,
  backups before refactors.

### R-08 — Overfitting / multiple testing

- **Class:** statistical.
- **Evidence:** grid search, 20/40/60 cells; F9/F9b corrections show 0 GO.
- **Impact:** false edge claims.
- **Mitigation:** Holm/Bonferroni/BH, kill gates, HOLDOUT sealed, preregistered
  one-factor experiments.

### R-09 — AI heuristic probabilities interpreted as real probabilities

- **Class:** HIGH RISK interpretation.
- **Evidence:** `assistant_forecast._probabilities` heuristic; module notes not
  calibrated.
- **Impact:** user may treat model confidence as calibrated edge.
- **Mitigation:** score/probability separation; calibration gate; UI labels;
  no risk sizing from heuristic probability.

### R-10 — Agent value not proven

- **Class:** technical/strategy.
- **Evidence:** oracle/calibration exists, but no with/without-agent A/B.
- **Impact:** unnecessary complexity/latency.
- **Mitigation:** preregistered agent experiments; simplify/disable low-value
  agents after measurement.

### R-11 — Legacy documentation drift

- **Class:** technical debt.
- **Evidence:** README old test count; SYSTEM_BRIEF old stack; many session
  reports.
- **Impact:** wrong onboarding/decisions.
- **Mitigation:** this audit, update docs, archive superseded material.

### R-12 — UI duplication and CDN dependency

- **Class:** reliability/licensing.
- **Evidence:** unpkg in `index.html`/`dashboard.html`, multiple legacy pages.
- **Impact:** offline breaks, confusion.
- **Mitigation:** local vendored Lightweight Charts only; adapter; legacy
  redirects; remove after owner approval.

### R-13 — Optional `mempalace` personal dependency

- **Class:** dependency risk.
- **Evidence:** imports guarded in 5 modules; env default personal path.
- **Impact:** memory writes silently no-op on other hosts.
- **Mitigation:** make optional adapter; no trading correctness dependency.

### R-14 — Chain strategy misinterpretation

- **Class:** capital protection.
- **Evidence:** chain candidate not wired; lot progression limits exist.
- **Impact:** user could treat gross chain result as better net performance.
- **Mitigation:** independent paper account, anti-martingale/caps, chain not
  auto-executed, compare on identical net basis.

### R-15 — Research proposals accidentally activated

- **Class:** process risk.
- **Evidence:** governance/registries forbid ACTIVE/HOLDOUT.
- **Impact:** production changes without validation.
- **Mitigation:** governance only advisory, explicit human authorization,
  audit trail, immutable records.

## 2. Dependency register

### Runtime declared

| Dependency | License | Usage | Risk |
|---|---|---|---|
| pandas >= 2.0 | BSD-3 | dataframes/backtests | low |
| requests >= 2.31 | Apache-2.0 | HTTP providers/Telegram | low |
| fastapi >= 0.110 | MIT | WebUI API | low |
| uvicorn >= 0.29 | BSD-3 | ASGI server | low |

### Actual runtime undeclared

| Dependency | License | Usage | Mitigation |
|---|---|---|---|
| numpy | BSD-3 | research/patterns.py, tests | add to requirements or make optional |
| matplotlib | Matplotlib (BSD-compatible PSF-like) | research/chart.py | add optional extra; chart.py optional |
| pytest | MIT | dev tests | dev extras |
| ruff | MIT | dev lint | dev extras |

### External service dependencies

| Service | License/terms | Current status | Risk |
|---|---|---|---|
| Kraken public REST | free, public API; rate limits | works without key for many pairs | medium (rate limit, coverage) |
| Yahoo Finance chart endpoint | public web endpoint, no paid API | historically banned on host | medium/high availability |
| TwelveData | free tier with key, ToS apply | placeholder key only | none until real key |
| Finnhub | free tier with key, ToS apply | placeholder key only | none until real key |
| OpenRouter free | free LLM tier, availability variable | optional advisory | low (not required) |
| NeuroAPI | paid optional | optional; not mandatory | must not become requirement |
| Telegram Bot API | free with BotFather token | configured by user | low |
| FXSSI | third-party sentiment; must respect terms | optional, cache | medium if terms change |
| Economic calendar source | existing code/cache | source limitations visible | medium coverage |
| MQL5 Signals | paid/copy-trading | deferred, not used | none |
| TradingView Lightweight Charts | Apache-2.0 | vendored v4.2.3 | low |
| TradingView Advanced Charts / Trading Platform | private license | not available | do not assume |
| MT5 | broker/user-provided data export | parser only, unverified | no execution, no bridge |

### Internal storage dependencies

- `var/paper_state.json` — user runtime paper state; do not rewrite.
- `var/strategy_governance.json`, `var/strategy_experiments.json`,
  `var/research_results.jsonl`, `var/research_registry.jsonl` — append-only.
- `reports/*.json` — tracked validation artifacts; historical records not
  rewritten.

## 3. Licensing concerns

1. **TradingView Lightweight Charts** — Apache-2.0 verified; preserve notices.
2. **TradingView Advanced Charts** — not available; no integration assumed.
3. **TradingView widgets** — not used as data source; scraping forbidden.
4. **NeuroAPI** — optional paid; must not be mandatory.
5. **FXSSI / external feeds** — respect ToS; mark source; no undocumented use.
6. **Yahoo/Kraken** — public endpoints; no scraping beyond documented public API;
   handle bans honestly.
7. **MQL5 Signals** — paid subscriptions deferred; not quote source.
8. **MIT project license** — own repository remains MIT.

## 4. Assumptions to verify before future work

- H1 provider timestamps are bar-open and final.
- Paper R from entry/stop is acceptable for diagnostics, not execution proof.
- Cost assumptions are conservative, not measured.
- F9/F9b remain NO-GO.
- No strategy is independently validated for live execution.
- Multi-user/multi-venue risk is not proven.
- AI advice is advisory and not proven to improve signal quality.

## 5. Mitigation priority

| Priority | Action |
|---|---|
| P0 | measured costs path; provenance/finality; gate snapshot consistency |
| P1 | venue specs; unified signal registry; shadow mode |
| P1 | explicit emergency stop and rule-source audit |
| P2 | chart adapter/local vendor; agent A/B; metrics parity |
| P3 | docs cleanup; dependency extras; memory consolidation |
