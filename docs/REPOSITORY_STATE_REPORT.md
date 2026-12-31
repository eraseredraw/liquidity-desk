# REPOSITORY STATE REPORT

## Обновление 2026-12-31 (ветка `cleanup/f1-measured-costs`, base `6d32f0c`)

Актуальный срез; раздел ниже — исторический снимок на 2026-12-24.

| Область | Статус на 2026-12-31 | Доказательство |
|---|---|---|
| F1 measured costs | **BLOCKED** без реального экспорта: `costs_source=assumption`, `measured=false`; opt-in путь готов | `build_measured_costs.py`, `validate_costs.py`, `check_f1_ready.py` (6 проверок), `tests/test_build_measured_costs.py`, `tests/test_check_f1_ready.py` |
| F9/F9b delta на measured costs | Готов инструмент; без `LD_MEASURED_COSTS` — `BLOCKED`, ничего не пишет | `research/measured_costs_delta.py`, `tests/test_measured_costs_delta.py` |
| F9/F9b, HOLDOUT, `signal_from_features()` | Не изменялись; F9/F9b NO-GO; `reports/f9*_validation_report.json` не перезаписаны | `git diff 6d32f0c..HEAD -- reports/f9* docs/SESSION_REPORT_F9* docs/M5_SNIPER_RESEARCH.md` пусто |
| Мёртвый код | `paper_trading.py` + тест удалены (дубль `paper_engine.py`); M5 sniper убран из активных путей/алертов, research-бенч сохранён | `d676b9b`, обновлённые README/доки |
| Валидационный снапшот | `backtest_grid.json` (2026-08-18) помечен stale без перегенерации; `/api/gates` отдаёт `snapshot_generated`, `snapshot_age_days`, `snapshot_stale` | `reports/backtest_grid.STALE.md`, `core/trading_gates.py`, `tests/test_p0_market_risk.py` |
| Heatmap | `/heat` и `/api/heat` работают: 10 символов H1-кэша, рисуется за <1 с, ссылка `HEAT` на главной, URL-параметры | `fbe61bb`, Playwright `/root/.capy/work/pw/heat_*.png` |
| Виртуальная торговля | `paper_engine` — единственный движок; счета `single_entry`, `lot_acceleration`, `d1_breakout`, `intraday`; forward scoreboard останавливает новые входы demoted-модели после 20 закрытых и `avg closed_r <= 0` | `core/paper_scoreboard.py`, `/api/paper/scoreboard`, `tests/test_paper_scoreboard.py` |
| Vembit / стратегии | research-only; вторая волна: `research/vembit_wave2.py`, `reports/vembit_wave2.json`, M15 2640 / H1 810 trial'ов (отчёт перегенерирован после boundary purge), **0 strict survivors** после BH, промоушена нет; watchlist только v_ichimoku_cloud_breakout H1+trend (слабый, не сигнал; M15 watchlist пуст) | `docs/VEMBIT_LAYER.md` §8, `docs/CLEANUP_REPORT.md` |
| Документация | Single source of truth закреплён в `docs/README.md`; `POSITION_MANAGEMENT_SPEC.md` — design-only; добавлены `CLEANUP_REPORT.md` и `CHANGELOG.md` | `docs/README.md`, `docs/POSITION_MANAGEMENT_SPEC.md` |

## Срез на 2026-12-24 (исторический)

**Дата:** 2026-12-24  
**Задача:** Master Execution Task (STEP 1 — repository reconciliation).

## 1. Git state (до и после работ)

| Параметр | Значение |
|---|---|
| Branch | `main` |
| Starting HEAD | `ee7a633` (docs: master system audit phase a-d reports) |
| Prior HEAD | `e220e11` (feat: complete phase 1-3) |
| Remote | `https://github.com/eraseredraw/liquidity-desk.git` (origin) |
| Sync state | local == origin/main, оба коммита запушены |
| Uncommitted changes на старте | **нет** (`git status` чист) |
| Force-push/reset/pull/branch-switch | не выполнялись |

Локальное дерево совпадало с origin/main; незащищённой локальной работы не было.
`var/paper_state.json` (runtime пользователя с открытой бумажной позицией) не
изменялся — он в `.gitignore`, тесты изолируют STATE через `tmp_path`.

## 2. Source-of-truth table (документация vs реализация)

| Feature | Documented status | Actual status | Evidence | Action |
|---|---|---|---|---|
| Тесты | README: 338 tests | **611 collected, 608 passed, 2 skipped, 1 failed** | `pytest -q` 2026-12-24 | README обновить (P3) |
| HOLDOUT | README: `holdout_ok=true` только GBPJPY | backtest_grid.json (генерирован **2026-08-18**): `true` для GBPJPY, EURJPY, USDCHF; конфиг включает XAUUSD/GBPUSD/EURUSD/DAX через override | `reports/backtest_grid.json`, `config/sentinel_config.json` | согласование гейтов/snapshot-age — **выполнено** (P0-1, `trading_gates.validation_snapshot_status`) |
| F1 costs | `measured=false`, `source=assumption` | подтверждено; измеренного пути не было | `config/costs.json`, F9/F9b reports | **выполнено**: opt-in `LD_MEASURED_COSTS` fail-closed схема (P0-2) |
| Finality H1-баров | консервативно bar-open, финальность не проверялась в провайдере | webui `_paper_data_quality` уже проверял `bar_time+3600<=now`; провайдер теперь несёт полный envelope | `webui.py:2254-2281`, `providers.fetch()` attrs | **выполнено** (P0-3) |
| Paper auto-execution | PRIORITY: `paper_engine` manual-order; `paper_trading.py` удалён | подтверждено: opt-in `process_signal` существует, неиспользуемый дубль `paper_trading.py` удалён 31.12.2026 | `paper_engine.py:651` | чистка (соответствует PRIORITY) |
| F9/F9b | NO-GO | подтверждено: 0 GO cells, H70 rejected, lookahead/survivorship passed, costs assumption | `reports/f9_validation_report.json`, `f9b_...json` | без изменений |
| Phase 3 | завершена | подтверждено: reproducible run_id, split, HOLDOUT reject, append-only, opt-in; 17 тестов | `research_lab.py`, `research_orchestrator.py` | `PHASE3_FINAL_REPORT.md` — COMPLETE |
| SYSTEM_BRIEF | ES/NQ futures + stdlib webui | фактический стек: 10-инструментный universe + pandas/FastAPI/uvicorn | `core/symbols.py`, `requirements.txt` | P3: обновить бриф |
| Сигнальный движок | `signal_from_features` единственный источник | подтверждено: live/backtest/paper используют один контракт | `strategy_signal.py`, `strategy_intelligence.build_signal` | без изменений |
| TradingView | Lightweight Charts Apache-2.0 | подтверждено; Advanced Charts недоступны; unpkg CDN дубль в legacy-страницах | `TRADINGVIEW_INTEGRATION_REPORT.md` | отложено (P2, не текущий блокер) |

## 3. Изменения в этой сессии

- `liquidity_desk/core/trading_gates.py` — P0-1: `validation_snapshot_status()`,
  per-gate `source`/`owner_override`/`snapshot_age_days`/`snapshot_stale`.
- `liquidity_desk/core/costs.py` — P0-2: opt-in `LD_MEASURED_COSTS`,
  fail-closed валидация, per-symbol measured/assumption честность,
  coverage-метаданные.
- `liquidity_desk/data/providers.py` — P0-3: provenance envelope
  (provider/source/normalized_symbol/asset_class/timeframe/interval_seconds/
  fetched_at/last_bar_final), `provenance_envelope()`, `INTERVAL_SECONDS`,
  `asset_class()`, `normalized_universe_symbol()`.
- `tests/test_p0_market_risk.py` — 11 тестов на все три изменения.
- Отчёты A–I (этот файл, Phase3, Market/F1, Signal/Strategy, Risk, AI,
  Paper/Backtest, Research Lab, Next Stage) + `docs/TASKS.md`.

## 4. Проверки

- `pytest -q` → **608 passed, 2 skipped, 1 failed**; единственный fail —
  известный несвязанный Windows CRLF/LF UI-asset тест
  (`tests/test_ui_shell.py::test_asset_routes_serve_f11_files`).
- `ruff check` (изменённые модули + тест) → **All checks passed**.
- `var/paper_state.json`, исторические отчёты F9/F9b, append-only
  реестры — не изменялись.
