# SESSION REPORT · F12 · 2026-12-18 · 6317402

Кодовый коммит F12: `6317402` (`feat(ui): wire F12 B2/B3 live data and polish menu button`).

## 1. Изменения
- `web/screen.html` — B2:
  - загружает `/api/overview`, `/api/assistant-forecast/latest` и `/api/market/quotes`; фолбэк на символы overview, если снимок прогноза недоступен;
  - бейджи валидации по `validation.holdout_ok`: `true` → **HOLDOUT OK**, `false` + есть бэктест (advice.backtest или числовые ячейки dev/oos/holdout) → **ПЕРЕОБУЧЕН**, `null`/нет грида/нет бэктеста → **НЕТ ДАННЫХ**; бейджи выводятся в строке таблицы и в карточке ленты;
  - лента инструментов `#strip` (`.icard`, `Δ24Ч`, SVG-sparkline по последним 48 H1-свечам из локального `CANDLES`, бейдж валидации, выбор `.sel`);
  - клик по строке/карточке (и Enter/Space) → `window.LD_SHELL.focusSym(sym)` + переход `/chart?symbol=…`.
- `web/chart.html` — B3:
  - `/api/entry-markers?source=all&limit=120` (общий запрос без `symbol`, фильтрация по текущему `SYM`) и `/api/alerts?limit=20`, `/api/desk/events?limit=50`;
  - архивные стрелки (live/replay, hit/miss/graded) + маркеры событий алертов (`go/pre/cancel`) и деска (`agent_events.jsonl`) сводятся в один `setMarkers()`;
  - клик по графику (`subscribeClick`, поиск ближайшего маркера в окне 1 ч) открывает/закрывает DIV-поповер `#markerPopover` с источником, seat, kind, UTC и текстом;
  - панель «События на графике» (`#eventsList`) со списком алертов/деска/архива и пустым состоянием «Событий нет».
- `web/components.css`:
  - классы бейджей `.badge.holdout-ok`, `.badge.overfitted`, `.badge.no-data`;
  - стили ленты `.strip/.icard`, поповера `.event-popover`;
  - **кнопка меню приведена в порядок**: pill-кнопка с hamburger-иконкой (`::before`) и шевроном (`::after`), градиент/обводка, hover/focus-visible/open состояния (`aria-expanded="true"`), анимация раскрытия панели; на `<=768px` `.dropdown { display: contents; }` — кнопка остаётся в строке shell bar, а открытая панель переносится на отдельную полноширинную строку (`flex: 0 0 100%`, `order: 99`).
- `web/shell.js` — `window.LD_SHELL.focusSym(sym)`: нормализует тикер, обновляет `?symbol=` через `history.replaceState`, шлёт событие `ld:focus-symbol`, переключает `.sel` на `[data-symbol]`; `getFocusSym()` для состояния.
- `web/i18n.js` — аддитивно ключи B2/B3 в ru и en (`screen.strip.*`, `screen.badge.*`, `chart.events.*`).
- `liquidity_desk/webui.py` — исправлен путь чтения грида в `_validation_table()`: `reports/backtest_grid.json` вместо корня (из-за чего `/api/overview` отдавал пустой `validation`).
- `tests/b2_b3_render_test.mjs` — новый runtime-тест B2/B3/shell (фикстуры смешанных holdout-статусов, 60 H1-свечей → 48 точек sparkline, hit/miss маркеры, алерты/события деска, поповер, пустое состояние, `focusSym`).
- `docs/CHECKLIST.md` — запись F12.

## 2. Живые прогоны
### pytest -q
```text
366 passed in 26.69s
```
### node render-тесты
```text
tests/render_test.mjs       OK
tests/desk_render_test.mjs  OK
tests/desk_v2_render_test.mjs OK
tests/screen_render_test.mjs OK
tests/chart_render_test.mjs OK
tests/b2_b3_render_test.mjs B2/B3 RENDER OK
```
Итог: **6/6 OK**.

### ruff
```text
ruff check . -> All checks passed!
```

### Сервер после изменений (`bash scripts/restart_webui.sh`)
```text
деск:  http://127.0.0.1:8000/ (health /api/health -> 200)
```
Проверка HTTP:
```text
/                200 74566b
/screen          200 24393b
/chart           200 37149b
/components.css  200 15687b
/shell.js        200 20543b
/i18n.js         200 40899b
```
`/api/overview`: `validation` теперь заполнен по 9 символам грида (`AUDUSD, DAX, EURJPY, EURUSD, GBPJPY, GBPUSD, USDCHF, USDJPY, XAUUSD`): GBPJPY/EURJPY/USDCHF → `holdout_ok=true`; EURUSD/XAUUSD/GBPUSD/DAX/AUDUSD/USDJPY → `false` + данные бэктеста; BTCUSD → `validation=null` → «НЕТ ДАННЫХ».

## 3. Что проверяет `tests/b2_b3_render_test.mjs`
| Блок | Проверка |
|---|---|
| B2 badges | EURUSD `holdout_ok=true` → HOLDOUT OK; GBPUSD `false+backtest` → ПЕРЕОБУЧЕН; XAUUSD `null` → НЕТ ДАННЫХ; USDJPY `false` без бэктеста → НЕТ ДАННЫХ; те же бейджи в ленте; ru/en i18n |
| B2 sparkline/Δ24h | 8 SVG-sparkline (4 символа × таблица+лента), ровно 48 точек на каждую; Δ24Ч отрисован |
| B2 click | клик по строке GBPUSD и карточке XAUUSD вызывает `LD_SHELL.focusSym` и ведёт на `/chart?symbol=…` |
| B3 markers | архивные live/replay hit/miss стрелки + alert `GO · EURUSD` + desk `CHIEF · validation_f9`; чужой символ GBPUSD не попал; сортировка по времени |
| B3 popover | клик по времени маркера открывает поповер (seat/kind/UTC/текст/позиция), повторный клик закрывает, клик по алерту показывает `SIGNAL/go`, клик мимо закрывает |
| B3 events | список событий содержит алерт/деск/архив, alert HTML очищен; пустые эндпоинты → «Событий нет» и 0 маркеров |
| shell focusSym | начальный `?symbol=JPY`; `focusSym("eurusd") → EURUSD`; `history.replaceState` на `/screen?symbol=EURUSD`; событие `ld:focus-symbol`; класс `.sel` на нужной карточке; пустой символ игнорируется |

## 4. Сохранность
- `:root` остаётся только в `web/tokens.css`; в `components.css`/HTML не добавлен.
- Ключи localStorage (`ld_journal_v2`, `ld_equity`, `ld_risk`, `ld_lang`, `ld_theme`, `ld_mode`) не менялись.
- Существующие API-контракты аддитивны; C2-функции не тронуты.
- `config/costs.json` по-прежнему `measured=false` — F1 остаётся BLOCKED.

## 5. Следующее действие
- Проверить визуально кнопку меню/ленту на телефоне; после приёмки F12 переходить к следующей фазе UI по контракту.

## 6. Верификация и доработки 2026-12-19 (фоновая сессия)

- Проверен контракт B2/B3 на текущем HEAD:
  - B2: `web/strip.js` монтирует `[data-ld-strip]` на `/`, `/chart`,
    `/reviews`, `/faq`; бейджи `holdout-ok` / `overfitted` / `no-data`
    выводятся по `validation.holdout_ok`; 48-H1 sparkline, Δ24h, фильтры
    6 классов, клик/Enter/Space → `focusSym` + `/chart?symbol=`;
    `esc()` на всех вставках; пустой ответ API → карточки «НЕТ ДАННЫХ»
    без выдуманных цен (прочерк, пустой spark).
  - B3: `web/chart.html` маркеры архива/replay (`/api/entry-markers`),
    алертов (`/api/alerts`) и деска (`/api/desk/events`), поповер
    `#markerPopover` с `esc()` (seat/kind/UTC/текст), панель «События на
    графике» с пустым состоянием «Событий нет» и `cleanEventText`
    против HTML из текста алертов.
- Исправлено: жёстко зашитая подпись `Δ24Ч` в `web/strip.js` и
  `web/screen.html` заменена на i18n-ключ `screen.th.chg`
  (ru `Δ24Ч` / en `Δ24H`).
- Тесты:
  - `tests/strip_render_test.mjs` — добавлен сценарий API-down: 10 карточек,
    все `no-data`, цена/Δ24Ч — «—», пустой spark, нет undefined/NaN/null.
  - `tests/test_ui_shell.py` — `test_b2_b3_labels_escaped_and_i18n`
    (i18n метки Δ24Ч, `esc()` в B2/B3, пустые состояния в i18n ru+en).
- Прогоны: `pytest -q` **428 passed** (427 + 1), `ruff check .` clean,
  node render **7/7 OK**, E5c **17/17**.
- Код B3/поповера не менялся; коммит — `fix(ui): localize B2 strip
  Δ24Ч label and cover API-down state`.
