# Издержки сделки (F1, P0)

Статус: **источник издержек — ОЦЕНКА (assumption), НЕ ИЗМЕРЕНО**.
MT5 demo-экспорт M1/тиков и таблицы спредов/комиссий/свопов в этом окружении
недоступен (пакет MetaTrader5 отсутствует, файлов экспорта нет). Значения в
`config/costs.json` носят знак `measured: false` и заменяются на измеренные без
изменения кода.

## Модель (`liquidity_desk/core/costs.py`)

Round-trip, в долях от цены входа:

```
total_pct  = spread_pct + commission_pct + swap_pct_per_day * days + slippage_pct
cost_price = entry * total_pct
cost_r     = cost_price / |entry - stop|      # 1R = расстояние до стопа
net_r      = gross_r - cost_r
```

`slippage_pct` — опциональное поле (по умолчанию 0.0 в assumption-конфиге,
поэтому прежние цифры не меняются); в measured-файле заполняется из
broker spec/исполнения. Opt-in путь: `build_measured_costs.py` собирает
measured JSON с provenance-конвертом из MT5 M1 экспортов + broker spec,
далее `LD_MEASURED_COSTS=/path/to/measured_costs.json` включает его в
`costs.py`, F9/F9b и paper engine. Без валидного экспорта
`costs_source=assumption`, F1 остаётся BLOCKED.

Проверка дельты на measured costs: `python -m liquidity_desk.research.measured_costs_delta`
пересчитывает F9/F9b под `LD_MEASURED_COSTS` и пишет
`reports/f9_measured_costs_delta.json` (net expectancy measured − assumption по
клеткам и вердиктам). Без валидного экспорта возвращает `status=BLOCKED`,
`costs_source=assumption`, ничего не пишет (`--strict` → exit 2); immutable
`reports/f9*_validation_report.json` не перезаписываются.

`gross_r` и `net_r` возвращаются раздельно; основанием для GO считается
только net.

## Таблица оценок (ДЕМО/НЕ ИЗМЕРЕНО)

| Символ | spread_pct | commission_pct | swap_pct/день | ₽ источник |
|--------|-----------:|---------------:|--------------:|------------|
| EURUSD | 0.00007 | 0.00005 | 0.00002 | assumption |
| GBPUSD | 0.00009 | 0.00005 | 0.00002 | assumption |
| AUDUSD | 0.00010 | 0.00005 | 0.00002 | assumption |
| USDCHF | 0.00010 | 0.00005 | 0.00002 | assumption |
| USDJPY | 0.00007 | 0.00005 | 0.00002 | assumption |
| EURJPY | 0.00010 | 0.00005 | 0.00002 | assumption |
| GBPJPY | 0.00015 | 0.00005 | 0.00002 | assumption |
| XAUUSD | 0.00008 | 0.00000 | 0.00003 | assumption |
| DAX    | 0.00008 | 0.00000 | 0.00002 | assumption |
| BTCUSD | 0.00020 | 0.00000 | 0.00000 | assumption |

## Покрытие данных (проба 2026-12-17, TwelveData)

| Символ | 1h 2y | 1d 2y | Источник |
|--------|-------|-------|----------|
| EURUSD (`EURUSD=X`) | 12350 баров, 2024-12-17..2026-12-17 | 518 | TwelveData |
| GBPJPY (`GBPJPY=X`) | 12358 баров, 2024-12-17..2026-12-17 | 518 | TwelveData |
| DAX (`^GDAXI`) | 4551 бар, 2024-12-17..2026-12-17 | 507 | TwelveData |
| XAUUSD (`GC=F`) | 11496 баров, 2024-12-17..2026-12-17 | 504 | TwelveData |

- **>=2 лет H1**: доступно через TwelveData (проверено на 4 символах).
- **>=6 мес M1 / тики**: **НЕТ ДАННЫХ** — интервал `1m` не поддержан
  провайдерами, MT5 demo отсутствует. Не подделывается; блокер для
  тиковой точности издержек и VPIN.
- Ключи: `config/data_source.json` (`.gitignore`, не коммитится).
  Проверка 2026-12-18: Finnhub-ключ валиден (quote HTTP 200), но свечей на
  free-tier не даёт; TwelveData-ключ в файле — заглушка `YOUR_...` (HTTP 401),
  нужен реальный бесплатный ключ. M1/тики отсутствуют.

## Как заменить оценку измерением

1. Экспортировать из MT5 demo счёт спредов/комиссий/свопов по символам.
2. Заполнить `config/costs.json`, выставить `_meta.measured = true`,
   `_meta.source = "mt5-demo-<дата>"`.
3. Прогнать `pytest -q tests/test_costs.py` и пересчитать отчёты F4/F9.
