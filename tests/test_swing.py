"""swing: гигиена данных, сигналы без look-ahead, движок next-open, издержки,
пирамидинг, дневная кривая, DSR/PBO/FDR."""
from __future__ import annotations

import math
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from liquidity_desk.research import swing


def _ts(y, m, d, h=0):
    return datetime(y, m, d, h, tzinfo=timezone.utc)


def _df_from_ohlc(rows, start=None):
    """rows: list of (open, high, low, close) on consecutive UTC days."""
    start = start or _ts(2026, 1, 1)
    idx = pd.date_range(start, periods=len(rows), freq="D", tz="UTC")
    df = pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx).astype(float)
    df["volume"] = 100.0
    return df


def _trend_df(n=40, base=100.0, step=0.5, rng=1.0):
    rows = []
    price = base
    for _ in range(n):
        o = price
        c = price + step
        h = max(o, c) + rng / 2.0
        lo = min(o, c) - rng / 2.0
        rows.append((o, h, lo, c))
        price = c
    return _df_from_ohlc(rows)


# ── гигиена ─────────────────────────────────────────────────────────────────
def test_sanitize_bars_drops_bad_rows_and_forming():
    idx = pd.to_datetime([
        "2026-01-01", "2026-01-01", "2026-01-02", "2026-01-03",  # dup + zero range
        "2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08",
        "2026-01-09", "2026-01-10", "2026-01-11",
    ], utc=True)
    df = pd.DataFrame({
        "open": [100, 101, 102, 103, 104, 105, 106, 107, 108, 109, 110],
        "high": [101, 102, 102, 103, 105, 106, 107, 108, 109, 110, 111],
        "low": [99, 100, 101, 103, 103, 104, 105, 106, 107, 108, 109],
        "close": [100.5, 101.5, 101.5, 103, 104.5, 105.5, 106.5, 107.5, 108.5, 109.5, 110.5],
        "volume": [1.0] * 11,
    }, index=idx)
    # invalid OHLC: high below close on 2026-01-06
    df.loc[pd.Timestamp("2026-01-06", tz="UTC"), "high"] = 100.0
    now = _ts(2026, 1, 12, 0).timestamp()
    clean, rep = swing.sanitize_bars(df, "EURUSD", "1d", now_ts=now, crypto=False)
    assert rep["rows_raw"] == 11
    assert rep["removed_duplicates"] == 1
    assert rep["removed_zero_range"] >= 1
    assert rep["removed_invalid_ohlc"] == 1
    assert rep["removed_weekend"] >= 2  # 10/11 Jan 2026 = Sat/Sun
    assert clean.index.is_monotonic_increasing
    assert str(clean.index.tz) == "UTC"
    assert (clean["high"] >= clean[["open", "close"]].max(axis=1)).all()


def test_sanitize_drops_forming_bar():
    df = _df_from_ohlc([(100, 101, 99, 100.5)] * 3)
    # third bar starts 2026-01-03 00:00 UTC, closes 2026-01-04 00:00 UTC
    now = _ts(2026, 1, 3, 12).timestamp()
    clean, rep = swing.sanitize_bars(df, "EURUSD", "1d", now_ts=now)
    assert rep["removed_forming"] == 1
    assert len(clean) == 2


def test_aggregate_h4_ohlc_and_partial_buckets():
    idx = pd.date_range(_ts(2026, 1, 1, 0), periods=5, freq="h", tz="UTC")
    h1 = pd.DataFrame({
        "open": [1, 2, 3, 4, 5], "high": [2, 3, 4, 5, 6],
        "low": [0.5, 1.5, 2.5, 3.5, 4.5], "close": [1.5, 2.5, 3.5, 4.5, 5.5],
        "volume": [10, 10, 10, 10, 10],
    }, index=idx)
    h4, rep = swing.aggregate_h4(h1)
    assert len(h4) == 2
    first = h4.iloc[0]
    assert first["open"] == 1 and first["high"] == 5 and first["low"] == 0.5
    assert first["close"] == 4.5 and first["volume"] == 40
    assert rep["partial_buckets_h1_lt_4"] == 1
    assert h4.index[0] == pd.Timestamp("2026-01-01 00:00", tz="UTC")


# ── индикаторы и сигналы: отсутствие look-ahead ────────────────────────────
def test_indicators_and_signals_truncation_invariance():
    n = 320
    rng = np.random.default_rng(7)
    rows = []
    price = 100.0
    for i in range(n):
        o = price
        drift = 0.05 * math.sin(i / 15.0) + 0.01
        c = max(1.0, o + drift + rng.normal(0, 0.4))
        h = max(o, c) + abs(rng.normal(0, 0.2)) + 0.05
        lo = min(o, c) - abs(rng.normal(0, 0.2)) - 0.05
        rows.append((o, h, lo, c))
        price = c
    raw = _df_from_ohlc(rows)
    full = swing.compute_indicators(raw)
    for variant in ("A1_donchian20_h4", "A2_donchian10_d1", "B1_pullback_h4",
                    "C1_mom3_d1", "D1_nr7_h4", "D2_atrcomp_h4"):
        spec = swing.VARIANTS[variant]
        full_sig = swing.signal_series(full, spec)
        for cut in (40, 120, 250, n - 1):
            trunc = swing.compute_indicators(raw.iloc[:cut + 1])
            sig = swing.signal_series(trunc, spec)
            assert int(sig.iloc[cut]) == int(full_sig.iloc[cut]), (variant, cut)
            for col in ("atr14", "ema50", "ema200", "rsi2"):
                a = trunc[col].iloc[cut]
                b = full[col].iloc[cut]
                if pd.isna(a) and pd.isna(b):
                    continue
                assert abs(float(a) - float(b)) < 1e-9, (variant, cut, col)


def test_donchian_excludes_current_bar_and_atr_basic():
    rows = [(100, 101, 99, 100)] * 20
    rows.append((100, 110, 99, 105))  # breakout on last bar
    df = swing.compute_indicators(_df_from_ohlc(rows))
    sig = swing.signal_series(df, swing.VARIANTS["A2_donchian10_d1"])
    assert sig.iloc[20] == 1
    # prior 10 highs are 101, current bar's 110 must not be included in the channel
    assert df["high"].shift(1).rolling(10).max().iloc[20] == 101
    atr = swing.atr_wilder(_df_from_ohlc([(100, 101, 99, 100)] * 20), 14)
    assert atr.iloc[12] != atr.iloc[12]  # NaN before warmup
    assert abs(float(atr.iloc[13]) - 2.0) < 1e-9  # TR = high-low = 2


def test_rsi_extremes():
    up = pd.Series(np.arange(1, 20, dtype=float))
    assert float(swing.rsi_wilder(up, 2).iloc[-1]) == 100.0
    down = pd.Series(np.arange(20, 1, -1, dtype=float))
    assert float(swing.rsi_wilder(down, 2).iloc[-1]) == 0.0


# ── движок: next-open, stop-first, таймаут, издержки ────────────────────────
def _engine_df(rows, atr=1.0):
    df = _df_from_ohlc(rows)
    df["atr14"] = atr
    return df


def _spec(**kw):
    base = {"tf": "d1", "stop_atr": 1.0, "target_r": 2.0, "max_hold_days": 5,
            "add_on": None}
    base.update(kw)
    return base


def _cost(spread=0.0001, comm=0.0001, swap=0.0001, slip=0.0):
    return {"spread_pct": spread, "commission_pct": comm,
            "swap_pct_per_day": swap, "slippage_pct": slip,
            "measured": False, "source": "test"}


def test_entry_is_next_bar_open_not_signal_close():
    rows = [(100, 100.5, 99.5, 100)] * 3
    rows.append((100.7, 101.5, 100.2, 100.6))
    rows += [(100.7, 101.0, 100.5, 100.8)] * 2
    # signal on bar 2, entry must be open of bar 3
    df = _engine_df(rows, atr=1.0)
    sig = pd.Series([0, 0, 1, 0, 0, 0], index=df.index)
    trades = swing.run_symbol_variant(df, sig, _spec(), "EURUSD", _cost(), "T")
    assert len(trades) == 1
    tr = trades[0]
    assert tr["entry_utc"] == "2026-01-04T00:00:00Z"  # bar index 3 (start Jan 1)
    assert tr["entry_price"] == 100.7
    # entry bar is checked for stop/target (high 101.5 < target 102.7, low > stop)
    assert tr["exit_reason"] == "end_of_data"


def test_stop_first_when_both_hit_same_bar():
    rows = [(100, 100.5, 99.5, 100)] * 3
    # signal at bar 2 -> entry bar 3 open=100; stop=99, target=102; bar hits both
    rows.append((100, 103, 98, 100))
    df = _engine_df(rows, atr=1.0)
    sig = pd.Series([0, 0, 1, 0], index=df.index)
    trades = swing.run_symbol_variant(df, sig, _spec(), "EURUSD", _cost(), "T")
    assert len(trades) == 1
    tr = trades[0]
    assert tr["exit_reason"] == "stop_entry_bar"
    assert tr["gross_r"] == -1.0
    assert tr["exit_price"] == 99.0


def test_gap_stop_fills_at_open_and_costs_formula():
    rows = [(100, 100.5, 99.5, 100)] * 3
    rows.append((100, 100.5, 99.5, 100))       # entry bar (open 100)
    rows.append((97.5, 98.0, 97.0, 97.5))      # gap below stop 99
    df = _engine_df(rows, atr=1.0)
    sig = pd.Series([0, 0, 1, 0, 0], index=df.index)
    trades = swing.run_symbol_variant(df, sig, _spec(), "EURUSD", _cost(), "T")
    tr = trades[0]
    assert tr["exit_reason"] == "gap_stop"
    assert tr["exit_price"] == 97.5
    assert tr["gross_r"] == pytest.approx(-2.5, abs=1e-4)
    # cost_r = (spread+comm + swap*days) / stop_pct; stop_pct = 1/100 = 0.01
    days = 1.0
    expected_cost = (0.0001 + 0.0001 + 0.0001 * days) / 0.01
    assert tr["cost_r"] == pytest.approx(expected_cost, abs=1e-4)
    assert tr["net_r"] == pytest.approx(tr["gross_r"] - tr["cost_r"], abs=1e-4)


def test_time_exit_after_five_days_at_open():
    rows = [(100, 100.5, 99.5, 100)] * 12
    df = _engine_df(rows, atr=1.0)
    sig = pd.Series([0, 0, 1] + [0] * 9, index=df.index)
    trades = swing.run_symbol_variant(df, sig, _spec(max_hold_days=5), "EURUSD", _cost(), "T")
    tr = trades[0]
    assert tr["entry_utc"] == "2026-01-04T00:00:00Z"
    assert tr["exit_utc"] == "2026-01-09T00:00:00Z"  # exactly +5 days
    assert tr["exit_reason"] == "time_exit_open"
    assert tr["days_held"] == pytest.approx(5.0)


def test_target_exit():
    rows = [(100, 100.5, 99.5, 100)] * 4
    rows[3] = (100, 102.5, 99.8, 102.0)  # entry bar reaches target 102
    df = _engine_df(rows, atr=1.0)
    sig = pd.Series([0, 0, 1, 0], index=df.index)
    trades = swing.run_symbol_variant(df, sig, _spec(), "EURUSD", _cost(), "T")
    tr = trades[0]
    assert tr["exit_reason"] == "target_entry_bar"
    assert tr["gross_r"] == pytest.approx(2.0, abs=1e-4)


def test_addon_triggers_at_1r_and_be_stop_loses_half_r():
    rows = [(100, 100.5, 99.5, 100)] * 3
    rows.append((100, 100.5, 99.5, 100))   # entry bar (no trigger: high 100.5 < 101)
    rows.append((100.5, 101.5, 100.2, 101.2))  # triggers add-on at 101, stays above BE
    rows.append((100.8, 101.0, 99.9, 100.0))   # hits BE stop 100
    df = _engine_df(rows, atr=1.0)
    sig = pd.Series([0, 0, 1, 0, 0, 0], index=df.index)
    spec = _spec(add_on={"trigger_r": 1.0, "size_r": 0.5, "move_stop_be": True})
    trades = swing.run_symbol_variant(df, sig, spec, "EURUSD", _cost(swap=0.0), "E")
    assert len(trades) == 1
    tr = trades[0]
    assert tr["addon_triggered"] is True
    assert tr["addon_fill"] == 101.0
    assert tr["exit_reason"] in ("stop", "stop_after_addon")
    assert tr["gross_r"] == pytest.approx(-0.5, abs=1e-4)
    assert tr["legs"] == 2


def test_addon_then_target_gives_2_5r():
    rows = [(100, 100.5, 99.5, 100)] * 3
    rows.append((100, 100.5, 99.5, 100))       # entry bar
    rows.append((100.5, 101.2, 100.2, 101.0))  # trigger add-on at 101
    rows.append((101.0, 102.2, 100.9, 102.0))  # target 102
    df = _engine_df(rows, atr=1.0)
    sig = pd.Series([0, 0, 1, 0, 0, 0], index=df.index)
    spec = _spec(add_on={"trigger_r": 1.0, "size_r": 0.5, "move_stop_be": True})
    trades = swing.run_symbol_variant(df, sig, spec, "EURUSD", _cost(swap=0.0), "E")
    tr = trades[0]
    assert tr["addon_triggered"] is True
    assert tr["exit_reason"] == "target"
    assert tr["gross_r"] == pytest.approx(2.5, abs=1e-4)


def test_addon_not_triggered_equals_single_leg():
    rows = [(100, 100.5, 99.5, 100)] * 3
    rows.append((100, 100.5, 99.5, 100))          # entry bar
    rows += [(100.0, 100.8, 99.6, 100.2)] * 6     # never reaches +1R (101), time exit
    df = _engine_df(rows, atr=1.0)
    sig = pd.Series([0, 0, 1] + [0] * 7, index=df.index)
    spec_single = _spec()
    spec_addon = _spec(add_on={"trigger_r": 1.0, "size_r": 0.5, "move_stop_be": True})
    tr1 = swing.run_symbol_variant(df, sig, spec_single, "EURUSD", _cost(), "S")[0]
    tr2 = swing.run_symbol_variant(df, sig, spec_addon, "EURUSD", _cost(), "E")[0]
    assert tr2["addon_triggered"] is False
    assert tr2["gross_r"] == pytest.approx(tr1["gross_r"], abs=1e-4)
    assert tr2["net_r"] == pytest.approx(tr1["net_r"], abs=1e-4)


def test_costs_use_measured_flag_and_swap_per_day():
    rows = [(100, 100.5, 99.5, 100)] * 10
    df = _engine_df(rows, atr=1.0)
    sig = pd.Series([0, 0, 1] + [0] * 7, index=df.index)
    trades = swing.run_symbol_variant(df, sig, _spec(max_hold_days=5), "BTCUSD",
                                      _cost(spread=0.0000283, comm=0.002, swap=0.0), "T")
    tr = trades[0]
    assert tr["measured"] is False  # passed custom dict; flag preserved
    assert tr["days_held"] == pytest.approx(5.0)
    expected = (0.0000283 + 0.002 + 0.0) / 0.01
    assert tr["cost_r"] == pytest.approx(expected, abs=1e-3)
    # real core costs: BTCUSD measured, EURUSD assumption
    from liquidity_desk.core.costs import symbol_costs
    assert symbol_costs("BTCUSD")["measured"] is True
    assert symbol_costs("EURUSD")["measured"] is False


def test_daily_pnl_sums_to_trade_net_r():
    rows = [(100, 100.5, 99.5, 100)] * 3
    rows.append((100, 100.5, 99.5, 100))
    rows.append((100.5, 102.5, 100.2, 102.2))
    df = _engine_df(rows, atr=1.0)
    sig = pd.Series([0, 0, 1, 0, 0], index=df.index)
    trades = swing.run_symbol_variant(df, sig, _spec(), "EURUSD", _cost(), "T")
    closes = {"EURUSD": swing.daily_close_series(df)}
    pnl, lev = swing.build_daily_pnl(trades, closes)
    assert abs(float(pnl.sum()) - sum(t["net_r"] for t in trades)) < 0.05
    assert float(lev.max()) > 0
    rets, info = swing.capped_returns(pnl, lev, risk_fraction=0.005, max_leverage=2.0)
    assert "max_gross_leverage_uncapped" in info
    assert float(rets.abs().max()) <= 0.5


# ── метрики, DSR, PBO, FDR ──────────────────────────────────────────────────
def test_perf_metrics_basic_and_cagr_note():
    idx = pd.date_range("2026-01-01", periods=60, freq="D", tz="UTC")
    r = pd.Series([0.001, -0.0005] * 30, index=idx)
    m = swing.perf_metrics(r)
    assert m["n_days"] == 60
    assert m["cagr"] is None
    assert "not annualised" in m["cagr_note"]
    assert m["sharpe"] is not None and m["max_dd"] <= 0


def test_deflated_sharpe_and_pbo_planted_vs_noise():
    rng = np.random.default_rng(123)
    T = 400
    noise = rng.normal(0, 0.01, size=(T, 7))
    edge = rng.normal(0.0015, 0.01, size=T)
    mat = pd.DataFrame(np.column_stack([noise, edge]),
                       columns=[f"n{i}" for i in range(7)] + ["edge"],
                       index=pd.date_range("2025-01-01", periods=T, freq="D", tz="UTC"))
    dsr = swing.deflated_sharpe(mat, n_trials=8)
    assert dsr["best_variant"] == "edge"
    assert dsr["dsr"] > 0.9
    pbo = swing.pbo_cscv(mat, blocks=8)
    assert pbo["pbo"] < 0.25
    assert pbo["n_splits"] == 70  # C(8,4)
    noise_mat = pd.DataFrame(noise, columns=[f"n{i}" for i in range(7)],
                             index=mat.index)
    pbo_noise = swing.pbo_cscv(noise_mat, blocks=8)
    assert 0.1 <= pbo_noise["pbo"] <= 0.9
    dsr_noise = swing.deflated_sharpe(noise_mat, n_trials=7)
    assert dsr_noise["dsr"] < 0.8


def test_bh_fdr_known_values():
    p = [0.01, 0.02, 0.03, 0.04, 0.05]
    q = swing.bh_fdr(p)
    expected = [0.05, 0.05, 0.05, 0.05, 0.05]
    for a, b in zip(q, expected):
        assert a == pytest.approx(b, abs=1e-9)


def test_tsmom_weights_shift_and_leverage_cap():
    # two synthetic D1 series with long history and clear trend
    n = 400
    idx = pd.date_range("2020-01-01", periods=n, freq="D", tz="UTC")
    up = pd.Series(np.linspace(100, 200, n), index=idx)
    down = pd.Series(np.linspace(200, 100, n), index=idx)
    universe = {}
    for sym, s in (("UP", up), ("DOWN", down)):
        df = pd.DataFrame({"open": s, "high": s * 1.001, "low": s * 0.999,
                           "close": s, "volume": 1.0}, index=idx)
        universe[sym] = {"d1": df, "h1": pd.DataFrame(), "h4": pd.DataFrame(),
                         "cost": {"spread_pct": 0.0001, "commission_pct": 0.0001,
                                  "swap_pct_per_day": 0.00002, "slippage_pct": 0.0,
                                  "measured": False, "source": "test"},
                         "crypto": False}
    res = swing.run_tsmom(universe, swing.TSMOM_SPEC)
    assert res["rebalances"] > 10
    assert float(res["gross_leverage"].max()) <= 2.0 + 1e-9
    # weights are shifted: first row has no position
    assert float(res["weights"].iloc[0].abs().sum()) == 0.0
    assert (res["daily"] <= res["daily_gross"] + 1e-12).all()
    assert float(res["tx_cost"].sum()) > 0


def test_minor_ohlc_inconsistency_repaired_and_counted():
    idx = pd.date_range("2026-01-05", periods=3, freq="D", tz="UTC")
    df = pd.DataFrame({
        "open": [100.0, 100.0, 100.0], "high": [101.0, 100.5, 101.0],
        "low": [99.0, 99.0, 99.0], "close": [100.2, 100.6, 100.2],
        "volume": [1.0, 1.0, 1.0],
    }, index=idx)
    now = _ts(2026, 1, 10).timestamp()
    clean, rep = swing.sanitize_bars(df, "EURUSD", "1d", now_ts=now)
    assert rep["repaired_ohlc_minor"] == 1
    assert rep["removed_invalid_ohlc"] == 0
    assert len(clean) == 3
    assert clean["high"].iloc[1] >= clean["close"].iloc[1]
