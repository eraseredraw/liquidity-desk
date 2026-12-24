# REPORT 2 — COMPLETE ARCHITECTURE MAP

**Полная версия с инвентарём по модулям, таблицей статусов и бенчмарками:**
[`docs/CURRENT_ARCHITECTURE_AUDIT.md`](../CURRENT_ARCHITECTURE_AUDIT.md) (2026-12-24,
HEAD `e220e11`; архитектура с тех пор не менялась — после него только docs-коммиты).

## Краткая карта (верифицирована AST-инвентаризацией, 90+ модулей)

```
data/providers.py ──→ data/thesis.py ──→ trading/strategy.py ──→ strategy_signal.signal_from_features()
        │                     │                    │
        │              analysis_context.py     core/trading_gates.py + risk_guard.py + sizing.py + costs.py
        │                     │                    │
        │                     ↓                    ↓
        │        llm/verdict+assistant+review   trading/paper_engine.py (paper-only, Risk Engine авторитетен)
        │                     │                    │
        │                     ↓                    ↓
        └────────→ research/setups_backtest + labs + research_lab + research_orchestrator
                              ↓
                    webui.py (FastAPI, 70+ маршрутов) → web/*.html
```

## Источники правды (single source of truth)

| Сущность | Авторитет | Проверка |
|---|---|---|
| Symbol universe/specs | `core/symbols.py` | `/api/symbols`, tests/test_symbols |
| Сигнал/геометрия | `strategy_signal.signal_from_features` | live+backtest+paper один контракт |
| Гейты | `core/trading_gates.py` | advice/sentinel/alerts/paper спрашивают его |
| Risk veto/sizing | `core/risk_guard.pre_trade_check` + `core/sizing.size_trade` | paper `validate_order` не может обойти |
| Издержки | `core/costs.py` (+ `LD_MEASURED_COSTS` путь) | gross/net раздельно, measured-флаг per-symbol |
| Paper state | `trading/paper_engine.py` | независимые ledgers, immutable snapshots |
| Research registry | `research_lab.py`/`research_orchestrator.py` | append-only JSONL, HOLDOUT reject |

## Найденные архитектурные проблемы (верифицированы в этой сессии)

1. **Циклическая зависимость providers↔strategy** — `providers.py:418`
   (lazy `from liquidity_desk.trading.strategy import fetch_candles_yahoo`
   внутри `fetch()`) и `strategy.py:186` (lazy `providers.fetch` внутри
   `fetch_candles`). Import-time цикла нет благодаря lazy, но это скрытое
   сцепление: провайдерный слой зависит от торгового. Зафиксировано как
   техдолг (fix — отдельный `fetch_candles_yahoo` вне strategy), не срочный.
2. **`web/tradingview.html` — осиротевший файл**: маршрут `/tv` возвращает
   `RedirectResponse("/", 307)` (`webui.py:485-488`), файл никем не
   обслуживается. Аналогично `web/dashboard.html` обслуживается через
   `/classic`, `web/legacy/dashboard.html` — не обслуживается вовсе.
3. `webui.py` монолит 2669 строк / 132 функций (split — P2, с contract-тестами).
4. `requirements.txt` не объявляет numpy/matplotlib (используются в
   `research/patterns.py`, `research/chart.py`, тестах).
