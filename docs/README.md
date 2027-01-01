# Устройство Liquidity Desk

Короткая карта продукта. Исторические отчёты и исследования удалены из репозитория; при
необходимости они восстанавливаются из git.

## Состав

- `liquidity_desk/desk/` — ядро продукта: `models.py`, `journal.py` (append-only журнал
  прогнозов), `grader.py` (грейдинг по свечам), `sync.py`, `accuracy.py` (точность и
  калибровка по правилам/сетам), `rulebook.py` (статусы правил), `ramp.py` (разгон лота),
  `context.py` (рыночный контекст и провайдеры), `honesty.py` (сводка проверки), `settings.py`,
  `backfill.py` (исторический бэкфилл сигналов).
- `liquidity_desk/desk_app.py` — FastAPI-приложение: `/api/desk/*`, статика SPA из `web/desk/`.
- `web/desk/` — SPA с семью экранами (`#/now`, `#/instrument/...`, `#/journal`, `#/trainer`,
  `#/check`, `#/risk`, `#/settings`), `web/vendor_lwc.js` — lightweight-charts.
- `liquidity_desk/trading/` — движок сигналов и стратегий (`strategy.py`, `d1_breakout.py`,
  `mtf_signals.py`, `paper_engine.py`, `chain.py`, `sentinel.py`, `alerts.py`,
  `telegram_alert.py`, `telegram_bot.py`).
- `liquidity_desk/data/` — провайдеры котировок и контекст (thesis, crypto_context,
  econ_calendar, market_calendar, bar_archive, providers).
- `liquidity_desk/core/` — общие модули: сессии, издержки, размер позиции, риск-гвард,
  символы, метрики, журналы, гейты, диагностика.
- `liquidity_desk/research/` и `liquidity_desk/llm/` — только модули, импортируемые живым
  кодом (m15-стратегии, паттерны, трендлайны, ассистент-прогноз и ревью).

## API

`/api/desk/health`, `/api/desk/now`, `/api/desk/instruments/{symbol}`, `/api/desk/signals`,
`/api/desk/accuracy`, `/api/desk/rulebook`, `/api/desk/validation` (алиас `honesty`),
`/api/desk/ramp`, `/api/desk/risk`, `/api/desk/settings`. Ошибки — JSON
`{"error": {"code", "message"}}`; при заданном `LD_API_TOKEN` — проверка Bearer-токена.

## Данные и проверка

- Журнал: `var/desk_predictions.jsonl` (путь переопределяется `LD_DESK_JOURNAL`).
- Кэш свечей и расчётов: `var/desk_cache/` (`LD_DESK_CACHE_DIR`).
- Настройки: `var/desk_settings.json` (`LD_DESK_SETTINGS`).
- Отчёты для экрана «Проверка»: `reports/d1_validation.json`, `reports/mtf_validation.json`;
  гейты и тезисы читают `reports/backtest_grid.json`; `advice` — `reports/backtest_stats.json`.
- Стоимость сделки: `config/costs.json` (пока допущение, `measured=false`).

## Ограничения

Бумажная торговля без брокера; прибыль не гарантируется; правило считается рабочим только
после накопленной выборки n и положительного net-edge после издержек; статусы rulebook
`probation`/`retired` и отрицательный edge запрещают торговлю.
