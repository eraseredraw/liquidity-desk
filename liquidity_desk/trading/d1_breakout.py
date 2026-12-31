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
PAPER_STATE = HERE / "var" / "d1_paper_state.json"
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
         now: dt.datetime | None = None, *,
         return_prices: bool = False):
    """Scan symbols for a D1 breakout; network/parse errors are skipped per symbol.

    With ``return_prices=True`` returns ``(signals, prices)`` so the paper
    placement path can reuse the exact closed-bar prices for FX conversion.
    """
    from liquidity_desk.core.symbols import YAHOO_SYMBOLS
    from liquidity_desk.trading.strategy import fetch_candles_yahoo

    fetcher = fetcher or fetch_candles_yahoo
    symbols = symbols or list(YAHOO_SYMBOLS)
    out = []
    prices: dict[str, float] = {}
    for sym in symbols:
        yahoo = YAHOO_SYMBOLS.get(sym, sym)
        try:
            df = fetcher(yahoo, "1d", "10y")
            if df is not None and len(df):
                try:
                    prices[sym] = float(df["close"].iloc[-1])
                except Exception:
                    pass
            sig = compute_signal(df, sym, now=now)
        except Exception:
            sig = None
        if sig:
            out.append(sig)
    try:
        from liquidity_desk.core.sizing import min_lot_required_deposit
        for sig in out:
            try:
                req = min_lot_required_deposit(
                    sig["symbol"], sig["entry"], sig["sl"],
                    risk_pct=0.5, prices=prices,
                )
                sig.setdefault("extra", {})["min_deposit_0_01_usd"] = req["required_deposit_usd"]
                sig["extra"]["risk_0_01_usd"] = req["risk_money_0_01_usd"]
            except Exception:
                pass
    except Exception:
        pass
    if return_prices:
        return out, prices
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
        "min_deposit_0_01_usd": (sig.get("extra") or {}).get("min_deposit_0_01_usd"),
        "risk_0_01_usd": (sig.get("extra") or {}).get("risk_0_01_usd"),
        "bar_time": bar_time,
        "forecast_at": sig.get("ts"),
        "note": (
            f"D1 breakout {direction.upper()}: entry {sig.get('entry')} · "
            f"SL {sig.get('sl')} · TP {sig.get('tp')} · RR {sig.get('rr')} "
            "(research candidate, not an executed order)"
        ),
    }
    markers = _load_markers()
    existing = next((m for m in markers if m.get("id") == marker_id), None)
    if existing is not None:
        keep_status = existing.get("status")
        existing.update(marker)
        if keep_status and keep_status != "pending":
            existing["status"] = keep_status
        marker = existing
    else:
        markers.append(marker)
        markers = markers[-500:]
    SIGNALS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SIGNALS_PATH.write_text(
        json.dumps({"updated": dt.datetime.now(dt.timezone.utc).isoformat(),
                    "signals": markers}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return marker


def grade_signals(bars_by_symbol: dict | None = None,
                  now: dt.datetime | None = None) -> dict:
    """Grade pending D1 markers against subsequent daily bars (gross R)."""
    markers = _load_markers()
    if not markers:
        return {"graded": 0, "pending": 0, "hits": 0, "misses": 0, "time": 0}
    now = now or dt.datetime.now(dt.timezone.utc)
    bars_by_symbol = bars_by_symbol or {}
    summary = {"graded": 0, "pending": 0, "hits": 0, "misses": 0, "time": 0}
    changed = False
    for m in markers:
        if not isinstance(m, dict) or m.get("status") not in (None, "pending"):
            continue
        sym = str(m.get("symbol") or "")
        df = bars_by_symbol.get(sym)
        if df is None:
            try:
                from liquidity_desk.core.symbols import YAHOO_SYMBOLS
                from liquidity_desk.trading.strategy import fetch_candles_yahoo
                df = fetch_candles_yahoo(YAHOO_SYMBOLS.get(sym, sym), "1d", "10y")
            except Exception:
                df = None
        if df is None or len(df) == 0:
            summary["pending"] += 1
            continue
        bars = closed_daily(df, now=now)
        try:
            bar_time = pd.Timestamp(int(m.get("bar_time") or m.get("time") or 0), unit="s", tz="UTC")
            entry = float(m.get("entry"))
            sl = float(m.get("sl"))
            tp = float(m.get("tp"))
        except Exception:
            summary["pending"] += 1
            continue
        side = 1 if m.get("direction") == "long" else -1
        future = bars[bars.index > bar_time]
        if future.empty:
            summary["pending"] += 1
            continue
        outcome = None
        for _, row in future.iloc[:DEFAULTS["max_hold"]].iterrows():
            high, low = float(row["high"]), float(row["low"])
            if side == 1:
                if low <= sl:
                    outcome = ("miss", -1.0, "stop")
                    break
                if high >= tp:
                    outcome = ("hit", float(DEFAULTS["target_r"]), "target")
                    break
            else:
                if high >= sl:
                    outcome = ("miss", -1.0, "stop")
                    break
                if low <= tp:
                    outcome = ("hit", float(DEFAULTS["target_r"]), "target")
                    break
        if outcome is None and len(future) >= DEFAULTS["max_hold"]:
            close = float(future.iloc[DEFAULTS["max_hold"] - 1]["close"])
            risk = abs(entry - sl)
            outcome = ("time", round((close - entry) * side / risk, 4), "time") if risk > 0 else None
        if outcome is None:
            summary["pending"] += 1
            continue
        status, r_value, reason = outcome
        m["status"] = status
        m["outcome_r"] = r_value
        m["outcome_reason"] = reason
        m["graded_at"] = now.astimezone(dt.timezone.utc).isoformat()
        summary["graded"] += 1
        summary["hits" if status == "hit" else "misses" if status == "miss" else "time"] += 1
        changed = True
    if changed:
        SIGNALS_PATH.parent.mkdir(parents=True, exist_ok=True)
        SIGNALS_PATH.write_text(
            json.dumps({"updated": dt.datetime.now(dt.timezone.utc).isoformat(),
                        "signals": markers}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return summary


def _paper_message_line(sig: dict) -> str:
    paper = sig.get("paper") if isinstance(sig.get("paper"), dict) else None
    if not paper:
        return ""
    if paper.get("ok"):
        return (f"Вирт: ордер <b>{str(paper.get('order_id') or '')[:8]}</b> · "
                f"{paper.get('status') or 'open'} · лот {paper.get('lots')}\n")
    return f"Вирт: вето — {paper.get('reason') or 'Risk Engine'}\n"


def format_message(sig: dict) -> str:
    emoji = "🟢" if sig.get("dir") == "buy" else "🔴"
    side = "LONG" if sig.get("dir") == "buy" else "SHORT"
    return (
        f"{emoji} <b>D1 BREAKOUT {side} {sig.get('symbol')}</b>\n"
        f"Вход: <b>{sig.get('entry')}</b>\n"
        f"SL: {sig.get('sl')} | TP: {sig.get('tp')}\n"
        f"RR: {sig.get('rr')} · Donchian {sig.get('extra', {}).get('lookback', 20)} · 1D\n"
        + (f"0.01 лот: риск ~$" + str((sig.get("extra") or {}).get("risk_0_01_usd")) + " · нужен депозит ~$" + str((sig.get("extra") or {}).get("min_deposit_0_01_usd")) + "\n"
           if (sig.get("extra") or {}).get("min_deposit_0_01_usd") is not None else "")
        + _paper_message_line(sig)
        + f"<i>Research-кандидат, не исполненная live-сделка. Издержки — assumption.</i>"
    )


def _signal_id(sig: dict) -> str:
    raw_dir = sig.get("dir")
    if raw_dir in ("buy", "sell"):
        direction = "long" if raw_dir == "buy" else "short"
    elif sig.get("direction") in ("long", "short"):
        direction = str(sig["direction"])
    else:
        direction = "short"
    return f"{sig.get('symbol')}_{int(sig.get('bar_time') or 0)}_{direction}"


def _signal_side(sig: dict) -> str | None:
    raw = sig.get("dir") or sig.get("direction")
    if raw in ("buy", "long"):
        return "buy"
    if raw in ("sell", "short"):
        return "sell"
    return None


def _load_paper_state() -> dict:
    try:
        data = json.loads(PAPER_STATE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_paper_state(state: dict) -> None:
    PAPER_STATE.parent.mkdir(parents=True, exist_ok=True)
    PAPER_STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def _paper_signal_snapshot(sig: dict) -> dict:
    extra = sig.get("extra") if isinstance(sig.get("extra"), dict) else {}
    return {
        "signal_id": _signal_id(sig),
        "source": "d1_breakout",
        "strategy": STRATEGY_ID,
        "symbol": sig.get("symbol"),
        "side": _signal_side(sig),
        "entry": sig.get("entry"),
        "stop": sig.get("sl"),
        "tp": sig.get("tp"),
        "rr": sig.get("rr"),
        "timeframe": sig.get("timeframe") or "1D",
        "bar_time": sig.get("bar_time"),
        "bar_date": extra.get("bar_date"),
        "basis": extra.get("basis") or "D1 Donchian breakout",
        "atr": sig.get("atr"),
        "lookback": extra.get("lookback"),
        "stop_atr": extra.get("stop_atr"),
        "target_r": extra.get("target_r"),
        "max_hold": extra.get("max_hold"),
    }


def _attach_paper_results(records: list[dict]) -> None:
    """Write the virtual-order outcome onto the chart marker for visibility."""
    if not records:
        return
    markers = _load_markers()
    if not markers:
        return
    by_id = {str(r.get("signal_id")): r for r in records if r.get("signal_id")}
    changed = False
    for marker in markers:
        if not isinstance(marker, dict):
            continue
        rec = by_id.get(str(marker.get("id") or ""))
        if not rec:
            continue
        marker["paper_account"] = rec.get("account")
        marker["paper_status"] = "open" if rec.get("ok") else "veto"
        marker["paper_order_id"] = rec.get("order_id")
        marker["paper_lots"] = rec.get("lots")
        marker["paper_reason"] = rec.get("reason")
        marker["paper_at"] = rec.get("at")
        if rec.get("min_deposit_0_01_usd") is not None:
            marker["paper_min_deposit_0_01_usd"] = rec.get("min_deposit_0_01_usd")
        changed = True
    if changed:
        SIGNALS_PATH.parent.mkdir(parents=True, exist_ok=True)
        SIGNALS_PATH.write_text(
            json.dumps({"updated": dt.datetime.now(dt.timezone.utc).isoformat(),
                        "signals": markers}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


def _sync_paper_signal(paper_engine, sig: dict, rec: dict, account: str) -> None:
    snapshot = _paper_signal_snapshot(sig)
    snapshot["strategy_version"] = paper_engine.STRATEGY_VERSIONS["d1_breakout"]
    order = {"id": rec.get("order_id")} if rec.get("order_id") else None
    result = {
        "ok": bool(rec.get("ok") and order),
        "order": order,
        "reason": rec.get("reason") or "",
    }
    try:
        paper_engine.record_signal_decision(snapshot, result, account=account)
    except Exception:
        pass


def place_paper_orders(signals: list[dict], prices: dict | None = None, *,
                       account: str = "d1_breakout",
                       retry_veto_s: int = 3600) -> list[dict]:
    """Auto-place D1 signals into the independent virtual account.

    Dedupe: one order per signal_id; a veto is retried at most once per
    ``retry_veto_s`` so capacity/margin can free up without event spam.
    Risk Engine remains authoritative: this function only submits the request.
    """
    from liquidity_desk.trading import paper_engine

    state = _load_paper_state()
    attempted = state.get("attempted") if isinstance(state.get("attempted"), dict) else {}
    now_ts = time.time()
    results: list[dict] = []
    changed = False
    for sig in signals:
        sid = _signal_id(sig)
        prev = attempted.get(sid) if isinstance(attempted.get(sid), dict) else None
        if prev and prev.get("order_id"):
            _sync_paper_signal(paper_engine, sig, prev, account)
            results.append({**prev, "skipped": "already_ordered"})
            continue
        if prev and prev.get("retry_after") and now_ts < float(prev["retry_after"]):
            _sync_paper_signal(paper_engine, sig, prev, account)
            results.append({**prev, "skipped": "veto_cooldown"})
            continue
        sym = str(sig.get("symbol") or "").upper()
        entry, stop, tp = sig.get("entry"), sig.get("sl"), sig.get("tp")
        req = {
            "symbol": sym,
            "side": _signal_side(sig),
            "type": "market",
            "entry": entry,
            "stop": stop,
            "tp": tp,
            "risk_pct": 0.5,
            "strategy": STRATEGY_ID,
            "strategy_version": paper_engine.STRATEGY_VERSIONS["d1_breakout"],
            "hypothesis": (
                "D1 Donchian-20 breakout: close beyond prior 20-day channel, "
                "stop 2xATR(14), target 4R, max hold 20 trading days."
            ),
            "hypothesis_source": "d1_breakout",
            "plan_source": "d1_breakout",
            "signal_id": sid,
            "signal": _paper_signal_snapshot(sig),
            "max_hold_bars": int(DEFAULTS["max_hold"]),
        }
        try:
            res = paper_engine.place_order(req, prices or {}, account=account)
        except Exception as exc:
            res = {"ok": False, "veto": True,
                   "reason": f"paper placement error: {type(exc).__name__}: {exc}"}
        if res.get("ok") and isinstance(res.get("order"), dict):
            order = res["order"]
            rec = {
                "signal_id": sid, "symbol": sym, "account": account,
                "ok": True, "order_id": order.get("id"),
                "status": order.get("status"), "lots": order.get("lots"),
                "entry": order.get("entry"), "stop": order.get("stop"),
                "tp": order.get("tp"), "rr": order.get("rr"),
                "risk_pct": order.get("risk_pct"),
                "risk_money": order.get("risk_money"),
                "at": dt.datetime.now(dt.timezone.utc).isoformat(),
            }
        else:
            reason = str(res.get("reason") or "veto")
            hint = None
            try:
                from liquidity_desk.core.sizing import min_lot_required_deposit
                p = dict(prices or {})
                try:
                    p.setdefault(sym, float(entry))
                except (TypeError, ValueError):
                    pass
                hint = min_lot_required_deposit(
                    sym, entry, stop, risk_pct=0.5, prices=p
                ).get("required_deposit_usd")
            except Exception:
                hint = None
            rec = {
                "signal_id": sid, "symbol": sym, "account": account,
                "ok": False, "veto": True, "reason": reason,
                "min_deposit_0_01_usd": hint,
                "at": dt.datetime.now(dt.timezone.utc).isoformat(),
                "retry_after": now_ts + max(60, int(retry_veto_s)),
            }
        _sync_paper_signal(paper_engine, sig, rec, account)
        attempted[sid] = rec
        results.append(rec)
        changed = True
    if changed:
        state["attempted"] = attempted
        state["updated"] = dt.datetime.now(dt.timezone.utc).isoformat()
        _save_paper_state(state)
    return results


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
             agents: bool = True, paper: bool = True, fetcher=None,
             now: dt.datetime | None = None) -> dict:
    if paper:
        signals, prices = scan(symbols=symbols, fetcher=fetcher, now=now,
                               return_prices=True)
    else:
        signals, prices = scan(symbols=symbols, fetcher=fetcher, now=now), {}
    demoted = None
    if paper and not dry and signals:
        try:
            from liquidity_desk.core import paper_scoreboard
            allowed, card = paper_scoreboard.model_allowed("d1_breakout")
            if not allowed:
                demoted = card
                signals = []
        except Exception:
            pass
    markers = [record_signal(s) for s in signals] if record else []
    paper_result = None
    if paper and not dry and signals:
        try:
            paper_result = place_paper_orders(signals, prices)
            _attach_paper_results(paper_result)
            by_id = {r.get("signal_id"): r for r in paper_result if r.get("signal_id")}
            for sig in signals:
                rec = by_id.get(_signal_id(sig))
                if rec and not rec.get("skipped"):
                    sig["paper"] = rec
        except Exception as exc:
            paper_result = [{"error": f"{type(exc).__name__}: {exc}"}]
    sent = notify(signals, dry=dry, force=force) if notify_tg else []
    agent_result = None
    if agents and signals:
        try:
            from liquidity_desk.trading import agent_desk
            agent_result = agent_desk.run_for_signals(signals)
        except Exception as exc:
            agent_result = {"error": f"{type(exc).__name__}: {exc}"}
    return {"signals": signals, "markers": markers,
            "notifications": sent, "paper": paper_result,
            "agents": agent_result, "demoted": demoted}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="D1 Donchian breakout scanner and Telegram alerts")
    ap.add_argument("--once", action="store_true", help="scan once and exit")
    ap.add_argument("--dry", action="store_true", help="write alerts to outbox, do not send")
    ap.add_argument("--symbols", default="", help="comma-separated symbols (default: all)")
    ap.add_argument("--no-telegram", action="store_true", help="do not send/outbox alerts")
    ap.add_argument("--no-paper", action="store_true", help="do not auto-place D1 virtual orders")
    ap.add_argument("--force", action="store_true", help="re-send already notified signals")
    ap.add_argument("--grade", action="store_true", help="grade pending markers and exit")
    ap.add_argument("--loop", action="store_true", help="scan every --interval seconds")
    ap.add_argument("--interval", type=int, default=300, help="loop interval seconds")
    args = ap.parse_args(argv)
    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()] or None
    if args.grade:
        print(json.dumps(grade_signals(), ensure_ascii=False))
        return 0
    while True:
        result = run_once(symbols=symbols, dry=args.dry,
                          notify_tg=not args.no_telegram, force=args.force,
                          paper=not args.no_paper)
        print(json.dumps({
            "signals": len(result["signals"]),
            "symbols": [s["symbol"] + ":" + s["dir"] for s in result["signals"]],
            "notifications": result["notifications"],
            "paper": result.get("paper"),
            "agents": result.get("agents"),
        }, ensure_ascii=False))
        if not args.loop:
            return 0
        time.sleep(max(30, int(args.interval)))


if __name__ == "__main__":
    raise SystemExit(main())
