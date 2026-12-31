# -*- coding: utf-8 -*-
"""d1_breakout.py — daily Donchian breakout candidate for chart entries and Telegram.

Rules are deliberately simple and causal: on the last CLOSED daily bar, a close
above the prior 20-day high is long; a close below the prior 20-day low is
short. Entry is the signal close (the next daily open is the research fill),
stop is 2×ATR(14), target is 4R, max hold 20 trading days.

Research snapshot (10 symbols, Yahoo D1 10y, next-open/stop-first, costs from
``core.costs.cost_r`` as assumption, measured=false):
  train 2017-2022: 518 trades, avg +0.036R, PF 1.067
  OOS   2023-2026: 351 trades, avg +0.091R, PF 1.181, WR 43.6%, 7/10 symbols >0
  3× costs: OOS avg +0.039R; yearly OOS 2023 +0.114R, 2024 +0.065R,
  2025 -0.004R, 2026 +0.179R.
This is a candidate with positive out-of-sample expectancy in this sample,
not a guarantee, not measured costs, and not an executed order.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import time
from pathlib import Path

import pandas as pd

from liquidity_desk.trading import telegram_alert

HERE = Path(__file__).resolve().parents[2]
SIGNALS_PATH = HERE / "var" / "d1_signals.json"
ALERTS_STATE = HERE / "var" / "d1_alerts_state.json"
OUTBOX = HERE / "var" / "alerts" / "outbox.log"

DEFAULTS = {
    "lookback": 20,
    "atr_period": 14,
    "stop_atr": 2.0,
    "target_r": 4.0,
    "max_hold": 20,
}
STRATEGY_ID = "d1_breakout"


def _atr(df: pd.DataFrame, period: int) -> pd.Series:
    high, low, close = df["high"], df["low"], df["close"]
    tr = pd.concat(
        [high - low, (high - close.shift()).abs(), (low - close.shift()).abs()],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False).mean()


def closed_daily(df: pd.DataFrame, now: dt.datetime | None = None) -> pd.DataFrame:
    """Drop the currently forming UTC daily bar so a signal uses closed data only."""
    if df is None or len(df) == 0:
        return df
    now = now or dt.datetime.now(dt.timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=dt.timezone.utc)
    last = df.index[-1]
    if getattr(last, "tzinfo", None) is None:
        last = last.replace(tzinfo=dt.timezone.utc)
    else:
        last = last.astimezone(dt.timezone.utc)
    if last.date() >= now.astimezone(dt.timezone.utc).date():
        return df.iloc[:-1]
    return df


def compute_signal(
    df: pd.DataFrame,
    symbol: str,
    *,
    lookback: int = DEFAULTS["lookback"],
    atr_period: int = DEFAULTS["atr_period"],
    stop_atr: float = DEFAULTS["stop_atr"],
    target_r: float = DEFAULTS["target_r"],
    now: dt.datetime | None = None,
) -> dict | None:
    """Return a long/short signal from the last closed daily bar, or None."""
    bars = closed_daily(df, now=now)
    need = max(int(lookback), int(atr_period)) + 2
    if bars is None or len(bars) < need:
        return None
    close = float(bars["close"].iloc[-1])
    prior_high = float(bars["high"].shift(1).rolling(int(lookback)).max().iloc[-1])
    prior_low = float(bars["low"].shift(1).rolling(int(lookback)).min().iloc[-1])
    atr = float(_atr(bars, int(atr_period)).iloc[-1])
    if not all(math.isfinite(v) and v > 0 for v in (close, prior_high, prior_low, atr)):
        return None
    if close > prior_high:
        side = 1
    elif close < prior_low:
        side = -1
    else:
        return None
    stop = close - side * float(stop_atr) * atr
    risk = abs(close - stop)
    if risk <= 0:
        return None
    target = close + side * float(target_r) * risk
    bar_ts = bars.index[-1]
    if getattr(bar_ts, "tzinfo", None) is None:
        bar_ts = bar_ts.replace(tzinfo=dt.timezone.utc)
    bar_time = int(bar_ts.timestamp())
    now = now or dt.datetime.now(dt.timezone.utc)
    volume_ratio = None
    try:
        if "volume" in bars.columns:
            prev_vol = float(bars["volume"].iloc[-21:-1].mean())
            last_vol = float(bars["volume"].iloc[-1])
            if prev_vol > 0 and math.isfinite(last_vol):
                volume_ratio = round(last_vol / prev_vol, 3)
    except Exception:
        volume_ratio = None
    return {
        "dir": "buy" if side == 1 else "sell",
        "entry": round(close, 8),
        "sl": round(stop, 8),
        "tp": round(target, 8),
        "rr": round(float(target_r), 2),
        "strategy": STRATEGY_ID,
        "ts": now.astimezone(dt.timezone.utc).isoformat(),
        "symbol": symbol,
        "bar_time": bar_time,
        "timeframe": "1D",
        "atr": round(atr, 8),
        "kz_in": True,
        "kz_name": "D1",
        "is_crypto": symbol.upper() == "BTCUSD",
        "extra": {
            "bar_date": str(bar_ts.date()),
            "bar_close": close,
            "prior_high": round(prior_high, 8),
            "prior_low": round(prior_low, 8),
            "lookback": int(lookback),
            "stop_atr": float(stop_atr),
            "target_r": float(target_r),
            "max_hold": int(DEFAULTS["max_hold"]),
            "atr_pct": round(atr / close * 100.0, 3),
            "volume_ratio": volume_ratio,
            "basis": "D1 Donchian breakout",
        },
    }


def check(yahoo_symbol: str, sym: str, cfg: dict | None = None,
          _analysis: list | None = None) -> dict | None:
    """Registry-compatible wrapper (fetch D1 10y, use only closed bars)."""
    from liquidity_desk.trading.strategy import fetch_candles_yahoo

    cfg = cfg or {}
    try:
        df = fetch_candles_yahoo(yahoo_symbol, "1d", "10y")
    except Exception:
        return None
    return compute_signal(
        df,
        sym,
        lookback=int(cfg.get("lookback", DEFAULTS["lookback"])),
        atr_period=int(cfg.get("atr_period", DEFAULTS["atr_period"])),
        stop_atr=float(cfg.get("stop_atr", DEFAULTS["stop_atr"])),
        target_r=float(cfg.get("target_r", DEFAULTS["target_r"])),
    )


def scan(symbols: list[str] | None = None, fetcher=None,
         now: dt.datetime | None = None) -> list[dict]:
    """Scan symbols for a D1 breakout; network/parse errors are skipped per symbol."""
    from liquidity_desk.core.symbols import YAHOO_SYMBOLS
    from liquidity_desk.trading.strategy import fetch_candles_yahoo

    fetcher = fetcher or fetch_candles_yahoo
    symbols = symbols or list(YAHOO_SYMBOLS)
    out = []
    for sym in symbols:
        yahoo = YAHOO_SYMBOLS.get(sym, sym)
        try:
            df = fetcher(yahoo, "1d", "10y")
            sig = compute_signal(df, sym, now=now)
        except Exception:
            sig = None
        if sig:
            out.append(sig)
    return out


def _load_markers() -> list[dict]:
    try:
        data = json.loads(SIGNALS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []
    if isinstance(data, dict):
        data = data.get("signals") or []
    return data if isinstance(data, list) else []


def record_signal(sig: dict) -> dict:
    """Persist a signal as a chart marker; idempotent by symbol/bar/side."""
    sym = str(sig.get("symbol") or "")
    direction = "long" if sig.get("dir") == "buy" else "short"
    bar_time = int(sig.get("bar_time") or 0)
    marker_id = f"{sym}_{bar_time}_{direction}"
    marker = {
        "id": marker_id,
        "record_id": marker_id,
        "symbol": sym,
        "time": bar_time,
        "fired": True,
        "price": sig.get("entry"),
        "level": sig.get("entry"),
        "direction": direction,
        "marker_type": "rule",
        "basis": STRATEGY_ID,
        "status": "pending",
        "size_pct": None,
        "conviction": 4,
        "strategy": STRATEGY_ID,
        "entry": sig.get("entry"),
        "sl": sig.get("sl"),
        "tp": sig.get("tp"),
        "rr": sig.get("rr"),
        "bar_time": bar_time,
        "forecast_at": sig.get("ts"),
        "note": (
            f"D1 breakout {direction.upper()}: entry {sig.get('entry')} · "
            f"SL {sig.get('sl')} · TP {sig.get('tp')} · RR {sig.get('rr')} "
            "(research candidate, not an executed order)"
        ),
    }
    markers = _load_markers()
    if not any(m.get("id") == marker_id for m in markers):
        markers.append(marker)
        markers = markers[-500:]
        SIGNALS_PATH.parent.mkdir(parents=True, exist_ok=True)
        SIGNALS_PATH.write_text(
            json.dumps({"updated": dt.datetime.now(dt.timezone.utc).isoformat(),
                        "signals": markers}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return marker


def format_message(sig: dict) -> str:
    emoji = "🟢" if sig.get("dir") == "buy" else "🔴"
    side = "LONG" if sig.get("dir") == "buy" else "SHORT"
    return (
        f"{emoji} <b>D1 BREAKOUT {side} {sig.get('symbol')}</b>\n"
        f"Вход: <b>{sig.get('entry')}</b>\n"
        f"SL: {sig.get('sl')} | TP: {sig.get('tp')}\n"
        f"RR: {sig.get('rr')} · Donchian {sig.get('extra', {}).get('lookback', 20)} · 1D\n"
        f"<i>Research-кандидат, не исполненная сделка. Издержки — assumption.</i>"
    )


def _signal_id(sig: dict) -> str:
    direction = "long" if sig.get("dir") == "buy" else "short"
    return f"{sig.get('symbol')}_{int(sig.get('bar_time') or 0)}_{direction}"


def _load_alert_state() -> dict:
    try:
        data = json.loads(ALERTS_STATE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_alert_state(state: dict) -> None:
    ALERTS_STATE.parent.mkdir(parents=True, exist_ok=True)
    ALERTS_STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def notify(signals: list[dict], dry: bool = False, force: bool = False) -> list[dict]:
    """Send Telegram alerts once per signal id; dry-run writes to outbox."""
    state = _load_alert_state()
    sent_state = state.get("sent") if isinstance(state.get("sent"), dict) else {}
    results = []
    changed = False
    for sig in signals:
        mid = _signal_id(sig)
        if not force and mid in sent_state:
            results.append({"symbol": sig.get("symbol"), "sent": False, "skipped": "already_notified"})
            continue
        text = format_message(sig)
        if dry or not telegram_alert.configured():
            telegram_alert.dry_run(text)
            results.append({"symbol": sig.get("symbol"), "sent": False, "dry": True})
        else:
            ok = telegram_alert.send(text)
            if ok:
                sent_state[mid] = dt.datetime.now(dt.timezone.utc).isoformat()
                changed = True
            results.append({"symbol": sig.get("symbol"), "sent": bool(ok), "dry": False})
    if changed:
        state["sent"] = sent_state
        state["updated"] = dt.datetime.now(dt.timezone.utc).isoformat()
        _save_alert_state(state)
    return results


def run_once(symbols: list[str] | None = None, *, dry: bool = False,
             record: bool = True, notify_tg: bool = True, force: bool = False,
             agents: bool = True, fetcher=None,
             now: dt.datetime | None = None) -> dict:
    signals = scan(symbols=symbols, fetcher=fetcher, now=now)
    markers = [record_signal(s) for s in signals] if record else []
    sent = notify(signals, dry=dry, force=force) if notify_tg else []
    agent_result = None
    if agents and signals:
        try:
            from liquidity_desk.trading import agent_desk
            agent_result = agent_desk.run_for_signals(signals)
        except Exception as exc:
            agent_result = {"error": f"{type(exc).__name__}: {exc}"}
    return {"signals": signals, "markers": markers,
            "notifications": sent, "agents": agent_result}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="D1 Donchian breakout scanner and Telegram alerts")
    ap.add_argument("--once", action="store_true", help="scan once and exit")
    ap.add_argument("--dry", action="store_true", help="write alerts to outbox, do not send")
    ap.add_argument("--symbols", default="", help="comma-separated symbols (default: all)")
    ap.add_argument("--no-telegram", action="store_true", help="do not send/outbox alerts")
    ap.add_argument("--force", action="store_true", help="re-send already notified signals")
    ap.add_argument("--loop", action="store_true", help="scan every --interval seconds")
    ap.add_argument("--interval", type=int, default=300, help="loop interval seconds")
    args = ap.parse_args(argv)
    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()] or None
    while True:
        result = run_once(symbols=symbols, dry=args.dry,
                          notify_tg=not args.no_telegram, force=args.force)
        print(json.dumps({
            "signals": len(result["signals"]),
            "symbols": [s["symbol"] + ":" + s["dir"] for s in result["signals"]],
            "notifications": result["notifications"],
            "agents": result.get("agents"),
        }, ensure_ascii=False))
        if not args.loop:
            return 0
        time.sleep(max(30, int(args.interval)))


if __name__ == "__main__":
    raise SystemExit(main())
