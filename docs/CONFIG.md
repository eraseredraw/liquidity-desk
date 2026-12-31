# CONFIG (F17)

Конфигурация файловая. Секреты — только в untracked `config/data_source.json`
(шаблон — `config/data_source.json.example`); остальные файлы можно хранить в
git. Переменные окружения `TWELVEDATA_API_KEY` / `FINNHUB_API_KEY`
переопределяют одноимённые ключи из `data_source.json` (`providers.load_config`).

## 1. `config/data_source.json` (untracked)

```json
{
  "twelvedata_key": "YOUR_TWELVEDATA_API_KEY",
  "finnhub_key": "YOUR_FINNHUB_API_KEY",
  "telegram": { "token": "YOUR_BOT_TOKEN", "chat_id": 0 },
  "llm": { "NEUROAPI_API_KEY": "..." },
  "openrouter_key": ""
}
```

- `twelvedata_key` — сейчас заглушка (401); ключ передаётся заголовком
  `Authorization: apikey <key>`.
- `finnhub_key` — валиден на free-tier: `/quote`, рекомендации, earnings,
  news; свечи (`forex/candle`) на free-tier 403. Ключ передаётся заголовком
  `X-Finnhub-Token` (не в query).
- `telegram` — токен бота и chat_id для `telegram_alert.py`; можно вместо файла задать env `TELEGRAM_BOT_TOKEN` и `TELEGRAM_CHAT_ID` (env переопределяет файл). Без них D1-алерты пишутся в `var/alerts/outbox.log` (dry-run).
- `llm` / `openrouter_key` — роутеры для `llm/verdict.py` и `llm/llm_review.py`.

## 2. `config/costs.json`

```json
{
  "_meta": { "source": "assumption", "measured": false, "date": "2026-12-17" },
  "defaults": { "spread_pct": 0.0001, "commission_pct": 0.00005, "swap_pct_per_day": 0.00002 },
  "symbols": { "<SYM>": { "spread_pct": ..., "commission_pct": ..., "swap_pct_per_day": ... } }
}
```

- Читается `core/costs.py` (`load_costs`, `symbol_costs`, `cost_r`, `net_r`).
- `_meta.measured=false` → все расчёты помечаются как assumption.
- Разблокировка F1: реальный ключ TwelveData + экспорт спредов/комиссий/
  свопов MT5 → `measured=true`, пересчёт F9 и delta comparison.

## 3. `config/risk_guard.json`

| Ключ | Значение | Смысл |
|---|---|---|
| `max_week_dd_r` | −5.0 | недельная просадка в R, после — пауза |
| `corr_block` | 0.7 | блок коррелированных позиций |
| `max_risk_pct` / `min_risk_pct` | 2.0 / 0.5 | потолок/пол риска на сделку, % |
| `entry_score_min` | 60 | минимальный скор входа |
| `max_concurrent` | 2 | максимум одновременных позиций |
| `atr_pause_limit` | 2.5 | пауза при аномальной волатильности |
| `chain_max_depth` | 10 | E5c: максимум ног цепочки |
| `growth_cap` | 1.25 | E5c: предел роста лота |
| `chain_margin_reserve` | 0.25 | E5c: резерв маржи |
| `chain_brier_gate` | false | E5c: опциональный Brier-гейт (выкл.) |

Читается `core/sizing.py`, `core/risk_guard.py`, `trading/chain.py`.
Дефолты продублированы в коде (файла может не быть — не падаем).

## 4. `config/sentinel_config.json`

- `interval_min` (5), `zone_pct` (0.5), `zone_pct_atr_mult` (0.5),
  `symbols` — вселенная сентинела, `alerts_dir` (`var/alerts`),
  `observe_all` (true — все инструменты пишутся в архив).
- `symbol_gates`: `{SYM: {enabled, reason}}` — holdout-гейт
  (`core/trading_gates.py`). Сейчас `enabled=true` только GBPJPY;
  остальные — режим наблюдения с причиной.
- `m5`: `{enabled, min_rr, max_rr, min_tp_dist, dedup_h}` — подтверждение
  M5 BOS и RR-фильтр. С 31.12.2026 `enabled=false` по итогам offline-проверки
  (`docs/M5_SNIPER_RESEARCH.md`): 86 сделок avg -0.202R, OOS -0.279R, paper
  replay -0.496R; включать только после нового независимого теста.

## 5. `config/alerts_config.json`

Двухступенчатые алерты (`trading/alerts.py`):
`enabled`, `live_send` (false — не отправлять реально), `force`,
`break_enabled/break_band_atr/break_tp_atr/break_sl_atr`, `symbols`,
`pre_lead_min`, `settle_min`, `data_wait_min`, `tolerance_atr`, `poll_s`,
`plan_refresh_min`, `cooldown_min`, `max_pre_per_bar`, `min_prob_pct`,
`equity`, `risk_pct`. Файл в `.gitignore` (локальные значения по умолчанию
используются, если файла нет).

## 6. `config/atr_baseline.json`

`{SYM: baseline_atr}` — базовая волатильность для масштабирования риска
(ATR-скейлинг в алертах/сайзинге).

## 7. Единый источник инструментов

`liquidity_desk/core/symbols.py` — таблица `SYMBOLS` (10 инструментов:
yahoo, contract, quote, sl_buf, tp_buf, zone, hold, k, filter, currencies,
crypto). Производные: `YAHOO_SYMBOLS`, `SYMBOL_PARAMS`, `SYMBOL_SPECS`,
`SYMBOL_CURRENCIES`. Их реэкспортируют `strategy.py` и `econ_calendar.py`;
`/api/symbols` отдаёт таблицу целиком. `SPECS` в `web/desk_v2.html`
сверяется тестом `tests/test_symbols.py`.

## 8. Runtime и переменные окружения

| Переменная | По умолчанию | Смысл |
|---|---|---|
| `LD_GRADE_INTERVAL_S` | 300 | интервал авто-грейдинга вердиктов |
| `LD_API_TOKEN` | (пусто) | если задан — POST/PUT/PATCH/DELETE требуют заголовок `x-ld-token`; без токена запись только с localhost |
| `LD_UI_USER`, `LD_UI_PASS` | (пусто) | Basic Auth на весь UI/API (для публичного туннеля) |
| `LD_ALLOWED_ORIGINS` | (пусто) | дополнительный allowlist Origin через запятую (CSRF-guard) |
| `TWELVEDATA_API_KEY`, `FINNHUB_API_KEY` | из `data_source.json` | переопределение ключей |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | из `data_source.json` | токен/чат для Telegram-алертов; без них dry-run в `var/alerts/outbox.log` |

Runtime-состояние и кэши живут в `var/` (игнорируется git): `var/signals_log.json`,
`var/verdict_log.json`, `var/journal.json`, `var/agent_events.jsonl`,
`var/cache/`, `var/alerts/`, `var/alerts_state.json`.

## 9. Проверка

```bash
pytest -q tests/test_symbols.py tests/test_costs.py tests/test_sizing.py \
          tests/test_hedge_zero_risk.py tests/test_write_guard.py
```
