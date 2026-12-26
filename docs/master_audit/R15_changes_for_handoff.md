# REPORT 15 — HANDOFF: INTEGRITY LAYER + AUTONOMOUS PAPER LOOP

Дата: 2026-12-26 00:20 UTC. Состояние: `HEAD=origin/main=584a335`, дерево чистое,
фоновые сервисы остановлены на праздники (см. §8).

## 1. Что закрыто (P1-1 + P0-3, S3–S14)

| Коммит | Что сделано |
|---|---|
| `f5d9cbd` | **P1-1 Market Data Integrity + P0-3 provenance passthrough**: gap/jump/stale/future detection, `integrity_check(..., policy="reject")`, `provenance_envelope`, source attribution, `docs/DATA_INTEGRITY_REPORT.md`, +38 тестов. |
| `ceda0ac` | **P0-3 UI**: `renderDataQuality` в единственном графике `web/chart.html` (provenance + integrity badge), фикстура/assert. |
| `61c096e` | **S3 paper margin reservation**: `margin_leverage=30`, `max_margin_pct=50.0`, `measured=false`, `source=assumption`; pending risk slots; `tests/test_paper_margin_reservation.py`. |
| `76e4ce2`, `71eb425`, `aeaa8df`, `04e8051`, `15be945`, `4dc97c8` | S8 design-only `ExecutionAdapter`, S7 cancel API/UI, S6 cost scenarios, S5 setup-level stats, S2 fill simulation, S1 order model. |
| `faa934c` | **S9 автономный paper-контур**: `LD_PAPER_TICK_S=3600`, `LD_PAPER_AUTO=1` в `scripts/restart_webui.sh`; append-only `var/paper_samples.jsonl` (`LD_PAPER_SAMPLES`); `GET /api/paper/samples`; `/api/health` `paper_samples_count`/`paper_samples_path`; провайдер-специфичный календарь `yahoo_fx` (H1 зимой без баров Sun 22:00/23:00 UTC); D1-фолбэк `_paper_d1_for_analysis` (`resampled_h1_6mo` при системно битом Yahoo FX D1, ≥60 дней, свежесть, ≤6 H1-пропусков, без аномальных скачков/future); стаггер 0.5 с. |
| `ddba0aa` | **S10**: канонические `features` в `auto_results`/`auto_skipped`; `paper_samples.summary()`; `GET /api/paper/samples/summary`; дедупликация сигналов/ордеров по id; `net_pnl_usd`; `d1_sources`. |
| `276174d` | **S11**: панель «Накопление выборки (автономный paper-тик)» в `web/paper.html`, фикстура в `tests/soon_pages_render_test.mjs`. |
| `91f01ab` | **S12**: `last_paper_tick_sample_error` в `/api/health`; живость paper-тика в `scripts/watchdog_services.sh`; `integrity` в `paper_samples.summary()`; `scripts/paper_samples_audit.py`; статус журнала в UI. |
| `0c95708` | **S13**: ожидание готовности в `scripts/restart_webui.sh` ~150 с (холодный кэш больше не даёт ложного «не поднялось»). |
| `584a335` | **S14**: ожидание асинхронного догруза H1 2mo кешей до 60 с + один retry в `paper_tick_loop`; `auto_wait_by_symbol` и нормализованные `quality_reject_reasons` (`(N с)`) в `summary()`; строка диагностики в `web/paper.html`; тесты. |

## 2. Ключевые файлы

- `liquidity_desk/data/providers.py` — `integrity_check`, `session_calendar`, `provenance_envelope`,
  `source_attribution`, `asset_class`, `cross_source_check`.
- `liquidity_desk/webui.py` — `_paper_tick_once`, `_paper_tick_analysis`, `_paper_data_quality`,
  `_paper_d1_for_analysis`, `_paper_auto_tick`, `_candle_refresh_async`/`_candles_peek`,
  `/api/paper/samples`, `/api/paper/samples/summary`, `/api/health`, `paper_tick_loop`.
- `liquidity_desk/trading/paper_samples.py` — append-only журнал, `build_record`, `append_tick`,
  `read_samples`, `summary()` с `integrity` и диагностикой.
- `liquidity_desk/trading/strategy_signal.py` — `signal_from_features()` единственный источник
  торговой логики; `build_signal` в `strategy_intelligence.py`.
- `scripts/restart_webui.sh`, `scripts/watchdog_services.sh`, `scripts/paper_samples_audit.py`.
- `web/chart.html` (единственный Lightweight Charts график), `web/paper.html`.
- `tests/test_data_integrity.py` (38), `tests/test_paper_tick.py` (16),
  `tests/soon_pages_render_test.mjs`, `tests/chart_render_test.mjs`.

## 3. Решения и границы (не нарушать)

- `WAIT / NO TRADE` — валидный результат; объём сигналов не раздувать
  (`docs/PRIORITY_TRADING_INTELLIGENCE.md`).
- Quality/integrity пороги и `signal_from_features` **не ослаблять и не подгонять**.
- `policy="reject"` на `1h/2mo` для settlement/ордеров; `yahoo_fx` календарь только для Yahoo FX,
  остальные провайдеры — NY-якорь.
- Paper-S3 margin (`margin_leverage=30`, `max_margin_pct=50.0`, `measured=false`,
  `source=assumption`) — paper-only допущение; `1:500` только будущая концепция.
- `var/paper_state.json` не сбрасывать; `var/paper_samples.jsonl` append-only, одна запись на тик.
- TradingView только визуализация, не источник логики; `web/chart.html` не создавать заново.
- **Вне скоупа**: Live Adapter, реальные брокерские ордера, LIVE AUTOPILOT, реальная автоторговля,
  новые зависимости, `$0` бюджет, сеть в тестах.
- F9 и F9b — **NO-GO**, immutable; `measured costs` отсутствуют (единственный блокер GO).

## 4. Верификация

- `ruff check .` — clean.
- `python -m pytest -q` — **726 passed**.
- `node tests/*.mjs` — **12/12 OK**.
- `git diff --check` — clean.
- `python scripts/paper_samples_audit.py` — `integrity.ok=true`, `seq_ok=true`, `issue_count=0`.
- `bash scripts/watchdog_services.sh` — `4/4 + paper-tick OK`.

## 5. Наблюдённая выборка (18 тиков, 17:44 UTC 25.12 → 00:06 UTC 26.12)

- `quality_ok=34`, `quality_rejected=136`, `auto_attempts=0`, `auto_wait=29`,
  `auto_blocked_by_quality=145`, `d1_sources={"native_d1":20}`.
- `auto_wait_by_symbol={"AUDUSD":15,"EURJPY":14}`; `signals.total=0`, `orders.total=0`,
  `closed_trades=0`, `net_pnl_usd=0`, equity `100000.0` flat.
- AUDUSD/EURJPY проходили quality, но `signal_from_features` давал `neutral`
  (AUDUSD `atr_h1=0.0` из плоской ленты, `w1=bearish` при `h1/h4=bullish`;
  EURJPY цена ниже `ema200*1.001`).
- 8 FX символов блокируются quality gates: Yahoo FX H1 апстрим заморожен с
  12-25 08:00 UTC — плоские бары `high==low` на всех range (`5d`/`1mo`/`2mo`),
  затем stale/missing candles; 25–26 дек рождественские каникулы,
  holiday-календари в `providers.py:397` не смоделированы → fail-closed reject.
- BTCUSD свежие бары, но `abnormal price jumps` (5–35 flags) на тонкой ликвидности;
  XAUUSD `instrument_fidelity != exact`; DAX stale ~200000 с; Kraken таймаутит;
  ключей TwelveData/Finnhub нет; `config/trading_gates.json` отсутствует
  (`DEFAULT_GATES`: `enabled=true` только у `GBPJPY`).
- Бесплатных keyless H1 FX альтернатив не найдено (Stooq отдаёт HTML-ошибку).

## 6. Следующий этап после праздников

1. Поднять контур: `bash scripts/restart_webui.sh` (ставит `LD_PAPER_TICK_S=3600`,
   `LD_PAPER_AUTO=1`), `bash scripts/watchdog_services.sh`, вернуть watchdog из паузы.
2. Дождаться не-flat закрытых H1 у Yahoo FX; на первом чистом тике проверить `/api/paper`
   и `/api/paper/samples` на сигнал/ордер, разобрать `features` факта без подгонки порогов.
3. Накопить 30–50 чистых тиков, затем только аддитивная аналитика по `docs/ROADMAP.md`:
   событийный тираж в `signals_log`, контекстные срезы при `n>=10` закрытых в ячейке
   и нижней границе Wilson выше 50%.

## 7. Владельцу (вне кода)

- Отозвать/перевыпустить утёкший GitHub PAT; не вставлять его в OpenCode или отчёты.
- `/tmp/opencode/telegram_bot.log`: `ConnectTimeoutError`/`ConnectionAbortedError(103)` к
  `api.telegram.org` при живом процессе.
- Старый watchdog `aut_27bb20194001Or380m4qRp35NW` падает со схемой `CodeResult` —
  удалить/обновить может только владеющая сессия.
- Диск 90%: 3×~108M `var/verdict_journal.20261225.{1,2,3}.json` и 119M `var/backups`
  (были `No space left on device` в логах 25.12).

## 8. Текущее состояние сервисов

Все 4 tmux-сессии (`ld`, `ld-sentinel`, `ld-alerts`, `ld-bot`) остановлены по просьбе
владельца на рождественские праздники; watchdog `aut_29dd8f0ee001A6bVr6ntJ9xES2` на паузе,
временный ночной аудит удалён. Журналы и `paper_state.json` сохранены без изменений.
