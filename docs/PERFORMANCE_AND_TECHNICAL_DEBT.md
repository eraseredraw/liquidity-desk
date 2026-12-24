# PERFORMANCE AND TECHNICAL DEBT

**Дата:** 2026-12-24  
**Scope:** measured bottlenecks, code quality, dependency tree and justified
optimizations. Optimizations are not applied until justified by measurements.

## 1. Measured performance baseline

Environment: Windows host, Python 3.12, local repository, no market network.

### Full test suite

- `pytest -q`: **80.91 s**, 600 tests collected, **597 passed, 2 skipped,
  1 failed** (known unrelated Windows CRLF/LF UI asset byte-compare).
- `pytest --collect-only`: 2.17 s.
- `ruff check .`: <1 s, all checks passed.
- Node render suite (11 files): **10.52 s**.

### Core pure-function benchmarks on synthetic 1500 H1 bars

| Function | Average |
|---|---|
| `providers._validate_candles` | **3.05 ms** |
| `strategy_signal.signal_from_features`, 100k calls | **462.10 ms** (~4.6 µs/call) |
| `classify_regime_detailed` | **10.54 ms** |
| `regime_transitions`, window=120, step=100 | **22.52 ms** |
| `reversal_lab.payoff` bos5, 168 signals | **7.75 ms** |
| `setups_backtest.run_event_backtest`, reversal | **1.99 s** |

The only heavy core benchmark is `run_event_backtest`, as expected for
event-driven setup scanning over many bars/zones. No premature optimization.

### Runtime request-heavy paths

Documented in code: `/api/overview` zero candle-provider requests; `/api/thesis`
and `/api/verdict` are expensive and cached. `verdict.py` uses 900s cache and
controlled token/timeout. `thesis.py` caches good results and exposes
substitution counts.

## 2. Bottlenecks and risks

| Area | Evidence | Risk | Action |
|---|---|---|---|
| `setups_backtest.run_event_backtest` | ~2s for 1500 bars/one zone | long research jobs scale poorly | profile later, optimize only if measured job time matters |
| `strategy_research.regime_transitions` | 22ms for 1500 bars/step 100 | acceptable for UI, may grow with small step | cache/regime series if used in dashboards |
| Full pytest | 81s | acceptable, slow for dev loop | use targeted suite; keep `slow` marker |
| `webui.py` monolith | 2669 lines, 132 top-level funcs | maintenance/import cost, but runtime fine | split gradually, behavior-preserving |
| File-based JSON state | paper_state/verdict_journal/thesis_cache | concurrent writers mitigated by locks/atomic writes; no DB | preserve, add explicit backup before refactor |
| Legacy HTML | dashboard/desk/index duplicates | bundle size, confusion, CDN usage | remove/relocate only after redirects and owner approval |
| External CDN | unpkg in index/dashboard | offline/reliability/licensing risk | use local vendor only |
| `patterns.attach_patterns` | bounded timeout implemented | still external request path for verdict | keep bounded, measure separately if verdict latency becomes bottleneck |

## 3. Code quality findings

### Positive

- `ruff check .` passes with minimal rule set.
- 600 collected tests, broad deterministic coverage.
- Many modules have fail-closed contracts and honest cost/data labels.
- Atomic writes and locks are used in critical JSON writes.
- append-only registries for research/governance.

### Debt

1. **Documentation drift.**
   - `README.md` says 338 tests; actual 600 collected/597 passed.
   - `docs/SYSTEM_BRIEF.md` describes old ES/NQ project and stdlib webui;
     current stack is pandas/FastAPI/uvicorn and 10-symbol universe.
   - Session reports and TASKS are long and partially superseded.
2. **Large files.**
   - `webui.py` 2669 lines, `verdict_log.py` 1795 lines,
     `research_orchestrator.py` 1495 lines, `strategy_research.py` 1183 lines,
     `desk_v2.html` ~116 KB, `dashboard.html` ~139 KB.
3. **Dependency contract incomplete.**
   - `requirements.txt` has pandas/requests/fastapi/uvicorn.
   - Code also uses `numpy` (`research/patterns.py`, tests) and
     `matplotlib` (`research/chart.py`) but they are not listed.
   - `pytest` is dev dependency but not listed in optional extras.
4. **Optional external `mempalace`** appears in 5 modules, guarded, but hardcodes
   default personal repo paths via env default.
5. **Legacy/duplicate paths.**
   - `trade_signal.py` overlaps news/analysis roles with `strategy.py`/thesis.
   - `core/journal.py` vs `core/ui_journal.py`.
   - Five local `mem_*` implementations.
6. **UI navigation incompleteness.**
   - `/strategy` and `/research` missing from shell nav.
7. **Line-ending baseline.**
   - Known CRLF/LF UI test failure remains.
8. **Hardcoded risk constants.**
   - min lot 0.01 in sizing; defaults in `risk_guard.py`; acceptable for paper,
     but venue spec needed for live.

## 4. Dependency tree

Runtime declared:

- pandas ≥ 2.0
- requests ≥ 2.31
- fastapi ≥ 0.110
- uvicorn ≥ 0.29

Actual non-standard imports found:

- `pandas` (34 files)
- `fastapi` (16)
- `requests` (13)
- `pytest` (38, dev)
- `mempalace` (15, optional external, guarded)
- `matplotlib` (3, runtime chart.py)
- `numpy` (2)
- `uvicorn` (1)

No mandatory paid service, no mandatory external DB, no undocumented API usage.

## 5. Justified optimizations (future, not urgent)

1. **Split `webui.py` into routers** only with existing route tests as contract.
   - Routes: market/thesis/verdict/paper/strategy/research/system/static.
   - No behavior changes; keep URL list.
2. **Cache `regime_transitions` per symbol/interval** if UI demands small step.
3. **Vectorize or batch zone scanning** in `setups_backtest` only after profiling
   real research run duration.
4. **Move assistant forecast/calibration heavy reads** into a small service layer
   if verdict UI latency becomes bottleneck.
5. **Deduplicate mem_* helper** into `core/mem.py`, optional adapter.
6. **Local vendor only** for Lightweight Charts; remove CDN duplication.
7. **Requirements fixes**:
   - add `numpy`, `matplotlib` if truly runtime;
   - add dev extras `pytest`, maybe `ruff`.
8. **Update stale docs** rather than accumulating new session reports.

## 6. Performance acceptance criteria

- No optimization merged without before/after measurement.
- Trading correctness unchanged: same signal/geometry/risk outputs on fixtures.
- Full tests remain deterministic and offline.
- New caching does not hide stale/failed provider state.
- Any new dependency is justified, free and documented.
