# Liquidity Desk — next work plan

Snapshot: 2026-12-15. Scope: correctness, robustness, engineering quality, and the
research loop. Each item has a machine-checkable acceptance criterion where possible.

## P0 — correctness and portability

1. **`signals_watch.load_cache()` guard.** A missing or corrupt `signals_cache.json`
   used to crash `advice.py` at import time, so a fresh clone could not run. Fixed:
   it now returns an empty snapshot. Test: `tests/test_audit_fixes.py`.
2. **Portable mempalace paths.** Five modules hard-coded `C:\Users\h04x\...`. Fixed:
   `MEMPALACE_PALACE` / `MEMPALACE_REPO` env first, home-relative defaults, filing is
   best-effort and never crashes the trading path. Acceptance: `grep -rF 'C:\Users' *.py`
   returns nothing; pytest green.
3. **UTC timestamps.** Naive `datetime.now()` in `filed_at` fields is replaced with
   `datetime.now(timezone.utc)` in advice/journal/llm_review/signals_watch/oracle.
4. **`/api/verdict-log` payload.** It shipped 1.8 MB per tab open because every record
   carried `chart_levels` and `candidate_levels` per symbol. Fixed: the list endpoint
   strips them; the detail endpoint `/api/verdict-log/{id}` keeps the full record for
   the forecast tab. Test: `test_verdict_list_is_compact_but_detail_keeps_levels`.
5. **Runtime artifacts untracked.** `verdict_journal.lock` and `trendline_check.json`
   are generated files; removed from git and ignored.

## P1 — engineering quality

1. **CI: ruff.** Add a minimal ruff config (E/F/I, line length 100) and a CI step;
   fix violations incrementally, module by module (no behavior change).
2. **Split the slow suite.** 166 tests take ~200 s, mostly archive thesis replay.
   Mark slow tests and document `pytest -m "not slow"` for the fast loop.
3. **API hardening.** Gzip middleware for large JSON endpoints, `Cache-Control` for
   `/api/entry-markers`, and a real readiness probe in `/api/health`.
4. **Logging instead of `print()`** in scripts (advice/backtest/grid) with a `--quiet`
   default for library use.
5. **Translate the remaining Russian code comments** (module docstrings are partly
   English already; the mechanical pass over all 34 modules is still pending) and the
   test docstrings. Code, comments, and docs are the public face; UI strings are a
   separate, optional pass.

## P2 — product and research

1. **Decide the fate of `signals_cache.json` / `positions.json`.** They have readers
   but no producer, so the consensus ×1.5 leverage boost is dead code. Either implement
   a producer (thesis → snapshot writer) with tests, or delete the path and its call
   sites. No third option.
2. **Enforce holdout results in live gating.** The checklist declares instruments
   disabled, but code never disables them. Move the decision to config
   (`sentinel_config.json`: `enabled` + `reason`) and make advice/sentinel honor it.
3. **Event-setup tier in `signals_log`.** `events.py` exists; the measured tier for
   event setups is still missing. Acceptance: a tier whose WR is computed separately
   with Wilson CI.
4. **Calibration loop.** 20–40 demo trades; entry-score calibration and Brier tracking
   on the dashboard. This is the only path from "advisory" to "measured".
5. **MT5 integration (interview-ready):** quote export with spreads, zone alerts
   (signal, never execution), and a short demo script.
6. **Optional: English UI.** Dashboard/desk/faq strings are Russian today; the repo
   documentation and code comments are English. Localizing the UI is a separate pass
   with the render test as acceptance.

## Desk (2026-12-15)

`/` — главная: решение вместо таблиц. Маршруты: `/screen` — скринер,
`/chart` — инструмент, `/reviews` — разборы, `/classic` — глубокий
дашборд (новости, валидация, журнал, пирамида), `/faq` — справка.
Старые `/v2` и `/desk` отвечают 307 на `/`, `/tv` — на `/classic`.

Что даёт главная:

- первый экран отвечает «куда входить сейчас», а не показывает тридцать чисел;
- лот считается из депозита и риска на сделку (`lotsFor`), а не берётся на глаз;
- у каждого плана видны R:R и деньги — риск и цель в долларах;
- журнал планов на телефоне (localStorage) с экспортом JSON и статистикой
  planned-vs-actual;
- сверху свежесть снимка и активная сессия (Лондон / Нью-Йорк / Азия);
- режимы «Просто / Детально» унаследованы через `web/mode.js`;
- журнал закрывает сделку по цене выхода и считает факт: R, деньги, winrate,
  средний R, профит-фактор — planned-vs-actual без ручного пересчёта;
- язык RU/EN — переключатель в шапке, ключ `ld_lang` в localStorage,
  `?lang=en` для скриншотов.

Проверка: `node tests/desk_v2_render_test.mjs`, маршруты — `tests/test_routes.py`,
разметка — `tests/test_ui_modes.py`. Язык: `web/i18n.js` + тест
`test_all_markup_keys_translated` (каждый `data-i18n*` обязан иметь ru и en).

## Screener (2026-12-15)

`/screen` — скринер: одна таблица на весь рынок,
пресеты, фильтр по классу и сортировка. Метрики (ATR%, Δ24ч, «VS рынок»,
спарклайн) считаются на клиенте из H1-свечей, поэтому сервер не отдаёт
новых тяжёлых эндпоинтов. Лот — из депозита и риска, как в v2.

Ссылка на страницу — в шапке v2. Проверка: `node tests/screen_render_test.mjs`.

## Alerts (2026-12-15)

`alerts.py` — двухстадийная схема: `pre` за `pre_lead_min` до закрытия H1,
затем `go` (цена, рамка 1×ATR/3×ATR, лот) или `cancel`. Уровни и условия
берутся дословно из архивного предикта, касание зоны обязательно, дубли
режутся (один раз на бар, пауза после отбоя, не больше трёх предупреждений
в час). Отправка по умолчанию выключена: события пишутся в `alerts_log.jsonl`,
смотрятся в `/api/alerts` и на главной. Описание и конфиг — `docs/ALERTS.md`.

## Signal research (2026-12-15)

Nine entry-rule families, an asymmetric payoff grid, a portfolio simulation, a
higher-timeframe check, a reversion-vs-momentum test and six chart-pattern
detectors — all with a 70/30 time split and gross-vs-net comparison.

Result: at H1, on these ten instruments, with retail costs, directional signal
is not distinguishable from zero. The lock's small-win/large-loss shape needs
70-90% accuracy and therefore cannot be supplied by any tested rule. Conflicts,
per-table analysis and the reasoning for each decision: `docs/SIGNALS.md`.
Code: `reversal_lab.py`, `trend_lab.py`, `reversion_lab.py`, `pattern_lab.py`.

## Lock / reversal-flip experiments (2026-12-15)

`lock_grid.py` and `flip_lock.py` are paper-only simulators of the hedge-lock
idea: increasing lots on each flip, the previous leg closed at breakeven, the
basket trailed to a minimum plus and hard-stopped. Tested on 2y H1 for ten
instruments with spread and commission, plus an oracle (perfect reversal) and
a lagged signal.

Finding: the lock is an exit/sizing overlay, not an edge. The break-even win
rate with a $1-5 minimum plus and a $40 hard stop is 70-90%; the lagged
signals deliver 56-70%. The oracle is profitable only where the market trends
hard (XAU/BTC) and mostly from the base leg, not the lock. Details, tables and
the MT5 EA plan: `docs/LOCK.md`.

## UI pass: fast data path and verdict post-mortems (2026-12-15)

1. **Candle cache.** The provider cascade took 17–25 s per instrument; `/api/chart`
   and `/api/market/quotes` blocked the first paint for a minute. Added a disk-backed
   hot cache (`.cache/candles`, `LD_CANDLE_TTL`, stale-while-revalidate) warmed at
   startup, and direct Yahoo first for UI reads. `/api/chart` is now ~60 ms warm;
   quotes never block. Acceptance: `desk_render_test.mjs`, `chart_render_test.mjs`.
2. **Desk first paint.** `/desk` renders the snapshot immediately, then loads quotes,
   markers and candles in the background; entry markers are requested per selected
   symbol instead of all ten. A card click opens `/chart?symbol=...`.
3. **Full chart page** (`/chart`): big H1 chart, price lines for entry/SL/TP/zones,
   archive arrows, levels table with distance from live price, thesis context
   (trend, 48h range position, volatility ratio) and the post-mortem.
4. **Verdict review** (`/reviews`, `/api/verdict-review`, `/api/verdict-reviews`):
   expected direction vs realized class, why it failed (level untouched, reaction
   failed, impulse beyond sigma, internal zone/bias contradiction, veto), and
   counterfactuals (follow the rule, long/short hold, each touched zone, no trade).
   Pure close-to-close arithmetic on closed H1 bars; costs are stated as excluded.

## Done in this pass (2026-12-15)

- English README.
- News parser tab with per-feed health (`/api/news`, dashboard tab, render assertion).
- Archive entry markers restored on `/desk` and `/dashboard` (prior commit).
- Repo layout: planning docs moved to `docs/`, Windows wrappers to `scripts/windows/`,
  local `AGENTS.md` untracked (kept on disk).
- P0 fixes 1–5 above.
- `.gitignore`: rotated logs (`*.log.*`), lock and trendline artifacts.
