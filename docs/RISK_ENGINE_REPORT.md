# RISK ENGINE REPORT

**Дата:** 2026-12-24  
**Задача:** STEP 6 — capital protection, configurable risk architecture.

## 1. Существующие контроли (подтверждены)

| Контроль | Реализация | Тесты |
|---|---|---|
| max risk per trade | `sizing.clamp_risk` (cap 2%) | `test_sizing`, `test_validate_uses_risk_engine...` |
| fractional Kelly | `kelly_risk_pct` (1/4) | `test_sizing` |
| anti-martingale | `check_martingale`/`next_risk_pct` — риск не растёт после убытка | `test_sizing` |
| lot growth cap | `can_grow_lot` (<= prev*1.25) | `test_hedge_zero_risk` |
| weekly drawdown | veto при <= -5R | `test_atr_risk_guard`, paper `validate_order` |
| ATR volatility pause | veto при >= 2.5x baseline | `test_atr_risk_guard` |
| max concurrent | 2 позиции | `test_vetoes_geometry...` |
| correlation veto | pairwise \|corr\|>0.7 | `risk_guard.pre_trade_check` |
| holdout/gate veto | `trading_gates.is_enabled` | `test_trading_gates` (14) |
| geometry | strict buy/sell ordering | `test_paper_engine` |
| FX conversion fail-closed | missing USDJPY/USDCHF/EURUSD → veto/blocked settle | `test_paper_engine` |
| duplicate symbol veto | один открытый символ на счёт | `test_paper_engine` |
| chain limits | depth/growth/margin reserve | `test_hedge_zero_risk` |

**Нельзя обойти:** paper `validate_order` для обоих счетов проходит через
`risk_guard.pre_trade_check`; прогрессия lot_acceleration не имеет отдельного
пути мимо Risk Engine.

## 2. Добавлено в этой сессии (P0-1)

`trading_gates.status()` теперь фиксирует на каждом гейте: `source`
(default|symbol_gates), `owner_override` (явное решение владельца),
`snapshot_age_days` и `snapshot_stale` — stale snapshot (текущий
`backtest_grid.json` от 2026-08-18, ~128 дней) больше не молчит.
`validation_snapshot_status()` доступна отдельно для UI/health.

## 3. Отсутствующие контроли (честный список)

| Контроль | Статус | Блокер |
|---|---|---|
| Available/used/free margin, margin level | **MISSING** | нет venue specs |
| Liquidation price / buffer | **MISSING** | нет venue specs |
| Max leverage / margin utilization | **MISSING** | нет venue specs |
| Funding/swap в риск-расчёте | assumption only | нет измеренных данных |
| Spread/slippage limits | assumption only | нет измеренных данных |
| Emergency stop (platform-wide kill switch) | **MISSING** | не реализовано |
| Multi-user profiles | **MISSING** (intentional) | premature для paper-only |
| Daily loss limit (кроме weekly DD) | **MISSING** | design decision |
| Portfolio-level margin projection | advisory only (`portfolio_exposure`) | нет venue specs |

Ключевой принцип соблюдён: где venue данные отсутствуют — помечено явно
(`spec incomplete` в отчётах), консервативное поведение, никаких выдуманных
margin-расчётов.

## 4. Venue specs слой (P0-2 связи)

Measured-costs схема (P0-2) создаёт паттерн для venue specs: opt-in файл →
fail-closed валидация → per-symbol честность. Этот же паттерн рекомендован для
`core/venue_specs.py` в `NEXT_STAGE_IMPLEMENTATION_PLAN.md` (P1-3): leverage,
margin mode, min lot/step/precision, fees, funding, liquidation buffer —
со спецификацией «incomplete spec = conservative».

## 5. Конфигурация

`config/risk_guard.json`: max_week_dd_r=-5R, corr_block=0.7, max/min_risk_pct
2/0.5, entry_score_min=60, max_concurrent=2, atr_pause_limit=2.5, chain
лимиты.Defaults консервативны при отсутствии/битом файле (`load_rules`,
`load_limits`). Hardcoded min lot 0.01 в sizing — зафиксирован как limitation
для venue-spec слоя.

## 6. Тесты

- `tests/test_p0_market_risk.py` (11 новых) — все зелёные.
- `test_sizing.py` (12), `test_atr_risk_guard.py` (5),
  `test_hedge_zero_risk.py` (17), `test_trading_gates.py` (14),
  `test_paper_engine.py` (19), `test_paper_lifecycle.py` (9) — зелёные.
- Полный suite: 608 passed / 2 skipped / 1 known CRLF fail.
