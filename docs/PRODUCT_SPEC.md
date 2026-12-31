# PRODUCT SPEC — Liquidity Desk

**Дата:** 2026-12-31  
**Статус:** рабочий документ; заменяет расплывчатые описания продукта в старых отчётах.  
**Связанные документы:** [README проекта](../README.md), [карта документации](README.md), [TASKS](TASKS.md), [PRIORITY_TRADING_INTELLIGENCE](PRIORITY_TRADING_INTELLIGENCE.md).

## 1. Objective

Liquidity Desk — локальный однопользовательский **пульт ручной торговли и paper-исследований**:
он показывает, что сейчас говорит детерминированная логика по 10 инструментам, считает
размер позиции от капитала и риска, ведёт журнал/алерты/paper-сделки и честно показывает,
где данных или валидации не хватает.

**Для кого:** владелец проекта (h04x box), торгующий вручную; один пользователь, локальный
запуск на своём компьютере/телефоне.

**Что считаем успехом:**
1. Продукт можно поднять на чистой машине одной командой и открыть в браузере.
2. На главном экране за секунды видно: что делать сейчас (или WAIT), почему, какой лот/риск,
   свежесть данных и статус гейтов.
3. Сигналы/прогнозы/paper-сделки сохраняются, грейдятся и доступны в журнале и алертах.
4. Любое заявление о деньгах подтверждается цифрами: издержки, выборка, OOS/HOLDOUT,
   происхождение данных; при отсутствии доказательств продукт говорит «NO-GO / мало данных».
5. Понятно, что именно мешает зарабатывать сейчас и какой следующий шаг приближает к деньгам.

**Что НЕ обещаем:** прибыльность, «сигналы 80% WR», автоматическую торговлю, продажу
подписки или подключение брокера без отдельного решения владельца.

### ASSUMPTIONS I'M MAKING
1. Продукт остаётся локальным single-user инструментом; облачный SaaS/биллинг сейчас вне scope.
2. Торговля ручная: система даёт анализ/план/риск, исполняет пользователь у своего брокера.
3. Paper-контур и алерты — основной рабочий режим по умолчанию; live/broker execution не включён, но может быть подключён по явному решению владельца с ключами и при сохранении Risk Engine/гейтов.
4. Бюджет $0: бесплатные провайдеры и уже установленные зависимости; новые платные API/зависимости не добавляем.
5. F9/F9b NO-GO, HOLDOUT sealed, measured costs отсутствуют; это не меняем и не обходим.
6. «Заработать» на первом этапе = ручная торговля по продукту с положительным ожиданием после
   издержек, подтверждённым данными; альтернатива (продажа продукта/сигналов) — отдельное решение владельца.

## 2. Capability Map

| Module id | Ответственность | Зависит от | Текущее состояние |
|---|---|---|---|
| `product-shell` | Портативный запуск, health/doctor, понятная точка входа, карта документации, тестовый каталог | — | **готово для локального запуска:** портируемые скрипты, `doctor`, README/карта, проверено на живом сервере |
| `data-trust` | Провайдеры, integrity/gap/jump/stale, provenance, cross-source, календарь | — | в основном готово; есть тесты и честные статусы |
| `decision-desk` | Главная страница, скринер, график, расчёт лота/риска, план и WAIT | `data-trust`, `product-shell` | работает; добавлены empty state и предупреждения stale/override гейтов; проверять на живых данных |
| `alerts-journal` | Telegram-алерты/бот, журнал сигналов, paper-журнал, экспорт | `decision-desk` | код есть; нужна проверка реального контура и понятный onboarding |
| `paper-loop` | Автономный paper-тик, append-only выборка, грейдинг, метрики, последние виртуальные точки входа в `/paper` | `data-trust`, `decision-desk` | готово; выборка зависит от чистых рыночных данных |
| `edge-validation` | Измеренные издержки, пере-валидация без HOLDOUT, статистика, NO-GO/GO; M15 research bench (ORB/sweep/BOS+FVG/EMA pullback + optional Vembit-style layer + isolated paper replay), M5 BOS research/replay | `data-trust`, `paper-loop` | **главный блокер:** нет measured costs и независимого edge; M15-кандидаты — research-only; M5 sniper — NO-GO для активных алертов (`docs/M5_SNIPER_RESEARCH.md`) |
| `monetization` | Решение, как продукт приносит деньги: ручная торговля / продажа / сигналы | `edge-validation`, `alerts-journal` | **не выбрано владельцем** |

**Порядок сборки:** `product-shell` → `decision-desk` → `alerts-journal` → `edge-validation`;
`monetization` — решение владельца параллельно, без кода до выбора.

## 3. Tech Stack

- Python 3.11+ (в окружении 3.14), FastAPI, uvicorn, pandas, requests.
- Ванильный HTML/JS/CSS в `web/`, локальный Lightweight Charts (`web/vendor_lwc.js`).
- pytest, ruff, Node для render-смоук-тестов.
- Хранение: JSON/JSONL в `var/` (append-only там, где это важно), конфиги в `config/`.

## 4. Commands

```bash
# установка и запуск (foreground)
python3 -m pip install -r requirements.txt
python3 -m liquidity_desk.webui                    # http://127.0.0.1:8000/

# запуск в фоне (tmux), портируемо из любой папки
bash scripts/restart_webui.sh
bash scripts/watchdog_services.sh --dry-run

# проверка живости и честной готовности продукта
curl -s http://127.0.0.1:8000/api/health
curl -s http://127.0.0.1:8000/api/paper/samples/summary
python3 scripts/doctor.py

# тесты: быстрый цикл по изменённым модулям
python3 scripts/test_catalog.py run liquidity_desk/core/metrics.py
python3 scripts/test_catalog.py run --changed

# полный offline-safe прогон перед push/рискованными правками
python3 -m pytest -q -m 'not slow' --ignore=tests/test_market_quotes_api.py
ruff check .
for f in tests/*.mjs; do node "$f"; done

# каталог тестов
python3 scripts/test_catalog.py update
python3 scripts/test_catalog.py check
```

## 5. Project Structure

```text
liquidity_desk/        Python-пакет: core/, data/, trading/, research/, llm/, webui.py
web/                   страницы, JS, CSS, i18n, локальный vendor
config/                файловые конфиги; секреты только в игнорируемом data_source.json
reports/               артефакты бэктестов/валидации (F9/F9b — immutable)
scripts/               запуск/остановка сервисов, аудит, test_catalog.py
tests/                 pytest + Node render-тесты + CATALOG.md/catalog.json
docs/                  README.md — карта; PRODUCT_SPEC.md — этот документ; остальное — по статусам
var/                   игнорируемое runtime-состояние, кэши, журналы, paper_samples.jsonl
```

## 6. Code Style

- Python: 4 пробела, `from __future__ import annotations` в новых модулях, type hints по возможности,
  `ruff check` без новых предупреждений; исключения — явные, с понятным reason.
- Не менять торговые формулы/пороги и не дублировать `signal_from_features()`.
- Новые проверки — аддитивные, fail-closed, с тестом на реальный дефект.
- Комментарии/код/коммиты — по-английски; пользовательские тексты UI и общение — по-русски.
- Пример стиля:

```python
def _finite_number(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)))
```

## 7. Testing Strategy

- pytest: unit/контрактные тесты в `tests/test_*.py`; сеть в тестах запрещена (fixtures/monkeypatch).
- Node: render-смоук `tests/*.mjs` для HTML/JS-контрактов.
- Быстрый цикл: `scripts/test_catalog.py run <changed module>` или `run --changed`.
- Полный offline-safe прогон — перед push и после рискованных правок; тесты range/breakout и
  lifecycle сделаны детерминированными без `var/` кэшей, поэтому полный прогон обязан быть без fail.
- Новый тест обязан попасть в каталог: `python3 scripts/test_catalog.py update` + `check`.
- Критерий для изменений логики: падающий тест до фикса, зелёный после, без ослабления существующих тестов.

## 8. Boundaries

**Always:**
- Проверять `git status`/дифф перед правкой; не трогать чужие незакоммиченные изменения.
- Сохранять инварианты: `signal_from_features()` канонический; Risk Engine авторитетен; никакого
  дублирующего сигнального/исполнительного движка; AI только advisory; F9/F9b NO-GO; HOLDOUT sealed;
  `measured=false` без валидированного экспорта; `var/paper_state.json` не сбрасывать; paper samples append-only.
- Запускать релевантные тесты, `ruff check`, `git diff --check`; обновлять документацию/каталог.
- Делать коммит и push в `origin/main` после важных изменений (по просьбе владельца).

**Ask first:**
- Менять `config/trading_gates.json` / гейты, пороги риска, `signal_from_features`, формулы стратегий.
- Добавлять зависимости/платные API/брокерское исполнение/биллинг/SaaS.
- Крупная реструктуризация кода с переносом модулей/тестов или удалением legacy-страниц.

**Never:**
- Коммитить секреты/ключи; логировать токены; ослаблять тесты/гейты ради зелёного CI.
- Подгонять параметры под HOLDOUT или переписывать исторические отчёты F9/F9b.
- Обещать прибыль/доходность без подтверждённых данных; выдавать paper за live.

## 9. Success Criteria

### Milestone 1 — Product Shell (выполнено 31.12.2026)
- `bash scripts/restart_webui.sh` работает из любой папки репозитория и находит Python/tmux/лог,
  не требуя жёстких `/root/work/...` и `/root/venvs/...`.
- `scripts/watchdog_services.sh --dry-run` использует тот же порт/Python/лог.
- В `docs/` есть единая карта `docs/README.md`; в `README.md` актуальные запуск, статус, тесты и ссылки.
- `/api/health` отвечает 200; главная `/` открывается; `/api/paper/samples/summary` отвечает.
- Полный offline-safe прогон не хуже `898 passed` (0 fail), `ruff check` clean,
  render-тесты зелёные; каталог тестов свежий.

### Milestone 2 — Decision Desk (в работе; empty state и stale/override сделаны)
- На `/` за один взгляд: активные планы или WAIT, лот/риск в деньгах, свежесть данных, статус гейтов
  и предупреждение о stale/override.
- Ошибки данных/сети видны как причина, а не пустой экран; время загрузки из кэша — секунды.
- Ручной сценарий: выбрать инструмент → увидеть план/WAIT → записать сделку/план → увидеть в журнале.

### Milestone 3 — Edge Validation / Money Path
- Владелец выбирает путь монетизации (см. Open Questions).
- Для выбранного пути есть измеримый критерий: measured costs от брокера + пере-валидация без HOLDOUT,
  либо явное решение не торговать этим капиталом.
- Только после положительного независимого результата — обсуждение live-исполнения/автоматизации.

## 10. Open Questions (нужно решение владельца)

1. **Как именно продукт должен приносить деньги?**
   - A. Ручная торговля своим капиталом по сигналам/планам продукта (сейчас ближе всего).
   - B. Продажа доступа/подписки на локальный дашборд или сигналы (нужны биллинг, юр. рамки, поддержка).
   - C. Продажа готовых отчётов/исследований или консультаций.
2. Какой брокер/счёт и минимальный депозит? От этого зависят venue specs и measured costs export.
3. Готов ли владелец поставлять MT5/broker export издержек (spread/commission/swap), чтобы разблокировать F1?
4. Допустимо ли в будущем live/broker исполнение или продукт остаётся manual/paper-only?
5. Приоритет: сначала доказать edge на одном инструменте (например GBPJPY) или сначала продавать инструмент?
