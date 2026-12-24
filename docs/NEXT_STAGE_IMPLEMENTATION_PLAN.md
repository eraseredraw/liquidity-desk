# NEXT STAGE IMPLEMENTATION PLAN

**Дата:** 2026-12-24  
**Контекст:** Master Execution Task выполнен (STEP 1–9), F9/F9b NO-GO сохранены,
P0-блок (gates snapshot-age, measured-costs schema, provider envelope)
реализован и протестирован. Это план следующей очереди — не started.

## Приоритет 1 — измеренные издержки как данные (единственный блокер GO)

**Почему первым:** F9/F9b отлонены на assumption-издержках; без измеренных
spread/commission/swap ни один результат не может стать GO, независимо от
логики. Всё остальное — инфраструктура вокруг этого факта.

- Оператор поставляет MT5/broker CSV/JSON export (optional, free).
- Механика приёма готова: `LD_MEASURED_COSTS` → fail-closed валидация →
  per-symbol measured честность (`core/costs.py`, `data/validate_costs.py`).
- Acceptance: валидный файл → `cost_r(measured=True)` по покрытым символам;
  битый файл → громкий отказ; unset → прежнее поведение. Уже покрыто тестами
  (`tests/test_p0_market_risk.py`).
- После появления данных: пере-прогон F9-подобной валидации без TOUCHING
  HOLDOUT.

## Приоритет 2 — Market state gaps (P1 из аудита)

1. Gap-detection по ожидаемому интервалу + abnormal jump check
   (`providers.py`), без auto-fill.
2. Cross-source discrepancy report.
3. Persist provenance envelope в webui chart cache.
Acceptance: stale/gapped/jumped данные не порождают сигналов; fallback
виден.

## Приоритет 3 — Venue specs слой (P1-3)

`core/venue_specs.py` по паттерну measured-costs: opt-in файл с
leverage/margin mode/min lot/step/precision/fees/liquidation buffer;
`incomplete spec = conservative`. Интеграция в `sizing.size_trade` /
`risk_guard.pre_trade_check` с возвратом spec-полноты. Тесты: margin
shortfall, liquidation buffer, missing spec fail-closed.

## Приоритет 4 — Unified signal registry (P1-2)

Append-only lifecycle-реестр (candidate→...→invalidated) для всех источников;
immutable records; provider/data-quality поля из P0-3 envelope. Не меняет
существующие signal paths — additive.

## Приоритет 5 — Shadow mode (P1-4)

Observation-only ledger: сигнал → outcome без virtual fills; отдельный от
paper orders. Тесты: no order created, restart persistence.

## Приоритет 6 — Core metrics completion

Sharpe/Sortino/exposure в общий metrics service; parity-тесты с существующими
PF/DD/recovery. Используется paper/backtest/research.

## Приоритет 7 — Agent A/B harness (P2-5)

Preregistered with/without-agent эксперименты как research-lab kind;
one-factor-at-a-time; Holm correction. Решение о simplify/disable агентов —
только по данным.

## Приоритет 8 — Documentation/UI debt (P3)

- README: 611 тестов, актуальный holdout-статус, стек.
- SYSTEM_BRIEF: заменить ES/NQ legacy.
- shell NAV: добавить `/strategy`, `/research`.
- Убрать unpkg CDN дубль (local vendor only).
- mem_* consolidation.
- CRLF/LF UI-тест baseline.

## Явно отложено (не текущие приоритеты)

- TradingView chart adapter/overlays (P2-1/P2-2) — после trading-intelligence
  очереди по решению владельца.
- UI redesign.
- Broker/live execution — запрещено scope'ом.
- Multi-user profiles — premature.

## Зависимости и порядок

```
P1 measured costs (operator data) ──┐
                                    ├→ F9-like revalidation (no HOLDOUT touch)
P2 market gaps ─────────────────────┤
P3 venue specs ─────────────────────┤
P4 signal registry ──→ P5 shadow ───┴→ P6 metrics → P7 agent A/B → P8 docs/UI
```

## Риски

- Данные издержек могут не появиться — тогда остаётся честный paper-only
  режим; это допустимый исход.
- Venue specs без реального брокера останутся incomplete — консервативный
  режим обязателен.
- Любой новый функционал — additive, за тестами, без изменения существующих
  вердиктов/истории.
