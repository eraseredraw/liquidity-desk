# REPORT 4 — DATA QUALITY MATRIX

**Полная версия провайдер-аудита:** [`docs/MARKET_DATA_AND_F1_REPORT.md`](../MARKET_DATA_AND_F1_REPORT.md).
Здесь — матрица инструмент × TF × провайдер и верифицированные ограничения.

## Провайдеры (фактические)

| Provider | Ключ | Статус | Source of truth |
|---|---|---|---|
| Kraken | не нужен | **работает** (проверено ранее прямыми запросами 24.11; в этом offline-аудите connectivity не перепроверялась — UNVERIFIED today) | `providers.kraken`, rate-limit 1.2s |
| Yahoo | не нужен | **IP-ban на рабочем хосте** (зафиксировано 24.11.2026); код живой | `strategy.fetch_candles_yahoo` |
| TwelveData | заглушка `YOUR_...` | не вызывается; заглушки отклоняются кодом | `providers._real_key` |
| Finnhub | заглушка | аналогично | — |

## Матрица инструмент × TF × провайдер (Kraken — единственный реально работающий)

| Инструмент | Kraken pair | Fidelity | TF | Историческая глубина | Пригодность |
|---|---|---|---|---|---|
| EURUSD | ZEURZUSD | exact | 5m–1wk | до 2mo на 1h (странично до ~6м) | **research OK** |
| GBPUSD | ZGBPZUSD | exact | 5m–1wk | аналогично | **research OK** |
| USDJPY | ZUSDZJPY | exact | 5m–1wk | аналогично | **research OK** |
| AUDUSD | AUDUSD | exact | 5m–1wk | аналогично | **research OK** |
| EURJPY | EURJPY | exact | 5m–1wk | аналогично | **research OK** |
| USDCHF | USDCHF | exact | 5m–1wk | аналогично | **research OK** |
| BTCUSD | XBTUSD | exact | 5m–1wk | аналогично | **research OK** |
| ETHUSD/XRP | XETHZUSD/XXRPZUSD | exact | 5m–1wk | аналогично | research OK |
| XAUUSD | XAUTUSD | **proxy** (tokenized gold, basis −0.34% измерен) | 5m–1wk | — | research с пометкой; **не spot** |
| GBPJPY | — | **none** | — | — | **нет источника** (synthetic cross запрещён) |
| DAX | — | **none** | — | — | **нет источника** |

Yahoo (если оживёт): все 10 через `GC=F`/`=X`/`^GDAXI`; `GC=F` = futures
**proxy** против spot; 30m только через Yahoo.

## Ограничения целостности (верифицированы в коде)

- `_validate_candles`: OHLC-схема, положительные конечные, геометрия, UTC-aware
  хронология без дублей — structural rejection → каскад.
- Provenance envelope (P0-3): `provider/source_symbol/normalized_symbol/
  asset_class/instrument_fidelity/timeframe/interval_seconds/fetched_at/
  last_bar_final` на каждом fetch.
- Finality: bar-open семантика; webui paper quality: `bar_time+3600<=now` +
  `fetched_at>=bar_time+3600`; live-бар не сеттлится.
- Kraken volume = **0** (`providers.py:303`) — для FX/tick-объёма volume_kind
  должен быть `none/tick`, не real. В матрице метаданных пока не сериализуется
  до UI (TV-1).

## Пробелы (честно)

1. Gap-detection по ожидаемому интервалу — **NOT IMPLEMENTED** (P1 очереди).
2. Abnormal jump check — NOT IMPLEMENTED.
3. Cross-source discrepancy — NOT IMPLEMENTED.
4. Bid/ask/spread — не доступны ни у одного провайдера (free).
5. Today-connectivity: **UNVERIFIED** — offline аудит не делал сетевых запросов;
   статусы Kraken/Yahoo — из зафиксированных проверок 24.11 в коде/README.
