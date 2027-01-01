# Liquidity Desk

[![CI](https://github.com/eraseredraw/liquidity-desk/actions/workflows/ci.yml/badge.svg)](https://github.com/eraseredraw/liquidity-desk/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

Локальный интрадей-деск для ручной торговли и проверки сигналов на бумаге: один SPA с семью
экранами, журнал прогнозов с грейдингом по фактическим свечам, точность и калибровка по
сетапам, rulebook правил движения цены, разгон лота, тренажёр (bar replay) и форвард-блок.

> **Статус: бумажная торговля и исследовательская проверка.** Реальные ордера не
> отправляются, прибыль не гарантируется, измеренные издержки не подключены (стоимость
> берётся из допущения `config/costs.json`). Не инвестиционная рекомендация.

## Экраны

- **Сейчас** (`#/now`) — что происходит на рынке и какие сигналы активны; KPI форварда; профит в $ для лота 0.01 и 0.03.
- **Инструмент** (`#/instrument/<SYMBOL>`) — карточка: цена, уровни, зоны, контекст, график.
- **Журнал** (`#/journal`) — прогнозы сигналов и их статус (watching → armed → triggered → active → closed); профит в $ для лота 0.01 и 0.03 (у закрытых — реализовано, у открытых — потенциал у цели).
- **Анализ** (`#/scenarios`) — накопление 20:00–07:00 UTC, сценарии A/B/C с лимитом, SL, TP, R:R, вероятностью по аналогам и пересчётом риска/цели в $ для лота 0.01 и 0.03.
- **Тренажёр** (`#/trainer`) — виртуальная торговля на истории со скрытием будущих свечей.
- **Проверка** (`#/check`) — сводка честности: paper против бэктеста, точность/калибровка,
  rulebook, форвард, вердикт «можно / нельзя торговать».
- **Риск** (`#/risk`) — риск-лимиты, гейты по инструментам, разгон лота.
- **Настройки** (`#/settings`) — watchlist, риск-профиль, язык, тема.

## Запуск

```bash
python -m liquidity_desk.desk_app
```

Открыть `http://127.0.0.1:8000` (порт по умолчанию 8000). Переменные окружения:

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `LD_DESK_PORT` | `8000` | порт сервера |
| `LD_DESK_HOST` | `127.0.0.1` | адрес прослушивания |
| `LD_DESK_BG` | `1` | `0` — отключить фоновый sync/refresh |
| `LD_DESK_REFRESH_SEC` | `300` | период фонового обновления |
| `LD_DESK_NETWORK` | `1` | `0` — только кэш, без сети |
| `LD_DESK_ALERTS` | `1` | `0` — выключить Telegram-алерты форварда |
| `LD_DESK_FORWARD` | `1` | `0` — выключить фоновый форвард внутри `desk_app` |
| `LD_DESK_FORWARD_INTERVAL_SEC` | `300` | период фонового форварда, сек |
| `LD_DESK_EXPERIMENTS` | `var/desk_experiments.jsonl` | путь журнала paper-экспериментов |

Заполнить историю прогнозов из свечей (m15-стратегии + D1 breakout, с грейдингом по
фактическим барам):

```bash
python -m liquidity_desk.desk.backfill
python -m liquidity_desk.desk.backfill --offline   # только из локального кэша
```

Разовый sync/грейдинг без запуска сервера: `python -m liquidity_desk.desk_app --sync`.

## Форвардные paper-эксперименты (A/B)

Отдельный слой проверки двух кандидатов из исследования входов (HOME-26):
`exp_orb_wide_maker` (правило `orb_m15`, стоп ×3) и `exp_eqh_wide_maker`
(`equal_highs_lows_sweep`, стоп ×3) — вход лимитом (maker) на open следующего бара,
цель лимитом (maker), стоп маркетом (taker), издержки `maker_both_v1`
(0.5×commission + 0.5×spread + swap + slippage; для BTCUSD measured, для FX/XAU/DAX
assumption с `measured=false`). Пишутся в отдельный append-only журнал
`var/desk_experiments.jsonl` (lock `var/desk_experiments.lock`) и НЕ входят в
`/api/desk/signals`, `/api/desk/accuracy`, rulebook, Telegram-алерты и дайджест.
Сканирование вызывается из тика форварда (те же закрытые бары, next-open, единый
грейдер stop-first, дедуп по id, late-логика, уважение `LD_DESK_NETWORK`/offline).

```bash
python -m liquidity_desk.desk.experiments --report
python -m liquidity_desk.desk.experiments --tick --offline   # только из кэша
```

Отчёт (`GET /api/desk/lab/experiments` в «Лаборатории») показывает по каждому
варианту `n`, `open`, `closed`, `hit`, `avg_r_net`, `total_r`, издержки и сравнение
с базовым правилом в форвард-журнале; при `n<30` — пометка «эксперимент, выборка
мала». Эксперименты — paper A/B, не сигналы к торговле.

## Форвард: фильтры и очистка

Форвард (и слой экспериментов) применяет тот же фильтр вырожденных сигналов, что и
backfill: `risk/entry < 0.05%` или `cost_r` (core/costs, days=0) `> 0.5R` — сигнал не
создаётся и не алертится. Поздние сигналы (`now - close бара > tf`), истёкшие
(`expires_at_utc <= now`) и устаревшие закрытые бары (рынок закрыт/провайдер отдал
старый бар) пропускаются; причины считаются в `skipped_reasons` результата тика.

Очистка уже записанных ошибочных forward-сигналов (late 15m, expired, cost_r>0.5R,
risk<0.05%) и соответствующих записей `alerts` в `var/desk_forward.json`; backtest-
строки и валидные forward-сигналы не трогаются, перед записью делается резервная
копия:

```bash
python -m liquidity_desk.desk.forward --prune-invalid --dry-run
python -m liquidity_desk.desk.forward --prune-invalid
```

## Эксплуатация (автозапуск, watchdog, бэкап, бэкфилл)

Скрипты лежат в `ops/` (подробно — [ops/README.md](ops/README.md)):

- `ops/run_desk.sh` — запуск `desk_app` из checkout (лог `var/desk_app.log`, pid `var/desk_app.pid`);
- `ops/watchdog.sh` — проверка `/api/desk/health`, перезапуск после 3 неудач подряд или смерти процесса;
- `ops/backup_journal.sh` — ежедневный gzip-бэкап журнала, состояния forward/replay и `config/costs*.json` в `var/backups/<дата>/` (14 дней, без секретов);
- `ops/backfill_weekly.sh` — недельный `python -m liquidity_desk.desk.backfill` с логом `var/logs/backfill.log` и копией журнала перед прогоном;
- `ops/scheduler_loop.sh` + `ops/scheduler.py` — fallback-планировщик без systemd и cron: watchdog каждый тик, бэкап после `LD_BACKUP_AT_UTC` (03:15 UTC), бэкфилл по воскресеньям после `LD_BACKFILL_AT_UTC` (04:30 UTC) с догоном ≥7 дней; состояние `var/ops_schedule.json`, лог `var/logs/ops_scheduler.log`.
- `ops/install.sh` — `status` / `print` (инструкции) / `install` / `uninstall`: systemd-юниты `ops/liquidity-desk*.service|timer` либо fallback-планировщик через `nohup`, если systemd недоступен.

```bash
ops/install.sh status   # что где и что сейчас работает
ops/install.sh          # инструкции по включению
```

## Telegram-алерты

Форвард отправляет сообщение при появлении нового сигнала (`source != "backtest"`,
статус `triggered`/`active`) и follow-up при его закрытии (`tp`/`sl`/`timeout`/`invalidated`).
Повторные тики не дублируют сообщения; `message_id` хранится в `var/desk_forward.json`
(`alerts`). Backtest-сигналы не отправляются никогда.

Токен и chat_id берутся из `config/data_source.json` (`telegram.token`, `telegram.chat_id`)
или переменных `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID`. Если креды не настроены, работает
dry-run: текст пишется в `var/alerts/outbox.log`, запросы в сеть не уходят. Выключатель:
`LD_DESK_ALERTS=0`.

Проверка транспорта без ожидания тика:

```bash
python -m liquidity_desk.desk_app --notify-test
```

Команда печатает JSON (`mode: sent|dry_run`, `message_id`) и возвращает код 1, если
отправка не удалась.

## Тесты и проверка

```bash
python -m pytest -q -m 'not slow' -p no:cacheprovider
for f in tests/*.mjs; do node "$f"; done
ruff check .
```

## Данные

Всё состояние и кэш — в `var/` (не коммитится, кроме `.gitkeep`):

- `var/desk_predictions.jsonl` — append-only журнал прогнозов;
- `var/desk_experiments.jsonl` — отдельный append-only журнал paper-экспериментов (A/B);
- `var/desk_settings.json` — настройки деска;
- `var/desk_cache/` — кэш свечей и производных расчётов;
- `var/paper_state.json`, `var/d1_signals.json`, `var/mtf_signals.json` — источники для
  sync и проверки, если существуют.

Конфиги — в `config/` (`costs.json`, `risk_guard.json`, `sentinel_config.json`,
`atr_baseline.json`, `market_calendar.json`, `assistant_identity.json`). Секреты
(`config/data_source.json`) в репозиторий не входят. Отчёты, которые читает проверка:
`reports/d1_validation.json`, `reports/mtf_validation.json`, `reports/backtest_grid.json`,
`reports/backtest_stats.json`.

## Ограничения

- Только бумажная торговля и анализ: брокер не подключён, ордера в реальный рынок не уходят.
- Сигналы — проверяемые гипотезы, а не гарантия прибыли; точность и калибровка зависят от
  накопленной выборки (после пустого `var/` сначала нужен backfill).
- Издержки — допущение (`costs_measured=false`), пока нет измеренных данных.
- Правила со статусом `probation`/`retired` и отрицательным edge торговать нельзя.

Подробнее об устройстве — [docs/README.md](docs/README.md).
