# REPORT 14 — NEXT DEVELOPMENT TASK

## 1. Что уже завершено (верифицировано)

- Phase 1/2/3 — **COMPLETE** (paper core, strategy intelligence, research lab);
  608 passed / 2 skipped / 1 known CRLF fail; ruff clean; Node 11/11.
- Master System Audit Phase A–D + Master Execution Task: P0-1/P0-2(механика)/
  P0-3(envelope) реализованы и протестированы.
- TradingView Audit: 47.2%, TV-roadmap готов.
- Исторические NO-GO (F9/F9b) сохранены immutable.

## 2. Оставшиеся блокеры

1. **Measured costs отсутствуют** — единственный блокер GO (данные оператора).
2. Gap/jump-детекция, venue specs, signal registry, shadow mode — инфраструктурные
   пробелы (P1), не блокеры прибыли напрямую, но нужны для доказуемости.
3. Agent value не измерен (нет A/B).

## 3. Правильная следующая фаза по существующему roadmap

`PRIORITY_TRADING_INTELLIGENCE.md` приоритет 1 — **Market Data Quality** —
остаётся незакрытым лидером: P0-3 дал provenance, но gap/jump/stale-детекция
и cross-source discrepancy (R04 пробелы 1–3) не реализованы. Это и есть
следующая фаза, и она совпадает с P1-1/P1-5 матрицы.

## 4. Единственная задача с наибольшей ценностью

**NEXT TASK: Market Data Integrity — gap/jump/stale detection + provenance
до UI (P1-1 + P0-3-завершение + P1-7).**

**Почему она, а не другое:**
- Это приоритет #1 действующего roadmap-документа проекта (не мой выбор —
  зафиксированное направление).
- Все downstream выводы (сигналы, paper fills, исследования, график) наследуют
  целостность данных; недетектированный gap — прямая угроза корректности
  будущей re-validation с measured costs (следующей после поставки данных).
- Дешёвое исполнение: чистые проверки поверх уже существующих envelope-полей
  (`interval_seconds`, `fetched_at`, `last_bar_final`), без изменения сигнального
  ядра; минимальный регрессионный риск.
- Разблокирует P0-3-завершение (provenance до UI) и P1-7 (30m-честность) тем же
  коммитом контракта.

## 5. План реализации (после вашей авторизации)

1. `providers.integrity_report(df, envelope)` — gap-детекция по
   `interval_seconds` (пропущенные слоты, ожидаемые по asset-class сессиям),
   abnormal jump check (ATR-бейслайн из баров, конфигурируемый порог),
   stale-детекция (`fetched_at − last_close > threshold`).
2. Fail-closed семантика: отчёт прикладывается к fetch-результату; **никаких
   auto-fill/интерполяций**; политики `flag | reject` — по умолчанию `flag`
   для research, `reject` для paper-settlement пути (конфигурируемо).
3. `/api/chart` возвращает provenance + integrity summary (завершение P0-3).
4. 30m/агрегаты: явная ошибка при недоступном базовом TF, без подмены.
5. Тесты: gap-jump-stale fixtures, cross-provider, UTC-границы, weekend/FX
   сессии, crypto 24/7; регресс полного suite.

## 6. Measurable acceptance criteria

- Искусственный gap 3 баров детектируется с точным списком missing slots.
- Jump > порога помечен `jump_flag`, данные не искажаются.
- Stale (fetched_at старше 2×interval от last close) помечен `stale=true`.
- `/api/chart` ответ содержит `provenance` + `integrity` поля.
- Полный pytest не хуже 608 passed; новые тесты ≥ 8.
- Сигнальные формулы и paper-поведение не изменились (fixture parity).

## 7. Ready-to-execute prompt для следующей задачи

```
TASK: LIQUIDITY DESK — MARKET DATA INTEGRITY LAYER (P1-1 + P0-3 completion)

Scope (additive only; no signal/risk/paper behavior changes):
1. liquidity_desk/data/providers.py: add integrity_report(df) -> dict computing:
   missing_slots (by interval_seconds, expected cadence per asset class),
   jump_flags (ATR-baseline configurable threshold), stale flag
   (fetched_at vs last closed bar), all deterministic, no auto-fill.
2. Attach report to fetch() result attrs; expose via /api/chart response
   (provenance + integrity), do not alter existing candle fields.
3. 30m/aggregated TFs: explicit 400/503 with reason when base TF unavailable;
   never substitute.
4. Tests (tests/test_data_integrity.py, ≥8): gap list exactness, jump flag,
   stale flag, UTC boundaries, FX weekend vs crypto 24/7, provenance passthrough,
   parity of existing candle output.
5. Full pytest (target ≥608 passed), ruff clean, no new dependencies.
Constraints: budget $0; no network in tests; no changes to strategy_signal,
risk_guard, sizing, paper_engine; preserve var/paper_state.json.
Deliverables: code + tests + docs/DATA_INTEGRITY_REPORT.md (short).
Commit/push only after full verification, per existing workflow.
```

## 8. Когда переходить к Autonomous Research Lab

Базовая Lab-инфраструктура завершена (Phase 3 COMPLETE). Расширение Lab
(агентные A/B, regime-strategy pairs, авто-сбор данных) разумно после:
(1) measured costs подключены и первая re-validation выполнена — иначе все
новые эксперименты упрутся в assumption-costs потолок; (2) market data
integrity закрыта — иначе эксперименты на гэповых данных невалидны. Оценка:
1–2 задачи очереди (P1-1 + P0-2-данные) до старта Lab-расширения. Phase 7/8
(UI redesign) — не начинаем: более ранние приоритеты не закрыты.
