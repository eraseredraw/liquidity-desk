# MTF validation — H4 / H1 / M15 scanner models

Дата: **31.12.2026**. Честная OOS-проверка моделей, которые сканер
`trading/mtf_signals.py` отправлял в Telegram и paper-счёт `intraday`.
Модуль: [`liquidity_desk/research/mtf_validation.py`](../liquidity_desk/research/mtf_validation.py),
отчёт: [`reports/mtf_validation.json`](../reports/mtf_validation.json).

Издержки — assumption `cost_r=0.05R` (`measured=false`), вход next-open,
stop-first при неоднозначности, удержание до 32 баров. Это описательная
проверка, а не гарантия доходности.

## Данные и split

- **H4**: Yahoo H1 `2y` (10 символов), ресемпл 4h; train — входы до
  2026-01-01, OOS — 2026 год (~1 год).
- **H1**: Yahoo H1 `2y`, тот же split.
- **M15**: кэш 60d (`var/cache/candles/*_15m_60d.json`), split 70/30 по
  времени (OOS — последние ~18 дней, split 2026-12-07).
- Вселенная: 10 символов (`EURUSD, GBPUSD, USDJPY, AUDUSD, USDCHF, GBPJPY,
  EURJPY, XAUUSD, DAX, BTCUSD`).

## Результаты (конфиги бывшего live-сканера)

| Модель | Full | Train | OOS | OOS 2× | OOS 3× | Paper replay OOS | Scorecard |
|---|---|---|---|---|---|---|---|
| **H4 EMA pullback** (20/50, touch 0.15, 2R, cooldown 4) | −0.095R (2225) | −0.131R (1117) | **−0.058R** (1108, PF 0.915) | −0.108R | −0.158R | −0.016R (559, 203 вето) | **1/10** |
| **H1 EMA pullback** (50/200, touch 0.25, 2R, cooldown 8) | −0.150R (4173) | −0.186R (2078) | **−0.114R** (2095, PF 0.838) | −0.164R | −0.214R | −0.115R (558, 227 вето) | **1/10** |
| **M15 ORB** (07:00 UTC, range 1 бар, 2R) | +0.026R (531) | −0.024R (375) | **+0.146R** (156, PF 1.252, WR 41.7%) | +0.096R | +0.046R | +0.150R (122, 34 вето) | **9/10** |
| **M15 EMA pullback** (50/200, touch 0.25, 2R, cooldown 8) | −0.026R (1753) | −0.018R (1227) | **−0.044R** (526, PF 0.935) | −0.094R | −0.144R | −0.187R (322, 204 вето) | **1/10** |

- **H1 Zone Liquidity** (`zone_liquidity`, движок `strategy.analyze_symbol`)
  в этом bench не перепрогонялся: существующие отчёты F9/F9b —
  **NO-GO** (`h70 rejected`, ни одна holdout-ячейка не проходит
  `exp >= +0.3R` при `n >= 20` на assumption-издержках).
- Единственная модель с положительным OOS и paper replay — **M15 ORB**;
  проваливает только `train_avg_positive` (train −0.024R), т.е. результат
  держится на OOS-окне 60 дней. Это кандидат для paper-наблюдения, не
  доказательство edge.

## Train-only sweep (проверка, можно ли спасти H4/M15 EMA)

Сетка подбиралась только на train (cost 0.05R), затем смотрелся OOS:

- **H4 EMA** (96 валидных конфигураций): лучший train `+0.0587R`
  (fast=20, slow=200, touch=0.25, tp=3R, cooldown=8) даёт OOS **−0.035R**;
  конфигурации с положительным OOS имеют train около нуля
  (`+0.004…+0.030R`) — устойчивого edge нет. H4 не возвращаем в live.
- **M15 EMA** (24 конфигурации): лучший train `+0.041R`
  (fast=50, slow=200, touch=0.15, tp=3R) даёт OOS `+0.037R` — в пределах
  multiple-testing шума; дефолтный конфиг отрицателен на OOS. Остаётся
  research-only.
- **M15 ORB** (24 конфигурации): сессии 07:00 UTC положительны на OOS
  (`+0.067…+0.151R`), 12:00 UTC — отрицательны (`−0.145…−0.167R`); дефолт
  (07:00, range_bars=1, tp=2R, buffer=0) остаётся live-кандидатом.

## Что изменено в live-сканере

- `trading/mtf_signals.py`: `TIMEFRAMES = ("15m",)`, `DEFAULTS["15m"]["models"]
  = ("orb_m15",)`; удалены `scan_h4`, `scan_h1`, `_h1_zone_signal` — они
  отправляли в Telegram/paper сигналы моделей с отрицательным OOS/NO-GO.
- Детекторы H4/H1/M15 EMA остаются в `research/m15_strategies.py` и
  перепроверяются через `research/mtf_validation.py`; `DEFAULTS["4h"]` больше
  нет, параметры бывшего H4-сканера зафиксированы в `mtf_validation.H4_EMA_PARAMS`.
- Уже открытые paper-ордера `intraday` по старым сигналам (USDJPY/GBPUSD M15
  EMA pullback) не трогались — они закроются по SL/TP; новые сигналы по этим
  моделям больше не создаются. Исторические маркеры в `var/mtf_signals.json`
  и на `/chart` сохранены.
- UI: панель на `/` переименована в `MTF · M15 ORB`, счёт `intraday` в
  `/paper` подписан `intraday · M15 ORB (paper)`.

## Команды

```bash
python3 -m liquidity_desk.research.mtf_validation --out reports/mtf_validation.json
python3 -m liquidity_desk.research.mtf_validation --offline --symbols EURUSD,XAUUSD --no-paper
```

## Ограничения

- Издержки — assumption; measured-экспорта брокера нет.
- M15-история Yahoo ограничена ~60 днями; OOS M15 — короткое окно.
- Multiple testing не поправлен (DSR-скилл к MTF ещё не применялся).
- HOLDOUT, F9/F9b NO-GO, `measured=false`, Risk Engine не ослаблялись.
