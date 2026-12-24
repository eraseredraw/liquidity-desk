# CURRENT ARCHITECTURE AUDIT

**Дата:** 2026-12-24  
**Метод:** Phase A/B Master System Audit: inventory репозитория, AST-инвентарь
модулей, API/маршрутов, конфигов, тестов, отчётов, UI-страниц и замеры на
детерминированных синтетических данных. Сетевых запросов к рынку не делалось;
бюджет `$0`. HEAD `e220e11`, ветка `main`.

## 1. Текущая архитектура

Фактическая архитектура ближе к target-модели, чем к старому описанию в
`README.md`/`docs/SYSTEM_BRIEF.md`, но ещё не консолидирована в единый
authoritative слой:

```
data/providers.py → data/thesis.py → trading/strategy.py → strategy_signal.signal_from_features()
        ↓
core/trading_gates.py + core/risk_guard.py + core/sizing.py + core/costs.py
        ↓
trading/alerts.py, sentinel.py, agent_loop.py, llm/* (advisory)
        ↓
trading/paper_engine.py (paper-only) + journal/verdict_log/signals_log
        ↓
research/* (backtest, labs, research_lab, research_orchestrator)
        ↓
webui.py (FastAPI) + web/* (HTML/JS)
```

Ключевые точки правды:

- **Symbol universe / specs** — `liquidity_desk/core/symbols.py:28` (10
  инструментов, contract/quote/stop-buffer/params). `/api/symbols` его экспортирует.
- **Сигнал** — `trading/strategy_signal.py:7` `signal_from_features()`;
  `trading/strategy.py:325` `analyze_symbol()` собирает фичи; Phase 2
  `strategy_intelligence.build_signal` добавляет reproducible snapshot.
- **Гейты** — `core/trading_gates.py:68` читает `sentinel_config.json` и
  переопределяет `DEFAULT_GATES` (`holdout_ok`, `observe_all`, override).
- **Risk Engine** — `core/risk_guard.py:119` `pre_trade_check()` +
  `core/sizing.py:213` `size_trade()`; paper-движок не может обойти его
  (`trading/paper_engine.py:327`).
- **Провайдеры** — `data/providers.py:334` `fetch()` цепочкой
  TwelveData → Finnhub → Yahoo → Kraken с `_validate_candles()`, source
  attribution, instrument fidelity и TTL failure cache.
- **Persistence** — файловые JSON/JSONL/MD в ignored `var/` + tracked
  artifacts в `reports/`; БД нет, зависимость от внешней инфраструктуры
  отсутствует.

## 2. Инвентарь модулей и статусы

Классификация: `WORKING` — есть код и тесты; `PARTIALLY WORKING` — реализовано,
но incomplete/ограничено; `BROKEN`, `DUPLICATED`, `UNVERIFIED`, `MISSING`,
`HIGH RISK`.

| Область | Модули | Статус | Обоснование |
|---|---|---|---|
| Провайдеры и валидация свечей | `data/providers.py`, `tests/test_provider_validation.py` | **WORKING** | structural validation OHLC/timezone/duplicates/geometry, fail-closed; нет полного market-state model |
| Market aggregation / thesis | `data/thesis.py`, `analysis_context.py`, tests | **WORKING** | сбор среза, quality, validation table; Yahoo/Kraken ограничения видны |
| Symbol/venue specs | `core/symbols.py`, `webui.py /api/symbols` | **WORKING** | единый 10-инструментный контракт; но нет margin/leverage/fee/venue specs |
| Signal engine | `strategy.py`, `strategy_signal.py`, `signals_log.py`, `strategy_intelligence.py` | **WORKING** | один детерминированный вход, tiers, honest WR verdict; нет единого полноценного lifecycle-объекта |
| Strategy intelligence | `strategy_intelligence.py`, `strategy_research.py` | **WORKING** | build_signal, diagnostics, compare, 10-режимов, degradation, exposure, governance, tests |
| Risk / sizing | `risk_guard.py`, `sizing.py`, `trading_gates.py`, tests | **WORKING / PARTIALLY WORKING** | детерминированные вето и Kelly/anti-martingale; нет margin/liquidation/funding/venue rules и multi-user config |
| Paper Engine v2 | `paper_engine.py`, `paper_trading.py`, tests | **WORKING / DUPLICATED** | честный paper lifecycle, два независимых счёта, opt-in auto; `paper_trading.py` остаётся unwired candidate |
| Backtest core | `setups.py`, `setups_backtest.py`, `research/backtest.py`, `grid_backtest.py` | **WORKING** | закрытые бары, next-open fill, SL-before-TP, walk-forward/bootstrap; издержки assumption |
| Validation F9/F9b | `validation_f9.py`, `validation_f9b.py`, reports | **WORKING / NO-GO** | 0 GO cells, H70 rejected, lookahead/survivorship passed; никакая валидация не даёт права заявить прибыльность |
| Research Lab Phase 3 | `research/research_lab.py`, `research_orchestrator.py`, CLI/UI/tests | **WORKING** | reproducible run_id, splits, Holm, control/experimental, append-only registry, opt-in cycle |
| AI advisory | `llm/verdict.py`, `llm/llm_review.py`, `assistant_forecast.py`, `verdict_review.py`, `llm/oracle.py` | **PARTIALLY WORKING** | advisory-only, honest skip; вероятности assistant forecast — эвристика; agent impact A/B отсутствует |
| Deterministic agents | `agent_loop.py`, `strategy_registry.py`, `setups.py`, `m5_sniper.py`, `ny_open.py` | **WORKING** | routing/planner/trace; фоновый sentinel существует |
| Journal / verdict archive | `core/journal.py`, `ui_journal.py`, `verdict_log.py`, `signals_log.py` | **WORKING / PARTIALLY WORKING** | append/grade/locking; `journal.py` legacy CLI дублирует `ui_journal.py`; отдельные mem_* копии |
| Alerts / Telegram | `alerts.py`, `telegram_alert.py`, `telegram_bot.py` | **WORKING** | двухэтапные алерты, bot; зависит от внешних конфигов и ключей |
| WebUI backend | `webui.py` | **WORKING / PARTIALLY WORKING** | 130+ маршрутов, write guard, health; монолитный 2669-line файл |
| UI | `web/desk_v2.html`, `screen`, `chart`, `paper`, `research`, `strategy`, `oracle`, legacy pages | **WORKING / DUPLICATED** | shared shell/tokens/components; есть legacy/dashboard, `/desk`, `/classic`, `/tv` и старые страницы |
| TradingView chart | `web/vendor_lwc.js`, `chart.html`, `desk.html`, `dashboard.html` | **PARTIALLY WORKING** | Lightweight Charts работает; внешние unpkg-зависимости, нет adapter boundary |
| MT5 import | `data/import_mt5.py`, `docs/MT5_EXPORT_GUIDE.md` | **UNVERIFIED** | parser есть, но реальные MT5 данные не поставлены |
| Crypto/Forex separation | `crypto_context.py`, `symbols.py`, providers | **PARTIALLY WORKING** | crypto флаг/контекст есть; нет отдельного venue adapter и funding/fees |
| Tests | 73 pytest-файла, 600 collected, 11 Node render tests | **WORKING** | 597 passed, 2 skipped, 1 known CRLF/LF UI failure; 11/11 Node OK |
| Docs | 50+ файлов | **DUPLICATED / PARTIALLY WORKING** | много session reports; `README.md` и `SYSTEM_BRIEF.md` отстали от кода |
| Database/persistence layer | нет БД | **MISSING / intentional** | файловая persistence достаточна для текущей scale, но lacks generic canonical store |
| Shadow mode | нет отдельного режима | **MISSING** | paper есть, но нет real-time observation-only ledger |
| Multi-user/account config | нет | **MISSING** | risk_guard/sizing работают per-call, но нет профильной multi-user архитектуры |
| Broker execution | нет | **MISSING / intentional** | запрещено scope'ом; не отсутствует как баг |

## 3. API и UI

`webui.py` содержит 132 top-level функции и 70+ HTTP маршрутов: market/thesis/
verdict/ledger/pyramid/calibration/paper/strategy/research/health. Новые Phase 2
API: `/api/strategy/regime/detailed`, `/api/strategy/research`,
`/api/strategy/degradation|quality|exposure|governance`, `/strategy`.
Phase 3 API: `/api/research/results|overview|control`, `/research`.

UI-страницы: `/` (`desk_v2.html`), `/screen`, `/chart`, `/zones-map`, `/heat`,
`/reversals`, `/breakouts`, `/pipeline`, `/llm-review`, `/oracle`, `/paper`,
`/strategy`, `/research`, `/reviews`, `/faq`, `/classic`, `/tv`, plus legacy
`dashboard.html`. Shared shell (`shell.js`, `strip.js`, tokens/components CSS)
снижает дублирование, но не все страницы включены в `shell.js` nav contract:
`/strategy` и `/research` доступны через ссылки `/paper`/`/research`, а не из
верхнего меню.

## 4. Зависимости и runtime

- `requirements.txt`: `pandas>=2.0`, `requests>=2.31`, `fastapi>=0.110`,
  `uvicorn>=0.29`.
- Код также импортирует `numpy` и `matplotlib` в
  `research/patterns.py`, `research/chart.py` и `tests/test_fault_injection.py`,
  но они не объявлены в `requirements.txt` (транзитивно часто появляются через
  pandas/визуализацию, но контракт неявный).
- `mempalace` — опциональный внешний memory-package; импорт защищён
  (`core/journal.py:100`, `llm/llm_review.py:86`, `llm/oracle.py:48`) и при
  отсутствии не ломает торговый путь, но присутствует в 5 модулях.
- External vendor: TradingView Lightweight Charts v4.2.3 в
  `web/vendor_lwc.js`; `web/index.html` и `web/dashboard.html` также тянут
  CDN unpkg.
- Runtime state in `var/`: paper_state, signals_log, thesis_cache,
  verdict_journal, caches; tracked reports in `reports/`.

## 5. Проверки

- Полный `pytest -q` → **597 passed, 2 skipped, 1 failed**; единственный fail —
  известный несвязанный Windows CRLF/LF UI-asset байт-compare
  (`tests/test_ui_shell.py::test_asset_routes_serve_f11_files`).
- `pytest --collect-only` → **600 tests**.
- `ruff check .` → **All checks passed**.
- Node render tests: 11/11 OK (`tests/*.mjs`).
- Synthetic benchmarks: `_validate_candles` 1500 баров ≈ 3.0 ms;
  `classify_regime_detailed` ≈ 10.5 ms; `regime_transitions` step100 ≈ 22.5 ms;
  `reversal_lab.payoff` ≈ 7.7 ms; `setups_backtest.run_event_backtest` ≈
  1.99 s (самое тяжёлое чистое ядро). Полный pytest ≈ 81 s.
