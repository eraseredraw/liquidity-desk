# REPORT 5 — STRATEGY AUDIT

**Полные версии:** [`docs/SIGNAL_AND_STRATEGY_VALIDATION_REPORT.md`](../SIGNAL_AND_STRATEGY_VALIDATION_REPORT.md),
[`docs/TRADING_STRATEGY_REVIEW.md`](../TRADING_STRATEGY_REVIEW.md).

## Signal Engine

- **Single source of truth подтверждён:** `strategy_signal.signal_from_features()`
  используется live (`strategy.analyze_symbol`), backtest (`backtest.py`,
  `grid_backtest.py`, `setups_backtest.py`) и paper (`strategy_intelligence.build_signal`).
  Дублирующего движка нет.
- **Selectivity:** WAIT/NO TRADE валиден; tiers A–D в `signals_log.classify()`;
  D/none не записываются; honest WR verdict только при Wilson-low>50% и n≥100.
- **Lookahead:** отсутствует — closed bars only, вход по open следующего бара,
  swing confirmation через k баров (F9 lookahead audit 20/20 passed).
- **Гейты/вето:** trading_gates (holdout/observe), news veto (30 мин до high-impact),
  kill zones, ATR pause, correlation, max concurrent, weekly DD — все через
  `risk_guard.pre_trade_check`.
- **CHoCH/FVG/OB/EQH:** алгоритмы **отсутствуют** (grep 0 файлов) — в стратегии
  не используются, в UI не рисуются. BOS есть (M5).

## Single Entry (независимая)

- Lifecycle: setup → signal → risk approval → sizing → SL/TP → management →
  exit → statistics — полный в paper-контуре (`paper_engine` + immutable
  snapshots strategy/version/signal/data_quality).
- Отдельный ledger `single_entry`; прогрессия Lot Acceleration не смешивается.
- **Слабости (зафиксированы, не «баги»):** fixed SL/TP + manual close
  доминируют (trailing `sizing.trail_stop` не встроен в paper lifecycle);
  нет сессионной стратификации; издержки assumption → net expectancy недоказуем.
- Duplicate entry prevention: veto при открытом символе на счёте.

## Lot Acceleration / E5b / E5c (независимая)

- Отдельный ledger `lot_acceleration`; chain limits в конфиге
  (`chain_max_depth=10`, `growth_cap=1.25`, `chain_margin_reserve=0.25`).
- Anti-martingale: `check_martingale` (риск не растёт после убытка),
  `can_grow_lot` (prev ≤ next ≤ prev×cap) — uncontrolled escalation невозможна.
- Worst-case: `test_hedge_zero_risk.py` (17 тестов) покрывает худшие
  последовательности и zero-risk инварианты.
- **Chain state:** candidate-only (`chain.py` эмитит события, не ведёт
  auto-прогрессию) — соответствует PRIORITY, но full chain-state машина с
  restart recovery — незавершённая работа (PARTIALLY IMPLEMENTED).
- Progression не может обойти Risk Engine: оба счёта проходят один
  `pre_trade_check` (`paper_engine.py:327-337`).
- **Сравнение SE vs LA:** механизм есть (`strategy_intelligence.compare_accounts`
  — общее окно, общие символы); статистически значимого сравнения нет —
  выборки малы, издержки assumption.

## Net expectancy — текущее состояние

- F9/F9b: **0 GO cells** на assumption-издержках. Положительное net
  expectancy после реальных издержек **не доказано** ни для одной стратегии.
- Единственный путь к доказательству: measured costs (механика `LD_MEASURED_COSTS`
  готова, данных нет) → re-validation без касания HOLDOUT.
