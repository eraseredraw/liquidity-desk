"""providers.py — источники свечей.

Цепочка: TwelveData/Finnhub (только с настоящими ключами) -> Yahoo -> Kraken.
Ключи-заглушки вида YOUR_... не считаются настроенными: раньше каждая
стратегия тратила секунды на заведомо мёртвый запрос, а мёртвый Kraken — ещё
15 с таймаута на каждый вызов. Упавший провайдер теперь пропускается на
несколько минут, чтобы один сбой не повторялся на каждом символе.
"""
import json
import math
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import requests

HERE = Path(__file__).resolve().parents[2]

SYMBOL_MAP = {
    "GC=F": ("XAU/USD", "OANDA:XAU_USD"),
    "GBPUSD=X": ("GBP/USD", "OANDA:GBP_USD"),
    "EURUSD=X": ("EUR/USD", "OANDA:EUR_USD"),
    "GBPJPY=X": ("GBP/JPY", "OANDA:GBP_JPY"),
    "^GDAXI": ("GDAXI", "OANDA:GER30"),
    "BTC-USD": ("BTC/USD", "OANDA:BTC_USD"),
    "USDJPY=X": ("USD/JPY", "OANDA:USD_JPY"),
    "AUDUSD=X": ("AUD/USD", "OANDA:AUD_USD"),
    "EURJPY=X": ("EUR/JPY", "OANDA:EUR_JPY"),
    "USDCHF=X": ("USD/CHF", "OANDA:USD_CHF"),
    "ETH-USD": ("ETH/USD", None),   # форекс-endpoint Finnhub крипту не отдаёт
    "XRP-USD": ("XRP/USD", None),
}

TD_INTERVAL = {"15m": "15min", "1h": "1h", "4h": "4h", "1d": "1day", "1wk": "1week", "5m": "5min"}

# Bar duration per timeframe, seconds. Used by the provenance envelope to
# decide whether the last bar is final (bar-open semantics, Master Audit P0-3).
INTERVAL_SECONDS = {
    "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400, "1wk": 604800,
}


def asset_class(symbol: str) -> str:
    """Coarse asset class from the canonical symbol universe.

    Accepts either the universe name (``GBPJPY``) or the Yahoo-style ticker
    (``GBPJPY=X``) used by the provider chain; unknown symbols stay
    'unknown' instead of guessing.
    """
    from liquidity_desk.core.symbols import SYMBOLS
    sym = normalized_universe_symbol(symbol)
    meta = SYMBOLS.get(sym) or {}
    if meta.get("crypto"):
        return "crypto"
    if sym == "XAUUSD":
        return "metal"
    if sym == "DAX":
        return "index"
    if sym in SYMBOLS:
        return "forex"
    return "unknown"


def normalized_universe_symbol(symbol: str) -> str:
    """Map a Yahoo-style provider ticker back to the universe symbol name.

    ``GBPJPY=X`` → ``GBPJPY``; unknown tickers are returned unchanged so
    provenance never invents an identity.
    """
    from liquidity_desk.core.symbols import YAHOO_SYMBOLS
    sym = str(symbol or "").upper()
    for name, yahoo in YAHOO_SYMBOLS.items():
        if str(yahoo).upper() == sym:
            return name
    return sym


def _td_outputsize(interval: str, range_: str) -> int:
    table = {
        ("15m", "5d"): 600,
        ("15m", "60d"): 5000,
        ("1h", "1mo"): 750,
        ("1h", "2mo"): 1500,
        ("1h", "3mo"): 2200,
        ("1h", "6mo"): 4400,
        ("1h", "1y"): 5000,
        ("1h", "2y"): 5000,
        ("1h", "5d"): 400,
        ("4h", "3mo"): 700,
        ("4h", "2mo"): 500,
        ("1d", "6mo"): 300,
        ("1d", "2y"): 1000,
        ("1d", "3mo"): 200,
    }
    return table.get((interval, range_), 1500)

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

# Сбой провайдера помним по объекту функции: подмена в тестах получает свежий
# объект и не наследует чужой таймаут. TTL короткий — сеть может ожить.
PROVIDER_FAIL_TTL = 180.0
_failures: dict[str, tuple[object, float, str]] = {}
_failures_lock = __import__("threading").Lock()


class InvalidCandlesError(ValueError):
    """A provider responded, but its OHLC payload is not safe to consume."""


def _real_key(name: str) -> bool:
    """Настроен ли ключ провайдера по-настоящему (не пустой и не заглушка)."""
    if name not in ("twelvedata", "finnhub"):
        return True
    cfg = load_config()
    key = str(cfg.get(f"{name}_key") or "").strip()
    return bool(key) and not key.upper().startswith("YOUR")


def load_config() -> dict:
    """Ключи источников цен.

    Битый JSON здесь раньше молча проглатывался, и выглядело так, будто ключей
    нет вообще: одна невалидная строка в data_source.json (число с ведущими
    нулями) обнулила оба ключа и увела прогон в таймауты мёртвого Yahoo на
    пять минут. Ошибка конфигурации теперь возвращается наружу и обязана быть
    показана, а не спрятана.
    """
    cfg = {"twelvedata_key": "", "finnhub_key": "", "_config_error": None}
    path = HERE / "config" / "data_source.json"
    try:
        if path.exists():
            cfg.update(json.loads(path.read_text(encoding="utf-8")))
    except Exception as exc:
        cfg["_config_error"] = f"data_source.json не разбирается: {type(exc).__name__}: {exc}"
    import os
    cfg["twelvedata_key"] = os.environ.get("TWELVEDATA_API_KEY", cfg.get("twelvedata_key", ""))
    cfg["finnhub_key"] = os.environ.get("FINNHUB_API_KEY", cfg.get("finnhub_key", ""))
    return cfg


def _df_from_rows(rows: list) -> pd.DataFrame:
    df = pd.DataFrame(rows).dropna()
    if len(df):
        df["ts"] = pd.to_datetime(df["ts"], utc=True)
        df = df.set_index("ts")
        df = df[~df.index.duplicated(keep="last")].sort_index()
    return df


def _validate_candles(df: pd.DataFrame, provider: str) -> pd.DataFrame:
    """Reject malformed OHLC before a provider response enters analysis.

    Validation is intentionally structural: it does not alter strategy rules,
    fill missing bars, or infer source fidelity. A rejected response lets the
    provider cascade try its next source instead of treating bad data as success.
    """
    def invalid(reason: str) -> None:
        raise InvalidCandlesError(f"{provider}: invalid candles: {reason}")

    if not isinstance(df, pd.DataFrame):
        invalid("expected DataFrame")
    if len(df) < 2:
        invalid("fewer than 2 bars")
    if not isinstance(df.index, pd.DatetimeIndex):
        invalid("index is not DatetimeIndex")
    if df.index.tz is None:
        invalid("timestamps are timezone-naive")
    if df.index.hasnans:
        invalid("timestamp is NaT")
    if not df.index.is_unique:
        invalid("duplicate timestamps")
    if not df.index.is_monotonic_increasing:
        invalid("timestamps are not chronological")

    required = ("open", "high", "low", "close")
    missing = [column for column in required if column not in df.columns]
    if missing:
        invalid(f"missing OHLC columns: {', '.join(missing)}")

    values = {}
    for column in required:
        try:
            values[column] = [float(value) for value in pd.to_numeric(
                df[column], errors="coerce").tolist()]
        except (TypeError, ValueError, OverflowError):
            invalid(f"non-numeric {column}")
        if any(not math.isfinite(value) or value <= 0 for value in values[column]):
            invalid(f"non-finite or non-positive {column}")

    if "volume" in df.columns:
        try:
            volumes = [float(value) for value in pd.to_numeric(
                df["volume"], errors="coerce").tolist()]
        except (TypeError, ValueError, OverflowError):
            invalid("non-numeric volume")
        if any(not math.isfinite(value) or value < 0 for value in volumes):
            invalid("non-finite or negative volume")

    for open_, high, low, close in zip(
            values["open"], values["high"], values["low"], values["close"]):
        if low > high or low > min(open_, close) or high < max(open_, close):
            invalid("impossible OHLC geometry")
    return df


def twelvedata(symbol: str, interval: str, range_: str) -> pd.DataFrame:
    key = load_config()["twelvedata_key"]
    if not key:
        raise RuntimeError("twelvedata: no API key")
    td_sym = SYMBOL_MAP.get(symbol, (None, None))[0]
    if not td_sym:
        raise RuntimeError(f"twelvedata: no mapping for {symbol}")
    url = ("https://api.twelvedata.com/time_series"
           f"?symbol={td_sym}&interval={TD_INTERVAL[interval]}"
           f"&outputsize={_td_outputsize(interval, range_)}&timezone=UTC")
    # Ключ только в заголовке: в query он утекает в логи прокси/ошибок.
    headers = {**HEADERS, "Authorization": f"apikey {key}"}
    data = requests.get(url, headers=headers, timeout=15).json()
    if data.get("status") != "ok":
        raise RuntimeError(f"twelvedata: {data.get('message', data.get('code', 'fail'))}")
    rows = [{
        "ts": r["datetime"], "open": float(r["open"]), "high": float(r["high"]),
        "low": float(r["low"]), "close": float(r["close"]),
        "volume": float(r.get("volume") or 0),
    } for r in data["values"]]
    return _df_from_rows(rows)


def finnhub(symbol: str, interval: str, range_: str) -> pd.DataFrame:
    key = load_config()["finnhub_key"]
    if not key:
        raise RuntimeError("finnhub: no API key")
    fh_sym = SYMBOL_MAP.get(symbol, (None, None))[1]
    if not fh_sym:
        raise RuntimeError(f"finnhub: no mapping for {symbol}")
    fh_res = {"5m": 5, "15m": 15, "1h": 60, "4h": 240, "1d": "D", "1wk": "W"}[interval]
    fh_days = {"5d": 6, "1mo": 31, "2mo": 62, "3mo": 92, "6mo": 184,
               "1y": 366, "2y": 735}[range_]
    to = int(time.time())
    frm = to - fh_days * 86400
    url = (f"https://finnhub.io/api/v1/forex/candle?symbol={fh_sym}"
           f"&resolution={fh_res}&from={frm}&to={to}")
    headers = {**HEADERS, "X-Finnhub-Token": key}
    data = requests.get(url, headers=headers, timeout=15).json()
    if data.get("s") != "ok":
        raise RuntimeError(f"finnhub: {data.get('s', 'fail')}")
    rows = [{
        "ts": t, "open": o, "high": h, "low": l, "close": c,
        "volume": v if v is not None else 0,
    } for t, o, h, l, c, v in zip(data["t"], data["o"], data["h"], data["l"], data["c"], data.get("v", [0] * len(data["t"])))]
    return _df_from_rows(rows)


# ── Kraken: бесплатный fallback без ключа ───────────────────────────────────
# Причина появления: Yahoo банит по IP (TCP-handshake в таймауте), а настоящих
# ключей TwelveData/Finnhub в проекте никогда не было — в конфиге лежат
# заглушки вида YOUR_..._KEY. Kraken остаётся единственным источником, который
# не требует ни ключа, ни скрейпинга, и отдаёт реальные OHLC-свечи.
KRACKEN_MAP = {
    "GC=F": ("XAUTUSD", "proxy"),      # токенизированное золото, не спот XAU
    "GBPUSD=X": ("ZGBPZUSD", "exact"),
    "EURUSD=X": ("ZEURZUSD", "exact"),
    # ZGBPZJPY в списке пар Kraken отсутствует: сверено 24.11.2026 прямым запросом
    # AssetPairs (1436 пар, ни одной GBP+JPY) и OHLC-запросом (EQuery:Unknown asset
    # pair). Помечать его как 'exact' означало бы обещать источник, которого нет.
    "GBPJPY=X": (None, "none"),
    "^GDAXI": (None, "none"),          # индекса на Kraken нет
    "BTC-USD": ("XBTUSD", "exact"),
    # Добавлено 10.12.2026: пары сверены с Kraken AssetPairs прямым запросом.
    # Все шесть — 'exact', т.е. реальный инструмент, а не токенизированный заменитель.
    "USDJPY=X": ("ZUSDZJPY", "exact"),
    "AUDUSD=X": ("AUDUSD", "exact"),
    "EURJPY=X": ("EURJPY", "exact"),
    "USDCHF=X": ("USDCHF", "exact"),
    "ETH-USD": ("XETHZUSD", "exact"),
    "XRP-USD": ("XXRPZUSD", "exact"),
}
KRACKEN_INTERVAL = {"5m": 5, "15m": 15, "1h": 60, "4h": 240, "1d": 1440, "1wk": 10080}
KRACKEN_RANGE_DAYS = {"1mo": 31, "2mo": 62, "3mo": 93, "6mo": 186, "1y": 366, "2y": 735}
# Kraken public REST: ~1 запрос/секунду. Пауза обязательна, иначе 429 и
# молчаливая деградация того же рода, от которого мы убегаем.
KRACKEN_GAP = 1.2
_kraken_slot = {"at": 0.0}
_kraken_lock = __import__("threading").Lock()


def kraken(symbol: str, interval: str, range_: str) -> pd.DataFrame:
    """OHLC с Kraken. Возвращает DataFrame той же формы, что Yahoo, либо
    бросает RuntimeError с указанием причины (включая «инструмента нет»)."""
    pair, fidelity = KRACKEN_MAP.get(symbol, (None, "none"))
    if not pair:
        raise RuntimeError(f"kraken: инструмента {symbol} нет ни в одной паре")
    mins = KRACKEN_INTERVAL.get(interval)
    if mins is None:
        raise RuntimeError(f"kraken: интервал {interval} не поддерживается")
    days = KRACKEN_RANGE_DAYS.get(range_, 186)
    need = int(days * (1440 / mins)) + 5

    import time as _t
    end = int(_t.time())
    since = end - days * 86400
    rows, cursor, guard = [], since, 0
    while True:
        guard += 1
        if guard > 6:
            raise RuntimeError("kraken: больше 6 страниц подряд — остановлено")
        with _kraken_lock:
            gap = KRACKEN_GAP - (_t.time() - _kraken_slot["at"])
            if gap > 0:
                _t.sleep(gap)
            _kraken_slot["at"] = _t.time()
            q = {"pair": pair, "interval": mins}
            if cursor:
                q["since"] = cursor
            resp = requests.get("https://api.kraken.com/0/public/OHLC",
                                params=q, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
            resp.raise_for_status()
            payload = resp.json()
        if payload.get("error"):
            raise RuntimeError(f"kraken: {payload['error']}")
        res = payload.get("result") or {}
        # Kraken резолвит алиасы: запрос XBTUSD возвращает ключ XXBTZUSD.
        # Поэтому берём либо запрошенное имя, либо единственный неслужебный
        # ключ — но не «первый попавшийся»: порядок ключей не гарантирован,
        # а "last" является служебным полем того же словаря.
        data = res.get(pair)
        if data is None:
            cand = [k for k in res if k != "last"]
            data = res[cand[0]] if len(cand) == 1 else None
        if not data:
            raise RuntimeError(f"kraken: пустой ответ для {pair} (ключи: {list(res)})")
        rows.extend(data)
        last_ts = int(data[-1][0])
        if len(rows) >= need or last_ts >= end - mins * 60:
            break
        cursor = last_ts + 1

    df = pd.DataFrame([{"ts": int(r[0]), "open": float(r[1]), "high": float(r[2]),
                        "low": float(r[3]), "close": float(r[4])} for r in rows])
    df["ts"] = pd.to_datetime(df["ts"], unit="s", utc=True)
    df = df.set_index("ts").sort_index()
    df = df[~df.index.duplicated(keep="last")]
    df["volume"] = 0.0            # Kraken отдаёт объём строкой, но он не входит
    return df.iloc[:need].copy()  # в формулы уровня — пороги по объёму не трогаем


def kraken_fidelity(symbol: str) -> str:
    """'exact' — тот же инструмент, 'proxy' — заменитель, 'none' — источника нет."""
    return KRACKEN_MAP.get(symbol, (None, "none"))[1]


def source_attribution(symbol: str, provider: str) -> tuple[str | None, str]:
    """Return the configured source ticker and instrument fidelity."""
    if provider == "kraken":
        source_symbol, fidelity = KRACKEN_MAP.get(symbol, (None, "none"))
        return source_symbol, fidelity
    if provider == "twelvedata":
        source_symbol = SYMBOL_MAP.get(symbol, (None, None))[0]
    elif provider == "finnhub":
        source_symbol = SYMBOL_MAP.get(symbol, (None, None))[1]
    elif provider == "yahoo":
        source_symbol = symbol
    else:
        return None, "unknown"
    if not source_symbol:
        return None, "unknown"
    if (symbol == "GC=F" and provider in ("yahoo", "twelvedata")):
        return source_symbol, "proxy"
    if symbol == "^GDAXI" and provider in ("finnhub",):
        return source_symbol, "proxy"
    return source_symbol, "exact"


def provenance_envelope(df) -> dict:
    """Build the provider provenance envelope attached to a fetched dataset.

    Every fetched dataset must carry provider identity, instrument fidelity,
    fetch time, interval and an explicit `last_bar_final` flag. Bar timestamps
    are conservatively treated as bar-open, so a bar is final only when
    `bar_time + interval` has fully elapsed before `fetched_at`
    (Master Audit P0-3). Missing/unknown fields fail closed as None/False,
    never as silent assumptions.
    """
    attrs = getattr(df, "attrs", {}) or {}
    interval_s = attrs.get("interval_seconds")
    fetched_at = attrs.get("fetched_at")
    last_bar_final = False
    try:
        last_ts = float(df.index[-1].timestamp())
        if (isinstance(interval_s, (int, float)) and interval_s > 0
                and isinstance(fetched_at, (int, float)) and fetched_at > 0):
            last_bar_final = bool(last_ts + float(interval_s) <= float(fetched_at))
    except (IndexError, TypeError, ValueError, OverflowError, AttributeError):
        last_bar_final = False
    return {
        "provider": attrs.get("provider"),
        "source_symbol": attrs.get("source_symbol"),
        "normalized_symbol": attrs.get("normalized_symbol"),
        "asset_class": attrs.get("asset_class"),
        "instrument_fidelity": attrs.get("instrument_fidelity"),
        "timeframe": attrs.get("timeframe"),
        "interval_seconds": interval_s,
        "fetched_at": fetched_at,
        "last_bar_final": last_bar_final,
        "bar_open_semantics": True,
        "validation_status": "PASS" if getattr(df, "attrs", None) else None,
    }


def fetch(symbol: str, interval: str, range_: str, prefer: str = None) -> pd.DataFrame:
    """Провайдер-цепочка. symbol — Yahoo-тикер (GC=F, GBPUSD=X...).
    prefer: 'twelvedata' | 'finnhub' | 'yahoo' | 'kraken' | None (порядок по умолчанию).
    Провайдер без настоящего ключа не дёргается; упавший — пропускается на
    PROVIDER_FAIL_TTL секунд; Yahoo идёт раньше медленного бесплатного Kraken."""
    import sys
    sys.path.insert(0, str(HERE))
    from liquidity_desk.trading.strategy import fetch_candles_yahoo

    providers = {
        "twelvedata": twelvedata,
        "finnhub": finnhub,
        "yahoo": fetch_candles_yahoo,
        "kraken": kraken,
    }
    if prefer:
        order = [prefer] if prefer == "yahoo" else [prefer, "yahoo"]
    else:
        order = ["twelvedata", "finnhub", "yahoo", "kraken"]
    errs = []
    for name in order:
        fn = providers.get(name)
        if not fn:
            continue
        if not _real_key(name):
            errs.append(f"{name}: ключ не настроен (заглушка)")
            continue
        now = time.time()
        with _failures_lock:
            failed = _failures.get(name)
        if failed and failed[0] is fn and now < failed[1]:
            errs.append(f"{name}: пропущен после сбоя ({failed[2]})")
            continue
        try:
            df = fn(symbol, interval, range_)
            if df is not None:
                df = _validate_candles(df, name)
            if df is not None:
                source_symbol, fidelity = source_attribution(symbol, name)
                fetched_at = time.time()
                df.attrs["provider"] = name
                df.attrs["source_symbol"] = source_symbol
                df.attrs["instrument_fidelity"] = fidelity
                df.attrs["normalized_symbol"] = normalized_universe_symbol(symbol)
                df.attrs["timeframe"] = interval
                df.attrs["fetched_at"] = fetched_at
                df.attrs["interval_seconds"] = INTERVAL_SECONDS.get(interval)
                df.attrs["asset_class"] = asset_class(symbol)
                with _failures_lock:
                    _failures.pop(name, None)
                return df
            errs.append(f"{name}: пустой ответ")
        except InvalidCandlesError as exc:
            # Bad data for one request does not prove that this provider is
            # unreachable for every other symbol/interval.
            errs.append(str(exc))
        except Exception as exc:
            with _failures_lock:
                _failures[name] = (fn, time.time() + PROVIDER_FAIL_TTL,
                                   f"{type(exc).__name__}: {str(exc)[:120]}")
            errs.append(f"{name}: {exc}")
    raise RuntimeError(f"все источники {symbol} {interval}/{range_} недоступны: " +
                       "; ".join(errs[:4]))
