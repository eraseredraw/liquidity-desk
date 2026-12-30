"""provider_capabilities.py — read-only provider x symbol x interval capability matrix.

Derived strictly from the configured constants in ``data.providers`` and
``core.symbols``. No network calls, no provider auto-selection, no relaxation
of exact-instrument fidelity or data-integrity gates, and no key material is
ever exposed (only boolean ``key_configured``).

Native intervals reflect what each provider function actually requests:
TwelveData ``TD_INTERVAL``, Finnhub's forex resolution map, Kraken
``KRACKEN_INTERVAL``, and Yahoo's chart endpoint (native H4 is NOT available;
``trading.strategy`` derives H4 by resampling H1). Kraken also exposes its
public-OHLC bar cap (``KRACKEN_MAX_BARS``) because ranges needing more history
than the cap are rejected instead of silently truncated.
"""

from __future__ import annotations

from liquidity_desk.core.symbols import YAHOO_SYMBOLS
from liquidity_desk.data import providers

ALL_INTERVALS = ("5m", "15m", "1h", "4h", "1d", "1wk")
PROVIDERS = ("twelvedata", "finnhub", "yahoo", "kraken")
KEY_REQUIRED = {"twelvedata": True, "finnhub": True, "yahoo": False, "kraken": False}
NATIVE_INTERVALS = {
    "twelvedata": tuple(providers.TD_INTERVAL),
    "finnhub": ("5m", "15m", "1h", "4h", "1d", "1wk"),
    "yahoo": ("5m", "15m", "1h", "1d", "1wk"),
    "kraken": tuple(providers.KRACKEN_INTERVAL),
}

# Finnhub's forex endpoint maps intervals to resolutions; crypto has no mapping.
FINNHUB_RESOLUTIONS = {
    "5m": 5, "15m": 15, "1h": 60, "4h": 240, "1d": "D", "1wk": "W",
}


def _intervals(intervals) -> tuple[str, ...]:
    raw = ALL_INTERVALS if intervals is None else intervals
    if isinstance(raw, str):
        raw = (raw,)
    try:
        out = tuple(str(x) for x in raw)
    except TypeError as exc:
        raise ValueError("intervals must be a string or iterable of strings") from exc
    bad = [x for x in out if x not in ALL_INTERVALS]
    if bad:
        raise ValueError("unsupported interval(s): " + ", ".join(sorted(set(bad))))
    return out


def _symbols(symbols) -> tuple[str, ...]:
    raw = tuple(sorted(YAHOO_SYMBOLS)) if symbols is None else symbols
    if isinstance(raw, str):
        raw = (raw,)
    try:
        out = tuple(str(x).upper() for x in raw)
    except TypeError as exc:
        raise ValueError("symbols must be a string or iterable of strings") from exc
    unknown = [x for x in out if x not in YAHOO_SYMBOLS]
    if unknown:
        raise ValueError("unknown universe symbol(s): " + ", ".join(sorted(set(unknown))))
    return out


def provider_capability(symbol: str, provider: str, *,
                        intervals: tuple[str, ...] = ("1h",)) -> dict:
    """Exact/fidelity/interval/key facts for one (universe symbol, provider) pair."""
    sym = str(symbol).upper()
    name = str(provider).strip().lower()
    if sym not in YAHOO_SYMBOLS:
        raise ValueError(f"unknown universe symbol: {sym!r}")
    if name not in PROVIDERS:
        raise ValueError(f"unknown provider: {name!r}")
    want = _intervals(intervals)
    yahoo_symbol = YAHOO_SYMBOLS[sym]
    source_symbol, fidelity = providers.source_attribution(yahoo_symbol, name)
    native = NATIVE_INTERVALS[name]
    missing = [iv for iv in want if iv not in native]
    key_required = KEY_REQUIRED[name]
    # Keyless providers never have an API key to configure.
    key_configured = True if not key_required else bool(providers._real_key(name))
    reasons = []
    if fidelity != "exact":
        reasons.append(f"instrument_fidelity={fidelity}")
    if name == "finnhub" and providers.asset_class(sym) == "crypto":
        # finnhub() always calls /api/v1/forex/candle; it cannot serve crypto
        # even when SYMBOL_MAP happens to carry an OANDA:... mapped ticker.
        reasons.append("forex_endpoint_does_not_serve_crypto")
    if missing:
        reasons.append("native_intervals_unavailable=" + ",".join(missing))
    if key_required and not key_configured:
        reasons.append("api_key_not_configured")
    return {
        "provider": name,
        "source_symbol": source_symbol,
        "instrument_fidelity": fidelity,
        "native_intervals": list(native),
        "requested_intervals": list(want),
        "max_history_bars": (providers.KRACKEN_MAX_BARS
                             if name == "kraken" else None),
        "key_required": key_required,
        "key_configured": key_configured,
        "usable": not reasons,
        "blocked_reasons": reasons,
        "evidence": f"providers.source_attribution + providers.{name} constants",
    }


def capability_matrix(*, symbols=None, intervals=("1h",)) -> dict:
    """Deterministic full matrix; every fact is traceable to provider constants."""
    want = _intervals(intervals)
    out = {}
    for sym in _symbols(symbols):
        yahoo_symbol = YAHOO_SYMBOLS[sym]
        caps = {name: provider_capability(sym, name, intervals=want)
                for name in PROVIDERS}
        out[sym] = {
            "yahoo_symbol": yahoo_symbol,
            "asset_class": providers.asset_class(sym),
            "providers": caps,
            "exact_usable_providers": [n for n in PROVIDERS if caps[n]["usable"]],
        }
    return {
        "universe_symbols": list(out),
        "intervals": list(want),
        "provider_order": list(PROVIDERS),
        "symbols": out,
        "read_only": True,
        "no_network_calls": True,
        "production_change_allowed": False,
        "no_threshold_relaxation": True,
        "note": ("Capability only — never evidence of a live quote, fresh bar, "
                 "validated cost or tradeable edge. Exact fidelity and key "
                 "configuration do not bypass integrity_check or _paper_data_quality."),
    }


def readiness(*, symbols=None, intervals=("1h",)) -> dict:
    """Honest readiness summary: exact-capable pairs, blockers, missing keys."""
    matrix = capability_matrix(symbols=symbols, intervals=intervals)
    exact = {s: info["exact_usable_providers"]
             for s, info in matrix["symbols"].items()
             if info["exact_usable_providers"]}
    blocked = {s: info["exact_usable_providers"]
               for s, info in matrix["symbols"].items()
               if not info["exact_usable_providers"]}
    missing_keys = sorted(name for name in PROVIDERS
                          if KEY_REQUIRED[name] and not providers._real_key(name))
    pairs = sum(len(v) for v in exact.values())
    verdict = ("NO_EXACT_CAPABLE_PAIRS" if not pairs
               else "PARTIAL_EXACT_CAPABILITY_NOT_LIVE_DATA")
    return {
        "verdict": verdict,
        "intervals": matrix["intervals"],
        "symbols_total": len(matrix["symbols"]),
        "symbols_exact_capable": len(exact),
        "exact_usable_pairs": pairs,
        "exact_capable_providers": exact,
        "blocked_symbols": blocked,
        "missing_api_keys": missing_keys,
        "read_only": True,
        "no_network_calls": True,
        "production_change_allowed": False,
        "no_independent_oos_validation": True,
    }
