# Liquidity Desk

[![CI](https://github.com/eraseredraw/liquidity-desk/actions/workflows/ci.yml/badge.svg)](https://github.com/eraseredraw/liquidity-desk/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

A local manual-trading decision desk and paper-research system: liquidity levels and zones,
a deterministic signal engine, backtests with an honest DEV→OOS→HOLDOUT protocol, a background
sentinel with alerts, a paper ledger, and a browser dashboard.

> **Status: usable for manual analysis and paper research; not a proven money-making system.**
> Broker/live order execution is not enabled by default; it can be connected with owner-supplied credentials while the Risk Engine stays authoritative. F9/F9b remain NO-GO, measured
> costs are not supplied, and no profitability is guaranteed. Not investment advice.
> Start with [docs/README.md](docs/README.md) and [docs/PRODUCT_SPEC.md](docs/PRODUCT_SPEC.md).

## How to read the numbers

The system searches parameters over a grid, and that search **is not enough**. A config is
considered usable only if it passed the holdout — a withheld period that took no part in the
optimization:

| Sample | What it is | Why it is not proof |
|---|---|---|
| DEV | fit on all data except the last 180 days | parameters were tuned on it — this is the overfitted sample |
| OOS 6m | the following 180–365 days back | intermediate check |
| **HOLDOUT 6m** | the last 180 days, excluded from fitting | **the only honest answer to whether the config works** |

Positive expectancy on DEV with a negative holdout is a sign of overfitting, not a signal.
That is why the dashboard shows the holdout as a large number. The grid snapshot
(`reports/backtest_grid.json`, generated 2026-08-18) is stale; runtime gates now
expose snapshot age and owner overrides explicitly (`/api/gates` — see
`docs/RISK_ENGINE_REPORT.md`). In that snapshot `holdout_ok = true` for GBPJPY,
EURJPY and USDCHF; stale validation never silently enables trading — see the
"Validation" tab and `docs/REPOSITORY_STATE_REPORT.md`.

**The symbol set changes only through recalibration (`grid_backtest.py`), never by hand.**
Grid conclusions are sensitive to the data source and the sample.

## Validation / F9

The F9 validation protocol (`liquidity_desk/trading/validation_f9.py`) evaluates
10 symbols × 2 setups (breakout H1, reversal M5) on a chronological
DEV 50% / OOS 25% / HOLDOUT 25% split, with per-tier tables, 1000-draw
deterministic bootstrap CIs for net expectancy and win rate, 12m × 3m
walk-forward stability, a buy-and-hold benchmark, and multiple-testing
corrections (Bonferroni, Holm and BH over 20 cells). The kill gate rejects a
cell when Wilson-upper WR < required WR (or n < 10, or net expectancy <= 0).

**H70 (70% win rate) is rejected; the F9 verdict is NO-GO under assumption
costs.** On holdout, 18/20 cells were killed; the two survivors
(`XAUUSD reversal_m5`, `BTCUSD reversal_m5`) had n < 20 and failed the GO gate
(holdout net expectancy >= +0.3R and n >= 20). Maximum holdout WR was 50%
(n=18); 0/20 cells passed the multiple-testing correction, while lookahead
checks passed 20/20 and survivorship checks passed 10/10.

Fallback shape: stop 1 ATR, target 3–4 ATR, expected WR 30–45%, conditional on
positive net expectancy measured on holdout after F1 is unblocked. All metrics
are marked `costs_measured=false`, `costs_source=assumption` until F1 provides
measured costs. Full report: [`docs/SESSION_REPORT_F9.md`](docs/SESSION_REPORT_F9.md);
machine-readable run: `reports/f9_validation_report.json`.

**F9b fallback validation is NO-GO.** The fallback payoff shape was tested on
40 cells (10 symbols × 2 setups × targets 3 and 4 ATR): 36/40 cells were
killed, 4 remained alive but none reached the GO gate (`net_exp >= +0.3R` and
`n >= 20`; best +0.0662R), and 0/40 cells landed in the expected 30–45% win
rate band. Combined multiple-testing over all 60 F9+F9b cells found 0
rejections (Bonferroni/Holm/BH; minimum raw p 0.12288). H70 remains rejected.
Full report: [`docs/SESSION_REPORT_F9b.md`](docs/SESSION_REPORT_F9b.md);
machine-readable run: `reports/f9b_validation_report.json`.

Current 12-section validation summary (F9 H70 rejected, F9b fallback rejected,
combined MT, assumption costs, F1 BLOCKED): [`docs/SIGNALS_UPDATE.md`](docs/SIGNALS_UPDATE.md).

## Current status (2026-12-31)

Phase 1–3 (paper core, strategy intelligence, autonomous research lab) are complete
and verified; Master System Audit (Phase A–D), Master Execution Task, market-data integrity,
paper margin reservation and the autonomous paper tick are done. The product shell is portable
(portable service scripts, `scripts/doctor.py`, docs index) and verified on a live local server;
the single biggest money blocker is still **no measured costs + no independently validated edge**
(F9/F9b NO-GO). See [docs/README.md](docs/README.md) for the canonical map and
[docs/PRODUCT_SPEC.md](docs/PRODUCT_SPEC.md) for the capability map and open money-path questions.
Overnight Master Development (Phases A→N): see
[`docs/OVERNIGHT_MASTER_REPORT.md`](docs/OVERNIGHT_MASTER_REPORT.md).
Key reports:

- [`docs/PHASE3_FINAL_REPORT.md`](docs/PHASE3_FINAL_REPORT.md) — Research Lab verdict: COMPLETE.
- [`docs/REPOSITORY_STATE_REPORT.md`](docs/REPOSITORY_STATE_REPORT.md) — source-of-truth table (docs vs code).
- [`docs/MARKET_DATA_AND_F1_REPORT.md`](docs/MARKET_DATA_AND_F1_REPORT.md) — providers,
  provenance envelope, opt-in measured-costs path (`LD_MEASURED_COSTS`).
- [`docs/RISK_ENGINE_REPORT.md`](docs/RISK_ENGINE_REPORT.md) — controls, missing venue
  specs, gate snapshot-age.
- [`docs/PAPER_TRADING_AND_BACKTEST_REPORT.md`](docs/PAPER_TRADING_AND_BACKTEST_REPORT.md) —
  execution assumptions and honest limits.
- [`docs/RESEARCH_LAB_REPORT.md`](docs/RESEARCH_LAB_REPORT.md),
  [`docs/NEXT_STAGE_IMPLEMENTATION_PLAN.md`](docs/NEXT_STAGE_IMPLEMENTATION_PLAN.md) — what's next.
- [`docs/TRADINGVIEW_INTEGRATION_REPORT.md`](docs/TRADINGVIEW_INTEGRATION_REPORT.md) —
  Lightweight Charts (Apache-2.0) status; deep integration deferred to P2.

Measured costs remain `measured=false`; F9/F9b stay NO-GO; no profitability claim.
The opt-in F1 path is ready: `build_measured_costs.py` converts a broker MT5 M1 export +
broker spec into a provenance-carrying measured JSON, and `measured_costs_delta.py`
recomputes F9/F9b on it with a measured-vs-assumption delta. Without an export the path
stays **BLOCKED** (`costs_source=assumption`). Cleanup and current state:
[`docs/CLEANUP_REPORT.md`](docs/CLEANUP_REPORT.md), [`CHANGELOG.md`](CHANGELOG.md).
M5 BOS sniper offline research is **NO-GO** (86 trades avg -0.202R, OOS 21 trades
avg -0.279R, paper replay -0.496R; [`docs/M5_SNIPER_RESEARCH.md`](docs/M5_SNIPER_RESEARCH.md));
by owner decision (31.12.2026) it is returned to active paths (`advice`, registry,
sentinel config) as a watch/paper signal with the NO-GO caveat kept explicit — no
profitability is claimed.
The virtual paper ledger drives the forward scoreboard: `GET /api/paper/scoreboard` and
the panel on `/paper` show `collecting` (<20 closed), `active` (`avg closed_r > 0`) or
`demoted` (`avg <= 0`); `d1_breakout`/`intraday` stop emitting new entries for a
demoted model. Heatmap: `/heat` + `GET /api/heat` (empirical H1 touch density, not an
order book) renders immediately and is linked from the home header as `HEAT`;
on `/chart` the heat layer is overlaid on the candles (toggle, 6m/1y/2y
window, hot-zone labels) together with the empirical H1/day touch base rates
(`magnets`, see `docs/LIQUIDITY_MAGNETS_RESEARCH.md`; not a winrate or signal). The paper form now
shows the required deposit for 0.01 lot when the Risk Engine vetoes a too-small account.
Optional verified holiday/early-close calendar: `LD_MARKET_CALENDAR` local JSON
(operator-supplied; unconfigured keeps empirical session rules); read-only status
at `/api/market-calendar`. В репозитории лежит проверенный FX-календарь
`config/market_calendar.json` (OANDA US holiday trading hours, 2026-12-24/25,
2026-12-31, 2027-01-01); включите его через `LD_MARKET_CALENDAR=config/market_calendar.json`.

## Modules

Paths in the table are inside `liquidity_desk/` unless noted (`web/`, `docs/`).

| Module | Purpose |
|---|---|
| `strategy.py` / `strategy_signal.py` | H4/D1 level pools, liquidity zones, POI, market structure. `signal_from_features()` is the single source of truth about the signal for live, backtest, and grid |
| `backtest.py` / `grid_backtest.py` | Event-driven backtest on the same signal logic; grid search with DEV→OOS→HOLDOUT |
| `sentinel.py` | Background watcher: adaptive ATR zones, NY open, M5 sniper (owner-returned; research NO-GO caveat), kill-zone and news filters, Telegram alerts |
| `agent_loop.py` / `strategy_registry.py` | Sentinel strategy routing: routing → planner → step → evaluator → stop → synthesis |
| `llm_review.py` | E4/F7 bull/bear/judge review of setup structure in `agent_loop`; `llm_review` / `llm_review_skipped` events in `agent_events.jsonl`; quality checked against `verdict_log` oracle |
| `advice.py` / `chart.py` | Per-symbol report on demand: signal, score, risk levels, chart rendering |
| `oracle.py` | Multi-TF consensus: compares past advice with the fact 24 h later, for score calibration |
| `journal.py` | Trade journal with risk in R; `check` reminds the safe rule, `trail` trails by H4 |
| `chain.py` | E5b/E5c zero-risk hedge chain candidate generator: `chain_candidate` events, positive-lock SL, chain limits (`chain_max_depth`, `growth_cap`, `chain_margin_reserve`); `docs/SESSION_REPORT_F8.md` |
| `telegram_bot.py` / `telegram_alert.py` | Long-polling bot (`/market`, `/advice`, `/status`) and push alerts |
| `alerts.py` | Two-stage notifications: heads-up before the H1 close, then the exact entry or a cancellation (`docs/ALERTS.md`) |
| `data/bar_archive.py` | Append-only local archive of closed M15/H1/5m bars in `var/history` (gitignored); MTF loop merges fresh cached bars each pass so M15 ORB can be re-validated on longer history; CLI `--from-cache`/`--status` |
| `paper_scoreboard.py` | Forward paper scoreboard: closed virtual trades (`avg closed_r`) decide whether a model keeps emitting entry points (demote at ≥20 closed and avg ≤ 0) |
| `webui.py` | FastAPI server: pages, chart cache, quotes, verdict archive, journal and forecast APIs |
| `web/desk_v2.html` | Main decision page at `/`: D1 breakout entry points, what to enter now, lot from equity and risk, journal with closed-trade stats, gate warnings, snapshot refresh, and the «Глубже» tabs (validation/advice/verdicts/calibration/breaks); modern skin `web/redesign.css` |
| `trading/d1_breakout.py` | Daily Donchian-20 breakout candidate (2×ATR stop, 4R target, 20-day hold): scanner, chart markers, Telegram alerts (`docs/D1_BREAKOUT_STRATEGY.md`) |
| `web/screen.html` | Market screener at `/screen`: presets, class filter, sorting, ATR and relative strength |
| `research/m15_strategies.py` | Offline M15 intraday research bench: ORB, liquidity sweep + reclaim, BOS+FVG retest, EMA pullback, plus descriptive ATR impulse/range; train/OOS sweep, anchored walk-forward (`--walk-forward`), CLI and read-only `/api/research/m15` |
| `research/vembit_layer.py` | Optional Vembit-style research layer: 15 independently implemented strategies from Vembit's public list, opt-in via `vembit=1`/checkbox/`--vembit`; Vembit API/account/live adapter can be added with owner-supplied keys; research-only by default, no promotion (`docs/VEMBIT_LAYER.md`) |
| `research/paper_replay.py` | Research-only replay of M15 events through the real paper engine in an isolated temporary state (Risk Engine, margin cap, costs, ledger, optional small-deposit `equity` and 0.01-lot required-deposit helper); never touches user `var/paper_state.json` |
| `research/m5_bos.py` | Offline M5 BOS research bench around `m5_sniper.check`: closed-bar window, causal D1/H4 labels, next-open/stop-first evaluator, KZ/H4 subsets; NO-GO report `docs/M5_SNIPER_RESEARCH.md` |
| `research/quant_audit.py` | Pure-Python research audit: percentile bootstrap CI for mean net R, normal-approximation t-stat, Monte Carlo bootstrap drawdown, Benjamini–Hochberg FDR; no dependencies, descriptive only |
| `web/chart.html` | One instrument, full size: every level labelled, thesis, outcome, alternatives |
| `web/reviews.html` | Verdict post-mortems across symbols: expected vs fact, why it failed, where the money was |
| `thesis.py` | "Where to look" aggregator across all instruments at once: direction from MTF agreement, levels, kill-zone, sentiment, news, data quality |
| `verdict.py` | AI verdict in one call per snapshot; advisory only, never overrides levels or SL/TP |
| `signals_log.py` | Signal journal: tiers A/B/C/D, outcome grading by bars, WR with Wilson interval |
| `verdict_log.py` | Verdict archive: market snapshot with SHA-256, outcomes by 1/3/5 daily closes, a separate `assistant_forecast` record type graded on elapsed hourly bars |
| `econ_calendar.py` | Veto 30 minutes before high-impact events |
| `fxssi.py` | Retail current ratio, contrarian bias |
| `providers.py` | Candle chain: TwelveData → Finnhub → Kraken → Yahoo (API keys sent in headers, never query strings) |
| `core/symbols.py` | Single source of truth for the 10-instrument universe: Yahoo tickers, contract/quote specs, strategy params, calendar currencies; served at `/api/symbols` |

## Repository layout

```
liquidity_desk/       Python package
  core/               shared primitives: costs, sizing, risk_guard, journal, logs
  data/               market data providers, thesis, calendars, sentiment
  trading/            strategy, setups, alerts, sentinel, indicator, advice, paper trading
  research/           backtests, labs, pattern/lock research
  llm/                verdict, oracle, assistant forecast, reviews
  webui.py            FastAPI app
web/                  HTML/JS UI pages and i18n
config/               file-driven configs (secrets ignored)
reports/              backtest/report artifacts
scripts/              restart/deploy helpers and audits
tests/                pytest + Node render smoke tests
var/                  ignored runtime state/caches/logs
```

See `docs/LAYOUT.md` for details; UI contracts — `docs/UI.md`, engine — `docs/ENGINE.md`, configs — `docs/CONFIG.md`, validation state — `docs/SIGNALS_UPDATE.md`.

## Architecture

```
 data (providers.py)        HTTP: candles, economic calendar
        |
 logic                     strategy → zones/structure → signal_from_features
        |
 consumers                 sentinel (background loop) | advice (on-demand) | oracle (tracking)
        |
 outputs                   Telegram | dashboard | markdown reports | journal
```

Config is file-driven: `config/risk_guard.json` (risk limits),
`config/sentinel_config.json` (sentinel parameters and universe),
`config/atr_baseline.json` (volatility baseline).
Secrets live only in the untracked `config/data_source.json`, see `config/data_source.json.example`.
Runtime state, caches and logs live under ignored `var/`.

## Quick start

```bash
python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
python3 -m pip install -r requirements.txt
cp config/data_source.json.example config/data_source.json   # optional: free keys
python3 -m liquidity_desk.webui        # http://127.0.0.1:8000/

# background/tmux alternative (portable from any repo path):
bash scripts/restart_webui.sh
curl -s http://127.0.0.1:8000/api/health
python3 scripts/doctor.py       # manual/paper ready vs live blockers
```

The app works without API keys using the free/keyless provider chain. `/` is the decision
desk, `/screen` the screener, `/chart` one instrument, `/paper` paper ledger,
`/strategy` and `/research` diagnostics, `/diagnostics` data/system panels.

One-shot tools:

```bash
python -m liquidity_desk.trading.advice --symbol XAUUSD
python -m liquidity_desk.research.m15_strategies --list
python -m liquidity_desk.research.backtest
python -m liquidity_desk.research.grid_backtest
python -m liquidity_desk.trading.signals_watch
python -m liquidity_desk.core.journal stats
```

Tests are offline-safe: `python3 -m pytest -q -m 'not slow' --ignore=tests/test_market_quotes_api.py`
(898 passed, 2 skipped, 4 deselected on 2026-12-31; 0 failures — range/breakout and lifecycle tests are deterministic without local `var/` caches). The candle transport is replaced with
fixtures via `_FETCH_OVERRIDE`, no network. CI also runs pytest on 3.11/3.12 plus Node render
tests. Use the catalog for a fast loop:

```bash
python3 scripts/test_catalog.py run liquidity_desk/core/metrics.py
python3 scripts/test_catalog.py run --changed
python3 scripts/test_catalog.py check
```

Dashboard check without a browser (Chromium does not start in this environment, the renderer
dies with GPU exit_code=5):

```bash
node tests/render_test.mjs           # fixtures, offline
node tests/render_test.mjs --live    # against http://127.0.0.1:8000
```

Background: `python -m liquidity_desk.trading.sentinel --once` for a single check, `python -m liquidity_desk.trading.sentinel` for the loop.
On Windows there are `scripts/windows/run_*.bat` wrappers; `scripts/windows/install_sentinel.bat`
registers the sentinel with the scheduler at logon, without a console.

## Data source limits

The dashboard design is driven by the fact that the project has no working paid data source,
while the free one is banned. Measured 24.11.2026 on this host:

| source | state |
|---|---|
| Yahoo Finance | TCP handshake times out (query1 and query2; 12 s × 2 hosts × 2 attempts). Google, GitHub, and neuroapi return 200 from the same host, so this is an IP ban after ~48 requests per run, not a rate limit |
| TwelveData free | 8 req/min, 800/day — but `data_source.json` contains placeholders like `YOUR_..._KEY` (23 chars vs the real 32 hex). A real key never existed in the project |
| Finnhub | same: placeholder (20 chars) |
| Kraken | works without a key: XAUTUSD, ZGBPZUSD, ZEURZUSD, XBTUSD return OHLC (verified by direct request, 1436 pairs); public OHLC caps at ~720 bars/request (≈30d H1), ranges beyond the cap are rejected, not silently truncated |
| stooq | serves a proof-of-work page instead of CSV |

Hence rules baked into code rather than into hope:

- `/api/overview` makes zero requests to the candle provider. The heavy `analyze_symbol` is
  2 requests per symbol (`1d/6mo` and `1h/2mo`, other TFs are resampled) — it lives in a
  separate `/api/thesis`, and the AI verdict in `/api/verdict`. Different endpoints because
  the costs differ by two orders of magnitude: instant, ~37 s, minutes.
- The source is chosen by a probe before a run. The source label, the number of substituted
  instruments, and the number of instruments without a source are visible in the page header.
- Substitution is visible on the instrument card, not just in the header: gold on Kraken is
  tokenized XAUT, not spot. The basis was measured: 3559.8 vs 3571.9 (−0.34 %), which is
  significant against a 0.5 % stop.
- GBP/JPY and DAX are marked `none`. A synthetic cross via a stablecoin is deliberately not
  built: a price assembled from two order books is not the instrument's price.
- Only successful symbols go into the cache; a total failure is never recorded as "fresh".
  Otherwise one bad minute turns into 15 minutes of an empty page.

Yahoo and TwelveData date bars differently, and `GC=F` is a futures contract against spot
`XAU/USD` (around 1.5 %). The system is unified on spot through `providers.fetch`.

## Layout

```
 *.py                      logic: strategy, backtest, sentinel, advice, oracle, journal, webui
 web/desk_v2.html          main decision desk (deep tabs inside)
 *.json (config)           risk_guard, sentinel_config, atr_baseline
 *.json (artifacts)        backtest_stats, backtest_grid, oracle — generated snapshots
 scripts/windows/run_*.bat Windows wrappers
 docs/CHECKLIST.md         work status; docs/SYSTEM_BRIEF.md — refactoring contract
 docs/PLAN.md              next work plan and acceptance criteria
```

Runtime artifacts (`advices/`, `alerts/`, `snapshots/`, caches, `journal.json`,
`positions.json`, `oracle.json`) are in `.gitignore` — they are recreated by runs.

## Backlog

Current development priorities are defined in
[`docs/PRIORITY_TRADING_INTELLIGENCE.md`](docs/PRIORITY_TRADING_INTELLIGENCE.md),
with the concrete next-step queue in
[`docs/NEXT_STAGE_IMPLEMENTATION_PLAN.md`](docs/NEXT_STAGE_IMPLEMENTATION_PLAN.md):
market-data quality, the existing signal engine, independently measured SINGLE ENTRY
and E5b/E5c paper strategies, Oracle/agent evaluation, reproducible paper research,
and honest OOS validation. This supersedes the older backlog ordering below.

- Audit and close data-quality gaps; keep source attribution and stale/missing-data states visible
- Complete and compare SINGLE ENTRY and LOT ACCELERATION paper lifecycles; `paper_engine.py`
  records observed post-entry MFE/MAE on closed orders and accepts manual orders plus
  opt-in `process_signal()` (`LD_PAPER_AUTO=1`, `single_entry` only), while
  the unwired duplicate `paper_trading.py` was removed (31.12.2026), so `paper_engine.py` is the single paper engine; E5b/E5c remains candidate-only
  and `docs/POSITION_MANAGEMENT_SPEC.md` is design-only (no partial TP / trailing stop activated)
- Validate net results with realistic costs and chronological DEV/OOS/HOLDOUT; F9/F9b remain NO-GO,
  transaction costs remain `measured=false` until a validated operator export is supplied
- Optional MT5 data export/adapter is future research infrastructure, not execution or proof of edge
- MQL5 Signals is a third-party copy-trading service, not a quote source; subscriptions/copying are deferred
