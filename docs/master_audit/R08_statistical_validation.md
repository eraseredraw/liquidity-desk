# REPORT 8 — STATISTICAL VALIDATION

**Полные версии:** F9/F9b секции README (обновлены),
[`docs/PAPER_TRADING_AND_BACKTEST_REPORT.md`](../PAPER_TRADING_AND_BACKTEST_REPORT.md).

## Текущие результаты (проверены в `reports/*.json`, не переписаны)

| Валидация | Результат |
|---|---|
| F9 (10 симв × 2 setups; 20 cells; DEV50/OOS25/HOLDOUT25) | **NO-GO**: 0/20 GO cells; H70 rejected; lookahead audit 20/20 passed; survivorship 10/10 passed |
| F9b (fallback shape stop1/target 3–4 ATR; 40 cells) | **NO-GO**: 0/40 GO; expected WR band 30–45% не достигнута |
| Combined multiple testing (F9+F9b, 60 cells; Bonferroni/Holm/BH) | **0 rejections** (минимальный raw p 0.12288) |
| Grid snapshot (`backtest_grid.json`) | STALE — 2026-08-18; гейты экспонируют age/stale (P0-1) |
| Costs | `measured=false`, `source=assumption` во всех отчётах |

**NO-GO не переворачивался сменой порогов** — kill/go gates
(`setups_backtest.kill_criteria/go_criteria`) не менялись; исторические
отчёты immutable.

## F1 blockers (что именно блокирует независимую forward-валидацию)

1. **Measured costs отсутствуют** — единственный первичный блокер. Всё
   необходимое на стороне кода готово:
   - приём: `LD_MEASURED_COSTS` → fail-closed валидация
     (`data.validate_costs.validate_costs`) → per-symbol measured/assumption
     честность (`core/costs.py`);
   - тесты: `tests/test_p0_market_risk.py` (override/coverage/fail-closed).
   Нужны только данные: MT5/broker экспорт спредов/комиссий/свопов (опционально,
   бесплатно, без исполнения).
2. **Bid/ask/slippage** — недоступны у free-провайдеров; до measured-данных
   моделировать нельзя (запрещено выдумывать).
3. **FX conversion rates** для settlement — берутся из рынка (fail-closed при
   отсутствии), не блокер.

## Что требуется для следующей валидации

1. Оператор поставляет measured-costs файл → `LD_MEASURED_COSTS=...` →
   `cost_r(measured=True)` по покрытым символам.
2. Re-run F9-подобного протокола **без касания HOLDOUT** (тот же
   chronological split; HOLDOUT оценивается один раз по готовому правилу).
3. Multiple-testing correction по всем ячейкам (механизм есть).
4. Отчёт с sample sizes, CI, cost provenance; GO-критерий прежний
   (holdout net exp ≥ +0.3R и n ≥ 20).

## Дополнительные метрики

Sharpe/Sortino/exposure — отсутствуют в core summaries (PF/DD/recovery/
consecutive losses/frequency есть в Research Lab). Рекомендация — общий
metrics service (P2 очереди); на F1-блокер не влияет.
