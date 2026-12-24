# MARKET DATA AND F1 REPORT

**Дата:** 2026-12-24  
**Задача:** STEP 3 — критичные проблемы рыночных данных, F1, издержки.

## 1. Провайдеры (аудит)

| Provider | Реальный статус | Инструменты | Timeframes | Ограничения |
|---|---|---|---|---|
| Kraken | **работает без ключа** | FX majors exact, BTC/ETH/XRP exact, XAUUSD = XAUT proxy, GBPJPY/DAX = none | 5m–1wk | rate limit ~1 rps (`KRACKEN_GAP=1.2`), volume=0 |
| Yahoo | исторически IP-ban на хосте; код живой | все 10 | 5m–1wk | недоступность не доказана повторно (без сети в аудите) |
| TwelveData | ключ-заглушка, не вызывается | mapped | 5m–1wk | реального ключа никогда не было |
| Finnhub | ключ-заглушка | forex mapped | 5m–1wk | аналогично |

Подтверждение исторических ограничений: README зафиксировал Yahoo-ban и
заглушки ключей 24.11.2026; код корректно отклоняет заглушки `YOUR_...`
(`providers._real_key`). Повторная сетевая проверка в этой сессии не
проводилась (offline аудит) — статусы помечены как «на момент последней
проверки», не выдуманы.

## 2. Валидация целостности (существующая + новая)

**Существовало** (`providers._validate_candles`): OHLC-схема, положительные
конечные цены, геометрия high/low, UTC-aware уникальная хронология, volume
неотрицательный; structural rejection → каскад к следующему провайдеру.

**Проверяется на уровне webui/paper** (`_paper_data_quality`): interval=1h,
fidelity=exact, provider из allow-list, совпадение source_symbol,
`fetched_at` freshness, отсечение live-бара (`bar_time+3600<=now`),
`fetched_at >= bar_time+3600`. Paper settlement **уже был** fail-closed по
финальности на уровне WebUI.

**Добавлено в этой сессии (P0-3)** — provenance envelope в `fetch()`:

```python
df.attrs = {
  provider, source_symbol, normalized_symbol, asset_class,
  instrument_fidelity, timeframe, interval_seconds, fetched_at,
}
provenance_envelope(df) → {..., "last_bar_final": bool,
                           "bar_open_semantics": True,
                           "validation_status": "PASS"}
```

`last_bar_final` вычисляется по bar-open семантике: бар финален только когда
`bar_time + interval <= fetched_at`. Unknown fields → None/False, не догадки.

**Остаются пробелами** (документировано, не скрыто): gap-detection по
ожидаемому интервалу, abnormal jump check, cross-source discrepancy —
перенесены в `NEXT_STAGE_IMPLEMENTATION_PLAN.md` (P1).

## 3. Издержки: measured vs assumed

### Факт до этой сессии

`config/costs.json`: `_meta.measured=false`, `source=assumption`.
F9/F9b reports: `costs_measured=false`, 0 GO cells. Подтверждено —
profitability недоказуема на assumption-издержках.

### Добавлено (P0-2): opt-in measured-cost путь

- **Env:** `LD_MEASURED_COSTS=/path/to/measured_costs.json`.
- **Валидация:** файл обязан пройти `data.validate_costs.validate_costs`
  (measured=true, реальный source, все поля present/numeric/finite, spread>0).
  Невалидный файл → `ValueError` (громкий отказ), **не** тихий откат к
  оценкам.
- **Честность на уровне символа:** символ из файла → `measured=True`,
  `source=<из файла>`; символ вне покрытия → значения остаются оценкой,
  `measured=False`, `source=assumption`, даже при частичном покрытии.
  `_meta.measured=True` только при полном покрытии 10-инструментного
  universe; `_meta.coverage` показывает оба списка.
- **Unset env** → прежнее documented assumption поведение (тесты подтверждают).

Разделение по классам издержек: measured / assumed помечаются явно;
slippage/funding как отдельные классы в модель пока **не** добавлены —
они требуют реальных данных, выдумывать запрещено. Это зафиксировано как
limitation, не как реализация.

## 4. Crypto/Forex разделение

- Crypto флаг и контрактные спеки есть в `core/symbols.py` (`crypto: True`).
- Провайдер-цепочка единая, но атрибуция fidelity (`exact/proxy/none`)
  сохраняется для каждого инструмента; XAUUSD через Kraken честно помечен
  proxy, GBPJPY/DAX — none.
- Отдельные crypto/forex adapters (fees, funding, swap, bid/ask) —
  **не реализованы**; требуются данные и P1-слой venue specs. Документировано
  в плане, не выдумано.

## 5. Тесты

- `tests/test_p0_market_risk.py` — 11 тестов: snapshot age/stale, gate
  provenance/override, measured-costs override/coverage/fail-closed,
  envelope finality (final/live/unknown), asset_class mapping.
- Связанные: `test_costs.py` (7), `test_trading_gates.py` (14),
  `test_provider_validation.py` (5), `test_validate_costs.py` (3) — зелёные.
- Полный suite: 608 passed / 2 skipped / 1 known CRLF fail.

## 6. Остаточные ограничения

1. Издержки по-прежнему assumption до появления реального MT5/broker экспорта;
   механика его приёма теперь готова (P0-2), данных нет.
2. Gap/jump/discrepancy проверки — следующая очередь.
3. Crypto/forex adapters и venue specs — P1.
4. Повторная проверка доступности Yahoo/TwelveData/Finnhub не выполнялась
   (offline); статусы взяты из зафиксированных проверок в коде/README.
