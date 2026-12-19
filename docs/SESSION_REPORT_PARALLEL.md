# SESSION REPORT · PARALLEL · 2026-12-19

Ветка: `chore/ci-and-research`. Worktree: `/root/work/liquidity-desk-parallel`.
База: `1e62ad7` (main на момент старта). В main не мержилось.
Все коммиты запушены в `origin/chore/ci-and-research`.
Второй заход: `origin/main` вмержен в ветку (merge, не rebase); см. §6.

## 1. Что сделано

### A — CI
- Добавлен `.github/workflows/tests.yml`: trigger `push` → `main` и `pull_request`,
  Python 3.13, `timeout-minutes: 15`, шаги ruff → pytest → node.
- `pytest -q -m "not slow" --ignore=tests/test_market_quotes_api.py`:
  `slow` — маркер из `pyproject.toml` (подпроцессы/многопроцессные тесты),
  `test_market_quotes_api.py` — живой котировочный провайдер, в чистом CI
  без дискового кэша нестабилен.
- Node: цикл по `tests/*.mjs` — в текущей базе 9 файлов (в промпте указано 7,
  база ушла вперёд: F14/F17 добавили desk_v2/desk_agents/portfolio).
- В CI создаётся пустой локальный `config/data_source.json` (без секретов):
  пустой `telegram.token` → telegram-тест корректно skip.
- Коммит `cef8ce2`. Существующий `.github/workflows/ci.yml` **не трогался**.

### B — F1-скрипты
- `liquidity_desk/data/import_mt5.py` (коммит `f2d24c4`, правка `e22d6ab`):
  `Bar` (dataclass), `parse_mt5_csv(path)`, `compute_spread_stats(bars)`
  (avg/median/p95 nearest-rank/max/count), CLI `python -m liquidity_desk.data.import_mt5 <path>`.
  Поддерживает TSV/CSV, заголовок `<DATE>...`, раздельные и объединённые
  `DATE TIME`, 6–9 колонок; spread — MT5 points, `None` если колонки нет.
- `liquidity_desk/data/validate_costs.py` (коммит `f2d24c4`):
  `validate_costs(path) -> (bool, list[str])`, CLI `python -m liquidity_desk.data.validate_costs config/costs.json`.
  Требует `_meta.measured is true`, непустой `source != assumption`, все
  три ценовых поля в `defaults` и каждой записи `symbols` (число, конечно, ≥0,
  spread >0); exit 1 при ошибке.
- `tests/test_import_mt5.py` (4 теста) и `tests/test_validate_costs.py`
  (3 теста), коммит `4d07360`.
- `config/costs.json` **не менялся**.

### C — Post-F9b research
- `reports/research/post_f9b/analysis.md` (коммит `ce60bd5`), только по
  существующим `reports/f9b_validation_report.json` и `docs/SESSION_REPORT_F9b.md`.
  Новый бэктест не запускался. Вывод: 4 живые клетки — пограничный holdout-шум
  при assumption-издержках (exp +0.0048…+0.0662R при GO +0.3R, все bootstrap CI
  содержат 0, все скорректированные p = 1.0, ни одна не положительна на DEV+OOS).
  Сессионная атрибуция — **нет данных** (в отчёте нет timestamps входов).
  Новая гипотеза H-ALIVE-1 сформулирована, **не проверялась**.

## 2. Живые прогоны

Диагностика свежего worktree (до правок):
- `git branch --show-current` → `chore/ci-and-research`; `git status` → clean.
- `pytest --collect-only -q | tail -1` → **432 tests collected**.
- `pytest -q` → **2 failed, 430 passed**. Причины обе — отсутствие gitignored
  локальных файлов в новом worktree, не код:
  1. `test_telegram_stats_report_is_plain_escaped_text` — нет `config/data_source.json`;
  2. `test_quotes_endpoint_returns_live_bar_price` — нет прогретого кэша свечей,
     фоновый рефреш ещё не записал бар.
  После копирования локального `config/data_source.json` из основной директории
  (файл gitignored, не коммитился) и прогрева кэша: **432 passed**.
- `ruff check .` → All checks passed.
- node: 9/9 OK (все `tests/*.mjs`).
- `pytest -q tests/test_hedge_zero_risk.py` → **17 passed**.

CI-эквивалентный прогон (пустой stub-конфиг, пустой кэш, exclusion как в tests.yml):
`426 passed, 1 skipped, 4 deselected`.

Финальные прогоны после всех правок:
- `pytest --collect-only -q | tail -1` → **439 tests collected**;
- `pytest -q` → **439 passed in 21.46s**;
- `ruff check .` → All checks passed;
- `node tests/*.mjs` → **9/9 OK**;
- `pytest -q tests/test_hedge_zero_risk.py` → **17 passed**;
- `git diff --check` → чисто; `git status` → clean.
- CLI smoke: `import_mt5` → 2 бара, spread avg/median 15, p95/max 20;
  `validate_costs config/costs.json` → `INVALID`, exit 1, ошибки measured/source —
  ожидаемо (F1 BLOCKED).

## 3. Что НЕ трогалось

- Торговая логика C2: `signal_from_features`, `lotsFor`, `tradePnl`, `tradeR`,
  `journalStats` — без изменений.
- E5c: `liquidity_desk/trading/chain.py`, `tests/test_hedge_zero_risk.py`,
  ключи `chain_*` в `config/risk_guard.json` — без изменений (17/17).
- UI: `web/*.html`, `tokens.css`, `components.css`, `shell.js` — не открывались
  и не правились; локальные изменения main-сессии в основной директории не тронуты.
- `README.md`, `docs/CHECKLIST.md`, `config/costs.json` — без изменений.
- Формулы и пороги (F9/F9b, GO/kill, ATR-геометрия) — без изменений.
- Секреты: `config/data_source.json` остаётся gitignored, в коммиты не попал.

## 4. Готовность к мержу

Branch `origin/chore/ci-and-research` содержал 6 коммитов, все проверки зелёные.
Изменения аддитивные и не пересекаются с F17/F11–F16 (UI, README, CHECKLIST).
После приёмки main-сессии ветка готова к мержу в main без пересчёта F9/F9b.
В main не мержил — жду приёмки. Синхронизация с main выполнена отдельно (§6),
в main по-прежнему не мержил.

## 5. Риски

1. Два workflow: `.github/workflows/ci.yml` и `.github/workflows/tests.yml` теперь
   синхронизированы по конфигу (offline-safe), но оба запускаются на push/PR —
   прогоны дублируются. Полное снятие дублирования (удаление одного файла + note
   в CHECKLIST) — за main-сессией, см. §6.
2. В CI один тест намеренно пропускается (пустой telegram-token) и один файл
   намеренно исключён (live quotes). Это честный offline-режим, но покрытие
   чуть ниже локального.
3. MT5-парсер проверен только на синтетических CSV; реального MT5-экспорта
   нет, единицы spread (points) не подтверждены на живом файле.
4. Валидатор ожидаемо отвергает текущий `costs.json`: F1 остаётся BLOCKED,
   validator — только gate, не источник измеренных издержек.
5. Research основан только на отчёте F9b; сессийных данных и measured costs
   нет, поэтому гипотеза H-ALIVE-1 не проверена и не является выводом о trading edge.
6. В промпте указаны 426+ тестов / 7 node-тестов; база на старте — 432 / 9,
   финальная после синхронизации — 439 / 10. Расхождение — из-за продвинувшейся
   main-сессии (F15 добавил `desk_f15_render_test.mjs`), не регрессия.

## 6. Синхронизация с main (второй заход)

- `git fetch origin` + `git merge origin/main` — merge, не rebase (по инструкции).
  Merge-base остался `1e62ad7`; влито 5 коммитов: `dc5d123` (F15 UI),
  `e348652` (F15 report), `fc3bf8d` (F16 UI), `398d9fc` (F16 hash),
  `7dca9a6` (STATE_SNAPSHOT). Конфликтов нет — изменения аддитивные.
- main принёс `tests/desk_f15_render_test.mjs` (+599 строк), UI (`desk_v2.html`,
  `components.css`, `i18n.js`), docs F15/F16/STATE_SNAPSHOT/CHECKLIST/ENGINE/UI.
  Наши файлы (`tests.yml`, F1-скрипты, research, report) не пересеклись.
- CI после мержа: `.github/workflows/ci.yml` (main) был на Python 3.11, без
  timeout и с `pytest -q` без исключений → ловил флейк `test_market_quotes_api`.
  Проведена **унификация**: `ci.yml` синхронизирован с `tests.yml` — offline-safe
  конфиг (Python 3.13, setup-node 20, timeout 15, stub `data_source.json`,
  `pytest -q -m "not slow" --ignore=tests/test_market_quotes_api.py`, цикл по
  `tests/*.mjs`). Файл `ci.yml` **не удалён** и не отключён молча. Путь deprecate
  с note в `docs/CHECKLIST.md` не выбран: CHECKLIST — зона main-сессии и в
  задании запрещён к правке. Оба workflow теперь имеют одинаковый конфиг и
  триггеры (push→main, PR), различаются только `name` (`ci` / `tests`):
  прогоны дублируются, но оба зелёные и флейк устранён. Полное снятие
  дублирования — за main-сессией (удалить один файл + note в CHECKLIST).
- Полный прогон после мержа — всё зелёное:
  - `pytest -q` → **439 passed**;
  - `pytest --collect-only -q | tail -1` → **439 tests collected**;
  - `ruff check .` → All checks passed;
  - `for f in tests/*.mjs; do node "$f"; done` → **10/10 OK**
    (включая новый `desk_f15_render_test.mjs`);
  - `pytest tests/test_hedge_zero_risk.py -q` → **17 passed**.
- Запретные зоны после мержа не тронуты: C2, E5c, UI, README, CHECKLIST,
  costs.json, формулы/пороги — без изменений с нашей стороны (файлы main
  пришли через merge, не редактировались).

STOP — жду мержа после приёмки main-сессии; в main не мержил.
