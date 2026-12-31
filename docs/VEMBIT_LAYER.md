# Vembit: разбор, слой стратегий и проверка на виртуальной системе

Дата проверки: **31.12.2026**. Документ фиксирует внешний ресёрч Vembit, реализацию
отдельного research-слоя и результаты проверки на нашей виртуальной paper-системе.
Это **не** финансовая рекомендация и не доказательство доходности.

## 1. Что такое Vembit (факты из публичных источников)

- Сайт: [vembit.com](https://vembit.com/), приложение для реальной торговли
  криптой, форексом и сырьём с одного USD-счёта; плечо до 1000x, cross margin,
  режим лотов MT4/MT5-стиля, копитрейдинг, боты и AI Desk.
- Оператор: **Deepspot Ai LLC**, Wyoming LLC, ID 2026-002096134, образована
  01.10.2026, адрес Sheridan, WY. Финансовой лицензии **нет** (компания сама это
  публикует: [is-vembit-regulated](https://vembit.com/answers/is-vembit-regulated)).
- Издержки: крипта в leverage-режиме — 0.02% за сторону; форекс/сырьё/крипта в
  лотах — только спред (EUR/USD 0.3 pip, XAU/USD $0.20 и т.д.). У нас своя
  модель издержек (`core/costs.py`), ставки Vembit в неё не подставлялись.
- Боты: публичная страница [ai-trading-bots](https://vembit.com/ai-trading-bots)
  заявляет **30 готовых стратегий**, из них названы 17: EMA Trend Cross,
  Channel Breakout, RSI Reversal, Bollinger Mean Reversion, MACD Momentum,
  Supertrend Flip, Grid Trader, DCA Accumulator, Golden Cross, Ichimoku Cloud
  Breakout, Heikin Ashi Trend, Keltner Channel Breakout, Session Range Breakout,
  VWAP Reversion, FVG Retest, ICT Silver Bullet, Liquidity Sweep Reversal.
  Остальные 13 публично не названы; список шаблонов `/api/bots/templates`
  отдаёт 401 без входа. Мы **не** создавали аккаунт, не вводили ключи и не
  вызывали торговый API Vembit.
- Публичный API: `/api/v1` (ключи read/trade, свечи, ордера, боты); MCP
  `https://vembit.com/mcp`. Ключи не могут выводить средства, но торговый ключ
  открывает реальные позиции. Для нашего продукта **live/брокерское подключение
  не делаем**: платформа новая и нелицензированная, а у нас нет измеренных
  издержек и независимого edge.
- Сама Vembit пишет, что не гарантирует прибыль и что большинство трейдеров с
  высоким плечом теряют деньги; партнёрская программа платит до 80% спреда/
  комиссии рефералов — это конфликт интересов, учитываем как риск-фактор.

**Вывод по Vembit:** как источник идей для research-слоя — полезен. Подключение
Vembit API/аккаунта не запрещено: оно возможно, когда владелец даст ключи и
явно включит live/paper-адаптер, при сохранении Risk Engine и гейтов. Без ключей
мы реализуем независимые правила по публичным названиям, а не копию закрытого
кода Vembit.

## 2. Что реализовано

Новый модуль [`liquidity_desk/research/vembit_layer.py`](../liquidity_desk/research/vembit_layer.py):

- 15 стратегий (все 17 публичных названий, кроме `Grid Trader` и
  `DCA Accumulator`): `v_ema_trend_cross`, `v_channel_breakout`,
  `v_rsi_reversal`, `v_bollinger_mean_reversion`, `v_macd_momentum`,
  `v_supertrend_flip`, `v_golden_cross`, `v_ichimoku_cloud_breakout`,
  `v_heikin_ashi_trend`, `v_keltner_channel_breakout`,
  `v_session_range_breakout`, `v_vwap_reversion`, `v_fvg_retest`,
  `v_ict_silver_bullet`, `v_liquidity_sweep_reversal`.
- `Grid Trader` и `DCA Accumulator` исключены осознанно: они требуют
  усреднения/нескольких позиций и управления маржой, а наш оценщик —
  single-entry next-open stop-first; см. `VEMBIT_EXCLUDED`.
- Каждая стратегия использует только закрытые M15-бары, вход на next open,
  стоп-первым при неоднозначности, `tp_r`-цель, явные издержки
  (`cost_r`, `measured=False`). Префиксные тесты подтверждают отсутствие
  lookahead.
- Отдельный слой включается **только явно**:
  - API: `GET /api/research/m15?symbol=EURUSD&vembit=1` (по умолчанию
    `vembit=0`, ядро не меняется);
  - UI: чекбокс «Vembit-style слой (research)» на `/research` и `/chart`;
  - CLI: `python3 -m liquidity_desk.research.m15_strategies --vembit ...`;
  - `registry=VEMBIT_STRATEGIES` в общем движке, без дублирующего движка.
- В API/UI слой помечен `affiliated=false`, `api_connected=false`,
  `promotion=research_only_no_promotion`; ни один сигнал не идёт в алерты,
  live или авто-paper.
- В API M15 добавлены явные издержки `0.05R assumption, measured=false`
  (раньше API считал с 0.0R — исправлено для честности).
- Для честной оценки неопределённости добавлен
  [`liquidity_desk/research/quant_audit.py`](../liquidity_desk/research/quant_audit.py):
  чистый Python без зависимостей — percentile bootstrap CI среднего net R,
  нормальная аппроксимация t-статистики, Monte Carlo bootstrap-распределение
  максимальной просадки в R и поправка Benjamini–Hochberg на multiple testing.
  Это описательный аудит, не доказательство edge.
- В `m15_strategies.py` добавлен `walk_forward(...)` и CLI `--walk-forward`:
  якорный expanding-train walk-forward по нескольким фолдам (выбор параметров
  только на прошлом, тестовые события только внутри следующего фолда).

## 3. Глубокий ресёрч: 10 символов, 60 дней M15

**Выборка:** Yahoo 15m, 60d, срез 31.12.2026; 10 символов: EURUSD (5521 бар),
GBPUSD (5531), USDJPY (5510), AUDUSD (5589), USDCHF (5510), GBPJPY (5533),
EURJPY (5584), XAUUSD (4477), BTCUSD (5672), DAX (2041). Всего 50 468 баров.

**Метод:** 4 core-стратегии + 15 Vembit-style; next open, stop-first,
`max_hold_bars=32`; издержки `cost_r=0.05` (assumption); train/OOS split 70/30
по времени; параметры выбираются **только на train** (min 20 train-сделок,
метрика `avg_net_r`), OOS-события только с `signal_bar >= split` и
`entry_bar >= split`. HOLDOUT не трогали. Это описательный срез, не
независимая валидация; multiple-testing не поправлен.

### 3.1. OOS после выбора параметров на train

| Слой | Стратегия | Символов выбрано | OOS-сделок | OOS символов >0 | OOS weighted avg net R @0.05 | OOS avg по символам | медиана PF | @0.10R | train weighted |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| vembit | `v_golden_cross` | 9/10 | 143 | 7/9 | +0.2310 | +0.2564 | 1.394 | +0.1810 | +0.2947 |
| core | `ema_pullback_m15` | 10/10 | 672 | 6/10 | +0.0407 | +0.0467 | 1.082 | -0.0093 | +0.0988 |
| vembit | `v_fvg_retest` | 10/10 | 1151 | 7/10 | +0.0355 | +0.0361 | 1.100 | -0.0145 | +0.0827 |
| vembit | `v_session_range_breakout` | 10/10 | 164 | 5/10 | -0.0006 | +0.0159 | 1.050 | -0.0506 | +0.3415 |
| vembit | `v_ict_silver_bullet` | 7/10 | 80 | 3/7 | -0.0183 | -0.1555 | 0.863 | -0.0683 | +0.2146 |
| vembit | `v_bollinger_mean_reversion` | 10/10 | 1131 | 5/10 | -0.0255 | -0.0118 | 1.007 | -0.0755 | +0.0578 |
| vembit | `v_heikin_ashi_trend` | 10/10 | 2238 | 5/10 | -0.0374 | -0.0078 | 1.028 | -0.0874 | +0.0029 |
| vembit | `v_keltner_channel_breakout` | 10/10 | 907 | 4/10 | -0.0427 | -0.0290 | 0.972 | -0.0927 | +0.1730 |
| vembit | `v_vwap_reversion` | 10/10 | 1130 | 4/10 | -0.0523 | -0.0305 | 0.956 | -0.1023 | +0.0239 |
| vembit | `v_channel_breakout` | 10/10 | 1842 | 2/10 | -0.0650 | -0.0529 | 0.936 | -0.1150 | +0.0563 |
| core | `liquidity_sweep_m15` | 10/10 | 1174 | 5/10 | -0.0705 | -0.0325 | 0.992 | -0.1205 | +0.0283 |
| core | `orb_m15` | 10/10 | 169 | 4/10 | -0.0869 | -0.0752 | 0.604 | -0.1369 | +0.2197 |
| vembit | `v_liquidity_sweep_reversal` | 10/10 | 1173 | 3/10 | -0.0887 | -0.0536 | 0.942 | -0.1387 | +0.0159 |
| vembit | `v_supertrend_flip` | 10/10 | 528 | 2/10 | -0.0925 | -0.1153 | 0.831 | -0.1425 | +0.0130 |
| vembit | `v_macd_momentum` | 10/10 | 1503 | 1/10 | -0.1043 | -0.0967 | 0.892 | -0.1543 | +0.0191 |
| vembit | `v_rsi_reversal` | 10/10 | 492 | 2/10 | -0.1201 | -0.1347 | 0.826 | -0.1701 | +0.0734 |
| core | `bos_fvg_retest_m15` | 10/10 | 184 | 2/10 | -0.1209 | -0.1794 | 0.828 | -0.1709 | +0.1394 |
| vembit | `v_ema_trend_cross` | 10/10 | 397 | 4/10 | -0.1299 | -0.1204 | 0.843 | -0.1799 | +0.0740 |
| vembit | `v_ichimoku_cloud_breakout` | 10/10 | 424 | 2/10 | -0.1834 | -0.1220 | 0.822 | -0.2334 | +0.0322 |

### 3.2. Полная выборка на параметрах по умолчанию (без подгонки)

| Слой | Стратегия | Сделок | weighted avg net R @0.05 | символов >0 |
|---|---|---:|---:|---:|
| vembit | `v_ict_silver_bullet` | 389 | +0.0652 | 6/10 |
| core | `orb_m15` | 531 | +0.0261 | 6/10 |
| vembit | `v_keltner_channel_breakout` | 2505 | +0.0252 | 3/10 |
| vembit | `v_session_range_breakout` | 537 | +0.0017 | 6/10 |
| vembit | `v_fvg_retest` | 4134 | -0.0113 | 4/10 |
| core | `ema_pullback_m15` | 1753 | -0.0256 | 5/10 |
| vembit | `v_channel_breakout` | 5820 | -0.0279 | 4/10 |
| core | `bos_fvg_retest_m15` | 753 | -0.0312 | 5/10 |
| vembit | `v_bollinger_mean_reversion` | 3052 | -0.0435 | 3/10 |
| vembit | `v_supertrend_flip` | 1480 | -0.0521 | 3/10 |
| vembit | `v_rsi_reversal` | 1350 | -0.0660 | 1/10 |
| vembit | `v_vwap_reversion` | 4263 | -0.0685 | 1/10 |
| vembit | `v_ichimoku_cloud_breakout` | 1441 | -0.0695 | 4/10 |
| core | `liquidity_sweep_m15` | 3750 | -0.0720 | 0/10 |
| vembit | `v_liquidity_sweep_reversal` | 3750 | -0.0720 | 0/10 |
| vembit | `v_heikin_ashi_trend` | 7238 | -0.0733 | 2/10 |
| vembit | `v_golden_cross` | 294 | -0.0779 | 4/10 |
| vembit | `v_ema_trend_cross` | 2257 | -0.0807 | 3/10 |
| vembit | `v_macd_momentum` | 4114 | -0.0969 | 0/10 |

**Что говорит статистика (скептически):**

- Лучший по OOS weighted avg net R — `v_golden_cross` (+0.231R, 143 сделки,
  7/9 символов >0, медиана PF 1.394). Но выборка мала, 12 комбинаций сетки,
  9 символов, multiple-testing не поправлен; на полной выборке дефолт
  отрицательный (-0.078R). Это **гипотеза для forward paper**, не edge.
- `v_fvg_retest` и core `ema_pullback_m15` имеют широкую выборку и небольшой
  плюс на 0.05R, но при 0.10R уходят в минус; после paper-издержек (ниже) тоже.
- `v_ict_silver_bullet` лучший на дефолтах (+0.065R, 6/10), но на OOS после
  подгонки -0.018R (3/7) — классическая нестабильность.
- Большинство Vembit-стратегий (EMA cross, MACD, RSI, Ichimoku, channel,
  supertrend, sweep, Heikin Ashi) на M15 после издержек отрицательны.
- `Grid Trader`/`DCA` не проверялись: другой класс риска (усреднение).

### 3.3. Bootstrap-аудит лидеров OOS (та же выборка, cost 0.05R)

Метод: `quant_audit.audit(net_r, iterations=1000, seed=42)` по OOS-сделкам
после выбора параметров на train; 95% percentile bootstrap CI среднего,
двусторонний p-value по нормальной аппроксимации t, Monte Carlo bootstrap
максимальной просадки (R). Предполагается независимость сделок; multiple
testing не корректируется.

| Стратегия | Символов | Сделок | avg net R | 95% bootstrap CI | P(mean > 0) | t | p | DD наблюд. / p95, R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `v_golden_cross` | 9 | 143 | +0.2310 | -0.0539 .. +0.5271 | 0.943 | 1.508 | 0.132 | 13.13 / 25.48 |
| `ema_pullback_m15` | 10 | 672 | +0.0407 | -0.0819 .. +0.1645 | 0.768 | 0.670 | 0.503 | 25.90 / 71.68 |
| `v_fvg_retest` | 10 | 1151 | +0.0355 | -0.0572 .. +0.1287 | 0.778 | 0.758 | 0.448 | 58.32 / 88.86 |
| `v_session_range_breakout` | 10 | 164 | -0.0006 | -0.1992 .. +0.2213 | 0.490 | -0.006 | 0.996 | 31.46 / 35.00 |
| `v_ict_silver_bullet` | 7 | 80 | -0.0183 | -0.3277 .. +0.2874 | 0.449 | -0.113 | 0.910 | 18.85 / 28.00 |

**Вывод:** у всех пяти лидеров 95% bootstrap CI **включает 0**, ни один
t-тест не даёт значимости (p > 0.12 даже у лучшего `v_golden_cross`).
Вероятность положительного среднего у `v_golden_cross` 0.943, но нижняя
граница CI отрицательная, а p95 просадки почти вдвое больше наблюдённой.
BH-поправка на это семейство из 5 p-values даёт q = 0.660..0.996 — ни одна
гипотеза не значима. Это подтверждает: статистически значимого edge в этом
срезе **нет**; `v_golden_cross` — только гипотеза для forward-наблюдения,
не кандидат на промоушен.

### 3.4. Walk-forward: 3 якорных фолда, expanding train (cost 0.05R)

Метод: `m15_strategies.walk_forward(..., folds=3, initial_train_frac=0.4,
cost_r=0.05, min_trades=20, metric="avg_net_r")`, 10 символов, тот же 60-дневный
срез. Первый фолд учится на 40% истории и тестирует следующие 20%; каждый
следующий расширяет train через все прошлые бары и тестирует следующий блок.
Параметры выбираются только на train; тестовые события должны иметь
`signal_bar` и `entry_bar` внутри фолда. Издержки — assumption; multiple
testing между 19 стратегиями не поправлен.

| Стратегия | Сделок | avg net R | 95% bootstrap CI | p | BH q (5) | фолдов >0 | символов >0 | @0.10R | @0.15R |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `v_golden_cross` | 284 | +0.1433 | -0.0603 .. +0.3564 | 0.175 | 0.729 | 3/3 | 7/10 | +0.0933 | +0.0433 |
| `v_ict_silver_bullet` | 153 | +0.1155 | -0.1166 .. +0.3789 | 0.366 | 0.729 | 2/3 | 7/10 | +0.0655 | +0.0155 |
| `v_session_range_breakout` | 333 | +0.0503 | -0.1033 .. +0.1954 | 0.510 | 0.729 | 2/3 | 6/10 | +0.0003 | -0.0497 |
| `ema_pullback_m15` | 1368 | +0.0236 | -0.0590 .. +0.1060 | 0.583 | 0.729 | 2/3 | 7/10 | -0.0264 | -0.0764 |
| `v_fvg_retest` | 2356 | +0.0037 | -0.0631 .. +0.0669 | 0.911 | 0.911 | 2/3 | 5/10 | -0.0463 | -0.0963 |

Детали по фолдам: `v_golden_cross` положителен во всех трёх фолдах
(89/100/95 сделок, +0.2247/+0.1183/+0.0932), но его 95% CI включает 0 и BH
q=0.729; `v_ict_silver_bullet` во втором фолде отрицателен (-0.0721);
`v_session_range_breakout` в третьем отрицателен (-0.1381); `ema_pullback_m15`
и `v_fvg_retest` в первом фолде отрицательны. При издержках 0.15R в плюсе
остаются только `v_golden_cross` (+0.043R) и `v_ict_silver_bullet` (+0.016R),
и обе оценки статистически незначимы.

**Вывод:** walk-forward выглядит мягче одиночного split для `v_golden_cross`
(3/3 фолда >0), но это всё ещё 60 дней, cost 0.05 assumption, 10 коррелированных
символов и 19 проверенных стратегий; все 95% CI включают 0, BH q > 0.7. Более
строгий paper replay OOS (ниже) для `v_golden_cross` отрицателен (-0.006R,
28 вето). Промоушена нет; `v_golden_cross` и `v_ict_silver_bullet` — только
watchlist для forward-наблюдения.

## 4. Обязательная проверка на виртуальной paper-системе

**Метод:** [`liquidity_desk/research/paper_replay.py`](../liquidity_desk/research/paper_replay.py)
прогоняет события через настоящий `paper_engine` (Risk Engine, sizing,
margin cap, cost model, ledger, `mark_to_bars`) в **изолированном временном
state** с инъекцией исторических часов. Пользовательский
`var/paper_state.json` не читается и не пишется; брокер/live не вызываются.
Виртуальная система сейчас принимает 5 символов: EURUSD, GBPUSD, GBPJPY,
XAUUSD, DAX. Сэмпл — до 40 событий на стратегию/символ (равномерно по
истории), `risk_pct=0.5`, M15-бары для SL/TP. Это replay, не forward-paper.

При перепроверке найден и исправлен баг replay-учёта: ручное закрытие
`close_order` считало holding days от wall-clock, а не от времени последнего
бара; добавлен опциональный `exit_epoch`, и таблицы ниже пересчитаны после
фикса (своп за time-exit больше не завышается).

### 4.1. Дефолтные параметры, 5 бумажных символов

| Слой | Стратегия | Событий в сэмпле | Открыто | Вето margin cap | Закрыто | avg closed R | avg cost R | Исходы |
|---|---|---:|---:|---:|---:|---:|---:|---|
| vembit | `v_ict_silver_bullet` | 170 | 121 | 49 | 121 | +0.2297 | 0.1470 | manual 15 / sl 59 / tp 47 |
| vembit | `v_session_range_breakout` | 200 | 199 | 1 | 199 | +0.1573 | 0.0783 | manual 88 / sl 67 / tp 44 |
| vembit | `v_ema_trend_cross` | 200 | 155 | 45 | 155 | +0.0872 | 0.1649 | manual 7 / sl 87 / tp 61 |
| core | `bos_fvg_retest_m15` | 199 | 196 | 3 | 196 | +0.0602 | 0.0987 | manual 58 / sl 89 / tp 49 |
| core | `orb_m15` | 174 | 173 | 1 | 173 | +0.0492 | 0.1297 | manual 20 / sl 95 / tp 58 |
| vembit | `v_bollinger_mean_reversion` | 200 | 151 | 49 | 151 | +0.0177 | 0.1563 | manual 7 / sl 89 / tp 55 |
| vembit | `v_supertrend_flip` | 200 | 200 | 0 | 200 | +0.0168 | 0.0685 | manual 93 / sl 75 / tp 32 |
| vembit | `v_ichimoku_cloud_breakout` | 200 | 190 | 10 | 190 | -0.0055 | 0.1187 | manual 39 / sl 100 / tp 51 |
| vembit | `v_golden_cross` | 132 | 72 | 60 | 72 | -0.0549 | 0.1886 | manual 2 / sl 44 / tp 26 |
| core | `liquidity_sweep_m15` | 200 | 151 | 49 | 151 | -0.0549 | 0.1662 | manual 8 / sl 90 / tp 53 |
| vembit | `v_liquidity_sweep_reversal` | 200 | 151 | 49 | 151 | -0.0549 | 0.1662 | manual 8 / sl 90 / tp 53 |
| vembit | `v_fvg_retest` | 200 | 142 | 58 | 142 | -0.0557 | 0.1603 | manual 9 / sl 86 / tp 47 |
| core | `ema_pullback_m15` | 192 | 156 | 36 | 156 | -0.0686 | 0.1547 | manual 10 / sl 94 / tp 52 |
| vembit | `v_rsi_reversal` | 200 | 175 | 25 | 175 | -0.0742 | 0.1638 | manual 11 / sl 106 / tp 58 |
| vembit | `v_keltner_channel_breakout` | 200 | 198 | 2 | 198 | -0.1049 | 0.0983 | manual 58 / sl 100 / tp 40 |
| vembit | `v_macd_momentum` | 200 | 149 | 51 | 149 | -0.1200 | 0.1649 | manual 8 / sl 92 / tp 49 |
| vembit | `v_vwap_reversion` | 200 | 169 | 31 | 169 | -0.1362 | 0.1629 | manual 6 / sl 109 / tp 54 |
| vembit | `v_channel_breakout` | 200 | 170 | 30 | 170 | -0.1368 | 0.1577 | manual 6 / sl 108 / tp 56 |
| vembit | `v_heikin_ashi_trend` | 200 | 174 | 26 | 174 | -0.1760 | 0.1377 | manual 23 / sl 106 / tp 45 |

**Главные находки виртуальной проверки:**

1. **Почти все вето — margin cap.** Ни одного вето по символу или геометрии;
   Risk Engine работает, но при `risk_pct=0.5%` и плече 30x требование маржи
   для части плотных M15-стопов превышает 50% equity (например, $117k > cap
   $50k). Система честно отклоняет такие заявки; в OOS-прогоне у убыточных
   стратегий появляются и weekly-DD вето (-5R).
2. **Реальные издержки paper-модели — 0.07–0.19R**, а не 0.05R: спред+комиссия
   в `core/costs.py` делятся на маленький M15-стоп. Это съедает почти весь
   gross-плюс; например, у `ema_pullback_m15` OOS gross +0.091R, а средние
   paper-издержки 0.155R.
3. **Дефолтные параметры:** 5 из 15 Vembit-стратегий показали положительный
   avg closed R на сэмпле (`v_ict_silver_bullet` +0.230R,
   `v_session_range_breakout` +0.157R, `v_ema_trend_cross` +0.087R,
   `v_bollinger_mean_reversion` +0.018R, `v_supertrend_flip` +0.017R),
   остальные 10 — в минусе; сэмпл маленький и смещён margin cap. Это не
   подтверждение edge.
4. **Параметры после sweep на полной истории** дают плюс у части стратегий
   (`v_ict_silver_bullet` +0.257R, `v_golden_cross` +0.231R,
   `v_session_range_breakout` +0.196R, `ema_pullback_m15` +0.150R), но
   полная история включает train-срез, на котором параметры выбирались;
   поэтому это не независимая проверка.
5. **Про 0.01 лот и разгон:** paper-система стартует с минимального лота
   **0.01** и показывает необходимый депозит, если 0.01 не влезает в риск;
   отдельный счёт `lot_acceleration` существует для разгона. Мы не меняли
   Risk Engine/лимиты; при маленьком депозите часть сигналов с плотным стопом
   будет отклонена по минимальному лоту или margin cap — это честный лимит,
   а не баг.

### 4.2. OOS-события с выбранными на train параметрами, paper replay

Те же 5 бумажных символов, только события после split (30% истории), до 40
событий на стратегию/символ; параметры — выбранные на train (не подгонка под
OOS). Это самая строгая из наших проверок, но всё ещё replay, а не forward.

| Стратегия | Событий в сэмпле | Открыто | Вето margin cap | Вето weekly DD | Закрыто | avg closed R | avg cost R |
|---|---:|---:|---:|---:|---:|---:|---:|
| `v_ict_silver_bullet` | 58 | 40 | 18 | 0 | 40 | +0.2226 | 0.1424 |
| `v_session_range_breakout` | 79 | 79 | 0 | 0 | 79 | +0.1222 | 0.1060 |
| `v_heikin_ashi_trend` | 200 | 190 | 10 | 0 | 190 | +0.0295 | 0.1289 |
| `v_fvg_retest` | 200 | 147 | 53 | 0 | 147 | +0.0011 | 0.1705 |
| `v_golden_cross` | 74 | 46 | 28 | 0 | 46 | -0.0060 | 0.1933 |
| `v_bollinger_mean_reversion` | 200 | 149 | 51 | 0 | 149 | -0.0170 | 0.1561 |
| `v_macd_momentum` | 200 | 143 | 46 | 11 | 143 | -0.0765 | 0.1646 |
| `v_supertrend_flip` | 178 | 178 | 0 | 0 | 178 | -0.0800 | 0.0790 |
| `bos_fvg_retest_m15` | 104 | 101 | 1 | 2 | 101 | -0.0896 | 0.1073 |
| `liquidity_sweep_m15` | 200 | 157 | 31 | 12 | 157 | -0.0998 | 0.1830 |
| `v_vwap_reversion` | 188 | 151 | 30 | 7 | 151 | -0.1038 | 0.1508 |
| `ema_pullback_m15` | 186 | 139 | 39 | 8 | 139 | -0.1267 | 0.1733 |
| `orb_m15` | 83 | 83 | 0 | 0 | 83 | -0.1333 | 0.1112 |
| `v_ichimoku_cloud_breakout` | 161 | 144 | 9 | 8 | 144 | -0.1529 | 0.1227 |
| `v_liquidity_sweep_reversal` | 200 | 153 | 33 | 14 | 153 | -0.1608 | 0.1866 |
| `v_ema_trend_cross` | 122 | 85 | 35 | 2 | 85 | -0.1626 | 0.1742 |
| `v_rsi_reversal` | 170 | 145 | 22 | 3 | 145 | -0.1640 | 0.1473 |
| `v_keltner_channel_breakout` | 200 | 192 | 3 | 5 | 192 | -0.1890 | 0.0922 |
| `v_channel_breakout` | 200 | 172 | 26 | 2 | 172 | -0.2300 | 0.1507 |

**Итог OOS paper replay:** `v_golden_cross`, лидер research-таблицы, после
paper-издержек и margin cap даёт **-0.006R** (46 закрытых, 28 вето) — его
нельзя считать кандидатом. `v_session_range_breakout` +0.122R (79 сделок,
0 вето) и `v_ict_silver_bullet` +0.223R (40 сделок, 18 вето) положительны
только на 5-символьном подмножестве и малой выборке; на полных 10 символах
research OOS у session range ≈ 0. `v_heikin_ashi_trend` +0.030R (190 сделок)
и `v_fvg_retest` +0.001R (147) — на грани нуля. Остальные 14 стратегий/счетов
отрицательны; у отрицательных появляются и weekly-DD вето (-5R) — Risk Engine
работает. **Ни одна стратегия не проходит надёжный paper OOS-фильтр.**

### 4.3. 0.01 лот и минимальный депозит (проверка требования владельца)

Виртуальная система стартует с минимального лота **0.01**; `lot_acceleration`
— отдельный счёт для разгона. Risk Engine не разрешает 0.01 лот, если он
превышает допустимый риск или margin cap; в этом случае показывается
необходимый депозит. Добавлены:

- `paper_replay.replay_events(..., equity=...)` — изолированный paper-прогон
  на любом депозите (например, $50/$100/$1000); при нехватке денег заявка
  честно получает вето «минимальный лот 0.01 превышает допустимый риск»;
- `paper_replay.min_lot_required_deposit(symbol, entry, stop)` — расчёт
  минимального депозита для 0.01 лота по risk-budget и margin cap
  (assumption, Risk Engine остаётся авторитетным).

Пример на 31.12.2026 (стоп = 1×ATR M15, risk_pct=0.5%, плечо 30x, cap 50%):

| Символ | 1×ATR M15 (median) | Риск 0.01 лота | Депозит по риску | Депозит по марже | Нужен депозит |
|---|---:|---:|---:|---:|---:|
| EURUSD | 0.00037 | $0.37 | $73.86 | $70.66 | **$73.86** |
| GBPUSD | 0.00049 | $0.49 | $98.93 | $84.64 | **$98.93** |
| GBPJPY | 0.139 | $0.85 | $170.96 | $84.64 | **$170.96** |
| XAUUSD | 6.27 | $6.27 | $1254.28 | $234.78 | **$1254.28** |
| DAX | 30.57 | $0.32 | $64.81 | $18.78 | **$64.81** |

Это ориентир при стопе 1 ATR; с более плотным M15-стопом требуемый депозит
растёт, с более широким — падает. Для старта с 0.01 лота на всех инструментах
нужен депозит, покрывающий worst-case risk/margin (для XAUUSD — порядка
$1.2k+ при 1 ATR и 0.5% риска); меньший депозит не нарушает систему, а честно
показывает вето/необходимый депозит. Логика Risk Engine и лимиты не менялись.

## 5. Решение

- **Пока NO-GO для автоматического промоушена без проверки.** Vembit-слой
  по умолчанию выключен, с явной пометкой `research_only_no_promotion`.
- **API/аккаунт Vembit не запрещены:** при наличии ключей владельца можно
  добавить адаптер и прогнать стратегии через paper/live с Risk Engine; ключи
  не коммитим, реферальные ссылки не используем.
- Слой полезен как **стенд для проверки гипотез** и сравнения с нашими core
  стратегиями; чекбокс на `/research` и `/chart` включает его только для
  просмотра.
- **Кандидатов для промоушена нет.** `v_golden_cross` не выдержал paper
  replay OOS и bootstrap-аудит (CI включает 0, p=0.132);
  `v_session_range_breakout` и `v_ict_silver_bullet` — только watchlist
  для дальнейшего forward-наблюдения на малой выборке, не сигнал к торговле.

## 6. Что проверить дальше

1. Deflated Sharpe и поправка на multiple testing для всей семьи из 19
   стратегий; bootstrap CI и BH для лидеров уже реализованы в
   `quant_audit.py` (§3.3), walk-forward из 3 фолдов — в §3.4.
2. Повторить paper replay с `risk_pct` ниже 0.5% или на счёте с достаточной
   маржой; `replay_events(..., equity=...)` и
   `min_lot_required_deposit(...)` уже добавлены для проверки 0.01-лота
   (см. §4.3), отдельно проверить `lot_acceleration`.
3. Получить измеренные издержки (`LD_MEASURED_COSTS`) и реальные venue specs;
   без них `measured=false`.
4. Не трогать HOLDOUT, F9/F9b NO-GO и `signal_from_features()`.

## 7. Источники

- Vembit: [ai-trading-bots](https://vembit.com/ai-trading-bots),
  [what-is-vembit](https://vembit.com/answers/what-is-vembit),
  [fees-and-spreads](https://vembit.com/answers/vembit-fees-and-spreads),
  [is-vembit-regulated](https://vembit.com/answers/is-vembit-regulated),
  [is-vembit-safe-to-use](https://vembit.com/answers/is-vembit-safe-to-use),
  [api-docs](https://vembit.com/api-docs), [llms.txt](https://vembit.com/llms.txt).
- Наши прошлые M15-исследования: [M15_STRATEGIES.md](M15_STRATEGIES.md).

## 8. Вторая волна ресёрча 31.12.2026: расширенные сетки, фильтры, H1 2y

Цель: проверить, есть ли среди 15 Vembit-style стратегий вариант, который
остаётся положительным после реальных assumption-издержек, на разных
таймфреймах и после поправки на multiple testing. Модуль:
[`liquidity_desk/research/vembit_wave2.py`](../liquidity_desk/research/vembit_wave2.py),
отчёт: [`reports/vembit_wave2.json`](../reports/vembit_wave2.json),
тесты: `tests/test_vembit_wave2.py`.

**Метод (обновлён после ревью 31.12).** 15 стратегий; расширенные сетки
(широкие стопы `stop_buffer_atr` 0.1/0.5/1.0 на M15 и 0.5/1.0 на H1, цели
1.5–4R / 2–4R, вариации периодов); контекстные фильтры: `all`, `trend`
(цена по сторону EMA200), `session` (07:00–20:00 UTC), `trend+session`
(только M15). Издержки — **per-symbol assumption** `core.costs.cost_r`
(спред+комиссия+своп за время удержания, `measured=false`); ошибки
конфигурации издержек пробрасываются, а не подменяются плоскими 0.05R.
Параметры выбираются **только на train** (min 30 train-сделок, метрика
`avg_net_r`); OOS и holdout — окна оценки, holdout не используется для
выбора. **Сделки, пересекающие границу train/OOS или OOS/holdout, вычищаются
с обеих сторон** (`split_trades`), поэтому train не использует цены OOS, а
OOS — цены holdout. BH-поправка Benjamini–Hochberg применяется ко всем
проверенным trial'ам. Строгий критерий промоушена: train>0, OOS n≥100 и
avg>0, OOS PF>1.1, WR>40%, ≥7/10 символов >0, BH q<0.05 и holdout>0.
Отчёт перегенерирован после исправления (31.12): H1 — **810 trial'ов**,
M15 — **2 640 trial'ов**.

### 8.1. M15 60d (10 символов, 50 968 баров)

Split 50/25/25: train до 2026-11-20 19:00 UTC, OOS до 2026-12-10 17:00 UTC,
holdout — последние ~20 дней. Проверено **2 640 trial'ов**, 282 с
положительным train. **Строгих survivors: 0, watchlist: 0.** Лучшие по train
и лучший OOS (после boundary purge):

| Стратегия | Фильтр | Train avg (n) | OOS avg (n) | OOS PF | Символов >0 | Holdout avg (n) | p OOS | q |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `v_session_range_breakout` | trend | +0.0702 (169) | **+0.1421** (77) | 1.218 | 6/10 | +0.0662 (74) | 0.480 | 0.564 |
| `v_channel_breakout` | session | +0.0535 (1839) | +0.0059 (862) | 1.009 | 4/10 | −0.0756 (834) | 0.915 | 0.945 |
| `v_session_range_breakout` | all/session | +0.0279 (289) | +0.0164 (140) | 1.025 | 5/10 | −0.2597 (130) | 0.899 | 0.934 |
| `v_ichimoku_cloud_breakout` | trend+session | +0.0542 (261) | +0.0185 (160) | 1.033 | 5/10 | +0.0117 (100) | 0.853 | 0.895 |

Лучший OOS `v_session_range_breakout` + trend положителен и на holdout, но
OOS n=77 < 100, PF 1.218 при p=0.480 и q=0.564 — недостаточно для строгого
критерия. `v_channel_breakout` session после boundary purge имеет OOS всего
+0.0059R и отрицательный holdout; `v_session_range_breakout` all проваливает
holdout (−0.2597R). Вариант `v_ichimoku_cloud_breakout` trend+session
(tp 2R, stop buffer 0.5 ATR) положителен во всех трёх окнах, но не выбран
по train (уступает tp 3R) и ниже строгих порогов (PF 1.033, 5/10, q 0.895).
До boundary purge эти цифры были заметно оптимистичнее (например
`v_channel_breakout` session OOS +0.0869R): граничные сделки, чей выход
лежал уже в OOS/holdout, давали look-ahead-преимущество; после вычистки
результат честно ухудшился.

### 8.2. H1 2y (10 символов, 119 733 бара)

Split: train до 2025-11-01, OOS 2025-11-01..2026-07-01, holdout с 2026-07-01.
M15-only session-правила (`v_session_range_breakout`, `v_ict_silver_bullet`)
на H1 не генерируют событий и исключены. Проверено **810 trial'ов**, 90 с
положительным train:

| Стратегия | Фильтр | Train avg (n) | OOS avg (n) | OOS PF | Символов >0 | Holdout avg (n) | p OOS | q |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `v_golden_cross` | session | +0.0729 (386) | +0.0343 (316) | 1.051 | 6/10 | −0.1587 (221) | 0.721 | 0.873 |
| `v_keltner_channel_breakout` | session | +0.0649 (1645) | +0.0388 (1203) | 1.075 | 5/10 | −0.0346 (795) | 0.314 | 0.510 |
| `v_ichimoku_cloud_breakout` | all | +0.0590 (1453) | **+0.0481** (1192) | 1.091 | 5/10 | −0.0301 (752) | 0.236 | 0.416 |
| `v_ichimoku_cloud_breakout` | trend | +0.0306 (833) | +0.0147 (698) | 1.027 | 4/10 | **+0.0417** (483) | 0.783 | 0.904 |

**Строгих survivors: 0.** Ни один H1-вариант не проходит BH-порог; лучший q
≈ 0.416. Единственный watchlist-кандидат, положительный в train/OOS/holdout —
`v_ichimoku_cloud_breakout` + trend (tp 4R, stop buffer 1.0 ATR, фильтр
EMA200), но edge слабый и статистически незначимый (OOS +0.0147R, PF 1.027,
4/10 символов, p=0.783, q=0.904). Лучший по OOS `v_ichimoku` all (+0.0481R)
отрицателен на holdout (−0.0301R).

### 8.3. Проверка на виртуальной paper-системе (replay)

Replay через `research/paper_replay.py` на 5 paper-символах (EURUSD, GBPUSD,
GBPJPY, XAUUSD, DAX; до 40 событий/символ, risk 0.5%, equity $100k) для
watchlist H1 `v_ichimoku_cloud_breakout` + trend (OOS):

- EURUSD +0.2367R (n=40), GBPUSD +0.0681R (40), XAUUSD −0.1049R (40);
  GBPJPY и DAX — 0 открытых, все события отклонены margin cap.
- M15 `v_channel_breakout` session (больше не watchlist после boundary
  purge): EURUSD +0.4456R (40), GBPUSD +0.1754R (39), XAUUSD −0.0105R (40);
  GBPJPY и DAX — veto margin cap.

Это малая выборка (40 событий/символ) и часть символов не открывается из-за
margin cap, поэтому replay — только дополнительная проверка, не доказательство.

### 8.4. Вердикт и что внедрено

- **Промоушена нет: 0 strict survivors** на обоих таймфреймах после BH.
  Ни одна Vembit-стратегия не добавлена в live-сканер, Telegram-алерты,
  paper-авто или активные входы; слой остаётся opt-in research-only
  (`vembit=1` / чекбокс / `--vembit`).
- **Watchlist (research-only, не сигнал):** только `v_ichimoku_cloud_breakout`
  H1 + trend (tenkan 9, kijun 26, senkou 52, tp 4R, stop buffer 1.0 ATR,
  EMA200 filter). Edge слабый и статистически незначимый; использовать только
  для forward-наблюдения/paper-экспериментов, не для реальных входов.
  M15 watchlist пуст после boundary purge.
- **Что реализовано:** `research/vembit_wave2.py` (воспроизводимый offline
  поиск + boundary purge + BH + отчёт), `reports/vembit_wave2.json`,
  `tests/test_vembit_wave2.py`, метаданные `metadata()["wave2"]`.
  В активные пути ничего не подключено.
- **Почему не «имплементировали лучшую»:** лучшие по OOS варианты
  отрицательны на holdout или имеют q≈0.42–0.90; это ровно тот случай, когда
  честный ответ — «рабочего edge не найдено», а не подгонка под holdout.
- **Что дальше:** накопить больше M15/H1 истории (Yahoo M15 ограничен 60
  днями; локальный архив `var/history` уже пополняется), проверить watchlist
  на forward paper (20+ закрытых сделок), и только после этого обсуждать
  промоушен.
