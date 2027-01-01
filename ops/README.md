# Эксплуатация liquidity-desk

Скрипты делают продукт живучим на устройстве, которое периодически уходит в offline и
перезагружается: автозапуск и перезапуск `desk_app`, бэкап журнала, недельный бэкфилл.
Все скрипты ищут checkout относительно своего расположения (`ops/..`), пути можно
переопределить через env. Продакшн-процесс на другом порту/checkout не затрагивается:
процесс считается «своим», только если у него совпадают `cwd` checkout, модуль
`liquidity_desk.desk_app` и порт (`LD_DESK_PORT`).

## Что где

| Файл | Назначение |
|---|---|
| `ops/run_desk.sh` | запуск `desk_app` на `LD_DESK_PORT` (по умолчанию 8000) из checkout: venv `~/.capy/work/ld-venv/bin/python`, лог `var/desk_app.log`, pid `var/desk_app.pid`. Повторный запуск при живом процессе — no-op. `LD_DESK_FOREGROUND=1` — работать в текущем процессе (для systemd). |
| `ops/watchdog.sh` | проверяет `/api/desk/health` (`curl -m 5`): процесс мёртв или health не отвечает `LD_WATCHDOG_FAILS` проверок подряд (по умолчанию 3) → перезапуск. Lock `var/watchdog.lock` против параллельных запусков; состояние счётчика — `var/watchdog.state`; лог — `var/logs/watchdog.log`. |
| `ops/watchdog_loop.sh` | ручная петля только для watchdog: каждые `LD_WATCHDOG_INTERVAL_SEC` (120 с) вызывает `watchdog.sh`; pid — `var/watchdog_loop.pid`. Для fallback-режима без systemd используется `scheduler_loop.sh`. |
| `ops/scheduler.py` | слот-логика планировщика (stdlib): `tick` запускает `watchdog.sh` каждый тик, `backup_journal.sh` раз в сутки после `LD_BACKUP_AT_UTC` (03:15 UTC), `backfill_weekly.sh` по воскресеньям после `LD_BACKFILL_AT_UTC` (04:30 UTC), если на этой ISO-неделе ещё не было успеха; плюс догон, если с прошлого бэкфилла прошло ≥7 дней (если бэкфилл ещё ни разу не делался — ждёт воскресный слот). После ошибки повтор не чаще `LD_SCHEDULER_RETRY_SEC` (1800 с). Состояние — `var/ops_schedule.json` (атомарно: tmp + rename), CLI `python ops/scheduler.py tick [--now ISO] [--dry-run]`. |
| `ops/scheduler_loop.sh` | fallback-планировщик для устройств без systemd и cron: каждые `LD_SCHEDULER_INTERVAL_SEC` (по умолчанию `LD_WATCHDOG_INTERVAL_SEC`=120 с) вызывает `ops/scheduler.py tick`; лог `var/logs/ops_scheduler.log`, pid `var/scheduler_loop.pid`. Ошибки логируются, петля не падает; слоты не дублируются (lock-файлы у `backup_journal.sh`/`backfill_weekly.sh` остаются второй линией защиты). |
| `ops/backup_journal.sh` | ежедневный бэкап в `var/backups/<YYYY-MM-DD>/`: `desk_predictions.jsonl`, `desk_forward*.json`, `desk_replay*.json*`, `desk_settings.json`, `config/costs*.json` (gzip, атомарная публикация). Хранит 14 дней (`LD_BACKUP_KEEP_DAYS`). Секреты (`config/data_source.json`, `alerts_config.json`) не копируются; отсутствие файлов не ошибка. |
| `ops/backfill_weekly.sh` | прогон `python -m liquidity_desk.desk.backfill` с логом `var/logs/backfill.log`; перед прогоном кладёт gzip-копию текущего журнала в `var/backups/pre_backfill/` (сам backfill пишет append-only и копий не делает), lock `var/backfill.lock`. |
| `ops/install.sh` | `status` / `print` (инструкции, по умолчанию) / `install` / `uninstall`. Определяет systemd по `/run/systemd/system` и `systemctl is-system-running`; без systemd запускает `scheduler_loop.sh` (заменяя старую `watchdog_loop.sh`, если она работает), `status` показывает планировщик и состояние слотов, `uninstall` останавливает планировщик и старую watchdog-петлю. |
| `ops/lib.sh` | общие функции (пути, проверка «нашего» pid, остановка). |
| `ops/liquidity-desk.service` | systemd-юнит `desk_app`: `Restart=always`, `RestartSec=5`, `WorkingDirectory`, `ExecStart=.../ops/run_desk.sh`, `LD_DESK_FOREGROUND=1`. |
| `ops/liquidity-desk-watchdog.timer` + `.service` | watchdog каждые 2 минуты. |
| `ops/liquidity-desk-backup.timer` + `.service` | бэкап ежедневно в 03:15 (Persistent=true). |
| `ops/liquidity-desk-backfill.timer` + `.service` | бэкфилл еженедельно по воскресеньям в 04:30 (Persistent=true). |

Юниты содержат путь устройства по умолчанию `/root/capy/eraseredraw/liquidity-desk`;
`ops/install.sh install` подставляет фактический checkout и порт.

## Переменные окружения

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `LD_REPO_ROOT` | `ops/..` | корень checkout |
| `LD_VAR_DIR` | `$ROOT/var` | каталог состояния/логов/бэкапов; скрипты экспортируют от него `LD_DESK_JOURNAL`, `LD_DESK_SETTINGS`, `LD_DESK_FORWARD_STATE`, `LD_DESK_FORWARD_DAILY`, `LD_DESK_REPLAY`, `LD_DESK_REPLAY_JOURNAL`, `LD_DESK_CACHE_DIR`, `LD_DESK_BACKFILL_CACHE` и пути sync |
| `LD_PYTHON` | `~/.capy/work/ld-venv/bin/python` | интерпретатор (fallback — `python3`) |
| `LD_DESK_PORT` | `8000` | порт `desk_app` и health-проверки |
| `LD_DESK_HOST` | `127.0.0.1` | адрес прослушивания |
| `LD_DESK_FORWARD` | `1` | фоновый форвард внутри `desk_app` (`0` — выключить) |
| `LD_DESK_FORWARD_INTERVAL_SEC` | `300` | период форварда |
| `LD_DESK_ALERTS` | `1` | Telegram-алерты (`0` — выключить) |
| `LD_WATCHDOG_FAILS` | `3` | сколько неудачных health-проверок подряд до перезапуска |
| `LD_WATCHDOG_INTERVAL_SEC` | `120` | период fallback-петли (`watchdog_loop.sh` и `scheduler_loop.sh` по умолчанию) |
| `LD_SCHEDULER_INTERVAL_SEC` | `LD_WATCHDOG_INTERVAL_SEC` | период тика `scheduler_loop.sh` |
| `LD_BACKUP_AT_UTC` | `03:15` | время суточного бэкапа (UTC, `HH:MM`) |
| `LD_BACKFILL_AT_UTC` | `04:30` | время воскресного бэкфилла (UTC, `HH:MM`) |
| `LD_SCHEDULER_RETRY_SEC` | `1800` | пауза перед повтором после ошибки бэкапа/бэкфилла |
| `LD_SCHEDULER_STATE` | `$LD_VAR_DIR/ops_schedule.json` | файл состояния слотов |
| `LD_SCHEDULER_LOG` | `$LD_VAR_DIR/logs/ops_scheduler.log` | лог планировщика |
| `LD_WATCHDOG_HEALTH_URL` | `http://127.0.0.1:$LD_DESK_PORT/api/desk/health` | URL health |
| `LD_BACKUP_KEEP_DAYS` | `14` | сколько дней хранить бэкапы |
| `LD_PRE_BACKFILL_KEEP_DAYS` | `30` | сколько дней хранить копии журнала перед бэкфиллом |

## Включение

Проверить состояние (ничего не меняет):

```bash
ops/install.sh status
```

### Если systemd доступен

```bash
sudo ops/install.sh install
# вручную:
sudo cp ops/liquidity-desk*.service ops/liquidity-desk*.timer /etc/systemd/system/
sudo sed -i "s|/root/capy/eraseredraw/liquidity-desk|$PWD|g" /etc/systemd/system/liquidity-desk*.service /etc/systemd/system/liquidity-desk*.timer
sudo systemctl daemon-reload
sudo systemctl enable --now liquidity-desk.service liquidity-desk-watchdog.timer liquidity-desk-backup.timer liquidity-desk-backfill.timer
```

Если `desk_app` на :8000 уже запущен вручную, сначала остановите его: сервис займёт порт
сам (`Restart=always` будет перезапускаться, пока порт занят).

### Если systemd недоступен (текущее устройство)

`ops/install.sh install` запустит fallback-планировщик `scheduler_loop.sh` через
`setsid nohup` с логом в `var/logs/ops_scheduler.log` (если работала старая
`watchdog_loop.sh` — остановит её и заменит планировщиком). Один процесс закрывает
watchdog, бэкап и бэкфилл — cron не нужен.

Вручную:

```bash
setsid nohup ops/scheduler_loop.sh >> var/logs/ops_scheduler.log 2>&1 < /dev/null &
```

Слоты планировщика (`var/ops_schedule.json`):

- `watchdog.sh` — каждый тик (120 с);
- `backup_journal.sh` — раз в сутки после `LD_BACKUP_AT_UTC` (03:15 UTC), если
  `last_backup_date` ещё не сегодня; если слот сегодня уже прошёл и бэкапа не было,
  он выполнится в ближайший тик;
- `backfill_weekly.sh` — по воскресеньям после `LD_BACKFILL_AT_UTC` (04:30 UTC), если
  на этой ISO-неделе (`last_backfill_week`) ещё не было успеха; плюс догон: если с
  прошлого успешного бэкфилла прошло ≥7 дней (пропущенное воскресенье), запуск в
  ближайший тик. Если бэкфилл ещё ни разу не делался, ждём воскресный слот;
- после ошибки действия повтор не чаще `LD_SCHEDULER_RETRY_SEC` (30 мин), ошибка
  пишется в `var/logs/ops_scheduler.log`; повторный тик в том же слоте не дублирует
  запуск. Lock-файлы `backup_journal.sh`/`backfill_weekly.sh` остаются второй линией
  защиты от параллельного запуска.

`watchdog_loop.sh` остаётся рабочим для ручного запуска одного watchdog (без
бэкапа/бэкфилла).

## Проверка

```bash
ops/install.sh status                          # systemd/health/pid/планировщик/слоты
curl -m 5 -fsS http://127.0.0.1:8000/api/desk/health
ops/watchdog.sh                                # разовый прогон; при живом health ничего не меняет
python3 ops/scheduler.py tick --dry-run        # что планировщик сделал бы сейчас
cat var/ops_schedule.json                      # last_backup_date / last_backfill_week
tail -n 50 var/logs/ops_scheduler.log
tail -n 50 var/logs/watchdog.log
tail -n 50 var/logs/backup.log
tail -n 50 var/logs/backfill.log
ls -la var/backups/ var/backups/pre_backfill/
```

Безопасная проверка на другом порту и отдельном `var` (не трогает продакшн):

```bash
LD_DESK_PORT=8010 LD_VAR_DIR=/tmp/ld-var LD_DESK_ALERTS=0 LD_DESK_BG=0 LD_DESK_NETWORK=0 \
  ops/run_desk.sh
curl -m 5 -fsS http://127.0.0.1:8010/api/desk/health
LD_DESK_PORT=8010 LD_VAR_DIR=/tmp/ld-var ops/watchdog.sh
LD_DESK_PORT=8010 LD_VAR_DIR=/tmp/ld-var ops/install.sh status
# остановить только свой процесс (pid из /tmp/ld-var/desk_app.pid):
kill "$(cat /tmp/ld-var/desk_app.pid)"
```

## Выключение

```bash
ops/install.sh uninstall
# или вручную:
sudo systemctl disable --now liquidity-desk-watchdog.timer liquidity-desk-backup.timer liquidity-desk-backfill.timer liquidity-desk.service
kill "$(cat var/scheduler_loop.pid)"   # и, если запускали, var/watchdog_loop.pid
```

`uninstall` не останавливает сам `desk_app`, если он запущен вне systemd.

## Ручные прогоны

```bash
ops/backup_journal.sh
ops/backfill_weekly.sh --offline
python3 ops/scheduler.py tick --now 2027-01-03T04:30:00Z --dry-run
```

`ops/backup_journal.sh` можно запускать повторно в тот же день — файлы атомарно
дополняются в `var/backups/<дата>/`. `ops/backfill_weekly.sh` перед прогоном всегда
сохраняет копию журнала и не запускается параллельно сам с собой.
