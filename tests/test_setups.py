"""Tests for setups.py (F3, E1): reversal M5 BOS + breakout H1, tiers + Wilson."""
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.trading.setups as setups
import liquidity_desk.core.signals_log as sl


def _df(highs, lows, closes):
    return pd.DataFrame({
        "open": closes,
        "high": highs,
        "low": lows,
        "close": closes,
    })


def _long_reversal_df(extra_high=None):
    closes = [106, 105, 104, 102, 103, 101, 102, 103, 102, 102, 102, 105]
    lows = [102, 102, 102, 101, 101, 100, 101, 102, 103, 102.5, 102, 102]
    highs = [107, 106, 105, 104, 105, 104, 103, 103, 104, 103, 103, 105]
    if extra_high is not None:
        highs[-1] = extra_high  # unconfirmed spike on the trigger bar
    return _df(highs, lows, closes)


def _short_reversal_df():
    # mirror of the long fixture around 100
    highs = [98, 98, 98, 99, 99, 100, 99, 98, 97, 97.5, 98, 98]
    lows = [93, 94, 95, 96, 95, 96, 97, 97, 96, 97, 97, 95]
    closes = [94, 95, 96, 98, 97, 99, 98, 97, 98, 98, 98, 95]
    return _df(highs, lows, closes)


def test_reversal_long_bos_in_zone():
    setup = setups.reversal_setup(
        _long_reversal_df(), {"level": 101.0, "side": "long"}, atr_value=2.0)
    assert setup is not None
    assert setup["setup"] == "reversal" and setup["side"] == "long"
    assert setup["entry"] == 105.0
    assert setup["bos_level"] == 104.0
    assert setup["sl"] == pytest.approx(100.0 - 0.1 * 2.0)
    risk = setup["entry"] - setup["sl"]
    assert setup["tp"] == pytest.approx(setup["entry"] + 2.0 * risk)
    assert setup["rr"] == 2.0


def test_reversal_short_bos_in_zone():
    setup = setups.reversal_setup(
        _short_reversal_df(), {"level": 99.0, "side": "short"}, atr_value=2.0)
    assert setup is not None
    assert setup["side"] == "short"
    assert setup["entry"] == 95.0
    assert setup["bos_level"] == 96.0
    assert setup["sl"] == pytest.approx(100.0 + 0.1 * 2.0)
    risk = setup["sl"] - setup["entry"]
    assert setup["tp"] == pytest.approx(setup["entry"] - 2.0 * risk)


def test_reversal_requires_zone_touch():
    # zone far away: no touch -> no setup even with BOS
    assert setups.reversal_setup(
        _long_reversal_df(), {"level": 80.0, "side": "long"}, atr_value=2.0) is None


def test_reversal_requires_fresh_bos():
    df = _long_reversal_df().astype(float)
    df.loc[df.index[-1], "close"] = 103.5  # below swing high 104
    assert setups.reversal_setup(
        df, {"level": 101.0, "side": "long"}, atr_value=2.0) is None


def test_reversal_unknown_side_raises():
    with pytest.raises(ValueError):
        setups.reversal_setup(
            _long_reversal_df(), {"level": 101.0, "side": "flat"}, atr_value=2.0)


def test_reversal_zero_atr_returns_none():
    assert setups.reversal_setup(
        _long_reversal_df(), {"level": 101.0, "side": "long"}, atr_value=0.0) is None


def test_no_lookahead_unconfirmed_spike_ignored():
    base = setups.reversal_setup(
        _long_reversal_df(), {"level": 101.0, "side": "long"}, atr_value=2.0)
    spiked = setups.reversal_setup(
        _long_reversal_df(extra_high=200.0), {"level": 101.0, "side": "long"},
        atr_value=2.0)
    # a spike one bar before the trigger is not a confirmed swing (k=2)
    assert base["bos_level"] == spiked["bos_level"] == 104.0
    assert base["entry"] == spiked["entry"]


def test_atr_series_uses_only_past_bars():
    base = _long_reversal_df()
    df = pd.concat([base, base], ignore_index=True)
    a = setups.atr_series(df, 14)
    # first 13 bars have no full ATR window
    assert pd.isna(a.iloc[12])
    assert not pd.isna(a.iloc[13])
    # appending future bars does not change past ATR values
    assert setups.atr_series(df.iloc[:20], 14).iloc[13] == pytest.approx(a.iloc[13])


def test_breakout_short_and_geometry():
    setup = setups.breakout_setup(
        {"c": 98.5}, {"level": 100.0, "side": "long"}, atr=2.0)
    assert setup is not None
    assert setup["side"] == "short" and setup["entry"] == 98.5
    assert setup["sl"] == pytest.approx(98.5 + 1.5 * 2.0)
    assert setup["tp"] == pytest.approx(98.5 - 2.0 * 2.0)
    assert setup["rr"] == pytest.approx(2.0 / 1.5, abs=0.01)


def test_breakout_long_and_geometry():
    setup = setups.breakout_setup(
        {"c": 101.1}, {"level": 100.0, "side": "short"}, atr=2.0)
    assert setup is not None
    assert setup["side"] == "long"
    assert setup["sl"] == pytest.approx(101.1 - 1.5 * 2.0)
    assert setup["tp"] == pytest.approx(101.1 + 2.0 * 2.0)


def test_breakout_needs_band_threshold():
    # 0.5 ATR = 1.0; close 99.1 is inside the band -> no breakdown
    assert setups.breakout_setup(
        {"c": 99.1}, {"level": 100.0, "side": "long"}, atr=2.0) is None
    assert setups.breakout_setup(
        {"c": 100.9}, {"level": 100.0, "side": "short"}, atr=2.0) is None
    assert setups.breakout_setup(
        {"c": 98.0}, {"level": 100.0, "side": "long"}, atr=0.0) is None


def test_breakout_prev_close_requires_fresh_break():
    zone = {"level": 100.0, "side": "long"}
    # previous close already below the band -> chasing, reject
    assert setups.breakout_setup({"c": 98.5}, zone, atr=2.0, prev_close=98.8) is None
    # previous close inside the band -> fresh break, accept
    assert setups.breakout_setup({"c": 98.5}, zone, atr=2.0, prev_close=99.5) is not None


def test_breakout_respects_custom_cfg():
    setup = setups.breakout_setup(
        {"c": 98.5}, {"level": 100.0, "side": "long"}, atr=2.0,
        cfg={"band_atr": 0.2, "sl_atr": 2.0, "tp_atr": 3.0})
    assert setup["sl"] == pytest.approx(98.5 + 4.0)
    assert setup["tp"] == pytest.approx(98.5 - 6.0)
    assert setup["rr"] == 1.5


def test_tier_a_requires_all_conditions():
    setup = {"setup": "breakout", "side": "long"}
    ok = setups.tier_for(setup, {"holdout_ok": True, "veto": False,
                                 "kill_zone": True, "conviction": 2})
    assert ok["tier"] == "A" and not ok["blocking"]
    b = setups.tier_for(setup, {"holdout_ok": False, "veto": False,
                                "kill_zone": True, "conviction": 2})
    assert b["tier"] == "B" and any("холдаут" in x for x in b["blocking"])
    crypto = setups.tier_for(setup, {"holdout_ok": True, "veto": False,
                                     "kill_zone": False, "is_crypto": True,
                                     "conviction": 3})
    assert crypto["tier"] == "A"


def test_tier_c_and_d_without_setup():
    c = setups.tier_for(None, {"direction": "long"})
    d = setups.tier_for(None, {})
    assert c["tier"] == "C" and d["tier"] == "D"


def test_tier_stats_wilson_and_measurable():
    rows = []
    for i in range(3):
        rows.append({"tier": "A", "status": "win" if i < 2 else "loss",
                     "r": 1.5 if i < 2 else -1.0})
    rows.append({"tier": "B", "status": "win", "r": 1.0})
    st = setups.tier_stats(rows)
    a = st["A"]
    assert a["n_closed"] == 3 and a["wins"] == 2 and a["winrate"] == 66.7
    lo, hi = sl.wilson(2, 3)
    assert (a["ci_low"], a["ci_high"]) == (round(lo * 100, 1), round(hi * 100, 1))
    assert a["measurable"] is False
    assert a["expectancy_r"] == pytest.approx((1.5 + 1.5 - 1.0) / 3, abs=0.001)
    assert st["C"]["n_closed"] == 0 and st["C"]["winrate"] is None

    many = [{"tier": "A", "status": "win", "r": 1.0} for _ in range(10)]
    assert setups.tier_stats(many)["A"]["measurable"] is True


def test_defaults_match_acceptance_numbers():
    assert setups.DEFAULTS["breakout"]["band_atr"] == 0.5
    assert setups.DEFAULTS["breakout"]["sl_atr"] == 1.5
    assert setups.DEFAULTS["breakout"]["tp_atr"] == 2.0
