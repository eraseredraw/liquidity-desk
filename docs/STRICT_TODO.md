# STRICT TODO — Liquidity Desk (HOME-3)

Дата: 31.12.2026. Строгий рабочий список по всем сообщениям владельца.
Статус: `[x]` сделано и проверено, `[~]` в работе, `[ ]` не сделано.
Правило: после каждого пункта — тест/проверка, затем коммит/пуш важного.

## P0 — чтобы продукт реально работал уже сейчас

- [x] **Скиллы установлены в проектный scope**
  - `~/.capy/drive/project-home/skills/`: `backtest-audit`, `lookahead-audit`,
    `market-data-hygiene`, `overfitting-control`, `performance-metrics`,
    `signal-evaluation` (aperiodic-io/quant-skills, MIT).
  - `clean`, `modern` (eraseredraw/awesome-design-skills, MIT).
  - Проверка: `find ~/.capy/drive/project-home/skills -name SKILL.md`.
- [x] **Запреты, мешавшие работе, убраны из правил** (live/Vembit API не
  запрещены при ключах владельца; секреты/HOLDOUT/фейковые результаты
  запрещены). Файлы: README, PRODUCT_SPEC, CHECKPOINT, VEMBIT_LAYER,
  TARGET_SYSTEM_ARCHITECTURE, SYSTEM_BRIEF.
- [x] **Стратегия с положительным OOS-ожиданием после издержек**
  - `D1 Breakout` (Donchian-20, 2×ATR stop, 4R target, 20 дней):
    train 518 сделок +0.0364R PF 1.067; OOS 351 сделка +0.0906R PF 1.181,
    WR 43.6%, 7/10 символов >0; 3× издержки +0.0392R; CI включает 0 —
    кандидат, не гарантия. Документ: `docs/D1_BREAKOUT_STRATEGY.md`.
  - Проверка: offline-тесты `tests/test_d1_breakout.py` (9).
- [x] **Точки входа на графике**
  - `/api/d1-signals`, `/api/entry-markers` (basis=d1_breakout), маркеры
    `D1 LONG/SHORT` на `/chart`, панель `D1 BREAKOUT · точки входа` на `/`.
  - Проверка: live curl `/api/d1-signals` (3 сигнала) и `/api/entry-markers`
    для DAX (1 маркер).
- [x] **Telegram-уведомления**
  - `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` настроены владельцем; тестовое
    сообщение отправлено (`True`); 3 текущих D1-сигнала отправлены (`sent=true`).
  - Дедупликация по signal id (`var/d1_alerts_state.json`), цикл
    `d1_breakout --loop --interval 300` запущен; dry-run в
    `var/alerts/outbox.log` при отсутствии токена.
- [x] **Дизайн-проход**
  - `web/redesign.css`: современная типографика, стеклянные панели, единые
    кнопки/фокус, пилюли навигации, карточки D1, адаптив; подключён на
    `/`, `/paper`, `/research`, `/chart`, `/screen`, `/strategy`.
  - Документ: `docs/DESIGN_PASS.md`; `test_ui_shell.py` обновлён под новый
    общий CSS.
- [x] **Агенты: скауты, сигнал, снайпер, риск, выход, судья, журнал**
  - `trading/agent_desk.py` — локальный детерминированный конвейер 10 мест
    (CHIEF, SCOUT, SIGNAL, SNIPER, RISK, EXIT, WHALE, RUG, VERIFY, JOURNAL)
    на реальных D1-сигналах; без сети, LLM и ордеров; дедуп по signal id;
    события в `var/agent_events.jsonl`.
  - Вызов из `d1_breakout.run_once`; CLI `python3 -m liquidity_desk.trading.agent_desk --once`.
  - Проверка: `tests/test_agent_desk.py` (2); live `/api/agents` →
    `seats_with_events=10`, 30 событий по 3 сигналам (все 10 мест).
- [x] **D1-сигналы автоматически попадают в виртуальную торговлю**
  - Добавлен независимый paper-счёт `d1_breakout` (`ACCOUNTS`,
    `STRATEGY_BY_ACCOUNT`, `STRATEGY_VERSIONS`, нормализация state);
    `d1_breakout.run_once` вызывает `paper_engine.place_order` через тот же
    Risk Engine (risk 0.5%, market, SL/TP из сигнала, дедуп по `signal_id`,
    повтор вето не чаще раза в час).
  - В `/api/d1-signals` и D1-панели `/` видны `paper_status`, лот, ордер и
    исход; в `/paper?account=d1_breakout` — полный терминал со всеми
    счетами и таблица «Сигналы счёта (включая вето)»; каждый сигнал
    (opened или rejected Risk Engine) пишется в `signals` счёта
    (`record_signal_decision`); `--no-paper` отключает авто-размещение.
  - Проверка: `tests/test_d1_breakout.py` (16), `test_paper_lifecycle.py`,
    полный offline-safe прогон **918 passed, 2 skipped, 4 deselected**;
    ruff clean; 13 Node render-тестов OK.
- [x] **Чистка `/chart` от визуального мусора**
  - Убраны маркеры агентских событий с графика (остались в списке событий);
    зоны и условные входы ограничены двумя ближайшими уровнями без жёлтых
    подписей на оси цен; D1-стрелка и вход/стоп/цель не перекрываются
    стопкой. `tests/b2_b3_render_test.mjs` обновлён под новый контракт.
- [x] **MTF: не только D1, но и H4/H1/M15**
  - `liquidity_desk/trading/mtf_signals.py`: H4 EMA pullback, H1 Zone Liquidity,
    M15 ORB/EMA pullback по закрытым барам; маркеры на `/chart`, панель на `/`,
    `/api/mtf-signals`, Telegram-алерты с дедупом.
  - Отдельный paper-счёт `intraday` (risk 0.25%, тот же Risk Engine, дедуп,
    вето-кулдаун); каждый сигнал включая вето — в журнале `signals`;
    `/paper?account=intraday` и переключатель счетов.
  - Проверка: `tests/test_mtf_signals.py` (7); targeted 77 passed; ruff clean;
    13 Node OK; каталог 896 Python-тестов; живой сигнал USDJPY M15 открыт.
- [x] **Коммит и пуш текущего результата** (D1 paper + MTF + chart cleanup + docs):
  `3f81592` в `origin/main`; CI success (run `52916377992`).

## P1 — рабочая система и деньги

- [x] **Проверить D1 на виртуальной paper-системе**: `research/d1_validation.py`
  прогоняет 351 OOS-событие через настоящий `paper_engine` (equity $100k,
  risk 0.5%): 351 закрыто, 0 вето, avg **+0.1046R**, WR 41.3%, PF 1.207,
  paper-издержки 0.0066R. Scorecard **10/10** (см. `reports/d1_validation.json`,
  `docs/D1_BREAKOUT_STRATEGY.md`).
- [x] **Оценка исходов D1-сигналов**: `d1_breakout.grade_signals()` +
  CLI `--grade` грейдит pending-маркеры по будущим D1-барам (hit/miss/time,
  outcome_r, stop-first); `tests/test_d1_breakout.py`; статус виден в
  `/api/d1-signals` и на графике.
- [x] **Больше точек входа без потери качества**: H4 Donchian проверен на
  2y H1→H4 — OOS отрицательный (лучший вариант около нуля/минуса), не
  добавлен; добавлен MTF H4/H1/M15 research/paper-сканер (`mtf_signals.py`,
  счёт `intraday`) для нижних таймфреймов; M15/Vembit
  остаются research/paper-only до положительного paper OOS; D1 — основной
  кандидат с положительным scorecard.
- [x] **Telegram-бот**: `/d1`, `/signals`, `/status`; env-fallback
  `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID` (без `data_source.json`);
  long-polling бот запущен; `tests/test_d1_breakout.py` проверяет `cmd_d1`;
  дедуп алертов в `d1_breakout` по signal id.
- [x] **0.01 лот и разгон**: `min_lot_required_deposit` добавлен в
  D1-сигналы, панель `/` и Telegram (риск/депозит для 0.01 лота при 0.5%
  риска); пример: DAX ~$1 336, EURUSD ~$2 647, XAUUSD ~$36 690 — Risk Engine
  не ослаблен, малый депозит честно получает вето.
- [x] **Применить quant-скиллы к D1**: scorecard/paper replay воспроизводимы;
  DSR прогнан скриптом `overfitting-control/scripts/dsr.py` (N=64, n=351):
  DSR 0.120, не проходит 95% — честная поправка на multiple testing
  зафиксирована в `docs/D1_BREAKOUT_STRATEGY.md`.
- [x] **Vembit**: слой остаётся в `/research` (15 стратегий, чекбокс);
  D1 golden cross проверен — OOS отрицательный (-0.215R), как источник
  сигналов не подключён; API/аккаунт не запрещены, но ключей нет.

## P2 — продукт и UX

- [x] **Живой скриншот/визуальная проверка**: установлен Playwright Chromium
  (`/root/.capy/work/pw`), сняты реальные скриншоты 390×844 и 1280×900 для
  `/`, `/chart`, `/paper?account=d1_breakout`, `/research`, `/screen`;
  JS-ошибок нет, горизонтального переполнения нет (кроме намеренных
  скролл-лент и таблиц в скролл-панелях).
- [x] **Упростить главную**: D1 scorecard перенесён во вкладку ГЛУБЖЕ
  (`data-deep="scorecard"`), УСЛ и «Индикатор входа» свёрнуты в `<details>`;
  D1/MTF-панели видны только на вкладке ПЛАН. Первый экран: свежесть,
  решение hero, D1-сигналы, MTF-сигналы, план «что делать сейчас».
- [x] **Мобильная проверка** `/`, `/chart`, `/paper`, `/research`, `/screen`:
  найден и исправлен реальный баг — grid-колонка `main` растягивалась под
  широкую ленту инструментов, из-за чего карточки D1 обрезались справа
  (448px при 390px экране). Фикс: `main{grid-template-columns:minmax(0,1fr)}`
  в desk_v2/faq/chart/desk, перенос бейджей `.d1-head .badge`, перенос
  текста в `.evrow .sub` на /chart. Проверено Playwright-замером ширин.
- [x] **Честная OOS-проверка MTF-моделей + гейтинг live-сканера**:
  `research/mtf_validation.py`, `reports/mtf_validation.json`,
  `docs/MTF_VALIDATION.md`. H4 EMA (1/10), H1 EMA (1/10), M15 EMA (1/10)
  и H1 Zone (F9/F9b NO-GO) убраны из live-эмиссии; live-сканер эмитит только
  M15 ORB (9/10: OOS +0.146R, n=156; paper +0.150R, n=122). Train-only sweep
  не нашёл устойчивого edge у H4/M15 EMA.
- [x] **Hero главной синхронизирован с D1/MTF-сигналами**: `paintHero()`
  показывает активные D1-сигналы и валидированную M15 ORB вместо
  противоречивого «Сейчас входить некуда»; research-only модели в hero не
  попадают; ru/en ключи добавлены; проверено Playwright.
- [x] **Удалить/пометить legacy**: проверено по `webui.py` — HTML отдаётся
  только через `_page(...)`, статических mount'ов нет; `web/index.html`,
  `web/desk.html`, `web/dashboard.html`, `web/tradingview.html`,
  `web/legacy/dashboard.html` не маршрутизируются и помечены комментарием
  `LEGACY: not routed`; список активных маршрутов — в
  `docs/LEGACY_PAGES.md`. Удалять их пока нельзя без переписывания старых
  render-тестов.
- [x] **Грейдинг MTF-сигналов**: `grade_signals()` / `--grade` / авто в
  `--loop`; исходы видны в API и на карточках `/`; первый live-исход
  USDJPY M15 EMA pullback — miss −1.00R.
- [x] **Обновить docs/README, TASKS, CHECKPOINT** по каждому этапу: PROGRESS/STRICT_TODO/TASKS/README/CHECKPOINT/MTF_VALIDATION/LEGACY_PAGES обновлены в этой сессии.

## Definition of Done для текущего этапа

- [x] Все 10 мест агентов имеют реальные события по D1-сигналам.
- [x] `pytest` offline-safe зелёный, `ruff check .` clean, Node render-тесты OK.
- [x] `git status` чистый после коммита, `origin/main` обновлён, CI success.
- [x] В ответе владельцу: что работает, какие сигналы ушли в TG, что осталось.
- [x] Scorecard D1: **10/10 положительных проверок** (`reports/d1_validation.json`),
  с честной оговоркой DSR 0.120 (N=64) — не доказательство edge.


## Чистка и F1 measured costs (31.12.2026, ветка cleanup/f1-measured-costs)

- [x] F1: конвертер MT5 экспорта с provenance + `slippage_pct`; `measured=true` только при валидном экспорте; без экспорта — BLOCKED/assumption.
- [x] F1 delta: пересчёт F9/F9b на measured costs с дельтой vs assumption; BLOCKED без env, immutable отчёты не тронуты.
- [x] Удалён мёртвый `paper_trading.py` и его тест; обновлены README/доки.
- [x] M5 sniper убран из активных путей/алертов, research-бенч сохранён.
- [x] `backtest_grid.json` помечен stale sidecar; `/api/gates` показывает `snapshot_generated`, возраст и stale.
- [x] `POSITION_MANAGEMENT_SPEC.md` помечен design-only (не в активном backlog).
- [x] Heatmap `/heat` работает и виден из главной; forward paper scoreboard останавливает demoted-модели.
- [x] Vembit: вторая волна ресёрча — `research/vembit_wave2.py`, `reports/vembit_wave2.json` (перегенерирован после boundary purge), 0 strict survivors (M15 2640 trial'ов, H1 810), промоушена нет; watchlist только v_ichimoku_cloud_breakout H1+trend (research-only, M15 watchlist пуст). См. `docs/VEMBIT_LAYER.md` §8.

- [x] Legacy-страницы удалены (index/desk/dashboard/tradingview/legacy + 2 render-теста), ссылки/аудит/доки обновлены.
- [x] M5 sniper возвращён в активные пути по решению владельца; research NO-GO остаётся, paper/watch без заявления прибыльности.
- [x] `/paper` по умолчанию открывает активный счёт `d1_breakout`, а не пустой `single_entry`.
