# TASKS — итоги сессии 2026-12-16 (автономная, хозяин спал)

## Закрыто

1. **Holdout-гейт (P2.2)** — `trading_gates.py` как единый источник правды;
   GBPJPY торгуется, XAU/GBPUSD/EURUSD/DAX отключены с причиной. Исполняется
   в strategy/sentinel/alerts/advice; `/api/gates` и `/api/status`. 11 тестов.

2. **Finnhub-ключ проверен вживую.** Работают: quote, recommendation, earnings,
   metric, peers, insider, news. **403:** все candle-эндпоинты (forex/stock/
   crypto) и price-target — свечи по-прежнему идут только из Yahoo. Порядок
   провайдеров не менялся (по правилу AGENTS.md).

3. **5 акций по ключу** (`finnhub_stocks.py`, `/api/stocks`): MSFT 96.9%,
   AMZN 94.3%, AVGO 93.0%, V 89.8%, META 88.2% — это доля BUY в консенсусе
   аналитиков, НЕ реализованная доходность (finnhub free её не даёт). Кэш 300с,
   graceful degrade. 5 тестов.

4. **Consensus-слой удалён (P2.1).** Вердикт: удалить, не строить producer.
   `signals_cache.json` не существует, `positions.json` = [] и никто не пишет;
   вето и буст ×1.5 были недостижимы. Вырезано из advice.py и risk_guard.json,
   `thesis.py` обновлён. `signals_watch.py` оставлен standalone CLI. 4 теста.

5. **Event-setup тираж (P2.3).** Поле `setup` (event|base) фиксируется при
   записи, `_event_tier` в stats() с WR + Wilson + expectancy, блок в отчёте.
   4 теста.

## Проверки

- pytest: **240 passed** (216 baseline → 227 после гейта → 240 сейчас).
- рендер: DESK V2 RENDER OK, SCREEN RENDER OK.
- ruff на всех новых файлах: All checks passed.
- живой сервер: `/api/gates`, `/api/status`, `/api/stocks` отвечают.

## Спорные решения для ревью хозяина

- **Акции как информационный слой, не_signal.** Ключ не даёт свечи, поэтому
  акции не генерируют сигналы и не идут в symbol_gates. Если нужен реальный
  трейдинг акциями — нужен другой провайдер свечей или платный тир Finnhub.
- **Удаление consensus вместо producer** — по плану «третьего нет». Если
  ценность копи-сигналов всё ещё есть, нужно вернуть producer отдельной задачей.
- **Прогноз в архив не записан** — questa сессия была про код/инфраструктуру,
  не про разбор рынка; по AGENTS.md запись обязательна только для trade-разборов.

## Файлы

Новые: `trading_gates.py`, `finnhub_stocks.py`, `HANDOFF.md`,
`tests/test_trading_gates.py`, `tests/test_finnhub_stocks.py`,
`tests/test_consensus_removal.py`, `tests/test_event_tier.py`.
Изменены: `advice.py`, `alerts.py`, `sentinel.py`, `strategy.py`, `webui.py`,
`signals_log.py`, `thesis.py`, `sentinel_config.json`, `risk_guard.json`,
`docs/PLAN.md`, `tests/test_alerts.py`.

## 2026-12-17 — observe mode для всех инструментов

- `observe_all: true` в `sentinel_config.json`: все 5 символов считаются и пишутся
  в `signals_log` (поле `tradable`), `gate_mode` в `/api/status`.
- advice для непрошедших holdout: вердикт `НАБЛЮДЕНИЕ`, не `ДЕЙСТВИЕ`.
- sentinel больше не пропускает observe-символы.
- Тесты: `tests/test_observe_mode.py` (4). Итого 244 passed.
- `docs/CHECKLIST.md`: таблица «Честные цифры» заполнена holdout-числами вместо прочерков.

## 2026-12-17 — разбор рынка + прогноз в архив

- Снимок: 2026-12-17 12:59:31 UTC (Yahoo spot, 10 инструментов).
- Запись: `538fd336339d496e8ca86fcd9cba369e`, модель DeepSeek V4.1 Flash 1214 Free
  (OpenCode assistant), горизонт 36 ч (оценка после 2026-12-19 01:03 UTC).
- Вердикты: short-смещение по 8 инструментам (XAUUSD, GBPUSD, EURUSD, GBPJPY,
  DAX, AUDUSD, EURJPY — wait short; USDCHF — wait long; USDJPY — wait long,
  observe buy 160.748; BTCUSD — skip: календарь/бэктест не покрыты).
- Вето EUR (Main Refinancing Rate) на момент снимка: EURUSD, DAX, EURJPY.
- Автопроверка исхода: auto-grade loop в webui (`grade_assistant` каждые 300с).

## 2026-12-17 — условный план в UI вместо прочерков + TODO

- `web/desk_v2.html`: для wait-карточек считается условный план (вход от зоны
  разворота, SL/TP по буферам `strategy_signal.py`); лот/риск/цель/R:R/до входа
  заполняются, если минимальный лот не влезает — `0.01*` с пометкой.
  Skip-карточки без плана не рисуют пустую сетку с прочерками.
- `web/i18n.js`: ключи `v2.card.condEntry`, `v2.card.skip`, `v2.card.minLot`.
- `tests/desk_v2_render_test.mjs`: проверки условного плана и отсутствия
  прочерка в лоте.
- `docs/TODO_UNCENSORED.md`: приоритетный тудулист для следующей модели.
