"""venue_specs.py — optional, opt-in venue/instrument specification layer.

No venue specifications are built into the repository: Alpari and other brokers
remain future candidates, and no broker execution exists in this codebase.
Therefore the default state is *incomplete* and conservative:

* ``load_specs()`` with no ``LD_VENUE_SPECS`` file returns an empty registry;
* ``get_spec(symbol)`` always returns a record with ``complete=False``,
  ``measured=False``, ``source="unavailable"``, and conservative defaults
  (minimum lot 0.01, lot step 0.01, leverage 1, no liquidation buffer);
* any malformed or partial operator-supplied spec is rejected loudly on load
  (``ValueError``) or marked incomplete — never silently filled with invented
  broker values.

A validated complete spec may be passed explicitly to ``sizing.size_trade``
via ``venue_spec=``; an incomplete spec then fails closed. Existing callers
that do not pass ``venue_spec`` keep the exact legacy behaviour.
"""

from __future__ import annotations

import json
import math
import os
import threading
from pathlib import Path

from liquidity_desk.core.symbols import SYMBOL_SPECS

HERE = Path(__file__).resolve().parents[2]
VENUE_SPECS_ENV = "LD_VENUE_SPECS"

# A spec is authoritative only when every field is present, finite and positive
# (or an explicit allowed enum value). Missing fields never get estimated.
REQUIRED_NUMERIC = (
    "contract_size", "min_lot", "lot_step", "tick_size", "tick_value",
    "max_lot", "leverage", "commission_per_lot", "spread_price",
    "margin_rate", "liquidation_buffer_pct",
)
REQUIRED_ENUM = {
    "margin_mode": ("isolated", "cross"),
    "margin_currency": ("USD", "EUR", "GBP", "JPY", "CHF", "AUD", "BTC", "USDT"),
}
OPTIONAL_NUMERIC = (
    "swap_long", "swap_short", "funding_rate", "maintenance_margin_rate",
)
MAX_LEVERAGE = 500.0
MAX_LIQUIDATION_BUFFER_PCT = 90.0

_LOCK = threading.Lock()
_CACHE: tuple[str, float, dict] | None = None


def _finite_positive(value) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value)) and float(value) > 0


def _finite_nonneg(value) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value)) and float(value) >= 0


def conservative_spec(symbol: str, *, reason: str = "spec_unavailable") -> dict:
    """Conservative non-authoritative placeholder; never used for live sizing."""
    return {
        "symbol": str(symbol).upper(),
        "venue": None,
        "complete": False,
        "measured": False,
        "source": "unavailable",
        "reason": reason,
        # Conservative defaults (not broker claims):
        "min_lot": 0.01,
        "lot_step": 0.01,
        "max_lot": 0.01,
        "leverage": 1.0,
        "margin_rate": 1.0,
        "commission_per_lot": 0.0,
        "spread_price": 0.0,
        "liquidation_buffer_pct": 0.0,
        "margin_mode": "isolated",
        "trading_hours": None,
        "contract_size": None,
        "tick_size": None,
        "tick_value": None,
        "swap_long": None,
        "swap_short": None,
        "funding_rate": None,
        "costs_measured": False,
    }


def validate_spec_file(data: dict) -> tuple[bool, list[str]]:
    """Validate an operator-supplied venue spec document, fail loudly on errors.

    Expected schema::

        {"_meta": {"source": "broker csv export", "measured": true,
                   "exported_at": "2026-12-26T00:00:00Z"},
         "symbols": {"EURUSD": {"venue": "...", "contract_size": 100000, ...}}}

    Unknown symbols are ignored. Each supplied symbol must be complete —
    partial entries are rejected rather than treated as authoritative.
    """
    errors: list[str] = []
    if not isinstance(data, dict):
        return False, ["root must be an object"]
    meta = data.get("_meta")
    if not isinstance(meta, dict):
        errors.append("_meta must be an object")
    else:
        source = meta.get("source")
        if not isinstance(source, str) or not source.strip():
            errors.append("_meta.source is required (real data provenance)")
        if meta.get("measured") is not True:
            errors.append("_meta.measured must be true")
    symbols = data.get("symbols")
    if not isinstance(symbols, dict) or not symbols:
        errors.append("symbols must be a non-empty object")
        return False, errors
    for sym, spec in symbols.items():
        if sym not in SYMBOL_SPECS:
            continue
        if not isinstance(spec, dict):
            errors.append(f"{sym}: spec must be an object")
            continue
        venue = spec.get("venue")
        if not isinstance(venue, str) or not venue.strip():
            errors.append(f"{sym}: venue is required")
        for key in REQUIRED_NUMERIC:
            if not _finite_positive(spec.get(key)):
                errors.append(f"{sym}: {key} must be finite and > 0")
        for key, allowed in REQUIRED_ENUM.items():
            if spec.get(key) not in allowed:
                errors.append(f"{sym}: {key} must be one of {allowed}")
        for key in OPTIONAL_NUMERIC:
            if key in spec and spec[key] is not None and not _finite_nonneg(spec[key]):
                errors.append(f"{sym}: {key} must be finite and >= 0")
        if _finite_positive(spec.get("leverage")) and float(spec["leverage"]) > MAX_LEVERAGE:
            errors.append(f"{sym}: leverage exceeds conservative cap {MAX_LEVERAGE}")
        if (_finite_positive(spec.get("liquidation_buffer_pct"))
                and float(spec["liquidation_buffer_pct"]) > MAX_LIQUIDATION_BUFFER_PCT):
            errors.append(f"{sym}: liquidation_buffer_pct exceeds {MAX_LIQUIDATION_BUFFER_PCT}")
        if (_finite_positive(spec.get("min_lot")) and _finite_positive(spec.get("max_lot"))
                and float(spec["min_lot"]) > float(spec["max_lot"])):
            errors.append(f"{sym}: min_lot > max_lot")
        if (_finite_positive(spec.get("lot_step")) and _finite_positive(spec.get("min_lot"))
                and float(spec["lot_step"]) > float(spec["min_lot"])):
            errors.append(f"{sym}: lot_step > min_lot")
        if "trading_hours" in spec and not isinstance(spec["trading_hours"], (str, dict)):
            errors.append(f"{sym}: trading_hours must be string or object")
    return not errors, errors


def load_specs(path: Path | str | None = None, *, force: bool = False) -> dict:
    """Load validated venue specs; no file means empty authoritative registry."""
    global _CACHE
    env_path = str(path) if path is not None else os.environ.get(VENUE_SPECS_ENV, "").strip()
    if not env_path:
        return {}
    target = Path(env_path).expanduser()
    with _LOCK:
        try:
            stat = target.stat()
        except OSError as exc:
            raise ValueError(f"{VENUE_SPECS_ENV}: файл недоступен: {exc}") from exc
        if (not force and _CACHE is not None and _CACHE[0] == str(target)
                and _CACHE[1] == stat.st_mtime):
            return _CACHE[2]
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"{VENUE_SPECS_ENV}: невалидный JSON: {exc}") from exc
        ok, errors = validate_spec_file(data)
        if not ok:
            raise ValueError(f"{VENUE_SPECS_ENV}: spec отклонён: " + "; ".join(errors))
        result = {}
        for sym, raw in (data.get("symbols") or {}).items():
            if sym not in SYMBOL_SPECS:
                continue
            spec = dict(raw)
            spec["symbol"] = sym
            spec["complete"] = True
            spec["measured"] = True
            spec["source"] = data["_meta"]["source"]
            spec["exported_at"] = data["_meta"].get("exported_at")
            spec["costs_measured"] = bool(data["_meta"].get("costs_measured", False))
            result[sym] = spec
        _CACHE = (str(target), stat.st_mtime, result)
        return result


def get_spec(symbol: str, *, venue: str | None = None,
             path: Path | str | None = None) -> dict:
    """Return the authoritative spec for ``symbol`` or a conservative fallback."""
    sym = str(symbol).upper()
    try:
        specs = load_specs(path)
    except ValueError as exc:
        return conservative_spec(sym, reason=str(exc))
    spec = specs.get(sym)
    if spec is None:
        return conservative_spec(sym)
    if venue is not None and spec.get("venue") != venue:
        return conservative_spec(sym, reason=f"venue_mismatch:{spec.get('venue')}")
    return dict(spec)


def align_lots(lots: float, spec: dict) -> tuple[float | None, str]:
    """Round lots down to the spec lot step; veto if below min or above max."""
    if not spec.get("complete"):
        return None, "incomplete_venue_spec"
    try:
        value = float(lots)
        step = float(spec["lot_step"])
        min_lot = float(spec["min_lot"])
        max_lot = float(spec["max_lot"])
    except (KeyError, TypeError, ValueError):
        return None, "invalid_venue_spec"
    if (not all(map(math.isfinite, (value, step, min_lot, max_lot)))
            or value <= 0 or step <= 0 or min_lot <= 0 or max_lot <= 0
            or min_lot > max_lot):
        return None, "invalid_venue_spec"
    if value < min_lot:
        return None, "below_min_lot"
    steps = math.floor((value / step) + 1e-9)
    aligned = round(steps * step, 8)
    if aligned < min_lot - 1e-9:
        return None, "below_min_lot"
    if aligned > max_lot + 1e-9:
        aligned = round(math.floor(max_lot / step + 1e-9) * step, 8)
    return aligned, ""


def check_spec_risk(spec: dict, *, lots: float, price: float,
                    quote_to_usd: float, equity: float,
                    max_margin_pct: float = 50.0) -> dict:
    """Conservative margin / liquidation-buffer check; fails closed if incomplete.

    This is additive diagnostic support for the authoritative Risk Engine.
    It never relaxes an existing veto.
    """
    if not spec.get("complete"):
        return {"ok": False, "reason": "incomplete_venue_spec", "complete": False,
                "required_margin_usd": None, "liquidation_buffer_usd": None}
    try:
        lot = float(lots)
        px = float(price)
        q2usd = float(quote_to_usd)
        eq = float(equity)
        contract = float(spec["contract_size"])
        margin_rate = float(spec["margin_rate"])
        buffer_pct = float(spec["liquidation_buffer_pct"])
    except (KeyError, TypeError, ValueError):
        return {"ok": False, "reason": "invalid_venue_spec", "complete": True,
                "required_margin_usd": None, "liquidation_buffer_usd": None}
    if not all(map(math.isfinite, (lot, px, q2usd, eq, contract, margin_rate, buffer_pct))):
        return {"ok": False, "reason": "invalid_venue_spec", "complete": True,
                "required_margin_usd": None, "liquidation_buffer_usd": None}
    if min(lot, px, q2usd, eq, contract, margin_rate) <= 0 or buffer_pct < 0:
        return {"ok": False, "reason": "invalid_venue_spec", "complete": True,
                "required_margin_usd": None, "liquidation_buffer_usd": None}
    notional_usd = lot * contract * px * q2usd
    required = notional_usd * margin_rate
    buffer = required * buffer_pct / 100.0
    cap = eq * max_margin_pct / 100.0
    reasons = []
    if required + buffer > cap:
        reasons.append("margin_exceeds_cap")
    if buffer >= eq:
        reasons.append("liquidation_buffer_exceeds_equity")
    return {
        "ok": not reasons,
        "reason": ";".join(reasons),
        "complete": True,
        "notional_usd": round(notional_usd, 2),
        "required_margin_usd": round(required, 2),
        "liquidation_buffer_usd": round(buffer, 2),
        "margin_cap_usd": round(cap, 2),
        "measured": bool(spec.get("measured", False)),
        "source": spec.get("source"),
    }


def summary() -> dict:
    """Read-only status for terminal/research diagnostics."""
    try:
        specs = load_specs()
    except ValueError as exc:
        return {"loaded": False, "error": str(exc), "authoritative_symbols": [],
                "measured": False, "incomplete_is_conservative": True}
    return {
        "loaded": bool(specs),
        "authoritative_symbols": sorted(specs),
        "measured": bool(specs),
        "source_env": VENUE_SPECS_ENV,
        "incomplete_is_conservative": True,
        "no_builtin_broker_specs": True,
    }
