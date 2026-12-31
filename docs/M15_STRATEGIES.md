# M15 intraday entry strategies — research bench

Дата: 2026-12-31. Статус: **research / paper-only**, не production-сигнал и не
разрешение на реальные ордера. F9/F9b остаются NO-GO; издержки — assumption
(`measured=false`), пока не поставлен валидированный экспорт брокера.

## 1. Что искали

Пользователь попросил внутридневные проходы (не минутный скальпинг) с
понятными точками входа, направлением, стопом/целью и примерным расчётом
импульса. В интернете проверялись самые распространённые профессиональные
подходы, которые можно выразить механически по OHLC M15 без тиков и L2:

- **Opening Range Breakout (ORB)** — пробой диапазона первых минут/баров
  сессии. Академическая база: Zarattini & Aziz (2023), SSRN
  [4416622](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=4416622);
  Zarattini, Barbon & Aziz (2024) по 5-minute ORB, SSRN
  [4729284](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=4729284).
  Важная оговорка: в независимом разборе QuantInsti
  [Opening Range Breakout](https://www.quantinsti.com/articles/opening-range-breakout-strategy/)
  на QQQ 15- и 30-минутные диапазоны в их выборке теряли деньги, а край
  ORB сопоставим с издержками. Поэтому ORB на M15 — гипотеза для локальной
  проверки, а не «готовый заработок».
- **Liquidity sweep + reclaim (ICT/SMC)** — снятие стопов за предыдущим
  максимумом/минимумом и возврат закрытием обратно. Механические правила
  (свип, reclaim, глубина в ATR, вход на открытии следующего бара) описаны в
  [BuildAlpha: How to Backtest ICT and Smart Money Concepts](https://www.buildalpha.com/backtest-ict-and-smc/).
  Вендорский бэктест [Backtrex](https://backtrex.com/en/blog/liquidity-sweep-strategy-backtest-results)
  сообщает PF 1.68 на 1 247 сделках EURUSD/XAUUSD за 5 лет с kill-zone
  фильтром, но это не независимая проверка; 2022 год там убыточный.
- **Break of Structure + Fair Value Gap retest (ICT/SMC)** — пробой
  подтверждённого свинга с импульсом, образование 3-барного FVG и вход после
  ретеста разрыва. Там же у BuildAlpha описаны BOS/FVG как проверяемые
  геометрические условия; субъективные «order blocks» без строгой разметки мы
  не кодируем.
- **EMA trend pullback** — продолжение тренда после отката к быстрой EMA с
  подтверждающим закрытием; классический trend-following baseline. Обзор
  категорий стратегий: [StoneX](https://www.stonex.com/en-gb/news-and-analysis/forex-trading-strategies/).

Минутный скальпинг, VWAP-реверсия и order-block-сценарии сознательно не
добавлены: первые вне интереса пользователя, для VWAP нужны надёжные объёмы,
а order block слишком субъективен для честного теста без разметки.

## 2. Что реализовано

Модуль: [`liquidity_desk/research/m15_strategies.py`](../liquidity_desk/research/m15_strategies.py).
Он чистый, офлайн, без сети и без исполнения ордеров; вход всегда на открытии
следующего бара, при одновременном касании стопа и цели в одном баре
срабатывает стоп (консервативно). Все детекторы используют только бары до
сигнального; добавление будущих баров не меняет прошлые события.

| id | Правила | Основные параметры |
|---|---|---|
| `orb_m15` | диапазон первых `range_bars` M15-баров от `session_start_utc`; закрытие за диапазоном (+ATR-буфер) → вход next open; стоп = противоположная сторона диапазона; цель = `tp_r` × риск | `session_start_utc=07:00`, `range_bars=1`, `session_hours=4`, `tp_r=2`, `buffer_atr=0` |
| `liquidity_sweep_m15` | low/high выходит за экстремум `lookback` баров минимум на `min_sweep_atr`×ATR и закрывается обратно внутри; стоп за экстремумом свипа; цель `tp_r`×риск | `lookback=20`, `min_sweep_atr=0.1`, `stop_buffer_atr=0.1`, `tp_r=2` |
| `bos_fvg_retest_m15` | подтверждённый strict-свинг (`swing_k`) пробит закрытием с импульсом `min_break_atr`×ATR и 3-барным FVG; ожидание ретеста FVG; invalidation — закрытие за FVG или стоп; вход next open | `swing_k=2`, `min_break_atr=0.1`, `retest_window=12`, `tp_r=2` |
| `ema_pullback_m15` | fast EMA выше/ниже slow EMA; откат к fast EMA в пределах `touch_atr`×ATR и подтверждающее закрытие; стоп за тенью; вход next open | `fast=50`, `slow=200`, `touch_atr=0.25`, `tp_r=2` |

Дополнительно есть `intraday_projection(rows)` — **описательный** расчёт:
прошлый импульс в ATR/%, тренд по EMA fast/slow, ATR-конверт
`close ± ATR × sqrt(horizon_bars)` и диапазон последних `lookback` баров.
Это не прогноз вероятности и не ордер; просто масштаб хода для планирования.

## 3. Как пользоваться

```bash
# список стратегий и параметров
python3 -m liquidity_desk.research.m15_strategies --list

# прогон на своих M15-барах (JSON: список баров или {bars/candles}, либо CSV с time,open,high,low,close)
python3 -m liquidity_desk.research.m15_strategies --data bars_m15.json --strategy all --cost-r 0.05

# описательный импульс и ATR-конверт
python3 -m liquidity_desk.research.m15_strategies --data bars_m15.json --projection
```

Read-only API (только локальный кэш 15m, без сети):

```http
GET /api/research/m15?symbol=EURUSD
```

Если кэша нет, вернётся `status=no_cache` с подсказкой открыть
`/api/chart?symbol=EURUSD&interval=15m&range=60d`. При наличии кэша API
отдаёт `projection`, `results` по каждой стратегии (summary, последний
сигнал/сделка) и явные флаги `read_only=true`,
`production_change_allowed=false`.

## 4. Ограничения и честный статус

- Это **исследовательский стенд**, а не доказанный edge. Ни одна из M15
  стратегий не добавлена в live-сигналы, алерты, paper auto или Risk Engine.
- Нет тиков/L2 и надёжных объёмов; исполнение предполагается по next open,
  проскальзывание и внутрибарный путь неизвестны.
- M15-история бесплатных провайдеров ограничена (Yahoo/TwelveData/Finnhub
  обычно ~60 дней, Kraken ~7.5 дней); для статистики нужны месяцы данных.
- Издержки — assumption (`measured=false`); перед выводами нужен
  валидированный экспорт брокера и проверка после costs 1x/2x.
- Множественные проверки: 4 стратегии × параметры × инструменты; нельзя
  выбирать лучшую ячейку без OOS/paper-подтверждения.
- F9/F9b остаются NO-GO; прибыльность не заявляется.

## 5. Следующие шаги

1. Собрать M15-кэш по 10 инструментам и прогнать `backtest_all` на train/OOS
   split с costs 1x/2x; зарегистрировать лучшие гипотезы в Research Lab.
2. Проверить ORB на London/NY session open и sweep/BOS+FVG на XAUUSD/EURUSD
   отдельно; смотреть не только PF, но и плато параметров, стабильность по
   кварталам и число сделок.
3. Только после устойчивого OOS/paper-результата и measured costs — обсуждать
   отображение кандидатов на главной и ручные входы; без автоматического
   исполнения и без обещаний доходности.
