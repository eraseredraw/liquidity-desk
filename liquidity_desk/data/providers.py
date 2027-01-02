"""providers.py — источники свечей.

Цепочка: TwelveData/Finnhub (только с настоящими ключами) -> Yahoo (query1/query2
с backoff/джиттером и уважением 429/Retry-After) -> Kraken (бесплатно, без ключа;
точные FX/крипто-пары и XAUT как proxy золота; при нехватке истории для 15m/1h —
честно помеченный усечённый диапазон) -> Binance klines (бесплатный фолбэк для
крипты, пагинация до полной запрошенной истории). Если все источники недоступны
по сети/лимитам/покрытию, возвращается последний кэш из var/cache/candles с
пометкой stale (не 500); если кэша нет — RuntimeError.

Ключи-заглушки вида YOUR_... не считаются настроенными: раньше каждая
стратегия тратила секунды на заведомо мёртвый запрос, а мёртвый Kraken — ещё
15 с таймаута на каждый вызов. Упавший провайдер теперь пропускается на
несколько минут, чтобы один сбой не повторялся на каждом символе.
"""
import json
import math
import os
import random
import statistics
import threading
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from liquidity_desk.core.progress import http_timeout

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


class InsufficientHistoryError(ValueError):
    """A provider responded, but cannot cover the requested history range."""


class NoSourceError(RuntimeError):
    """No configured source can serve this symbol/interval (keyless or keyed)."""


class ProviderUnavailableError(RuntimeError):
    """A provider is unreachable or answered with a transport/API error."""


class RateLimitError(ProviderUnavailableError):
    """Provider asked us to slow down (HTTP 429); may carry Retry-After seconds."""

    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


AVAILABILITY_ERRORS = (
    RateLimitError, ProviderUnavailableError, NoSourceError, InsufficientHistoryError,
)

# Retry/backoff defaults shared by keyless HTTP sources. Full jitter is bounded
# to [delay/2, delay] so a retry never fires immediately and never doubles the
# worst-case wait unpredictably.
HTTP_ATTEMPTS = 3
HTTP_BACKOFF_BASE = 0.4
HTTP_BACKOFF_MAX = 4.0
HTTP_RETRY_AFTER_CAP = 10.0
HTTP_TIMEOUT = 15


def _backoff_delay(attempt: int, base: float = HTTP_BACKOFF_BASE,
                   cap: float = HTTP_BACKOFF_MAX) -> float:
    delay = min(cap, base * (2 ** max(0, int(attempt))))
    return random.uniform(delay / 2.0, delay)


def _retry_after_seconds(resp) -> float | None:
    headers = getattr(resp, "headers", None)
    if not headers:
        return None
    try:
        raw = headers.get("Retry-After") or headers.get("retry-after")
    except Exception:
        return None
    if raw is None:
        return None
    text = str(raw).strip()
    try:
        return max(0.0, float(text))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, dt.timestamp() - time.time())
    except Exception:
        return None


def _http_get_json(url: str, *, params: dict | None = None,
                   headers: dict | None = None, timeout: float = HTTP_TIMEOUT,
                   label: str = "http", attempts: int = HTTP_ATTEMPTS,
                   backoff_base: float = HTTP_BACKOFF_BASE,
                   backoff_max: float = HTTP_BACKOFF_MAX) -> dict:
    """GET JSON with exponential backoff + jitter and Retry-After respect.

    Only the keyless providers (Kraken/Binance) use this helper; mocks in tests
    return objects without ``status_code``/``headers`` and are treated as 200.
    """
    last_exc: Exception | None = None
    for attempt in range(max(1, attempts)):
        try:
            resp = requests.get(url, params=params, timeout=http_timeout(timeout),
                                headers=headers)
        except Exception as exc:
            last_exc = ProviderUnavailableError(
                f"{label}: {type(exc).__name__}: {str(exc)[:120]}")
            if attempt + 1 < attempts:
                time.sleep(_backoff_delay(attempt, backoff_base, backoff_max))
            continue
        status = getattr(resp, "status_code", 200)
        if status == 429:
            retry_after = _retry_after_seconds(resp)
            last_exc = RateLimitError(
                f"{label}: HTTP 429 rate limited"
                + (f" (Retry-After={retry_after:g}s)" if retry_after is not None else ""),
                retry_after=retry_after)
            if attempt + 1 < attempts:
                if retry_after is not None:
                    if retry_after > HTTP_RETRY_AFTER_CAP:
                        raise last_exc  # never retry before the requested cooldown
                    time.sleep(retry_after)
                else:
                    time.sleep(_backoff_delay(attempt, backoff_base, backoff_max))
            continue
        if status >= 400:
            last_exc = ProviderUnavailableError(f"{label}: HTTP {status}")
            if attempt + 1 < attempts:
                time.sleep(_backoff_delay(attempt, backoff_base, backoff_max))
            continue
        try:
            payload = resp.json()
        except Exception as exc:
            last_exc = ProviderUnavailableError(
                f"{label}: invalid JSON: {type(exc).__name__}: {str(exc)[:120]}")
            if attempt + 1 < attempts:
                time.sleep(_backoff_delay(attempt, backoff_base, backoff_max))
            continue
        return payload
    raise last_exc or ProviderUnavailableError(f"{label}: unavailable")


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


def sanitize_ohlc(df: pd.DataFrame, *, interval: str | None = None,
                  now: float | None = None) -> pd.DataFrame:
    """Drop unusable bars before analysis; never repairs or invents bars.

    A provider may return isolated garbage rows (e.g. Yahoo GC=F 0/0/0/3588.9),
    duplicate timestamps, future bars or the still-forming daily bar. Dropping
    those rows keeps the rest of an otherwise valid series usable; if nothing
    valid remains, ``_validate_candles`` rejects the provider and the chain
    falls back to the next source.
    """
    if not isinstance(df, pd.DataFrame) or df.empty:
        return df
    if not all(col in df.columns for col in ("open", "high", "low", "close")):
        return df
    if not isinstance(df.index, pd.DatetimeIndex):
        return df
    out = df
    if not out.index.is_unique:
        out = out[~out.index.duplicated(keep="last")]
    open_ = pd.to_numeric(out["open"], errors="coerce")
    high = pd.to_numeric(out["high"], errors="coerce")
    low = pd.to_numeric(out["low"], errors="coerce")
    close = pd.to_numeric(out["close"], errors="coerce")
    finite = pd.Series(True, index=out.index)
    for col in (open_, high, low, close):
        finite &= col.map(lambda v: isinstance(v, (int, float)) and math.isfinite(v))
    valid = (
        finite
        & (open_ > 0) & (high > 0) & (low > 0) & (close > 0)
        & (high >= low)
        & (high >= open_) & (high >= close)
        & (low <= open_) & (low <= close)
    )
    if not bool(valid.all()):
        out = out[valid]
    if out.empty:
        return out
    now_ts = time.time() if now is None else float(now)
    if out.index.tz is not None:
        idx_utc = out.index.tz_convert("UTC")
        keep = (idx_utc.asi8 / 1e9) <= now_ts
        if interval == "1d":
            now_date = datetime.fromtimestamp(now_ts, timezone.utc).date()
            keep &= idx_utc.date < now_date
        if not bool(keep.all()):
            out = out[keep]
    return out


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
        raise NoSourceError("twelvedata: no API key")
    td_sym = SYMBOL_MAP.get(symbol, (None, None))[0]
    if not td_sym:
        raise NoSourceError(f"twelvedata: no mapping for {symbol}")
    url = ("https://api.twelvedata.com/time_series"
           f"?symbol={td_sym}&interval={TD_INTERVAL[interval]}"
           f"&outputsize={_td_outputsize(interval, range_)}&timezone=UTC")
    # Ключ только в заголовке: в query он утекает в логи прокси/ошибок.
    headers = {**HEADERS, "Authorization": f"apikey {key}"}
    try:
        resp = requests.get(url, headers=headers, timeout=http_timeout(15.0))
    except Exception as exc:
        raise ProviderUnavailableError(
            f"twelvedata: {type(exc).__name__}: {str(exc)[:120]}") from exc
    status = getattr(resp, "status_code", 200)
    if status == 429:
        raise RateLimitError("twelvedata: HTTP 429 rate limited",
                             retry_after=_retry_after_seconds(resp))
    if status >= 400:
        raise ProviderUnavailableError(f"twelvedata: HTTP {status}")
    try:
        data = resp.json()
    except Exception as exc:
        raise ProviderUnavailableError(f"twelvedata: invalid JSON: {exc}") from exc
    if data.get("status") != "ok":
        message = data.get("message", data.get("code", "fail"))
        if "limit" in str(message).lower() or "429" in str(message):
            raise RateLimitError(f"twelvedata: {message}")
        raise ProviderUnavailableError(f"twelvedata: {message}")
    rows = [{
        "ts": r["datetime"], "open": float(r["open"]), "high": float(r["high"]),
        "low": float(r["low"]), "close": float(r["close"]),
        "volume": float(r.get("volume") or 0),
    } for r in data["values"]]
    return _df_from_rows(rows)


def finnhub(symbol: str, interval: str, range_: str) -> pd.DataFrame:
    key = load_config()["finnhub_key"]
    if not key:
        raise NoSourceError("finnhub: no API key")
    fh_sym = SYMBOL_MAP.get(symbol, (None, None))[1]
    if not fh_sym:
        raise NoSourceError(f"finnhub: no mapping for {symbol}")
    fh_res = {"5m": 5, "15m": 15, "1h": 60, "4h": 240, "1d": "D", "1wk": "W"}[interval]
    fh_days = {"5d": 6, "1mo": 31, "2mo": 62, "3mo": 92, "6mo": 184,
               "1y": 366, "2y": 735}[range_]
    to = int(time.time())
    frm = to - fh_days * 86400
    url = (f"https://finnhub.io/api/v1/forex/candle?symbol={fh_sym}"
           f"&resolution={fh_res}&from={frm}&to={to}")
    headers = {**HEADERS, "X-Finnhub-Token": key}
    try:
        resp = requests.get(url, headers=headers, timeout=http_timeout(15.0))
    except Exception as exc:
        raise ProviderUnavailableError(
            f"finnhub: {type(exc).__name__}: {str(exc)[:120]}") from exc
    status = getattr(resp, "status_code", 200)
    if status == 429:
        raise RateLimitError("finnhub: HTTP 429 rate limited",
                             retry_after=_retry_after_seconds(resp))
    if status >= 400:
        raise ProviderUnavailableError(f"finnhub: HTTP {status}")
    try:
        data = resp.json()
    except Exception as exc:
        raise ProviderUnavailableError(f"finnhub: invalid JSON: {exc}") from exc
    if data.get("s") != "ok":
        raise ProviderUnavailableError(f"finnhub: {data.get('s', 'fail')}")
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
KRACKEN_RANGE_DAYS = {"5d": 5, "60d": 60, "1mo": 31, "2mo": 62,
                      "3mo": 93, "6mo": 186, "1y": 366, "2y": 735}
# Kraken's public OHLC endpoint ignores `since` beyond the last ~720 bars
# (measured 2026-12-30: 1h returns 721 bars ≈ 30d, 4h ≈ 120d, 15m ≈ 7.5d).
# Ranges needing substantially more history are rejected instead of silently
# returning a shorter series. Small tolerance absorbs month-length variation
# and the one forming bar (e.g. 1mo of H1 or 2y of D1).
KRACKEN_MAX_BARS = 720
KRACKEN_COVERAGE_TOLERANCE = 0.05
# Kraken public REST: ~1 запрос/секунду. Пауза обязательна, иначе 429 и
# молчаливая деградация того же рода, от которого мы убегаем.
KRACKEN_GAP = 1.2
_kraken_slot = {"at": 0.0}
_kraken_lock = threading.Lock()


def _kraken_short_range(interval: str, range_: str) -> str | None:
    """Largest known range strictly shorter than requested that fits the cap.

    Kraken's public OHLC endpoint only returns the last ~720 bars, so a 60d/15m
    request cannot be served in full. Instead of silently truncating, the
    provider chain asks for an explicit shorter range and marks the result
    ``history_truncated`` (see ``fetch``). Returns None when nothing fits.
    """
    mins = KRACKEN_INTERVAL.get(interval)
    if mins is None:
        return None
    days = KRACKEN_RANGE_DAYS.get(range_, 186)
    best: tuple[str, int] | None = None
    for key, cand_days in KRACKEN_RANGE_DAYS.items():
        if cand_days >= days:
            continue
        expected = cand_days * (1440 / mins)
        if expected * (1 - KRACKEN_COVERAGE_TOLERANCE) > KRACKEN_MAX_BARS:
            continue
        if best is None or cand_days > best[1]:
            best = (key, cand_days)
    return best[0] if best else None


def kraken(symbol: str, interval: str, range_: str, *,
           allow_short: bool = False) -> pd.DataFrame:
    """OHLC с Kraken. Возвращает DataFrame той же формы, что Yahoo, либо
    бросает RuntimeError с указанием причины (включая «инструмента нет»).

    ``allow_short=True`` разрешает явно укороченный диапазон, когда запрошенный
    не помещается в бесплатный лимит 720 баров (решение и пометка — в fetch).
    """
    pair, fidelity = KRACKEN_MAP.get(symbol, (None, "none"))
    if not pair:
        raise NoSourceError(f"kraken: инструмента {symbol} нет ни в одной паре")
    mins = KRACKEN_INTERVAL.get(interval)
    if mins is None:
        raise NoSourceError(f"kraken: интервал {interval} не поддерживается")
    requested_days = KRACKEN_RANGE_DAYS.get(range_, 186)
    used_range = range_
    days = requested_days
    expected_bars = days * (1440 / mins)
    need = int(expected_bars) + 5
    min_bars = expected_bars * (1 - KRACKEN_COVERAGE_TOLERANCE)
    if min_bars > KRACKEN_MAX_BARS:
        if not allow_short:
            raise InsufficientHistoryError(
                f"kraken: {symbol} {interval}/{range_} needs ~{math.ceil(expected_bars)}"
                f" bars, free OHLC cap is {KRACKEN_MAX_BARS}")
        short = _kraken_short_range(interval, range_)
        if short is None:
            raise InsufficientHistoryError(
                f"kraken: {symbol} {interval}/{range_} needs ~{math.ceil(expected_bars)}"
                f" bars, free OHLC cap is {KRACKEN_MAX_BARS}")
        used_range = short
        days = KRACKEN_RANGE_DAYS[short]
        expected_bars = days * (1440 / mins)
        need = int(expected_bars) + 5
        min_bars = expected_bars * (1 - KRACKEN_COVERAGE_TOLERANCE)

    end = int(time.time())
    since = end - days * 86400
    rows, cursor, guard = [], since, 0
    while True:
        guard += 1
        if guard > 6:
            raise ProviderUnavailableError("kraken: больше 6 страниц подряд — остановлено")
        with _kraken_lock:
            gap = KRACKEN_GAP - (time.time() - _kraken_slot["at"])
            if gap > 0:
                time.sleep(gap)
            _kraken_slot["at"] = time.time()
            q = {"pair": pair, "interval": mins}
            if cursor:
                q["since"] = cursor
            payload = _http_get_json(
                "https://api.kraken.com/0/public/OHLC", params=q, timeout=15,
                headers={"User-Agent": "Mozilla/5.0"}, label="kraken")
        if payload.get("error"):
            errors = payload["error"]
            text = "; ".join(str(e) for e in errors) if isinstance(errors, list) else str(errors)
            if "unknown asset pair" in text.lower() or "unknown asset" in text.lower():
                raise NoSourceError(f"kraken: {text}")
            raise ProviderUnavailableError(f"kraken: {text}")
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
            raise ProviderUnavailableError(
                f"kraken: пустой ответ для {pair} (ключи: {list(res)})")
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
    if len(df) < min_bars:
        raise InsufficientHistoryError(
            f"kraken: {interval}/{used_range} coverage too short: got {len(df)} bars,"
            f" need at least {math.ceil(min_bars)}")
    df["volume"] = 0.0            # Kraken отдаёт объём строкой, но он не входит
    return df.tail(need).copy()   # в формулы уровня — пороги по объёму не трогаем


# ── Binance: бесплатный фолбэк для крипты (klines, пагинация) ───────────────
# Все пары на Binance котируются в USDT, а не в USD: для BTC/ETH/XRP это
# прокси-инструмент (помечается fidelity='proxy'), поэтому Kraken (XBTUSD и
# др. — exact) всегда идёт раньше. Binance умеет отдавать полную историю
# (1000 баров на страницу), включая 15m/60d и 5m/1mo, где Kraken упирается в
# лимит 720 баров. Спот-золота и FX-пар (EUR/USD и т.п.) на Binance нет:
# EURUSDT/GBPUSDT — стейблкоин-пары вне нашего универсума, а GBPUSDT/AUDUSDT
# в статусе BREAK; поэтому FX/XAU остаются за Kraken (см. отчёт).
BINANCE_MAP = {
    "BTC-USD": ("BTCUSDT", "proxy"),
    "ETH-USD": ("ETHUSDT", "proxy"),
    "XRP-USD": ("XRPUSDT", "proxy"),
}
BINANCE_INTERVAL = {"5m": "5m", "15m": "15m", "1h": "1h", "4h": "4h",
                    "1d": "1d", "1wk": "1w"}
BINANCE_RANGE_DAYS = dict(KRACKEN_RANGE_DAYS)
BINANCE_LIMIT = 1000
BINANCE_MAX_PAGES = 10
BINANCE_COVERAGE_TOLERANCE = 0.05


def binance_fidelity(symbol: str) -> str:
    return BINANCE_MAP.get(symbol, (None, "none"))[1]


def binance(symbol: str, interval: str, range_: str) -> pd.DataFrame:
    """OHLCV с Binance klines (бесплатно, без ключа). USDT-пары — proxy."""
    pair, fidelity = BINANCE_MAP.get(symbol, (None, "none"))
    if not pair:
        raise NoSourceError(f"binance: инструмента {symbol} нет в списке пар")
    bin_interval = BINANCE_INTERVAL.get(interval)
    if bin_interval is None:
        raise NoSourceError(f"binance: интервал {interval} не поддерживается")
    days = BINANCE_RANGE_DAYS.get(range_, 186)
    expected_bars = days * (1440 / KRACKEN_INTERVAL.get(interval, 1440))
    need = int(expected_bars) + 5
    min_bars = expected_bars * (1 - BINANCE_COVERAGE_TOLERANCE)
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - days * 86400 * 1000
    rows: list[list] = []
    pages = 0
    while start_ms < end_ms and pages < BINANCE_MAX_PAGES:
        pages += 1
        payload = _http_get_json(
            "https://api.binance.com/api/v3/klines",
            params={"symbol": pair, "interval": bin_interval,
                    "startTime": start_ms, "endTime": end_ms,
                    "limit": BINANCE_LIMIT},
            headers={"User-Agent": "Mozilla/5.0"}, timeout=15, label="binance")
        if not isinstance(payload, list):
            raise ProviderUnavailableError(
                f"binance: неожиданный ответ ({str(payload)[:120]})")
        if not payload:
            break
        rows.extend(payload)
        if len(payload) < BINANCE_LIMIT:
            break
        last_open = int(payload[-1][0])
        if last_open < start_ms:
            break
        start_ms = last_open + 1
    if len(rows) < min_bars:
        raise InsufficientHistoryError(
            f"binance: {symbol} {interval}/{range_} coverage too short:"
            f" got {len(rows)} bars, need at least {math.ceil(min_bars)}")
    df = pd.DataFrame([{
        "ts": int(r[0]) // 1000, "open": float(r[1]), "high": float(r[2]),
        "low": float(r[3]), "close": float(r[4]), "volume": float(r[5] or 0.0),
    } for r in rows])
    df["ts"] = pd.to_datetime(df["ts"], unit="s", utc=True)
    df = df.set_index("ts").sort_index()
    df = df[~df.index.duplicated(keep="last")]
    return df.tail(need).copy()


def kraken_fidelity(symbol: str) -> str:
    """'exact' — тот же инструмент, 'proxy' — заменитель, 'none' — источника нет."""
    return KRACKEN_MAP.get(symbol, (None, "none"))[1]


def source_attribution(symbol: str, provider: str) -> tuple[str | None, str]:
    """Return the configured source ticker and instrument fidelity."""
    if provider == "kraken":
        source_symbol, fidelity = KRACKEN_MAP.get(symbol, (None, "none"))
        return source_symbol, fidelity
    if provider == "binance":
        source_symbol, fidelity = BINANCE_MAP.get(symbol, (None, "none"))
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


# Weekly maintenance closure, anchored to New York local time. The FX session
# (and CME metals) follows NY 17:00, so the equivalent UTC boundary shifts with
# US daylight saving time: Fri 22:00 UTC in EST, Fri 21:00 UTC in EDT. A fixed
# UTC boundary would flag the last summer Friday hour as a false missing slot
# (and, under policy="reject", reject paper settlement every weekly cycle).
# All fetch-chain providers (twelvedata/finnhub/yahoo/kraken) return unix-epoch
# timestamps, i.e. true UTC instants — so the NY anchor is authoritative here.
# MT5 (optional external research data only) is NOT part of this fetch chain;
# its fixed-offset server-time convention would need its own mapping if ever
# integrated.
SESSION_TZ_ET = ZoneInfo("America/New_York")
SESSION_CLOSURE_ET = {
    # Closed from Fri 17:00 ET until Sun 17:00 ET (exclusive on the reopen side).
    "forex": {"fri_close": (17, 0), "sun_open": (17, 0)},
    # CME-like metals reopen one hour later: closed Fri 17:00 ET … Sun 18:00 ET.
    "metal": {"fri_close": (17, 0), "sun_open": (18, 0)},
}
# CME metals daily maintenance break: Mon–Thu 17:00–18:00 ET (Fri is covered by
# the weekly close, Sun by the late reopen). Verified against cached Yahoo
# XAUUSD H1 data (GC=F proxy): 32/32 Mon–Thu 17:00 ET slots absent over 8 weeks,
# while the rest of the session cadence is intact. Applying it to forex would
# hide real missing candles, so the rule is metals-only.
METAL_MAINTENANCE_ET = ((17, 0), (18, 0))
# Conservative index trading window (UTC) covering both CET/CEST variants of
# Frankfurt/Xetra sessions; bars outside the window are NOT expected to exist.
# Night slots are therefore never flagged as missing — documented limitation:
# real session calendars (holidays, early closes) are not modeled yet.
INDEX_TRADING_WINDOW_UTC = (6, 18)


def session_calendar(provider: str | None, asset_class: str) -> str | None:
    """Provider-specific gap calendar override; None keeps the default NY anchor.

    Yahoo's FX H1 feed has no Sunday 22:00/23:00 UTC bars in winter EST (its
    first weekly bar is Mon 00:00 UTC), unlike the venue's Sun 17:00 ET reopen.
    Keeping the empirical Yahoo convention avoids flagging 16 false-positive
    gaps per two months while preserving full gap detection inside Yahoo's
    actual bar cadence and the stricter NY calendar for other providers.
    """
    if provider == "yahoo" and asset_class == "forex":
        return "yahoo_fx"
    return None


def expected_last_bar_start(day_epoch: float, asset_class: str,
                            calendar: str | None = None) -> float | None:
    """Expected start (epoch) of the last H1 bar of a UTC day.

    Gap-detection windows are approximate; paper-exit finality needs the real
    session end. For indices (DAX/Xetra, the only index in the universe) the
    close is 17:30 Europe/Berlin, so the last H1 bar starts at the UTC hour
    containing that close: 16:00 UTC in CET (winter), 15:00 UTC in CEST
    (summer) — matching observed Yahoo ^GDAXI H1 bars. Other classes use the
    last open hour from _slot_closed.
    """
    dt = datetime.fromtimestamp(day_epoch, tz=timezone.utc)
    if asset_class == "index":
        if dt.weekday() >= 5:
            return None
        close_local = datetime(dt.year, dt.month, dt.day, 17, 30,
                               tzinfo=ZoneInfo("Europe/Berlin"))
        close_utc = close_local.astimezone(timezone.utc).timestamp()
        return float(int(close_utc // 3600 * 3600))
    if asset_class == "forex" and calendar == "yahoo_fx":
        # Yahoo FX H1 feed includes the flat bar stamped at the NY 17:00 close
        # (21:00 UTC EDT / 22:00 UTC EST on Friday); Mon-Thu ends at 23:00.
        if dt.weekday() >= 5:
            return None
        if dt.weekday() == 4:
            close_local = datetime(dt.year, dt.month, dt.day, 17, 0,
                                   tzinfo=SESSION_TZ_ET)
            close_utc = close_local.astimezone(timezone.utc).timestamp()
            return float(int(close_utc // 3600 * 3600))
        return float(day_epoch + 23 * 3600)
    for hour in range(23, -1, -1):
        if not _slot_closed(day_epoch + hour * 3600, asset_class, calendar):
            return float(day_epoch + hour * 3600)
    return None


def _slot_closed(epoch: float, asset_class: str, calendar: str | None = None) -> bool:
    """True when the venue is closed at this UTC slot (bar is not expected)."""
    if calendar == "yahoo_fx":
        dt = datetime.fromtimestamp(epoch, tz=timezone.utc)
        if dt.weekday() == 4 and dt.hour >= 22:
            return True
        if dt.weekday() in (5, 6):
            return True
        return False
    if asset_class == "crypto":
        return False  # 24/7
    if asset_class in SESSION_CLOSURE_ET:
        cfg = SESSION_CLOSURE_ET[asset_class]
        local = datetime.fromtimestamp(epoch, tz=timezone.utc).astimezone(
            SESSION_TZ_ET)
        hm = (local.hour, local.minute)
        if local.weekday() == 4 and hm >= cfg["fri_close"]:
            return True
        if local.weekday() == 5:
            return True
        if local.weekday() == 6 and hm < cfg["sun_open"]:
            return True
        if asset_class == "metal" and local.weekday() <= 3:
            start, end = METAL_MAINTENANCE_ET
            if start <= hm < end:
                return True
        return False
    if asset_class == "index":
        dt = datetime.fromtimestamp(epoch, tz=timezone.utc)
        if dt.weekday() >= 5:
            return True
        lo, hi = INDEX_TRADING_WINDOW_UTC
        return not (lo <= dt.hour < hi)
    return False  # unknown asset class handled by caller (calendar unknown)


def integrity_check(candles, *, fetched_at, interval_seconds, asset_class,
                    policy: str = "flag", stale_mult: float = 2.0,
                    jump_close_mult: float = 6.0, jump_range_mult: float = 8.0,
                    atr_period: int = 14, max_gaps: int = 200,
                    max_jumps: int = 100, provider: str | None = None,
                    calendar: str | None = None) -> dict:
    """Deterministic data-integrity report for a candle series.

    Detects, without ever modifying OHLC or fabricating bars:
      - missing candle slots (session-aware: FX weekend, index hours,
        crypto 24/7; provider-specific Yahoo FX cadence when `provider` is
        given; unknown calendars skip gap detection honestly);
      - abnormal price jumps against an ATR baseline (flags only);
      - stale data (fetched_at vs last completed bar, default 2x interval);
      - bars timestamped after `fetched_at` (future timestamps, flags only).

    policy="flag" (research default) never rejects; policy="reject" (paper
    settlement) fails closed on any integrity violation. All thresholds are
    configurable; everything is deterministic.
    """
    if policy not in ("flag", "reject"):
        raise ValueError(f"unknown integrity policy: {policy!r}")
    rows = []
    for c in candles or []:
        if not isinstance(c, dict):
            continue
        try:
            t = float(c["time"])
            o, h = float(c["open"]), float(c["high"])
            lo, cl = float(c["low"]), float(c["close"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if not all(map(math.isfinite, (t, o, h, lo, cl))):
            continue
        rows.append({"time": t, "open": o, "high": h, "low": lo, "close": cl})
    rows.sort(key=lambda r: r["time"])

    calendar = calendar or session_calendar(provider, asset_class)
    from liquidity_desk.data import market_calendar as market_cal

    # Optional operator-supplied, verified holiday/early-close calendar.
    # Unconfigured -> empty registry (existing empirical calendars only).
    # Invalid config is surfaced in the report and fails closed under reject.
    operator_calendar = {}
    calendar_error = None
    try:
        operator_calendar = market_cal.load_calendar()
    except ValueError as exc:
        calendar_error = str(exc)
    report = {
        "policy": policy,
        "asset_class": asset_class,
        "calendar": calendar,
        "calendar_configured": bool(operator_calendar) or calendar_error is not None,
        "calendar_source": (
            (operator_calendar.get("_meta") or {}).get("source")
            if operator_calendar else None),
        "calendar_error": calendar_error,
        "calendar_closures_skipped": 0,
        "calendar_skip_reasons": {},
        "interval_seconds": interval_seconds,
        "bars": len(rows),
        "future_bars": [], "future_count": 0,
        "future_skipped_reason": None,
        "stale": False, "stale_reason": None, "stale_threshold_s": None,
        "gaps": [], "gap_count": 0, "gap_skipped_reason": None,
        "jump_flags": [], "jump_skipped_reason": None,
        "ok": True, "reject_reason": None,
    }

    # ── missing slots ───────────────────────────────────────────────────────
    if not rows:
        report["gap_skipped_reason"] = "no_bars"
    elif not interval_seconds or interval_seconds <= 0:
        report["gap_skipped_reason"] = "unknown_interval"
    elif asset_class not in ("crypto",) and asset_class not in SESSION_CLOSURE_ET \
            and asset_class != "index" and calendar is None:
        report["gap_skipped_reason"] = "unknown_session_calendar"
    else:
        missing = []
        for prev, nxt in zip(rows, rows[1:]):
            span = nxt["time"] - prev["time"]
            slots = int(span // interval_seconds) - 1
            for k in range(1, slots + 1):
                t = prev["time"] + k * interval_seconds
                if _slot_closed(t, asset_class, calendar):
                    continue
                if operator_calendar:
                    closure = market_cal.closure_state(
                        t, asset_class, operator_calendar)
                    if closure["closed"]:
                        report["calendar_closures_skipped"] += 1
                        reason = closure.get("reason") or "closure"
                        reasons = report["calendar_skip_reasons"]
                        reasons[reason] = reasons.get(reason, 0) + 1
                        continue
                if len(missing) < max_gaps:
                    missing.append({"time": int(t), "after": int(prev["time"]),
                                    "before": int(nxt["time"])})
                report["gap_count"] += 1
        report["gaps"] = missing
        if report["gap_count"] > max_gaps:
            report["gap_skipped_reason"] = (
                f"truncated to first {max_gaps} of {report['gap_count']}")

    # ── abnormal jumps vs ATR baseline ──────────────────────────────────────
    if len(rows) < max(5, atr_period // 2 + 1):
        report["jump_skipped_reason"] = "insufficient_bars_for_atr"
    else:
        trs = []
        for prev, cur in zip(rows, rows[1:]):
            tr = max(cur["high"] - cur["low"],
                     abs(cur["high"] - prev["close"]),
                     abs(cur["low"] - prev["close"]))
            if math.isfinite(tr) and tr >= 0:
                trs.append(tr)
        baseline = trs[-min(atr_period, len(trs)):]
        # Median, not mean: a single abnormal bar must not inflate its own
        # baseline (self-inflation would swallow the very jump we detect).
        atr = statistics.median(baseline) if baseline else None
        if not atr or atr <= 0:
            report["jump_skipped_reason"] = "atr_baseline_unavailable"
        else:
            jumps = []
            for prev, cur in zip(rows, rows[1:]):
                close_move = abs(cur["close"] - prev["close"])
                rng = cur["high"] - cur["low"]
                if close_move > jump_close_mult * atr:
                    if len(jumps) < max_jumps:
                        jumps.append({"time": int(cur["time"]),
                                      "kind": "close_jump",
                                      "atr_mult": round(close_move / atr, 2)})
                if rng > jump_range_mult * atr:
                    if len(jumps) < max_jumps:
                        jumps.append({"time": int(cur["time"]),
                                      "kind": "range_jump",
                                      "atr_mult": round(rng / atr, 2)})
            report["jump_flags"] = jumps

    # ── fetched_at normalization (used by future + staleness checks) ────────
    fetched_ts = None
    fetched_error = None
    if fetched_at is None:
        fetched_error = "unknown_fetch_time"
    elif isinstance(fetched_at, bool):
        fetched_error = "invalid_fetch_time"
    else:
        try:
            fetched_ts = float(fetched_at)
        except (TypeError, ValueError, OverflowError):
            fetched_ts = None
        if fetched_ts is None or not math.isfinite(fetched_ts):
            fetched_ts = None
            fetched_error = "invalid_fetch_time"

    # ── future timestamps (bar open after fetch instant) ───────────────────
    if fetched_ts is None:
        report["future_skipped_reason"] = fetched_error or "invalid_fetch_time"
    else:
        future = [int(r["time"]) for r in rows if r["time"] > fetched_ts]
        report["future_count"] = len(future)
        report["future_bars"] = future[:max_gaps]

    # ── staleness ───────────────────────────────────────────────────────────
    if fetched_ts is None:
        report["stale_reason"] = fetched_error or "invalid_fetch_time"
        report["stale"] = True
    elif not rows:
        report["stale_reason"] = "no_bars"
        report["stale"] = True
    else:
        threshold = stale_mult * (interval_seconds or 0)
        report["stale_threshold_s"] = threshold
        last_closed = None
        for r in reversed(rows):
            if (interval_seconds and r["time"] + interval_seconds <= fetched_ts):
                last_closed = r["time"]
                break
        if last_closed is None:
            report["stale_reason"] = "no_completed_bars"
            report["stale"] = True
        else:
            lag = fetched_ts - (last_closed + (interval_seconds or 0))
            if lag > threshold:
                report["stale_reason"] = (
                    f"last completed bar {int(last_closed)} is {int(lag)}s stale "
                    f"(threshold {int(threshold)}s)")
                report["stale"] = True

    # ── policy verdict ──────────────────────────────────────────────────────
    if policy == "reject":
        if calendar_error:
            report["ok"] = False
            report["reject_reason"] = f"market calendar invalid: {calendar_error}"
        elif report["future_count"]:
            report["ok"] = False
            report["reject_reason"] = (
                f"future timestamps: {report['future_count']} bars after fetched_at")
        elif report["stale"]:
            report["ok"] = False
            report["reject_reason"] = report["stale_reason"]
        elif report["gaps"] or report["gap_count"]:
            report["ok"] = False
            report["reject_reason"] = (
                f"missing candles: {report['gap_count']} slots")
        elif report["jump_flags"]:
            report["ok"] = False
            report["reject_reason"] = (
                f"abnormal price jumps: {len(report['jump_flags'])} flags")
    return report


def integrity_report(df, policy: str = "flag", **kwargs) -> dict:
    """Build an integrity report from a fetched DataFrame + its attrs envelope."""
    attrs = getattr(df, "attrs", {}) or {}
    candles = [{"time": ts.timestamp(), "open": row.get("open"),
                "high": row.get("high"), "low": row.get("low"),
                "close": row.get("close")} for ts, row in df.iterrows()]
    kwargs.setdefault("provider", attrs.get("provider"))
    return integrity_check(
        candles,
        fetched_at=attrs.get("fetched_at"),
        interval_seconds=attrs.get("interval_seconds"),
        asset_class=attrs.get("asset_class") or "unknown",
        policy=policy, **kwargs)


def cross_source_check(sources, *, close_tolerance_pct: float = 0.5,
                       policy: str = "flag", max_disagreements: int = 100) -> dict:
    """Deterministic disagreement report between two or more providers' candles.

    Input is a mapping ``{source_name: candles}`` where each value is a list of
    ``{time, open, high, low, close}`` dicts, a downloaded chart-cache payload
    (dict with ``"candles"`` + optional provenance metadata), or a DataFrame.
    Overlapping timestamps are compared field by field; relative differences
    are measured against the larger value. Provenance metadata mismatches
    (``normalized_symbol``, ``instrument_fidelity``, ``interval_seconds``) are
    flagged as well (e.g. proxy vs exact source for the same universe symbol).
    No network access, no auto-fill, no candle mutation.

    policy="flag" (research/diagnostics default) reports but never rejects;
    policy="reject" fails closed on malformed inputs, missing overlap, price
    disagreement, or provenance mismatch.
    """
    if policy not in ("flag", "reject"):
        raise ValueError(f"unknown cross-source policy: {policy!r}")
    if not math.isfinite(close_tolerance_pct) or close_tolerance_pct < 0:
        raise ValueError("close_tolerance_pct must be finite and >= 0")

    def normalize(value):
        meta = {}
        if isinstance(value, pd.DataFrame):
            attrs = getattr(value, "attrs", {}) or {}
            raw = [{"time": ts.timestamp(), "open": row.get("open"),
                    "high": row.get("high"), "low": row.get("low"),
                    "close": row.get("close")} for ts, row in value.iterrows()]
            source_meta = attrs
        elif isinstance(value, dict) and isinstance(value.get("candles"), list):
            raw = value["candles"]
            source_meta = value
        elif isinstance(value, (list, tuple)):
            raw = value
            source_meta = {}
        else:
            return None, None
        for key in ("normalized_symbol", "instrument_fidelity",
                    "interval_seconds"):
            if source_meta.get(key) is not None:
                meta[key] = source_meta[key]
        bars = {}
        for item in raw:
            if not isinstance(item, dict):
                return None, None
            try:
                t = float(item["time"])
                o, h, lo, cl = (float(item[k])
                                for k in ("open", "high", "low", "close"))
            except (KeyError, TypeError, ValueError, OverflowError):
                return None, None
            if (not all(map(math.isfinite, (t, o, h, lo, cl)))
                    or min(o, h, lo, cl) <= 0
                    or h < lo or h < max(o, cl) or lo > min(o, cl)):
                return None, None
            bars[int(t)] = (o, h, lo, cl)
        if not bars:
            return None, None
        return bars, meta

    raw_sources = ({str(key): value for key, value in sources.items()}
                   if isinstance(sources, dict) else {})
    names = sorted(raw_sources)
    parsed = {}
    malformed = []
    for name in names:
        bars, meta = normalize(raw_sources[name])
        if bars is None:
            malformed.append(name)
        else:
            parsed[name] = (bars, meta)

    valid_names = sorted(parsed)
    report = {
        "policy": policy,
        "tolerance_pct": float(close_tolerance_pct),
        "sources": valid_names,
        "malformed_sources": malformed,
        "bars_by_source": {name: len(parsed[name][0]) for name in valid_names},
        "overlap_bars": 0,
        "missing_by_source": {},
        "disagreements": [],
        "disagreement_count": 0,
        "metadata_mismatches": [],
        "metadata_mismatch_count": 0,
        "status": "ok",
        "ok": True,
        "reject_reason": None,
    }

    union = set()
    for bars, _meta in parsed.values():
        union.update(bars)
    report["missing_by_source"] = {
        name: len(union - set(parsed[name][0])) for name in valid_names}
    report["overlap_bars"] = sum(
        1 for t in union
        if sum(1 for name in valid_names if t in parsed[name][0]) >= 2)

    fields = ("open", "high", "low", "close")
    for i, left in enumerate(valid_names):
        for right in valid_names[i + 1:]:
            a_bars, a_meta = parsed[left]
            b_bars, b_meta = parsed[right]
            for t in sorted(set(a_bars) & set(b_bars)):
                for idx, field in enumerate(fields):
                    va, vb = a_bars[t][idx], b_bars[t][idx]
                    denom = max(abs(va), abs(vb))
                    diff_pct = abs(va - vb) / denom * 100.0 if denom else 0.0
                    if diff_pct > close_tolerance_pct:
                        report["disagreement_count"] += 1
                        if len(report["disagreements"]) < max_disagreements:
                            report["disagreements"].append({
                                "time": t, "sources": [left, right],
                                "field": field, "values": [va, vb],
                                "diff_pct": round(diff_pct, 4)})
            for key in ("normalized_symbol", "instrument_fidelity",
                        "interval_seconds"):
                if key in a_meta and key in b_meta \
                        and a_meta[key] != b_meta[key]:
                    report["metadata_mismatches"].append({
                        "key": key, "sources": [left, right],
                        "values": [a_meta[key], b_meta[key]]})
    report["metadata_mismatch_count"] = len(report["metadata_mismatches"])

    reject_reason = None
    if malformed:
        report["status"] = "malformed_sources"
        reject_reason = "malformed source candles: " + ", ".join(malformed)
    elif len(valid_names) < 2:
        report["status"] = "insufficient_sources"
        reject_reason = "cross-source check requires at least 2 valid sources"
    elif report["overlap_bars"] == 0:
        report["status"] = "no_overlap"
        reject_reason = "no overlapping bars across sources"
    elif report["disagreement_count"] or report["metadata_mismatch_count"]:
        report["status"] = "disagreement"
        reject_reason = (
            f"cross-source disagreement: {report['disagreement_count']} price "
            f"mismatches, {report['metadata_mismatch_count']} metadata mismatches")
    if policy == "reject" and reject_reason:
        report["ok"] = False
        report["reject_reason"] = reject_reason
    return report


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


# ── Yahoo: повторы, ротация хостов, 429/Retry-After ─────────────────────────
YAHOO_HOSTS = ("query1.finance.yahoo.com", "query2.finance.yahoo.com")
YAHOO_ATTEMPTS = 3
YAHOO_TIMEOUT = 10.0
YAHOO_BACKOFF_BASE = 0.5
YAHOO_BACKOFF_MAX = 4.0
YAHOO_RETRY_AFTER_CAP = 10.0
YAHOO_MAX_RETRY_AFTER = 300.0
YAHOO_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/124.0.0.0 Safari/537.36"),
    "Accept": "application/json,text/plain,*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://finance.yahoo.com/",
}
_yahoo_host_until: dict[str, float] = {}
_yahoo_cookies: dict[str, str] = {}
_yahoo_lock = threading.Lock()


def reset_yahoo_state() -> None:
    """Сбросить cooldown хостов и куки (для тестов и ручного сброса)."""
    with _yahoo_lock:
        _yahoo_host_until.clear()
        _yahoo_cookies.clear()


def _yahoo_pick_host(attempt: int, hosts: tuple[str, ...], now: float) -> str | None:
    for offset in range(len(hosts)):
        host = hosts[(attempt + offset) % len(hosts)]
        if now >= _yahoo_host_until.get(host, 0.0):
            return host
    return None


def _yahoo_parse(payload: dict, symbol: str, interval: str, range_: str) -> pd.DataFrame:
    chart = (payload or {}).get("chart") or {}
    error = chart.get("error")
    if error:
        desc = error.get("description") if isinstance(error, dict) else str(error)
        raise ProviderUnavailableError(f"Yahoo {symbol}: {desc or error}")
    result = chart.get("result") or []
    if not result:
        raise ProviderUnavailableError(
            f"Yahoo: empty result for {symbol} {interval}/{range_}")
    result = result[0]
    timestamps = result.get("timestamp")
    quote = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    if not timestamps or not quote or "open" not in quote:
        raise ProviderUnavailableError(f"Yahoo: malformed chart for {symbol}")
    volume = quote.get("volume")
    if volume is None:
        volume = [0] * len(timestamps)
    df = pd.DataFrame({
        "ts": pd.to_datetime(timestamps, unit="s", utc=True),
        "open": quote.get("open"), "high": quote.get("high"),
        "low": quote.get("low"), "close": quote.get("close"),
        "volume": volume,
    })
    df = df.dropna().set_index("ts")
    df = df[~df.index.duplicated(keep="last")]
    return sanitize_ohlc(df, interval=interval)


def yahoo(symbol: str, interval: str, range_: str) -> pd.DataFrame:
    """Yahoo chart с повторами, ротацией query1/query2 и уважением 429.

    Экспоненциальный backoff с джиттером; Retry-After (секунды или HTTP-date)
    задаёт cooldown хоста и паузу перед повтором. Если оба хоста на паузе,
    вызов падает быстро (RateLimitError с retry_after), чтобы цепочка ушла на
    бесплатный Kraken/Binance и не вешала обновление десктопа.
    """
    last_exc: Exception | None = None
    hosts = YAHOO_HOSTS
    for attempt in range(YAHOO_ATTEMPTS):
        now = time.time()
        with _yahoo_lock:
            host = _yahoo_pick_host(attempt, hosts, now)
            if host is None:
                soonest = min(_yahoo_host_until.get(h, 0.0) for h in hosts)
                wait = max(0.0, soonest - now)
                raise RateLimitError(
                    f"yahoo: все хосты на паузе после 429 (ещё ~{wait:.1f}s)",
                    retry_after=wait if wait > 0 else None)
            cookies = dict(_yahoo_cookies)
        url = (f"https://{host}/v8/finance/chart/{symbol}"
               f"?interval={interval}&range={range_}&includePrePost=false")
        try:
            resp = requests.get(url, headers=YAHOO_HEADERS,
                                cookies=cookies or None,
                                timeout=http_timeout(YAHOO_TIMEOUT))
        except Exception as exc:
            last_exc = ProviderUnavailableError(
                f"yahoo {host}: {type(exc).__name__}: {str(exc)[:120]}")
            if attempt + 1 < YAHOO_ATTEMPTS:
                time.sleep(_backoff_delay(attempt, YAHOO_BACKOFF_BASE, YAHOO_BACKOFF_MAX))
            continue
        resp_cookies = getattr(resp, "cookies", None)
        if resp_cookies is not None and hasattr(resp_cookies, "get_dict"):
            try:
                with _yahoo_lock:
                    _yahoo_cookies.update(resp_cookies.get_dict())
            except Exception:
                pass
        status = getattr(resp, "status_code", 200)
        if status == 429:
            retry_after = _retry_after_seconds(resp)
            cooldown = (retry_after if retry_after is not None
                        else _backoff_delay(attempt, YAHOO_BACKOFF_BASE, YAHOO_BACKOFF_MAX))
            cooldown = min(max(float(cooldown), 0.0), YAHOO_MAX_RETRY_AFTER)
            with _yahoo_lock:
                _yahoo_host_until[host] = time.time() + cooldown
            last_exc = RateLimitError(
                f"yahoo {host}: HTTP 429"
                + (f" (Retry-After={retry_after:g}s)" if retry_after is not None else ""),
                retry_after=retry_after)
            if attempt + 1 < YAHOO_ATTEMPTS:
                with _yahoo_lock:
                    ready = [h for h in hosts if time.time() >= _yahoo_host_until.get(h, 0.0)]
                    soonest = min(_yahoo_host_until.get(h, 0.0) for h in hosts)
                if ready:
                    continue  # rotate immediately to the other host
                wait = max(0.0, soonest - time.time())
                if 0 < wait <= YAHOO_RETRY_AFTER_CAP:
                    time.sleep(wait)
                    continue
                break
            continue
        if status >= 400:
            last_exc = ProviderUnavailableError(f"yahoo {host}: HTTP {status}")
            if attempt + 1 < YAHOO_ATTEMPTS:
                time.sleep(_backoff_delay(attempt, YAHOO_BACKOFF_BASE, YAHOO_BACKOFF_MAX))
            continue
        try:
            raise_for_status = getattr(resp, "raise_for_status", None)
            if callable(raise_for_status):
                raise_for_status()
            payload = resp.json()
            df = _yahoo_parse(payload, symbol, interval, range_)
        except Exception as exc:
            if isinstance(exc, (RateLimitError, ProviderUnavailableError)):
                last_exc = exc
            else:
                last_exc = ProviderUnavailableError(
                    f"yahoo {host}: {type(exc).__name__}: {str(exc)[:120]}")
            if attempt + 1 < YAHOO_ATTEMPTS:
                time.sleep(_backoff_delay(attempt, YAHOO_BACKOFF_BASE, YAHOO_BACKOFF_MAX))
            continue
        with _yahoo_lock:
            _yahoo_host_until.pop(host, None)
        return df
    raise last_exc or ProviderUnavailableError(
        f"Yahoo {symbol} {interval}/{range_}: недоступен")


# ── Кэш свечей: var/cache/candles с TTL и честным stale ─────────────────────
CACHE_DIR_ENV = "LD_PROVIDER_CACHE_DIR"
DEFAULT_CANDLE_CACHE_DIR = HERE / "var" / "cache" / "candles"
CACHE_TTL_SECONDS = {"5m": 120, "15m": 300, "1h": 600, "4h": 1800,
                     "1d": 3600, "1wk": 86400}
CACHE_MAX_STALE_SECONDS = 14 * 86400


def candle_cache_dir() -> Path:
    env = os.environ.get(CACHE_DIR_ENV, "").strip()
    return Path(env) if env else DEFAULT_CANDLE_CACHE_DIR


def _candle_cache_path(symbol: str, interval: str, range_: str) -> Path:
    safe = "".join(ch if (ch.isalnum() or ch in "-_") else "_"
                   for ch in str(symbol).upper())
    return candle_cache_dir() / f"{safe}_{interval}_{range_}.json"


def _write_candle_cache(df: pd.DataFrame, symbol: str, interval: str,
                        range_: str) -> None:
    tmp = None
    try:
        attrs = dict(getattr(df, "attrs", {}) or {})
        bars = [{
            "time": int(ts.timestamp()),
            "open": float(row["open"]), "high": float(row["high"]),
            "low": float(row["low"]), "close": float(row["close"]),
            "volume": float(row.get("volume", 0.0) or 0.0),
        } for ts, row in df.iterrows()]
        payload = {
            "symbol": symbol, "interval": interval, "range": range_,
            "bars": bars,
            "provider": attrs.get("provider"),
            "source_symbol": attrs.get("source_symbol"),
            "instrument_fidelity": attrs.get("instrument_fidelity"),
            "normalized_symbol": attrs.get("normalized_symbol"),
            "asset_class": attrs.get("asset_class"),
            "timeframe": attrs.get("timeframe", interval),
            "interval_seconds": attrs.get("interval_seconds"),
            "fetched_at": attrs.get("fetched_at"),
            "history_truncated": bool(attrs.get("history_truncated")),
            "requested_range": attrs.get("requested_range", range_),
            "actual_range": attrs.get("actual_range", range_),
            "ttl_seconds": CACHE_TTL_SECONDS.get(interval),
        }
        path = _candle_cache_path(symbol, interval, range_)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".tmp-{os.getpid()}-{time.time_ns()}")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
        tmp = None
    except Exception:
        if tmp is not None:
            try:
                tmp.unlink()
            except OSError:
                pass


def _read_candle_cache(symbol: str, interval: str,
                       range_: str) -> pd.DataFrame | None:
    path = _candle_cache_path(symbol, interval, range_)
    if not path.is_file():
        return None
    try:
        blob = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(blob, dict):
        return None
    bars = blob.get("bars")
    if not isinstance(bars, list) or not bars:
        return None
    try:
        rows = [{
            "ts": int(b["time"]), "open": float(b["open"]), "high": float(b["high"]),
            "low": float(b["low"]), "close": float(b["close"]),
            "volume": float(b.get("volume", 0.0) or 0.0),
        } for b in bars]
    except (KeyError, TypeError, ValueError):
        return None
    df = pd.DataFrame(rows)
    df["ts"] = pd.to_datetime(df["ts"], unit="s", utc=True)
    df = df.set_index("ts").sort_index()
    df = df[~df.index.duplicated(keep="last")]
    for key in ("provider", "source_symbol", "instrument_fidelity",
                "normalized_symbol", "asset_class", "timeframe",
                "interval_seconds", "fetched_at", "history_truncated",
                "requested_range", "actual_range", "ttl_seconds"):
        if key in blob:
            df.attrs[key] = blob[key]
    return df


def _decorate(df: pd.DataFrame, *, provider: str, symbol: str, interval: str,
              range_: str, fetched_at: float | None = None,
              source: str = "network", stale: bool = False,
              history_truncated: bool = False, actual_range: str | None = None,
              extra_attrs: dict | None = None) -> pd.DataFrame:
    source_symbol, fidelity = source_attribution(symbol, provider)
    df.attrs["provider"] = provider
    df.attrs["source_symbol"] = source_symbol
    df.attrs["instrument_fidelity"] = fidelity
    df.attrs["normalized_symbol"] = normalized_universe_symbol(symbol)
    df.attrs["timeframe"] = interval
    df.attrs["fetched_at"] = time.time() if fetched_at is None else float(fetched_at)
    df.attrs["interval_seconds"] = INTERVAL_SECONDS.get(interval)
    df.attrs["asset_class"] = asset_class(symbol)
    df.attrs["source"] = source
    df.attrs["stale"] = bool(stale)
    df.attrs["history_truncated"] = bool(history_truncated)
    df.attrs["requested_range"] = range_
    df.attrs["actual_range"] = actual_range or range_
    if extra_attrs:
        df.attrs.update(extra_attrs)
    df.attrs["integrity"] = integrity_report(df, policy="flag")
    return df


def fetch(symbol: str, interval: str, range_: str, prefer: str = None) -> pd.DataFrame:
    """Провайдер-цепочка. symbol — Yahoo-тикер (GC=F, GBPUSD=X...).
    prefer: 'twelvedata' | 'finnhub' | 'yahoo' | 'kraken' | 'binance' | None.
    Провайдер без настоящего ключа не дёргается; упавший — пропускается на
    PROVIDER_FAIL_TTL секунд (или дольше, если 429 принёс Retry-After).
    Порядок по умолчанию: twelvedata -> finnhub -> yahoo -> kraken (точный
    инструмент, при нехватке истории — явно усечённый диапазон с пометкой
    history_truncated) -> binance (крипто-фолбэк, proxy USDT). Если все
    источники недоступны по сети/лимитам/покрытию — возвращается последний
    кэш var/cache/candles с attrs stale=True, source='cache-stale'."""
    import sys
    sys.path.insert(0, str(HERE))
    from liquidity_desk.trading import strategy as _strategy

    providers = {
        "twelvedata": twelvedata,
        "finnhub": finnhub,
        "yahoo": getattr(_strategy, "fetch_candles_yahoo"),
        "kraken": kraken,
        "binance": binance,
    }
    if prefer:
        order = [prefer] if prefer == "yahoo" else [prefer, "yahoo"]
        allow_degraded = False
    else:
        order = ["twelvedata", "finnhub", "yahoo", "kraken"]
        allow_degraded = True
    errors: list[str] = []
    typed: list[BaseException] = []
    state = {"kraken_insufficient": False}

    def accept(df, name: str, *, history_truncated: bool = False,
               actual_range: str | None = None):
        if df is not None:
            df = sanitize_ohlc(df, interval=interval)
        if df is not None:
            df = _validate_candles(df, name)
        if df is None:
            return None
        df = _decorate(df, provider=name, symbol=symbol, interval=interval,
                       range_=range_, history_truncated=history_truncated,
                       actual_range=actual_range)
        _write_candle_cache(df, symbol, interval, range_)
        with _failures_lock:
            _failures.pop(name, None)
        return df

    def run(name: str, *, allow_short: bool = False,
            history_truncated: bool = False, actual_range: str | None = None):
        fn = providers.get(name)
        if not fn:
            return None
        if not _real_key(name):
            exc = NoSourceError(f"{name}: ключ не настроен (заглушка)")
            errors.append(str(exc))
            typed.append(exc)
            return None
        if (name == "yahoo"
                and str(os.environ.get("LD_PROVIDER_DISABLE_YAHOO", "")
                        ).strip().lower() in ("1", "true", "yes", "on")):
            exc = ProviderUnavailableError(
                "yahoo: отключён через LD_PROVIDER_DISABLE_YAHOO")
            errors.append(str(exc))
            typed.append(exc)
            return None
        now = time.time()
        with _failures_lock:
            failed = _failures.get(name)
        if failed and failed[0] is fn and now < failed[1]:
            exc = ProviderUnavailableError(
                f"{name}: пропущен после сбоя ({failed[2]})")
            errors.append(str(exc))
            typed.append(exc)
            return None
        try:
            if allow_short:
                df = fn(symbol, interval, range_, allow_short=True)
            else:
                df = fn(symbol, interval, range_)
            out = accept(df, name, history_truncated=history_truncated,
                         actual_range=actual_range)
            if out is not None:
                return out
            exc = ProviderUnavailableError(f"{name}: пустой ответ")
            errors.append(str(exc))
            typed.append(exc)
            return None
        except InvalidCandlesError as exc:
            errors.append(str(exc))
            typed.append(exc)
            return None
        except NoSourceError as exc:
            # Missing mapping for one symbol/interval does not mean the
            # provider is down for every other symbol: never trip the breaker.
            errors.append(str(exc))
            typed.append(exc)
            return None
        except InsufficientHistoryError as exc:
            if name == "kraken":
                state["kraken_insufficient"] = True
            errors.append(str(exc))
            typed.append(exc)
            return None
        except Exception as exc:
            with _failures_lock:
                ttl = PROVIDER_FAIL_TTL
                retry_after = getattr(exc, "retry_after", None)
                if isinstance(retry_after, (int, float)) and retry_after > 0:
                    ttl = max(ttl, min(float(retry_after), 900.0))
                _failures[name] = (fn, time.time() + ttl,
                                   f"{type(exc).__name__}: {str(exc)[:120]}")
            errors.append(f"{name}: {exc}")
            typed.append(exc)
            return None

    for name in order:
        out = run(name)
        if out is not None:
            return out
        if (name == "kraken" and allow_degraded
                and state["kraken_insufficient"]
                and kraken_fidelity(symbol) == "exact"
                and KRACKEN_MAP.get(symbol, (None,))[0]):
            short_range = _kraken_short_range(interval, range_)
            if short_range:
                out = run("kraken", allow_short=True, history_truncated=True,
                          actual_range=short_range)
                if out is not None:
                    return out

    if allow_degraded:
        out = run("binance")
        if out is not None:
            return out
        if (state["kraken_insufficient"]
                and kraken_fidelity(symbol) == "proxy"
                and KRACKEN_MAP.get(symbol, (None,))[0]):
            short_range = _kraken_short_range(interval, range_)
            if short_range:
                out = run("kraken", allow_short=True, history_truncated=True,
                          actual_range=short_range)
                if out is not None:
                    return out

    if (not prefer and typed
            and all(isinstance(exc, AVAILABILITY_ERRORS) for exc in typed)):
        cached = _read_candle_cache(symbol, interval, range_)
        if cached is not None:
            cached_attrs = dict(getattr(cached, "attrs", {}) or {})
            fetched_at = cached_attrs.get("fetched_at")
            age = None
            if isinstance(fetched_at, (int, float)):
                age = max(0.0, time.time() - float(fetched_at))
            if age is None or age <= CACHE_MAX_STALE_SECONDS:
                try:
                    cached = sanitize_ohlc(cached, interval=interval)
                    interval_s = INTERVAL_SECONDS.get(interval)
                    if (interval_s and isinstance(fetched_at, (int, float))
                            and not cached.empty):
                        # A stale snapshot must not hand a forming bar to a
                        # consumer that timestamps it as "now": keep only bars
                        # that had already closed at the original observation.
                        cutoff = (pd.Timestamp(float(fetched_at), unit="s", tz="UTC")
                                  - pd.Timedelta(seconds=float(interval_s)))
                        cached = cached[cached.index <= cutoff]
                    cached = _validate_candles(
                        cached, str(cached_attrs.get("provider") or "cache"))
                except Exception as exc:
                    errors.append(f"cache: {exc}")
                else:
                    provider = str(cached_attrs.get("provider") or "cache")
                    return _decorate(
                        cached, provider=provider, symbol=symbol, interval=interval,
                        range_=range_,
                        fetched_at=(float(fetched_at) if isinstance(fetched_at, (int, float))
                                    else time.time()),
                        source="cache-stale", stale=True,
                        history_truncated=bool(cached_attrs.get("history_truncated")),
                        actual_range=cached_attrs.get("actual_range"),
                        extra_attrs={
                            "stale_reason": "; ".join(errors)[:400],
                            "cache_age_sec": None if age is None else round(age, 1),
                            "cache_ttl_sec": cached_attrs.get("ttl_seconds"),
                        })

    raise RuntimeError(f"все источники {symbol} {interval}/{range_} недоступны: " +
                       "; ".join(errors[:4]))
