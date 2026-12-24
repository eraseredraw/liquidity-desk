"""risk_guard.py — risk guard for bot execution.

Reads risk_guard.json, checks:
  - weekly drawdown limit
  - correlation with existing positions
  - ATR pause (volatility spike)
  - max concurrent positions
  - entry score minimum
"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parents[2]
RISK_FILE = HERE / "config" / "risk_guard.json"
POSITIONS_FILE = HERE / "var" / "positions.json"
JOURNAL_FILE = HERE / "var" / "journal.json"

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
    except Exception:
        pass  # gates unavailable: keep legacy permissive behaviour
    return {"holdout_ok": True, "veto": False, "reason": ""}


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
                    check_holdout: bool = True) -> dict:
    """E5 risk guard wrapper: holdout + vetoes + sizing cap (additive).

    Vetoes: weekly DD <= max_week_dd_r (-5R), ATR >= atr_pause_limit (2.5x),
    concurrent positions >= max_concurrent (2), pairwise |corr| > 0.7,
    and the 2% hard cap applied via sizing.clamp_risk / Kelly cap.
    """
    import liquidity_desk.core.sizing as sizing

    rules = {**DEFAULT, **(rules or load_rules())}
    sym = str(symbol).upper()
    base = {
        "symbol": sym, "side": side, "veto": False, "reason": "",
        "holdout_ok": True, "risk_pct": 0.0, "lots": None,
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
                         if not isinstance(p, dict) or p.get("status", "open") == "open")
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
    return base
