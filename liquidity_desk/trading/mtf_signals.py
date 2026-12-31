# -*- coding: utf-8 -*-
"""mtf_signals.py — M15 ORB research/paper entry scanner.

D1 breakout lives in ``d1_breakout.py``; this module emits the one lower-
timeframe model that passed the honest OOS validation bench
(``research/mtf_validation.py``, ``docs/MTF_VALIDATION.md``): M15 Opening
Range Breakout (07:00 UTC). H4 EMA pullback, H1 Zone Liquidity and M15 EMA
pullback failed OOS (negative avg R / F9-F9b NO-GO) and stay research-only
in ``research/m15_strategies.py``. Signals are research / paper candidates:
closed bars only, next-open research assumptions are approximated by the
signal-bar close, costs are explicit assumptions (measured=false), and Risk
Engine remains authoritative for virtual orders.

Every signal is recorded as a chart marker, sent to Telegram once, and
submitted to the independent paper account ``intraday``. Even a Risk Engine
veto is recorded in the account ``signals`` journal for later behaviour
analysis.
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
SIGNALS_PATH = HERE / "var" / "mtf_signals.json"
ALERTS_STATE = HERE / "var" / "mtf_alerts_state.json"
PAPER_STATE = HERE / "var" / "mtf_paper_state.json"

STRATEGY_ID = "intraday"
TIMEFRAMES = ("15m",)
INTERVAL_SECONDS = {"15m": 900}
COST_R_ASSUMPTION = 0.05

# Live scanner emits only models that passed the OOS validation bench
# (research/mtf_validation.py, docs/MTF_VALIDATION.md). M15 ORB scored 9/10;
# H4 EMA pullback (1/10), H1 Zone Liquidity (F9/F9b NO-GO) and M15 EMA
# pullback (1/10) stay research-only.
DEFAULTS = {
    "15m": {
        "models": ("orb_m15",),
        "params": {},
        "basis": "M15 Opening Range Breakout (validated candidate)",
    },
}


def _now(now: dt.datetime | None = None) -> dt.datetime:
    value = now or dt.datetime.now(dt.timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(dt.timezone.utc)


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def _drop_forming(df: pd.DataFrame | None, interval_s: int,
                  now: dt.datetime) -> pd.DataFrame | None:
    if df is None or len(df) == 0:
        return None
    out = df.copy()
    idx = pd.to_datetime(out.index, utc=True)
    cutoff = pd.Timestamp(now) - pd.Timedelta(seconds=int(interval_s))
    out = out[idx <= cutoff]
    return out if len(out) else None


def _rows_from_df(df: pd.DataFrame | None) -> list[dict]:
    if df is None or len(df) == 0:
        return []
    rows = []
    for ts, row in df.iterrows():
        try:
            t = int(pd.Timestamp(ts).timestamp())
            o, h, l, c = (float(row["open"]), float(row["high"]),
                          float(row["low"]), float(row["close"]))
        except Exception:
            continue
        if all(math.isfinite(v) and v > 0 for v in (o, h, l, c)):
            rows.append({"time": t, "open": o, "high": h, "low": l, "close": c})
    return rows


def _fetch_df(fetcher, yahoo: str, interval: str, range_: str) -> pd.DataFrame | None:
    try:
        df = fetcher(yahoo, interval, range_)
    except Exception:
        return None
    if df is None or len(df) == 0:
        return None
    if not isinstance(df, pd.DataFrame):
        return None
    out = df.copy()
    if not isinstance(out.index, pd.DatetimeIndex):
        if "time" in out.columns:
            out["time"] = pd.to_datetime(out["time"], unit="s", utc=True)
            out = out.set_index("time")
        else:
            return None
    out.index = pd.to_datetime(out.index, utc=True)
    return out.sort_index()


def _resample_h4(df: pd.DataFrame | None) -> pd.DataFrame | None:
    if df is None or len(df) == 0:
        return None
    out = df.resample("4h").agg({
        "open": "first", "high": "max", "low": "min", "close": "last",
    }).dropna()
    return out if len(out) else None


def _dummy_next(rows: list[dict], interval_s: int) -> dict:
    last = rows[-1]
    return {
        "time": int(last["time"]) + int(interval_s),
        "open": float(last["close"]), "high": float(last["close"]),
        "low": float(last["close"]), "close": float(last["close"]),
    }


def _make_signal(*, symbol: str, timeframe: str, model: str, side: int,
                 entry: float, stop: float, tp: float, rr: float,
                 bar_time: int, now: dt.datetime, extra: dict | None = None) -> dict | None:
    if side not in (1, -1):
        return None
    if not all(_num(v) and float(v) > 0 for v in (entry, stop, tp)):
        return None
    entry, stop, tp = float(entry), float(stop), float(tp)
    if side == 1 and not (stop < entry < tp):
        return None
    if side == -1 and not (tp < entry < stop):
        return None
    try:
        bar_dt = dt.datetime.fromtimestamp(int(bar_time), tz=dt.timezone.utc)
    except Exception:
        bar_dt = now
    return {
        "dir": "buy" if side == 1 else "sell",
        "entry": round(entry, 8),
        "sl": round(stop, 8),
        "tp": round(tp, 8),
        "rr": round(float(rr), 2),
        "strategy": STRATEGY_ID,
        "model": model,
        "timeframe": timeframe,
        "ts": now.isoformat(),
        "symbol": symbol,
        "bar_time": int(bar_time),
        "kz_in": True,
        "kz_name": timeframe.upper(),
        "is_crypto": symbol.upper() == "BTCUSD",
        "extra": {
            "basis": (extra or {}).get("basis") or f"{timeframe.upper()} {model}",
            "bar_date": str(bar_dt.date()),
            "timeframe": timeframe,
            "model": model,
            "cost_r_assumption": COST_R_ASSUMPTION,
            "costs_measured": False,
            **{k: v for k, v in (extra or {}).items() if k != "basis"},
        },
    }


def signals_from_rows(rows: list[dict], symbol: str, timeframe: str,
                      models: list[str] | tuple[str, ...], *,
                      now: dt.datetime | None = None,
                      params_by_model: dict | None = None) -> list[dict]:
    """Turn the latest closed bar into signals for the configured detectors."""
    from liquidity_desk.research import m15_strategies as m15

    if not rows or len(rows) < 60:
        return []
    now = _now(now)
    interval_s = INTERVAL_SECONDS[timeframe]
    last_bar = rows[-1]
    probe = rows + [_dummy_next(rows, interval_s)]
    params_by_model = params_by_model or {}
    out: list[dict] = []
    for model in models:
        spec = m15.STRATEGIES.get(model)
        if not spec:
            continue
        params = {**spec["defaults"], **params_by_model.get(model, {})}
        try:
            events = spec["fn"](probe, **params)
        except Exception:
            continue
        event = next((e for e in reversed(events)
                      if int(e.get("signal_bar", -1)) == len(rows) - 1), None)
        if not event:
            continue
        side = int(event.get("side") or 0)
        entry = float(last_bar["close"])
        stop = float(event.get("stop"))
        tp_r = float(event.get("tp_r") or params.get("tp_r") or 2.0)
        risk = abs(entry - stop)
        if risk <= 0 or tp_r <= 0:
            continue
        tp = entry + side * tp_r * risk
        extra = {k: v for k, v in event.items()
                 if k in ("range_high", "range_low", "level", "ema_fast", "ema_slow")}
        extra["basis"] = f"{timeframe.upper()} {spec['title']}"
        extra["tp_r"] = tp_r
        sig = _make_signal(
            symbol=symbol, timeframe=timeframe, model=model, side=side,
            entry=entry, stop=stop, tp=tp, rr=tp_r,
            bar_time=int(last_bar["time"]), now=now, extra=extra,
        )
        if sig:
            out.append(sig)
    return out


def scan_m15(symbols: list[str], fetcher, now: dt.datetime,
             prices: dict | None = None, *, archive: bool = False) -> list[dict]:
    from liquidity_desk.core.symbols import YAHOO_SYMBOLS

    prices = prices if prices is not None else {}
    out = []
    models = list(DEFAULTS["15m"]["models"])
    for sym in symbols:
        yahoo = YAHOO_SYMBOLS.get(sym, sym)
        df = _fetch_df(fetcher, yahoo, "15m", "60d")
        df = _drop_forming(df, 900, now)
        rows = _rows_from_df(df)
        if archive and rows:
            try:
                from liquidity_desk.data import bar_archive
                bar_archive.archive_rows(sym, "15m", rows,
                                         source="scanner:15m")
            except Exception:
                pass
        if len(rows) < 60:
            continue
        prices[sym] = float(rows[-1]["close"])
        out.extend(signals_from_rows(rows, sym, "15m", models, now=now))
    return out


def scan(symbols: list[str] | None = None, fetcher=None,
         now: dt.datetime | None = None, *,
         timeframes: list[str] | tuple[str, ...] | None = None,
         return_prices: bool = False, archive: bool = False):
    """Scan validated timeframes (M15 ORB) for latest closed-bar signals."""
    from liquidity_desk.core.symbols import YAHOO_SYMBOLS
    from liquidity_desk.trading.strategy import fetch_candles_yahoo

    fetcher = fetcher or fetch_candles_yahoo
    symbols = [s.upper() for s in (symbols or list(YAHOO_SYMBOLS))]
    now = _now(now)
    tfs = tuple(timeframes or TIMEFRAMES)
    prices: dict[str, float] = {}
    out: list[dict] = []
    for tf in tfs:
        if tf == "15m":
            out.extend(scan_m15(symbols, fetcher, now, prices, archive=archive))
    out.sort(key=lambda s: (s.get("bar_time") or 0, s.get("symbol") or ""))
    if return_prices:
        return out, prices
    return out


def _signal_id(sig: dict) -> str:
    raw = sig.get("dir")
    if raw in ("buy", "long"):
        direction = "long"
    elif raw in ("sell", "short"):
        direction = "short"
    elif sig.get("direction") in ("long", "short"):
        direction = str(sig["direction"])
    else:
        direction = "short"
    return (f"{sig.get('symbol')}_{sig.get('timeframe') or '15m'}_"
            f"{sig.get('model') or sig.get('strategy') or 'mtf'}_"
            f"{int(sig.get('bar_time') or sig.get('time') or 0)}_{direction}")


def _side(sig: dict) -> str | None:
    raw = sig.get("dir") or sig.get("direction")
    if raw in ("buy", "long"):
        return "buy"
    if raw in ("sell", "short"):
        return "sell"
    return None


def _load_markers() -> list[dict]:
    try:
        data = json.loads(SIGNALS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []
    if isinstance(data, dict):
        data = data.get("signals") or []
    return data if isinstance(data, list) else []


def record_signal(sig: dict) -> dict:
    """Persist an MTF signal as a chart marker; idempotent by id."""
    sid = _signal_id(sig)
    direction = "long" if _side(sig) == "buy" else "short"
    marker = {
        "id": sid,
        "record_id": sid,
        "symbol": str(sig.get("symbol") or ""),
        "time": int(sig.get("bar_time") or 0),
        "fired": True,
        "price": sig.get("entry"),
        "level": sig.get("entry"),
        "direction": direction,
        "marker_type": "mtf",
        "basis": "mtf",
        "strategy": STRATEGY_ID,
        "model": sig.get("model") or "mtf",
        "timeframe": sig.get("timeframe") or "15m",
        "status": "pending",
        "size_pct": None,
        "conviction": 3,
        "entry": sig.get("entry"),
        "sl": sig.get("sl"),
        "tp": sig.get("tp"),
        "rr": sig.get("rr"),
        "bar_time": int(sig.get("bar_time") or 0),
        "forecast_at": sig.get("ts") or _iso_now(),
        "note": (
            f"MTF {str(sig.get('timeframe') or '').upper()} "
            f"{sig.get('model') or 'strategy'} {direction.upper()}: "
            f"entry {sig.get('entry')} · SL {sig.get('sl')} · TP {sig.get('tp')} · "
            f"RR {sig.get('rr')} (research/paper candidate, not a live order)"
        ),
    }
    markers = _load_markers()
    existing = next((m for m in markers if m.get("id") == sid), None)
    if existing is not None:
        keep_status = existing.get("status")
        existing.update(marker)
        if keep_status and keep_status != "pending":
            existing["status"] = keep_status
        marker = existing
    else:
        markers.append(marker)
        markers = markers[-1000:]
    SIGNALS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SIGNALS_PATH.write_text(
        json.dumps({"updated": _iso_now(), "signals": markers},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return marker


GRADE_MAX_BARS = 32


def _grade_bars(timeframe: str, sym: str, fetcher, now: dt.datetime) -> list[dict]:
    from liquidity_desk.core.symbols import YAHOO_SYMBOLS

    yahoo = YAHOO_SYMBOLS.get(sym, sym)
    if timeframe == "4h":
        h1 = _drop_forming(_fetch_df(fetcher, yahoo, "1h", "6mo"), 3600, now)
        return _rows_from_df(_drop_forming(_resample_h4(h1), 14400, now))
    if timeframe == "1h":
        df = _drop_forming(_fetch_df(fetcher, yahoo, "1h", "2mo"), 3600, now)
        return _rows_from_df(df)
    df = _drop_forming(_fetch_df(fetcher, yahoo, "15m", "60d"), 900, now)
    return _rows_from_df(df)


def grade_signals(bars_by_symbol: dict | None = None,
                  now: dt.datetime | None = None,
                  fetcher=None) -> dict:
    """Grade pending MTF markers against subsequent closed bars (gross R)."""
    from liquidity_desk.trading.strategy import fetch_candles_yahoo

    markers = _load_markers()
    summary = {"graded": 0, "pending": 0, "hits": 0, "misses": 0, "time": 0}
    if not markers:
        return summary
    now = _now(now)
    fetcher = fetcher or fetch_candles_yahoo
    bars_by_symbol = bars_by_symbol or {}
    changed = False
    for m in markers:
        if not isinstance(m, dict) or m.get("status") not in (None, "pending"):
            continue
        sym = str(m.get("symbol") or "")
        tf = str(m.get("timeframe") or "15m").lower()
        rows = bars_by_symbol.get((sym, tf)) or _grade_bars(tf, sym, fetcher, now)
        try:
            bar_time = int(m.get("bar_time") or m.get("time") or 0)
            entry = float(m.get("entry"))
            sl = float(m.get("sl"))
            tp = float(m.get("tp"))
        except Exception:
            summary["pending"] += 1
            continue
        future = [b for b in rows if int(b.get("time") or 0) > bar_time]
        if not future or not (math.isfinite(entry) and math.isfinite(sl) and math.isfinite(tp)):
            summary["pending"] += 1
            continue
        side = 1 if m.get("direction") == "long" else -1
        risk = abs(entry - sl)
        if risk <= 0:
            summary["pending"] += 1
            continue
        outcome = None
        for b in future[:GRADE_MAX_BARS]:
            hit_stop = b["low"] <= sl if side == 1 else b["high"] >= sl
            hit_tp = b["high"] >= tp if side == 1 else b["low"] <= tp
            if hit_stop:
                outcome = ("miss", -1.0, "stop")
                break
            if hit_tp:
                rr = m.get("rr")
                r_value = float(rr) if _num(rr) and float(rr) > 0 else abs(tp - entry) / risk
                outcome = ("hit", round(r_value, 4), "target")
                break
        if outcome is None and len(future) >= GRADE_MAX_BARS:
            close = float(future[GRADE_MAX_BARS - 1]["close"])
            outcome = ("time", round((close - entry) * side / risk, 4), "time")
        if outcome is None:
            summary["pending"] += 1
            continue
        status, r_value, reason = outcome
        m["status"] = status
        m["outcome_r"] = r_value
        m["outcome_reason"] = reason
        m["graded_at"] = now.isoformat()
        summary["graded"] += 1
        summary["hits" if status == "hit" else "misses" if status == "miss" else "time"] += 1
        changed = True
    if changed:
        SIGNALS_PATH.write_text(
            json.dumps({"updated": _iso_now(), "signals": markers},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return summary


def _load_paper_state() -> dict:
    try:
        data = json.loads(PAPER_STATE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_paper_state(state: dict) -> None:
    PAPER_STATE.parent.mkdir(parents=True, exist_ok=True)
    PAPER_STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2),
                           encoding="utf-8")


def _paper_signal_snapshot(sig: dict) -> dict:
    extra = sig.get("extra") if isinstance(sig.get("extra"), dict) else {}
    return {
        "signal_id": _signal_id(sig),
        "source": "mtf_signals",
        "strategy": STRATEGY_ID,
        "model": sig.get("model") or "mtf",
        "timeframe": sig.get("timeframe") or "15m",
        "symbol": sig.get("symbol"),
        "side": _side(sig),
        "entry": sig.get("entry"),
        "stop": sig.get("sl"),
        "tp": sig.get("tp"),
        "rr": sig.get("rr"),
        "bar_time": sig.get("bar_time"),
        "bar_date": extra.get("bar_date"),
        "basis": extra.get("basis"),
        "cost_r_assumption": extra.get("cost_r_assumption"),
        "risk_pct": 0.25,
    }


def _sync_paper_signal(paper_engine, sig: dict, rec: dict, account: str) -> None:
    snapshot = _paper_signal_snapshot(sig)
    snapshot["strategy_version"] = paper_engine.STRATEGY_VERSIONS[account]
    order = {"id": rec.get("order_id")} if rec.get("order_id") else None
    result = {"ok": bool(rec.get("ok") and order), "order": order,
              "reason": rec.get("reason") or ""}
    try:
        paper_engine.record_signal_decision(snapshot, result, account=account)
    except Exception:
        pass


def place_paper_orders(signals: list[dict], prices: dict | None = None, *,
                       account: str = "intraday",
                       retry_veto_s: int = 3600) -> list[dict]:
    """Auto-submit MTF signals to the independent ``intraday`` paper account."""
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
        side = _side(sig)
        entry, stop, tp = sig.get("entry"), sig.get("sl"), sig.get("tp")
        tf = sig.get("timeframe") or "15m"
        model = sig.get("model") or "mtf"
        req = {
            "symbol": sym, "side": side, "type": "market",
            "entry": entry, "stop": stop, "tp": tp, "risk_pct": 0.25,
            "strategy": STRATEGY_ID,
            "strategy_version": paper_engine.STRATEGY_VERSIONS[account],
            "hypothesis": (
                f"MTF {tf.upper()} {model}: closed-bar research/paper signal; "
                "costs assumption; Risk Engine authoritative."
            ),
            "hypothesis_source": "mtf_signals",
            "plan_source": f"mtf:{tf}:{model}",
            "signal_id": sid,
            "signal": _paper_signal_snapshot(sig),
            "max_hold_bars": GRADE_MAX_BARS,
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
                "timeframe": tf, "model": model,
                "at": _iso_now(),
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
                    sym, entry, stop, risk_pct=0.25, prices=p
                ).get("required_deposit_usd")
            except Exception:
                hint = None
            rec = {
                "signal_id": sid, "symbol": sym, "account": account,
                "ok": False, "veto": True, "reason": reason,
                "min_deposit_0_01_usd": hint,
                "timeframe": tf, "model": model,
                "at": _iso_now(),
                "retry_after": now_ts + max(60, int(retry_veto_s)),
            }
        _sync_paper_signal(paper_engine, sig, rec, account)
        attempted[sid] = rec
        results.append(rec)
        changed = True
    if changed:
        state["attempted"] = attempted
        state["updated"] = _iso_now()
        _save_paper_state(state)
    return results


def _attach_paper_results(records: list[dict]) -> None:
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
            json.dumps({"updated": _iso_now(), "signals": markers},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


def _load_alert_state() -> dict:
    try:
        data = json.loads(ALERTS_STATE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_alert_state(state: dict) -> None:
    ALERTS_STATE.parent.mkdir(parents=True, exist_ok=True)
    ALERTS_STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2),
                            encoding="utf-8")


def _paper_message_line(sig: dict) -> str:
    paper = sig.get("paper") if isinstance(sig.get("paper"), dict) else None
    if not paper:
        return ""
    if paper.get("ok"):
        return (f"Вирт: ордер <b>{str(paper.get('order_id') or '')[:8]}</b> · "
                f"{paper.get('status') or 'open'} · лот {paper.get('lots')}\n")
    return f"Вирт: вето — {paper.get('reason') or 'Risk Engine'}\n"


def format_message(sig: dict) -> str:
    emoji = "🟢" if _side(sig) == "buy" else "🔴"
    side = "LONG" if _side(sig) == "buy" else "SHORT"
    tf = str(sig.get("timeframe") or "MTF").upper()
    model = str(sig.get("model") or "mtf")
    return (
        f"{emoji} <b>MTF {tf} {model} {side} {sig.get('symbol')}</b>\n"
        f"Вход: <b>{sig.get('entry')}</b>\n"
        f"SL: {sig.get('sl')} | TP: {sig.get('tp')}\n"
        f"RR: {sig.get('rr')} · closed {tf} bar · research/paper\n"
        + _paper_message_line(sig)
        + "<i>Research/paper-кандидат, не live-сделка. Издержки — assumption.</i>"
    )


def notify(signals: list[dict], dry: bool = False, force: bool = False) -> list[dict]:
    """Send Telegram alerts once per MTF signal id; dry-run writes to outbox."""
    state = _load_alert_state()
    sent_state = state.get("sent") if isinstance(state.get("sent"), dict) else {}
    results = []
    changed = False
    for sig in signals:
        mid = _signal_id(sig)
        if not force and mid in sent_state:
            results.append({"symbol": sig.get("symbol"), "sent": False,
                            "skipped": "already_notified"})
            continue
        text = format_message(sig)
        if dry or not telegram_alert.configured():
            telegram_alert.dry_run(text)
            results.append({"symbol": sig.get("symbol"), "sent": False, "dry": True})
        else:
            ok = telegram_alert.send(text)
            if ok:
                sent_state[mid] = _iso_now()
                changed = True
            results.append({"symbol": sig.get("symbol"), "sent": bool(ok), "dry": False})
    if changed:
        state["sent"] = sent_state
        state["updated"] = _iso_now()
        _save_alert_state(state)
    return results


def run_once(symbols: list[str] | None = None, *, dry: bool = False,
             record: bool = True, notify_tg: bool = True, force: bool = False,
             paper: bool = True, agents: bool = True, grade: bool = False,
             fetcher=None, now: dt.datetime | None = None,
             timeframes: list[str] | tuple[str, ...] | None = None) -> dict:
    if paper:
        signals, prices = scan(symbols=symbols, fetcher=fetcher, now=now,
                               timeframes=timeframes, return_prices=True,
                               archive=True)
    else:
        signals, prices = scan(symbols=symbols, fetcher=fetcher, now=now,
                               timeframes=timeframes, archive=True), {}
    demoted = None
    if paper and not dry and signals:
        try:
            from liquidity_desk.core import paper_scoreboard
            allowed, card = paper_scoreboard.model_allowed("intraday")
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
    grade_result = None
    if grade and record:
        try:
            grade_result = grade_signals(now=now, fetcher=fetcher)
        except Exception as exc:
            grade_result = {"error": f"{type(exc).__name__}: {exc}"}
    return {"signals": signals, "markers": markers,
            "notifications": sent, "paper": paper_result,
            "agents": agent_result, "grade": grade_result, "demoted": demoted}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="MTF H4/H1/M15 research/paper scanner")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--symbols", default="")
    ap.add_argument("--timeframes", default="")
    ap.add_argument("--no-telegram", action="store_true")
    ap.add_argument("--no-paper", action="store_true")
    ap.add_argument("--grade", action="store_true", help="grade pending markers and exit")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--loop", action="store_true")
    ap.add_argument("--interval", type=int, default=900)
    args = ap.parse_args(argv)
    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()] or None
    tfs = [t.strip().lower() for t in args.timeframes.split(",") if t.strip()] or None
    if args.grade:
        print(json.dumps(grade_signals(), ensure_ascii=False))
        return 0
    while True:
        result = run_once(symbols=symbols, timeframes=tfs, dry=args.dry,
                          notify_tg=not args.no_telegram, force=args.force,
                          paper=not args.no_paper, grade=True)
        print(json.dumps({
            "signals": len(result["signals"]),
            "items": [f"{s['symbol']}:{s['timeframe']}:{s['model']}:{s['dir']}"
                      for s in result["signals"]],
            "notifications": result["notifications"],
            "paper": result.get("paper"),
            "agents": result.get("agents"),
            "grade": result.get("grade"),
        }, ensure_ascii=False))
        try:
            from liquidity_desk.data import bar_archive
            bar_archive.archive_from_caches()
        except Exception:
            pass
        if not args.loop:
            return 0
        time.sleep(max(60, int(args.interval)))


if __name__ == "__main__":
    raise SystemExit(main())
