# SESSION REPORT · F15 · 2026-12-19 · dc5d123

Кодовый коммит F15: `dc5d123`
(`feat(ui): add B6a zones ladder, B6b signals feed and B7 desk tabs with hash deep links (F15)`).

## 1. Изменения
- `web/desk_v2.html`:
  - новая панель `#zonesP` (B6а): `#zoneSym`, `#zonesMeta`, `#zonesLadder`;
    `renderZones()` берёт уровни только из `DATA.symbols[].reversal_zones`
    последнего снимка, добавляет строку текущей цены и сортирует лестницу
    по убыванию; подпись «условная оценка после касания, не ордер»;
  - новая панель `#signalsP` (B6б): `#signalsFeed`; `renderSignals()` /
    `signalEntries()` собирают карточки только из фактических
    `engine_signal` снимка и `action` индикатора входа (`/api/indicator`),
    с чипами сигнала/скоры, условным планом (entry/SL/TP/RR) и явными
    блокировками (holdout, вето, kill-зона, отсутствие уровня входа);
  - новая панель `#deskPortfolioP` (B7): `#b7Tabs` с точными метками
    `ПОЗИЦИИ`, `РИСК-ЛИМИТЫ`, `ИСТОРИЯ СДЕЛОК`, `ПОТОК КАПИТАЛА` и
    четырёх панелей `#b7Positions`, `#b7RiskLimits`, `#b7TradeHistory`,
    `#b7CapitalFlow`; `selectB7()` + `renderB7()`;
  - открытые позиции — только записи журнала со `status !== "closed"`
    (это журнал планов, не позиции брокера); история и поток капитала —
    только `portfolioTrades()` / `portfolioData()` по закрытым сделкам;
  - риск-лимиты — из аддитивного read-only `/api/sizing` (макс./мин. риск,
    доля Келли, правило) с явными предупреждениями «выше лимита»/«ниже
    минимума», ошибка API — баннер, пустые лимиты — пустое состояние;
  - `activateTab(name, opts)` и `applyHash()`: deep-link
    `#desk/positions`, `#desk/risk-limits`, `#desk/trade-history`,
    `#desk/capital-flow` открывают вкладку деска и нужную панель при
    загрузке и на `hashchange`; клик по вкладке обновляет хэш; возврат
    на `#desk` сохраняет выбранную панель;
  - `renderZones()`/`renderSignals()` подключены к `render()`, `renderB7()`
    к `renderJournal()`, перерисовка на `ld:lang`; `esc()` на всех вставках.
- `web/i18n.js`: аддитивные ключи `v2.zones.*`, `v2.signals.*`, `v2.b7.*`
  в ru и en (53 ключа × 2, паритет проверен); добавлены `v2.ind.action.entry`
  и `v2.ind.action.watch`, использованные лентой сигналов.
- `web/components.css`: `.zladder`, `.zrow(.up/.down/.price)`, `.sigfeed`,
  `.sigitem(.can)`, `.b7tabs`, `.b7pane`, `.b7row`, `.b7risk-grid` +
  мобильная раскладка (≤640px); токены не переопределялись, reduced-motion
  сохранён.
- `tests/desk_f15_render_test.mjs`: runtime-смоuk F15 — deep-links и
  переключение панелей, сортировка лестницы зон с ценой и экранирование
  условия, сигналы с планом и блокировками, открытые позиции/история/поток
  капитала из журнала, риск-лимиты и предупреждения, ru→en, пустые
  состояния и ошибка `/api/sizing` с повторной загрузкой; ни одного
  выдуманного числа.
- `.github/workflows/ci.yml`: добавлен `desk_f15_render_test.mjs`
  (10-й node-тест).

## 2. Честность и сохранность
- Зоны и сигналы берутся только из фактического снимка/индикатора;
  вероятности реакции помечены как условная оценка, а не калибровка.
- Условный план помечен «не ордер»; нет статусов auto/live/trading/online;
  ордера не отправляются.
- Пустые состояния обязательны: нет зон/сигналов/журнала/лимитов →
  явная надпись, ноль выдуманных чисел; ошибки API — явный баннер.
- Equity/P&L не экстраполируются: поток капитала — только по закрытым
  сделкам журнала, с ясной подписью об источнике.
- C2-функции (`signal_from_features`, `lotsFor`, `tradePnl`, `tradeR`,
  `journalStats`) не изменены; `chain.py`, `tests/test_hedge_zero_risk.py`,
  `chain_*` не тронуты; `ld_*` ключи не переименованы и не добавлены;
  формулы/пороги не менялись; секретов в дифе нет.
- `config/costs.json` — `costs_measured=false` / `costs_source=assumption`;
  F1 BLOCKED.

## 3. Прогоны
- `pytest -q` → **432 passed**.
- `ruff check .` → **All checks passed!**
- `for t in tests/*.mjs; node "$t"` → **10/10 OK** (`desk_f15_render_test.mjs`
  добавлен десятым).
- `pytest -q tests/test_hedge_zero_risk.py` → **17/17 passed**.
- `pytest -q tests/test_routes.py` → **5 passed**.
- `git diff --check` → clean.
- `ld_*` в `web/`: `ld_equity`, `ld_journal_v2`, `ld_lang`, `ld_mode`,
  `ld_risk`, `ld_theme` — без изменений.

## 4. Следующее действие
- F16: a11y/360px/first-paint полировка + `docs/UI.md`, `docs/ENGINE.md`.
