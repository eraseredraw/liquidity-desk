# REPORT 13 — MASTER PRIORITY MATRIX

Все находки трёх аудиторских сессий (Master System Audit, Master Execution Task,
TradingView Audit + этот reconciliation), сведённые в одну матрицу с приоритетом,
свидетельствами и критериями. Статусы колонкой: **OPEN** (не начато) /
**DONE** (сделано ранее и верифицировано).

## P0 — Критично для корректности/защиты капитала

| ID | Проблема | Статус | Evidence | Fix / Acceptance | Complexity |
|---|---|---|---|---|---|
| P0-1 | Stale validation snapshot молча влиял на гейты | **DONE** | `trading_gates.validation_snapshot_status()`, `status()` с `source/owner_override/snapshot_age_days/snapshot_stale`; тесты `test_p0_market_risk.py` | — | S |
| P0-2 | Издержки assumption; нет пути к measured | **DONE** (механика) / **OPEN** (данные) | `LD_MEASURED_COSTS` fail-closed schema, per-symbol honesty; данных нет — оператор | поставка MT5/broker export; `cost_r(measured=True)` | S (код) |
| P0-3 | Provenance/finality не доходили до UI | **DONE** частично | envelope на fetch; `/api/chart` всё ещё обрезает | TV-0: проброс envelope в chart-ответ; UI-badge | S |
| P0-4 | F9/F9b GO невозможен | OPEN (внешний блокер) | 0 GO cells; costs assumption | = P0-2 данные + re-validation без HOLDOUT | — |

## P1 — Существенно для логики/надёжности

| ID | Проблема | Статус | Evidence | Fix / Acceptance | Complexity |
|---|---|---|---|---|---|
| P1-1 | Gap/jump/stale detection в провайдерах | OPEN | `providers._validate_candles` — structural only | добавить gap/jump проверки без auto-fill; тесты | M |
| P1-2 | Нет unified signal registry/lifecycle | OPEN | статусы только в paper-контуре | append-only реестр candidate→invalidated | L |
| P1-3 | Нет venue specs (margin/leverage/liquidation) | OPEN | `risk_guard`/`sizing` без venue слоя | `core/venue_specs.py`, incomplete=conservative | L |
| P1-4 | Shadow mode отсутствует | OPEN | нет observation-only ledger | `trading/shadow.py` | M |
| P1-5 | Cross-source discrepancy | OPEN | не проверяется | отчёт расхождений источников | M |
| P1-6 | MFE/MAE не записываются | OPEN | paper trade records без них | поля в `_settle`/mark | S |
| P1-7 | 30m не-Yahoo скрытая зависимость | OPEN | `/api/chart` допускает 30m; Kraken/TD 30m не имеют | агрегатор или явная деградация | S |

## P2 — Архитектура/исследования/график

| ID | Проблема | Статус | Evidence | Fix | Complexity |
|---|---|---|---|---|---|
| P2-1 | webui.py монолит 2669 строк | OPEN | 132 top-level функций | router split после contract-тестов | L |
| P2-2 | Chart adapter отсутствует | OPEN | 4 страницы дублируют createChart | `web/js/chart_adapter.js` | M |
| P2-3 | Agent A/B не измеряется | OPEN | нет with/without-agent | research-lab experiment kind | M |
| P2-4 | Metrics раскиданы (нет Sharpe/Sortino) | OPEN | core summaries без них | `core/metrics.py` + parity-тесты | M |
| P2-5 | v5 upgrade (breaking) | OPEN | vendor v4.2.3 vs v5.4 | миграция всех страниц | L |
| P2-6 | `/api/chart/context` агрегатор | OPEN | 8 ad-hoc API на chart.html | единый read-only snapshot | M |
| P2-7 | Realtime обновление chart.html | OPEN | one-shot load | polling hook + backoff | S |

## P3 — Полировка/долг

| ID | Проблема | Статус | Evidence | Fix | Complexity |
|---|---|---|---|---|---|
| P3-1 | `SYSTEM_BRIEF.md` описывает другую систему | OPEN | ES/NQ legacy | banner «superseded» + phase tracker | S |
| P3-2 | `web/tradingview.html` файл-сирота (route `/tv` → 307 `/`) | OPEN | `webui.py:485-488` | пометить; удалить после одобрения | S |
| P3-3 | mem_* дубли в 5 модулях | OPEN | guarded imports | `core/mem.py` | M |
| P3-4 | CRLF/LF UI тест fail | OPEN | известный baseline | нормализация line-endings | S |
| P3-5 | requirements не объявляет numpy/matplotlib | OPEN | импортируются в research/tests | дополнить extras | S |
| P3-6 | Lazy цикл providers↔strategy | OPEN | `providers.py:418` ↔ `strategy.py:186` | вынести fetch_candles_yahoo из strategy | M |
| P3-7 | Legacy UI pages | OPEN | index/dashboard дубли | редиректы после паритета | M |
| P3-8 | TradingView roadmap (TV-1…TV-6) | OPEN | `TRADINGVIEW_INTEGRATION_AUDIT.md` | поэтапно, за воротами очереди | XL |

## Матрица зависимостей

```
P0-2 (данные оператора) → пере-валидация F9-подобная
P1-1..P1-7 → независимы, малый регрессионный риск
P1-3 (venue specs) → разблокирует LA-визуализацию + margin-контроли
P1-2 (signal registry) → разблокирует TV-4 (signals on chart)
P2-2/P2-6 (adapter) → разблокируют TV-1..TV-4
P2-5 (v5) → разблокирует panes (RSI/MACD отдельными панелями)
```
