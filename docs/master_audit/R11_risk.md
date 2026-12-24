# REPORT 11 — RISK AUDIT

**Полная версия:** [`docs/RISK_ENGINE_REPORT.md`](../RISK_ENGINE_REPORT.md).

## Критические уязвимости — не обнаружено

Проверены пути обхода:
- Paper ордер **не может** миновать Risk Engine: `paper_engine.validate_order`
  → `risk_guard.pre_trade_check` → `sizing.size_trade` для обоих счетов
  (`paper_engine.py:327-337`).
- Прогрессия LA не имеет отдельного пути мимо гейтов.
- Missing FX rate → veto/blocked settlement (не тихий fill).
- Geometry строго валидируется (buy: stop<entry<tp; sell: tp<entry<stop).
- HOLDOUT/gate veto исполняется в рантайме, не строкой в advice.
- Daily/weekly DD, ATR pause, max concurrent, correlation, chain limits —
  активны и покрыты тестами.

## Экспозиционные лимиты (существующие)

max risk 2% (clamp + Kelly 1/4 cap), weekly DD −5R, max concurrent 2,
corr block 0.7, ATR pause 2.5x, chain depth 10 / growth cap 1.25 / margin
reserve 25%, duplicate symbol veto per account.

## Отсутствующие контроли (задокументированы, не скрыты)

| Контроль | Статус | Блокер |
|---|---|---|
| Available/used/free margin, margin level | MISSING | venue specs нет |
| Liquidation price / buffer | MISSING | venue specs нет |
| Max leverage / margin utilization | MISSING | venue specs нет |
| Funding/swap в risk-расчёте | assumption only | нет measured данных |
| Daily loss limit (отдельно от weekly DD) | MISSING | design decision |
| Platform emergency stop (kill switch) | MISSING | не реализовано |
| Multi-user profiles | MISSING (intentional) | premature |

## Crypto vs Forex

- Разделение частичное: `crypto` флаг в `core/symbols.py`, contract/quote specs;
  **нет** funding/OI/fees/liquidation для крипты и **нет** bid/ask/swap/session
  calendars для форекса. Venue-специфика не выдумывается — помечена incomplete.
- Personal balance/leverage не захардкожены: equity/risk_pct передаются per-call;
  конфиг `risk_guard.json` — единственный источник лимитов, defaults
  консервативны при его отсутствии.
- Leverage как замена edge: система не использует leverage вообще (paper) —
  риск-модель R-based.

## Stop-loss integrity

- SL-first при двойном касании (консервативно), только закрытые H1-бары,
  entry-bar исключение, retry-eligible бары при missing FX — все покрыты
  тестами (`test_paper_engine.py:101-155`).
- Trailing (`sizing.trail_stop`) — pure-функция, BE-lock инварианты тестируются;
  в paper lifecycle не встроен (зафиксировано).

## Integrity verdict

Обхода детерминированных риск-контролей не найдено. Главный *риск-пробел* —
не уязвимость, а отсутствие venue-слоя (margin/liquidation), что делает
невозможным доказать venue-безопасность размеров позиции — консервативно
помечено, не скрыто.
