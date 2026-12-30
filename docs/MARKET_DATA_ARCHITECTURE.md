# MARKET DATA ARCHITECTURE

**Дата:** 2026-12-24  
**Scope:** текущая provider-архитектура, фактическое качество данных, ограничения
и рекомендуемый unified layer. Budget: `$0`; никаких платных API не предполагается.

## 1. Текущая реализация

### Провайдер chain

`liquidity_desk/data/providers.py:334` `fetch()` использует:

1. **TwelveData** — только с реальным ключом; ключ в заголовке
   (`providers.py:166-186`).
2. **Finnhub** — только с реальным ключом; forex endpoint
   (`providers.py:189-211`).
3. **Yahoo** — `trading/strategy.py:190`; по факту исторически забанен
   на рабочем хосте.
4. **Kraken** — free fallback; OHLC REST, rate limit 1.2s per slot.
   Public OHLC caps at ~720 bars per request regardless of `since` (measured
   2026-12-30: 1h ≈ 30d, 4h ≈ 120d, 15m ≈ 7.5d); ranges needing more history
   are rejected with `InsufficientHistoryError` instead of silently returning
   a shorter series (`KRACKEN_MAX_BARS=720`, 5% tolerance).

Config: `config/data_source.json` ignored, `_real_key()` отклоняет заглушки
`YOUR_...` (`providers.py:70-76`). Broken JSON не глотается, а возвращается как
`_config_error` (`providers.py:79-98`).

### Source attribution / fidelity

`source_attribution()` (`providers.py:312-331`) задаёт provider source symbol and
`instrument_fidelity = exact | proxy | none`. Known:

- XAUUSD через Kraken — `XAUTUSD`, `proxy` (tokenized gold).
- GBPJPY, DAX через Kraken — `none` (не выдумывается synthetic cross).
- BTC/ETH/XRP и большинство FX — `exact`.
- Yahoo/TwelveData `GC=F` помечен `proxy` против spot.

### Validation

`_validate_candles()` (`providers.py:110-163`) rejects:

- не DataFrame, <2 bars;
- naive timestamps, NaT, duplicates, non-chronological;
- missing OHLC, non-finite/non-positive OHLC;
- negative/non-finite volume;
- impossible high/low/open/close geometry.

Bad data для одного запроса не кэширует provider as dead; ordinary network
failure gets a 180s TTL failure cache.

### Caching/aggregation

`thesis.py` имеет `read_cache` (15m TTL), `read_good` (только ok-результаты) и
atomic writes. WebUI chart cache additionally serves candles
(`webui.py:_candles_*`). Results visible with source/freshness/status in health.

## 2. Фактические ограничения

| Инструмент/класс | Фактическое состояние |
|---|---|
| Forex major FX | Kraken exact pairs available for many majors; GBPJPY not available on Kraken; Yahoo banned historically; TwelveData/Finnhub no real keys |
| Gold | only tokenized proxy via Kraken XAUT; Yahoo/TD futures `GC=F` proxy vs spot |
| Index (DAX) | no Kraken provider; Yahoo `^GDAXI`; Finnhub proxy if key exists |
| Crypto | Kraken exact for major pairs; separate market context endpoint exists, but no funding/OI/fees |
| Volume | Kraken sets volume to 0 (`providers.py:303`); Yahoo FX volume is tick/conditional; strategy must treat missing volume honestly |
| Timeframes | supported 5m/15m/1h/4h/1d/1wk; no tick/bid-ask history from free sources |
| H1 timestamp semantics | conservatively treated as bar-open; provider finality not independently proven |

No silent substitution: provider/source/fidelity must remain attached; research
fail-closed requires attribution.

## 3. gaps vs required model

### Missing per-bar metadata

Current DataFrames attach only:

```python
df.attrs["provider"]
df.attrs["source_symbol"]
df.attrs["instrument_fidelity"]
```

Required additional metadata is not present per-bar:

- normalized_symbol, asset_class, exchange/broker;
- event_timestamp vs receive_timestamp;
- historical/live classification;
- candle completion status;
- validation status;
- freshness;
- latency where measurable;
- fallback/provenance trail;
- original quote currency and normalization rules.

### Validation gaps

Not currently checked before bars enter analysis:

- missing candles between expected intervals (gap completeness);
- abnormal price jumps relative to ATR/asset class;
- stale last candle detection at provider level;
- exact weekend/session-aware gaps for FX/index;
- source discrepancy cross-check;
- provider disconnect/reconnect provenance.

Duplicate/out-of-order/geometry validation is already present.

### Crypto/Forex separation

There is no explicit adapter boundary. Crypto is distinguished mostly by
symbol specs and a separate `/api/crypto/context`; forex pricing is still
aggregated through the same candle DataFrame. Needed adapter responsibilities:

- crypto: spot vs perpetual, exchange symbol mapping, fees, funding, OI,
  contract precision, margin/liquidation;
- forex: broker-specific feed, bid/ask, spread, pip/lot/contract, swaps,
  sessions, weekend gaps, margin closeout.

## 4. Target unified architecture (incremental, no rewrite)

```
Market Adapter(s)  (KrakenAdapter, YahooAdapter, TwelveDataAdapter, FinnhubAdapter, MT5ImportAdapter)
        ↓  normalized envelope
Unified Market Data Service
        ↓  validation + canonicalization
Canonical Candle / Market State Record
        ↓
Candle Completeness & Source Discrepancy Service
        ↓
Feature/Analysis Service (strategy.py, thesis.py, research)
```

### Canonical record

Keep DataFrame for performance, but add a provenance envelope:

```json
{
  "provider": "kraken",
  "source_symbol": "XBTUSD",
  "normalized_symbol": "BTCUSD",
  "asset_class": "crypto_spot",
  "venue": "kraken",
  "instrument_fidelity": "exact",
  "timeframe": "1h",
  "interval_unit": "hour",
  "event_ts": 1700000000,
  "received_ts": 1700000031,
  "candle_final": true,
  "validation_status": "PASS",
  "freshness_s": 31,
  "fallback_chain": ["twelvedata:not_configured", "finnhub:not_configured", "yahoo:banned"],
  "bars": [{"time": ..., "open": ..., "high": ..., "low": ..., "close": ..., "volume": null}]
}
```

Volume is `null`, not 0, when provider does not provide meaningful volume.

### Validation additions

P0/P1 checks, fail-closed:

1. gap detection by expected interval and asset-class session calendar;
2. abnormal jump threshold (ATR-based) — flag/reject, not auto-fill;
3. stale candle threshold from provider cadence;
4. explicit incomplete current candle state;
5. cross-source discrepancy report when more than one source exists;
6. preserve fallback provenance per symbol/interval/range;
7. volume missing vs zero distinction.

No interpolation or synthetic cross construction for missing instruments
(GBPJPY/DAX under Kraken remains unsupported, not synthesized).

## 5. Implementation priorities

| Priority | Work | Files affected |
|---|---|---|
| P0 | Add provider provenance/finality/freshness to fetch output and persist envelope | `providers.py`, `thesis.py`, webui chart cache |
| P0 | Make final vs incomplete candles explicit; paper must only settle on final bars | `providers.py`, `paper_engine.py` |
| P1 | Add gap/jump/stale validation without auto-fill | `providers.py`, tests |
| P1 | Add FX/crypto adapter modules wrapping current functions, no behavior change | new `data/adapters.py`, `providers.py` |
| P1 | MT5 import schema into canonical envelope, marked broker-specific | `import_mt5.py` |
| P2 | Unified market service consumed by thesis/webui/research | `thesis.py`, `webui.py`, research modules |
| P2 | Cross-source discrepancy report | new service/tests |
| P3 | Document actual provider coverage table per symbol/timeframe | docs |

## 6. Acceptance criteria

- Every fetched dataset carries provider, source symbol, normalized symbol,
  asset class, venue, timeframe, event/receive timestamp, fidelity, finality,
  validation status and fallback provenance.
- A provider failure never produces a silently substituted dataset.
- Missing/incomplete/stale data cannot silently generate trading signals.
- No new paid API and no undocumented scraping.
- Existing tests remain green; new validation tests cover gaps, jumps, stale
  data, duplicates and mixed providers.
