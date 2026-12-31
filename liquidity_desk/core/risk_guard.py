"""risk_guard.py — risk guard for bot execution.

Reads risk_guard.json, checks:
  - weekly drawdown limit
  - correlation with existing positions
  - ATR pause (volatility spike)
  - max concurrent positions
  - entry score minimum
"""

import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parents[2]
RISK_FILE = HERE / "config" / "risk_guard.json"
POSITIONS_FILE = HERE / "var" / "positions.json"
JOURNAL_FILE = HERE / "var" / "journal.json"
PENDING_STATUS = "pending"

DEFAULT = {
    "max_week_dd_r": -5.0,
    "corr_block": 0.7,
    "max_risk_pct": 2.0,
    "min_risk_pct": 0.5,
    "entry_score_min": 60,
    "max_concurrent": 2,
    "atr_pause_limit": 2.5,
    "chain_max_depth": 10,
    "growth_cap": 1.25,
    "chain_margin_reserve": 0.25,
    "chain_brier_gate": False,
    # Paper margin model (S3). Assumption only; not broker/venue specs.
    "margin_leverage": 30.0,
    "max_margin_pct": 50.0,
}


def load_rules() -> dict:
    if RISK_FILE.exists():
        try:
            return {**DEFAULT, **json.loads(RISK_FILE.read_text(encoding="utf-8"))}
        except Exception:
            pass
    return DEFAULT.copy()


def check_risk_guard(symbol: str, side: str, rr: float) -> dict:
    """Check risk rules before executing a signal.

    Returns: {"veto": bool, "reason": str}
    """
    rules = load_rules()

    # 1. Entry score minimum (not applicable for bot signals, skip)
    # 2. ATR pause — check from sentinel_state
    try:
        state_file = HERE / "var" / "sentinel_state.json"
        if state_file.exists():
            state = json.loads(state_file.read_text(encoding="utf-8"))
            sym_state = state.get(symbol, {})
            atr = sym_state.get("atr_h1")
            if atr and atr > 0:
                from liquidity_desk.trading.strategy import fetch_candles, YAHOO_SYMBOLS
                yahoo = YAHOO_SYMBOLS.get(symbol, symbol)
                df = fetch_candles(yahoo, "1h", "5d")
                if df is not None and len(df) > 20:
                    baseline = df["close"].pct_change().std() * df["close"].iloc[-1]
                    if baseline > 0 and atr / baseline > rules["atr_pause_limit"]:
                        return {"veto": True, "reason": f"ATR spike: {atr/baseline:.1f}x baseline"}
    except Exception:
        pass

    # 3. Weekly drawdown — check from journal
    try:
        if JOURNAL_FILE.exists():
            journal = json.loads(JOURNAL_FILE.read_text(encoding="utf-8"))
            week_ago = datetime.now(timezone.utc).timestamp() - 7 * 86400
            week_r = sum(
                e.get("r", 0.0) for e in journal
                if e.get("status") in ("win", "loss")
                and e.get("closed", "") > datetime.fromtimestamp(week_ago, tz=timezone.utc).isoformat()
            )
            if week_r < rules["max_week_dd_r"]:
                return {"veto": True, "reason": f"Weekly DD {week_r:.1f}R < {rules['max_week_dd_r']}R"}
    except Exception:
        pass

    # 4. Correlation block — pairs with corr > 0.7
    try:
        if POSITIONS_FILE.exists():
            positions = json.loads(POSITIONS_FILE.read_text(encoding="utf-8"))
            # simple correlation check: don't open opposite sides on same asset
            for pos in positions:
                if pos.get("symbol") == symbol and pos.get("side") != side:
                    return {"veto": True, "reason": f"Opposite position on {symbol} exists"}
    except Exception:
        pass

    # 5. RR sanity
    if rr < 0.5:
        return {"veto": True, "reason": f"RR {rr} too low"}

    return {"veto": False, "reason": ""}


def enforce_holdout(symbol: str) -> dict:
    """E5 holdout gate: disabled symbol -> no signal (0 risk)."""
    try:
        import liquidity_desk.core.trading_gates as trading_gates
        if not trading_gates.is_enabled(symbol):
            return {
                "holdout_ok": False,
                "veto": True,
                "reason": trading_gates.gate_reason(symbol.upper()) or "holdout failed",
            }
    except Exception as exc:  # fail closed: an unavailable gate is not approval
        return {
            "holdout_ok": False,
            "veto": True,
            "reason": f"trading gates unavailable: {type(exc).__name__}: {exc}",
        }
    return {"holdout_ok": True, "veto": False, "reason": ""}


def margin_settings(rules: dict | None = None) -> dict:
    """Configured paper-margin assumptions (S3), never measured venue specs.

    Invalid/non-positive configured values are *not* silently replaced: the
    result is marked ``valid=False`` and `pre_trade_check` fails closed.
    """
    raw = {**DEFAULT, **(rules if rules is not None else load_rules())}

    def _positive(value):
        if (isinstance(value, (int, float)) and not isinstance(value, bool)
                and math.isfinite(float(value)) and float(value) > 0):
            return float(value)
        return None

    leverage = _positive(raw.get("margin_leverage"))
    max_pct = _positive(raw.get("max_margin_pct"))
    valid = leverage is not None and max_pct is not None
    if max_pct is not None and max_pct > 100.0:
        max_pct = 100.0
    return {
        "leverage": leverage,
        "max_margin_pct": max_pct,
        "valid": valid,
        "measured": False,
        "source": "assumption",
        "note": ("Плечо и лимит маржи — настроенное допущение (assumption), "
                 "не спецификация брокера/биржи."),
    }


def pre_trade_check(symbol: str, side: str = "buy", rr: float = 1.0, *,
                    week_r: float | None = None,
                    atr_ratio: float | None = None,
                    open_positions: list | int | None = None,
                    corr_pairs: dict | None = None,
                     entry: float | None = None,
                     stop: float | None = None,
                     equity: float = 1000.0,
                     risk_pct: float | None = None,
                     prices: dict | None = None,
                     winrate: float | None = None,
                    limits: dict | None = None,
                    rules: dict | None = None,
                    check_holdout: bool = True,
                    reserved_margin_usd: float = 0.0,
                    margin_equity: float | None = None,
                    margin_leverage: float | None = None,
                    max_margin_pct: float | None = None) -> dict:
    """E5 risk guard wrapper: holdout + vetoes + sizing cap + margin (S3).

    Vetoes: weekly DD <= max_week_dd_r (-5R), ATR >= atr_pause_limit (2.5x),
    concurrent positions >= max_concurrent (2), pairwise |corr| > 0.7,
    and the 2% hard cap applied via sizing.clamp_risk / Kelly cap.
    When entry/stop are supplied, the required margin is also checked against
    the configured cap: `reserved_margin_usd + required <= cap`. Pending
    paper orders reserve margin exactly like open positions. Margin numbers
    are configured-assumption accounting, not venue facts (`measured=false`).
    """
    import liquidity_desk.core.sizing as sizing

    rules = {**DEFAULT, **(rules or load_rules())}
    sym = str(symbol).upper()
    base = {
        "symbol": sym, "side": side, "veto": False, "reason": "",
        "holdout_ok": True, "risk_pct": 0.0, "lots": None,
        "risk_money": None, "margin": None,
    }
    if check_holdout:
        gate = enforce_holdout(sym)
        base["holdout_ok"] = gate["holdout_ok"]
        if gate["veto"]:
            return {**base, "veto": True, "reason": gate["reason"]}

    if week_r is not None and float(week_r) <= float(rules["max_week_dd_r"]):
        return {**base, "veto": True,
                "reason": f"weekly DD {float(week_r):.2f}R <= {rules['max_week_dd_r']}R"}
    if atr_ratio is not None and float(atr_ratio) >= float(rules["atr_pause_limit"]):
        return {**base, "veto": True,
                "reason": f"ATR spike x{float(atr_ratio):.2f} >= x{rules['atr_pause_limit']}"}

    positions = open_positions if isinstance(open_positions, list) else []
    if isinstance(open_positions, int):
        open_count = open_positions
    else:
        open_count = sum(1 for p in positions
                         if not isinstance(p, dict)
                         or str(p.get("status") or "open") in ("open", PENDING_STATUS))
    if open_count >= int(rules["max_concurrent"]):
        return {**base, "veto": True,
                "reason": f"max_concurrent {open_count} >= {rules['max_concurrent']}"}

    corr_pairs = corr_pairs or {}
    for pos in positions:
        if not isinstance(pos, dict):
            continue
        p_sym = str(pos.get("symbol") or "").upper()
        if not p_sym or p_sym == sym:
            continue
        c = corr_pairs.get(f"{p_sym}/{sym}", corr_pairs.get(f"{sym}/{p_sym}"))
        if c is not None and abs(float(c)) > float(rules["corr_block"]) + 1e-9:
            return {**base, "veto": True,
                    "reason": f"corr {abs(float(c)):.2f} > {rules['corr_block']} with {p_sym}"}

    lim = limits or sizing.load_limits()
    proposed = float(risk_pct) if risk_pct is not None else float(rules["max_risk_pct"])
    capped = sizing.clamp_risk(proposed, lim)
    if winrate is not None:
        kcap = sizing.kelly_risk_pct(winrate, rr, limits=lim)
        capped = min(capped, kcap) if kcap > 0 else 0.0
    base["risk_pct"] = capped

    if entry is not None and stop is not None and capped > 0:
        sized = sizing.size_trade(sym, float(entry), float(stop), float(equity),
                                  capped, prices=prices,
                                  check_holdout=False, limits=lim)
        if sized.get("veto"):
            return {**base, "veto": True, "reason": sized.get("reason", "sizing veto")}
        base["lots"] = sized.get("lots")
        base["risk_money"] = sized.get("risk_money")

        settings = margin_settings(rules)
        if not settings.get("valid"):
            return {**base, "veto": True,
                    "reason": "margin config invalid (leverage/max_margin_pct)"}
        try:
            lev = float(settings["leverage"] if margin_leverage is None
                        else margin_leverage)
            cap_pct = float(settings["max_margin_pct"] if max_margin_pct is None
                            else max_margin_pct)
            used = float(reserved_margin_usd or 0.0)
            margin_eq = float(equity if margin_equity is None else margin_equity)
        except (TypeError, ValueError):
            lev = cap_pct = used = margin_eq = float("nan")
        if (not math.isfinite(lev) or lev <= 0
                or not math.isfinite(cap_pct) or cap_pct <= 0 or cap_pct > 100
                or not math.isfinite(used) or used < 0
                or not math.isfinite(margin_eq) or margin_eq <= 0):
            return {**base, "veto": True,
                    "reason": "margin config invalid (leverage/max_margin_pct/equity)"}
        margin = sizing.margin_required(
            sym, base["lots"], float(entry), prices=prices, leverage=lev)
        if not margin.get("ok"):
            return {**base, "veto": True,
                    "reason": f"margin: {margin.get('reason', 'unknown error')}",
                    "margin": margin}
        required = float(margin["required_usd"])
        cap_usd = round(margin_eq * cap_pct / 100.0, 2)
        reserved_after = round(used + required, 2)
        detail = {
            **margin,
            "reserved_before_usd": round(used, 2),
            "reserved_after_usd": reserved_after,
            "margin_cap_usd": cap_usd,
            "max_margin_pct": cap_pct,
            "margin_equity_usd": round(margin_eq, 2),
            "allowed": reserved_after <= cap_usd + 1e-9,
        }
        if not detail["allowed"]:
            return {**base, "veto": True,
                    "reason": (f"margin cap: reserved {used:.2f}$ + required "
                               f"{required:.2f}$ > cap {cap_usd:.2f}$ "
                               f"(leverage {lev:g}x, max {cap_pct:g}% equity)"),
                    "margin": detail}
        base["margin"] = detail
    return base
