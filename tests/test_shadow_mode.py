"""Deterministic tests for observation-only Shadow Mode."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from liquidity_desk.trading import shadow_mode as sm  # noqa: E402


def signal(**overrides):
    payload = {
        "signal_id": "sh-eurusd-001",
        "symbol": "EURUSD",
        "side": "buy",
        "strategy": "single_entry",
        "strategy_version": "1.0.0",
        "params_fingerprint": "fp-123",
        "entry": 1.1000,
        "stop": 1.0950,
        "tp": 1.1100,
        "bar_time": 1798057200,  # 2026-12-23T15:00:00Z
        "source_timestamp": "2026-12-23T15:00:00+00:00",
        "provider": "yahoo",
        "data_quality": {"ok": True},
    }
    payload.update(overrides)
    return payload


def bar(ts, high, low, close):
    return {"time": ts, "open": close, "high": high, "low": low, "close": close}


def test_record_observation_is_immutable_and_idempotent(tmp_path):
    path = tmp_path / "shadow.jsonl"
    rec = sm.record_observation(signal(), path=path, at="t0")
    assert rec["status"] == "OBSERVED" and rec["outcome"] is None
    assert rec["snapshot"]["session"] == "europe_us_overlap"
    assert rec["snapshot_hash"] == sm._sha(rec["snapshot"])
    first = path.read_text(encoding="utf-8")
    assert sm.record_observation(signal(), path=path, at="t0") == rec
    with pytest.raises(ValueError, match="different immutable snapshot"):
        sm.record_observation(signal(entry=1.1050, stop=1.1000, tp=1.1100), path=path)
    assert path.read_text(encoding="utf-8") == first
    events = sm.load_events(path=path)
    assert len(events) == 1
    assert events[0]["orders_created"] == 0 and events[0]["measured"] is False


def test_buy_tp_hit_mfe_mae_and_conservative_same_bar(tmp_path):
    path = tmp_path / "shadow.jsonl"
    sm.record_observation(signal(), path=path)
    bars = [
        bar(1798057260, 1.1020, 1.0980, 1.1015),   # +0.4R / -0.4R
        bar(1798057320, 1.1080, 1.1005, 1.1075),   # +1.6R -> TP (2R not yet)
        bar(1798057380, 1.1110, 1.1090, 1.1105),   # +2.2R -> TP hit
    ]
    rec = sm.evaluate_outcome("sh-eurusd-001", bars, horizon_bars=10, path=path)
    out = rec["outcome"]
    assert out["outcome"] == "tp_hit" and out["first_barrier"] == "tp"
    assert out["bars_to_barrier"] == 3 and out["bars_evaluated"] == 3
    assert out["mfe_r"] == 2.2 and out["mae_r"] == 0.4
    assert out["same_bar_ambiguous"] is False
    assert out["costs_included"] is False and out["measured"] is False
    assert rec["status"] == "EVALUATED"
    with pytest.raises(ValueError, match="outcome already recorded"):
        sm.evaluate_outcome("sh-eurusd-001", bars, path=path)

    # Same-bar TP+SL: adverse barrier wins (conservative).
    path2 = tmp_path / "shadow2.jsonl"
    sm.record_observation(signal(signal_id="s2"), path=path2)
    ambiguous = [bar(1798057260, 1.1110, 1.0940, 1.1000)]
    out2 = sm.evaluate_outcome("s2", ambiguous, path=path2)["outcome"]
    assert out2["outcome"] == "sl_hit" and out2["same_bar_ambiguous"] is True
    assert out2["mfe_r"] == 2.2 and out2["mae_r"] == 1.2


def test_sell_barrier_and_horizon_expiry(tmp_path):
    path = tmp_path / "shadow.jsonl"
    sell = signal(signal_id="s-sell", side="sell", entry=1.1000, stop=1.1050, tp=1.0900)
    sm.record_observation(sell, path=path)
    bars = [bar(1798057260, 1.1010, 1.0970, 1.0980),
            bar(1798057320, 1.0995, 1.0890, 1.0920)]
    out = sm.evaluate_outcome("s-sell", bars, horizon_bars=2, path=path)["outcome"]
    assert out["outcome"] == "tp_hit" and out["first_barrier"] == "tp"
    assert out["bars_to_barrier"] == 2
    assert out["mfe_r"] == 2.2 and out["mae_r"] == 0.2

    path2 = tmp_path / "shadow2.jsonl"
    sm.record_observation(signal(signal_id="s-exp"), path=path2)
    flat = [bar(1798057260, 1.1005, 1.0995, 1.1002)]
    out2 = sm.evaluate_outcome("s-exp", flat, horizon_bars=1, path=path2)["outcome"]
    assert out2["outcome"] == "horizon_expired"
    assert out2["first_barrier"] is None and out2["final_close_r"] == 0.04


def test_insufficient_bars_and_validation(tmp_path):
    path = tmp_path / "shadow.jsonl"
    sm.record_observation(signal(signal_id="s-short"), path=path)
    out = sm.evaluate_outcome("s-short", [bar(1798057260, 1.1005, 1.0995, 1.1000)],
                              horizon_bars=5, path=path)["outcome"]
    assert out["outcome"] == "insufficient_bars" and out["bars_available"] == 1
    with pytest.raises(ValueError, match="strictly chronological"):
        sm.evaluate_bars(signal(), [bar(1, 1.1, 1.09, 1.1), bar(1, 1.1, 1.09, 1.1)])
    with pytest.raises(ValueError, match="side must be buy or sell"):
        sm.evaluate_bars(signal(side="wait"), [bar(1798057260, 1.1005, 1.0995, 1.1)])
    with pytest.raises(ValueError, match="unknown shadow signal_id"):
        sm.evaluate_outcome("missing", [], path=path)
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{broken\n", encoding="utf-8")
    with pytest.raises(ValueError, match="corrupt JSON"):
        sm.load_events(path=bad)


def test_summary_stats_and_honest_caveats(tmp_path):
    path = tmp_path / "shadow.jsonl"
    sm.record_observation(signal(signal_id="s1"), path=path)
    sm.evaluate_outcome("s1", [bar(1798057260, 1.1020, 1.0980, 1.1010)],
                        horizon_bars=1, path=path)
    sm.record_observation(signal(signal_id="s2", strategy="lot_acceleration"),
                          path=path)
    sm.evaluate_outcome("s2", [bar(1798057260, 1.1110, 1.1005, 1.1105)],
                        horizon_bars=1, path=path)
    s = sm.summary(path=path)
    assert s["observations"] == 2 and s["evaluated"] == 2
    assert s["by_outcome"] == {"horizon_expired": 1, "tp_hit": 1}
    assert s["by_strategy"] == {"lot_acceleration": 1, "single_entry": 1}
    assert s["median_mfe_r"] == 1.3 and s["median_mae_r"] == 0.2
    assert s["sufficient_sample"] is False and s["min_sample"] == sm.MIN_SAMPLE
    assert "costs_measured_false" in s["caveats"]
    assert "gross_price_path_advisory_only" in s["caveats"]
    assert "order_id" not in json.dumps(s)


def test_webui_shadow_route(tmp_path, monkeypatch):
    import liquidity_desk.webui as webui
    path = tmp_path / "shadow.jsonl"
    sm.record_observation(signal(), path=path)
    sm.evaluate_outcome("sh-eurusd-001", [bar(1798057260, 1.1120, 1.0990, 1.1110)],
                        path=path)
    monkeypatch.setattr(sm, "DEFAULT_PATH", path)
    out = webui.shadow_mode_summary()
    assert out["evaluated"] == 1 and out["by_outcome"] == {"tp_hit": 1}
