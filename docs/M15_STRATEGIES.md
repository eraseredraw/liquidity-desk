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
GET /api/research/m15?symbol=EURUSD&vembit=1
```

Если кэша нет, вернётся `status=no_cache` с подсказкой открыть
`/api/chart?symbol=EURUSD&interval=15m&range=60d`. При наличии кэша API
отдаёт `projection`, `results` по каждой стратегии (summary, последний
сигнал/сделка) и явные флаги `read_only=true`,
`production_change_allowed=false`, `costs={cost_r:0.05, measured:false}`.
`vembit=1` добавляет отдельный research-слой Vembit-style (15 стратегий,
по умолчанию выключен; см. [VEMBIT_LAYER.md](VEMBIT_LAYER.md)); он не
подключён к live/алертам/paper auto и помечен `research_only_no_promotion`.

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

## 5. Первичный прогон на реальных M15 (31.12.2026)

| символ | баров | ORB avg/net (n) | sweep avg/net (n) | BOS+FVG avg/net (n) | EMA pullback avg/net (n) |
|---|---|---|---|---|---|
| EURUSD | 5520 | +0.37R (58) | -0.01R (242) | +0.08R (95) | +0.17R (157) |
| XAUUSD | 4477 | +0.11R (48) | -0.13R (398) | +0.18R (58) | -0.09R (143) |
| GBPUSD | 5530 | -0.01R (58) | -0.06R (385) | -0.01R (103) | +0.08R (166) |
| GBPJPY | 5532 | -0.31R (59) | -0.09R (485) | +0.20R (60) | +0.03R (210) |
| USDJPY | 5510 | +0.22R (59) | -0.01R (483) | -0.18R (42) | -0.18R (247) |
| AUDUSD | 5588 | +0.02R (58) | -0.02R (296) | -0.04R (163) | -0.10R (166) |
| USDCHF | 5510 | +0.20R (59) | -0.05R (431) | -0.30R (79) | +0.11R (226) |
| EURJPY | 5584 | -0.22R (59) | -0.14R (454) | -0.39R (59) | -0.27R (212) |
| DAX | 2041 | +0.00R (14) | -0.08R (162) | +0.11R (39) | -0.27R (32) |
| BTCUSD | 5671 | -0.12R (59) | -0.09R (414) | +0.08R (55) | +0.13R (194) |

Это **не доказательство edge**: один 60-дневный срез Yahoo 15m, издержки
0.05R — допущение, нет OOS/независимой выборки, нет multiple-testing
поправки, часть ячеек — 14–60 сделок. Видно только, что liquidity sweep в
текущем виде почти везде отрицателен после издержек, а ORB и BOS+FVG
показывают разнонаправленные результаты по инструментам. Никаких выводов для
реальных денег из этой таблицы делать нельзя; следующий шаг — train/OOS,
cost 1x/2x и paper-выборка.

## 6. Подбор параметров и трейды (train/OOS)

В модуле есть `sweep(rows, strategy, grid=None, *, train_frac=0.7, cost_r=0.0, max_hold_bars=32, min_trades=20, metric="avg_net_r")`.
Он делает честный базовый отбор:

1. Хронологически режет бары на train (по умолчанию 70%) и OOS test (30%).
2. Перебирает только встроенную сетку `SWEEP_GRIDS` (или переданный `grid`) **на train**.
3. Отбрасывает варианты с числом сделок меньше `min_trades` и выбирает лучший по
   `avg_net_r` / `total_net_r` / `profit_factor`.
4. Прогоняет выбранные параметры на OOS-части: события берутся только с
   `signal_bar >= split` и `entry_bar >= split`, но индикаторы могут использовать
   прошлые бары train (это не lookahead).
5. Возвращает все `train_trades` и `test_trades` выбранного варианта, а CLI умеет
   писать OOS-сделки в CSV.

```bash
python3 -m liquidity_desk.research.m15_strategies --data bars_m15.json \
  --strategy orb_m15 --sweep --train-frac 0.7 --cost-r 0.05 \
  --min-trades 20 --out-trades orb_oos_trades.csv
```

Это **не** независимая валидация: HOLDOUT не трогается, multiple-testing не
поправлен, издержки — assumption, OOS — короткий descriptive-срез. Сделки —
симуляция по закрытым M15-барам (next open, stop-first), не реальные ордера.

### Предварительный sweep (31.12.2026, 60d Yahoo M15, cost_r=0.05)

| символ | стратегия | выбранные параметры | train n / avgR / PF | OOS n / avgR / PF / DD_R |
|---|---|---|---|---|
| EURUSD | orb_m15 | range_bars=2, 07:00, tp_r=3 | 40 / +0.402 / 1.73 | 17 / +0.646 / 2.35 / 6.29 |
| EURUSD | liquidity_sweep_m15 | lookback=10, min_sweep=0.1, tp_r=3 | 242 / +0.107 / 1.15 | 120 / +0.275 / 1.41 / 15.27 |
| EURUSD | bos_fvg_retest_m15 | swing_k=2, break=0.1, retest=8, tp_r=3 | 61 / +0.405 / 2.02 | 28 / -0.136 / 0.77 / 12.22 |
| EURUSD | ema_pullback_m15 | fast=50, slow=200, touch=0.15, tp_r=1.5 | 97 / +0.220 / 1.44 | 56 / +0.115 / 1.21 / 9.30 |
| XAUUSD | orb_m15 | range_bars=1, buffer=0.1, 07:00, tp_r=1.5 | 34 / +0.234 / 1.47 | 14 / +0.273 / 1.60 / 4.20 |
| XAUUSD | liquidity_sweep_m15 | lookback=10, min_sweep=0.1, tp_r=3 | 360 / +0.043 / 1.06 | 170 / -0.182 / 0.77 / 40.77 |
| XAUUSD | bos_fvg_retest_m15 | swing_k=2, break=0.1, retest=12, tp_r=3 | 44 / +0.393 / 1.68 | 14 / -0.312 / 0.54 / 5.82 |
| XAUUSD | ema_pullback_m15 | fast=20, slow=200, touch=0.15, tp_r=3 | 153 / +0.252 / 1.37 | 67 / +0.109 / 1.15 / 13.00 |

Выводы только предварительные: BOS+FVG провалился на OOS у обоих символов,
sweep на XAUUSD тоже; ORB и EMA pullback выглядели положительно на этом
коротком срезе, но выборка мала (14–120 OOS-сделок), сетка перебиралась на
train и издержки не измерены. Для реальных денег это **не сигнал** — нужны
более длинная история, train/OOS на нескольких периодах, cost 1x/2x,
paper-выборка и независимое подтверждение.

## 6.1. Vembit-style слой и проверка на виртуальной системе

Отдельный опциональный слой `research/vembit_layer.py` (15 стратегий по
публичному списку Vembit, без API/аккаунта) включается чекбоксом на `/research`
и `/chart` или `--vembit` в CLI. Глубокий ресёрч (10 символов, 60d M15),
таблицы train/OOS, издержки и обязательный прогон через изолированный
`paper_engine` (`research/paper_replay.py`) описаны в
[VEMBIT_LAYER.md](VEMBIT_LAYER.md). Итог: ни одна стратегия не прошла надёжный
paper OOS-фильтр; слой остаётся research-only, без промоушена.

## 7. Следующие шаги

1. Собрать M15-кэш по 10 инструментам и прогнать `backtest_all` на train/OOS
   split с costs 1x/2x; зарегистрировать лучшие гипотезы в Research Lab.
2. Проверить ORB на London/NY session open и sweep/BOS+FVG на XAUUSD/EURUSD
   отдельно; смотреть не только PF, но и плато параметров, стабильность по
   кварталам и число сделок.
3. Только после устойчивого OOS/paper-результата и measured costs — обсуждать
   отображение кандидатов на главной и ручные входы; без автоматического
   исполнения и без обещаний доходности.
