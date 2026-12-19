# SESSION REPORT · F1 UNBLOCK GUIDE · 2026-12-19

Ветка: `chore/f1-unblock-guide`. Worktree: `/root/work/liquidity-desk-f1-unblock`.
База: `origin/chore/ci-and-research` @ `3a71b1d` (на момент создания ветки main
был `7dca9a6`, мерж ещё не прошёл). В ходе работы main ушёл вперёд: `c516d97`
вмержил `chore/ci-and-research`, `64b0422` записал это в CHECKLIST, `ab90bd3`
удалил дубль `tests.yml` (канонический `ci.yml`). Наша ветка сейчас 3 behind /
4 ahead относительно `origin/main`; ре-синк не делался (в задании не требуется).
В main и в `chore/ci-and-research` не мержилось; ветки не тронуты.
Все коммиты запушены в `origin/chore/f1-unblock-guide`.

## 1. Что создано

- `docs/MT5_EXPORT_GUIDE.md` — инструкция для пользователя (телефон → ПК с MT5):
  - точный universe из `config/sentinel_config.json`: **XAUUSD, GBPUSD, EURUSD,
    GBPJPY, DAX**. `EURJPY`/`BTCUSD` есть только в `costs.json`, в sentinel не
    входят — в гайде это прямо отмечено, чтобы не экспортировать лишнее.
  - период **≥ 6 мес M1** (§11 контракта F1; `docs/COSTS.md` подтверждает, что
    M1-данных сейчас нет), ориентир по объёму ~187k баров на FX-символ.
  - формат `DATE\tTIME\tOPEN\tHIGH\tLOW\tCLOSE\tTICKVOL\tVOL\tSPREAD`,
    spread в points MT5, пример строки, поддерживаемые разделители/даты.
  - шаги экспорта: MT5 → Tools → History Center → символ → M1 → Export → CSV;
    если M1 нет — обновить историю через Tools → Symbols → Bars → Request.
  - путь `data/mt5/<symbol>_M1.csv`; `data/` добавлен в `.gitignore`.
  - команды `import_mt5`, `validate_costs`, `check_f1_ready`; перевод points →
    `spread_pct` через `10^(-digits)/mid_price`, p95 для консервативности;
    `commission_pct` round-trip и `swap_pct_per_day` — из контракта брокера.
  - целевая схема `costs.json`: `measured=true`, `source != assumption`, три
    поля и в `defaults`, и в каждом `symbols.<symbol>`; формулы и пороги не трогать.
  - чеклист «F1 готов» — ровно 7 пунктов: ключ, экспорт, импорт, заполнение
    costs, валидация/гейт, пересчёт бэктестов, полный зелёный прогон + review.
- `scripts/check_f1_ready.py` — read-only гейт, 5 проверок с выводом OK/FAIL:
  1. `config/data_source.json` существует;
  2. `twelvedata_key` не пуст/не `YOUR_...`; `finnhub_key` — не заглушка
     (пустой допустим);
  3. `_meta.measured is true` и `source` не `assumption`;
  4. полная схема через `validate_costs()`;
  5. `data/mt5/*.csv` парсятся, есть SPREAD и покрытие ≥ 180 дней на файл.
  CLI: `python scripts/check_f1_ready.py [--root PATH]`; exit 0 только при 5/5.
- `tests/test_check_f1_ready.py` — 3 теста: existence/placeholders, costs
  flag+schema, MT5-гейт (пусто → короткий файл → валидный) и exit-коды CLI.
- `docs/STATE_SNAPSHOT.md` — в разделе «Что дальше» добавлена ссылка на гайд
  и команду гейта.
- `.gitignore` — `data/` (MT5-экспорты и локальные данные не коммитятся).

## 2. Живые прогоны

- `pytest -q tests/test_check_f1_ready.py` → **3 passed**.
- `pytest --collect-only -q | tail -1` → **442 tests collected** (439 базы + 3 новых).
- `pytest -q` → **442 passed in 24.77s** (после копирования gitignored
  `config/data_source.json` и прогретого кэша свечей из соседнего worktree —
  свежий worktree без них давал 2 известных env-ошибки, не регрессию).
- `ruff check .` → All checks passed.
- node `tests/*.mjs` → **10/10 OK**.
- `pytest tests/test_hedge_zero_risk.py -q` → входит в 442, зелёный (E5c не сломан).
- `git diff --check` → чисто; `git status` → clean; секреты/кэши не в индексе.
- CLI на текущем состоянии (ожидаемо **BLOCKED**, exit 1):
  `0/5 checks OK` — нет `data_source.json`, costs assumption, нет `data/mt5/`.
- CLI на синтетическом валидном root (фикстура в `/tmp`, exit 0):
  `5/5 checks OK` → гейт умеет пропускать корректно собранные данные.

## 3. Чего НЕ делалось

- `config/costs.json` **не менялся** — остаётся `measured=false`/`assumption`.
  Гайд только описывает, как его заполнить после реального экспорта.
- C2-торговая логика, E5c, UI, README, CHECKLIST — не трогались.
- `chore/ci-and-research` не тронута; в main не мержилось; F10/F18 не начинались.
- Секреты и MT5-файлы в git не попали (`data_source.json` и `data/` gitignored).

## 4. Готовность к F1

Кодовая часть гайта готова: пользователь может по инструкции собрать M1-экспорт,
заполнить `costs.json` и получить `5/5 OK` от `check_f1_ready.py`. Сама F1 остаётся
**BLOCKED** до реальных ключа TwelveData и MT5 M1 export — это внешние данные,
их нет в окружении и они не подделываются. Дальше: пересчёт F4/F9/F9b на
measured costs, получение положительного кандидата по `net_r`, и только затем F10.

Ветка готова к мержу после F1 unblock (или раньше — как docs/scripts infrastructure,
если main-сессия решит забрать гайд до прихода данных). В main не мержил;
отставание на 3 коммита — только merge/CI-коммиты main, наших файлов они не
затрагивают (CI-файлы этой веткой не правились).

## 5. Коммиты

- `c69cdd8 docs(f1): add MT5 export and costs import guide (f1-unblock)`
- `2051f45 feat(scripts): add check_f1_ready validator (f1-unblock)`
- `d0a8b8a test(scripts): add unit tests for check_f1_ready (f1-unblock)`
- `docs(report): add F1 unblock session report (f1-unblock)` — этот отчёт

STOP — жду решения пользователя по F1 и мержу в main.
