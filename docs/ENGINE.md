# ENGINE (F17)

Торговый движок Liquidity Desk: от свечей до вердикта и журнала. Система —
исследовательский инструмент без исполнения ордеров; торговля ручная.

## 1. Поток данных

```
providers.py (TwelveData → Finnhub → Kraken → Yahoo)
        │  OHLC по Yahoo-тикеру; ключи провайдеров — в заголовках
        ▼
strategy.py / strategy_signal.py
        │  уровни H4/D1, зоны ликвидности, тренды W1/D1/H4/H1, EMA200
        │  signal_from_features(...) — единственный источник сигнала
        ▼
   ┌────────────┬──────────────────┬───────────────────┐
   ▼            ▼                  ▼                   ▼
sentinel.py  advice.py         setups.py          llm/verdict.py
(фон)        (по запросу)      (reversal/breakout) (AI-вердикт — совет)
   │            │                  │
   │            ▼                  ▼
   │       signals_log.py     setups_backtest.py / validation_f9.py
   │       (тиры A–D, грейд) (DEV/OOS/HOLDOUT, kill, H70)
   ▼
alerts.py / telegram_alert.py / agent_loop.py / chain.py
```

## 2. Ядро сигнала

- `liquidity_desk/core/symbols.py` — единый источник вселенной: 10
  инструментов (`XAUUSD`, `GBPUSD`, `EURUSD`, `GBPJPY`, `DAX`, `BTCUSD`,
  `USDJPY`, `AUDUSD`, `EURJPY`, `USDCHF`) с Yahoo-тикером, contract/quote,
  `sl_buf`, `tp_buf`, `zone`, `hold`, `k`, `filter`, `currencies`.
  `strategy.YAHOO_SYMBOLS` / `SYMBOL_PARAMS` и
  `econ_calendar.SYMBOL_CURRENCIES` — реэкспорт этого же источника.
- `strategy_signal.signal_from_features(last, ema200, h4_trend, d1_trend,
  liquidity_buy, ...)` — **C2-контракт**: одна и та же логика для лайва,
  бэктеста и сетки. Формулы не менять.
- `strategy.py` — расчёт уровней/пулов/зон/структуры и MTF-трендов.

## 3. Валидация и гейты

- **Протокол DEV → OOS → HOLDOUT** (`grid_backtest.py`,
  `reports/backtest_grid.json`): `holdout_ok` — решающая проверка;
  положительный DEV при отрицательном holdout означает переобучение.
- **`core/trading_gates.py`** — holdout-гейты из
  `config/sentinel_config.json` (`symbol_gates`); режимы
  `is_enabled` / `is_observable` / `gate_mode` / `gate_reason`.
  Торгуем только прошедшие holdout; остальные пишутся в архив в режиме
  наблюдения.
- **`trading/setups.py`** — `reversal_setup` (M5 BOS в зоне) и
  `breakout_setup` (H1 close за зоной + 0.5 ATR, SL 1.5 ATR, TP 2 ATR),
  тиры A–D, `tier_stats` с Wilson-интервалом.
- **`trading/setups_backtest.py`** — событийный бэктест без lookahead:
  вход на open следующего бара, split 70/30, walk-forward 12×3 мес,
  bootstrap/Wilson/Holm, B&H.
- **`trading/validation_f9.py`** — F9: split 50/25/25, per-tier таблицы,
  bootstrap CI, Bonferroni/Holm/BH, kill-критерии, H70, аудит lookahead,
  схема `f9.validation.v1`, отчёт `reports/f9_validation_report.json`.
  Текущий вердикт — **NO-GO** (H70 rejected, 18/20 kill, 0 GO; все
  издержки — assumption `measured=false`).
- **Fallback-форма H70** (не рекомендация входа): stop 1 ATR, target 3–4 ATR,
  ожидаемый WR 30–45%, условие — положительный net-эдж на holdout после
  перехода на measured costs (F1).

## 4. Издержки и сайзинг

- **`core/costs.py`** + `config/costs.json` — модель издержек
  (spread/commission/swap pct). Пока `_meta.measured=false`
  (`source=assumption`): значения консервативны, но не измерены; после
  экспорта MT5 M1/тиков F1 пересчитывает модель и F9.
  `cost_r` / `net_r` переводят издержки в R.
- **`core/sizing.py`** — quarter-Kelly с потолком из
  `config/risk_guard.json` (`max_risk_pct=2.0`, `min_risk_pct=0.5`),
  антимартингейл (`check_martingale`, `can_grow_lot`), трейлинг SL
  (`trail_stop`: безубыток на +1R далее по структуре/ATR), holdout-гейт в
  `size_trade`, `next_risk_pct`. C2-формулы лота в UI не затронуты.

## 5. Сигналы, журнал, вердикты

- **`core/signals_log.py`** — журнал сигналов: тиры A–D, `classify`,
  `record`, `grade` (грейд по барам: first touch entry/SL/TP, hold),
  `wilson`, `stats`, событийный тир `event` vs `base` (окно −4ч/+3ч вокруг
  события), `geometry_from_zone`. Чтение/запись — атомарная
  (`var/signals_log.json`).
- **`core/verdict_log.py`** — архив вердиктов со SHA-256 снимка; исходы по
  1/3/5 дневным закрытиям; отдельный тип `assistant_forecast`, грейдится по
  часовым барам; авто-грейдинг в `webui.py` каждые `LD_GRADE_INTERVAL_S`
  (300 с по умолчанию).
- **`core/journal.py`** — журнал сделок в R; `record_chain_leg` для цепочек.
- **`trading/indicator.py`** — композитный скор входа 0–100:
  тренды W1/D1/H4/H1 (25), holdout (25), сигнал движка и RR (20),
  близость зоны ATR (15), сессия/вето (10), контекст ±5 (сентимент, новости,
  RSI, близкое событие). Жёсткие гейты входа; `verified_edge=true` только
  при measured costs и положительном net-эдже — сейчас `false`.
- **`trading/chain.py`** — E5b/E5c: кандидаты zero-risk hedge / positive
  lock, точный расчёт SL по zero-P&L с издержками (`exact_zero_lock_sl`),
  лимиты `chain_max_depth`, `growth_cap`, `chain_margin_reserve`,
  `chain_brier_gate`; события `chain_candidate` /
  `chain_candidate_blocked` / `chain_candidate_expired` в
  `var/agent_events.jsonl`. Движок только генерирует кандидатов.
- **`llm/verdict.py`** — AI-вердикт по снимку (совет, не подменяет уровни
  и SL/TP); **`llm/llm_review.py`** — бык/медведь/судья в `agent_loop`,
  события `llm_review` / `llm_review_skipped`, сравнение с оракулом;
  **`llm/oracle.py`**, **`llm/assistant_forecast.py`**,
  **`llm/verdict_review.py`**.
- **`data/events.py`** — событие → точка на графике (новостной драйвер);
  **`data/econ_calendar.py`** — вето за 30 мин до high-impact события;
  **`data/fxssi.py`** — контрарный сентимент; **`data/finnhub_stocks.py`** —
  информационный слой по акциям (цена + консенсус, не источник сигналов).
- **`trading/agent_loop.py` / `strategy_registry.py`** — маршрутизация →
  план → шаг → оценка → стоп → синтез; LLM-ревью после синтеза.

### Read-only слой для UI (F13–F16)

- `liquidity_desk/webui.py` отдаёт аддитивные read-only данные для деска:
  `/api/agents` (ростер 10 мест, активность только из записей
  `chain.load_events`, `state="events_recorded"|"no_events"`, `events_count`,
  `last_event`, `orders_sent=false`, `read_only=true`, `mode="research/demo"`),
  `/api/desk/events` (поток событий), `/api/sizing` (лимиты из `core/sizing.py`
  и `config/risk_guard.json`), `/api/ui-journal` (зеркало журнала планов),
  `/api/indicator` и `/api/projection` (условные сценарии).
- Ни один из этих эндпоинтов не меняет торговую логику и не отправляет
  ордера: они только читают снимок, события, журнал и конфиг. `chain.py`
  генерирует кандидатов, но UI показывает их как кандидатов, не как сделки.
- Детальные UI-контракты (B4–B8, a11y, 360px, первый кадр) — в `docs/UI.md`,
  разделы 5 и 8.

## 6. Инварианты и честность

- `signal_from_features`, `lotsFor`, `tradePnl`, `tradeR`,
  `journalStats`, `localStorage`-ключи — C2-контракты, менять нельзя.
- Нет lookahead в детекторах/бэктесте; «взгляд вперёд» — отдельный слой
  `projection.py` (`conditional=true`, `executed=false`).
- Издержки пока assumption: любой `verified_edge` / net-показатель обязан
  нести `costs_source` и `costs_measured`.
- F1 заблокирован (нет реального TwelveData-ключа и MT5 M1/тиков);
  F9 — NO-GO; F10 (forward validation) ждёт разблокировки F1.
- UI не заявляет статусы auto/live/trading/online: ростер и лента событий
  показывают только фактические записи, пустые состояния и баннеры ошибок
  без выдуманных чисел. `costs_measured=false` / `costs_source=assumption`
  сохраняются во всех поверхностях.
- C2-контракты и `ld_*`-ключи не тронуты в F13–F16; формулы/пороги не
  менялись.

## 7. CLI и проверка

```bash
python -m liquidity_desk.research.backtest
python -m liquidity_desk.research.grid_backtest
python -m liquidity_desk.trading.validation_f9
python -m liquidity_desk.trading.advice --symbol XAUUSD
pytest -q
```

Документация: `docs/UI.md` (контракты интерфейса, F16), `docs/SIGNALS_UPDATE.md`
(вердикты H70/F9b), `docs/SESSION_REPORT_F*.md` (пофазовые отчёты).
