# CLEANUP REPORT — 2026-12-31

Ветка: `cleanup/f1-measured-costs` (base `origin/main` `6d32f0c`).
Цель: довести opt-in путь измеренных издержек F1, вычистить мёртвое и
устаревшее, не сломав честность валидации и не ослабив Risk Engine.

Жёсткие ограничения соблюдены: протокол DEV→OOS→HOLDOUT не менялся,
HOLDOUT не трогали, F9/F9b остаются **NO-GO**, `signal_from_features()`
не изменялся, Risk Engine остаётся авторитетным, live-исполнение по
умолчанию выключено, measured-данные не выдумывались. Файлы-доказательства
`reports/f9_validation_report.json`, `reports/f9b_validation_report.json`,
`docs/SESSION_REPORT_F9.md`, `docs/SESSION_REPORT_F9b.md`,
`docs/M5_SNIPER_RESEARCH.md` не изменены (проверено `git diff 6d32f0c..HEAD`).

## 1. Приоритет 1 — F1 measured costs (opt-in, fail-closed)

| Коммит | Что сделано |
|---|---|
| `4b09d69` | `liquidity_desk/data/build_measured_costs.py`: конвертер MT5 M1 экспорта + `broker_spec.json` → measured JSON с provenance-конвертом (sha256 экспортов/spec, rows/first/last/span, spread points stats, метод расчёта, per-symbol источники полей). `spread_pct` = p95 (nearest-rank) от `spread_points × 10^-digits / close`; требуются SPREAD во всех строках, строго возрастающие метки времени, покрытие ≥ 180 дней; при любой ошибке файл не пишется. `measured=true` ставится только для валидного экспорта. Добавлен опциональный `slippage_pct` (default 0.0, assumption-цифры не меняются) и проброс provenance в `core/costs.py`; `validate_costs.py` проверяет `slippage_pct` и provenance; `scripts/check_f1_ready.py` получил 6-ю проверку `check_measured_env()`; тесты `tests/test_build_measured_costs.py`, `tests/test_check_f1_ready.py`; docs `COSTS.md`, `MT5_EXPORT_GUIDE.md`. |
| `c9250f3` | `liquidity_desk/research/measured_costs_delta.py`: пересчёт F9/F9b под `LD_MEASURED_COSTS` и дельта net expectancy measured − assumption по клеткам и вердиктам (`reports/f9_measured_costs_delta.json`). Без валидного экспорта — `status=BLOCKED`, `costs_source=assumption`, `measured=false`, файл не пишется, `--strict` → exit 2. Immutable `reports/f9*_validation_report.json` только читаются. Тесты `tests/test_measured_costs_delta.py` (BLOCKED без env/с невалидным файлом, математика дельты, PARTIAL-покрытие, BASELINE_MISSING, CLI). |

**Текущий статус F1: BLOCKED.** Реального брокерского экспорта MT5 M1 и
broker spec нет, поэтому `costs_source=assumption`, `measured=false`, F9/F9b
остаются NO-GO. Как только владелец положит экспорт в `data/mt5/`:

```bash
python -m liquidity_desk.data.build_measured_costs \
  --mt5-dir data/mt5 --spec data/mt5/broker_spec.json --out data/measured_costs.json
LD_MEASURED_COSTS=$PWD/data/measured_costs.json python scripts/check_f1_ready.py
LD_MEASURED_COSTS=$PWD/data/measured_costs.json \
  python -m liquidity_desk.research.measured_costs_delta
```

## 2. Приоритет 2 — чистка

- **Удалён `liquidity_desk/trading/paper_trading.py` и `tests/test_paper_trading.py`**
  (`d676b9b`). Доказательство: `rg -n 'paper_trading'` показывал только сам
  файл, его тест и упоминания в доках; ни один модуль его не импортировал.
  Это был архивный дубль `paper_engine.py`; единственный paper-движок теперь
  `paper_engine.py`. Обновлены README, `docs/LAYOUT.md`,
  `docs/CURRENT_ARCHITECTURE_AUDIT.md`, `docs/PAPER_TRADING_AND_BACKTEST_REPORT.md`,
  `docs/PRIORITY_TRADING_INTELLIGENCE.md`, `docs/REPOSITORY_STATE_REPORT.md`,
  `docs/TESTING_AND_VALIDATION_PLAN.md`, `docs/PHASE1_AUDIT.md`, `docs/TASKS.md`,
  `docs/master_audit/R07_paper_trading.md`.
- **M5 sniper: сначала убран из активных путей (`d676b9b`), затем
  возвращён по прямому решению владельца 31.12.2026.** В `d676b9b` были
  отключены `sentinel.DEFAULT_CONFIG["m5"]`, `strategy_registry` (`enabled=False`),
  удалены M5-блоки из `advice.py`/`strategy.py`. По сообщению владельца
  «М5 можно вернуть» код возвращён (`advice.py`, `strategy.py`,
  `strategy_registry.py`, `sentinel.py`), `config/sentinel_config.json`
  `m5.enabled=true` с явной пометкой, что research NO-GO остаётся и это
  watch/paper-сигнал без заявления прибыльности; `tests/test_ny_open.py`
  снова проверяет маршрутизацию m5. `research/m5_sniper.py`,
  `research/m5_bos.py`, `tests/test_m5_sniper.py`, `tests/test_m5_bos.py`,
  `docs/M5_SNIPER_RESEARCH.md` сохранены.
- **Удалены неиспользуемые legacy-страницы и их render-тесты**:
  `web/index.html`, `web/desk.html`, `web/dashboard.html`,
  `web/tradingview.html`, `web/legacy/dashboard.html`,
  `tests/render_test.mjs`, `tests/desk_render_test.mjs`. Они не
  маршрутизировались (`/classic`, `/desk`, `/tv`, `/v2` — 307 на `/`),
  держались только старыми тестами. Обновлены `tests/test_ui_modes.py`,
  `scripts/project_audit.py`, `docs/LEGACY_PAGES.md`, README, `docs/UI.md`.
- **`reports/backtest_grid.json` не перегенерируется** (перегенерация изменила
  бы holdout-вердикты, на которых стоят гейты): добавлен sidecar
  `reports/backtest_grid.STALE.md` с датой 2026-08-18 и объяснением; в
  `/api/gates` и `trading_gates.status()` добавлен `snapshot_generated`
  рядом с `snapshot_age_days` и `snapshot_stale` (`31f8af8`).
- **`docs/POSITION_MANAGEMENT_SPEC.md`** помечен как design-only и не входящий
  в активный backlog; реализации partial TP / trailing stop нет.

## 3. Дополнительно для рабочего продукта

### 3.1. Heatmap снова виден и работает (`fbe61bb`)

Найдены и исправлены две реальные причины, почему «heatmap не видно»:

1. В этом worktree отсутствовал `var/cache/lock/*_1h_2y.json` (runtime-кэш
   H1, gitignored), поэтому `/api/heat` отдавал `symbols: []` и
   `status=no_data`. Кэш восстановлен из локальной копии (10 символов,
   ~15 МБ); в репозиторий runtime-данные не коммитятся.
2. Страница `/heat` ждала `/api/zones-map` (~17.7 с) до первого рендера,
   поэтому выглядела пустой; к тому же не читала `?symbol=&window=`.
   Теперь heat рисуется сразу, уровни тезиса догружаются фоном, URL-параметры
   работают, а на главной рядом со «СКРИНЕР» появилась видимая ссылка `HEAT`.
   Проверено Playwright: 65 интервалов и горячие зоны рисуются за ~0.4–0.8 с,
   390px без overflow, JS-ошибок нет.

### 3.2. Накопление M15/H1 истории (`bar_archive.py`)

Yahoo отдаёт M15 только ~60 дней, поэтому единственный валидированный
M15-кандидат (ORB) перепроверяется на коротком окне. Добавлен
`liquidity_desk/data/bar_archive.py`: append-only локальный архив закрытых
баров в `var/history/{SYMBOL}_{5m|15m|1h}.json` (runtime, gitignored) —
merge по timestamp, дедуп, сортировка, валидация OHLC, без сети и
синтетики. `mtf_signals --loop` после каждого прохода сливает свежие
кэшированные бары; CLI `python -m liquidity_desk.data.bar_archive
--from-cache|--status`. Бэкфилл из текущих кэшей: **279 182 бара**
(15m 60d, H1 2y, 5m 1mo). Тесты: `tests/test_bar_archive.py`.

### 3.3. Forward paper fidelity и ревью PR #1

- Forward paper теперь закрывает сделки по правилам исследования: max-hold
  time exit для `d1_breakout` (20 закрытых дневных баров) и `intraday`
  (32 закрытых M15-бара = 8ч); `mark_to_bars` принимает per-account candles
  и таймфреймы, при несовпадении time exit не применяется. Это позволяет
  счётам реально накапливать закрытые сделки для scoreboard (20 → verdict).
- `_paper_auto_tick` (`single_entry`) проверяет scoreboard и при `demoted`
  не анализирует и не открывает новые ордера.
- Финальность exit-свечей (ревью round 2): кэшированные 15m/D1-бары
  допускаются только если `bar_time + interval <= fetched_at` и снимок моложе
  `PAPER_MAX_BAR_AGE_S`; stale D1 fail-closed. Tick loop обновляет
  `1d/6mo` и `1h/6mo` по TTL 1ч. `bar_archive._cache_rows_final` применяет
  то же правило к backfill (59 частичных баров вычищены из runtime-архива).
- Исправления по ревью: measured defaults в `costs.py` только внутри
  покрытия; `measured_costs_delta.py` пиннится к тем же свечам и отклоняет
  `SAMPLE_MISMATCH`; `vembit_wave2.py` вычищает boundary-crossing сделки
  и пробрасывает ошибки costs; `scan_m15` архивирует полученные сканером
  M15-бары.

### 3.4. Forward paper scoreboard определяет дальнейшие входы (`094337d`)

Виртуальная торговля — обязательный forward-тест моделей. Добавлен
`liquidity_desk/core/paper_scoreboard.py` + `GET /api/paper/scoreboard` +
панель «Forward scoreboard» на `/paper`:

- `collecting` — закрытых вирт-сделок < 20 (модель допущена);
- `active` — ≥ 20 закрытых и `avg closed_r > 0` (допущена);
- `demoted` — ≥ 20 закрытых и `avg closed_r <= 0` (новые входы остановлены).

`d1_breakout.run_once` и `mtf_signals.run_once` проверяют статус своего счёта
(`d1_breakout` / `intraday`): при `demoted` новые сигналы не записываются,
не отправляются в Telegram и не идут в paper; в результат добавляется
`demoted` с карточкой. Risk Engine, лимиты и гейты не менялись; `closed_r`
уже net of costs, `costs_measured` остаётся явным. Сейчас все счета в
`collecting` (0 закрытых, 2 открытых у `d1_breakout`, 2 у `intraday`).

## 4. Vembit: вторая волна ресёрча и что внедрено

Проведён расширенный offline-эксперимент по всем 15 Vembit-style стратегиям
(`research/vembit_wave2.py`, `reports/vembit_wave2.json`,
`tests/test_vembit_wave2.py`):

- Отчёт перегенерирован после ревью (boundary purge: сделки, пересекающие
  train/OOS и OOS/holdout, вычищаются с обеих сторон; ошибки конфигурации
  издержек пробрасываются, а не подменяются 0.05R).
- M15 60d (10 символов, 50 968 баров): 2 640 trial'ов (широкие стопы, цели
  1.5–4R, фильтры trend/session), train-only выбор, per-symbol assumption
  издержки `core.costs.cost_r` (measured=false), BH по всем trial'ам.
  **0 strict survivors, watchlist пуст.** Лучший OOS `v_session_range_breakout`
  trend (+0.1421R, n=77, PF 1.218, 6/10, holdout +0.0662R, n=74, p=0.480,
  q=0.564), но OOS n=77 < 100; `v_channel_breakout` session после purge
  +0.0059R (n=862) и holdout −0.0756R; `v_session_range_breakout` all
  +0.0164R (n=140) и holdout −0.2597R. `v_ichimoku_cloud_breakout`
  trend+session (tp 2R, stop 0.5 ATR) +0.0542/+0.0185/+0.0117R
  (n=261/160/100, PF 1.033, p=0.853, q=0.895), но не выбран по train и ниже
  строгих порогов.
- H1 2y (10 символов, 119 733 бара): 810 trial'ов, 90 train-positive.
  **0 strict survivors.** Лучший OOS `v_ichimoku_cloud_breakout` all
  (+0.0481R, n=1192, PF 1.091, 5/10) отрицателен на holdout (−0.0301R),
  q=0.416; `v_keltner` session +0.0388R (n=1203), holdout −0.0346R,
  q=0.510; `v_golden_cross` session +0.0343R (n=316), holdout −0.1587R,
  q=0.873; единственный положительный во всех окнах —
  `v_ichimoku_cloud_breakout` trend (+0.0306/+0.0147/+0.0417R,
  n=833/698/483, PF 1.027, 4/10, p=0.783, q=0.904).
- Paper replay на 5 paper-символах (до 40 событий/символ): H1 ichimoku trend —
  EURUSD +0.2367R, GBPUSD +0.0681R, XAUUSD −0.1049R; M15 channel breakout
  session (уже не watchlist) — EURUSD +0.4456R, GBPUSD +0.1754R,
  XAUUSD −0.0105R; GBPJPY/DAX отклонены margin cap. Малая выборка, не
  доказательство.
- **Вердикт: промоушена нет.** Ни одна Vembit-стратегия не подключена к
  live-сканеру, Telegram, paper-авто или активным входам. Слой остаётся
  opt-in research-only; watchlist (research-only, не сигнал) — только
  `v_ichimoku_cloud_breakout` H1+trend. Подробности:
  `docs/VEMBIT_LAYER.md` §8.

## 5. Проверки

- `python3 -m pytest -q tests/test_measured_costs_delta.py tests/test_build_measured_costs.py tests/test_costs.py tests/test_validate_costs.py tests/test_check_f1_ready.py` → 25 passed.
- `python3 -m pytest -q tests/test_paper_scoreboard.py` → 8 passed.
- `python3 -m pytest -q tests/test_heat.py tests/test_breakout_quality.py tests/test_daily_range.py tests/test_ui_modes.py tests/test_ui_shell.py` → 42 passed.
- `node tests/soon_pages_render_test.mjs` → 17 ok.
- `ruff check .` → clean (после каждого шага).
- Полный offline-safe прогон после ревью-фиксов и time exits: `python3 -m pytest -q -m 'not slow' --ignore=tests/test_market_quotes_api.py` → **971 passed, 4 deselected** (97.07 s); `ruff check .` clean; `scripts/doctor.py` → manual/paper product READY, real-money NOT READY; `scripts/test_catalog.py check` → 941 python tests / 123 files.
- Все Node render-тесты: **13/13 OK**; `scripts/test_catalog.py check` → ok (123 files, 921 python tests, 13 node files).
- `python3 scripts/doctor.py` → `manual/paper product: READY`, `real-money live trading: NOT READY`; WARN только по F9/F9b NO-GO, assumption costs, stale snapshot/override.
- Live: webui :8000 отвечает 200; `/api/gates` отдаёт `snapshot_generated`/`snapshot_age_days`/`snapshot_stale`; `/api/heat?symbol=EURUSD&window=6mo` → 65 bins; `/api/paper/scoreboard` → 4 счёта; `/heat` и `/paper` проверены Playwright (desktop 1280×900 и mobile 390×844, JS-ошибок и overflow нет).
- `reports/f9_validation_report.json`, `reports/f9b_validation_report.json`, `docs/SESSION_REPORT_F9.md`, `docs/SESSION_REPORT_F9b.md`, `docs/M5_SNIPER_RESEARCH.md` — без изменений относительно `6d32f0c`.

## 6. Что дальше

1. Владельцу: положить реальный MT5 M1 экспорт + broker spec в `data/mt5/`,
   чтобы снять F1 BLOCKED и получить measured delta F9/F9b.
2. Копить forward paper до 20 закрытых сделок на счёт: scoreboard сам
   покажет `active`/`demoted` и остановит убыточную модель.
3. Vembit-кандидаты — только при прохождении OOS + walk-forward + paper
   replay + multiple-testing; иначе остаются research-only.
4. Не трогать HOLDOUT, F9/F9b NO-GO, `signal_from_features()`, Risk Engine.
