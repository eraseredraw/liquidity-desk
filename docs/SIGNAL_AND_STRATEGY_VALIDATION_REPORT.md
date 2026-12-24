# SIGNAL AND STRATEGY VALIDATION REPORT

**Дата:** 2026-12-24  
**Задача:** STEP 4–5 — сигнальный движок, Single Entry, Lot Acceleration.

## 1. Authoritative signal pipeline

`strategy_signal.signal_from_features()` подтверждён как единственный источник
правды: `strategy.analyze_symbol` собирает фичи → signal; `strategy_intelligence.
build_signal` оборачивает в reproducible snapshot; backtest (`backtest.py`,
`grid_backtest.py`, `setups_backtest.py`) использует те же формулы; paper
принимает сигнал через opt-in `process_signal`. Дублирующий сигнальный движок
**не создавался**.

Lifecycle-покрытие (paper-контекст):

| Переход | Реализация | Evidence |
|---|---|---|
| Candidate→Analyzing | thesis/analysis pipeline | `thesis.py`, `strategy.analyze_symbol` |
| Approved/Rejected | Risk Engine veto + reason | `paper_engine.validate_order` → `risk_guard.pre_trade_check` |
| Active | order open | `paper_engine._open_in_state` |
| Completed/Expired/Cancelled | settled/manual close/expired | `_settle`, `close_order`, `process_signal` TTL |
| Invalidated | partial | invalidation-причины есть у forecast, у order — нет универсального события |
| Immutable history | ✅ | order `signal` snapshot frozen (`_freeze_snapshot`), verdict/signals logs append |

Gap: универсальный signal registry для всех источников (thesis/alerts/agent
loop) отсутствует — статусы есть только в paper-контуре. Зафиксировано в плане
(P1-2), не скрыто.

## 2. Signal quality: score ≠ probability

- `signals_log.edge_verdict`: «преимущество» только при Wilson-low>50% и n>=100.
- `assistant_forecast._probabilities` — детерминированная эвристика, модуль сам
  помечает «оценки субъективны и не калиброваны».
- `calibration.py` — Brier/reliability/conviction bins c `MIN_SAMPLE=10` и
  low_data флагами.
- Phase 2 `entry_quality_report` — Brier/ECE только при declared probability и
  n>=30; эвристический score никогда не трактуется как вероятность.
- UI-поля score остаются score'ами; вероятностная формулировка без калибровки
  и OOS не используется.

## 3. Single Entry — аудит

**Сильное:** независимый paper-счёт (equity/cash/orders/events/signals/stats),
immutable strategy/version snapshot, Risk Engine авторитетен, WAIT/NO TRADE —
валидный исход, дубликат по символу отклоняется.

**Подтверждённые ограничения (не исправлялись — это scope экспериментов, а не
баги):**
- Управление позицией: fixed SL/TP + manual close; trailing (`sizing.trail_stop`)
  не встроен в paper lifecycle.
- Нет стратификации метрик по сессиям (kill zones есть в `strategy.py:26`, но
  не в diagnostics).
- Entry-условия (`strategy_signal.py:34-57`) валидированы F9/F9b только на
  assumption-издержках → NO-GO; менять пороги запрещено.
- Cost-чувствительность (`breakeven_cost_r`, `stress_2x_cost_net_r`) показывает
  порог, не измеренную доходность.

Look-ahead: отсутствует — сигнал считается на закрытых барах, backtest входит
по open следующего бара (`setups_backtest.py:150-167`).

## 4. Lot Acceleration — аудит

**Сильное:** независимый ledger; chain limits в конфиге
(`chain_max_depth=10`, `growth_cap=1.25`, `chain_margin_reserve=0.25`);
anti-martingale gate (`sizing.check_martingale` — риск не растёт после убытка);
`can_grow_lot` bound; worst-case covered тестами
(`tests/test_hedge_zero_risk.py`, 17 тестов).

**Подтверждённые ограничения:**
- E5b/E5c chain остаётся candidate-only: `chain.py` эмитит кандидаты, но не
  ведёт auto-прогрессию в paper — соответствует PRIORITY, не баг.
- Progression state живёт в paper-счёте, но отдельной chain-state машины с
  restart-восстановлением нет.
- Venue margin/liquidation для цепочки не моделируются (нет specs — P0-2/P1-3).

Worst-case: `test_hedge_zero_risk.py` покрывает худшие последовательности и
нулевые-risk инварианты; прогрессия не может обойти Risk Engine —
`validate_order` проходит через `pre_trade_check` для обоих счетов одинаково
(`paper_engine.py:327-337`).

## 5. Что исправлено в этой сессии

Кодовых багов сигнального/стратегического ядра не найдено — аудит подтвердил
корректность контрактов. Улучшение traceability: провайдер-происхождение
(normalized_symbol, asset_class, fidelity, finality) теперь фиксируется на
каждом fetch (P0-3) и является входом для будущих signal records.

## 6. Тесты (релевантные)

- `test_strategy_intelligence.py` (8), `test_strategy_research.py` (9),
  `test_setups.py` (17), `test_setups_backtest.py` (14), `test_zone_strategy.py`
  (6), `test_hedge_zero_risk.py` (17), `test_signals_log.py` (15) — все зелёные.
