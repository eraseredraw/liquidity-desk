# Наблюдаемость долгих CLI-прогонов

Стандарт для `desk.backfill`, `desk.hypotheses run`, `desk.forward --tick/--loop`.
Реализация — `liquidity_desk/core/progress.py` (только stdlib, без торговой логики).

## Что пишется в лог

Прогресс и heartbeat идут в **stderr** (stdout остаётся чистым для JSON-результата),
каждая строка немедленно сбрасывается (`flush`). Дополнительно можно дублировать
строки в файл через `LD_PROGRESS_LOG=/path/to/file.log` (append + flush).

```
2027-01-02T10:00:00Z [PROGRESS] backfill step=backfill BTCUSD:15m done=1/20 elapsed=12.3s eta=233.7s
2027-01-02T10:00:30Z [HEARTBEAT] alive, step=backfill XAUUSD:15m, elapsed=42.3s
2027-01-02T10:04:00Z [PROGRESS] backfill step=done done=20/20 elapsed=240.1s eta=0.0s
```

- `[PROGRESS]` — имя прогона, текущий шаг, `done=k/n`, `elapsed`, `eta` (оценка по
  средней скорости шагов; `—` если `total` неизвестен или сделано 0 шагов).
- `[HEARTBEAT]` — фоновый daemon-поток пишет строку каждые
  `LD_PROGRESS_HEARTBEAT_SEC` секунд (по умолчанию 30), даже если текущий шаг
  завис в сети или расчёте. `0` отключает heartbeat-поток.
- При жёстком таймауте — `[TIMEOUT] <label>: жёсткий таймаут N с`, JSON
  `{"error": "timeout", "message": ...}` в stdout и код выхода `124`.

## Жёсткий таймаут цикла

`hard_timeout(seconds, label=...)` использует `signal.setitimer(ITIMER_REAL)` /
`SIGALRM` (POSIX, main thread) и бросает `CycleTimeout`. В фоновом потоке или без
`SIGALRM` — no-op: там границу держат таймауты сетевых запросов и heartbeat.

| CLI | По умолчанию | Env (приоритетнее общего) | CLI-флаг |
|---|---|---|---|
| `python -m liquidity_desk.desk.backfill` | 1800 с | `LD_BACKFILL_TIMEOUT_SEC` | `--timeout` |
| `python -m liquidity_desk.desk.hypotheses run` | 1800 с | `LD_HYPOTHESES_TIMEOUT_SEC` | `--timeout` |
| `python -m liquidity_desk.desk.forward --tick/--loop` | 180 с на тик | `LD_FORWARD_TICK_TIMEOUT_SEC` | `--timeout` |

Общий override для всех — `LD_RUN_TIMEOUT_SEC`. Приоритет:
`--timeout` > env конкретного скрипта > `LD_RUN_TIMEOUT_SEC` > default.
Для `--loop` таймаут действует на каждый цикл: зависший тик прерывается, ошибка
пишется в лог, следующий цикл стартует после `sleep(interval)`.

## Таймаут на сетевой запрос

Каждый HTTP-вызов в `liquidity_desk/` обязан передавать `timeout=` — это
проверяет тест `tests/test_progress.py::test_every_requests_call_has_explicit_timeout`
(AST-скан всех `requests.get/post/put/patch/delete/head/request`).

`http_timeout(default)` из `core/progress.py` читает `LD_HTTP_TIMEOUT_SEC`
(по умолчанию — значение по месту вызова) и подключён в:
`data/providers.py` (Yahoo/TwelveData/Finnhub/Kraken/Binance),
`desk/hypothesis_data.py` (бары/фандинг), `data/econ_calendar.py`,
`trading/telegram_alert.py`. Остальные вызовы (`thesis`, `fxssi`, `trade_signal`,
`last_price_fallback`, `llm/verdict`, `crypto_context`) имеют явные таймауты.

Примеры:

```bash
LD_HTTP_TIMEOUT_SEC=8 LD_PROGRESS_HEARTBEAT_SEC=15 \
  python -m liquidity_desk.desk.backfill --offline --timeout 600
python -m liquidity_desk.desk.hypotheses run --offline --timeout 900
python -m liquidity_desk.desk.forward --tick --offline --timeout 60
```

## Telegram-алерты и причины пропуска

`desk/notify.py` пишет в `state["alerts"]` (persisted в `desk_forward.json`)
источник правды по дедупу/cooldown и причинам пропуска (`suppressed_reasons`
в результате `process_signals`/`tick`):

- дедуп по `id` сигнала — один алерт на появление + один follow-up при закрытии;
- cooldown по `(symbol, rule_id, direction, tf)` — по умолчанию 1800 с,
  `LD_DESK_ALERT_COOLDOWN_SEC` (0 отключает);
- news-veto — `econ_calendar.check_news_veto(symbol, window_minutes=120)` для
  новых входов (high-impact событие в окне 120 мин до или <15 мин после);
  при `LD_DESK_NETWORK=0` используется только дисковый кэш календаря;
- правило не `active` (probation/retired/unknown) — как раньше.

Сообщение нового сигнала — полный план: инструмент/ТФ/направление, правило и его
`rule_id`, вход, стоп/инвалидация, цели и R:R, `cost_r` (measured/assumption),
ожидаемый net R, безубыточный WR, причина (rule_summary/mechanism/факты),
уверенность (`strength`, если есть), время сигнала/обнаружения/истечения,
статистика сетапа, статус правила и выборка.
