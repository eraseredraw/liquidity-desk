"""models.py — контрактные модели и общие хелперы desk (Signal/Outcome/Rule/Stats).

Все поля соответствуют ~/.capy/drive/captain-general-trade/plans/desk-api-contract.md.
Чего нет в данных — None/null, никаких выдуманных значений.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parents[2]

SIGNAL_STATUSES = (
    "watching", "armed", "triggered", "active",
    "closed_tp", "closed_sl", "closed_timeout", "closed_invalidated",
)
CLOSED_STATUSES = (
    "closed_tp", "closed_sl", "closed_timeout", "closed_invalidated",
)
ACTIVE_STATUSES = ("armed", "triggered", "active")
OUTCOME_REASONS = ("tp", "sl", "timeout", "invalidated")
RULEBOOK_STATUSES = ("active", "probation", "retired")

TF_SECONDS = {
    "1m": 60, "5m": 300, "15m": 900, "30m": 1800,
    "1h": 3600, "4h": 14400, "1d": 86400, "1w": 604800,
}
DEFAULT_LATENCY_S = 5

SYMBOL_NAMES = {
    "XAUUSD": "Золото",
    "GBPUSD": "GBP/USD",
    "EURUSD": "EUR/USD",
    "GBPJPY": "GBP/JPY",
    "DAX": "DAX 40",
    "BTCUSD": "Bitcoin",
    "USDJPY": "USD/JPY",
    "AUDUSD": "AUD/USD",
    "EURJPY": "EUR/JPY",
    "USDCHF": "USD/CHF",
}
SYMBOL_PRECISION = {
    "XAUUSD": 2, "GBPUSD": 5, "EURUSD": 5, "GBPJPY": 3, "DAX": 2,
    "BTCUSD": 2, "USDJPY": 3, "AUDUSD": 5, "EURJPY": 3, "USDCHF": 5,
}


def _symbols_table() -> dict:
    try:
        from liquidity_desk.core.symbols import SYMBOLS
        return SYMBOLS if isinstance(SYMBOLS, dict) else {}
    except Exception:
        return {}


def all_symbols() -> list[dict]:
    """[{symbol, name, precision}] — единый список из core/symbols.py."""
    table = _symbols_table()
    out = []
    for sym in table or SYMBOL_NAMES:
        meta = table.get(sym) or {}
        out.append({
            "symbol": sym,
            "name": meta.get("name") or SYMBOL_NAMES.get(sym, sym),
            "precision": int(meta.get("precision") or SYMBOL_PRECISION.get(sym, 2)),
        })
    return out


def symbol_name(symbol: str) -> str:
    sym = str(symbol or "").upper()
    meta = _symbols_table().get(sym) or {}
    return meta.get("name") or SYMBOL_NAMES.get(sym, sym)


def symbol_precision(symbol: str) -> int:
    sym = str(symbol or "").upper()
    meta = _symbols_table().get(sym) or {}
    return int(meta.get("precision") or SYMBOL_PRECISION.get(sym, 2))


def symbol_meta(symbol: str) -> dict:
    return {"symbol": str(symbol or "").upper(),
            "name": symbol_name(symbol), "precision": symbol_precision(symbol)}


def is_known_symbol(symbol: str) -> bool:
    return str(symbol or "").upper() in _symbols_table() or \
        str(symbol or "").upper() in SYMBOL_NAMES


def utc_now(now: Any = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, datetime):
        return now.replace(tzinfo=timezone.utc) if now.tzinfo is None \
            else now.astimezone(timezone.utc)
    if isinstance(now, (int, float)):
        return datetime.fromtimestamp(float(now), timezone.utc)
    parsed = parse_iso(now)
    return parsed or datetime.now(timezone.utc)


def parse_iso(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None \
            else value.astimezone(timezone.utc)
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            return None
        return datetime.fromtimestamp(float(value), timezone.utc)
    text = str(value).strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def iso_utc(value: Any = None) -> str | None:
    """ISO-8601 UTC с суффиксом Z (секундная точность)."""
    if value is None:
        return None
    dt = parse_iso(value)
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch(value: Any) -> float | None:
    dt = parse_iso(value)
    return dt.timestamp() if dt is not None else None


def finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) \
        and math.isfinite(float(value))


def num(value: Any) -> float | None:
    return float(value) if finite(value) else None


def tf_seconds(tf: str | None, default: int = 900) -> int:
    return TF_SECONDS.get(str(tf or "").lower(), default)


def compute_known_at(bar_time: Any, tf: str | None, latency_s: int = DEFAULT_LATENCY_S) -> str | None:
    """known_at = close бара (bar_time + tf) + latency."""
    ts = epoch(bar_time)
    if ts is None:
        return None
    return iso_utc(ts + tf_seconds(tf) + max(0, int(latency_s)))


def compute_expires_at(bar_time: Any, tf: str | None, window_bars: int) -> str | None:
    """expires_at = close бара + window_bars * tf."""
    ts = epoch(bar_time)
    if ts is None:
        return None
    return iso_utc(ts + tf_seconds(tf) + int(window_bars or 0) * tf_seconds(tf))


def make_signal_id(known_at: Any, symbol: str, rule_id: str, tf: str | None = None) -> str:
    dt = parse_iso(known_at)
    stamp = dt.strftime("%Y%m%dT%H%M%SZ") if dt else "unknown"
    suffix = f"{rule_id}_{tf}" if tf else str(rule_id)
    return f"sig_{stamp}_{str(symbol or '').upper()}_{suffix}"


@dataclass
class Outcome:
    exit_price: float | None = None
    exit_at_utc: str | None = None
    r: float | None = None
    mfe_r: float | None = None
    mae_r: float | None = None
    bars_to_target: int | None = None
    reason: str | None = None
    gross_r: float | None = None
    cost_r: float | None = None
    costs_measured: bool | None = None
    costs_source: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Any) -> "Outcome | None":
        if not isinstance(raw, dict):
            return None
        fields = {f for f in cls.__dataclass_fields__}
        return cls(**{k: raw.get(k) for k in fields if k in raw})


@dataclass
class Signal:
    id: str
    created_at_utc: str | None = None
    known_at_utc: str | None = None
    expires_at_utc: str | None = None
    window_bars: int | None = None
    tf: str | None = None
    symbol: str | None = None
    direction: str | None = None
    rule_id: str | None = None
    rule_version: str | None = None
    setup_name: str | None = None
    status: str = "watching"
    entry: dict = field(default_factory=dict)
    invalidation: dict = field(default_factory=dict)
    targets: list = field(default_factory=list)
    rr: float | None = None
    rationale: dict = field(default_factory=dict)
    stats: dict | None = None
    context: dict | None = None
    outcome: dict | None = None
    source: str | None = None
    rulebook_status: str | None = None
    # внутренние поля (не ломают контракт, помогают грейдеру/сортировке)
    bar_time: int | None = None
    strategy_version: str | None = None
    strength: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Any) -> "Signal":
        data = raw if isinstance(raw, dict) else {}
        fields = set(cls.__dataclass_fields__)
        return cls(**{k: data.get(k) for k in fields if k in data and k != "id"},
                   id=str(data.get("id") or ""))


@dataclass
class Rule:
    id: str
    version: str = "1"
    name: str = ""
    hypothesis: str = ""
    mechanism: str = ""
    conditions: str = ""
    target_rule: str = ""
    invalidation_rule: str = ""
    window_bars: int | None = None
    tf: str | None = None
    status: str = "probation"
    stats: dict = field(default_factory=dict)
    updated_at_utc: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Stats:
    n: int = 0
    hit_rate: float | None = None
    hit_rate_ci: list | None = None
    oos_n: int = 0
    oos_hit_rate: float | None = None
    avg_r: float | None = None
    avg_time_to_target_bars: float | None = None
    false_rate: float | None = None
    max_losing_streak: int = 0
    verdict: str = "insufficient"
    caveat: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


CONTRACT_SIGNAL_KEYS = (
    "id", "created_at_utc", "known_at_utc", "expires_at_utc", "window_bars", "tf",
    "symbol", "direction", "rule_id", "rule_version", "setup_name", "status",
    "entry", "invalidation", "targets", "rr", "rationale", "stats", "context",
    "outcome", "source", "rulebook_status",
)


def normalize_signal(raw: dict) -> dict:
    """Гарантирует наличие всех контрактных ключей (отсутствующие -> None)."""
    data = dict(raw or {})
    for key in CONTRACT_SIGNAL_KEYS:
        data.setdefault(key, None)
    if data.get("entry") is None:
        data["entry"] = {"price": None, "zone": None}
    if data.get("invalidation") is None:
        data["invalidation"] = {"price": None, "reason": None}
    if data.get("targets") is None:
        data["targets"] = []
    if data.get("rationale") is None:
        data["rationale"] = {"facts": [], "mechanism": None,
                             "rule_summary": None, "invalidation_text": None}
    data["status"] = str(data.get("status") or "watching")
    data["symbol"] = str(data["symbol"]).upper() if data.get("symbol") else None
    return data
