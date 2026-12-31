# -*- coding: utf-8 -*-
"""Tests for the second-wave Vembit-style research module."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.research.vembit_wave2 as w2  # noqa: E402


def test_grids_h1_excludes_m15_only_rules_and_uses_wide_stops():
    h1 = w2.grids("h1")
    assert "v_session_range_breakout" not in h1
    assert "v_ict_silver_bullet" not in h1
    assert h1["v_channel_breakout"]["stop_buffer_atr"] == [0.5, 1.0]
    assert h1["v_channel_breakout"]["tp_r"] == [2.0, 3.0, 4.0]
    m15 = w2.grids("m15")
    assert "v_session_range_breakout" in m15 and "v_ict_silver_bullet" in m15
    assert m15["v_channel_breakout"]["stop_buffer_atr"] == [0.1, 0.5, 1.0]
    assert m15["v_session_range_breakout"]["buffer_atr"] == [0.0, 0.1, 0.5]


def test_iter_combos_skips_invalid_ema_and_expands_rsi_levels():
    combos = list(w2.iter_combos({"fast": [9, 20], "slow": [21, 50], "tp_r": [2.0]}))
    assert len(combos) == 4
    assert all(c["fast"] < c["slow"] for c in combos)
    rsi = list(w2.iter_combos({"period": [14], "levels": [(25.0, 75.0), (30.0, 70.0)]}))
    assert {c["oversold"] for c in rsi} == {25.0, 30.0}
    assert all("levels" not in c for c in rsi)


def test_stats_and_pvalue():
    trades = [{"net_r": 1.0, "gross_r": 1.2}, {"net_r": -0.5, "gross_r": -0.3},
              {"net_r": 0.5, "gross_r": 0.7}]
    st = w2.stats(trades)
    assert st["n"] == 3 and st["avg"] == 0.3333
    assert st["pf"] == 3.0 and st["wr"] == 0.667
    assert w2.stats([])["n"] == 0
    assert w2.pvalue([1.0, 1.1, 0.9, 1.05, 1.02]) < 0.001
    assert w2.pvalue([-1.0, 1.0, -0.5, 0.5]) > 0.9
    assert w2.pvalue([0.1, 0.2]) == 1.0


def test_strict_criteria_and_watchlist():
    good = {
        "strategy": "x", "filter": "trend", "params": {},
        "train": {"n": 200, "avg": 0.1}, "oos": {"n": 150, "avg": 0.1, "pf": 1.2, "wr": 0.45},
        "holdout": {"n": 80, "avg": 0.05}, "oos_pos_symbols": 8, "q_oos": 0.01,
    }
    assert w2.passes_strict(good) is True
    assert w2.passes_strict({**good, "q_oos": 0.2}) is False
    assert w2.passes_strict({**good, "holdout": {"n": 80, "avg": -0.01}}) is False
    assert w2.passes_strict({**good, "oos_pos_symbols": 6}) is False
    weak = {
        "strategy": "y", "filter": "all", "params": {},
        "train": {"n": 200, "avg": 0.01}, "oos": {"n": 150, "avg": 0.01},
        "holdout": {"n": 80, "avg": 0.01}, "oos_pos_symbols": 4, "q_oos": 1.0,
    }
    assert w2.passes_strict(weak) is False
    negative_holdout = {**weak, "strategy": "z", "holdout": {"n": 80, "avg": -0.01}}
    watch = w2.watchlist_candidates([good, weak, negative_holdout])
    assert [x["strategy"] for x in watch] == ["x", "y"]


def test_compact_report_never_promotes_without_strict_survivors():
    base = {"tf": "h1", "trials": 10, "eligible_train_positive": 2,
            "selected": [], "watchlist": [], "top_oos_among_eligible": []}
    rep = w2.compact_report(base)
    assert rep["promotion"] == w2.VERDICT_NO_PROMOTION
    assert rep["strict_survivors"] == []
    cand = {"strategy": "x", "filter": "trend", "params": {}}
    promoted = w2.compact_report({**base, "strict_survivors": [cand]})
    assert promoted["promotion"] == "candidate_for_review"


def test_load_bars_offline_missing_cache_is_empty(tmp_path):
    assert w2.load_bars("h1", root=tmp_path) == {}
    assert w2.load_bars("m15", root=tmp_path) == {}
    try:
        w2.load_bars("5m", root=tmp_path)
    except ValueError:
        pass
    else:
        raise AssertionError("bad tf must raise")


def test_run_tf_tiny_cache_never_promotes(tmp_path):
    rows = [{"time": 1734307200 + i * 3600, "open": 1.0, "high": 1.001,
             "low": 0.999, "close": 1.0} for i in range(260)]
    lock = tmp_path / "var" / "cache" / "lock"
    lock.mkdir(parents=True)
    (lock / "EURUSD_1h_2y.json").write_text(json.dumps({"rows": rows}),
                                           encoding="utf-8")
    res = w2.run_tf("h1", root=tmp_path, min_train=10)
    assert res["tf"] == "h1"
    assert res["symbols"] == ["EURUSD"]
    assert res["strict_survivors"] == []
    assert res["watchlist"] == []
    assert res["trials"] >= 0


def test_split_trades_purges_boundary_crossing_trades():
    trades = [
        {"id": "train_ok", "entry_time": 100, "exit_time": 190},
        {"id": "train_cross", "entry_time": 150, "exit_time": 210},
        {"id": "oos_ok", "entry_time": 220, "exit_time": 290},
        {"id": "oos_cross", "entry_time": 260, "exit_time": 310},
        {"id": "hold_ok", "entry_time": 320, "exit_time": 400},
    ]
    tr, oo, ho = w2.split_trades(trades, 200, 300)
    assert [t["id"] for t in tr] == ["train_ok"]
    assert [t["id"] for t in oo] == ["oos_ok"]
    assert [t["id"] for t in ho] == ["hold_ok"]


def test_cost_config_failure_propagates_instead_of_flat_fallback(monkeypatch):
    from liquidity_desk.core import costs as core_costs
    from liquidity_desk.research import vembit_layer as vl
    rows = [{"time": 1700000000 + i * 900, "open": 1.0, "high": 1.001,
             "low": 0.999, "close": 1.0} for i in range(10)]
    monkeypatch.setitem(vl.VEMBIT_STRATEGIES["v_ema_trend_cross"], "fn",
                        lambda rows, **p: [{"side": 1, "entry_bar": 1,
                                            "signal_bar": 0, "stop": 0.9,
                                            "tp_r": 2.0}])

    def broken_cost(*a, **kw):
        raise ValueError("measured costs file rejected")

    monkeypatch.setattr(core_costs, "cost_r", broken_cost)
    ctx = {"EURUSD": ([None] * len(rows), [0] * len(rows))}
    try:
        w2.evaluate_strategy({"EURUSD": rows}, ctx, "v_ema_trend_cross", {}, 0.25)
    except ValueError as exc:
        assert "cost configuration failed" in str(exc)
    else:
        raise AssertionError("cost configuration errors must not be masked")


def test_vembit_layer_metadata_mentions_wave2():
    from liquidity_desk.research import vembit_layer as vl

    meta = vl.metadata()
    assert meta["wave2"]["promotion"] == "research_only_no_promotion"
    assert meta["promotion"] == "research_only_no_promotion"
