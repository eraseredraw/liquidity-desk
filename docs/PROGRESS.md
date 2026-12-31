# PROGRESS — Liquidity Desk

Короткий журнал: что уже сделано и чем проверено, чтобы не проходить одно и то же заново.
Подробности — в [STRICT_TODO.md](STRICT_TODO.md) и [TASKS.md](TASKS.md).

## Сделано (31.12.2026)

- [x] D1 Donchian-20 breakout: точки входа на `/chart`, D1-панель на `/`, Telegram-алерты с дедупом, `/d1` и `/signals` в боте.
- [x] D1 validation scorecard **10/10** (`reports/d1_validation.json`); оговорка: bootstrap CI включает 0, DSR 0.120 при N=64, издержки — assumption.
- [x] 10 мест агентов пишут события по D1-сигналам (`/api/agents`, `var/agent_events.jsonl`).
- [x] Дизайн-проход: `web/redesign.css` на `/`, `/paper`, `/research`, `/chart`, `/screen`, `/strategy`; скиллы quant/design установлены в проектный scope.
- [x] Виртуальная торговля D1: отдельный счёт `d1_breakout` в `paper_engine`; `d1_breakout.run_once` сам отправляет сигналы через Risk Engine (risk 0.5%, дедуп по `signal_id`, вето-кулдаун 1 час).
- [x] Каждый D1-сигнал, включая вето, пишется в журнал `signals` счёта (`record_signal_decision`) и виден в `/paper?account=d1_breakout` в таблице «Сигналы счёта (включая вето)».
- [x] `/api/d1-signals` и D1-панель показывают виртуальный статус/ордер/исход; в `/paper` переключатель счетов `single_entry` / `lot_acceleration` / `d1_breakout`.
- [x] `/chart` почищен: маркеры агентов убраны с графика (остались в списке событий), зоны и УСЛ — только 2 ближайших уровня без жёлтых подписей на оси.
- [x] Удалены неиспользуемые промт-документы (`docs/LYRA_PROMPT.md`, `docs/PROMPT_EXTERNAL_MODEL_REVIEW.md`).

Последний коммит: `3bce738` (D1 paper auto-orders + chart cleanup + docs; CI success).

## Текущее состояние (проверено)

- Полный offline-safe прогон: **918 passed, 2 skipped, 4 deselected**; CI run `52914816581` — success.
- `ruff check .` — clean; 13 Node render-тестов — OK; каталог тестов — 889 Python-тестов.
- Живые сервисы: webui `http://127.0.0.1:8000/`, D1 loop `--interval 300`, Telegram-бот polling.
- Текущие D1-сигналы в `d1_breakout`: XAUUSD sell 0.02 лот (open), EURUSD sell 0.37 лот (open), DAX buy — `rejected` Risk Engine `max_concurrent 2 >= 2` (повтор после кулдауна).
- `single_entry` и `lot_acceleration` не тронуты.

## Правило на будущее

После каждого изменения: обновить этот файл/`STRICT_TODO.md`, прогнать только затронутые тесты + `ruff` + затронутые Node-тесты, затем коммит/пуш. Полный suite — только когда меняется общий код.
