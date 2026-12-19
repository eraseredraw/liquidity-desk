# UI (F16)

Единый UI-каркас Liquidity Desk: дизайн-токены, общие компоненты, оболочка
(меню/темы/язык/статус-бар) и страницы. Документ описывает контракты, которые
проверяются тестами (`tests/test_ui_shell.py`, `tests/test_ui_modes.py`,
`tests/b2_b3_render_test.mjs`).

## 1. Страницы

| Путь | Файл | Назначение |
|---|---|---|
| `/` | `web/desk_v2.html` | Главная DECISION: «что делать сейчас», условные сценарии (УСЛ), индикатор входа, журнал планов, вкладка «ГЛУБЖЕ» (DEV→OOS→HOLDOUT, advice, pyramid, verdict archive, калибровка, breaks), настройки капитала/риска. `/desk` и `/v2` → 307 на `/`. |
| `/screen` | `web/screen.html` | Скринер: лента инструментов `#strip` (B2), бейджи валидации, sparkline 48 H1, Δ24Ч, таблица метрик, фильтры/сортировка, клик → `/chart?symbol=`. |
| `/chart` | `web/chart.html` | Один инструмент: свечи + зоны + уровни, маркеры событий/алертов/входов с поповером (B3), панель «События на графике», тезис/вердикт/исход/ревью, условные сценарии, индикатор входа. |
| `/reviews` | `web/reviews.html` | Постмортемы вердиктов по инструментам: что ожидалось vs факт, почему не сработало. |
| `/faq` | `web/faq.html` | Справка: как читать цифры, протокол holdout, предупреждения. |
| `/classic` | `web/dashboard.html` | Классический глубокий дашборд (legacy, оставлен для сравнения; `/classic` доступен, кнопки в основном меню нет). |
| `/desk`, `/tv` | `web/desk.html`, `web/tradingview.html` | Legacy, 307-редиректы на `/`. |

Страницы не объявляют собственных `:root`-переменных (проверяется тестом) и
подключают общие ассеты: `/tokens.css`, `/components.css`, затем
`/i18n.js`, `/mode.js`, `/shell.js` (активные страницы); кроме `/screen`
(лента встроена) — ещё `/strip.js`.

## 2. Дизайн-система

### Токены — `web/tokens.css` (единственный `:root`)

- Палитра темы `oxide` (по умолчанию): `--bg`, `--surface`, `--surface2`,
  `--line`, `--dom`/`--dom2`, `--acc`, `--good`, `--short`, `--warn`,
  `--text`, `--mut`, `--dim`; compatibility-алиасы (`--raised`, `--ink`,
  `--panel`, `--border`, `--green`, `--red`, `--amber`, `--long`) резолвятся
  из базовых токенов.
- Тема `fable`: `html[data-theme="fable"]` переопределяет те же переменные.
- 10 мест AI-деска (B5) `--seat-*`: CHIEF `#b48cf0`, SCOUT `#35d6e8`,
  SIGNAL `#f0a35e`, SNIPER `#f07a7a`, RISK `#4ade80`, EXIT `#a78bfa`,
  WHALE `#e8d05e`, RUG `#7aa2f7`, VERIFY `#5eead4`, JOURNAL `#93c5fd`.
- График: `--chart-bg`, `--chart-text`, `--chart-grid`, `--chart-border`,
  `--glow-long`, `--glow-short`, `--glow-accent`.
- Радиусы (`--radius-*`), отступы (`--space-*`), числовая типографика
  (`--fs-num-*`), label-tracking/transform.

### Компоненты — `web/components.css`

Только потребляет переменные из `tokens.css`, свои `:root` не объявляет.
Содержит: `.panel`, `.card`, `.kv`, `.stat`, таблицы/`.tblwrap`, бейджи
валидации, `.strip`/лента B2, `.event-popover`, статус-бар B9, адаптив
`<=768px`, `prefers-reduced-motion`, кнопку меню (pill + hamburger/шеврон,
hover/focus/open; на узких экранах `display: contents` с полноширинной
панелью).
- F13–F15 добавили `.pf-*` (B4 — портфель по закрытым сделкам),
  `.seats-*`/`.evstream`/`.evitem` (B5/B6в — места и поток событий),
  `.zladder`/`.zrow`/`.sigfeed`/`.sigitem`/`.b7tabs`/`.b7pane`/`.b7row`/
  `.b7risk-grid` (B6а/B6б/B7 — зоны, сигналы, вкладки портфеля).
- F16: глобальный `:focus-visible`, `.ld-skip`, брейкпоинт 360px и
  `content-visibility` для внеэкранных панелей. Свои `:root`-переменные
  по-прежнему не объявляются.

## 3. Оболочка — `web/shell.js` (B1 + B9)

- **B1 — меню.** Одноуровневый dropdown с подменю (на `<=768px` —
  аккордеон), 2 уровня навигации. Пункты без маршрута остаются видимо
  disabled с тегом «скоро». Клавиатура: `Esc`, стрелки/Tab-фокус, возврат
  фокуса на кнопку. Пункты: Обзор (`/`), Рынок (скринер `/screen`, график
  `/chart`, карта зон «скоро»), Зоны (развороты/пробои «скоро»), Агенты
  (места/пайплайн/LLM-ревью/оракул «скоро»), Валидация (DEV/OOS/HOLDOUT,
  WF-реплей, Brier, `/reviews`, калибровка — пункты «скоро»), Журнал
  (планы/закрытые/экспорт «скоро»), Система (капитал/алерты «скоро»,
  `/api/health` как «источники», `/faq`).
- **Пилюля дескa.** «N мест · research/demo» (`#ldDeskPill`, `role="status"`).
- **Часы.** UTC-время + сессия (Азия/Лондон/NY) по часу UTC.
- **Темы.** `ld_theme` в `localStorage` (`oxide` / `fable`), кнопка
  переключения.
- **Язык.** `web/i18n.js`: ru (по умолчанию) / en; `data-i18n`,
  `data-i18n-placeholder`, `data-i18n-aria`; переключатель в меню.
- **B9 — статус-бар.** Источники `/api/health` + `/api/healthz`: свежесть
  (`ok` / `stale` после 90 мин), источник, число замещённых
  (`substituted_count`) и без источника (`no_source_count`), серверное время.
- **`focusSym(sym)`** — публичный хук `window.LD_SHELL.focusSym`: скроллит к
  карточке инструмента и шлёт событие `ld:focus-symbol` (используется
  кликом из ленты `/screen` и переходом на `/chart?symbol=`).

`mode.js` определяет режим отображения (research/demo vs живой), `i18n.js` —
словари. `shell.js` не инжектит CSS-правила и не объявляет переменных.

### Журнал планов

- UI по-прежнему пишет `ld_journal_v2` в `localStorage` (C2), но каждое
  изменение зеркалится в `PUT /api/ui-journal` (`var/ui_journal.json`) и при
  загрузке страницы журнал подтягивается с сервера — переживает перезагрузку
  и доступен с телефона. Экспорт/импорт — JSON-файл, импорт мержит по `id`
  через `POST /api/ui-journal/import`. В записи хранятся план, факт выхода,
  R, деньги, `setup`, `comment`, `forecast_id`; сводка `stats` — по символам
  и setup.
- Wait-карточки подписаны «условный план (не сигнал)»; если минимальный лот
  0.01 не влезает в риск, показывается необходимый депозит.

### Мобильная версия (≤640px)

- Одна колонка: `.grid`/`.stats` → 2 колонки, `.two`/`.grid2` → 1; панели
  и карточки с меньшими отступами.
- Шапка: меню-бар на всю ширину, пилюля «N мест» скрыта, часы прижаты
  вправо; хлебные крошки и источник/счётчики статус-бара скрыты, остаются
  свежесть и время сервера.
- Лента B2: карточки 148px (136px на ≤380px), горизонтальный scroll-snap,
  фильтры — отдельная прокручиваемая строка.
- `/screen`: таблица не форсирует 980px; скрыты ATR%, VS РЫНОК, ТРЕНД,
  ВХОД и ЛОТ, остаются символ, цена, Δ24Ч, сигнал, R:R и sparkline.
- `/chart`: график 52vh (min 300px), селектор символа на всю ширину,
  легенда компактнее; `/reviews` — таблица в горизонтальном скролле внутри
  панели; `/faq` — hero в одну колонку, широкие таблицы скроллятся.

## 4. Блоки B2/B3 (F12)

- **B2 — лента инструментов (`/screen` и общая `web/strip.js`).** На
  `/screen` — `#strip`: карточка на символ с бейджем валидации
  (`HOLDOUT OK` / `ПЕРЕОБУЧЕН` / `НЕТ ДАННЫХ`), SVG-sparkline по 48
  H1-свечам, Δ24Ч. На `/`, `/chart`, `/reviews`, `/faq` та же лента
  монтируется в `[data-ld-strip]` скриптом `web/strip.js`: фильтры по
  классу (`ВСЕ/FX/JPY/МЕТАЛЛ/ИНДЕКС/КРИПТА`), live-цена из
  `/api/market/quotes`, автообновление 120 с, сохранение горизонтального
  скролла, скелетон при загрузке. Клик по карточке вызывает
  `LD_SHELL.focusSym` и ведёт на `/chart?symbol=...`. Контракт проверяют
  `tests/test_ui_shell.py` и `tests/strip_render_test.mjs`.
- **B3 — события графика (`/chart`).** Маркеры из
  `/api/entry-markers?source=all&limit=120`, `/api/alerts`,
  `/api/desk/events`; клик по маркеру открывает `#markerPopover`; панель
  `#eventsPanel` («События на графике») с честным пустым состоянием.

## 5. Блоки B4–B8 (F13–F15)

- **B4 — портфель (`#portfolioP`).** Кривая накопленного P&L строится только
  по закрытым сделкам журнала (`portfolioTrades()` / `portfolioData()`);
  открытые планы исключены, пустой журнал даёт пустое состояние без чисел.
  Точки SVG кликабельны и доступны с клавиатуры.
- **B5 — места деска (`#agentsP`).** 10 карточек из аддитивного
  `GET /api/agents`; активность выводится только из записей
  `chain.load_events` (`events_count`, `state="events_recorded"|"no_events"`,
  `last_event`). Места без событий приглушены; статусов
  online/active/auto/live/trading нет, `orders_sent=false`, `read_only=true`.
- **B6а — лестница зон (`#zonesP`).** Уровни только из
  `DATA.symbols[].reversal_zones` последнего снимка + строка текущей цены,
  сортировка по убыванию. Вероятность реакции подписана как условная оценка
  после касания, не калибровка и не ордер.
- **B6б — лента сигналов (`#signalsP`).** Только фактические `engine_signal`
  снимка и `action` индикатора входа (`/api/indicator`); чипы сигнала и скора,
  условный план entry/SL/TP/RR с меткой «не ордер», явные блокировки
  (holdout, вето, kill-зона, нет уровня входа).
- **B6в — поток событий (`#eventsP`).** Последние записи `/api/desk/events`
  с UTC-временем, чипом места и `esc(text)`; пустое состояние и баннер ошибки.
- **B7 — вкладки портфеля (`#deskPortfolioP`).** Метки `ПОЗИЦИИ`,
  `РИСК-ЛИМИТЫ`, `ИСТОРИЯ СДЕЛОК`, `ПОТОК КАПИТАЛА`; deep-link
  `#desk/positions`, `#desk/risk-limits`, `#desk/trade-history`,
  `#desk/capital-flow` работает при загрузке, на `hashchange` и при клике.
  Открытые позиции — только журнал планов; история и поток капитала — только
  закрытые сделки; риск-лимиты — из `/api/sizing` с предупреждениями
  «выше лимита»/«ниже минимума». Навигация с клавиатуры: стрелки/Home/End,
  `role="tab"`, `aria-controls`, `tabindex` по принципу roving.
- **B8 — тосты (`LD_SHELL.toast`).** `role="status"|"alert"`, автоудаление;
  тост появляется только на новые события потока.

## 6. Данные на экране (аддитивные API)

| API | Что отдаёт |
|---|---|
| `/api/overview` | снимок по инструментам, `validation` (DEV/OOS/HOLDOUT, `holdout_ok`), проекция, индикатор |
| `/api/symbols` | единый источник `core/symbols.py` (Yahoo-тикер, contract, quote, sl_buf, tp_buf, zone/hold/k/filter, currencies) |
| `/api/health`, `/api/healthz` | свежесть/источники/счётчики fidelity, авто-грейдинг (`last_grade_at`, `last_grade_error`, `pending_symbol_outcomes`) |
| `/api/status`, `/api/gates` | параметры и holdout-гейты по инструментам |
| `/api/indicator` | композитный скор 0–100, гейты, условный план, `verified_edge` |
| `/api/projection` | условные сценарии вверх/вниз (`conditional=true`, `executed=false`) |
| `/api/setups`, `/api/sizing` | сетапы + бэктест; сайзинг |
| `/api/desk/events`, `/api/alerts`, `/api/entry-markers` | события/алерты/маркеры для B3/B6в |
| `/api/agents` | read-only ростер 10 мест; активность только из записей событий, `orders_sent=false`, `read_only=true`, `mode="research/demo"` (F14) |
| `/api/ui-journal` | зеркало журнала планов: `GET`/`PUT`, импорт через `POST /api/ui-journal/import`; ключ `ld_journal_v2` не переименован |
| `/api/verdict-log`, `/api/verdict-review`, `/api/calibration`, `/api/replay-report`, `/api/replay-pnl` | архив вердиктов, ревью, калибровка, реплей |

## 7. C2-контракты UI (не менять)

- `lotsFor` / расчёт лота в `desk_v2.html` (equity, risk %, contract, quote).
- `tradePnl`, `tradeR`, `journalStats` — формулы журнала.
- `localStorage`-ключи: `ld_journal_v2`, `ld_equity`, `ld_risk`,
  `ld_theme`, `ld_lang`, `ld_mode`.
- Формулы/пороги и C2-функции не менялись в F13–F16; новые блоки только
  читают снимок, журнал и лимиты и не отправляют ордера.
- `SPECS` в `desk_v2.html` совпадает с серверной таблицей
  `SYMBOL_SPECS` (зафиксировано `tests/test_symbols.py`).
- Поповер и панели показывают «наблюдение»/«условно, не ордер», когда
  инструмент не прошёл holdout или сценарий не является ордером.

## 8. Доступность, 360px, первый кадр (F16)

- **A11y.** Скип-линк `.ld-skip` → `#main` (`v2.a11y.skip`, ru/en), виден
  при фокусе. Глобальный `:focus-visible` для кнопок, `select`, ссылок и
  `[role="tab"]` (контур из `--dom`, offset 2px). B7-вкладки — `role="tab"`
  с `aria-controls` и `aria-labelledby` на панелях `role="tabpanel"`,
  `aria-selected`, roving `tabindex` (0 у активной, −1 у остальных),
  переключение стрелками/Home/End с переносом DOM-фокуса. `aria-label`
  tablist локализован (`v2.b7.tablist.aria`). Области `#zonesLadder`,
  `#signalsFeed`, `#b7RiskLimits` стартуют с `aria-busy="true"` и сбрасывают
  его после отрисовки/загрузки сайзинга.
- **360px.** `@media (max-width: 360px)`: вкладки B7 прокручиваются
  горизонтально без переноса, уменьшены отступы `.zrow`/`.sigitem`/`.b7row`,
  сетка риск-лимитов в одну колонку, уплотнены `.grid`/`.kv`/`.panel`.
  Шире — существующие брейкпоинты 768/640/380px без горизонтального
  переполнения (`overflow-x: clip`).
- **Первый кадр.** Критический CSS остаётся инлайн в `<head>`; `i18n.js`,
  `mode.js`, `shell.js` подключены синхронно намеренно (без `defer`), чтобы
  не было вспышки подробностей до применения языка/режима. Внеэкранные
  панели `#tabDeep`, `#zonesP`, `#signalsP`, `#deskPortfolioP` получили
  `content-visibility: auto` + `contain-intrinsic-size: auto 320px`.
  До прихода данных показываются честные скелетоны («читаю уровни…»,
  «читаю сигналы…», «загрузка…»), а не выдуманные числа. `mode.js` намеренно
  без `defer` — комментарий в файле объясняет отсутствие FOUC.

## 9. Проверка

```bash
pytest -q tests/test_ui_shell.py tests/test_ui_modes.py tests/test_symbols.py
node tests/b2_b3_render_test.mjs
node tests/strip_render_test.mjs
node tests/desk_v2_render_test.mjs
node tests/desk_agents_render_test.mjs
node tests/desk_f15_render_test.mjs
```

Live: `bash scripts/restart_webui.sh` → `http://localhost:8000`
(`/`, `/screen`, `/chart`, `/reviews`, `/faq`, `/tokens.css`,
`/components.css`, `/shell.js`, `/strip.js`).
