# DATA INTEGRITY REPORT

**Дата:** 2026-12-24 | **Задача:** Market Data Integrity Layer (P1-1 + P0-3 completion)  
**Авторизация:** R14 Next Development Task, подтверждена ревью (HEAD на старте `4e7c843`).

## 1. Реализовано

### `providers.integrity_check(candles, ...)` — детерминированный движок

- **Missing slots:** по `interval_seconds` между парами баров; сессионные
  календари: crypto 24/7, forex (закрытие Fri 22:00 → Sun 22:00 UTC), metal
  (Fri 22:00 → Sun 23:00 UTC), index (будни, окно 06–18 UTC — консервативно
  покрывает CET/CEST). Unknown asset class → gap-детекция честно пропускается
  (`unknown_session_calendar`), никогда не выдумывается. Cap 200 слотов в
  списке + полный `gap_count`.
- **Abnormal jumps:** ATR-baseline от TR последних 14 баров — **median** (не
  mean: скачок не раздувает собственный baseline); пороги 6×ATR (close-to-close)
  и 8×ATR (range), конфигурируемые; флаги `{time, kind: close_jump|range_jump,
  atr_mult}`. Reversion-скачок (возврат к норме) тоже честно флажится.
  <5 баров → `insufficient_bars_for_atr` (не выдумывается).
- **Staleness:** last completed bar (`t+interval <= fetched_at`), порог по
  умолчанию **2×interval_seconds** (строго `>`); `no_completed_bars` → stale.
- **Никогда не интерполирует, не заполняет, не модифицирует OHLC** — flags only.
- **Политики:** `flag` (research — никогда не reject'ит) / `reject`
  (paper settlement — fail-closed на stale/gaps/jumps с `reject_reason`).

### Интеграция

- `fetch()` прикладывает `df.attrs["integrity"]` (policy=flag) на каждый ответ.
- `_candle_fetch` персистит integrity в chart-cache payload.
- `/api/chart` теперь возвращает `provenance` (provider/source_symbol/fidelity/
  fetched_at) + `integrity` — **candles не изменены** (аддитивно).
- `_paper_data_quality`: reject-гейт перед разрешением settlement — битые/
  дырявые/устаревшие данные не попадают в paper-путь; успешный ответ несёт
  integrity-сводку (stale/gap_count/jump count).
- 30m missing base timeframe: `/api/chart?interval=30m` при недоступности
  Yahoo → **HTTP 503** с явным reason («no other provider serves a 30m base
  timeframe; refusing to substitute or fabricate»); прочие интервалы — прежний
  502. Никакой подмены TF.

## 2. Тесты

`tests/test_data_integrity.py` — **18 новых тестов** (требовалось ≥8):

missing-slot exact, three consecutive, unknown calendar skip, FX weekend
boundary (Sun 22:00 первый expected), FX full closure без ложных gaps,
crypto 24/7 через выходные, index-окно, jump detect + OHLC parity, jump
insufficient bars, stale threshold boundary (ровно 2× = не stale), no
completed bars, UTC day boundary, determinism + flag-vs-reject, reject на
jump/stale, fetch-attachment + provenance, `/api/chart` passthrough + candle
parity, 30m 503 vs 502, paper reject на дырявых данных, paper pass на
свежих contiguous.

## 3. Результаты верификации

| Проверка | Результат |
|---|---|
| Профильный набор (9 файлов) | **119 passed** |
| Полный `pytest -q` | **627 passed, 2 skipped, 1 failed** (известный CRLF/LF UI-тест — учтён в критериях) |
| `ruff check` (изменённые) | All checks passed |
| Node render tests | **11/11 OK** |
| Новые зависимости | нет |

## 4. Acceptance criteria — таблица

| Критерий | Статус | Evidence |
|---|---|---|
| 3-candle gap с exact timestamps | ✅ | `test_three_consecutive_missing_slots_exact` |
| Jump → jump_flag | ✅ | `test_jump_flag_detected_and_ohlc_untouched` |
| OHLC unchanged | ✅ | parity snapshot в том же тесте |
| Stale → stale=true | ✅ | `test_stale_detected...`, boundary strict `>` |
| `/api/chart` provenance+integrity | ✅ | `test_chart_api_provenance_and_integrity_passthrough` |
| Агрегация без молчаливой подмены | ✅ | `test_missing_base_timeframe_30m_refuses_loudly` (503) |
| flag/reject политики | ✅ | `test_deterministic_repeat_and_flag_vs_reject`, `test_reject_policy_on_jump_and_stale` |
| Candle output compatibility | ✅ | parity + аддитивные поля; `test_chart_cache` обновлён (exact-keys → с новыми полями, candles сравнение сохранено) |
| Signal/paper fixture parity | ✅ | полный suite 627 passed; сигнальные формулы/параметры не тронуты |
| ≥8 новых тестов | ✅ | 18 |
| pytest ≥608 | ✅ | 627 passed (1 known fail учтён) |
| Ruff clean | ✅ | — |
| Node 11/11 | ✅ | — |
| No new dependencies | ✅ | — |

## 5. Изменённые файлы

- `liquidity_desk/data/providers.py` — integrity engine (`integrity_check`,
  `integrity_report`, `_slot_closed`, session-константы), fetch-attachment.
- `liquidity_desk/webui.py` — `_candle_fetch` integrity passthrough,
  `/api/chart` provenance+integrity+30m-guard, `_paper_data_quality` reject-gate.
- `tests/test_data_integrity.py` — новый (18 тестов).
- `tests/test_chart_cache.py` — exact-keys assertion расширен аддитивными полями.
- `tests/test_paper_engine.py` — фикстура `test_paper_prices_...` заменена на
  contiguous (прежняя содержала искусственную дыру, которую reject-гейт
  корректно ловит; intent теста сохранён: completed close ≠ live close).
- `docs/DATA_INTEGRITY_REPORT.md` — этот отчёт.

## 6. Ограничения (честно)

1. Session calendars упрощены: FX weekend — конвенция 22:00 UTC (без учёта
   DST-сдвига закрытия, который в UTC стабилен по конвенции), index — широкое
   окно 06–18 UTC без holiday/early-close календаря. Возможные false-missing
   минимизированы (широкое окно), real holiday gaps будут флажиться —
   консервативно корректно для reject-политики.
2. Jump-пороги (6×/8× ATR) — консервативные defaults; легитимные новостные
   движения могут флажиться — по дизайну (flag → человек смотрит; reject
   только для paper settlement).
3. Trailing staleness после последнего бара проверяется от `fetched_at`
   (payload fetched_at, не атрибут df — расхождение ≤ секунд между fetch и
   cache-записью).
4. Провайдер-connectivity не проверялась (offline тесты) — UNVERIFIED, как и
   раньше зафиксировано.

---

## 7. Дополнение 25.12.2026 — post-review hardening

Базовая реализация P1-1 + P0-3 уже в истории (`6642d3a`, DST-фикс `d8af012`,
см. `docs/DATA_INTEGRITY_POST_REVIEW.md`; конвенция из §6.1 выше про 22:00 UTC
заменена NY-якорем через `zoneinfo`). Поверх неё добавлены пробелы из
проверочного чеклиста текущей задачи (изменения не закоммичены до
подтверждения владельца):

1. **`providers.integrity_check` — future timestamps.**
   Новые поля отчёта: `future_bars` (cap `max_gaps`), `future_count`,
   `future_skipped_reason` (`unknown_fetch_time` / `invalid_fetch_time`).
   Бар с `time > fetched_at` не модифицируется и не удаляется; `policy="flag"`
   только помечает, `policy="reject"` (paper settlement) отклоняет набор с
   причиной `future timestamps: N bars after fetched_at`. Живой (незакрытый)
   бар с `open <= fetched_at` не считается future — для него работает
   `last_bar_final=False` и фильтр закрытых баров.
2. **`providers.cross_source_check` — provider disagreement (offline,
   детерминированно, без сети).** Принимает `{source: candles | payload |
   DataFrame}`, сравнивает пересекающиеся бары по OHLC с допуском
   `close_tolerance_pct` (default 0.5%, относительно большего значения) и
   проверяет метаданные `normalized_symbol`, `instrument_fidelity`,
   `interval_seconds`. Отчёт: `status` (`ok`, `disagreement`,
   `insufficient_sources`, `no_overlap`, `malformed_sources`),
   `disagreements` (time/field/values/diff_pct/sources), `disagreement_count`,
   `metadata_mismatches`, `overlap_bars`, `missing_by_source`,
   `policy="flag"|"reject"`. `reject` fail-closed на malformed, <2 источниках,
   отсутствии пересечения, ценовом/метаданном расхождении. В `fetch()` не
   встроен (никакого второго сетевого запроса/двойного расхода); вызывается
   явно для аудита/исследований.
3. **`/api/chart` — полный provenance envelope (P0-3 completion).**
   `_candle_fetch` персистит все поля `providers.provenance_envelope(df)`:
   `normalized_symbol`, `asset_class`, `timeframe`, `interval_seconds`,
   `last_bar_final`, `bar_open_semantics`, `validation_status` — поверх
   прежних `provider/source_symbol/instrument_fidelity/fetched_at` и
   `integrity`. `/api/chart` отдаёт их в `provenance` аддитивно; старые
   дисковые cache-payload'ы без новых ключей возвращают `None` (честное
   отсутствие, без выдуманных значений), `candles` не изменяются.
   `web/chart.html` (существующий единственный график, без дублирования)
   показывает компактный бейдж `renderDataQuality`: источник/fidelity/
   финальность последнего бара и флаги `stale`, `gaps`, `future`, `jumps`;
   при отсутствии метаданных — честно `НЕТ МЕТАДАННЫХ`.
4. **Тесты (10 новых, offline):** 9 в `tests/test_data_integrity.py`
   (`test_future_timestamps_flagged_and_reject_fails_closed`,
   `test_timezone_mismatch_naive_rejected_and_aware_offsets_normalized`,
   `test_unclosed_candle_not_final_and_paper_quality_rejects_it`,
   `test_invalid_ohlc_rejected_by_provider_and_paper_quality`,
   `test_provider_failure_cascade_attaches_integrity_and_never_silent_empty`,
   `test_cross_source_disagreement_flags_price_and_fidelity_mismatch`,
   `test_cross_source_within_tolerance_and_fail_closed_edges`,
   `test_cross_source_accepts_dataframe_sources_and_flags_symbol_mismatch`,
   `test_candle_fetch_persists_full_provenance_envelope`) и
   1 в `tests/test_paper_tick.py`
   (`test_tick_bad_data_blocks_auto_lifecycle_without_false_signal` — при
   `LD_PAPER_AUTO=1` битые данные не доходят до анализа/сигнала/ордера).
   Существующие тесты покрывают stale, missing candles, invalid OHLC,
   provider failure, provenance, unclosed bar/live bar filtering и отсутствие
   look-ahead (`tests/test_data_integrity.py`, `test_provider_validation.py`,
   `test_fault_injection.py`, `test_p0_market_risk.py`,
   `test_paper_tick.py`, `test_paper_engine.py`); `tests/test_chart_cache.py`
   проверяет exact-keys полного provenance и неизменность candles.

**Фактические результаты проверки (25.12.2026):** `ruff check .` — clean;
`python -m pytest -q` — **717 passed**; все 12 `node tests/*.mjs` — OK
(`soon pages render: 17 ok`); `git diff --check` — clean; новых зависимостей
нет; `strategy_signal`/`risk_guard`/`sizing`/`paper_engine` не изменялись;
`var/paper_state.json` не изменялся (584 байта, `created_at`/`updated_at`
25.12.2026 01:31 UTC). Live webui не перезапускался: процесс обслуживает
закоммиченный HEAD, uncommitted-код проверен offline-тестами.

**Остающиеся ограничения:** cross-source helper не заменяет автоматическую
двойную загрузку у провайдеров (нужны реальные данные нескольких источников);
календарь металлов моделирует ежедневный maintenance-час Mon–Thu 17:00–18:00 ET
(с 2026-12-29, `186d009`), но выходные/праздничные закрытия металлов без
operator-календаря всё ещё могут флажиться; live connectivity провайдеров
по-прежнему UNVERIFIED (offline-аудит).
Live-смоук 25.12.2026 на `/api/chart?symbol=EURUSD&interval=1h&range_=2mo`
(Yahoo) получил полный `provenance` + `integrity` и честно пометил
`stale=true` (последний закрытый бар на ~7 ч старше `fetched_at`) при
`gap_count=17` (воскресные 22:00/23:00 UTC и праздничный слот 24.12 23:00),
`future_count=0`; бейдж в UI показывает эти ограничения, paper-settlement
такие данные отклоняет.
