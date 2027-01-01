"""settings.py — настройки desk: var/desk_settings.json (watchlist/risk/locale)."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from liquidity_desk.desk.models import all_symbols, is_known_symbol, symbol_meta

HERE = Path(__file__).resolve().parents[2]
DEFAULT_PATH = HERE / "var" / "desk_settings.json"
ENV_PATH = "LD_DESK_SETTINGS"
ALLOWED_TIMEFRAMES = ("1m", "5m", "15m", "30m", "1h", "4h", "1d", "1w")
ALLOWED_CHANNELS = ("telegram", "web", "email")
DEFAULT_RISK = {
    "risk_per_trade_pct": 0.5,
    "daily_loss_limit_pct": 2.0,
    "max_open_positions": 3,
}


def settings_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    env = os.environ.get(ENV_PATH, "").strip()
    return Path(env) if env else DEFAULT_PATH


def default_settings() -> dict:
    return {
        "watchlist": [symbol_meta(s["symbol"]) for s in all_symbols()],
        "timeframes": ["15m", "1h", "1d"],
        "alert_channels": ["telegram"],
        "locale": "ru",
        "risk": dict(DEFAULT_RISK),
    }


def _normalize_watchlist(raw: Any) -> list[dict]:
    out = []
    seen = set()
    if not isinstance(raw, list):
        return out
    for item in raw:
        if isinstance(item, str):
            sym = item.strip().upper()
        elif isinstance(item, dict):
            sym = str(item.get("symbol") or "").strip().upper()
        else:
            continue
        if not sym or sym in seen or not is_known_symbol(sym):
            continue
        seen.add(sym)
        out.append(symbol_meta(sym))
    return out


def normalize_settings(raw: Any) -> dict:
    base = default_settings()
    if not isinstance(raw, dict):
        return base
    if isinstance(raw.get("watchlist"), list):
        base["watchlist"] = _normalize_watchlist(raw["watchlist"])
    if isinstance(raw.get("timeframes"), list):
        tfs = [str(t).lower() for t in raw["timeframes"]
               if str(t).lower() in ALLOWED_TIMEFRAMES]
        if tfs:
            base["timeframes"] = list(dict.fromkeys(tfs))
    if isinstance(raw.get("alert_channels"), list):
        chans = [str(c).lower() for c in raw["alert_channels"]
                 if str(c).lower() in ALLOWED_CHANNELS]
        base["alert_channels"] = list(dict.fromkeys(chans))
    if isinstance(raw.get("locale"), str) and raw["locale"].strip():
        base["locale"] = raw["locale"].strip()
    if isinstance(raw.get("risk"), dict):
        for key in DEFAULT_RISK:
            if key in raw["risk"]:
                base["risk"][key] = raw["risk"][key]
    return base


def load_settings(path: str | Path | None = None) -> dict:
    p = settings_path(path)
    try:
        blob = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        blob = None
    return normalize_settings(blob)


def public_settings(path: str | Path | None = None) -> dict:
    data = load_settings(path)
    data["available_symbols"] = all_symbols()
    return data


def _validate_partial(partial: Any) -> tuple[dict, list[str]]:
    errors: list[str] = []
    if not isinstance(partial, dict):
        return {}, ["body must be a JSON object"]
    clean: dict = {}
    if "watchlist" in partial:
        raw = partial["watchlist"]
        if not isinstance(raw, list):
            errors.append("watchlist must be a list")
        else:
            for item in raw:
                sym = item.strip().upper() if isinstance(item, str) else (
                    str(item.get("symbol") or "").strip().upper()
                    if isinstance(item, dict) else "")
                if not sym:
                    errors.append("watchlist item must have symbol")
                elif not is_known_symbol(sym):
                    errors.append(f"unknown symbol: {sym}")
            if not errors:
                clean["watchlist"] = _normalize_watchlist(raw)
    if "timeframes" in partial:
        raw = partial["timeframes"]
        if not isinstance(raw, list):
            errors.append("timeframes must be a list")
        else:
            bad = [str(t) for t in raw if str(t).lower() not in ALLOWED_TIMEFRAMES]
            if bad:
                errors.append(f"unsupported timeframes: {', '.join(bad)}")
            else:
                clean["timeframes"] = list(dict.fromkeys(str(t).lower() for t in raw))
    if "alert_channels" in partial:
        raw = partial["alert_channels"]
        if not isinstance(raw, list):
            errors.append("alert_channels must be a list")
        else:
            bad = [str(c) for c in raw if str(c).lower() not in ALLOWED_CHANNELS]
            if bad:
                errors.append(f"unsupported alert channels: {', '.join(bad)}")
            else:
                clean["alert_channels"] = list(dict.fromkeys(str(c).lower() for c in raw))
    if "locale" in partial:
        raw = partial["locale"]
        if not isinstance(raw, str) or not raw.strip():
            errors.append("locale must be a non-empty string")
        else:
            clean["locale"] = raw.strip()
    if "risk" in partial:
        raw = partial["risk"]
        if not isinstance(raw, dict):
            errors.append("risk must be an object")
        else:
            risk_clean = {}
            if "risk_per_trade_pct" in raw:
                v = raw["risk_per_trade_pct"]
                if not isinstance(v, (int, float)) or isinstance(v, bool) \
                        or not (0 < float(v) <= 10):
                    errors.append("risk_per_trade_pct must be in (0, 10]")
                else:
                    risk_clean["risk_per_trade_pct"] = float(v)
            if "daily_loss_limit_pct" in raw:
                v = raw["daily_loss_limit_pct"]
                if not isinstance(v, (int, float)) or isinstance(v, bool) \
                        or not (0 < float(v) <= 100):
                    errors.append("daily_loss_limit_pct must be in (0, 100]")
                else:
                    risk_clean["daily_loss_limit_pct"] = float(v)
            if "max_open_positions" in raw:
                v = raw["max_open_positions"]
                if not isinstance(v, int) or isinstance(v, bool) or not (1 <= v <= 50):
                    errors.append("max_open_positions must be an integer in [1, 50]")
                else:
                    risk_clean["max_open_positions"] = int(v)
            if risk_clean:
                clean["risk"] = risk_clean
    return clean, errors


def save_settings(partial: Any, path: str | Path | None = None) -> tuple[dict | None, list[str]]:
    clean, errors = _validate_partial(partial)
    if errors:
        return None, errors
    p = settings_path(path)
    current = load_settings(p)
    for key in ("watchlist", "timeframes", "alert_channels", "locale"):
        if key in clean:
            current[key] = clean[key]
    if "risk" in clean:
        current["risk"].update(clean["risk"])
    normalized = normalize_settings(current)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, p)
    except OSError as exc:
        return None, [f"cannot save settings: {exc}"]
    normalized["available_symbols"] = all_symbols()
    return normalized, []
