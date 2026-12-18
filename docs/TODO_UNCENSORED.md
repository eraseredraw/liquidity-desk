# TODO для следующей модели (расцензуренной)

Состояние на 2026-12-17: сервер на `http://localhost:8000`, `observe_all: true`
(все 10 инструментов анализируются; торгуемый по holdout только GBPJPY).
Свежий прогноз в архиве: `538fd336339d496e8ca86fcd9cba369e` (снимок
2026-12-17 12:59 UTC, горизонт 36 ч, грейд после 2026-12-19 01:03 UTC).
Последний коммит до этой правки: `cb114c6`.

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

4. **Полный прогон и гигиена.**
   - `pytest -q`, `ruff check` на изменённых файлах, три render-теста
     (`desk_v2`, `desk`, `screen`), `python -m py_compile`.
   - Добавить skip-карточку BTCUSD в render-тест (нет сетки с прочерками).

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

6. **Новости как событийный драйвер (ROADMAP шаг 4 — аудит).**
   - `events.py` уже считает расширение ATR(d1) вокруг high-impact событий;
     event-tier в `signals_log` уже пишется.
   - Доделать аудит: сколько гипотез добавляет событийный слой, не является
     ли «край» повторным открытием беты, какой n нужен для Wilson CI.
   - Показать ожидание события в карточке/чарте (не как рекомендацию входа,
     а как «ожидаемый диапазон ±X, зона Y»).
   - Приёмка: отчёт в `docs/` с числами из `signals_log`/`events.py`;
     тесты на расчёт ожидания и на раздельные тиражи event/base.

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
     пишет `setup`, `comment`, `forecast_id`; `tests/test_ui_journal.py` (7 тестов)
     проверяет round-trip, R/деньги (совпадает с UI-кейсом +200 / R+2),
     сводку, merge и API.

## P2 — продукт, эксплуатация, безопасность

9. **Единый источник параметров инструментов.**
   - Сейчас `SYMBOL_PARAMS` в `strategy.py`, `SPECS` в `desk_v2.html`,
     `SYMBOL_CURRENCIES` в `econ_calendar.py` — три копии.
   - Сделать `symbols.py` (или JSON) с контрактом/валютой/буферами/фильтром;
     импортировать в strategy/calendar/webui; отдавать в API.
   - Приёмка: тест «один список символов во всех модулях»; добавление
     символа в одном месте не требует правок в трёх файлах.

10. **Безопасность и API hardening.**
    - Ключи провайдеров — в заголовки, не в query-строку (`providers.py`).
    - Gzip для больших JSON, `Cache-Control` для `/api/entry-markers`,
      readiness-проверки в `/api/health` (БД/кэш/провайдер/календарь).
    - CI: `ruff` (E/F/I, line length 100) + разделить медленные тесты
      (`pytest -m "not slow"`).
    - Приёмка: тесты health/заголовков; CI зелёный; `grep` не находит
      секретов/ключей в URL.

11. **Эксплуатация в облаке и Telegram.**
    - Один способ запуска (скрипт/systemd), env-конфиг для путей и портов,
      ротация логов, бэкап `verdict_journal.json`/`signals_log.jsonl`.
    - Telegram-обёртка вокруг `signals_log.report_text()`: компактный отчёт
      «тиражи + что мешает», без новой логики расчёта и без автоисполнения.
    - Приёмка: dry-run тест формирования сообщения; запуск на чистой
      директории без Windows-путей.

12. **Мобильный UX и ясность карточек — сделано.**
    - Для 0.01* карточка показывает строку «нужен депозит ~$X при риске Y%»
      (`v2.card.minLotDeposit`), не выдавая 0.01 за размер позиции.
    - Wait-карточки явно подписаны «условный план (не сигнал)» / EN
      "conditional plan (not a signal)"; skip-карточка BTCUSD в render-тесте
      не рисует пустую сетку; `undefined/NaN` проверяются на всех вкладках.
    - Приёмка: `tests/desk_v2_render_test.mjs` + проверка ru/en ключей в
      `tests/test_ui_shell.py`; мобильные правила ≤640px во всех страницах.

13. **Наблюдаемость фидов.**
    - `/api/health` и/или шапка: `yahoo_alive`, статус календаря
      (`ok|stale|error`), возраст кэша по каждому символу, последний
      успешный прогон sentinel.
    - Алерт при мёртвом фиде/календаре `error` и при отсутствии сигналов
      дольше N минут.
    - Приёмка: тест на протухший кэш и ошибку сети; статус виден в UI.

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
