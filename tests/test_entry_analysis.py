"""entry_analysis: point-in-time признаки, train/OOS, FDR, структурные варианты."""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone

import pytest

from liquidity_desk.research import entry_analysis as ea


def _ts(year, month, day, hour=0, minute=0):
    return int(datetime(year, month, day, hour, minute, tzinfo=timezone.utc).timestamp())


def _bars_15m(n=200, start_ts=None, base=100.0):
    start_ts = start_ts or _ts(2026, 12, 1)
    bars = []
    for i in range(n):
        t = start_ts + i * 900
        drift = 0.02 * i
        o = base + drift
        h = o + 0.5
        lo = o - 0.5
        c = o + (0.1 if i % 3 else -0.1)
        bars.append({"time": t, "open": round(o, 6), "high": round(h, 6),
                     "low": round(lo, 6), "close": round(c, 6), "volume": 100.0})
    return bars


def _bars_d1(n=260, start_ts=None, base=100.0, slope=0.05):
    start_ts = start_ts or _ts(2026, 1, 1)
    bars = []
    for i in range(n):
        t = start_ts + i * 86400
        c = base + slope * i
        bars.append({"time": t, "open": c - 0.1, "high": c + 0.3,
                     "low": c - 0.3, "close": c, "volume": 1000.0})
    return bars


def _write_cache(tmp_path, symbol, tf, bars):
    p = tmp_path / f"{symbol}_{tf}.json"
    p.write_text(json.dumps({"symbol": symbol, "tf": tf, "bars": bars}), encoding="utf-8")
    return p


def _signal(sig_id="sig1", *, rule_id="orb_m15", symbol="EURUSD", tf="15m",
            bar_time=None, direction="long", entry=101.0, stop=99.0, rr=2.0,
            atr=1.0, window=32, r=1.0, gross_r=1.05, cost_r=0.05,
            reason="tp", exit_at=None, mae=-0.2, mfe=2.1):
    if bar_time is None:
        bar_time = _ts(2026, 12, 1, 1, 0)
    step = 900 if tf == "15m" else 86400
    if exit_at is None:
        exit_at = bar_time + step + 4 * step
    return {
        "id": sig_id, "event": "created", "rule_id": rule_id, "symbol": symbol,
        "tf": tf, "direction": direction, "bar_time": bar_time,
        "entry": {"price": entry}, "invalidation": {"price": stop},
        "targets": [{"price": entry + (entry - stop) * rr, "label": "TP1", "r": rr}],
        "rr": rr, "window_bars": window, "context": {"atr": atr, "strategy": rule_id},
        "status": "closed_tp" if reason == "tp" else "closed_sl" if reason == "sl" else "closed_timeout",
        "outcome": {
            "r": r, "gross_r": gross_r, "cost_r": cost_r, "mae_r": mae, "mfe_r": mfe,
            "reason": reason, "exit_at_utc": datetime.fromtimestamp(
                exit_at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "bars_to_target": 4 if reason == "tp" else None,
            "exit_price": entry, "costs_measured": False, "costs_source": "assumption",
        },
        "source": "backtest", "strength": None,
    }








def test_build_features_point_in_time(tmp_path):
    bars15 = _bars_15m(120)
    d1 = _bars_d1(260, slope=0.05)
    _write_cache(tmp_path, "EURUSD", "15m", bars15)
    _write_cache(tmp_path, "EURUSD", "1d", d1)
    bar_time = bars15[60]["time"]
    sig = _signal(bar_time=bar_time, entry=bars15[60]["close"] + 0.1,
                  stop=bars15[60]["close"] - 0.9, atr=1.0, r=1.2, gross_r=1.25)
    store = ea.BarsStore(tmp_path)
    recs = ea.build_features([sig], store)
    assert len(recs) == 1
    rec = recs[0]
    assert rec["hour"] == 15 and rec["dow"] == 1 and rec["session"] == "ny"
    assert rec["atr_pct"] == pytest.approx(1.0 / sig["entry"]["price"] * 100.0, abs=1e-4)
    assert rec["risk_atr"] == pytest.approx(1.0, abs=1e-6)
    assert rec["rr"] == 2.0
    assert rec["d1_trend"] == "up" and rec["d1_align"] == 1
    assert rec["hit"] == 1 and rec["reason"] == "tp"
    assert rec["duration_bars"] == 4.0

    # future bars: радикально другой рынок после входа — признаки не должны меняться
    bars_future = [dict(b) for b in bars15]
    for i in range(61, len(bars_future)):
        bars_future[i]["close"] = 1.0
        bars_future[i]["high"] = 1.1
        bars_future[i]["low"] = 0.9
        bars_future[i]["open"] = 1.0
    _write_cache(tmp_path, "EURUSD", "15m", bars_future)
    # D1: будущие дни после входа обваливаются
    d1_future = [dict(b) for b in d1]
    entry_ts = bar_time + 900
    for b in d1_future:
        if b["time"] + 86400 > entry_ts:
            b["close"] = 1.0
            b["high"] = 1.1
            b["low"] = 0.9
            b["open"] = 1.0
    _write_cache(tmp_path, "EURUSD", "1d", d1_future)
    store2 = ea.BarsStore(tmp_path)
    rec2 = ea.build_features([sig], store2)[0]
    for field in ("hour", "dow", "session", "atr_pct", "atr_pctl", "risk_atr", "rr",
                  "d1_trend", "d1_align", "d1_don_align", "d1_don_pos", "gap_atr",
                  "bar_range_atr"):
        assert rec2[field] == rec[field], field














def test_analyze_end_to_end_small(tmp_path):
    bars15 = _bars_15m(400)
    d1 = _bars_d1(260, slope=0.05)
    _write_cache(tmp_path, "EURUSD", "15m", bars15)
    _write_cache(tmp_path, "EURUSD", "1d", d1)
    signals = []
    for i in range(40):
        idx = 100 + i * 5
        bt = bars15[idx]["time"]
        entry = bars15[idx + 1]["open"]
        win = i % 2 == 0
        signals.append(_signal(
            sig_id=f"sig_{i}", rule_id="orb_m15" if i % 2 else "ema_pullback_m15",
            bar_time=bt, entry=entry, stop=entry - 1.0, rr=2.0, atr=1.0,
            r=2.0 if win else -1.0, gross_r=2.05 if win else -0.95, cost_r=0.05,
            reason="tp" if win else "sl", exit_at=bt + 900 + (4 if win else 6) * 900,
        ))
    journal_path = tmp_path / "journal.jsonl"
    journal_path.write_text("\n".join(json.dumps(s) for s in signals) + "\n",
                            encoding="utf-8")
    res = ea.analyze(journal_path=journal_path, bars_dir=tmp_path,
                     resamples=40, include_htf=False)
    assert res["schema_version"] == ea.SCHEMA_VERSION
    assert res["inputs"]["closed_signals"] == 40
    assert res["overall"]["all"]["n"] == 40
    assert res["settings"]["trial_count"]["total"] > 0
    assert "hypotheses" in res and isinstance(res["hypotheses"], list)
    assert res["costs"]["avg_cost_r"] is not None
    assert res["structural"]["base_resim"]["reproduction_checked"] == 40
    json.dumps(res, ensure_ascii=False)
