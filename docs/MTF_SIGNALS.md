# MTF-сигналы: M15 ORB (валидированный кандидат)

D1 остаётся в `liquidity_desk/trading/d1_breakout.py`. После честной
OOS-проверки ([MTF_VALIDATION.md](MTF_VALIDATION.md)) live-сканер отправляет
только модель, прошедшую bench: **M15 Opening Range Breakout (07:00 UTC)**.
H4 EMA pullback, H1 Zone Liquidity (F9/F9b NO-GO) и M15 EMA pullback
показали отрицательный OOS и убраны из live-эмиссии — они остаются
research-only в `research/m15_strategies.py` и перепроверяются
`research/mtf_validation.py`.

## Что сканируется

| ТФ | Модель | Правила | Статус |
|---|---|---|---|
| M15 | `orb_m15` | пробой диапазона первой M15-свечи сессии 07:00 UTC, стоп за противоположной стороной, цель 2R | **live-кандидат: 9/10 проверок** (OOS +0.146R, n=156, paper +0.150R) |
| H4 | `ema_pullback` | fast=20, slow=50, touch 0.15×ATR, 2R | research-only: OOS −0.058R, 1/10 |
| H1 | `ema_pullback` | fast=50, slow=200, touch 0.25×ATR, 2R | research-only: OOS −0.114R, 1/10 |
| H1 | `zone_liquidity` | движок `strategy.analyze_symbol` | research-only: F9/F9b NO-GO |
| M15 | `ema_pullback_m15` | fast=50/slow=200, touch 0.25×ATR, 2R | research-only: OOS −0.044R, 1/10 |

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
- **Оценка исходов MTF-маркеров**: `mtf_signals.grade_signals()` (и CLI
  `--grade`, и автоматически каждый цикл `--loop`) грейдит pending-маркеры
  по будущим закрытым барам (stop-first, до 32 баров, hit = rr, miss = −1R,
  time = R по закрытию). Статус/исход видны в `/api/mtf-signals` и на
  карточках MTF на `/`. Первый live-исход: USDJPY M15 EMA pullback —
  `miss −1.00R` (подтверждает отрицательный OOS этой модели).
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

- M15 ORB — research/paper-кандидат: OOS-окно 60 дней, train отрицателен,
  издержки — assumption, multiple testing не поправлен (см. MTF_VALIDATION.md).
- H4/H1/M15 EMA и H1 Zone — research-only: отрицательный OOS / NO-GO, в
  Telegram и paper-счёт новые сигналы по ним не идут.
- M15-история бесплатных провайдеров ограничена ~60 днями.
- Risk Engine остаётся авторитетным: margin cap/max_concurrent могут дать
  вето; вето сохраняется в журнале сигналов для анализа.
- F9/F9b NO-GO, HOLDOUT, `signal_from_features()`, `measured=false` не тронуты.
