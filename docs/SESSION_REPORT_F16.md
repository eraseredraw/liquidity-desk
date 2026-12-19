# SESSION REPORT · F16 · 2026-12-19

Полировка доступности, узкого экрана 360px и первого кадра + обновление
`docs/UI.md` и `docs/ENGINE.md`. Отдельного кодового коммита F16 нет:
изменения кода и документации идут одним коммитом `fc3bf8d`
(`feat(ui): polish a11y, 360px layout and first paint; update UI/ENGINE docs (F16)`).

## 1. Изменения
- `web/desk_v2.html`:
  - скип-линк `.ld-skip` → `#main` (`data-i18n="v2.a11y.skip"`) сразу после
    `<body>`; `<main>` получил `id="main"`;
  - `#zonesLadder`, `#signalsFeed`, `#b7RiskLimits` стартуют с
    `aria-busy="true"`; `renderZones()`, `renderSignals()` и `renderB7()`
    сбрасывают флаг в `"false"` после отрисовки/загрузки сайзинга;
  - B7-вкладки получили `id="b7tab-<slug>"`, `aria-controls` на панели,
    `aria-selected`, `aria-label` tablist; панели — `role="tabpanel"`,
    `aria-labelledby`, `tabindex="0"`; с `#b7Body` снят лишний `role`;
  - `selectB7()` поддерживает roving `tabindex` (0 у активной вкладки,
    −1 у остальных); обработчик `onkeydown` на вкладках: `ArrowLeft`,
    `ArrowRight`, `Home`, `End` переключают панель, обновляют хэш
    `#desk/<tab>` и переносят DOM-фокус на новую вкладку.
- `web/i18n.js`: аддитивные ключи `v2.a11y.skip` (ru «К содержимому» /
  en «Skip to content») и `v2.b7.tablist.aria` (ru «Разделы портфеля» /
  en «Portfolio sections»).
- `web/components.css`:
  - глобальный `:focus-visible` для `button`, `select`, `a`, `[role="tab"]`
    (контур `--dom`, `outline-offset: 2px`), стили `.ld-skip`/`.ld-skip:focus`;
  - `@media (max-width: 360px)`: вкладки B7 горизонтально прокручиваются без
    переноса, уменьшены отступы `.zrow`/`.sigitem`/`.b7row`, сетка
    `.b7risk-grid` в одну колонку, уплотнены `.grid`/`.kv`/`.panel`;
  - первый кадр: `content-visibility: auto` + `contain-intrinsic-size: auto
    320px` для `#tabDeep`, `#zonesP`, `#signalsP`, `#deskPortfolioP`.
    Синхронная загрузка `i18n.js`/`mode.js`/`shell.js` сохранена намеренно
    (без FOUC), критический CSS остаётся инлайн в `<head>`.
- `tests/desk_f15_render_test.mjs`: добавлен блок 4 — статические контракты
  a11y/360px/first-paint и runtime-проверки: очистка `aria-busy`, roving
  `tabindex`, переключение вкладок стрелками/Home/End с переносом фокуса,
  отсутствие `undefined`/`NaN` в панелях.
- `docs/UI.md`: добавлены разделы 5 (B4–B8, F13–F15) и 8 (a11y/360px/первый
  кадр, F16); таблица API дополнена `/api/agents` и `/api/ui-journal`;
  список `ld_*` дополнен `ld_lang`/`ld_mode`; обновлены нумерация и команды
  проверки.
- `docs/ENGINE.md`: добавлен подраздел «Read-only слой для UI (F13–F16)»
  о `/api/agents`, `/api/desk/events`, `/api/sizing`, `/api/ui-journal`,
  `/api/indicator`, `/api/projection`; инварианты дополнены запретом статусов
  auto/live/trading/online и сохранением `costs_measured=false`; ссылки на
  `docs/UI.md`, `docs/SIGNALS_UPDATE.md`, пофазовые отчёты.

## 2. Честность и сохранность
- Ни один новый элемент не заявляет auto/live/trading/online; B7 по-прежнему
  показывает только журнал планов, закрытые сделки и лимиты.
- Скелетоны при загрузке честные («читаю уровни…», «читаю сигналы…»), без
  выдуманных чисел; пустые состояния и баннеры ошибок сохранены.
- C2-функции (`signal_from_features`, `lotsFor`, `tradePnl`, `tradeR`,
  `journalStats`), `chain.py`, `tests/test_hedge_zero_risk.py`, `chain_*`,
  формулы/пороги и `ld_*`-ключи не тронуты; API не ломался (все изменения
  аддитивные, в UI/HTML/CSS).
- `costs.json` — `measured=false` / `assumption`; F1 BLOCKED; F10/F18
  не начинались.
- Секретов в дифе нет.

## 3. Прогоны
- `pytest -q` → **432 passed**.
- `ruff check .` → **All checks passed!**
- `for t in tests/*.mjs; node "$t"` → **10/10 OK**.
- `pytest -q tests/test_hedge_zero_risk.py` → **17/17 passed**.
- `pytest -q tests/test_routes.py` → **5 passed**.
- `git diff --check` → clean.
- `ld_*` в `web/`: `ld_equity`, `ld_journal_v2`, `ld_lang`, `ld_mode`,
  `ld_risk`, `ld_theme` — без изменений.

## 4. Итог
- F15 и F16 закрыты, обе фазы готовы к внешней проверке.
- F1 остаётся BLOCKED; F10 ждёт F1; F18 ждёт F10. Дальнейшие шаги — только
  по внешней приёмке/разблокировке данных.
