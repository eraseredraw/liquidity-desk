# Code review — 14 модулей (сабагент, 2026-11-24)

Report below. Note: `/tmp/opencode/ld` vanished mid-review (symlink/move); the live tree is **`/root/work/liquidity-desk`** (same files, git HEAD `933b785`). All citations are `file:line` relative to that root; I verified each against the source, and where a claim rests on runtime data I cite the artifact (`oracle.json`, `backtest_stats.json`, `calendar_cache.json`, `trendline_check.json`, `journal.json`, `positions.json`, `sentinel_config.json`).

# Critical review — 14 files

Severity tags: **[CRIT]** breaks correctness/safety, **[BUG]** logic error, **[DEAD]** dead/unreachable/dup, **[RISK]** robustness, **[STAT]** methodology, **[MAINT]** maintainability.

---

## advice.py (706 lines, BOM at line 1)

**Bugs / logic**
- **[CRIT] Volatility veto is inverted and can never fire.** `atr_risk_factor` returns `factor = base/atr_now` (advice.py:217), so *high* volatility → `factor < 1`. The veto at advice.py:265 tests `factor >= cfg["atr_pause_limit"]` (=2.5, `risk_guard.json`) and the message says "рынок в разгоне" — it triggers only when ATR *collapses* to <40 % of baseline. Worse: `factor` is clamped to `max 2.0` (advice.py:217) while the limit is 2.5 → **the branch is mathematically unreachable**. CHECKLIST §2 advertises "ATR-скейлинг риска … x0.5-2.0" as fixed; it is not.
- **[CRIT] `build_advice` crashes on a fresh clone.** advice.py:308 and :514 call `signals_load_cache()` → `signals_watch.py:33-34` does `path.read_text` with no `exists()`/`try`. `signals_cache.json` is gitignored (`.gitignore:signals_cache.json`) and **no code in the repo ever writes it** (only readers: advice.py:542, signals_watch.py:33). Same for `positions.json` (currently `[]`, no writer). So the whole consensus/veto layer is dead *and* fatal.
- **[CRIT] Entry score is reported as if the veto didn't exist.** `escore/elabel` computed at advice.py:306; veto applied at :390-394 overwrites `verdict` and forces `signal="neutral"`, but line 403 still prints `ВХОД-СКОР {escore}/100 — СИЛЬНЫЙ ВХОД`. A human reads "strong entry" next to "ВЕТО". `signal_orig` (:393) is assigned and never used. **[DEAD]**
- **[BUG] Backtest stats are silently ignored due to schema drift.** advice.py:120 and :164 gate on `bt["trades_closed"] >= 10`. `backtest_stats.json` contains `trades_closed` **only** for XAUUSD and GBPJPY; GBPUSD (113 trades), EURUSD (48), DAX (17) have `trades_total` but no `trades_closed` → advice reports "бэктеста мало/нет — гоняй backtest.py" (advice.py:130) for a 113-trade backtest. The file also carries a `note` key that `backtest.summarize()` (backtest.py:150-167) never emits → it was produced by an older or hand-edited version. No schema validation anywhere.
- **[BUG] Winrate-only penalty contradicts expectancy.** advice.py:122-127: `wr>=45 and exp>0.2` → +20; `elif wr<40` → −15. XAUUSD in `backtest_stats.json` is `winrate 28.6 %, expectancy +0.74R` → scored −15 for a strongly positive system. The branch order makes RR irrelevant.
- **[BUG] `atr_risk_factor` is a mutating "getter", called twice per report.** advice.py:264 (inside `risk_guard`) and advice.py:474 each advance the EWMA (advice.py:216) and rewrite `atr_baseline.json` (advice.py:219) → effective alpha is 0.19, not 0.1, per advice run. `atr_baseline.json` is **tracked in git** → every run dirties the repo and races with sentinel.
- **[BUG] Timezone/ISO-string comparison.** advice.py:257-258 filters closed trades with `e.get("closed","") >= week_ago.isoformat()` — lexicographic compare of ISO strings. It works today only because `journal.py:117` writes tz-aware `+00:00` with microseconds. Any naive/other-offset/different-precision value sorts wrongly. `risk_guard.py:75` implements the same rule with a **different operator (`>` vs `>=`)** — two divergent copies.
- **[BUG] `zone_dist_pct=None` is formatted into the string.** advice.py:143/146 guard `is not None`, but the `else` at :149-150 renders `цена далеко от зоны (None%)`.
- **[BUG] Unguarded division by `a["last_price"]`** at advice.py:303, :437, :462 (no zero check); prices arrive 3-decimal-rounded from `strategy.py:403-415`, so for EURUSD a 1-pip rounding error can make `zone_dist` exactly 0 → spurious "цена в зоне входа" (+30 score, advice.py:144).
- **[BUG] Trend alignment test can never be satisfied with missing TFs.** advice.py:154-161 builds `trends` from `trend_d1/h4/h1`; `aligned` requires all three equal, and the "majority" branch (≥2) also counts `None`-free values only by luck. If any key is absent (older snapshots) the score silently drops 10-20 points.
- **[BUG] Asian-range fetch is wasted for crypto.** advice.py:338 calls `asian_range(YAHOO_SYMBOLS[sym])` (one HTTP round trip) and *then* discards the result at :339-340 for crypto.
- **[BUG] `dump_state` reads `signals_cache.json` with no existence check** (advice.py:542) inside a blanket `try` → returns `False`, printed as "[mem] state dump: no" (advice.py:660), hiding the real cause.
- **[BUG] Correlation block is filtered by one predicate and printed by another.** advice.py:605 computes `linked` with `abs(c)>=0.6`, then :607-611 injects **all** pairs from `corr.items()` regardless of threshold; `linked` is only used as a truthiness switch. **[DEAD]** partial.
- **[BUG] `write_market_now` bypasses every safety layer.** advice.py:675-686 builds the verdict purely from `a["signal"]` — no entry-score, no `risk_guard` veto, no kill-zone, no news veto. This file is exactly what `telegram_bot.py:60-65` serves as `/market`, i.e. **the unfiltered verdict is the one pushed to the trader**, while the filtered one sits in `advices/*.md`.
- **[BUG] `if not is_crypto or True:`** (advice.py:408) — always true; the M5-sniper block runs for every symbol. **[DEAD]** condition.
- **[BUG] Duplicate full recomputation:** advice.py:514 recomputes `cons` (disk read + `consensus()`) after :308 and never uses the result. **[DEAD]**
- **[BUG] `m5_sniper` H4 tag is always negative.** advice.py:412 passes `h4_trend=a["trend_h4"]` (`"bullish"/"bearish"`), `m5_sniper.py:106` compares it to `direction` (`"buy"/"sell"`) → `h4_ok` is always `False`/`None` → advice.py:415 prints `[H4 ПРОТИВ]` on every sniper signal.
- **[BUG] Hardcoded SL precision and SL buffer.** advice.py:371/376 print `SL {pool*0.995:.3f}` — 3 decimals for FX (should be 5); the 0.995/1.005 buffer is a magic number duplicated in `strategy_registry.py:167/175` and inconsistent with `strategy_signal.py:53/56` (`zone*sl_buf` vs `zone/sl_buf`).
- **[BUG] Lot sizing uses a hardcoded point value.** advice.py:493 `lot_size(balance, risk_pct, sl_dist, 10.0)` — `$10/lot` is applied to XAUUSD, DAX, BTCUSD and EURUSD alike; `sl_dist` is in *price units* (advice.py:488/490), so the printed lot is wrong by orders of magnitude per instrument. Contract specs are nowhere.
- **[BUG] `KeyError` exposure:** advice.py:103 (`e["status"]`), :579 (`journal.json` read with **no** try/except), :582/:587-588 — a corrupt or hand-edited `journal.json` kills the entire run (contrast :96-102 which does guard).
- **[BUG] `except Exception: check_news_veto = None`** (advice.py:25-28) plus `except Exception: pass` at :330-331, :420-421, :622-623 → the news veto, the chart, the sniper block and the M5 import can all vanish silently. 11 of 13 `except` blocks in this file swallow.

**Robustness**
- **[RISK] No HTTP budget control.** Per symbol one `build_advice` triggers: `analyze_all` (~7 fetches via `strategy.py:334-381`), `asian_range` (1), `m5_break_of_structure` (1), `m5_sniper.check` (1-2), `chart.render` → `analyze_symbol` + `4h` (8), plus `correlation_matrix` (6) and `fetch_news` (3) globally. ≈12+ requests/symbol ×6 symbols per run, with **zero candle caching** (`providers.py` has none). webui.py:400-402 documents the TwelveData free budget as 8/min, 800/day — advice.py alone exhausts it; `providers.fetch` (providers.py:110-129) then silently degrades to Yahoo.
- **[RISK] Non-atomic writes** at advice.py:219, :624, :654, :701 while sentinel/webui read the same files (`market_now.md` is read by `telegram_bot.py:64` → torn reads possible).
- **[RISK] Unbounded artifacts:** `advices/advice_<SYM>_<ts>.md` per symbol per run (advice.py:613/:624) and `snapshots/market_<ts>.json` (:654) with no rotation; `oracle.py:181` globs the whole directory every run, so runtime grows linearly.
- **[RISK] Hardcoded Windows paths** advice.py:31-32 (`MEM_REPO` has no env override, unlike `PALACE`); `sys.path.insert` at :17 and :46 grows the path on every `mem_available()` call.

**Maintainability**
- **[MAINT] `Optional` mistypes / mutable-default lies:** `risk_guard(..., cfg: dict = None)` (:250), `build_advice(..., journal: list = None, corr_pairs: dict = None)` (:291) — annotations say `list`/`dict`, defaults are `None`.
- **[MAINT] Giant dict passing:** `a` (the 30-key analysis dict from `strategy.analyze_symbol`) is threaded through `confidence`, `entry_score`, `risk_guard`, `build_advice`, and **mutated** inside them (advice.py:360-361 sets `a["m5_entry"]/a["m5_sl"]`). No dataclass/TypedDict.
- **[MAINT] Stringly-typed API:** sentiment is a Russian sentence parsed by substring (`"про-риск" in news_sent`, advice.py:178-183) produced by `trade_signal.news_sentiment` (:242-245). Any wording change silently zeroes the ±10 score.
- **[MAINT] `print()` ×8, no `logging` module in the entire repo.** BOM at line 1 violates SYSTEM_BRIEF §4 ("UTF-8 без BOM"). Hardcoded discipline text (:516-517 "+15-20 пунктов", "+40 пунктов") is pip-based and meaningless for DAX/BTC/gold; advice.py:367 hardcodes "EURUSD не торгуем" in a generic branch.
- **[MAINT] `write_market_now` defined after `main`** (:666), `mem_write`/`mem_search`/`mem_available` are copy #1 of 5 (SYSTEM_BRIEF §3.1 still open).

**Statistics**
- **[STAT] Confidence/entry-score run on n=3 journal trades and n=10 backtest trades** (advice.py:131, :120) and are printed as percentages/labels ("ВЫСОКАЯ", "СИЛЬНЫЙ ВХОД") with no uncertainty. Score steps (+30/+20/+15/−20) are uncalibrated guesses; `oracle.py` exists precisely to calibrate them and has produced **zero** action samples (`oracle.json`: 66 entries, all `no_action`).
- **[STAT] Costs ignored:** `sl_dist`/lot sizing/RR contain no spread, commission or slippage.

---

## chart.py (234 lines)

- **[CRIT] `render()` writes trading state as a side effect.** chart.py:142 `save_entry(...)` appends to `chart_entries.json` on *every* render for every buy/sell signal, and markers "persist until manually cleared" (docstring :6). advice.py:616 calls `chart_render(symbol)` with defaults → hundreds of zombie markers. Consequences: (a) unbounded file growth, (b) stale entries drawn at chart.py:113-130 with prices far outside the current range → matplotlib autoscale crushes the y-axis (no `set_ylim` clamp), (c) the chart shows "active entries" that were never traded.
- **[BUG] SL/TP formula drifts from the live signal.** chart.py:138-139 computes `sl = entry*sl_buf`, `tp = entry*tp_buf` (and `entry*(2−buf)` for sells), whereas `strategy_signal.py:52-57` computes `sl = zone*sl_buf` / `sl = zone/sl_buf` and **`tp = nearest_above*tp_buf`**. The chart's markers therefore disagree with the advice text for the same signal.
- **[BUG] "Future projections" draw nothing.** chart.py:153 `now_idx = len(x)-1`; :173 `proj_end = min(now_idx + hold_candles, len(x)-1)` → `proj_end == now_idx` always → :174 falls back to `x[now_idx:now_idx+2]` (a 1-element slice) → `fill_between` (:178, :192) with one point renders no polygon. The whole block (:150-207) is decorative dead code, and `axvline` at :206 is re-drawn once per loop iteration.
- **[BUG] `hold_candles = params["hold"] * 6`** (chart.py:172) assumes 6×4h bars per calendar day; DAX/XAU futures and GC=F sessions don't fill 24 h → wrong horizon. `hold` is documented as *days* in `strategy.py:23-28`.
- **[BUG] Marker placement by index, not by time:** chart.py:123 `x[-10]`, :127/:130 `x[-20]` — every persisted entry lands on the same two x-positions regardless of when it was taken; the freshly-added one uses `x[-1]` (:147). Inconsistent and misleading.
- **[BUG] Guard ordering wastes a heavy fetch:** chart.py:57 runs `analyze_symbol` (~7 HTTP calls) *before* the cheap `len(h4) < 40` check at :59; :58 then fetches 4h candles that `analyze_symbol` already assembled (:336, :381).
- **[BUG] Unguarded division** chart.py:185/:199 `abs(tp-zone_price)/zone_price` (no zero check) — a failure here is swallowed by advice.py:622.
- **[BUG] Index/tz assumptions:** `x = h4.index` is used directly with `mdates` (:209) — if a provider returns a tz-naive index, labels shift by the local offset; `providers.py:62` guarantees UTC only on the TwelveData/Finnhub paths.
- **[RISK] Non-atomic, unlocked JSON writes** at chart.py:42, :49, :51; `load_entries` (:21-28) returns `[]` on a corrupt file, so the next `save_entry` **overwrites the whole marker history with one row** — silent data loss. advice.py, webui.py and `chart.py main` can all write concurrently.
- **[RISK] Figure leak:** `plt.close(fig)` only on the success path (:218); any exception in :209-217 leaves the figure open (matters because webui/sentinel are long-lived). `matplotlib.use("Agg")` (:63) inside the function is a no-op if `pyplot` was already imported elsewhere.
- **[RISK] Filename collision:** chart.py:216 uses epoch *seconds* → two renders in the same second overwrite; no cleanup of `snapshots/`.
- **[RISK] `main()` (chart.py:222-230)** parses `sys.argv` by hand; `YAHOO_SYMBOLS[symbol]` (:57) raises `KeyError` for an unknown symbol (caught only by the blanket handler at :228).
- **[MAINT] No type hints** on `load_entries`/`save_entry`/`clear_entries`; `out_dir: Path = None`, `symbol: str = None` mistypes (:54, :45); `render` returns `""` for "failure" instead of `Optional[Path]`; `str(path)` (:219) emits platform-dependent separators (commit `79d688a` exists precisely to patch the resulting Windows backslash in the dashboard).
- **[MAINT] Docstring says "candles"; the plot is a close line + high/low band** (:74-75), and levels are `axhline` (:93) — drawn across the full 2-month history, implying levels existed where they didn't. `except Exception: return ""` (:66-67) hides matplotlib failures.

---

## oracle.py (255 lines)

- **[CRIT] Same-bar entry-and-stop.** oracle.py:133 fills at `hit["open"].iloc[0]` — the open of the bar whose low already pierced the trigger — then the simulation loop starts at **that same bar** (:140 `range(idx0, ...)`) and tests `low <= act["sl"]` (:142). One hourly bar spanning both trigger and SL is recorded as an instant loss; the trader could not have been in the trade. This biases every R figure downward and is inconsistent with `backtest.py:111` (which starts at `i+1`, the entry bar, and has the same flaw).
- **[CRIT] Expectancy computed only on resolved trades, with censoring dropped.** oracle.py:213-215 restrict to `action_outcome in ("win","loss")`; `flat` (time-stop), `zone_never_reached` and `bad_levels` are excluded from both winrate and expectancy, yet `agg[sym]["actions"]` (:220) counts them → the printed "Действия: N, winrate X %" has a **different denominator** than N. With `MIN_AGE_HOURS = 24` (:37) and `hold` up to 20 days (`strategy.py:23-28`), essentially every evaluated advice is unresolved → the sample is exactly the trades that finished fast. Classic survivorship bias. Empirically: `oracle.json` holds 66 entries, **all `no_action`** — the oracle has never validated a single action.
- **[BUG] Zone-hit test is biased toward "reached".** oracle.py:122 `low_min <= zone*zone_mult` with `zone_mult = params["zone"] > 1` (1.005-1.015) and :125 `high_max >= zone/zone_mult` — both widen the target. Result is visible in `oracle_report.md`: EURUSD/GBPUSD "зона-лонг 100.0 %, зона-шорт 100.0 %".
- **[BUG] Errors are cached permanently.** oracle.py:159-160 stores `str(exc)`; :184 skips any filename already in the DB → a transient HTTP failure freezes that advice as an error forever, and :198 excludes it from all aggregates **invisibly** (no error count in the report).
- **[BUG] Data-availability cliff.** oracle.py:108 fetches `"1h","2mo"`; any advice older than ~2 months yields `len(df) < 3` → "нет данных после совета" (:110-111), cached forever. As `advices/` grows unbounded, the DB fills with unrecoverable rows.
- **[BUG] `parse_advice` is coupled to advice.py's prose.** Regexes at :41-44 (`- Цена:`, `Сигнал:`, `ДЕЙСТВИЕ: лонг от … SL … TP …`). advice.py:371 formats SL/TP with `:.3f` → the oracle evaluates **3-decimal-truncated** FX levels (and levels already rounded at `strategy.py:403-415`). Any wording change silently produces `zones={}`/`action=None` → the file is scored as "no data", not as a parse error.
- **[BUG] `hold`/`zone_mult` fall back to defaults from a filename-derived symbol** (:102-105): a symbol that isn't in `SYMBOL_PARAMS` is silently evaluated with `hold=20, zone_mult=1.01`.
- **[BUG] Aggregation guards hide n=0.** oracle.py:218-219 `max(len([...]), 1)` → 0 % is printed where "no observations" is meant; `zone_adv` (:211) is computed and never used. **[DEAD]**
- **[BUG] oracle.py:238** prints `{r.get('action_r', 0):+.2f}R` for any row having `action_outcome`, including `zone_never_reached` → renders "+0.00R" as if it were a scratch trade.
- **[BUG] oracle.py:227** prints `winrate None%` when `act_closed` is empty but `actions` is not.
- **[RISK] Destructive non-atomic state write.** `load_db` (:164-170) returns `{}` on a corrupt `oracle.json`, then :194 overwrites the file → one torn write erases the entire advice-tracking history. `oracle.json` is additionally **tracked in git** (mutable DB committed).
- **[RISK] `--all` re-evaluates every file** (:184, :190-192) → one 1h-candle HTTP fetch per advice file, no caching, no rate limiting, growing linearly with `advices/`.
- **[MAINT] `parse_advice(...) -> dict` returns `None`** (:73-76); `import pandas as pd` (:25) unused; `mem_write` copy #2 (:47-70) with **hardcoded Windows paths** (:49, :52 — no env override, unlike advice.py:31) and a naive `datetime.now()` (:65) mixed with tz-aware `now` (:180); `FILE_RE` `[A-Z]+` (:40) silently skips any symbol with digits/lowercase (:187 `continue`, no log); report/JSON writes (:243-245) non-atomic; `print()` ×3.
- **[STAT] Independence fiction.** `oracle_report.md` counts 4-16 "samples" per symbol that are the *same market state* snapshotted minutes apart (2026-08-18 08:42/08:59/09:03/09:07) → zone-hit rates are autocorrelated, not observations. No minimum-n gate, no CI, no cost model.

---

## signals_watch.py (239 lines, BOM at line 1)

- **[CRIT] `load_cache()` crashes:** :33-34 no `exists()` check, no `try` → `FileNotFoundError`. It is imported by advice.py:22-23 and called at advice.py:308/:514, so **the whole advice pipeline is dead without an untracked, unwritten file**. Contrast `load_positions` (:39-46) which guards correctly.
- **[CRIT] The module has no data producer.** `positions.json` entries are matched on `p.get("name")` (:50) — a key that nothing in this repo writes (`journal.py:81-91`, `broker.py:281-291` write `symbol/side/entry/...`, never `name`). Therefore `direction_for` always returns `{"direction":"wait"}` (:51-52) → `consensus` always `"wait"` (:141) → advice.py's consensus veto (:283-286) and the ×1.5 `consensus_boost` (:482) never fire. Entire subsystem is orphaned.
- **[BUG] Stale data presented as current.** :36 returns only `snapshots[-1]`; :184 prints `fetched` with no age check; advice.py:482 then **multiplies position size by 1.5** based on it. A month-old snapshot is indistinguishable from a fresh one.
- **[BUG] `p["side"]` direct index** (:53) → `KeyError` on any malformed position; `load_positions` (:44-46) returns whatever JSON parses, so a `{}` payload yields a dict and `p.get` at :50 raises `AttributeError` on the string keys.
- **[BUG] `consensus` shape is inconsistent:** the no-votes branch (:141) omits `buys/sells/total` and types `strength` as `0.0` while the normal branch (:150) returns an `int`. Consumers index `cons["direction"]` (advice.py:283) — fragile.
- **[BUG] Symbol matching is exact-string** (:136-138): `"XAUUSD"` vs a position symbol `"XAU/USD"` silently yields no votes.
- **[BUG] Missing-data handling is asymmetric:** no drawdown data → **+20 risk** (:66-69), no winrate data → **0 penalty** (:83-84). Absence of evidence is punished in one dimension and rewarded in the other.
- **[BUG] Score saturation:** weights sum to ~205 and are clamped to 100 (:102); the `verdict` bands (:106-110) then depend on which of several penalties stacked, and `"grid" in notes` (:99) makes lot sizing hinge on a free-text substring.
- **[DEAD] `render(..., use_mem)`** (:182) never uses `use_mem`; `main` decides separately at :231.
- **[RISK] Non-atomic writes** (:223, :225) of `signals_report.md/json`; the JSON embeds the entire markdown (:228) → duplicate storage of the same bytes (both files were committed before `.gitignore` grew `signals_report.*`).
- **[MAINT] `mem_write` copy #3** (:159-179) with hardcoded `MEM_REPO` (:26) and naive `datetime.now()` (:174); English docstring while all output is Russian; `print()` ×3; no type hints on the dict shapes; module-level `HERE`-relative paths only (no env override for the cache file).

---

## econ_calendar.py (116 lines)

- **[CRIT] The veto fails open and then disables itself for an hour.** On any HTTP/JSON error, :63-64 leaves `events=[]` and :66-72 **writes that empty list with a fresh `fetched_at`** → `fetch_calendar` serves it from cache for `CACHE_TTL=3600` (:44). A network blip therefore silently switches off the news veto for 60 minutes, with no log and no distinction between "no high-impact events this week" and "feed unreachable". advice.py compounds this with `except Exception: pass` (:330-331) and `check_news_veto = None` (:25-28).
- **[BUG] `RELEVANT_COUNTRIES` is wrong/dead.** :26 maps `USD→"US"`, `GBP→"UK"`, `EUR→"EU"`, but the feed emits **currency codes** — verified in `calendar_cache.json`: `"country": "USD" | "GBP" | "EUR" | "AUD" | "NZD" | "CAD"`. So `RELEVANT_COUNTRIES.get(c,"") == country` (:87) is never true; matching survives solely on the substring branch `c in country` (:87). Consequences: the mapping table is misleading dead code, `"XAU"` (:22) never matches anything (gold-specific events are invisible), and substring matching invites false positives if the feed ever emits a longer country string containing a currency code.
- **[DEAD] `HIGH_IMPACT_KEYWORDS` (:28-36) is never referenced** — `check_news_veto` accepts every `impact=="high"` row (:56). The docstring's implied filtering (NFP/CPI/FOMC only) does not exist; "RBNZ Press Conference", "BOC Press Conference", "Overnight Rate" duplicates are all treated as veto-grade (visible in `calendar_cache.json`).
- **[BUG] `SYMBOL_CURRENCIES` (:18-24) omits `BTCUSD`** (and any USDJPY-style pair) → `.get(symbol, ["USD"])` (:79) silently degrades BTC to a USD proxy, so a CPI print vetoes BTC but a crypto-specific event never does.
- **[BUG] Window semantics.** Docstring (:1, :77-78) says "вето за 30 мин до", code vetoes from −15 min to +30 min (:103). `minutes_to = int(delta_minutes)` (:104) truncates toward zero → a 30-second-old event is reported as "событие через 0 мин" (:106).
- **[BUG] Wall-clock cache validity** (:44) uses `time.time()`; a clock rollback (DST/NTP step) pins the cache as fresh indefinitely. No `time.monotonic()`.
- **[BUG] tz-defensive branch is dead:** :99-100 assumes naive timestamps, but the feed always carries an offset (`"2026-09-01T10:00:00-04:00"` in the cache) — harmless, yet it hides that the code never validates the offset is UTC-consistent.
- **[RISK] Single attempt, no session, no retry, no rate limit** (:52, `timeout=10`); non-atomic cache write (:67); no lock, while advice.py, sentinel.py and webui.py can all refresh concurrently. The feed is "this week" only (:3) → across a week boundary a stale-but-unexpired cache returns last week's (already past) events, producing no veto and no warning.
- **[MAINT] Module docstring says "calendar.py"** (:1) — stale after rename; the file exports no `__main__` self-test, so the only way to notice a total parse failure is a live trade. No type hints on the returned dict shape (values are `None`-able, :116); no logging.

---

## fxssi.py (186 lines)

- **[BUG] The `ttl` argument is a lie.** `fetch_sentiment(ttl=...)` (:64) honours `ttl` for the memory cache (:73) but `_load_disk_cache()` (:47) always compares against the module constant `CACHE_TTL` → a caller asking for 60 s can be served a 14-minute-old disk snapshot.
- **[BUG] Cache timestamp captured before the network call.** `now = time.time()` (:70) is stored as `_memory_cache["ts"]` (:119) after up to ~70 s of HTTP + sleeps (:85-87, :125) → the TTL is consumed by the request itself.
- **[BUG] One bad broker value kills the whole snapshot.** :100-101 `float(v)` inside a comprehension raises `ValueError/TypeError` on `null`/non-numeric → caught by the outer `except` (:123) → the entire fetch is retried and finally returns `None`. Per-broker values should be skipped, not fatal. `avg` itself is never range-checked (:99, `buy` could be 130 or −5 while `per_broker` is validated to 0-100).
- **[BUG] `spread` is mislabeled and defaults to a misleading 0.0.** :105-106 computes max−min of broker buy-% (dispersion, not a spread) and returns `0.0` when only one broker reports → consumers (`strategy_registry.py:318`, `webui.py:422/466`) read "no disagreement".
- **[DEAD] Unused locals/keys:** `brokers_raw` (:90) and `weights` (:92) are assigned and never used; `pair_weights` (:112) is stored but ignored everywhere — so the headline "average" is an **unweighted mean across brokers**, while the weighting data sits unused. That is a real methodological defect for a contrarian signal (a 5-client broker counts as much as a 500k-client one).
- **[RISK] Silent total failure:** `last_exc` (:80, :124) is captured and discarded; the function returns `None`. No log line anywhere → callers degrade invisibly (`strategy_registry.py:241-247` returns `None`, `webui.py:426-427` only surfaces it in a `_error` key).
- **[RISK] Fragile scraping dependency:** :85 fetches the full HTML page on every cache miss purely to obtain a session cookie (comment: "API без неё 404"). Two blocking GETs (`timeout=20` + `timeout=15`) plus `time.sleep(1+attempt)` (:125) inside a synchronous analysis path — up to ~70 s added to an advice run, with no overall deadline.
- **[RISK] Global mutable cache without a lock** (:40, :69 `global _memory_cache`); `_save_disk_cache` (:56) non-atomic → concurrent advice/webui writes corrupt `fxssi_cache.json`, after which :49-50 silently returns `None` forever (the memory cache is repopulated only on success).
- **[STAT] No staleness check.** `formed`/`server_time` (:114-116) are stored but never compared to `now`; a weekend/holiday snapshot hours or days old is used as live contrarian evidence by `bias()` (:168) and `strategy_registry._check_fxssi` (:319).
- **[BUG] `bias()` returns `{}` on no data** (:154) while callers are inconsistent: `webui.py:420-423` uses `.get`, `_demo_fxssi.py:11` indexes `b['bias']` → `KeyError`. Thresholds 25/75 are function defaults (:145), duplicated as `cfg` defaults in `strategy_registry.py:328` → two places to change.
- **[MAINT] `FXSSI_SYMBOLS` (:29-36) maps `DAX→"GER40"`** — FXSSI renames tickers (DE40/GER40 both circulate); a rename yields `get() → None` (:135-137) with no warning, quietly disabling the whole strategy. `get(sym)` (:131) falls back to the raw symbol for unmapped input. `__main__` block (:172-185) duplicates `_demo_fxssi.py`. No type hints for the nested dict shapes; `print()` ×4.

---

## trendlines.py (184 lines)

- **[BUG] NaN ATR passes the guard.** :101-103 `if atr_val <= 0` — for `len(df) < 14`, `atr()` (`strategy.py:269`, `rolling(14).mean()`) yields `NaN`, and `NaN <= 0` is **False** → execution continues with `TOL_ATR*NaN`, `BODY_ATR*NaN`, so every comparison at :57, :78, :90 is False and `detect` silently returns "no lines / no break". `strategy.py:391` calls `detect(h4)` inside a `try` that never fires → trendline features are silently all-`None` for short histories. Needs `math.isnan`.
- **[BUG] `idx_pos` corrupts data instead of skipping.** :127-131 `except KeyError: return 0` maps any pivot timestamp missing from the index (possible after `dropna`/dedup or resample boundary shifts) to **bar 0** → the least-squares fit is poisoned and `check_breakout`'s "prior closes" window (:81/:93) becomes the whole series → false breakouts. Also `get_loc` returns a `slice`/`ndarray` for duplicate stamps → `TypeError`, not caught.
- **[BUG] Extrapolated lines are reported as current levels.** :72 and :114/:117 evaluate `line_value(..., last_x)` even when `last_x` is far beyond `line["last_x"]` (:59) — an arbitrarily long linear extrapolation of a 3-pivot fit is published as `tline_support/resistance` (`strategy.py:424-427`) and scores **+15/+8** in advice.py:186-191.
- **[BUG] Line selection ignores fit quality.** :63 sorts by `(last_x, pivots)` descending → the freshest line wins over the best-fitted/most-tested one; :64 truncates to 2. No check that price *respected* the line between pivots (only `check_breakout` :81-82/:93-94 looks backwards, and its threshold is a trivial `len(prior) >= 3`).
- **[BUG] `fit_line` fabricates a line from one point.** :29-30 `if n < 2: return 0.0, ys[0]` → a single pivot becomes a horizontal "trend line" with slope 0 that passes the tolerance test at :57. `MIN_PIVOTS=3` upstream mostly prevents this, but `check_history`→`detect`→`collect_lines` is the only guard, not an assertion.
- **[DEAD] `MAX_AGE = 60`** (:22) can never bind: `detect` passes at most `max_points=40` pivots (:104), so `pivots[-60:]` (:45) is the whole list. Magic constants :17-22 (`TOL_ATR`, `BODY_ATR`, `DEPTH_ATR`, `EXTREME_FRAC`, `0.03` slope coefficient at :53/:55) are hardcoded, not config, and are unit-mixed (slope per *bar index* vs ATR in *price*).
- **[BUG] `check_breakout` mixes implicit and explicit state.** :74-76/:85-88 read `df["open"].iloc[-1]`, `df["high"].iloc[-1]` while `last_x`/`last_close` are passed in separately (:67) — any caller with a stale `last_x` silently evaluates bar −1 against a different bar's close.
- **[BUG] `detect` returns the first break found with supports scanned before resistances** (:118-123) → a simultaneous double-break reports only the sell side.
- **[STAT] `check_history` proves nothing.** :134-169: the metric is "close moved ≥0.5 ATR in the breakout direction within 5 bars" — no opposite-direction accounting, no stop, no costs, no base-rate control. `trendline_check.json` reports XAUUSD 12/20 = 60 %, GBPJPY 13/30 = 43.3 % — with n=20 the 95 % CI is roughly ±22 pp, i.e. indistinguishable from the unconditional probability that *any* 5-bar window moves 0.5 ATR. :167 divides with a `if total else 0.0` guard that prints 0.0 % for "no breakouts", identical to "never works".
- **[RISK] O(n²) cost:** :143-148 re-runs `detect(window)` per bar, and `detect` recomputes `atr` + `find_swings` over the growing window → ~900 bars × ~900-bar scans ×2; no memoization, no progress/log.
- **[MAINT] `__main__` (:172-184) hardcodes a 4-symbol list** duplicating `strategy.YAHOO_SYMBOLS` (DAX/BTCUSD missing) and writes `trendline_check.json` into the repo root — a **tracked** generated artifact. `check_history` has no `-> dict` docstring for the `hold/target_atr` units; `print()` + JSON dump on every invocation.

---

## m5_sniper.py (112 lines)

- **[CRIT] Sell-side RR is inverted.** Buy branch :71 `rr = (tp-entry)/(entry-sl)` = reward/risk (correct). Sell branch :93 `rr = (sl-entry)/(entry-tp)` = **risk/reward**. With `min_rr=1.5, max_rr=6.0` (:23, :94) this *accepts* shorts whose reward is 3-6× smaller than the risk and *rejects* the good ones. Every short "sniper" alert and its printed RR are wrong. `strategy.m5_break_of_structure` (:136) uses the correct orientation, so the two implementations disagree on the same setup.
- **[CRIT] Repainting: the "closed candle

---

# Продолжение review (2-й проход: остальные модули)

# Critical review — `/root/work/liquidity-desk` (was `/tmp/opencode/ld`)

Note on state: the tree is being edited live. `bot.py` + `execution/` are **deleted in the worktree** (uncommitted, `git status: D bot.py`) — my bot.py citations refer to `HEAD:bot.py` (commit 933b785). BOM was just stripped from 7 files; mojibake partially remains (see cross-cutting).

---

## advice.py (706 LOC)

**Bugs / logic**
- **Crash on a fresh clone**: `:308` and `:514` call `signals_load_cache()` → `signals_watch.py:33-34` reads `signals_cache.json` with **no existence guard and no try**. The file is `.gitignore`d and has **no writer anywhere in the repo** (grep: only readers `advice.py:542`, `signals_watch.py:33`). `advice.py` therefore dies with `FileNotFoundError` inside `build_advice`, before any output. Same for `dump_state` `:542` (guarded only by the blanket `except` → returns False, misreporting "mem unavailable").
- **Inverted volatility veto** `:204-222` + `:265-268`: `factor = base / atr_now`. A volatility *spike* makes `factor < 1`, so `factor >= atr_pause_limit (2.5)` can **never** fire on a spike — it fires when ATR *collapses* to 40% of baseline, while the message says "рынок в разгоне". The safety rule is backwards.
- **Side effect in a getter, called twice**: `atr_risk_factor` mutates and rewrites `atr_baseline.json` (`:219`) and is invoked at `:264` (inside `risk_guard`) **and** `:474` → the EWMA baseline advances 2× per report, and two processes (sentinel every 5 min + manual advice) race on the same file.
- **Schema drift silently zeroes out backtest weight** `:120`, `:164`: gate is `bt.get("trades_closed", 0) >= 10`, but the shipped `backtest_stats.json` has `trades_closed` only for XAUUSD/GBPJPY; GBPUSD (113 trades), EURUSD (48), DAX (17) carry `trades_total` only → those symbols always take the `else` branch (`-10`, "бэктеста мало/нет"). No key validation, no error.
- **Winrate-first scoring punishes positive expectancy** `:122-127`: XAUUSD in `backtest_stats.json` is `winrate 28.6%, expectancy +0.74R` → falls into `elif wr < 40: score -= 15`. A +0.74R system is penalized because RR is ignored.
- **Veto does not reset the score** `:306` computes `escore`; `:390-394` applies the veto and forces `signal = "neutral"` but leaves `escore`/`elabel` untouched → `:403` prints "**ВХОД-СКОР: 78/100 — СИЛЬНЫЙ ВХОД**" *next to* "ВЕТО: …". Directly misleading for a manual trader. `signal_orig = signal` (`:393`) is assigned and never used.
- **Unformatted `None`** `:150`: if `zones` is empty, `zone_dist_pct is None` → the `else` branch renders `"цена далеко от зоны (None%)"`.
- **Division/KeyError exposure**: `:303`, `:437`, `:462` divide by `a["last_price"]` unguarded; `:103`, `:582`, `:587-589` index `e["status"]` / `e["symbol"]` directly (a journal entry written by any other tool without `status` → `KeyError`); `:124`/`:167` format `bt["expectancy_r"]` assuming numeric.
- **Precision loss chain**: `strategy.py:403-415` rounds every price to 3 dp and `atr_h1` to 3 dp (`:420`). For EURUSD/GBPUSD (1.35291 → `1.353`) and ATR (0.00123 → `0.001`) that is a 2-digit truncation. `:371`/`:376` then print SL as `:.3f`, and `oracle.py:44` re-parses those rounded strings → the oracle evaluates against prices that never existed.
- **Dead condition** `:408`: `if not is_crypto or True:` — always true; the M5-sniper block runs for crypto too, making the `is_crypto` branch meaningless.
- **Filtered list computed, unfiltered dict rendered** `:605-611`: `linked` keeps `|corr| >= 0.6`, but the inserted text iterates `corr.items()` unconditionally → the report lists weak correlations too.
- **`market_now.md` bypasses every safety layer** `:666-702`: the verdict there is built from raw `a["signal"]` only — no entry score, no `risk_guard` veto, no news veto, no KZ, no BOS. This is the file `telegram_bot.py:60-65` serves for `/market`, i.e. the highest-traffic output is the *unfiltered* one, and it contradicts `advices/*.md`.
- **Timezone/ISO string comparison** `:257-258`: `e.get("closed","") >= week_ago.isoformat()` compares ISO *strings* lexicographically. Works only while both sides are `+00:00` with identical microsecond precision; any `+03:00` or second-precision timestamp silently mis-sorts. `risk_guard.py:75` does the same thing with `>` instead of `>=` (divergent boundary).
- **Asian range fetched then discarded** `:338-340`: `asian_range()` performs an HTTP fetch *before* `if is_crypto: ar = {"bias": "neutral"}` throws it away.
- **Duplicate consensus computation**: `:308` and `:514` compute the identical `signals_consensus(...)` (2 disk reads + 2 loads each); the second result is never used → dead.
- **`mem_available()` mutates `sys.path`** (`:46`) on every call, inserting duplicates; called from `mem_search`/`mem_write` → path pollution per report.

**Duplication / dead code**
- `risk_guard()` `:249-287` duplicates `risk_guard.py:check_risk_guard` (same file name, same JSON, different rules, different operators, different ATR-baseline definition: EWMA-of-ATR here vs `std(pct_change)*price` there).
- News helpers imported from the **deprecated** `trade_signal.py` (`:20`) — `SYSTEM_BRIEF.md:62-63` calls that file a legacy duplicate to be deleted.
- `mem_available/mem_search/mem_write` `:42-82` are one of five copies (`oracle.py:47`, `signals_watch.py:159`, `llm_review.py:67`, `journal.py:36-76`).
- `load_journal_stats()` `:95-114` is dead — `main()` recomputes the same stats inline at `:580-592` and never calls it.
- `_dbg`-style leftovers: `write_market_now` defined after `main` (`:666`).

**Robustness**
- 13 `except` blocks, ~11 of them swallow everything: `:27-28` (news-veto import → veto silently off), `:330-331`, `:420-421` (M5 sniper), `:622-623` (chart), `:49-50`, `:59-60`, `:81-82`, `:562-563`. No logging in any of them.
- ~12+ unbatched HTTP round-trips per symbol per run (`analyze_all` ≈7, `asian_range` 1, `m5_break_of_structure` 1, `m5_sniper.check` 1-2, `chart.render` = another full `analyze_symbol` + 4h fetch) with **zero candle caching** (`providers.py` has no cache). Against the documented TwelveData free budget (8/min, 800/day — `webui.py:400-402`) this exhausts the quota in one advice run over 6 symbols.
- Non-atomic writes: `:219` (`atr_baseline.json`), `:624`, `:654`, `:701`. `advices/` and `snapshots/` grow unbounded (no rotation) and `oracle.py:181` globs all of them every run.
- Hardcoded Windows paths `:31-32` (`MEM_REPO` has no env override, unlike `PALACE`); `POINT_VALUE_PER_LOT` hardcoded as the literal `10.0` at `:493`.

**Maintainability**
- 706 LOC, `build_advice` is 237 LOC (`:290-526`) doing scoring, veto, 4 sub-analysis calls, formatting and persistence.
- BOM at `:1` (fixed in the worktree, still in HEAD) — violates `SYSTEM_BRIEF.md:86` "UTF-8 без BOM".
- Optional args typed as concrete: `cfg: dict = None` (`:250`), `journal: list = None`, `corr_pairs: dict = None` (`:291`) — should be `Optional[...]`.
- Giant untyped dicts passed around (`a`, `bt_map`, `jr_map`, `cons`, `cfg`); no dataclass/TypedDict; 13 of 16 functions lack docstrings; `print()` ×8, no `logging`.
- Stringly-typed contract: `:178-183` scores on the substring `"про-риск"` inside a *formatted human string* from `trade_signal.news_sentiment` — rewording that string silently disables a ±10 score term.

**Statistics / methodology**
- Confidence/score thresholds fire on **n≥10 backtest trades and n≥3 journal trades** (`:120`, `:131`, `:164`, `:171`). Three trades is not an expectancy estimate (95% CI on a 3-trade winrate spans ~0-90%).
- Every weight (30/20/20/10/15/±20/±10) is hand-set and uncalibrated; `oracle.py` exists precisely to calibrate them and has produced **0 actions** (`oracle.json`: 66 entries, all `no_action`), so the calibration loop never closed.
- `lot_size()` `:197-201` assumes a single global `point_value_per_lot=10.0` for gold, FX, DAX and BTC → position sizing is wrong for at least 4 of 6 instruments; no spread, commission, swap, margin, or contract-spec lookup (`:494` admits "проверь спецификацию у брокера").
- Expectancy in `:113` and `:589` is computed over closed trades only; open positions are excluded from `total_r`, and there is no cost model.
- `session_label()` `:225-233` labels 13-21 UTC as "Нью-Йорк" while `strategy.KILL_ZONES_UTC` says NY overlap is 12-15/15-17 — two inconsistent session tables.

---

## chart.py (234 LOC)

**Bugs / logic**
- **`render()` is not a renderer — it mutates state**: `:142` calls `save_entry()` on *every* render with a buy/sell signal, appending to `chart_entries.json` forever. `advice.py:616` triggers this per symbol per run → unbounded growth, and stale entries are re-drawn as "активные входы" (`:113-130`). No dedup, no expiry, no cap.
- **Stale entries destroy the axes**: `:123`/`:126-130` draw `scatter`/`axhline` at persisted prices with no y-limit clamping → one old BTC/XAU entry price off-scale crushes the visible range of the whole chart.
- **Fake "future projections"** `:153-206`: `now_idx = len(x)-1` and `proj_end = min(now_idx + hold_candles, len(x)-1)` ⇒ `proj_end == now_idx` **always**, so `:174` falls to `x[now_idx:now_idx+2]` (a 1-element slice) → `fill_between` draws nothing and `annotate` places text off the right edge. The entire block (54 LOC) is a no-op.
- **SL/TP math drifts from the live signal**: `:138-139` and `:164-169` use `price * buf` / `price * (2 - buf)`, while `strategy_signal.py:53-57` uses `zone * sl_buf` and `zone / sl_buf`, and `strategy_signal.py:54` computes TP as `nearest_above * tp_buf` (not `entry * tp_buf`). Three different SL/TP formulas → the chart markers disagree with the advice text.
- **Hardcoded positional magic**: `x[-10]` (`:123`), `x[-20]` (`:127`, `:130`) — arbitrary offsets, `IndexError` if the frame is short (currently masked by `:59`), and every entry marker lands on the same x.
- **Unit confusion** `:172`: `hold_candles = params.get("hold", 10) * 6` assumes 6×4h per day = 24h/day; wrong for DAX/GBX futures sessions, and `hold` is a *days* parameter reused as a bar multiplier.
- **Unguarded divisions** `:185`, `:199`: `/ zone_price` (zero → `ZeroDivisionError` → the whole render dies inside `advice.py:622`'s blanket `except`).
- Heavy work before the cheap bail-out: `:57` runs the full `analyze_symbol` (≈7 HTTP calls) and `:58` fetches 4h candles, and only `:59` checks `len(h4) < 40`.
- `:106` iterates `mtf` levels and draws `axhline` but never labels them → indistinguishable clutter; `ax.legend` (`:214`) only knows the close line and the current-signal marker.

**Duplication / dead**
- Duplicates level collection already done by `advice.build_advice` (`:79-99` re-implements `advice.py:299-304`'s zone list) and re-fetches data `strategy.analyze_symbol` cached internally.
- `clear_entries()` `:45-51` has **no callers** anywhere (grep) → the documented "until manually cleared" workflow is unreachable.
- Docstring `:1-4` promises "candle snapshot"; implementation plots a close line + high/low band (`:74-75`) — no candles.

**Robustness**
- `:42`, `:49`, `:51` non-atomic writes to `chart_entries.json`; `load_entries` `:27-28` returns `[]` on a corrupt file → the next `save_entry` **overwrites and destroys all markers silently**. Concurrent `advice.py` + `webui.py` → guaranteed race.
- `:66-67` `except Exception: return ""` — matplotlib/import failures are indistinguishable from "not enough data" (`:60`) in the caller's log.
- `:216` filename uses second-resolution epoch → two renders in the same second collide/overwrite; no cleanup of `snapshots/` (grows every 5 min).
- `:63` `matplotlib.use("Agg")` inside the function — ineffective/`UserWarning` if `pyplot` was already imported by another module in the same process (webui).
- `:218` `plt.close(fig)` only on the success path → figures leak on any savefig error (long-lived process).

**Maintainability**
- No type hints on `load_entries`, `save_entry`, `clear_entries`, `render`'s `out_dir: Path = None`, `symbol: str = None`; `render` returns `""` instead of `Optional[Path]`.
- `render` and `main` have no docstrings; box-drawing comment banners (`:150`, `:207`) ×126 non-ASCII chars; `print()` ×2; hardcoded Cyrillic UI strings baked into a library function (`:80-88`, `:210-212`).

---

## oracle.py (255 LOC)

**Bugs / logic**
- **Same-bar entry+exit** `:138-153`: `idx0 = get_loc(hit.index[0])` and the loop starts **at** the bar whose low already pierced the entry trigger, so a single bar spanning trigger→SL is scored as an instant loss — a trade that could not exist. Conversely the fill is `hit["open"].iloc[0]` (`:133`), i.e. the *open* of the bar that broke the level, not the trigger price → entry is systematically better than reality.
- **Expectancy on resolved trades only** `:213-215`: `act_closed` filters `win|loss`, dropping every `flat` (time-stop) and `zone_never_reached`. With `hold` up to 20 days and `MIN_AGE_HOURS=24` (`:37`), the unresolved tail is exactly what gets discarded → **survivorship bias by construction**.
- **Denominator mismatch** `:212` vs `:221`: `actions` counts *all* outcomes including `zone_never_reached`/`bad_levels`, `action_winrate` divides by `act_closed` → the printed "Действия: N, winrate X%" mixes two populations.
- **`max(...,1)` fakes a zero denominator** `:218-219`: no zone-key entries → prints `0.0%` ("zone never reached") instead of "no data". Also `zone_adv` (`:211`) is computed and never used.
- **Zone-hit test is biased upward** `:122`, `:125`, `:128`: `zone_mult = params["zone"]` is 1.005-1.015, so "reached" is satisfied 0.5-1.5% *early* on both sides. Explains `oracle_report.md`: EURUSD/GBPUSD show **100% long and 100% short zone-hit simultaneously**.
- **Silent permanent loss**: `:108` fetches only 2 months of 1h data; any advice older than that yields `df[df.index >= adv.ts]` empty → `"нет данных после совета"` (`:111`), cached at `:192` and **never retried** (`:184` skips names already in `db`), and excluded from all aggregates (`:198`).
- **Destructive non-atomic DB write** `:194`: `load_db` `:167-169` swallows a corrupt/truncated `oracle.json` and returns `{}` → the next run overwrites the file with a nearly-empty DB. 66 entries of history are one interrupted write away from gone.
- `parse_advice` `:73-76` is annotated `-> dict` but returns `None`; `:87-94` re-runs `PRICE_RE.search`/`SIGNAL_RE.search` twice each; unmatched files are skipped at `:187-188` with no log.
- `:40` `FILE_RE` `[A-Z]+` silently drops any symbol with digits/lowercase.
- `:104-105` falls back to `HOLD_DEFAULT=20` / `zone_mult=1.01` when the *filename-derived* symbol isn't in `SYMBOL_PARAMS` → a typo changes the evaluation semantics invisibly.
- `:238` prints `+0.00R` for `zone_never_reached` rows (guarded only by key presence) → reads as a scratch trade.
- `:227` prints `winrate None%` when `act_closed` is empty but `actions` is not.

**Duplication / dead**
- `:25` `import pandas as pd` — never used (`pd.` count = 0).
- `mem_write` `:47-70` is a fourth copy, and the *only* variant that ignores `MEMPALACE_PALACE` (`:49` hardcoded `C:\Users\h04x\...`), unlike `advice.py:31`/`signals_watch.py:25`/`journal.py:20`.
- Re-implements trade simulation that already exists in `backtest.py:111-124` and `grid_backtest.py:97-112` — three separate, subtly different SL/TP intrabar loops with different tie-break rules.
- Parses **rendered markdown** (`:41-44`) as its data interface — coupling to `advice.py`'s exact wording; the structured snapshot already exists at `advice.py:654` (`snapshots/market_*.json`) and is ignored.

**Robustness**
- `--all` re-evaluates every file with one 1h-candle HTTP fetch each (no cache, no rate limit, no session reuse).
- `:194`, `:243`, `:244` non-atomic writes.
- `:159-161` `except Exception as exc: result["error"] = str(exc)` — errors are persisted and never surfaced in the exit code (`main` always returns 0, `:251`).

**Maintainability**
- `:65` `datetime.now().isoformat()` — **naive local time** in mem metadata while `:92`/`:106`/`:180` are UTC-aware.
- No docstrings on `parse_advice`, `evaluate`, `load_db`, `main`; `print()` ×3; module docstring promises `--no-mem`/`--all` semantics that the code implements only partially.
- `oracle.json` (mutable DB) is **tracked in git** (`git ls-files`) while `README.md:106-107` claims it is gitignored.

**Statistics / methodology**
- `oracle_report.md` is the smoking gun: 66 "observations" collected between `2026-08-17 18:13` and `2026-08-18 09:07` — i.e. dozens of near-identical snapshots of the same market state minutes apart, then averaged as if independent. Autocorrelation ≈ 1 → effective n ≈ 2-3.
- Zero actions ever evaluated (`oracle.json`: 66/66 `no_action`) → no winrate, no expectancy, no calibration input, despite the module's stated purpose (`:8-9`).
- No minimum-n gate, no confidence interval, no base-rate control (a "zone reached" percentage is meaningless without the unconditional probability of a 0.5-1.5% move in `hold` days).
- No spread/commission/slippage: entry = bar open, exits = exact SL/TP prices (`:143-153`); `action_rr` `:158` is gross.

---

## signals_watch.py (239 LOC)

**Bugs / logic**
- `load_cache()` `:32-36` — **no `exists()`, no try**: `FileNotFoundError` on any checkout (file is gitignored, and nothing in the repo writes it). Also returns only `snapshots[-1]`, so `render`'s `snapshot["signals"]` (`:183`) raises `KeyError` if the last snapshot lacks that key.
- `direction_for()` `:50-53` matches positions on `p.get("name")`, but nothing writes `name` into `positions.json` (schema in `journal.py`/`broker.py` is `symbol/side/entry/...`) → `mine` is always empty → direction always `"wait"` → `consensus()` always returns `wait` (`:141`). Therefore `advice.py:283-286` (consensus veto) and `:482` (`consensus_boost ×1.5` on real position size) are **dead in practice**.
- `:53` `p["side"]` direct index → `KeyError` on a malformed position; `:136` `p["symbol"]` likewise.
- `:137` exact-match `{x.upper()}` on symbols → `"XAU/USD"` vs `"XAUUSD"` silently yields zero votes.
- `consensus()` shape inconsistency: the no-votes branch (`:141`) omits `buys/sells/total` that the other branch returns (`:152-155`).
- `risk_score()` treats **missing data as risk** (`:67-69`: `dd is None` → +20) but as **neutral** for winrate (`:83-84`: `wr is None` → +0). Arbitrary weights sum to ~205, clamped to 100 (`:102`) → the clamp hides which factors actually dominated.
- `:146` `net > 0.25` threshold on typically 1-3 votes: with 2 votes net ∈ {-1, 0, 1}, so the ±0.25 band is unreachable — the "wait" state can only occur at exact parity.

**Duplication / dead**
- `mem_write` `:159-179` — fifth copy; `:165` imports `add_drawer` and never uses it (also `advice.py:68`, `journal.py:52`).
- `render(..., use_mem)` `:182` — the `use_mem` parameter is never read inside the function.
- `:187` trailing-comma artifact `lines.append(..., )`.
- Writes `signals_report.md` **and** `signals_report.json` containing the same markdown embedded as a string (`:225-229`) — duplicate storage of one artifact.
- Whole module is orphaned: no producer for either input file; `README.md` still advertises it as working, `CHECKLIST.md:38` says "работает".

**Robustness**
- `:34`, `:223`, `:225` non-atomic writes; `load_positions` `:45-46` swallows corruption → `[]` → "no positions" is indistinguishable from "broken file".
- **No staleness check**: `:184` prints `snapshot.get("fetched")` but never compares it to now; a months-old snapshot drives the consensus that `advice.py` uses to *increase* leverage.

**Maintainability**
- BOM at `:1` (in HEAD); no docstrings on 10/10 functions; `print()` ×3; returns `tuple`/`dict` with no shape type (`risk_score -> tuple`, `consensus -> dict`); hardcoded Windows mempalace paths `:25-26`; arbitrary thresholds (10/20/35%, 70/50%, 25/50, 0.25) as module-level literals with no config.

**Statistics / methodology**
- Builds a lot-scaling recommendation ("РАЗГОН ОК / x0.3-0.5", `:105-110`) from an unweighted majority of 1-3 copied traders plus a **substring match on a free-text notes field** (`:99`: `"grid" in notes`) — no sample-size requirement anywhere, no per-signal trade counts (`s.get("trades")` is only printed, `:122`), no cost model.

---

## econ_calendar.py (116 LOC)

**Bugs / logic**
- `RELEVANT_COUNTRIES` `:26` is **wrong for the actual feed**: the cached payload (`calendar_cache.json`) uses currency codes (`"USD"`, `"GBP"`, `"AUD"`, `"NZD"`, `"CAD"`), not `"US"`/`"UK"`/`"EU"`. So the `RELEVANT_COUNTRIES.get(c,"") == country` branch of `:87` never fires and matching survives only via the accidental `c in country` substring test. Consequences: (a) the dict is dead/misleading, (b) substring matching will false-positive on any country string that contains the code, (c) `"XAU"` (`:22`) has no mapping at all → gold-specific events are invisible.
- `HIGH_IMPACT_KEYWORDS` `:28-36` — **never used**. `:56` keeps every `impact == "high"`, so the documented keyword filtering does not exist. 9 dead constants.
- **Fail-open safety hole** `:49-73`: on any HTTP/parse error `events` stays `[]` and is then written to the cache with a fresh `fetched_at` (`:67`) → the veto is silently disabled for the full `CACHE_TTL` (1 h). Indistinguishable from "no high-impact events this week" (`fetch_calendar` returns `[]` both ways).
- `:44` `time.time() - fetched_at < CACHE_TTL` — wall clock, not monotonic; a clock rollback pins the cache "fresh" indefinitely.
- `:104` `int(delta_minutes)` truncates toward zero: `-0.5 → 0` → the message says "событие через 0 мин" for an event already in progress.
- `:99-100` the naive-timestamp branch is dead for this feed (dates carry `-04:00`), giving false comfort about tz handling.
- `:79` unknown symbols silently default to `["USD"]` (`SYMBOL_CURRENCIES` has no `BTCUSD`, no `USDJPY` despite `llm_review.py:93` listing USDJPY).

**Robustness**
- Single `requests.get` (`:52`), no session, no retry/backoff, no rate limit; `timeout=10` is present (good) but the failure path is the fail-open above.
- Non-atomic cache write `:67`; concurrent readers/writers from `advice.py` (per-symbol loop) + `sentinel.py` → torn JSON → `:46-47` swallow → refetch storm.
- `:63-64` and `:71-72` bare `except Exception: pass` — the *reason* the veto went away is never logged.

**Maintainability**
- Docstring `:1` says "calendar.py" — stale filename after rename.
- No `logging`; no docstrings for the module's config constants; magic numbers `-15`/`30` inline at `:103`; `window_minutes` never passed by the only caller (`advice.py:327`).
- The only consumer wraps the import in `except Exception: check_news_veto = None` (`advice.py:25-28`) → a missing `requests` or a syntax error removes the news veto with zero diagnostics.

---

## fxssi.py (185 LOC)

**Bugs / logic**
- `fetch_sentiment(ttl=...)` honours `ttl` for the **memory** cache (`:73`) but `_load_disk_cache()` `:47` hardcodes the global `CACHE_TTL` → the parameter is a lie; a caller asking for 60 s still gets a 15-minute-old disk snapshot.
- `:119` `_memory_cache["ts"] = now` where `now` was captured at `:70` **before** two HTTP calls (~seconds-to-minutes of latency) → TTL is consumed by the request itself.
- `:100-101` `float(v)` inside the per-broker comprehension raises on any `null`/non-numeric broker value and the **whole snapshot** is lost (`:123`), then retried, then `None`. Per-broker errors should be skipped, not fatal.
- `:99` `buy = float(avg)` is not range-checked, while per-broker values are (`0.0 <= v <= 100.0`) → a bogus `average` propagates into `bias()` as a real signal.
- `:105-106` `spread` is *broker dispersion* (max−min of buy %), not a spread; and single-broker pairs report `0.0` = "no disagreement" instead of "unknown" → `strategy_registry.py:318` exposes it as `broker_spread`.
- `:131` `FXSSI_SYMBOLS.get(sym, sym)` — an unmapped symbol is looked up verbatim; FXSSI renames tickers (GER40/DE40), and `get()` returning `None` is indistinguishable from "no data" vs "wrong ticker".
- `:156-161` contrarian thresholds 25/75 are function defaults, not config; nothing checks `formed`/`server_time` freshness → a days-old holiday snapshot is treated as live.
- `:172-185` `__main__` block is a demo script duplicating `_demo_fxssi.py`, and it calls `get()` then `bias()` (which calls `get()` again) per symbol.

**Duplication / dead**
- `:90` `brokers_raw` and `:92` `weights` are assigned and never used; `:112` `pair_weights` is stored but ignored — the weighted average that would make the ratio representative is fetched and thrown away (`bias()` uses the unweighted `average`). Methodological waste, not just dead code.
- `bias()` duplicates the same contrarian decision inline in `strategy_registry._check_fxssi` `:254-261` (including the identical Russian reason strings) — two implementations that can drift.

**Robustness**
- `:85` fetches the full HTML page on every cache miss solely to obtain a session cookie ("API без неё 404") — undocumented scraping dependency, large payload, brittle.
- `:81-125` up to 2 attempts × (20 s + 15 s timeouts) + `time.sleep(1+attempt)` → **~72 s of blocking** inside a synchronous report path, with no overall deadline.
- `:123-125` `last_exc` is captured and never logged or re-raised → the function returns `None` and the caller cannot tell 404 from 429 from a TLS error.
- `:56-61` non-atomic cache write; `:49-50` swallow.
- `_memory_cache` `:40` is a module-global mutated without a lock — `webui.py` FastAPI threadpool (`:413-420`, `:450-451`) hits it concurrently → torn reads/duplicate fetches under load.

**Maintainability**
- Mixed-language identifiers with `dict | None` unions (fine) but no `-> ` on `__main__`; `print()` ×4; hardcoded `CACHE_TTL`, `PAGE_URL`, thresholds, UA string as module literals; docstring claims "без ключа" while the code depends on a cookie-bearing session.

---

## trendlines.py (184 LOC)

**Bugs / logic**
- `:101-103` `atr_val = float(atr(df).iloc[-1])`; if the frame is shorter than `period=14` this is **NaN**, and `NaN <= 0` is `False` → the guard passes and every ATR-normalized comparison (`:53-57`, `:78-93`) silently returns nothing. Needs `math.isnan`.
- `idx_pos()` `:127-131` returns **0** on `KeyError` → a pivot timestamp missing from the index (post-resample/dedup) is mapped to the first bar, corrupting the line fit and making `check_breakout`'s "prior closes" window span the entire history → false breakouts. Also `get_loc` on a duplicated index returns a slice/array → `TypeError`, not caught by `except KeyError`.
- `check_breakout()` `:72` extrapolates the line to `last_x` even when `last_x` is far beyond `line["last_x"]` (the last pivot) — unbounded linear extrapolation presented as a live level.
- `collect_lines()` `:49-60` enumerates contiguous pivot windows and accepts a line if all *its own* pivots are within tolerance, but **never checks that price respected the line between them** → a line breached and re-crossed 20 bars ago is returned as valid support/resistance. Sorting `:63` prefers recency then pivot count, not fit quality (no residual/R² criterion at all).
- `:45` `pivots[-MAX_AGE:]` with `MAX_AGE=60` is dead: `detect()` passes at most `max_points=40` pivots (`:104`), so the slice never trims anything.
- `check_history()` `:143-168` — the *detection* is causal (`window = df.iloc[:i+1]`, good), but the *evaluation* uses closes only (`:156-161`), no stop, no target other than 0.5 ATR, and no opposite-move accounting → it measures "did price drift", not "is the breakout tradable".
- `:139` `atr_s = atr(df)` is computed on the full frame then indexed at `i` — safe for a rolling window, but only by accident; `detect(window)` recomputes ATR internally → double work.
- `:167` `hits / total * 100 if total else 0.0` — a zero-sample run reports `0.0%`, again indistinguishable from "no data".

**Duplication / dead**
- `:176-177` hardcoded 4-symbol list duplicating `strategy.YAHOO_SYMBOLS` (minus DAX/BTCUSD) → `trendline_check.json` only ever covers 4 of 6 instruments.
- `__main__` writes `trendline_check.json` into the repo root — a **tracked** generated artifact (`git ls-files`).
- Reimplements pivot/ATR/line logic that also exists ad hoc in `strategy.m5_break_of_structure` and `m5_sniper` (three different swing/BOS definitions in one repo).

**Robustness**
- `check_history` is O(n²): `detect()` re-runs `find_swings` + `atr` over a growing window for every bar (`:144-148`) — ~900 bars × 900-row scans × 2 directions, no memoization; and each call chain hits `fetch_candles` once (`:138`) with no cache.
- `:180-181` `except Exception as exc: out[name] = {"error": str(exc)}` — errors are persisted into the committed JSON and never surfaced to the exit code.
- All tunables (`MIN_PIVOTS`, `TOL_ATR`, `BODY_ATR`, `DEPTH_ATR`, `EXTREME_FRAC`, `MAX_AGE`, the `0.03 * atr_val` slope filter at `:53-55`) are module literals, not config.

**Maintainability**
- No docstrings on `fit_line`, `line_value`, `collect_lines`, `check_breakout`, `idx_pos`; `print()` ×1; `points: list`/`pivots: list` untyped (should be `list[tuple[int, float]]`); `check_breakout` takes `last_x`/`last_close` as separate args *and* `df` — three sources of the same fact, easy to desynchronize.

**Statistics / methodology**
- `trendline_check.json`: XAUUSD 12/20 = 60%, EURUSD 13/36 = 36%, GBPJPY 13/30 = 43%. With n=20 the 95% CI on 60% is roughly [36%, 81%]; nothing in the code computes a CI, a binomial test vs 0.5, or — critically — the **unconditional base rate** of a ≥0.5 ATR favourable move within 5 bars (which for FX is close to 50%). The "verifiable, no lookahead" claim in `:1-6` is only half-true: causality holds, statistical validity does not.
- No transaction costs, no slippage, no RR — a "hit" is 0.5 ATR of drift, which is not a trade.

---

## m5_sniper.py (111 LOC)

**Bugs / logic**
- **Sell-side R/R is inverted** `:93`: `rr = (sl - entry) / (entry - tp[1])` = risk/reward, while the buy branch `:71` correctly computes reward/risk. Effect: a good 1:3 short reports `rr = 0.33` → rejected by `min_rr = 1.5`; a bad 3:1 short reports `rr = 3.0` → accepted. **Every short the sniper emits is mispriced in the wrong direction.** (`strategy.py:136` gets this right — the two implementations disagree.)
- **Repainting / unclosed bar** `:62`, `:84`, `:64`, `:86`: `closes[-1]` is the **in-progress** 5-minute bar from `fetch_candles(..., "5m", "1d")`. The docstring (`:5`) promises "последняя закрытая свеча"; the code neither drops nor marks the last bar. Entry price is a mid-bar tick that may not exist at the close → alerts fire and un-fire.
- **Kill-zone rule is not enforced** `:10-11` (docstring rule 4: "Форекс: только в Kill Zone") vs `:102-104`: `kz_in` is only *recorded* as a tag. Outside-KZ signals are returned and alerted (`sentinel.py:143-173`) and printed (`advice.py:416-417`).
- **`h4_ok` can never be true** `:106`: `(h4_trend == direction)` compares `"bullish"/"bearish"` (what `advice.py:412` and `strategy_registry.py:51` pass) against `"buy"/"sell"`. Result: always `False` → `advice.py:415` stamps **[H4 ПРОТИВ] on every M5 signal**.
- `_trends()` `:26-31` is broken by design: `:30` computes `h4 = ema(df1["close"], 50).iloc[-1]` from the **daily** frame (wrong timeframe, and unused), then `:31` returns `(d1, None)` → `h4_trend` is always `None` when trends are derived internally.
- `:59`, `:81` `prev_sl` / `prev_sh` assigned, never used — the documented lower-low / higher-high precondition (`:5-6`) is **not checked at all**.
- `:40-42` `len(df5) < LOOKBACK + 5` then `tail(LOOKBACK)` — the +5 buffer is meaningless.
- `:69`, `:91` `tp` is a `(timestamp, price)` tuple; the distance test uses `tp[1]` correctly, but the tuple/array mixing (`highs_sw` list of tuples vs `h[1]` comprehensions) is fragile.
- `:65`, `:87` SL buffers `* 0.9995` / `* 1.0005` = 0.05% — for GBPUSD ≈ 0.67 pip, **below typical spread**; `min_tp_dist = 0.0005` (`:23`) is likewise sub-spread. No spread/contract-size check, so the "RR 1.5-6" is unachievable gross-to-net.
- `at_ts` `:100-101` only shifts the kill-zone clock, not the data slice → historical replay of this function is impossible while the signature suggests otherwise.
- `:111-112` the **entire body** is wrapped in `except Exception: return None` → `KeyError` from `get_loc`, `IndexError`, `TypeError`, `ZeroDivisionError` all surface as "no setup". This is why the inverted-RR and h4-domain bugs stayed hidden.

**Duplication / dead**
- Re-implements `strategy.m5_break_of_structure` (`strategy.py:58-149`) almost line-for-line (same swings, same SHB/SLB slice, same 0.9995/1.0005 buffers, same anti-chase 1.0015/0.9985) with different extras and different RR math. Two sources of truth for one pattern.
- `DEFAULTS["dedup_h"]` `:23` is never read in this file (dedup lives in `sentinel.py:146-148`), yet `advice.py:411` passes `cfg={"dedup_h": 0}` as if it mattered.
- `:17` `import pandas as pd` used only for `pd.Timestamp.now` (`:99`).

**Robustness**
- 2-3 uncached `fetch_candles` calls per invocation (`5m/1d`, `1d/2y`, plus whatever the caller did) inside a 5-minute sentinel loop across 5 symbols.
- No logging on the failure path; returns `None` for "no signal" and "everything broke" alike.

**Maintainability**
- `check()` returns `dict | None` but is annotated `-> dict` (`:35`); `params: dict = None`, `cfg: dict = None`, `at_ts=None` untyped; `_trends` has no docstring; magic numbers inline (0.9995, 1.0015, 0.9985, k=2, max_points=8).

**Statistics / methodology**
- `min_rr 1.5 / max_rr 6.0` and `min_tp_dist 0.0005` are asserted without any measured distribution; the docstring claims "1-2 уверенных сигнала/день" — never validated anywhere in the repo. No expectancy, no cost model, no out-of-sample test for the pattern; the only related artifact (`trendline_check.json`) measures a different quantity.

---

## ny_open.py (306 LOC)

**Bugs / logic**
- **The strategy can never fire.** `:236` `after.iloc[confirm_idx - start_idx + 1:]` — `confirm_idx` is a **Timestamp** (assigned from `iterrows()` at `:217`/`:222`), `start_idx` is an `int` (`:163`). `Timestamp - int` raises `TypeError`, caught by the blanket `except` at `:237-238` → `after_confirm = DataFrame()` → `:240-241` returns `None`. Every path through `check()` ends at `None`.
- **Pattern logic contradicts the documented rules** `:183-222`: rule 3 (`:8`) is "re-ENTER the range, then close back OUTSIDE" (same side). The code confirms a *buy* only when price re-enters and then **closes below `range_low`** (`:215`) and a *sell* when it closes **above `range_high`** (`:221`) — i.e. it detects a full range reversal, then labels it with the *original breakout* direction. The emitted `dir_side` is the opposite of where price just closed.
- `:190-191` "outside" is `close > range_high or high > range_high` — using the *wick* contradicts rule 2 ("Close OUTSIDE"), so a mere wick poke sets `breakout_idx` and the direction for the whole day.
- **No risk guard** `:251-258`: `risk = entry - sl` / `sl - entry` is never checked `> 0`. Since `sl = range_50pct` (mid of the first candle) and `entry` is the open of an arbitrary later candle, a "buy" whose entry sits below the 50% level yields negative risk → `tp = entry + 2*risk` lands **below** entry → a nonsense short presented as a long.
- **RR filter is a no-op** `:254`/`:258` hardcode `rr = 2.0`, then `:261` filters `1.5 <= rr <= 6.0` → always passes. Same anti-pattern in `strategy_registry._check_zone:173/181`.
- **Time window never applied**: `NY_OPEN_UTC_HOUR` `:35` and `WINDOW_END_HOUR` `:37` are dead; rule 7 (`:12`, 9:30-11:30 ET) is unimplemented, so a 3 pm confirmation is emitted as an NY-open setup.
- `_first_ny_open_candle()` `:91-95` scans from the **oldest** candle in a 1-day window and, if nothing matches 9:30 ET, **returns `df.iloc[0]`** — an arbitrary pre-market candle becomes the "opening range". Multi-day payloads pick the wrong day entirely.
- `_candle_start_minutes_et()` `:54-63` / `:73-80`: if `_ET` is set but `astimezone` raises, `except: pass` leaves `ts_et` **unbound** → `UnboundLocalError` on the `return` line. The `else` fallback hardcodes UTC-4 (`:62`, `:79`) → 1-hour error for five winter months.
- `:144-149` converts to UTC only when the index is *not* a `DatetimeIndex`; a tz-**naive** DatetimeIndex passes through untouched and `astimezone` then assumes the host's local zone → silently wrong ET minutes.
- `:265` `in_kill_zone(at_ts)` evaluates the kill zone at *now*, not at the confirm candle → the `kz_in` tag describes the report time, not the setup.
- `:277-278` `confirm_candle_idx` / `breakout_candle_idx` are names for formatted **timestamp strings** — misleading keys consumed by `strategy_registry.py:105-106`.

**Duplication / dead**
- `:29-30` imports `find_swings`, `KILL_ZONES_UTC`, `fetch_candles_yahoo` — none used. `:18` `timedelta` used only in the dead fallback.
- `_is_ny_open_candle` `:66-68` and `_candle_end_minutes_et` `:71-80` — the latter has **no callers**; `_range_of_candle`/`_fib_50` are one-line wrappers.
- The module re-implements the "range + breakout + confirmation" pattern that `m5_sniper.py` and `strategy.m5_break_of_structure` already cover, with a third set of constants.
- `__main__` block `:297-306` is an ad-hoc demo hitting `^GSPC` (a symbol absent from `YAHOO_SYMBOLS`/`SYMBOL_PARAMS`) — a debug script in a shipped module.

**Robustness**
- `:139` uncached `fetch_candles("5m","1d")` per call, per symbol, per sentinel tick.
- `:288-291` `except Exception: traceback.print_exc(); return None` — stack traces dumped into stdout/`.bat` consoles instead of logged, and the caller still cannot distinguish error from no-setup.

**Maintainability**
- Non-ASCII landmines: `‑` U+2011 non-breaking hyphen ×7, U+202F narrow no-break space ×10, keycap/VS16 emoji in comments (`:138`, `:151`) — these break grep/IDE search and diff tooling.
- Docstring `:1-15` is a detailed spec the implementation contradicts in at least 4 rules; `check` returns `dict | None` (annotated `-> dict | None`, good) but `at_ts: datetime = None` is mistyped; `_now_utc` has no docstring.

---

## strategy_registry.py (371 LOC)

**Bugs / logic**
- **Analysis cache never reaches the strategy that needs it.** `sentinel.py:130` injects `"_analysis": analysis_cache` at the **top** of `cfg`, but `check_strategy` `:350` reads it from the *per-strategy* sub-dict (`(cfg or {}).get("_analysis")`) → always `None` → `_check_zone` re-runs `analyze_all(sym)` (`:129`) and `_check_fxssi` runs it a **third** time (`:243`). Per symbol per 5-minute cycle: ~3 × 7 HTTP fetches.
- **D1 EMA50 masquerades as the H4 trend** `:50-51`: `h4 = ema(df1["close"], 50).iloc[-1]` on a **daily** frame, then labelled `h4_trend = "bullish"/"bearish"` and handed to `m5_check(h4_trend=...)`, which compares it to `"buy"/"sell"` (`m5_sniper.py:106`) → `h4_ok` is permanently `False`. Two bugs in one line pair.
- `_check_zone`: `tp` `:168` / `:176` is computed from `nearest_resistance`/`nearest_support` and then **overwritten** by `tp_val = entry ± 2*risk` (`:172`/`:180`) — dead assignment that hides the fact that the documented TP (structure level) is not the emitted TP. `rr` is hardcoded `2.0`, so the `min_rr/max_rr` filter `:185` is decorative.
- `_check_zone` has **no trend filter at all**: it sells at market merely because an overhead liquidity pool is within `zone_pct` (`:160-181`), ignoring `a["signal"]`, `trend_h1`, `trend_d1` (they are only echoed into `extra`). It can and does emit entries directly against the D1 trend that `m5_sniper` requires.
- **Two incompatible meanings of "zone"**: `SYMBOL_PARAMS["zone"]` is a *multiplier* (1.005-1.015, `strategy.py:23-29`), `cfg["zone_pct"]` here is a *percent* (0.5, `:141`, `:215`), and `atr4_pct` `:144` mixes them again. Worse, `atr_h1` arrives **rounded to 3 decimals** (`strategy.py:420`) — for EURUSD 0.00123 → `0.001`, a 19% error in the adaptive zone width.
- `_check_fxssi` `:280-297`: entry at market, SL = 1×ATR(H1), TP = 2.5×ATR(H1) → `rr` is structurally 2.5, so `min_rr = 1.8` (`:328`) can never reject anything. The RR filter is theatre.
- `_check_fxssi` `:266-272` requires price within 0.5% of the liquidity pool *on the contrarian side* but never checks that the pool was actually touched or rejected → it buys at market into a falling tape because retail is short.
- `register("ny_open", ..., M5_DEFAULTS)` `:111` feeds M5's `min_tp_dist`/`dedup_h` into `ny_open`, whose own `DEFAULTS` (`ny_open.py:39-42`) is never used → the merged cfg is meaningless for that strategy.
- `check_strategy` `:349-351` special-cases `strategy_id == "zone"` → the uniform `check(yahoo, sym, cfg)` contract advertised at `:4` is broken; adding a strategy that needs extra context requires editing the dispatcher.
- `STRATEGIES` `:21` is a module-level mutable dict populated by import-time side effects (`:78`, `:111`, `:214`, `:327`) → importing the module twice under different conditions, or reloading it, silently changes global state; no thread lock (webui + sentinel).

**Duplication / dead**
- `:16` `signal_from_features` and `:17` `find_swings`, `YAHOO_SYMBOLS` — imported, never used. `:234` `import time as _time` — never used.
- `_check_zone` `:147-154` re-implements `advice.py:299-304`'s zone-distance ranking; `_check_fxssi` `:254-261` re-implements `fxssi.bias()` including the same Russian strings.
- The whole registry overlaps `strategy.py`: `strategy.analyze_symbol` + `strategy_signal.signal_from_features` already produce signal/SL/TP; the registry adds three more signal generators with different SL/TP formulas (`0.995`/`1.005` here vs `sl_buf`/`tp_buf` there vs `2 - buf` in `chart.py`).
- Overlaps `sentinel.py:37-45` config defaults and `bot.py` (now deleted) — three copies of "run all strategies for a symbol".

**Robustness**
- Every strategy does uncached HTTP inside the check (`:44`, `:129`, `:243`); `_check_fxssi` additionally inherits fxssi's up-to-72 s blocking path.
- `:52-53`, `:137-138`, `:247-248`, `:353-354` — four `except Exception: return None` blocks that erase the cause. Combined with `agent_loop`'s error handling this makes the entire strategy layer unobservable.
- Hardcoded buffers (`0.995`, `1.005`, `2*risk`, `1.0`/`2.5` ATR, `25`/`75` %, `0.5` %) scattered as literals instead of config.

**Maintainability**
- Only 4 of 8 functions have return annotations; `register` has no docstring; `_check_zone`'s `_analysis: list = None` leading-underscore pseudo-private kwarg is an undocumented API; giant heterogeneous result dicts (`dir/entry/sl/tp/rr/strategy/ts/symbol/kz_in/kz_name/is_crypto/h4_ok/d1_trend/swing/extra`) with no schema/dataclass — `bot.py` and `sentinel.py` index them by hand and `extra` keys differ per strategy.
- Box-drawing separators ×229 non-ASCII chars; `№` in headings (`:34`, `:81`, `:114`, `:218`) breaks ASCII tooling.

---

## agent_loop.py (214 LOC)

**Bugs / logic**
- **The evaluator/stop machine does not exist.** `:143-145` "EVALUATOR: сигнал найден — продолжаем" — the loop never short-circuits, never resolves contradictions, and `:162-165` sets `stop_reason` purely from "did anything come back". Two strategies returning opposite directions (`m5` buy + `zone` sell) are both emitted, and the previous `bot.py:138` iterated all of them.
- **`error_streak` is unreachable** `:147-159`: `check_strategy` already swallows every exception (`strategy_registry.py:353-354`) and returns `None`, so the loop sees "pattern not formed", not an error. The advertised "STOP: повторные ошибки" (`:13`) can never trigger, and real failures are indistinguishable from no-signal.
- `trace=False` is not honoured: `:118-119` appends the planner trace unconditionally, and `:167-169` appends the synthesis trace regardless → callers asking for no trace still pay for it (`bot.py:117` passed `trace=False`).
- `_is_crypto()` `:31-32` is a ticker-string heuristic (`"=" not in yahoo`) that duplicates and can contradict the authoritative `SYMBOL_PARAMS[sym]["crypto"]` used by `m5_sniper.py:51`, `advice.py:313`, `strategy_registry.py:189/300`.
- `_route` `:52-55`: `ny_open` is gated to `_is_index` (`:36`) — a hardcoded symbol list, so the strategy is dead for everything except DAX/SPX/NDX/NQ/ES (and DAX's yahoo is `^GDAXI`, present). Meanwhile `zone` and `fxssi` have **no routing rules at all** → they run on every symbol, including where they make no sense.
- `:56-62` the fxssi route imports `fxssi.FXSSI_SYMBOLS` *inside the per-symbol loop* and swallows failures with `continue` → a broken fxssi module silently removes a strategy from routing with no trace.
- `max_steps` `:126-131` is compared after `step += 1` and before any work; with 4 registered strategies the default 6 is unreachable → dead parameter that gives a false sense of a bounded agent.
- `cfg` is the **whole sentinel config** (`sentinel.py:131`, ex-`bot.py:117`): `interval_min`, `symbols`, `alerts_dir`, `risk`, `_analysis` all sit in the same dict as strategy ids — namespace collision by design (`:46` `cfg.get(sid, {})`).

**Duplication / dead**
- `:19` `import datetime as dt` and `:25` `list_strategies` — unused.
- `:135` re-implements `strategy_registry.check_all_for_symbol` (`:357-371`) — two "run all strategies for one symbol" loops with different filtering semantics (`check_all_for_symbol` honours `enabled` twice, `_route` also does).
- `PLAN_PRIORITY` `:70` claims "cheapest first" but `zone` (priority 2) is by far the most expensive (full `analyze_all`), and `fxssi` (3) does blocking HTTP with retries → the planner optimizes the wrong direction.
- Duplicates `sentinel.py`'s own per-symbol loop and the deleted `bot.py:check_and_execute` — three orchestrators.

**Robustness**
- `main()` `:185` uses `config = {}` — the CLI ignores `sentinel_config.json` entirely, so `python agent_loop.py --symbol DAX` exercises different strategy configs than the running sentinel. Reproducibility hole.
- No logging, `print()` ×10; the trace is printed and discarded (never persisted), so the "evidence" the docstring promises (`:14`) is not available to oracle/journal afterwards.
- `:196` `YAHOO_SYMBOLS.get(args.symbol, args.symbol)` — an unknown symbol is passed through as a yahoo ticker and fails deep inside the providers, not at the CLI.

**Maintainability**
- `_is_crypto`/`_is_index`/`main` lack docstrings; `run_loop` returns a 6-key dict with nested free-form trace dicts; `sid: str = None` inside trace entries (`:104`) mixes `None` and `str`.

---

## bot.py (186 LOC, HEAD only — deleted in the worktree)

Owner requirement: **manual trading only**. This file plus `execution/broker.py` (MT5 order_send, `HEAD:execution/broker.py:121-149`) implemented live execution. Deleting them is the right call; the residue is that `agent_loop.py`, `strategy_registry.py` and `sentinel_config.json["risk"]` still carry execution-shaped config (`max_volume`, `max_daily_trades`) with no consumer, and README `:107`/`SYSTEM_BRIEF` still document `execution/broker.py` as "optional live execution" — docs must go with the code.

Concrete defects in the reviewed version, relevant if anything is resurrected:
- **Fixed lot, no risk sizing**: `_volume_for_symbol` `:56-59` reads `SYMBOL_PARAMS[sym]["volume"]`, a key that does not exist → always `0.01`. Its `params` argument is unused and it re-imports `SYMBOL_PARAMS` (`:57`) shadowing `:19`. So executed risk was a constant lot unrelated to the signal's SL and to `advice.lot_size` — the opposite of the system's own risk rules.
- **Dry-run bookkeeping never closes trades**: `check_and_execute` updated prices only *inside* the `if not signals: continue` guard (`:124-136`) → open positions went unpriced between signal cycles, SL/TP were never checked, and `execution/broker.py:337-345` `close_position` contains a no-op loop (`:341-342`) that never marks a journal entry closed. Result: `journal.json` accumulates zombie `"status": "open"` rows (it currently holds 3, from Aug/Sep) → `advice.risk_guard:269-273` `max_concurrent` veto fires forever and blocks **all** future advice. A dry-run harness that permanently disables the live advisor.
- **Reporting lied**: `:138-145` appended to `result["executed"]` after `execute_signal` regardless of veto/failure; `execute_signal` returned `None` in both the veto and the success case, and `DryRunBroker.place_order` always returns an id → `[EXECUTED]` was unconditional.
- **No idempotency/dedup across cycles**: strategies re-emit the same setup every 10 min; the only guard was `broker.get_positions()` (`:74-82`), and `DryRunBroker._positions` is in-memory → empty on every restart → duplicate orders per process launch. `m5`'s `dedup_h` lived in sentinel's alert state only, never in the registry.
- **Fail-open broker selection**: `--broker auto` silently fell back to DryRun (`execution/broker.py:382-390`) — the operator could believe fills were real. Credentials (`--mt5-password`, `:157`) on the command line land in process listings/shell history/`.bat`.
- `load_config` `:47-53` returns `sentinel_config.json` **without merging `DEFAULT_CONFIG`** → shared mutable config with the sentinel (`sentinel.py:53-60`, plus `sentinel.py:63-65` writes it), and `cfg['interval_min']`/`cfg['symbols']` (`:163-164`) raise `KeyError` on a partial file. Two divergent `DEFAULT_CONFIG`s (interval 10 vs sentinel's 5; a `risk` block only here).
- `log()` `:39-44` — open/append/close per line, no lock, no rotation, no level; `while True` + `time.sleep` with no `KeyboardInterrupt`/SIGTERM handling and no `broker.disconnect()` → MT5 session leak.
- Zero cost modelling: fills at the exact signal price (`execution/broker.py:276`), no spread/slippage/commission → every dry-run R was optimistic.

---

## trade_signal.py (309 LOC)

Status: the file `SYSTEM_BRIEF.md:62-63` and `CHECKLIST.md` mark as a legacy duplicate to delete. It is **still imported by `advice.py:20`** for `fetch_news`/`news_for_symbol`/`news_sentiment` — so deleting it today breaks advice. The news helpers must be extracted first.

**Bugs / logic**
- **Liquidity pools are computed wrong** `:119-120`: `liquidity_sell = max(sh)`, `liquidity_buy = min(sl)` — the extremes of *all* swings, regardless of which side of price they sit on. `strategy.py:350-351` does it correctly (`min([l for l in sh if l > last])`). Two modules, same field names, opposite semantics; anything consuming `trade_signal`'s JSON reports (the committed `report_2026-08-17_*.json`) is wrong.
- `:137` `rr = (nearest_above - last) / max(last - nearest_below, 1e-9)` — computed, **never used**. Dead formula with a `1e-9` epsilon that would have produced absurd RR values.
- `:129-130` `equilibrium` is injected into the nearest-support/resistance lists → "nearest level" can be the 6-month range midpoint, which is not a tradable level, and it then flows into `advice.py:371/376`'s TP.
- `:104` `d1 = fetch_candles(..., "1d", "6mo")` → `last = d1.close[-1]` (`:110`) is **today's unfinished bar**; `d1_high/d1_low` (`:111-112`) include it → equilibrium and pools mutate during the session, and the printed "цена" is an intraday tick, not a close.
- `:106` `h1.resample("4h")` — epoch-anchored buckets with **no `label`/`closed`** → the last H4 bucket is partial and is used for `h4_ema50` (`:123`) and `h4_support/resistance` (`:125-127`). Identical bug in `strategy.py:336`. Trend flips intraday for free.
- `:211` `unique.sort(key=lambda x: x["pub"])` sorts by the **raw RFC-2822 string** (`"Mon, 23 Nov ..."`) → chronological order is garbage, and `relevant[:20]` (`:213`) picks an arbitrary subset, not the newest 20. The 24 h filter at `:199` is also defeated: items with unparsable dates (`pub_dt is None`) are **kept** and treated as fresh.
- `:217`, `:226` `ASSET_KEYWORDS[symbol]` — direct index → `KeyError` for any symbol present in `strategy.YAHOO_SYMBOLS` but absent here (this is exactly how a 7th instrument breaks `advice.py:297/508`).
- `:28-33` `YAHOO_SYMBOLS` here has 4 entries vs `strategy.py:13-20`'s 6; `:273` CLI `choices` allow only 3 of those 4 (GBPJPY is in the dict but rejected by argparse).
- `:232-233` sentiment keywords: `"cut"` matches "shortcut/cutout", `"rate"` matches "operate/separate", `"weak dollar"` etc. — a 0/1 keyword tally over ≤4 headlines, then quantized into a ±10 score in `advice.py:178-183`.
- `:43-44` `"gdp"` listed twice in `NEWS_KEYWORDS`.
- `:77` `df.dropna()` across OHLC**V** — Yahoo FX often returns null volume bars → whole bars silently dropped, shifting swing windows; `strategy.py:232` has the same flaw.

**Duplication / dead**
- Full duplicate of `fetch_candles` (`:56-79` vs `strategy.py:204-239`), `ema` (`:82-83`), `find_swings` (`:86-100`), `analyze_symbol` (`:103-162`), `YAHOO_SYMBOLS`, `HEADERS`, `DISCLAIMER` — with **no retry/host rotation** in its own copy.
- `:17` `math`, `:19` `os`, `:20` `re`, `:21` `urllib.parse` — imported, unused (verified).
- `render_report` `:248-268` is a second, English-language report format alongside `advice.py`'s Russian one; `webui._parse_advice` carries EN fallbacks (`webui.py:269-305`) purely to serve both.

**Robustness**
- `:61` single Yahoo request, `timeout=20`, no retry, no `query2` fallback, no rate limit, no cache — and it bypasses `providers.py` entirely, so advice runs mix two data sources (TD spot vs Yahoo futures) for the same symbol. Gold is the documented case: `CHECKLIST.md` notes GC=F vs XAU/USD differ ~1.5%.
- `:183-203` three RSS feeds per advice run, no cache, no `Session`, `ET.fromstring(resp.content)` on arbitrary bytes; `root.iter("item")` matches RSS only → Atom feeds (`<entry>`) silently contribute nothing.
- `:292-299` writes `report_<timestamp>.md/json` into the **repo root** with minute resolution → collisions on re-run, non-atomic, and 8 such artifacts already litter the tree.
- `:202` catches only `(ET.ParseError, requests.RequestException)` → a Unicode/JSON/`AttributeError` inside the loop aborts the whole news fetch.

**Maintainability**
- Docstring `:11` points at "mempalace.yaml" which does not exist in the repo; `:9` usage examples omit GBPJPY; `print()` ×3; no `logging`; no docstrings on 9 functions; the module is simultaneously "the scanner" and the de-facto news library for advice.

---

## llm_review.py (148 LOC)

**Bugs / logic**
- `:113` `sorted(adv_dir.glob(f"advice_*_{today}_*.md"))[-1:]` — sorts by **filename**, i.e. alphabetically by *symbol*, not by time. The "latest advice today" is therefore whichever symbol sorts last (XAUUSD > GBPUSD > EURUSD > DAX > BTCUSD > …). A 09:07 BTCUSD report is never selected if a 08:00 DAX report exists.
- `:136` `except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError)` does **not** catch `RuntimeError`, which `llm_call` deliberately raises at `:56` and `:63` → one empty LLM response kills the whole run, and since the report is written only after the loop (`:142-143`), all previously collected reviews are lost.
- `:90-94` prefix filter includes `"- "` → matches essentially every line of `advice.py`'s output, so `lines[:40]` (`:96`) truncates mid-report: the header, price line and verdict consume the budget and the **"Факторы скора"** block (the actual evidence) is cut. Several other prefixes are dead — advice emits `- Сигнал:` (caught only by the generic `"- "`), `SL`/`TP` (not "Стоп"/"Цель"), `зона` lowercase (not "Зона"), and there is no "Newswatch"/"Session"/"Risk"/"Символ"/"Вердикт" line in `advice.py` at all.
- `:61` fallback to `msg.get("reasoning")` — for reasoning models on the free tier this dumps the raw chain-of-thought into the report and into mempalace (`:141`) instead of the verdict, and `:46` `max_tokens: 600` truncates it. `finish_reason` is never checked.
- `:107-108` `--file` is used without an existence check → `extract_advice_lines` `:87` raises `FileNotFoundError` uncaught.
- `:99` `main()` returns `None` on every path and `:148` `main()` is called without `sys.exit(...)` → exit code 0 even on total failure, so `run_llm_review.bat` cannot detect breakage.
- `:119` the `/models` health probe has a 5 s timeout and no retry; a slow router silently skips the entire review (message printed, exit 0).
- `:128`/`:142` the report header is appended before any file succeeds → an all-failures run still writes an empty `llm_reviews/llm_review_*.md`.

**Duplication / dead**
- `mem_write` `:67-83` — sixth copy (vs `advice.py:63`, `oracle.py:47`, `signals_watch.py:159`, `journal.py:47`), each with a different signature (`(text, source)` vs `(text, room, source)`), different `added_by`, and inconsistent env handling.
- `:17-18` hardcoded Windows mempalace paths (same as `oracle.py:49/52`).
- Duplicates `advice.py`'s report-parsing responsibility that `webui.py:187-335` also implements (a third parser of the same markdown, in a fourth place counting `oracle.py:41-44`). Three independent markdown parsers of `advices/*.md` — the format changes in `advice.py` break all three silently.

**Robustness**
- `:48-54` `urllib.request.urlopen` with `timeout=40` — good — but **no retry, no backoff, no rate limiting**: 3 sequential calls × N files against OpenRouter free tier (20 req/min) → guaranteed 429s on a 6-symbol day, all swallowed by the narrow handler above.
- `:24` `LLM_KEY` defaults to `"sk-dummy"` → a missing env var produces 401s that look like "LLM unavailable" only if `/models` also fails.
- `:143` non-atomic write; `llm_reviews/*.md` (4 generated files) are **committed to git**.
- `:51` `HTTP-Referer: http://localhost:8000` hardcoded, colliding with webui's port.
- Untrusted-content path: raw advice text → third-party LLM → written into mempalace and the report with no sanitising (prompt-injection surface; analysis-only today, but the artefact is consumed by humans making live decisions).

**Maintainability**
- `:78` `datetime.now().isoformat()` — naive local time vs UTC elsewhere; no type hints on `main`, `-> int` missing everywhere; no docstrings on `llm_call`, `mem_write`, `extract_advice_lines`, `main`; `print()` ×5; prompts (`:27-35`) embedded as module constants with no versioning (prompt drift is unauditable).

---

# Cross-cutting issues

1. **Broken by design: no producer for `signals_cache.json` / `positions.json`.** Both are `.gitignore`d and no code in the repo writes them (grep: readers only). `signals_watch.load_cache:33` has no guard → **`advice.py` cannot run on a fresh clone** (`advice.py:308`, `:514`), and the consensus path that drives a ×1.5 leverage boost (`advice.py:482`) is permanently inert. Either ship a fetcher or delete the module and its two call sites.
2. **"Disabled instrument" gating is unreachable, contradicting the project's own conclusions.** `strategy_signal.py:32-33` returns `"disabled"` only when `params is None`, but `strategy.SYMBOL_PARAMS:22-29` contains all six symbols and nothing ever deletes/nulls a key (grep: no `SYMBOL_PARAMS[...]` assignment). `CHECKLIST.md` §3 declares XAUUSD/GBPUSD/EURUSD/DAX **disabled** (holdout failed; EURUSD OOS −0.28R), yet `advice.py:366-368`, `:599` and `backtest.py:178-180` never fire, and sentinel keeps alerting on those instruments. The single most important research result is not enforced in live code.
3. **Mutable runtime state committed to git**: `oracle.json` (66-entry evaluation DB, rewritten at `oracle.py:194`) and `atr_baseline.json` (EWMA, rewritten at `advice.py:219`) are tracked, while `README.md:106-107` claims they are ignored. Every