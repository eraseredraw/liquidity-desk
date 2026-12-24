# SYSTEM HEALTH REPORT

**Дата:** 2026-12-24  
**Статус:** работоспособная research/paper-платформа, но не production-ready и
не имеющая доказанной прибыльности. F9/F9b остаются NO-GO. Основные проблемы —
не аварийные баги, а расхождения документации, неполные архитектурные слои и
недоказанные издержки/исполнение.

## 1. Краткая оценка

- Полный `pytest -q`: **597 passed, 2 skipped, 1 failed** (`ruff check .` —
  clean). Известный fail — Windows CRLF/LF байт-сравнение
  `tests/test_ui_shell.py::test_asset_routes_serve_f11_files`; Node render 11/11
  OK. Это технический долг теста/asset line-endings, а не торгового ядра.
- Runtime paper-состояние пользователя (`var/paper_state.json`) сохранено;
  тесты изолируют через `tmp_path`.
- Живых ордеров, broker execution и платной инфраструктуры нет. Актуальный
  контур — детерминированный paper/research.

## 2. BROKEN / HIGH RISK

| Проблема | Классификация | Evidence |
|---|---|---|
| Gate/doc расхождение: `reports/backtest_grid.json` генерирован 2026-08-18 и показывает `holdout_ok=true` для GBPJPY, EURJPY, USDCHF; `trading_gates.DEFAULT_GATES` включает только GBPJPY, `sentinel_config.json` включает XAUUSD/GBPUSD/EURUSD/DAX через `symbol_gates`/override. | **HIGH RISK (consistency, not correctness)** | `trading_gates.py:28-38`, config/sentinel_config.json, reports/backtest_grid.json |
| Издержки не измерены: `config/costs.json` `_meta.measured=false`, `source=assumption`; F9/F9b/report verdicts explicitly `costs_measured=false`. | **HIGH RISK (capital protection)** | `config/costs.json`, F9/F9b reports |
| Paper fills только по закрытым H1-барам, SL/TP по high/low, при одновременном касании — SL первым; нет bid/ask/slippage/latency/swap/funding. | **HIGH RISK (realism)** | `paper_engine.py:492-537`, `paper_engine.py:553-559` |
| Backtest fills next-open, intrabar path неизвестен; консервативный SL-first снимает часть риска, но не делает execution реалистичным. | **HIGH RISK (research)** | `setups_backtest.py:46-65`, `:167-192` |
| Multi-user/venue risk: нет маржинальных/ликвидационных/фандинговых правил, нет broker/exchange config. | **MISSING/HIGH RISK for future live** | `risk_guard.py`, `sizing.py` |
| Сигналы и рекомендации AI (assistant forecast) содержат не откалиброванные эвристические вероятности. Калибровка есть, но в момент генерации поле не вероятностное по гарантии. | **HIGH RISK (interpretation)** | `assistant_forecast.py:66-91`, `assistant_forecast.py:197` |

Ни одна из этих проблем не означает, что система торует реальными деньгами;
paper-only boundary блокирует это.

## 3. PARTIALLY WORKING

1. **Unified market data metadata incomplete.** Провайдеры валидируют структуру
   и атрибутируют provider/source/fidelity, но не хранят receive timestamp,
   candle completion status, data freshness в каждом баре, abnormal jump,
   gap-aware completeness. `providers.py:110-163` закрывает только structural
   validation.
2. **Крипта/форекс не разделены адаптерами.** Crypto флаг есть в
   `symbols.py`, но funding/fees/open interest/contract specs отсутствуют.
3. **Paper trading modes incomplete.** Paper Trading работает; Backtest работает
   отдельно; Shadow Mode (наблюдение без виртуальных сделок) отсутствует.
4. **Lot Acceleration.** Отдельный paper счёт есть; E5b/E5c chain
   (`trading/chain.py`) остаётся candidate-only, не подключён к автолайфциклу.
5. **Signal lifecycle.** Есть status pending/opened/rejected/expired/missed в
   paper engine и tiers A-D в signals_log, но нет единого универсального
   signal registry с Candidate→Approved→Active→Completed для всех источников.
6. **Agent impact measurement.** Oracle (`llm/oracle.py`) и
   `calibration.py` измеряют качество прогнозов/советов, но нет preregistered
   A/B with/without individual agent.
7. **Research UI depth.** Phase 3 UI даёт Overview/Tasks/Hypotheses/Reports,
   но ручной запуск экспериментов только через CLI/API opt-in — безопасно, но
   менее удобно.
8. **Session breakdown отсутствует** в strategy diagnostics; торговые сессии
   есть как kill zones (`strategy.py:26-31`), но нет метрик по сессиям.

## 4. DUPLICATED

1. **UI pages/CDN/vendor.** `web/vendor_lwc.js` v4.2.3 используется `chart.html`
   и `desk.html`; `index.html` и `dashboard.html` тянут unpkg CDN. Same library,
   different delivery.
2. **Legacy UI.** `dashboard.html`, `dashboard.html` в `web/legacy/`, `desk.html`
   и `/classic` дублируют роли новых страниц.
3. **Journal records.** `core/journal.py` legacy CLI + `core/ui_journal.py`
   обслуживают разные журналы; терминологическая путаница в UI.
4. **mem_* memory helper.** Локальные реализации в
   `core/journal.py`, `llm/llm_review.py`, `llm/oracle.py`,
   `trading/advice.py`, `trading/signals_watch.py`.
5. **Signal/analysis paths.** `trade_signal.py` остаётся старым генератором
   отчёта/новостей и дублирует `strategy.py`/`strategy_signal.py` частично.
6. **Backtest engines.** `research/backtest.py`, `grid_backtest.py`,
   `setups_backtest.py`, `reversal_lab.py`, `trend_lab.py`,
   `reversion_lab.py`, `lock_grid.py`/`flip_lock.py` имеют близкую семантику,
   но не всегда общий adapter. Это не все нужно удалять: некоторые служат
   отдельным протоколам.

## 5. UNVERIFIED

1. **MT5 data export** parser существует, но реальный CSV/спецификации не
   поданы, поэтому не можно считать data quality доказанной.
2. **Measured costs** — не существует.
3. **Profitability** — не доказана; F9/F9b NO-GO.
4. **Instrument fidelity for GBPJPY/DAX under Kraken** — правильно
   помечено `none`, но нет другого free source; полнота данных остаётся
   ограниченной.
5. **Provider bar-open semantics** — консервативно предполагается, но не
   подтверждена для всех провайдеров.

## 6. PERFORMANCE / RELIABILITY

Measured evidence (детерминированные синтетические бары, Windows, Python 3.12):

- `_validate_candles` 1500 баров: **≈3.05 ms**.
- `classify_regime_detailed` 1500 баров: **≈10.54 ms**.
- `regime_transitions` window=120/step=100: **≈22.52 ms**.
- `reversal_lab.payoff` bos5 1500 bars/168 signals: **≈7.75 ms**.
- `setups_backtest.run_event_backtest` reversal 1500 bars: **≈1.99 s** —
  потенциально тяжёлый по мере роста данных и множественных зон.
- Полный pytest: **≈81 s**; Node render suite: **≈10.5 s**; ruff: <1 s.

Reliability: fail-closed provider validation, atomic writes, file locks
(verdict log), opt-in research/paper, audit registry. Blocking risks are not
live trading but long-running loops: sentinel/webui/alerts/bot run as
processes with file-based state and heartbeats.

## 7. Technical debt priorities

P0 — consistency and capital protection:
- Reconcile gates with current backtest_grid and document why overrides exist.
- Replace assumption costs with measured data before any future GO claim.

P1 — correctness and validation:
- Unified signal registry/lifecycle.
- Venue/risk spec layer (margin, leverage, fees, funding, liquidation buffer).
- Session/time-of-day breakdown.

P2 — architecture/UI:
- Chart adapter boundary and remove CDN duplication.
- Consolidate mem_* helpers and legacy journal/UI docs.
- Update README/SYSTEM_BRIEF to current architecture.

P3 — polish:
- Reduce backend monolith (`webui.py`) after behavioral coverage.
- Collapse obsolete UI pages only after redirect/contract preservation.
- Fix known CRLF/LF UI test baseline.
