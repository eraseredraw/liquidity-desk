# TODO для следующей модели (расцензуренной)

Состояние на 2026-12-18 (вечер): сервер на `http://localhost:8000`, `observe_all: true`
(все 10 инструментов анализируются; торгуемый по holdout только GBPJPY).
Последние коммиты: `387539d` (event-строка в UI), `cc2ffba` (аудит событий).
Здоровье: `/api/health` ok, 170 pending symbol outcomes, авто-грейд проходил без ошибок.

## Продолжить завтра, 19.12.2026

1. **Event-аудит — продолжить.** В `docs/EVENT_AUDIT.md` зафиксирован снимок
   18.12: `event`-тираж ещё n=0, выводов нет. Завтра проверить, появились ли
   закрытые сделки с `setup=event`; если нет — записать, почему (alive-сигналов
   по событийному окну не было), и оставить тираж в `low_data`. Разобрать
   EURJPY: holdout coverage 0.00 при n=6 — случайность или смещение календаря.
   Не трогать `DEFAULT_MULT`, `MIN_MEASURED` и пороги алертов до n≥10.
2. **Проверить авто-грейд после истечения горизонтов.** 170 pending symbol /
   286 zone / 199 scenario на 18.12. Утром сверять, что они закрылись или
   получили `not_measurable`; `last_grade_error` должен остаться null.
3. **Полный replay 45д × 4ч.** Прерван на 120/261 снимке; при наличии места
   на диске перезапустить `LD_PATTERNS=0 python replay.py --days 45 --step 4`
   → `--grade` → `--report`, записать честный итог в `TASKS.md`.
4. **Live-алерты.** `live_send` пока false до первого настоящего `go`.
   Проверить ночные логи `alerts_log.jsonl`; если `go` был — включить по
   `LD_ALERTS_LIVE=1 bash scripts/restart_alerts.sh`, нет — оставить observe.

## P0 — закрыть начатое и не сломать честность

1. **Условный план в UI — доделать и закрепить.**
   - Сделано: `web/desk_v2.html` (`planFor`, `zoneLevel`) считает вход/SL/TP
     для wait-карточек от зон разворота по конвенции `strategy_signal.py`;
     `minLot` показывает 0.01* с пометкой, если минимальный лот не влезает в
     лимит риска; skip-карточки не рисуют пустую сетку.
   - Сделано: `liquidity_desk/trading/conditional_plan.py` считает `conditional_plan`
     и отдаёт `spec` на сервере (буферы из `core/symbols.SYMBOL_PARAMS/SYMBOL_SPECS`,
     один источник с `strategy_signal.py`), `/api/assistant-forecast/latest`
     обогащает ответ без мутации журнала; `planFor` в UI использует серверный
     план с локальным fallback. `tests/test_conditional_plan.py` (7 тестов)
     ловит совпадение буферов с `SYMBOL_PARAMS` и формулу как в
     `signal_from_features`; render-тест проверяет серверный план в карточке.

2. **Проверить авто-грейд прогноза 538fd33.**
   - `webui.py` крутит `grade_assistant(force=True)` каждые 300 с
     (`LD_GRADE_INTERVAL_S`). Проверить, что после 2026-12-19 01:03 UTC
     все 30 pending-исходов закрылись или получили `not_measurable`.
   - Добавить в `/api/health` счётчики `pending_symbol_outcomes`,
     `last_grade_at`, `last_grade_error` и лог ошибок грейдера.
   - Приёмка: тест на запись с истёкшим горизонтом и синтетическими барами;
     ручной `grade_assistant(force=True)` не оставляет вечный `pending`.

3. **Проверить observe-режим во всех поверхностях — сделано.**
   - `/api/status` → `mode: trade|observe`; `signals_log` → поле `tradable`;
     `advice.py` → «НАБЛЮДЕНИЕ» для непрошедших holdout; sentinel пишет
     сигналы всех наблюдаемых.
   - `alerts.py`: observe-символ не попадает в торговый план (`plan_from`
     через `trading_gates.is_enabled`), а `dispatch()` повторно проверяет гейт
     на линии отправки — stale-событие observe-символа не уходит в Telegram
     даже при `live_send=true`, помечается `blocked: observe`.
   - Тесты: `tests/test_observe_mode.py` (7 тестов) — план алертов и live-send
     блокировка; README/PLAN упоминания на месте.
   - Приёмка: `pytest tests/test_observe_mode.py tests/test_trading_gates.py`
     зелёный, в UI нет вердикта «ДЕЙСТВИЕ» для observe-символов.

4. **Полный прогон и гигиена — сделано.**
   - `pytest -q`, `ruff check .`, render-тесты (desk_v2/desk/b2_b3/strip/screen),
     `py_compile` перед коммитом; сервер перезапускается `scripts/restart_webui.sh`.
   - Skip-карточка BTCUSD добавлена в `tests/desk_v2_render_test.mjs` (нет сетки
     с прочерками); серверный план покрывает wait-карточки.

## P1 — исследовательская петля (главная ценность)

5. **Calibration loop (P2.4 PLAN).**
   - Цель: 20–40 demo/paper сделок из observe-сигналов; журнал на сервере
     (JSONL или SQLite), а не только `localStorage`.
   - Хранить: снимок-отпечаток, вердикт, conviction, вероятности сценария,
     фактический исход, R, setup (`event|base`).
   - Считать: Brier по сценариям, hit-rate по корзинам conviction (1–5),
     reliability-таблицу (заявленная вероятность vs фактическая частота),
     Wilson CI для WR каждой корзины.
   - API `/api/calibration` + вкладка «Калибровка» в UI. Никаких изменений
     порогов задним числом; выборки <10 честно помечать «мало данных».
   - Приёмка: тесты на синтетическом журнале (Brier, корзины, Wilson CI);
     render-тест вкладки; в UI видно n и CI рядом с каждой цифрой.

6. **Новости как событийный драйвер (ROADMAP шаг 4) — аудит сделано 18.12.2026.**
   - `events.py` уже считает расширение ATR(d1) вокруг high-impact событий;
     event-tier в `signals_log` уже пишется.
   - Доделан аудит: отчёт `docs/EVENT_AUDIT.md` с числами из `/api/calibration`
     (n=85, медиана mult 1.09, 60% расширений, дефолт 1.5 консервативнее),
     event/base тиражи считаются раздельно, событийный слой не добавляет
     новых точек входа — только ось измерения. n event=0 → выводов нет.
   - Показать ожидание события в карточке/чарте — сделано в `web/desk_v2.html`
     (`v2.ind.event`: title, mins, ±range, mult_source, n) и ru/en-ключах.
   - Приёмка: `tests/test_calibration.py::test_event_tier_and_driver_are_separate_and_measurable` +
     render-тест `desk_v2`; отчёт в `docs/`.

7. **Тиражи и статистика — сделано.**
   - `signals_log.stats()` показывает n, WR, Wilson CI, expectancy по тиражам,
     setup (`event|base` отдельно) и контекстам; `edge_verdict()` честно
     помечает результат: «нет преимущества (CI накрывает 50%)» с пометкой
     `n<100 — копим`, «измеримое преимущество» только при `ci_low > 50` и
     `n ≥ 100`, «анти-эдж» при CI ниже 50. Отчёт и Telegram-текст не печатают
     «преимущество» при перекрывающем 50% CI.
   - Приёмка: `tests/test_signals_log.py` — small-n, CI-overlap, n=100,
     anti-edge; event/base не смешиваются (`tests/test_event_tier.py`).

8. **Журнал сделок: planned vs actual — сделано.**
   - `liquidity_desk/core/ui_journal.py`: `var/ui_journal.json`, атомарная запись,
     `GET/PUT /api/ui-journal`, `POST /api/ui-journal/import` (merge по id),
     сводка `stats` по символам и setup. UI зеркалит `ld_journal_v2` на сервер
     при каждом изменении, подтягивает журнал при загрузке, экспорт/импорт JSON,
     пишет `setup`, `comment`, `forecast_id`; `tests/test_ui_journal.py` (8 тестов)
     проверяет round-trip, R/деньги (совпадает с UI-кейсом +200 / R+2),
     сводку, раздельные суммы `addons_planned_total`/`addons_actual_total`,
     merge и API.
   - План/факт аддонов в UI (19.12.2026): `addons_planned` приходит из
     `addons_allowed` серверной карточки (`advice.addon_plan`), `addons_actual`
     вводится руками кнопками «+ аддон»/«− аддон»; строка «план · факт» на
     открытой сделке; значения не смешиваются в одной оси.

## P2 — продукт, эксплуатация, безопасность

9. **Единый источник параметров инструментов — сделано.**
   - `liquidity_desk/core/symbols.py`: один список символов с тикером,
     контрактом, валютой, буферами, параметрами грида и календаря;
     `strategy.py`/`econ_calendar.py` реэкспортируют, `/api/symbols` отдаёт
     таблицу, `/api/assistant-forecast/latest` отдаёт `spec` и план из буферов.
   - Приёмка: `tests/test_symbols.py` (один список во всех модулях, SPECS в UI
     залочены), `tests/test_conditional_plan.py` (буферы совпадают с
     `SYMBOL_PARAMS`).

10. **Безопасность и API hardening.**
    - Ключи провайдеров — в заголовки, не в query-строку (`providers.py`).
    - Gzip для больших JSON, `Cache-Control: no-store` для `/api/entry-markers`,
      readiness-проверки в `/api/health` (кэш тезиса, провайдер, календарь,
      счётчики грейдера).
    - CI: GitHub Actions `push`/`PR` → py_compile, ruff, `pytest -q`, все
      node render-тесты (`pyproject.toml`: ruff E9/F63/F7/F82, line length 100,
      pytest marker `slow`).
    - Приёмка: тесты health/заголовков (`tests/test_api_hardening.py`);
      `grep` не находит секретов/ключей в URL (`tests/test_symbols.py`).

11. **Эксплуатация в облаке и Telegram — сделано.**
    - Один способ запуска: `scripts/restart_webui.sh` / `restart_alerts.sh`
      (tmux-сессия `ld`, порт и креды через env); публичный экземпляр —
      `LD_PORT=8001` + `LD_UI_USER/PASS`, Basic Auth.
    - `scripts/backup_state.sh`: timestamped-копии `verdict_journal.json`,
      `signals_log.jsonl`, `ui_journal.json`, `event_history.json`,
      `journal.json` в `var/backups`, retention `LD_BACKUP_KEEP` (по умолчанию 7).
    - Telegram-обёртка: `/stats` в `telegram_bot.py` возвращает
      `signals_log.report_text()` с HTML-экранированием; без новой логики
      расчёта и без автоисполнения.
    - Приёмка: dry-run тесты `tests/test_api_hardening.py` (/stats, экранирование);
      запуск/рестарт на текущей директории без Windows-путей (`cmd_status`
      остаётся legacy-хвостом для Windows и не вызывается здесь).

12. **Мобильный UX и ясность карточек — сделано.**
    - Для 0.01* карточка показывает строку «нужен депозит ~$X при риске Y%»
      (`v2.card.minLotDeposit`), не выдавая 0.01 за размер позиции.
    - Wait-карточки явно подписаны «условный план (не сигнал)» / EN
      "conditional plan (not a signal)"; skip-карточка BTCUSD в render-тесте
      не рисует пустую сетку; `undefined/NaN` проверяются на всех вкладках.
    - Приёмка: `tests/desk_v2_render_test.mjs` + проверка ru/en ключей в
      `tests/test_ui_shell.py`; мобильные правила ≤640px во всех страницах.

13. **Наблюдаемость фидов — сделано 18.12.2026.**
    - `/api/health` отдаёт `feeds`: `yahoo.alive`, `calendar` (status/age/stale),
      `thesis` (age/stale/source/symbols_ok), `news` (status/n_items/cached по
      каждому фиду), `alerts` — человекочитаемые причины и `ok`.
    - `last_alert_event` читает последнюю строку `alerts_log.jsonl` без чтения
      всего файла: kind/sym/sent/ts последнего `pre`/`go`/`cancel`.
    - Шапка `/` показывает бейдж «фиды ok» / «фиды: N пробл.» с тултипом
      причин; STATUS обновляется раз в минуту вместе со снимком, переключатель
      языка перерисовывает бейдж.
    - Реальная тревога сейчас одна: `news dead: FXStreet` (мёртв без кэша);
      ForexLive `dead`, но с кэшем — не тревожит. Yahoo жив, календарь ok,
      тезис 10/10 символов.
    - Приёмка: `tests/test_api_hardening.py` (2 новых теста: feed status и
      tail-read), `tests/desk_v2_render_test.mjs` (бейдж + RU/EN).

14. **Ясность меток и тишина журнала сигналов — сделано 19.12.2026.**
    - FAQ `web/faq.html` раздел 13 (`#ema`): EMA200 H1 — трендовый фильтр за
      200 закрытых H1-баров, EMA50 H4 — средний тренд за 50 H4-баров;
      SHORT/LONG — сторона сценария, не ордер и не факт позиции. Ссылка
      «как читать EMA / SHORT / LONG ↗» в легенде `/chart`; `title`
      `v2.help.side` на тегах SHORT/LONG в карточках, журнале и скринере.
    - `/api/health` → `feeds.feeds.signals`: `last_signal_at`, `age_h`,
      `stale`; пустой журнал или последняя запись старше
      `NO_SIGNAL_ALERT_H` (48 ч, env `LD_NO_SIGNAL_ALERT_H`) добавляют
      `signals_log: ...` в `feeds.alerts` и `ok=false` — причина видна в
      тултипе бейджа «фиды». Это наблюдение, не фильтр входа.
    - Приёмка: `tests/test_api_hardening.py` (signal status + attach),
      `tests/desk_v2_render_test.mjs` (подсказка с причиной), 402 pytest +
      все node render-тесты зелёные.

## Чего НЕ делать

- Не включать автоисполнение ордеров и не возвращать `bot.py`/брокера.
- Не менять задним числом пороги/константы `verdict_log` и holdout-гейт.
- Не добавлять LLM-вызовы в регулярный цикл ради «чтения новостей» —
  только детерминированный слой; платные вызовы согласовывать с владельцем.
- Не менять порядок провайдеров вердикт-каскада без согласия владельца.
- Не коммитить `data_source.json`, кэши, `verdict_journal.json`, секреты.
- Не писать «торговать» для observe-символов: наблюдение ≠ торговля.

## Машинная приёмка перед коммитом

```bash
cd /root/work/liquidity-desk
python -m py_compile strategy.py strategy_signal.py verdict_log.py webui.py
pytest -q
node tests/desk_v2_render_test.mjs
node tests/desk_render_test.mjs
node tests/screen_render_test.mjs
curl -s http://127.0.0.1:8000/api/health
```
