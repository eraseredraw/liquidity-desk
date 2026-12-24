# PAPER TRADING AND BACKTEST REPORT

**Дата:** 2026-12-24  
**Задача:** STEP 8–9 — Paper Trading, интеграция сигналов, бэктест-валидация.

## 1. Paper Engine — подтверждённое поведение

- **Manual-first:** ордер открывается только явным POST; Risk Engine
  авторитетен (`paper_engine.validate_order` → `risk_guard.pre_trade_check`).
- **Automatic simulation:** opt-in `process_signal()` существует и работает
  (opened/duplicate/conflict/expired/missed/rejected), **выключен по умолчанию**
  (`LD_PAPER_AUTO=1`). Это соответствует `PRIORITY_TRADING_INTELLIGENCE.md` —
  автосимуляция не включается бездумно.
- **paper_trading.py** остаётся unwired archived candidate (проверено, не
  переписывался).
- **Независимость счетов:** `single_entry`/`lot_acceleration` — отдельные
  ledgers; cross-account leakage покрыт тестами
  (`test_paper_lifecycle.test_account_isolation...`).
- **Restart:** in-memory v1 миграция, восстановление после рестарта
  (`test_paper_lifecycle` restart-тесты).

## 2. Execution realism — что честно промоделировано

| Аспект | Поведение |
|---|---|
| Fill price | explicit request / закрытый H1 bar; reference ≠ guaranteed execution |
| SL/TP | только по закрытым H1-барам; SL-first при двойном касании (консервативно) |
| Finality | webui `_paper_data_quality`: `bar_time+3600<=now` + `fetched_at>=bar_time+3600`; live-бар не сеттлится (тест `test_paper_mark_uses_only_completed_bar...`) |
| FX settlement | missing USDJPY/USDCHF/EURUSD → блокировка, retry-eligible bar сохраняется |
| Costs | `core.costs` (assumption, `measured=false`); gross/net раздельно; после P0-2 — per-symbol measured честность при `LD_MEASURED_COSTS` |
| Bid/ask, slippage, latency, partial fills | **НЕ моделируются** — зафиксировано как limitation, не приукрашено |
| Swap/funding | не применяются |
| MFE/MAE | не записываются (gap — в плане) |
| Venue margin/liquidation | не моделируются (нет specs) |

## 3. Shadow Mode

**MISSING** — отдельного observation-only ledger нет. Paper fills уже можно
отключить, не открывая позиции (process_signal без ордера), но выделенного
shadow-журнала со сравнением signal→outcome без fills не существует.
Рекомендация P1-4 в плане; не реализовано в этой сессии, чтобы не расширять
scope рискового контура без авторизации на новый функционал.

## 4. Backtesting — валидация методологии

**Подтверждено корректным:**
- только закрытые бары, swing confirmation через k баров, вход по open
  следующего бара (no lookahead);
- geometry validation, консервативный SL-first;
- gross/net раздельно; net — основа GO;
- chronological 70/30 split, 12m/3m walk-forward;
- Wilson CI, deterministic bootstrap (seed=42), kill/go gates;
- buy & hold benchmark; Bonferroni/Holm/BH.

**F9/F9b подтверждены и не изменены:** 20/40 ячеек, **0 GO**, H70 rejected,
combined multiple testing 0 rejections, lookahead audit passed, survivorship
passed, `costs_measured=false`. Это честный NO-GO — система корректно
отклоняет слабую стратегию.

**Отсутствующие метрики:** Sharpe/Sortino/exposure в core summaries (Research
Lab добавляет PF/DD/recovery/consecutive losses/frequency); gap — в плане.

**Stale snapshot:** `reports/backtest_grid.json` от 2026-08-18; теперь гейты
показывают age/stale явно (P0-1) — пользователь не примет старую валидацию
молча.

## 5. Trade records

Сохраняются: signal_id, strategy/version, symbol, entry/stop/tp, lots, rr,
risk_pct, cost_r/cost_money, costs_measured/source, hypothesis, signal snapshot,
data_quality, opened_at, closed_at, exit, close_reason, gross_r, closed_r,
pnl_usd, marked_bars. Отклонённые/неисполненные сигналы сохраняются
(rejected/missed/expired в signals + order_vetoed events). Дубликаты одного
сигнала предотвращены (signal_id ledger).

## 6. Тесты

`test_paper_engine.py` (19), `test_paper_lifecycle.py` (9),
`test_paper_trading.py` (5), `test_setups_backtest.py` (14),
`test_f9_validation.py` (13), `test_f9b_validation.py` (10),
`test_replay.py` (8) — зелёные. Полный suite: 608 passed / 2 skipped /
1 known CRLF fail.

## 7. Остаточные блокеры

1. Издержки assumption → measured (путь готов, данных нет) — главный блокер
   любого GO.
2. Нет bid/ask/slippage — paper не доказывает live-исполнимость.
3. Shadow mode отсутствует.
4. MFE/MAE не записываются.
5. Sharpe/Sortino/exposure отсутствуют в core summaries.
