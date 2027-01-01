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
| `ops/watchdog_loop.sh` | fallback-петля без systemd: каждые `LD_WATCHDOG_INTERVAL_SEC` (120 с) вызывает `watchdog.sh`; pid — `var/watchdog_loop.pid`. |
| `ops/backup_journal.sh` | ежедневный бэкап в `var/backups/<YYYY-MM-DD>/`: `desk_predictions.jsonl`, `desk_forward*.json`, `desk_replay*.json*`, `desk_settings.json`, `config/costs*.json` (gzip, атомарная публикация). Хранит 14 дней (`LD_BACKUP_KEEP_DAYS`). Секреты (`config/data_source.json`, `alerts_config.json`) не копируются; отсутствие файлов не ошибка. |
| `ops/backfill_weekly.sh` | прогон `python -m liquidity_desk.desk.backfill` с логом `var/logs/backfill.log`; перед прогоном кладёт gzip-копию текущего журнала в `var/backups/pre_backfill/` (сам backfill пишет append-only и копий не делает), lock `var/backfill.lock`. |
| `ops/install.sh` | `status` / `print` (инструкции, по умолчанию) / `install` / `uninstall`. Определяет systemd по `/run/systemd/system` и `systemctl is-system-running`; без systemd включает fallback-петлю и печатает cron-строки. |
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
| `LD_WATCHDOG_INTERVAL_SEC` | `120` | период fallback-петли |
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

`ops/install.sh install` запустит watchdog-петлю через `setsid nohup` с логом в
`var/logs/watchdog.log` и напечатает (или добавит в `crontab`, если он есть) строки:

```cron
15 3 * * * /путь/к/checkout/ops/backup_journal.sh >> /путь/к/checkout/var/logs/backup.log 2>&1
30 4 * * 0 /путь/к/checkout/ops/backfill_weekly.sh >> /путь/к/checkout/var/logs/backfill.log 2>&1
```

Вручную:

```bash
setsid nohup ops/watchdog_loop.sh >> var/logs/watchdog.log 2>&1 < /dev/null &
```

## Проверка

```bash
ops/install.sh status                          # systemd/health/pid/петля
curl -m 5 -fsS http://127.0.0.1:8000/api/desk/health
ops/watchdog.sh                                # разовый прогон; при живом health ничего не меняет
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
kill "$(cat var/watchdog_loop.pid)"
```

`uninstall` не останавливает сам `desk_app`, если он запущен вне systemd.

## Ручные прогоны

```bash
ops/backup_journal.sh
ops/backfill_weekly.sh --offline
```

`ops/backup_journal.sh` можно запускать повторно в тот же день — файлы атомарно
дополняются в `var/backups/<дата>/`. `ops/backfill_weekly.sh` перед прогоном всегда
сохраняет копию журнала и не запускается параллельно сам с собой.
