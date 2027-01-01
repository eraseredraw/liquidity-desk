# Changelog

Краткая история значимых изменений. Формат — по датам; детали и доказательства
— в `docs/CLEANUP_REPORT.md`, `docs/PROGRESS.md`, `docs/VEMBIT_LAYER.md`,
`docs/MTF_VALIDATION.md`.

## 2027-01-01

### Heat-слой на графике и liquidity magnets

- `/chart`: heatmap плотности касаний H1 рисуется прямо на свечном графике
  (`#heatLayer`: полосы, локальные HOT-зоны, линии предыдущих H1
  close/high/low и предыдущего дня), с переключателем, окном 6м/1г/2г и
  ссылкой на `/heat`.
- `core/heat.py` + `GET /api/heat`: добавлен блок `magnets` —
  эмпирические base rates касаний предыдущего H1 close/high/low и
  предыдущего дня (2y H1, без сети).
- Ресёрч `docs/LIQUIDITY_MAGNETS_RESEARCH.md` +
  `reports/liquidity_magnets.json`: 119 713 H1-баров, 10 символов;
  касание close предыдущего H1 — 91.9%, high/low за 1 бар — 86.1%, за 3
  бара — 97.2%, high/low предыдущего дня — 81.5%. Это частота касаний, не
  winrate и не доказательство edge; прибыльность не заявляется.
- Панель «Магниты ликвидности (H1)» в сайдбаре графика показывает уровни,
  дистанцию и частоты с явной оговоркой.

## 2026-12-31

### F1: opt-in measured costs (ветка `cleanup/f1-measured-costs`)

- `liquidity_desk/data/build_measured_costs.py`: конвертер MT5 M1 экспорта +
  broker spec → measured costs JSON с provenance-конвертом; p95 spread,
  span ≥ 180 дней, строгие timestamps, fail-loud без записи файла;
  `measured=true` только при валидном экспорте; опциональный `slippage_pct`
  (default 0.0).
- `core/costs.py`, `data/validate_costs.py`, `scripts/check_f1_ready.py`:
  проверка `slippage_pct`/provenance, 6-я проверка `check_measured_env()`.
- `research/measured_costs_delta.py`: пересчёт F9/F9b под `LD_MEASURED_COSTS`
  и дельта measured − assumption; без экспорта — `BLOCKED`, ничего не пишет,
  `--strict` → exit 2; immutable `reports/f9*_validation_report.json` не
  перезаписываются.
- Статус: F1 остаётся **BLOCKED** (`costs_source=assumption`, `measured=false`),
  F9/F9b — NO-GO. `slippage_pct` не меняет assumption-цифры.

### Чистка

- Удалены `liquidity_desk/trading/paper_trading.py` и
  `tests/test_paper_trading.py` — неиспользуемый дубль `paper_engine.py`
  (ни одного импорта в коде; обновлены README и доки).
- M5 sniper: сначала убран из активных путей, затем возвращён по решению
  владельца 31.12.2026 (`advice.py`, `strategy.py`, `strategy_registry.py`,
  `sentinel.py`, `config/sentinel_config.json` `m5.enabled=true`); research
  NO-GO остаётся, прибыльность не заявляется.
- Удалены неиспользуемые legacy-страницы `web/index.html`, `web/desk.html`,
  `web/dashboard.html`, `web/tradingview.html`, `web/legacy/dashboard.html`
  и их render-тесты; обновлены `tests/test_ui_modes.py`,
  `scripts/project_audit.py`, `docs/LEGACY_PAGES.md`, README, `docs/UI.md`.
- `reports/backtest_grid.STALE.md`: `backtest_grid.json` (2026-08-18) явно
  помечен stale без перегенерации holdout-гейтов; `/api/gates` теперь отдаёт
  `snapshot_generated` вместе с `snapshot_age_days`/`snapshot_stale`.
- `docs/POSITION_MANAGEMENT_SPEC.md` — design-only, не в активном backlog.

### Продукт

- Heatmap: восстановлен runtime-кэш `var/cache/lock/*_1h_2y.json`; `/heat`
  больше не блокируется медленным `/api/zones-map`, читает `?symbol=&window=`,
  ссылка `HEAT` видна на главной; проверено Playwright (desktop/mobile).
- Forward paper scoreboard (`core/paper_scoreboard.py`,
  `/api/paper/scoreboard`, панель на `/paper`): `collecting` до 20 закрытых
  вирт-сделок, `active` при `avg closed_r > 0`, `demoted` при `avg <= 0`;
  `d1_breakout`/`intraday` не эмитят новые входы у demoted-модели.
  Risk Engine и гейты не ослаблены.

### Ревью PR #1 (round 1) и точность forward paper

- `research/measured_costs_delta.py`: дефолтные прогоны пиннятся к локальным
  closed-bar кэшам (`LD_F9_PREFER_CACHE=1`) и сверяют sample (bars/start/end)
  с frozen assumption baseline; при несовпадении — `SAMPLE_MISMATCH`
  (exit 3), отчёт не пишется.
- `core/costs.py`: measured defaults применяются только к покрытым символам;
  непокрытые символы сохраняют assumption slippage/commission и `measured=false`.
- `research/vembit_wave2.py`: `split_trades` вычищает сделки, пересекающие
  границы train/OOS/holdout (train не использует OOS-цены, OOS — holdout);
  ошибки конфигурации издержек больше не подменяются плоскими 0.05R, а
  пробрасываются; отчёт перегенерирован.
- `trading/mtf_signals.py`: `scan_m15(..., archive=True)` архивирует
  фактически полученные сканером закрытые M15-бары (а не только чужие кэши).
- `trading/paper_engine.py` + `webui.py`: max-hold time exits для
  `d1_breakout` (20 daily bars) и `intraday` (32 M15 bars = 8h) на
  соответствующих таймфреймах; при несовпадении таймфрейма time exit не
  применяется; `single_entry` auto tick уважает demoted scoreboard.

### Ревью PR #1 (round 2): финальность exit-свечей и refresh D1

- `webui.py`: `_paper_account_candles` допускает к exit-marking только
  закрытые бары, у которых `bar_time + interval <= fetched_at` и снимок не
  старше `PAPER_MAX_BAR_AGE_S`; формирующиеся/устаревшие бары не попадают в
  `marked_bars`. D1 exit-путь при отсутствии свежего D1/H1-6mo снимка
  fail-closed; M15 использует свежий кэш + закрытые бары архива сканера.
- `webui.py` tick loop: D1 `1d/6mo` и fallback `1h/6mo` обновляются по
  часовому TTL (раньше — только если кэша не было), поэтому D1-выходы и
  SL/TP не застревают.
- `data/bar_archive.py`: `_cache_rows_final` применяет то же правило
  финальности при backfill из кэшей; 59 частичных баров удалены из runtime
  `var/history`, тесты добавлены.

### Ревью PR #1 (round 3): финальность H1→D1 агрегации

- `webui._daily_rows_from_h1` принимает `fetched_at` и допускает день D
  только если `day + 86400 <= fetched_at` (в снимке уже есть последний
  часовой бар 23:00–00:00); pre-midnight H1-снимок больше не запечатывает
  неполный дневной бар в `marked_bars`. Добавлен регрессионный тест.

### Follow-up после мержа PR #1: финальность H1→D1 fallback

- `_candle_fetch` сохраняет `request_started_at`; финальность бара и
  дневного агрегата считается по времени старта запроса, а не по времени
  ответа (запрос, пересекающий полночь, больше не запечатывает частичный день).
- `_daily_rows_from_h1` допускает день D только если в снимке реально есть
  бар ожидаемого последнего открытого часа сессии (calendar-aware через
  `providers._slot_closed`); лаг провайдера/праздник fail-closed.
- Для индексов (DAX/Xetra) ожидаемый последний H1-бар считается по
  реальному закрытию 17:30 Europe/Berlin (16:00 UTC зимой / 15:00 летом —
  подтверждено кэшем Yahoo ^GDAXI), а не по приблизительному gap-окну
  06–18 UTC.
- Yahoo FX пятничный flat-бар на закрытии NY 17:00 (21:00 UTC EDT / 22:00 UTC
  EST) и Mon–Thu 23:00 учтены в `expected_last_bar_start`; тесты добавлены.
- PR #1 и PR #2 смержены в `main` (`3d86fce`, `dcf5bcd`); FX-фикс — `6a26213`.
- Тесты: missing final hour, midnight-straddling request, DAX winter/summer
  session close.

### Forward paper: конверсия PnL при quality-reject

- `webui._paper_prices()`: для уже открытых виртуальных сделок добавлен
  fallback-курс конверсии из свежего closed H1-бара, когда строгий
  quality-гейт отклоняет символ (missing candles / неточный инструмент).
  Fallback требует совпадения символа, interval=1h, провайдера, финальности
  бара и возраста последнего бара ≤ `PAPER_MAX_BAR_AGE_S`; помечается
  `quality_fallback`. Входы/сигналы по-прежнему идут только через строгий
  `_paper_data_quality`; Risk Engine и гейты не ослаблены.
- Живой USDJPY intraday закрылся по SL (`-1.3678R`, `-341.18 USD`) после
  фикса; scoreboard intraday: 2 closed, avg +0.1353R (collecting до 20).

### Проверенный FX-календарь для paper integrity

- `config/market_calendar.json` — официальный график OANDA US для FX
  (2026-12-24 и 2026-12-31 early close 16:59 ET; 2026-12-25 и 2027-01-01
  closed), включается через `LD_MARKET_CALENDAR`. Календарь исключает
  только подтверждённые закрытые слоты; реальные пропуски по-прежнему
  отклоняются `policy=reject`. После включения quality-гейт проходят
  GBPUSD/EURUSD/USDCHF/GBPJPY/AUDUSD/EURJPY; single_entry auto tick снова
  оценивает FX-сигналы (сейчас WAIT/NO TRADE). USDJPY/BTCUSD отклоняются
  по abnormal jumps, DAX — по stale-свече, XAUUSD — proxy-инструмент.

### Накопление истории

- `data/bar_archive.py`: append-only архив закрытых M15/H1/5m баров в
  `var/history` (gitignored), merge/дедуп по timestamp, хук в
  `mtf_signals --loop`, CLI `--from-cache`/`--status`; бэкфилл 279 182 бара
  из локальных кэшей; тесты `tests/test_bar_archive.py`.

### Vembit / стратегии

- Вторая волна offline-ресёрча: `research/vembit_wave2.py` +
  `reports/vembit_wave2.json` + `tests/test_vembit_wave2.py`; 15 стратегий,
  расширенные сетки/фильтры, per-symbol assumption costs, train-only выбор,
  OOS/holdout, BH multiple-testing: M15 60d — 2 640 trial'ов, H1 2y — 810
  (отчёт перегенерирован после boundary purge), **0 strict survivors**.
  Промоушена нет; watchlist (research-only, не сигнал) — только
  `v_ichimoku_cloud_breakout` H1+trend (M15 watchlist пуст). Слой остаётся
  opt-in research-only. Подробности: `docs/VEMBIT_LAYER.md` §8.

## Ранее (2026-12-29 — 2026-12-31, до этой ветки)

- D1 Donchian-20 breakout: точки входа на `/chart`, D1-панель на `/`,
  Telegram-алерты, paper-счёт `d1_breakout`, грейдинг исходов; scorecard
  10/10 с оговорками (CI включает 0, DSR 0.120, costs assumption).
- MTF H4/H1/M15: валидация `research/mtf_validation.py`, в live-сканер
  допущен только M15 ORB (9/10), остальные модели research-only.
- Агенты 10 мест пишут события по D1/MTF; legacy-страницы помечены;
  главная упрощена и починен мобильный overflow; токен бота убран из лога.
