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
- [x] **MTF H4/H1/M15**: новый `liquidity_desk/trading/mtf_signals.py` (H4 EMA pullback, H1 Zone Liquidity, M15 ORB/EMA pullback), маркеры на `/chart`, панель на `/`, Telegram с дедупом и бот `/mtf`/`/signals`, API `/api/mtf-signals`, отдельный paper-счёт `intraday` (risk 0.25%, каждый сигнал включая вето — в журнале `signals`); 10 мест агентов теперь пишут события и по MTF-сигналам.

- [x] **Агенты знают статус валидации моделей (31.12)**: CHIEF/VERIFY для M15 ORB пишут «9/10, OOS +0.146R n=156, кандидат, не гарантия», для research-only моделей — «не прошла OOS-проверку, research-only»; тест `test_mtf_seats_reflect_validation_status` в `tests/test_agent_desk.py`.
- [x] **Грейдинг MTF-сигналов (31.12)**: `mtf_signals.grade_signals()` + CLI `--grade` + автоматический грейдинг в `--loop`; исходы (hit/miss/time, outcome_r) видны в `/api/mtf-signals` и на карточках MTF на `/`. Первый live-исход: USDJPY M15 EMA pullback — miss −1.00R. Тест в `tests/test_mtf_signals.py`.
- [x] **Legacy-страницы помечены (31.12)**: проверено, что `webui.py` отдаёт HTML только через `_page(...)`; `web/index.html`, `desk.html`, `dashboard.html`, `tradingview.html`, `legacy/dashboard.html` не маршрутизируются, помечены комментарием `LEGACY: not routed` и описаны в `docs/LEGACY_PAGES.md` (активные маршруты + причина, почему файлы пока не удалены — старые render-тесты).
- [x] **Hero главной учитывает D1/MTF-сигналы (31.12)**: раньше при отсутствии legacy-снимка hero писал «Сейчас входить некуда», хотя ниже были D1/MTF-точки входа. Теперь `paintHero()` показывает «Есть точки входа: DAX · D1 LONG, XAUUSD · D1 SHORT, …» по активным D1-сигналам и валидированной M15 ORB (research-only EMA/Zone в hero не попадают); ключи `v2.hero.signals/signalsWhy` в ru/en. Проверено Playwright: текст hero совпадает с сигналами.
- [x] **Главная упрощена + мобильный фикс (31.12)**: D1 scorecard переехал во вкладку ГЛУБЖЕ (`data-deep="scorecard"`), УСЛ и «Индикатор входа» свёрнуты в `<details>`, D1/MTF-панели видны только на вкладке ПЛАН. Реальный мобильный баг: grid-колонка `main` растягивалась под широкую ленту, карточки D1 обрезались справа (448px на 390px) — исправлено `grid-template-columns:minmax(0,1fr)` в desk_v2/faq/chart/desk, переносом `.d1-head .badge` и `.evrow .sub`. Проверено Playwright Chromium 390×844 и 1280×900 (скриншоты в `/root/.capy/work/pw`, 0 overflow/JS-ошибок).

- [x] **MTF OOS-валидация и гейтинг сканера (31.12)**: `research/mtf_validation.py` + `reports/mtf_validation.json` + `docs/MTF_VALIDATION.md`. Результаты: H4 EMA pullback 1/10 (OOS −0.058R, n=1108), H1 EMA pullback 1/10 (OOS −0.114R, n=2095), M15 EMA pullback 1/10 (OOS −0.044R, n=526), H1 Zone Liquidity — F9/F9b NO-GO; **M15 ORB — 9/10** (OOS +0.146R, n=156, PF 1.25, WR 41.7%, paper replay +0.150R, n=122, 34 вето; провален только train). Train-only sweep не спас H4/M15 EMA. Live-сканер `mtf_signals.py` теперь эмитит только M15 ORB (07:00 UTC), H4/H1/M15 EMA удалены из live-эмиссии и остались research-only; UI переименован в «MTF · M15 ORB». Тесты: `test_mtf_signals.py` (обновлён под валидированный набор), `test_mtf_validation.py` (5).

Последний код-коммит: см. `git log` (MTF validation + gated scanner).

## Текущее состояние (проверено)

- После D1-этапа полный offline-safe прогон: **918 passed, 2 skipped, 4 deselected**; CI run `52914816581` — success.
- После MTF-этапа targeted-прогон: **77 passed**; затем +8 `test_mtf_signals`; ruff clean; 13 Node render-тестов OK; каталог — 897 Python-тестов. CI по коммиту `3f81592` — success (run `52916377992`).
- `ruff check .` — clean; 13 Node render-тестов — OK; каталог тестов — 896 Python-тестов.
- Живые сервисы: webui `http://127.0.0.1:8000/`, D1 loop `--interval 300`, Telegram-бот polling, MTF loop (запускается после пуша).
- Текущие D1-сигналы в `d1_breakout`: XAUUSD sell 0.02 лот (open), EURUSD sell 0.37 лот (open), DAX buy — `rejected` Risk Engine `max_concurrent 2 >= 2` (повтор после кулдауна).
- Текущие MTF-сигналы в `intraday`: USDJPY M15 EMA pullback sell — open 7.66 лот (risk 0.25%, $250).
- `single_entry` и `lot_acceleration` не тронуты.

## Правило на будущее

После каждого изменения: обновить этот файл/`STRICT_TODO.md`, прогнать только затронутые тесты + `ruff` + затронутые Node-тесты, затем коммит/пуш. Полный suite — только когда меняется общий код.


## Сделано (31.12.2026, ветка cleanup/f1-measured-costs)

- [x] **F1 measured costs (opt-in)**: `build_measured_costs.py` (MT5 M1 экспорт + broker spec → measured JSON с provenance, p95 spread, span ≥180d, fail-loud), `slippage_pct` + provenance в `costs.py`/`validate_costs.py`, 6-я проверка `check_f1_ready.py`. Без экспорта F1 остаётся **BLOCKED**, `measured=false`.
- [x] **Delta F9/F9b на measured costs**: `research/measured_costs_delta.py` — BLOCKED без `LD_MEASURED_COSTS`, ничего не пишет; immutable `reports/f9*_validation_report.json` не перезаписываются.
- [x] **Чистка**: удалён `paper_trading.py` + тест (дубль `paper_engine.py`); M5 sniper убран из `sentinel.DEFAULT_CONFIG`, `strategy_registry`, `advice.py`/`strategy.py`, оставлен research-бенчем; `backtest_grid.json` помечен stale sidecar без перегенерации, `/api/gates` отдаёт `snapshot_generated`; `POSITION_MANAGEMENT_SPEC.md` — design-only.
- [x] **Heatmap починен**: восстановлен runtime-кэш `var/cache/lock/*_1h_2y.json`; `/heat` не блокируется `/api/zones-map`, читает `?symbol=&window=`, ссылка `HEAT` на главной; Playwright desktop/mobile OK.
- [x] **Forward paper scoreboard**: `core/paper_scoreboard.py`, `/api/paper/scoreboard`, панель на `/paper`; `collecting` (<20 closed), `active` (avg>0), `demoted` (avg≤0); `d1_breakout`/`intraday` не эмитят новые входы у demoted-модели.
- [x] **Vembit вторая волна**: `research/vembit_wave2.py` + `reports/vembit_wave2.json` + тесты; отчёт перегенерирован после boundary purge (31.12): M15 60d 2640 trial'ов, 282 train-positive, 0 strict, watchlist пуст; H1 2y 810 trial'ов, 90 train-positive, 0 strict, watchlist только `v_ichimoku_cloud_breakout` H1+trend (+0.0306/+0.0147/+0.0417R, PF 1.027, p=0.783, q=0.904). Промоушена нет; слой research-only.
- [x] Документы: `docs/CLEANUP_REPORT.md`, `CHANGELOG.md`, обновлены README, docs/README, REPOSITORY_STATE_REPORT, POSITION_MANAGEMENT_SPEC.

- [x] **M5 sniper возвращён по решению владельца (31.12.2026)**: восстановлены `advice.py`, `strategy.py`, `strategy_registry.py`, `sentinel.py`; `config/sentinel_config.json` `m5.enabled=true` с пометкой, что research NO-GO остаётся и прибыльность не заявляется; `test_ny_open` снова проверяет маршрутизацию m5.
- [x] **PR #1 и PR #2 смержены в main** (`3d86fce`, `dcf5bcd`); follow-up финальность H1→D1 в main; FX Yahoo пятничный close-hour бар (21:00 EDT / 22:00 EST) учтён в `expected_last_bar_start` (`6a26213`).
- [x] **Follow-up после мержа PR #1**: H1→D1 fallback использует `request_started_at` (старт запроса) и требует фактического наличия бара ожидаемого последнего часа сессии; missing final hour / midnight-straddling снимки fail-closed, тесты добавлены.
- [x] **Ревью PR #1 (round 3) исправлено**: H1→D1 fallback (`_daily_rows_from_h1`) требует `day + 86400 <= fetched_at`, иначе день не допускается; тест с pre-midnight снимком добавлен.
- [x] **Ревью PR #1 (round 2) исправлено**: exit-свечи 15m/D1 допускаются только закрытые на момент снимка (`bar_time + interval <= fetched_at`, свежесть ≤ `PAPER_MAX_BAR_AGE_S`), stale D1 fail-closed; tick loop обновляет `1d/6mo` и `1h/6mo` по TTL 1ч; backfill архива применяет ту же финальность (59 частичных баров вычищены).
- [x] **Первый закрытый forward-paper трейд (31.12 09:47 UTC)**: после включения per-account timeframes и max-hold выходов `intraday` GBPUSD закрыт по TP с `closed_r=+1.6384`; scoreboard: `intraday` 1 closed / 1 open, `d1_breakout` 2 open, остальные `collecting`. Автотик webui (`LD_PAPER_TICK_S=3600`, `LD_PAPER_AUTO=1`) теперь реально закрывает сделки и пополняет scoreboard.
- [x] **Ревью PR #1 (round 1) исправлено**: delta пиннится к тем же свечам и отклоняет SAMPLE_MISMATCH; measured slippage не протекает на непокрытые символы; Vembit split purge границ + проброс ошибок costs (отчёт перегенерирован); сканер M15 сам пишет бары в архив; max-hold time exits в paper engine (D1 20 дней, M15 32 бара) на правильных таймфреймах; single_entry auto tick уважает demoted.
- [x] **Архив истории баров**: `data/bar_archive.py` + хук в `mtf_signals --loop`, `var/history` (279 182 бара из кэшей 15m/H1/5m), тесты `tests/test_bar_archive.py`; M15 ORB можно перепроверять на растущей истории.
- [x] **DST-проверка M15 ORB (31.12)**: сессии 06/07/08/09 UTC на M15 60d — 07:00 UTC лучшая (OOS +0.134R, n=160), 08:00 UTC OOS −0.058R; оставляем 07:00 UTC, DST-перепривязка не улучшает.
- [x] **Удалены legacy-страницы и их render-тесты**: `web/index.html`, `web/desk.html`, `web/dashboard.html`, `web/tradingview.html`, `web/legacy/dashboard.html`, `tests/render_test.mjs`, `tests/desk_render_test.mjs`; обновлены `tests/test_ui_modes.py`, `scripts/project_audit.py`, `docs/LEGACY_PAGES.md`, README, `docs/UI.md`. `/paper` по умолчанию открывает активный счёт `d1_breakout` (раньше — пустой `single_entry`).
