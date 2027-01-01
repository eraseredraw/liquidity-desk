"""MQL/ICT-примитивы в конвейере гипотез: breakout_retest (лимит на границе
диапазона), orb_breakout (NR4/NR7), choch_fvg_fade (фрактал 2/2 без
look-ahead, CHoCH, FVG-лимит), sweep_continuation (Asia range / прошлый день).
Тесты проверяют валидацию, point-in-time (truncation), лимитный вход/окно,
stop-first и истечение окна."""
from __future__ import annotations

import math
from datetime import datetime, timezone

import numpy as np
import pytest

from liquidity_desk.desk import hypotheses as hyp


def _ts(year, month, day, hour=0, minute=0):
    return int(datetime(year, month, day, hour, minute, tzinfo=timezone.utc).timestamp())


def _bar(t, o, h, l, c, v=100.0):
    return {"time": int(t), "open": float(o), "high": float(h),
            "low": float(l), "close": float(c), "volume": float(v)}


def _defn(hid="h_mql", *, entry, stop=None, target=None, hold=32, direction="both",
          tf="15m", symbols=None, filters=None, execution="market", family="breakout",
          horizon="intraday", notes="test"):
    return {
        "id": hid,
        "title": hid,
        "family": family,
        "horizon": horizon,
        "tf": tf,
        "symbols": list(symbols or ["ALL"]),
        "direction": direction,
        "entry": entry,
        "stop": stop or {"type": "atr_multiple", "k": 1.0, "atr_period": 14},
        "target": target or {"type": "r_multiple", "r": 2.0},
        "hold_bars": hold,
        "execution": execution,
        "filters": filters or {},
        "notes": notes,
        "registered_at": "2027-01-02",
    }


def _cost_fn(symbol, entry, stop, days, execution):
    return {"cost_r": 0.0, "measured": False, "source": "test", "cost_model": "test"}


def _series_15m(bars, t0=None):
    t0 = _ts(2025, 1, 1) if t0 is None else t0
    return [_bar(t0 + i * 900, *b) for i, b in enumerate(bars)]


# ── 1. схема и дефолты ──────────────────────────────────────────────────────

def test_validation_and_defaults_for_mql_primitives():
    ok_defs = [
        _defn("h_ret", entry={"type": "breakout_retest", "lookback": 20,
                              "window_hours": 12}),
        _defn("h_orb", entry={"type": "orb_breakout", "session_open_utc": "07:00",
                              "or_bars": 4, "nr_days": 4}),
        _defn("h_chf", entry={"type": "choch_fvg_fade", "pivot_left": 2,
                              "pivot_right": 2, "max_wait_bars": 8,
                              "window_hours": 12},
              stop={"type": "swing_extreme", "lookback": 10, "buffer_atr": 0.1}),
        _defn("h_swp", entry={"type": "sweep_continuation", "ref": "asia_range",
                              "asia_start": "00:00", "asia_end": "07:00"}),
    ]
    for d in ok_defs:
        assert hyp.validate_hypothesis(d) == [], d["id"]

    # дефолты применяются нормализацией
    norm_orb = hyp._normalize_definition(
        _defn("h_orb", entry={"type": "orb_breakout"}))
    assert norm_orb["entry"] == {"type": "orb_breakout", "session_open_utc": "07:00",
                                 "or_bars": 4, "nr_days": 4}
    norm_chf = hyp._normalize_definition(
        _defn("h_chf", entry={"type": "choch_fvg_fade"}))
    assert norm_chf["entry"] == {"type": "choch_fvg_fade", "pivot_left": 2,
                                 "pivot_right": 2, "max_wait_bars": 8,
                                 "window_hours": 12}
    norm_swp = hyp._normalize_definition(
        _defn("h_swp", entry={"type": "sweep_continuation"}))
    assert norm_swp["entry"] == {"type": "sweep_continuation",
                                 "ref": "asia_range", "asia_start": "00:00",
                                 "asia_end": "07:00"}
    assert hyp._normalize_definition(
        _defn("h_ret", entry={"type": "breakout_retest"}))["entry"] == {
            "type": "breakout_retest", "lookback": 20, "window_hours": 12}

    bad = [
        (_defn("h_b1", entry={"type": "breakout_retest", "lookback": 1,
                              "window_hours": 0}), ("lookback", "window_hours")),
        (_defn("h_b2", entry={"type": "orb_breakout", "session_open_utc": "7:00",
                              "or_bars": 1, "nr_days": 1}),
         ("session_open_utc", "or_bars", "nr_days")),
        (_defn("h_b3", entry={"type": "orb_breakout"}, tf="1h"), ("15m",)),
        (_defn("h_b4", entry={"type": "choch_fvg_fade", "pivot_left": 0,
                              "pivot_right": 11, "max_wait_bars": 0,
                              "window_hours": 73}),
         ("pivot_left", "pivot_right", "max_wait_bars", "window_hours")),
        (_defn("h_b5", entry={"type": "sweep_continuation", "ref": "weekly",
                              "asia_start": "08:00", "asia_end": "07:00"}),
         ("ref", "asia_start")),
    ]
    for d, needles in bad:
        errs = "\n".join(hyp.validate_hypothesis(d))
        for needle in needles:
            assert needle in errs, (d["id"], needle, errs)


def test_registry_loads_new_mql_hypotheses():
    defs = hyp.load_registry()
    ids = {d["id"] for d in defs}
    expected = {
        "h1_xau_gold_breakout", "h1_xau_gold_breakout_retest",
        "m15_orb_nr4_london_2r", "m15_orb_nr7_london_3r", "m15_orb_nr4_ny_2r",
        "m15_choch_fvg_fade_2r", "m15_sweep_asia_cont_2r", "m15_sweep_pd_cont_2r",
    }
    assert expected <= ids
    assert len(defs) >= 58
    for d in defs:
        if d["id"] in expected:
            assert d["registered_at"] == "2027-01-02"


# ── 2. breakout_retest: лимит на границе диапазона ──────────────────────────

def _retest_setup():
    return (
        [(100, 101, 99, 100)] * 20
        + [(100, 103, 100, 102.5)]     # 20: close 102.5 > prior high 101
    )


def test_breakout_retest_limit_at_range_boundary_and_target():
    bars = _retest_setup() + [
        (102.5, 103, 101.5, 102.5),    # 21: no touch
        (102, 103, 100.8, 101.5),      # 22: touch 101 → fill
        (101.5, 112, 101, 111),        # 23: target
        (111, 112, 110, 111),
    ]
    prep = hyp.prepare_bars(_series_15m(bars), "15m")
    d = _defn("h_ret", entry={"type": "breakout_retest", "lookback": 20,
                              "window_hours": 1},
              stop={"type": "atr_multiple", "k": 1.5, "atr_period": 14}, hold=10)
    res = hyp.run_symbol(d, "XAUUSD", prep, cost_fn=_cost_fn)
    assert len(res["trades"]) == 1
    tr = res["trades"][0]
    atr = float(prep["atr14"][20])
    assert tr["signal_bar_time"] == int(prep["times"][20])
    assert tr["entry_bar_time"] == int(prep["times"][22])
    assert tr["entry"] == pytest.approx(101.0)
    assert tr["stop"] == pytest.approx(101.0 - 1.5 * atr)
    assert tr["target"] == pytest.approx(101.0 + 3.0 * atr)
    assert tr["exit_reason"] == "target"
    assert tr["gross_r"] == pytest.approx(2.0, abs=1e-3)

    # без касания границы в окне 1ч (4 бара) заявка истекает
    bars_exp = _retest_setup() + [
        (102.5, 103, 101.5, 102.5),
        (102.5, 103, 101.5, 102.5),
        (102.5, 103, 101.5, 102.5),
        (102.5, 103, 101.5, 102.5),
        (102.5, 103, 100.5, 102.0),    # возврат после окна
    ]
    prep_e = hyp.prepare_bars(_series_15m(bars_exp), "15m")
    assert hyp.run_symbol(d, "XAUUSD", prep_e, cost_fn=_cost_fn)["trades"] == []


def test_breakout_retest_stop_first_and_gap_fill_at_limit():
    bars = _retest_setup() + [
        (100.5, 101, 97, 99),          # 21: касание лимита и стоп в одном баре
        (99, 100, 98, 99),
    ]
    prep = hyp.prepare_bars(_series_15m(bars), "15m")
    d = _defn("h_ret", entry={"type": "breakout_retest", "lookback": 20,
                              "window_hours": 1}, hold=10)
    tr = hyp.run_symbol(d, "XAUUSD", prep, cost_fn=_cost_fn)["trades"][0]
    assert tr["entry_bar_time"] == int(prep["times"][21])
    assert tr["entry"] == pytest.approx(101.0)
    assert tr["exit_reason"] == "stop"
    assert tr["gross_r"] == pytest.approx(-1.0, abs=1e-3)

    # гэп ниже лимита: исполнение по лимиту 101 без улучшения
    bars_gap = _retest_setup() + [
        (99, 99.5, 97, 98),            # open 99 < 101, low 97 < стоп
        (98, 99, 97, 98),
    ]
    prep_g = hyp.prepare_bars(_series_15m(bars_gap), "15m")
    tr_g = hyp.run_symbol(d, "XAUUSD", prep_g, cost_fn=_cost_fn)["trades"][0]
    assert tr_g["entry"] == pytest.approx(101.0)
    assert tr_g["exit_reason"] == "stop"


# ── 3. ORB NR4/NR7 ──────────────────────────────────────────────────────────

def _orb_day_bars(t0_day, high, low, n=5):
    """n баров дня: первый задаёт high/low дня, остальные плоские."""
    out = []
    for k in range(n):
        t = t0_day + k * 900
        if k == 0:
            out.append(_bar(t, 100, high, low, 100))
        else:
            out.append(_bar(t, 100, 100.5, 99.5, 100))
    return out


def _orb_prep(narrow=True, short=False):
    day = _ts(2025, 1, 6)  # понедельник
    bars = []
    ranges = [(105, 95), (104, 96), (103, 97), (102, 98)]
    if not narrow:
        ranges[-1] = (110, 90)
    for k, (hi, lo) in enumerate(ranges):
        bars += _orb_day_bars(day + (k - 4) * 86400, hi, lo)
    s = day + 7 * 3600
    orb = [(100, 101, 99, 100), (100, 101.5, 99.5, 100.5),
           (100, 101, 99.5, 100.5), (100, 101.5, 99, 100)]
    bars += [_bar(s + k * 900, *orb[k]) for k in range(4)]
    if short:
        bars.append(_bar(s + 4 * 900, 100, 100.5, 98.5, 98.8))   # 08:00 close < 99
        bars.append(_bar(s + 5 * 900, 98.8, 99, 96, 96.5))
    else:
        bars.append(_bar(s + 4 * 900, 100, 102, 100, 101.8))     # 08:00 close > 101.5
        bars.append(_bar(s + 5 * 900, 101.8, 103, 101.5, 102.5))
        bars.append(_bar(s + 6 * 900, 102.5, 110, 102, 109))
    return bars, s + 4 * 900


def test_orb_opening_range_signal_first_breakout_and_nr_filter():
    bars, sig_time = _orb_prep(narrow=True)
    prep = hyp.prepare_bars(bars, "15m")
    sig_idx = int(np.where(prep["times"] == sig_time)[0][0])
    d = _defn("h_orb", entry={"type": "orb_breakout", "session_open_utc": "07:00",
                              "or_bars": 4, "nr_days": 4}, hold=10)
    # до 08:00 сигналов нет, на 08:00 первый пробой вверх
    assert all(hyp.signal_at(prep, d, i) == 0 for i in range(1, sig_idx))
    assert hyp.signal_at(prep, d, sig_idx) == 1
    # повторный close выше ORB на следующем баре не даёт второй сигнал
    assert hyp.signal_at(prep, d, sig_idx + 1) == 0
    assert hyp._orb_signal_arrays(prep, d["entry"])[sig_idx] == 1

    # вход по open следующего бара, цель 2R достигнута
    res = hyp.run_symbol(d, "XAUUSD", prep, cost_fn=_cost_fn)
    assert len(res["trades"]) == 1
    tr = res["trades"][0]
    assert tr["signal_bar_time"] == int(sig_time)
    assert tr["entry_bar_time"] == int(sig_time + 900)
    assert tr["entry"] == pytest.approx(101.8)
    assert tr["exit_reason"] == "target"

    # вчерашний день не NR4 → сигнала нет
    bars_wide, sig_time_w = _orb_prep(narrow=False)
    prep_w = hyp.prepare_bars(bars_wide, "15m")
    idx_w = int(np.where(prep_w["times"] == sig_time_w)[0][0])
    assert hyp.signal_at(prep_w, d, idx_w) == 0
    assert not hyp._nr_day_ok(prep_w, int(sig_time_w // 86400), 4)

    # короткая сторона: пробой вниз ORB
    bars_s, sig_time_s = _orb_prep(narrow=True, short=True)
    prep_s = hyp.prepare_bars(bars_s, "15m")
    idx_s = int(np.where(prep_s["times"] == sig_time_s)[0][0])
    assert hyp.signal_at(prep_s, d, idx_s) == -1


# ── 4. CHoCH + FVG fade ─────────────────────────────────────────────────────

def _choch_series(*, early_break=False, short=False):
    bars = [(100, 100.5, 99.5, 100)] * 10
    if short:
        bars += [
            (100, 100.5, 95, 99),          # 10: pivot low 95
            (99, 100, 98, 98.5),           # 11
            (98.5, 99.5, 98, 99),          # 12: pivot low 95 подтверждён
            (99, 99, 96, 96.2),            # 13: CHoCH вниз (close < 95? нет)
        ]
        return bars
    bars += [
        (100, 105, 99.5, 101),             # 10: pivot high 105
        (101, 102, 100, 101.5),            # 11
        (101.5, 102, 100.5, 101),          # 12: pivot high 105 подтверждён
    ]
    if early_break:
        bars += [
            (101, 106, 101, 106),          # 12-й? следующий бар: close > 105
            (106, 107, 105.5, 106.5),
            (106.5, 109, 106, 108),
            (108, 108.5, 107, 107.5),
        ]
    else:
        bars += [
            (101, 103, 101, 102.5),        # 13
            (102.5, 106, 102, 105.8),      # 14: CHoCH вверх (close > 105)
            (105.8, 107, 102.5, 106.5),    # 15: без FVG (low 102.5 <= high 13)
            (106.5, 109, 106.5, 108),      # 16: FVG low 106.5 > high 14 106
            (108, 108.5, 107, 107.5),      # 17: нет касания лимита 106.5
            (107.5, 108, 106, 107),        # 18: касание 106.5 → вход
            (107, 108, 106.8, 107.5),
        ]
    return bars


def test_choch_fvg_signal_pivot_confirmation_and_limit_entry():
    bars = _choch_series()
    prep = hyp.prepare_bars(_series_15m(bars), "15m")
    d = _defn("h_chf", entry={"type": "choch_fvg_fade", "pivot_left": 2,
                              "pivot_right": 2, "max_wait_bars": 8,
                              "window_hours": 12},
              stop={"type": "swing_extreme", "lookback": 10, "buffer_atr": 0.1},
              hold=10, family="pullback")
    side, lim = hyp._choch_fvg_arrays(prep, d["entry"])
    assert list(side[13:16]) == [0, 0, 0]
    assert side[16] == 1 and lim[16] == pytest.approx(106.5)
    assert hyp.signal_at(prep, d, 16) == 1
    assert hyp.signal_at(prep, d, 17) == 0

    res = hyp.run_symbol(d, "XAUUSD", prep, cost_fn=_cost_fn)
    assert len(res["trades"]) == 1
    tr = res["trades"][0]
    atr = float(prep["atr14"][16])
    swing_low = float(prep["l"][7:17].min())
    assert tr["signal_bar_time"] == int(prep["times"][16])
    assert tr["entry_bar_time"] == int(prep["times"][18])
    assert tr["entry"] == pytest.approx(106.5)
    assert tr["stop"] == pytest.approx(swing_low - 0.1 * atr)
    assert tr["target"] == pytest.approx(106.5 + 2.0 * (106.5 - tr["stop"]))

    # окно 0.25ч = 1 бар: касания на 17 нет → заявка истекает
    d_exp = _defn("h_chf", entry={"type": "choch_fvg_fade", "pivot_left": 2,
                                  "pivot_right": 2, "max_wait_bars": 8,
                                  "window_hours": 1},
                  stop={"type": "swing_extreme", "lookback": 10, "buffer_atr": 0.1},
                  hold=10, family="pullback")
    bars_exp = _choch_series()[:18] + [(107.5, 108, 107.2, 107.6)]
    prep_exp = hyp.prepare_bars(_series_15m(bars_exp), "15m")
    assert hyp.run_symbol(d_exp, "XAUUSD", prep_exp,
                          cost_fn=_cost_fn)["trades"] == []


def test_choch_fvg_stop_first_on_fill_bar_and_no_premature_pivot():
    bars = _choch_series()[:18] + [(107.5, 108, 95, 96)]
    prep = hyp.prepare_bars(_series_15m(bars), "15m")
    d = _defn("h_chf", entry={"type": "choch_fvg_fade", "pivot_left": 2,
                              "pivot_right": 2, "max_wait_bars": 8,
                              "window_hours": 12},
              stop={"type": "swing_extreme", "lookback": 10, "buffer_atr": 0.1},
              hold=10, family="pullback")
    tr = hyp.run_symbol(d, "XAUUSD", prep, cost_fn=_cost_fn)["trades"][0]
    assert tr["entry_bar_time"] == int(prep["times"][18])
    assert tr["exit_reason"] == "stop"
    assert tr["gross_r"] == pytest.approx(-1.0, abs=1e-3)


# ── 5. sweep continuation ───────────────────────────────────────────────────

def test_sweep_continuation_asia_and_prior_day():
    day = _ts(2025, 1, 6)
    # Asia range 00:00–07:00: high 105, low 95
    bars = []
    for k in range(28):  # 00:00..06:45
        t = day + k * 900
        if k == 10:
            bars.append(_bar(t, 100, 105, 99, 100))
        elif k == 20:
            bars.append(_bar(t, 100, 101, 95, 100))
        else:
            bars.append(_bar(t, 100, 101, 99, 100))
    # 07:00 снимает high 105 и закрывается выше 105
    bars.append(_bar(day + 7 * 3600, 100, 106, 100, 105.5))
    bars.append(_bar(day + 7 * 3600 + 900, 105.5, 107, 105, 106.5))
    prep = hyp.prepare_bars(bars, "15m")
    d_asia = _defn("h_swp", entry={"type": "sweep_continuation",
                                   "ref": "asia_range",
                                   "asia_start": "00:00", "asia_end": "07:00"})
    idx = int(np.where(prep["times"] == day + 7 * 3600)[0][0])
    assert hyp.signal_at(prep, d_asia, idx - 1) == 0
    assert hyp.signal_at(prep, d_asia, idx) == 1
    assert hyp.signal_at(prep, d_asia, idx + 1) == 0  # только первый пробой дня

    # short: снятие low 95 и close ниже
    bars_s = bars[:28] + [_bar(day + 7 * 3600, 100, 100.5, 94, 94.5),
                          _bar(day + 7 * 3600 + 900, 94.5, 95, 93, 94)]
    prep_s = hyp.prepare_bars(bars_s, "15m")
    assert hyp.signal_at(prep_s, d_asia, idx) == -1

    # prior_day: день 1 снимает high/low завершённого дня 0
    day0_bars = [_bar(day + k * 3600, 100, 105 if k == 1 else 101,
                      95 if k == 2 else 99, 100) for k in range(6)]
    day1_bars = [_bar(day + 86400 + k * 900,
                      100 if k == 0 else 101,
                      106 if k == 0 else 102,
                      100 if k == 0 else 100,
                      105.5 if k == 0 else 101) for k in range(3)]
    prep_pd = hyp.prepare_bars(day0_bars + day1_bars, "15m")
    d_pd = _defn("h_swp", entry={"type": "sweep_continuation", "ref": "prior_day",
                                 "asia_start": "00:00", "asia_end": "07:00"})
    i1 = int(np.where(prep_pd["times"] == day + 86400)[0][0])
    assert hyp.signal_at(prep_pd, d_pd, i1) == 1


# ── 6. анти-утечка: truncation equality ─────────────────────────────────────

def test_mql_signals_causal_truncation_equality():
    rng = np.random.default_rng(17)
    t0 = _ts(2025, 1, 1)
    bars = []
    price = 100.0
    for i in range(800):
        o = price
        c = price * (1.0 + float(rng.normal(0.0, 0.003)))
        h = max(o, c) * (1.0 + abs(float(rng.normal(0.0, 0.0015))))
        lo = min(o, c) * (1.0 - abs(float(rng.normal(0.0, 0.0015))))
        bars.append(_bar(t0 + i * 900, o, h, lo, c, 1000.0))
        price = c
    defs = [
        _defn("h_ret", entry={"type": "breakout_retest", "lookback": 20,
                              "window_hours": 12}),
        _defn("h_orb", entry={"type": "orb_breakout", "session_open_utc": "07:00",
                              "or_bars": 4, "nr_days": 4}),
        _defn("h_chf", entry={"type": "choch_fvg_fade", "pivot_left": 2,
                              "pivot_right": 2, "max_wait_bars": 8,
                              "window_hours": 12},
              stop={"type": "swing_extreme", "lookback": 10, "buffer_atr": 0.1},
              family="pullback"),
        _defn("h_swa", entry={"type": "sweep_continuation", "ref": "asia_range",
                              "asia_start": "00:00", "asia_end": "07:00"}),
        _defn("h_swp", entry={"type": "sweep_continuation", "ref": "prior_day",
                              "asia_start": "00:00", "asia_end": "07:00"}),
    ]
    full = hyp.prepare_bars(bars, "15m")
    cut = 650
    trunc = hyp.prepare_bars(bars[:cut], "15m")
    for d in defs:
        for i in range(1, cut):
            assert hyp.signal_at(full, d, i) == hyp.signal_at(trunc, d, i), (d["id"], i)
    # лимитные цены CHoCH+FVG на усечённых данных совпадают до cut
    _, lim_full = hyp._choch_fvg_arrays(full, defs[2]["entry"])
    _, lim_trunc = hyp._choch_fvg_arrays(trunc, defs[2]["entry"])
    assert np.allclose(lim_full[:cut], lim_trunc, equal_nan=True)
