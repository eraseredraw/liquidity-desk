# MTF-сигналы: H4 / H1 / M15

D1 остаётся в `liquidity_desk/trading/d1_breakout.py`; этот слой закрывает
нижние таймфреймы, которые просил владелец: **H4, H1 и M15**.

## Что сканируется

| ТФ | Модель | Правила | Статус |
|---|---|---|---|
| H4 | `ema_pullback` | fast=20, slow=50, откат к EMA в пределах 0.15×ATR, подтверждающее закрытие, стоп за тенью, цель 2R | research/paper, OOS-срез мал |
| H1 | `zone_liquidity` | существующий детерминированный сигнал `strategy.analyze_symbol` + `strategy_registry` (зона ликвидности/трендовый фильтр) | research/paper, движок H1 |
| M15 | `orb_m15` | пробой диапазона первой M15-свечи сессии 07:00 UTC, стоп за противоположной стороной, цель 2R | research/paper |
| M15 | `ema_pullback_m15` | EMA fast=50/slow=200, откат к fast EMA, подтверждающее закрытие, стоп за тенью, цель 2R | research/paper |

Все детекторы используют только **закрытые бары**; для последнего закрытого
бара добавляется технический next-bar placeholder, чтобы получить событие на
последнем закрытом баре, а не на будущем. Вход для сигнала — close сигнального
бара (приближение next-open из research), издержки — явное assumption
`cost_r=0.05`, `measured=false`. Это **не** доказательство edge и не live-ордер.

## Что происходит с сигналом

- `var/mtf_signals.json` — маркеры для `/chart` и `/api/mtf-signals`.
- Telegram: `mtf_signals.notify()` с дедупом по signal id (`var/mtf_alerts_state.json`);
  в сообщении явно указано «research/paper, не live».
- Виртуальная торговля: независимый счёт **`intraday`** в `paper_engine`
  (`risk_pct=0.25%`, market, SL/TP из сигнала, тот же Risk Engine, дедуп по
  `signal_id`, вето-кулдаун 1 ч).
- Каждый сигнал, включая вето, пишется в журнал `signals` счёта `intraday`
  через `paper_engine.record_signal_decision()` и виден в
  `/paper?account=intraday` в таблице «Сигналы счёта (включая вето)».
- `/api/mtf-signals` обогащает маркеры живым paper-статусом/ордером/PnL;
  D1-панель и MTF-панель на `/` показывают виртуальный статус.
- Агенты: `agent_desk.run_for_signals()` принимает и MTF-сигналы — 10 мест
  пишут события с `timeframe`/`model` в `var/agent_events.jsonl` (дедуп по
  `symbol_timeframe_model_bar_direction`).

## Запуск

```bash
python3 -m liquidity_desk.trading.mtf_signals --once --no-telegram
python3 -m liquidity_desk.trading.mtf_signals --loop --interval 900
# отключить авто-ордера / Telegram:
python3 -m liquidity_desk.trading.mtf_signals --once --no-paper --no-telegram
```

API: `GET /api/mtf-signals`, `GET /api/entry-markers` (MTF-маркеры также
попадают на `/chart`). Telegram-бот: `/mtf` и `/signals` (D1 + MTF).

## Ограничения

- H4/H1/M15-стратегии — research/paper-кандидаты; у H4/H1/M15 нет длинной
  независимой OOS-выборки, издержки не измерены, multiple testing не поправлен.
- M15-история бесплатных провайдеров ограничена ~60 днями; H4 собирается
  ресемплом H1 6mo.
- Risk Engine остаётся авторитетным: margin cap/max_concurrent могут дать
  вето; вето сохраняется в журнале сигналов для анализа.
- F9/F9b NO-GO, HOLDOUT, `signal_from_features()`, `measured=false` не тронуты.
