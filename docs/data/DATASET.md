# Датасет истории для 10 символов

Сгенерировано `liquidity_desk/data/history_download.py` (2027-01-02 13:08 UTC). Все цифры в таблицах ниже — из `docs/data/coverage.json`, `docs/data/crosscheck.json`, `docs/data/spreads_fxcm.json` и `var/history/BTCUSD_funding.json`; пересобираются скриптом.

## Файлы

- `var/history/{SYMBOL}_{tf}.json` — архив баров (`tf` = `1d`, `1h`, `15m`), формат `liquidity_desk/data/bar_archive.py`: `time` — открытие бара (UTC, epoch seconds), `open/high/low/close`, опционально `volume`. Каталог в `.gitignore` (`var/*`), в git не коммитится.
- `var/history/BTCUSD_funding.json` — funding rate, mark price, spot/perp close и basis на моменты расчёта funding (каждые 8 часов).
- `docs/data/coverage.json`, `docs/data/crosscheck.json`, `docs/data/spreads_fxcm.json` — малые отчёты о покрытии, сверке источников и измеренных спредах (в git).
- Скрипт загрузки: `liquidity_desk/data/history_download.py` (только `requests` из `requirements.txt`, без ключей и платных API).

## Инструменты, источники, таймзона

| Символ | Инструмент | 1d / 1h | 15m | Таймзона и сессии |
|---|---|---|---|---|
| EURUSD, GBPUSD, AUDUSD, USDCHF, USDJPY, EURJPY, GBPJPY | спот-пара FX, котировки BID | Dukascopy `BID_candles_day_1` / `BID_candles_hour_1` | FXCM `m1` (bid OHLC) → 15m; пропущенные недели FXCM добиты Dukascopy `min_1` | UTC; D1 — календарный день UTC Mon–Fri; в 1h/15m есть вечерняя воскресная сессия (22:00/21:00 UTC) |
| XAUUSD | спот-золото (CFD Dukascopy), BID | Dukascopy XAUUSD | Dukascopy XAUUSD `min_1` → 15m | UTC; Mon–Fri |
| DAX | CFD на индекс DAX 30 (Dukascopy `DEUIDXEUR`), BID — не спот-индекс `^GDAXI` | Dukascopy DEUIDXEUR | Dukascopy DEUIDXEUR `min_1` → 15m | UTC; Mon–Fri |
| BTCUSD | Binance `BTCUSDT` спот (USDT-прокси для USD), объём в BTC | Binance Vision/API klines | Binance Vision/API klines | UTC, 24/7 |

Funding/basis BTCUSD: Binance USD-M `BTCUSDT` perpetual (`/fapi/v1/fundingRate`, `markPrice`; до 2023-08 `markPrice` пустой — basis считается по perp 1h close из Binance Vision `futures/um`). Ставка — на 8-часовой расчёт (00:00/08:00/16:00 UTC).

## Покрытие

| Символ | TF | От (UTC) | До (UTC) | Баров | Пропусков к сетке | Макс. гэп, баров | Баров в выходные | Доля баров с volume > 0 | Источник | Лицензия |
|---|---|---|---|---:|---:|---:|---:|---:|---|---|
| EURUSD | 1d | 2004-01-01 00:00 | 2026-12-31 00:00 | 5999 | 2402 | 3 | 0 | 100.00% | `dukascopy:EURUSD:BID_candles_day_1` | Dukascopy public datafeed: free, no key, no SLA; not redistributed in git |
| EURUSD | 1h | 2004-01-01 00:00 | 2026-12-31 21:00 | 143600 | 58022 | 72 | 3164 | 100.00% | `dukascopy:EURUSD:BID_candles_hour_1` | Dukascopy public datafeed: free, no key, no SLA; not redistributed in git |
| EURUSD | 15m | 2022-01-03 00:00 | 2026-12-31 21:45 | 124144 | 50952 | 288 | 2455 | 9.44% | `fxcm:EURUSD:m1_bid_resampled_15m+dukascopy:EURUSD:min_1_gapfill` | FXCM public candledata sample: free, no key; not redistributed in git |
| GBPUSD | 1d | 2004-01-01 00:00 | 2026-12-31 00:00 | 5999 | 2402 | 3 | 0 | 100.00% | `dukascopy:GBPUSD:BID_candles_day_1` | Dukascopy public datafeed: free, no key, no SLA; not redistributed in git |
| GBPUSD | 1h | 2004-01-01 00:00 | 2026-12-31 21:00 | 143586 | 58036 | 72 | 3159 | 100.00% | `dukascopy:GBPUSD:BID_candles_hour_1` | Dukascopy public datafeed: free, no key, no SLA; not redistributed in git |
| GBPUSD | 15m | 2022-01-03 00:00 | 2026-12-31 21:45 | 124110 | 50986 | 287 | 2418 | 9.47% | `fxcm:GBPUSD:m1_bid_resampled_15m+dukascopy:GBPUSD:min_1_gapfill` | FXCM public candledata sample: free, no key; not redistributed in git |
| AUDUSD | 1d | 2004-01-01 00:00 | 2026-12-31 00:00 | 5991 | 2410 | 3 | 0 | 98.48% | `dukascopy:AUDUSD:BID_candles_day_1` | Dukascopy public datafeed: free, no key, no SLA; not redistributed in git |
| AUDUSD | 1h | 2004-01-01 00:00 | 2026-12-31 21:00 | 142780 | 58842 | 76 | 3035 | 99.98% | `dukascopy:AUDUSD:BID_candles_hour_1` | Dukascopy public datafeed: free, no key, no SLA; not redistributed in git |
| AUDUSD | 15m | 2022-01-03 00:00 | 2026-12-31 21:45 | 124064 | 51032 | 288 | 2424 | 9.44% | `fxcm:AUDUSD:m1_bid_resampled_15m+dukascopy:AUDUSD:min_1_gapfill` | FXCM public candledata sample: free, no key; not redistributed in git |
| USDCHF | 1d | 2004-01-01 00:00 | 2026-12-31 00:00 | 5999 | 2402 | 3 | 0 | 100.00% | `dukascopy:USDCHF:BID_candles_day_1` | Dukascopy public datafeed: free, no key, no SLA; not redistributed in git |
| USDCHF | 1h | 2004-01-01 00:00 | 2026-12-31 21:00 | 143591 | 58031 | 72 | 3164 | 100.00% | `dukascopy:USDCHF:BID_candles_hour_1` | Dukascopy public datafeed: free, no key, no SLA; not redistributed in git |
| USDCHF | 15m | 2022-01-03 00:00 | 2026-12-31 21:45 | 123782 | 51314 | 287 | 2271 | 9.47% | `fxcm:USDCHF:m1_bid_resampled_15m+dukascopy:USDCHF:min_1_gapfill` | FXCM public candledata sample: free, no key; not redistributed in git |
| USDJPY | 1d | 2004-01-01 00:00 | 2026-12-31 00:00 | 5999 | 2402 | 3 | 0 | 100.00% | `dukascopy:USDJPY:BID_candles_day_1` | Dukascopy public datafeed: free, no key, no SLA; not redistributed in git |
| USDJPY | 1h | 2004-01-01 00:00 | 2026-12-31 21:00 | 143598 | 58024 | 72 | 3167 | 100.00% | `dukascopy:USDJPY:BID_candles_hour_1` | Dukascopy public datafeed: free, no key, no SLA; not redistributed in git |
| USDJPY | 15m | 2022-01-03 00:00 | 2026-12-31 21:45 | 124031 | 51065 | 288 | 2376 | 9.45% | `fxcm:USDJPY:m1_bid_resampled_15m+dukascopy:USDJPY:min_1_gapfill` | FXCM public candledata sample: free, no key; not redistributed in git |
| EURJPY | 1d | 2004-01-01 00:00 | 2026-12-31 00:00 | 5999 | 2402 | 3 | 0 | 100.00% | `dukascopy:EURJPY:BID_candles_day_1` | Dukascopy public datafeed: free, no key, no SLA; not redistributed in git |
| EURJPY | 1h | 2004-01-01 00:00 | 2026-12-31 21:00 | 143601 | 58021 | 72 | 3173 | 100.00% | `dukascopy:EURJPY:BID_candles_hour_1` | Dukascopy public datafeed: free, no key, no SLA; not redistributed in git |
| EURJPY | 15m | 2022-01-03 00:00 | 2026-12-31 21:45 | 124045 | 51051 | 288 | 2366 | 9.44% | `fxcm:EURJPY:m1_bid_resampled_15m+dukascopy:EURJPY:min_1_gapfill` | FXCM public candledata sample: free, no key; not redistributed in git |
| GBPJPY | 1d | 2004-01-01 00:00 | 2026-12-31 00:00 | 5999 | 2402 | 3 | 0 | 100.00% | `dukascopy:GBPJPY:BID_candles_day_1` | Dukascopy public datafeed: free, no key, no SLA; not redistributed in git |
| GBPJPY | 1h | 2004-01-01 00:00 | 2026-12-31 21:00 | 143592 | 58030 | 72 | 3159 | 100.00% | `dukascopy:GBPJPY:BID_candles_hour_1` | Dukascopy public datafeed: free, no key, no SLA; not redistributed in git |
| GBPJPY | 15m | 2022-01-03 00:00 | 2026-12-31 21:45 | 123983 | 51113 | 288 | 2366 | 9.48% | `fxcm:GBPJPY:m1_bid_resampled_15m+dukascopy:GBPJPY:min_1_gapfill` | FXCM public candledata sample: free, no key; not redistributed in git |
| XAUUSD | 1d | 2004-01-01 00:00 | 2026-12-31 00:00 | 5980 | 2421 | 3 | 0 | 100.00% | `dukascopy:XAUUSD:BID_candles_day_1` | Dukascopy public datafeed: free, no key, no SLA; not redistributed in git |
| XAUUSD | 1h | 2004-01-01 00:00 | 2026-12-31 21:00 | 139433 | 62189 | 76 | 2414 | 100.00% | `dukascopy:XAUUSD:BID_candles_hour_1` | Dukascopy public datafeed: free, no key, no SLA; not redistributed in git |
| XAUUSD | 15m | 2022-01-03 00:00 | 2026-12-31 21:45 | 118193 | 56903 | 305 | 1704 | 100.00% | `dukascopy:XAUUSD:BID_candles_min_1_resampled_15m` | Dukascopy public datafeed: free, no key, no SLA; not redistributed in git |
| DAX | 1d | 2013-09-30 00:00 | 2026-12-31 00:00 | 3417 | 1424 | 5 | 0 | 100.00% | `dukascopy:DEUIDXEUR:BID_candles_day_1` | Dukascopy public datafeed: free, no key, no SLA; not redistributed in git |
| DAX | 1h | 2013-09-30 14:00 | 2026-12-31 21:00 | 70867 | 45301 | 129 | 754 | 100.00% | `dukascopy:DEUIDXEUR:BID_candles_hour_1` | Dukascopy public datafeed: free, no key, no SLA; not redistributed in git |
| DAX | 15m | 2022-01-03 00:00 | 2026-12-31 21:00 | 114489 | 60604 | 400 | 1615 | 100.00% | `dukascopy:DEUIDXEUR:BID_candles_min_1_resampled_15m` | Dukascopy public datafeed: free, no key, no SLA; not redistributed in git |
| BTCUSD | 1d | 2017-08-17 00:00 | 2026-12-31 00:00 | 3424 | 0 | 0 | 978 | 100.00% | `binance:BTCUSDT_spot:1d` | Binance public market data: free, no key; not redistributed in git |
| BTCUSD | 1h | 2017-08-17 04:00 | 2026-12-31 23:00 | 82045 | 127 | 32 | 23462 | 100.00% | `binance:BTCUSDT_spot:1h` | Binance public market data: free, no key; not redistributed in git |
| BTCUSD | 15m | 2017-08-17 04:00 | 2026-12-31 23:45 | 328126 | 562 | 133 | 93834 | 99.98% | `binance:BTCUSDT_spot:15m` | Binance public market data: free, no key; not redistributed in git |

`Пропусков к сетке` — отсутствующие бары относительно полной сетки шага TF между первым и последним баром (включая выходные/праздники/тихие часы). `Макс. гэп` — самый длинный непрерывный пропуск в барах. `Баров в выходные` — субботние/воскресные бары (для FX/XAU/DAX это реальная воскресная вечерняя сессия в 1h/15m; в D1 воскресные бары удалены; у BTCUSD выходные — обычные торговые дни 24/7).

## Гигиена данных (по скиллу market-data-hygiene)

- **Метка бара**: `time` = время ОТКРЫТИЯ бара (left label), UTC epoch seconds. Dukascopy: смещение в секундах от начала месяца (месячные файлы) или дня (дневные M1); FXCM: `DateTime` в UTC; Binance: `open_time` (ms до 2024, µs с 2025-01 — единицы определяются по величине).
- **UTC и DST**: все метки в UTC, локальные переводы не применяются. Часовой пояс FXCM проверен сверкой с Dukascopy (сдвиг 0 ч даёт медиану 0.1 пункта; сдвиги ±1..6 ч — 2.6+ пунктов).
- **Сортировка и дубликаты**: во всех файлах `sorted_unique=true`, дубликатов 0 (дедупликация по `time`, последний бар побеждает).
- **Гэпы vs нули**: пропуски не заполняются и не forward-fill'ятся. No-trade заглушки Dukascopy (`volume == 0` и `open == high == low == close` — выходные/праздники) удалены и посчитаны в summary запуска; после чистки flat-zero заглушек Dukascopy в архивах не осталось. У BTCUSD 64 бара с `volume == 0` и flat OHLC (60 в 15m, 4 в 1h) — это реальные интервалы без сделок в истории Binance, а не заглушки; они оставлены.
- **Формирующиеся бары**: отброшены (`time + tf > now`). Последний полный месяц — 2026-12; бары по 2026-12-31, funding — по 2027-01-02 08:00 UTC.
- **D1 FX/XAU/DAX**: Dukascopy D1 — UTC-календарный день; воскресные бары (только сессия 22:00–24:00 UTC) удалены, поэтому D1 — полные дни Mon–Fri (в 1h/15m воскресная сессия остаётся).
- **Volume**: Dukascopy — tick volume провайдера в его единицах (FX ~тысячи, XAU/DAX ~единицы, Dukascopy BTC ~0.01 — несопоставим между символами). FXCM 15m — volume отсутствует (в источнике его нет); на днях, добитых Dukascopy M1, volume есть (см. долю в таблице). Binance BTCUSD — объём в BTC (base asset).
- **Спреды**: FXCM bid/ask M1 → измеренный спред по 7 FX-парам (ниже). Для XAUUSD и DAX Dukascopy отдаёт только BID, измеренного ask нет — спред остаётся допущением cost model.

## Сверка источников

| Проверка | Эталон | n | Медиана abs | p90 abs | Макс abs | Среднее со знаком | Единица |
|---|---|---:|---:|---:|---:|---:|---|
| `EURUSD_1d_dukascopy_vs_yahoo` | yahoo:EURUSD=X:1d | 5267 | 5.917152 | 80.829943 | 2005.525732 | -3.882176 | pips (1e-4) |
| `EURUSD_1h_dukascopy_vs_yahoo` | yahoo:EURUSD=X:1h (729d) | 12190 | 3.503932 | 4.700036 | 20.33468 | -3.573375 | pips (1e-4) |
| `EURUSD_15m_fxcm_resampled_1h_vs_dukascopy_1h` | fxcm EURUSD 15m archive resampled to 1h | 28113 | 0.1 | 0.3 | 13.8 | 0.048042 | pips (1e-4) |
| `BTCUSD_1d_binance_vs_kraken` | kraken:XBTUSD:1d (last 720 bars) | 719 | 0.000466 | 0.001289 | 0.002469 | 0.000344 | relative close diff |
| `DAX_1d_dukascopy_vs_yahoo` | yahoo:^GDAXI:1d (spot index) | 3296 | 26.498156 | 97.110039 | 1825.407141 | 3.387981 | index points |
| `XAUUSD_1d_dukascopy_vs_yahoo_GC=F` | yahoo:GC=F:1d (COMEX futures, different instrument) | 5779 | 2.250024 | 14.865 | 208.654902 | -2.667481 | USD/oz |

Выводы по сверке:
- **FXCM 15m → 1h vs Dukascopy 1h**: медиана 0.1 пункта (p90 0.3) — независимые источники сходятся, метки UTC совпадают.
- **EURUSD Dukascopy vs Yahoo**: Yahoo `EURUSD=X` 1h даёт систематический сдвиг ~3.5–3.6 пункта (свой композитный фид/середина), а Yahoo D1 для FX имеет известный дефект (open=close, p90 80+ пунктов, редкие выбросы до тысяч пунктов). **Yahoo FX D1 использовать нельзя**; для FX эталон — FXCM (0.1 пункта) и Dukascopy.
- **BTCUSD Binance BTCUSDT vs Kraken XBTUSD** (последние 720 дней): медиана 0.047% — USDT-премия/дисконт, приемлемо для прокси.
- **DAX DEUIDXEUR (CFD) vs Yahoo ^GDAXI (спот-индекс)**: медиана 26 пунктов (0.2%), p90 97 — разные инструменты и время закрытия (CFD торгуется до 22:00 UTC, индекс закрывается в 16:30 UTC). Это не ошибка данных, а различие инструмента.
- **XAUUSD Dukascopy (спот) vs Yahoo GC=F (фьючерс COMEX)**: медиана $2.25, p90 $14.9 — фьючерсный базис/роллы; это разные инструменты, для спота используется Dukascopy.

## Измеренные спреды FX (FXCM bid/ask)

Источник: fxcm:candledata m1 bid/ask weekly files, ask_close - bid_close. Окно загрузки: 2022-01-01..2027-01-01 (фактическое покрытие — как у 15m FX в таблице покрытия). Спред = `AskClose - BidClose` минутных баров (пункты: 1e-4 для 5-значных пар, 1e-2 для JPY-пар).

| Символ | n минут | Медиана, п. | Среднее, п. | p90, п. |
|---|---:|---:|---:|---:|
| EURUSD | 1677598 | 0.2 | 0.347 | 0.4 |
| GBPUSD | 1675024 | 0.5 | 0.7801 | 1.0 |
| AUDUSD | 1672722 | 0.2 | 0.3675 | 0.4 |
| USDCHF | 1664922 | 0.4 | 0.7466 | 0.8 |
| USDJPY | 1671882 | 0.4 | 0.6258 | 0.8 |
| EURJPY | 1677011 | 0.7 | 0.9817 | 1.2 |
| GBPJPY | 1675244 | 1.3 | 1.8048 | 2.2 |

Почасовые медианы (UTC) лежат в `docs/data/spreads_fxcm.json` (`median_by_hour_utc_pips`). Для XAUUSD и DAX измеренных спредов нет — остаются допущением cost model.

## BTCUSD funding и basis

- Строк: 8014, период: 2019-09-10 08:00 .. 2027-01-02 08:00 UTC, шаг 8 ч.
- Funding rate: среднее 0.000103 за 8ч (≈ 11.31% годовых), медиана 0.000090, доля положительных 85.8%.
- Basis: есть для 8010 из 8014 строк (нет — где отсутствует spot/perp 1h бар в источнике: 4 шт., не заполнялись). Медиана -3.74 б.п., среднее -1.65 б.п., p90 |basis| 7.47 б.п., мин -73.65, макс 38.76 б.п.
- `markPrice` в ответе Binance есть только для 43.4% строк (с 2023-08); для более ранних строк basis = perp 1h close / spot 1h close − 1.
- Point-in-time: берётся 1h бар, ЗАКРЫВШИЙСЯ к моменту расчёта funding (метка `floor((funding_time − 3600)/3600)·3600`), т.е. значение известно в момент выплаты.

## FX carry (ставки/форварды)

**Не включено.** Политические ставки доступны бесплатно (FRED CSV), но бесплатных форвардных пунктов/свопов (CIP) без ключа не найдено; carry по разнице ставок был бы допущением, а не измерением. Статус: UNVERIFIED / отсутствует в датасете.

## Ограничения

- **BTCUSD** — прокси `BTCUSDT` (USDT≈USD), история с 2017-08-17 (9.4 года): 10 лет бесплатно недоступны (Dukascopy BTCUSD начинается только с 2018).
- **DAX** — CFD `DEUIDXEUR` с 2013-09-30 (13.2 года), не индекс `^GDAXI` и не фьючерс FDAX.
- **XAUUSD** — спот-золото Dukascopy (CFD), не фьючерс `GC=F`.
- **FX 15m** — FXCM (bid, без volume) + Dukascopy M1 на пропущенных неделях FXCM (с volume); цена на стыках источников расходится на ~0.1 пункта (см. сверку).
- **Dukascopy** — бесплатный публичный feed без SLA; при параллельных HTTPS-запросах наблюдался троттлинг/сбросы. Скрипт ходит по HTTP с ограничением потока, ретраями, таймаутом на запрос и циклом (`--max-minutes`), heartbeat раз в ~30 с и кэшем сырых файлов `var/cache/history_raw` (повторный запуск докачивает только недостающее).
- **D1** — календарный день UTC, не 22:00–22:00 FX-день; воскресный вечер в D1 не входит.
- **FXCM 15m** — бары только по минутам с тиками; тихие 15-минутки отсутствуют и не заполняются.
- **Данные не коммитятся**: `var/*` в `.gitignore`; в git только скрипт, тесты, отчёты `docs/data/*.json` и этот файл.

## Как воспроизвести

```bash
# всё: 1d/1h/15m + funding/basis + сверка + coverage (кэш сырых файлов ускоряет повтор)
python -m liquidity_desk.data.history_download

# только часть символов/таймфреймов
python -m liquidity_desk.data.history_download --timeframes 15m --symbols EURUSD,XAUUSD

# только сверка и coverage по уже скачанному
python -m liquidity_desk.data.history_download --skip-download

# добить дыры FXCM 15m из Dukascopy M1 и пересобрать отчёты
python -m liquidity_desk.data.history_download --gapfill-only
```

Требования: Python 3.11+, `requests` (уже в `requirements.txt`). Сеть: Dukascopy (HTTP), FXCM candledata, Binance Vision/API, Yahoo и Kraken (только сверка). Полный прогон с нуля — ~35–45 минут; сырой кэш — `var/cache/history_raw` (~110+ МБ). Архив в worktree: `var/history/`.

