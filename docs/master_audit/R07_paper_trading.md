# REPORT 7 — PAPER TRADING AUDIT

**Полная версия:** [`docs/PAPER_TRADING_AND_BACKTEST_REPORT.md`](../PAPER_TRADING_AND_BACKTEST_REPORT.md).

## paper_engine.py (реализовано, верифицировано)

- Manual-first: ордер — только явный POST; Risk Engine авторитетен.
- **Automatic simulation:** opt-in `process_signal()` существует и работает
  (opened/duplicate/conflict/expired/missed/rejected), default OFF
  (`LD_PAPER_AUTO=1`). Ручной ввод ≠ автосимуляция — доки и код согласованы.
- Два независимых ledgers (`single_entry`, `lot_acceleration`): свой
  equity/cash/orders/events/signals/stats.
- Immutable snapshots: strategy/version/signal_id/signal/data_quality frozen.
- Execution: только закрытые H1-бары; SL-first при двойном касании; entry bar
  исключён; FX settlement fail-closed (missing USDJPY/USDCHF/EURUSD →
  blocked, retry-eligible bar сохраняется).
- Costs: `core.costs` (assumption, `measured=false`); gross/net раздельно;
  после P0-2 — per-symbol measured при `LD_MEASURED_COSTS`.
- Persistence: v2 state, in-memory v1 миграция, restart recovery — покрыто
  тестами.
- Configurable equity: `EQUITY_DEFAULT=100_000`, но per-call equity/risk_pct
  принимаются (validate_order/sizing) — $200 старт поддерживается без
  ослабления гейтов (min lot veto остаётся).

## paper_trading.py (отдельно)

**NOT WIRED** — archived candidate (score≥60 watcher → journal), честно
помечен в доках; не переписывался; не является автоматическим симулятором.
Удалён 31.12.2026 как неиспользуемый дубль `paper_engine.py`.

## Отсутствующее (gap, не скрыто)

| Компонент | Статус |
|---|---|
| Margin/partial exits в paper | NOT IMPLEMENTED (нет venue specs) |
| Chain progression auto-lifecycle | PARTIALLY (candidate-only) |
| MFE/MAE | NOT IMPLEMENTED (не записываются движком) |
| Shadow mode | NOT IMPLEMENTED (отдельный observation-only ledger отсутствует) |
| Slippage/latency | NOT IMPLEMENTED (assumption только) |
| Swap/funding | NOT IMPLEMENTED |

## Experiment isolation / reproducibility

- Paper state изолирован от journal/verdict logs; тесты через `tmp_path`.
- Strategy versioning: `STRATEGY_VERSIONS` (single-entry-v1, lot-acceleration-v1)
  + `params_fingerprint`.
- Runtime пользователя `var/paper_state.json` (открытая позиция) не затронут
  ни одной операцией аудита.
