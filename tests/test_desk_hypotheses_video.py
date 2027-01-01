"""Видео-методы в конвейере гипотез: no_wick_retest (лимит на open, окно 24ч),
poc_retest (volume/TPO, point-in-time), стоп candle_extreme, цель
liquidity_extreme и claim-check «9 из 10 возврат к свече за сутки»."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import numpy as np
import pytest

from liquidity_desk.desk import hypotheses as hyp


def _ts(year, month, day, hour=0, minute=0):
    return int(datetime(year, month, day, hour, minute, tzinfo=timezone.utc).timestamp())


def _bar(t, o, h, l, c, v=100.0):
    return {"time": int(t), "open": float(o), "high": float(h),
            "low": float(l), "close": float(c), "volume": float(v)}


def _defn(hid="h_video", *, entry, stop=None, target=None, hold=24, direction="both",
          tf="15m", symbols=None, filters=None, execution="market", family="pullback",
          horizon="intraday", notes="test", breakeven=None):
    out = {
        "id": hid,
        "title": hid,
        "family": family,
        "horizon": horizon,
        "tf": tf,
        "symbols": list(symbols or ["ALL"]),
        "direction": direction,
        "entry": entry,
        "stop": stop or {"type": "candle_extreme", "buffer_atr": 1.0},
        "target": target or {"type": "liquidity_extreme", "lookback": 20},
        "hold_bars": hold,
        "execution": execution,
        "filters": filters or {},
        "notes": notes,
        "registered_at": "2027-01-01",
    }
    if breakeven is not None:
        out["breakeven"] = breakeven
    return out


def _cost_fn(symbol, entry, stop, days, execution):
    return {"cost_r": 0.0, "measured": False, "source": "test", "cost_model": "test"}


def _series_15m(bars):
    t0 = _ts(2025, 1, 1)
    return [_bar(t0 + i * 900, *b) for i, b in enumerate(bars)]


# ── 1. схема ────────────────────────────────────────────────────────────────

def test_validation_and_defaults_for_new_primitives():
    nowick = _defn("h_nowick", entry={"type": "no_wick_retest"},
                   stop={"type": "candle_extreme"})
    poc = _defn("h_poc", entry={"type": "poc_retest"},
                stop={"type": "atr_multiple", "k": 1.5})
    assert hyp.validate_hypothesis(nowick) == []
    assert hyp.validate_hypothesis(poc) == []

    norm = hyp._normalize_definition(nowick)
    assert norm["entry"] == {"type": "no_wick_retest", "window_hours": 24,
                             "max_wick_frac": 0.0, "min_body_atr": 0.0}
    assert norm["stop"] == {"type": "candle_extreme", "buffer_atr": 0.5}
    assert norm["target"] == {"type": "liquidity_extreme", "lookback": 20}
    norm_poc = hyp._normalize_definition(poc)
    assert norm_poc["entry"] == {"type": "poc_retest", "method": "volume",
                                 "lookback": 20, "bins": 50}
    assert norm_poc["stop"]["atr_period"] == 14

    bad_nowick = _defn("h_bad", entry={"type": "no_wick_retest", "window_hours": 0,
                                       "max_wick_frac": 0.9, "min_body_atr": -1})
    errs = "\n".join(hyp.validate_hypothesis(bad_nowick))
    assert "window_hours" in errs and "max_wick_frac" in errs and "min_body_atr" in errs

    bad_poc = _defn("h_badp", entry={"type": "poc_retest", "method": "delta",
                                     "lookback": 2, "bins": 5})
    errs = "\n".join(hyp.validate_hypothesis(bad_poc))
    assert "method" in errs and "lookback" in errs and "bins" in errs

    bad_stop = _defn("h_bads", entry={"type": "no_wick_retest"},
                     stop={"type": "candle_extreme", "buffer_atr": 0})
    assert any("buffer_atr" in e for e in hyp.validate_hypothesis(bad_stop))

    bad_target = _defn("h_badt", entry={"type": "no_wick_retest"},
                       target={"type": "liquidity_extreme", "lookback": 1})
    assert any("lookback" in e for e in hyp.validate_hypothesis(bad_target))

    be_ok = _defn("h_be", entry={"type": "no_wick_retest"},
                  breakeven={"at_r": 0.5, "offset_r": 0.0})
    assert hyp.validate_hypothesis(be_ok) == []
    assert hyp._normalize_definition(be_ok)["breakeven"] == {"at_r": 0.5, "offset_r": 0.0}
    be_bad = _defn("h_beb", entry={"type": "no_wick_retest"},
                   breakeven={"at_r": 0.0, "offset_r": 0.5, "x": 1})
    errs = "\n".join(hyp.validate_hypothesis(be_bad))
    assert "breakeven" in errs and "at_r" in errs and "offset_r" in errs


# ── 2. свеча без теней ──────────────────────────────────────────────────────

def test_nowick_signal_detection_bull_bear_and_tolerance():
    bars = _series_15m([
        (100, 101, 99, 100),        # 0 flat
        (100, 104, 100, 103),       # 1 бычья без нижней тени
        (103, 103, 99, 100),        # 2 медвежья без верхней тени
        (100, 103, 99.5, 102),      # 3 бычья с нижней тенью 0.5/3.5=0.143
        (102, 102.5, 99, 100),      # 4 медвежья с верхней тенью 0.143
        (100, 100, 99, 99),         # 5 медвежья без верхней тени (body 1)
        (100, 101, 99, 100),        # 6 flat
    ])
    prep = hyp.prepare_bars(bars, "15m")
    d = _defn(entry={"type": "no_wick_retest", "window_hours": 24,
                     "max_wick_frac": 0.0, "min_body_atr": 0.0})
    assert hyp.signal_at(prep, d, 1) == 1
    assert hyp.signal_at(prep, d, 2) == -1
    assert hyp.signal_at(prep, d, 3) == 0
    assert hyp.signal_at(prep, d, 4) == 0
    assert hyp.signal_at(prep, d, 5) == -1
    assert hyp.signal_at(prep, d, 6) == 0

    d_tol = _defn(entry={"type": "no_wick_retest", "window_hours": 24,
                         "max_wick_frac": 0.5, "min_body_atr": 0.0})
    assert hyp.signal_at(prep, d_tol, 3) == 1
    assert hyp.signal_at(prep, d_tol, 4) == -1

    d_long = _defn(entry={"type": "no_wick_retest"}, direction="long")
    assert hyp.signal_at(prep, d_long, 1) == 1
    assert hyp.signal_at(prep, d_long, 2) == 0

    # порог тела в ATR: 30 плоских баров с диапазоном 2 → ATR14 ≈ 2
    flat = _series_15m([(100, 101, 99, 100)] * 20
                       + [(100, 104, 100, 103)] + [(100, 101, 99, 100)] * 5)
    prep_flat = hyp.prepare_bars(flat, "15m")
    d_strong = _defn(entry={"type": "no_wick_retest", "window_hours": 24,
                            "max_wick_frac": 0.0, "min_body_atr": 1.0})
    assert hyp.signal_at(prep_flat, d_strong, 20) == 1  # тело 3 >= 1×ATR(2)
    d_very_strong = _defn(entry={"type": "no_wick_retest", "window_hours": 24,
                                 "max_wick_frac": 0.0, "min_body_atr": 5.0})
    assert hyp.signal_at(prep_flat, d_very_strong, 20) == 0


def test_candle_extreme_stop_and_liquidity_extreme_target_geometry():
    bars = _series_15m(
        [(100, 101, 99, 100)] * 30
        + [(100, 105, 99, 100), (100, 101, 99, 100), (100, 101, 95, 100)]
        + [(100, 101, 99, 100)] * 10
        + [(100, 103, 100, 102.5)]   # 43: бычья без тени
        + [(100, 100, 97, 97.5)]     # 44: медвежья без тени
    )
    prep = hyp.prepare_bars(bars, "15m")
    atr = float(prep["atr14"][43])
    assert np.isfinite(atr) and atr > 0
    d_long = _defn(entry={"type": "no_wick_retest"},
                   stop={"type": "candle_extreme", "buffer_atr": 1.0},
                   target={"type": "liquidity_extreme", "lookback": 20})
    geo = hyp.compute_geometry(prep, d_long, 43, 1, 100.0)
    assert geo is not None
    assert geo["stop"] == pytest.approx(100.0 - 1.0 * atr)
    assert geo["risk_dist"] == pytest.approx(1.0 * atr)
    # цель — прошлый 20-барный максимум до сигнального бара (105 на баре 30)
    assert geo["target"] == pytest.approx(105.0)

    atr_s = float(prep["atr14"][44])
    geo_s = hyp.compute_geometry(prep, d_long, 44, -1, 100.0)
    assert geo_s is not None
    assert geo_s["stop"] == pytest.approx(100.0 + 1.0 * atr_s)
    # прошлый 20-барный минимум до бара 44 (95 на баре 32)
    assert geo_s["target"] == pytest.approx(95.0)

    # цель не в стороне сделки → None
    d_bad = _defn(entry={"type": "no_wick_retest"},
                  target={"type": "liquidity_extreme", "lookback": 2})
    prep_low = hyp.prepare_bars(
        _series_15m([(100, 101, 99, 100)] * 20 + [(100, 101, 99.5, 100.5)]), "15m")
    assert hyp.compute_geometry(prep_low, d_bad, 20, 1, 101.0) is None


# ── 3. лимитный вход и симуляция выхода ─────────────────────────────────────

def _limit_setup():
    bars = (
        [(100, 101, 99, 100)] * 10
        + [(100, 105, 99, 100)]        # 10: high=105
        + [(100, 101, 99, 100)] * 8
        + [(100, 101, 95, 100)]        # 19: low=95 (в окне 20 баров до сигнала)
        + [(100, 104, 100, 103)]       # 20: бычья без тени, open=low=100
    )
    return bars


def test_no_wick_limit_entry_fills_at_open_after_return():
    bars = _limit_setup() + [
        (103, 103.5, 101, 102),        # 21: возврата нет (low=101 > 100)
        (102, 102.5, 99.5, 101),       # 22: касание лимита 100 → вход
        (101, 106, 100.5, 105),        # 23: цель 105
        (105, 106, 104, 105),          # 24
    ]
    prep = hyp.prepare_bars(_series_15m(bars), "15m")
    d = _defn(entry={"type": "no_wick_retest", "window_hours": 24,
                     "max_wick_frac": 0.0, "min_body_atr": 0.0}, hold=10)
    res = hyp.run_symbol(d, "XAUUSD", prep, cost_fn=_cost_fn)
    assert len(res["trades"]) == 1
    tr = res["trades"][0]
    atr = float(prep["atr14"][20])
    assert tr["signal_bar_time"] == int(prep["times"][20])
    assert tr["entry_bar_time"] == int(prep["times"][22])
    assert tr["entry"] == pytest.approx(100.0)
    assert tr["stop"] == pytest.approx(100.0 - atr)
    assert tr["target"] == pytest.approx(105.0)
    assert tr["exit_reason"] == "target"
    assert tr["exit_price"] == pytest.approx(105.0)
    assert tr["bars_held"] == 2
    assert tr["gross_r"] == pytest.approx(5.0 / atr, rel=1e-3)
    assert tr["net_r"] == pytest.approx(tr["gross_r"], abs=1e-4)


def test_no_wick_limit_window_expires_without_fill():
    bars = _limit_setup() + [
        (103, 103.5, 101.5, 102),      # 21
        (102, 102.5, 101.5, 102),      # 22
        (102, 102.5, 101.5, 102),      # 23
        (102, 102.5, 101.5, 102),      # 24 — окно 1ч = 4 бара истекло
        (102, 102.5, 99.5, 101),       # 25 — возврат ПОСЛЕ окна, не вход
    ]
    prep = hyp.prepare_bars(_series_15m(bars), "15m")
    d = _defn(entry={"type": "no_wick_retest", "window_hours": 1,
                     "max_wick_frac": 0.0, "min_body_atr": 0.0}, hold=10)
    res = hyp.run_symbol(d, "XAUUSD", prep, cost_fn=_cost_fn)
    assert res["trades"] == []


def test_no_wick_limit_stop_first_on_fill_bar_and_gap_conservative():
    # стоп и лимит в одном баре → стоп (stop-first)
    bars = _limit_setup() + [
        (100.5, 100.6, 97, 99),        # 21: касание 100 и стоп 98 в одном баре
        (99, 100, 98, 99),
    ]
    prep = hyp.prepare_bars(_series_15m(bars), "15m")
    d = _defn(entry={"type": "no_wick_retest", "window_hours": 24,
                     "max_wick_frac": 0.0, "min_body_atr": 0.0}, hold=10)
    res = hyp.run_symbol(d, "XAUUSD", prep, cost_fn=_cost_fn)
    tr = res["trades"][0]
    assert tr["entry_bar_time"] == int(prep["times"][21])
    assert tr["exit_reason"] == "stop"
    assert tr["exit_price"] == pytest.approx(tr["stop"])
    assert tr["bars_held"] == 1
    assert tr["gross_r"] == pytest.approx(-1.0, abs=1e-3)

    # гэп ниже лимита: исполнение по лимиту 100 (без улучшения), не по open 99
    bars_gap = _limit_setup() + [
        (99, 99.5, 97, 98),            # 21: open 99 < лимит 100, low 97 < стоп
        (98, 99, 97, 98),
    ]
    prep_gap = hyp.prepare_bars(_series_15m(bars_gap), "15m")
    res_gap = hyp.run_symbol(d, "XAUUSD", prep_gap, cost_fn=_cost_fn)
    tr_gap = res_gap["trades"][0]
    assert tr_gap["entry"] == pytest.approx(100.0)
    assert tr_gap["exit_reason"] == "stop"

    # гэп-цель в баре входа не засчитывается: open 106 > цели 105, но вход по
    # лимиту 100 произошёл уже после open; выход — таймаут по close 104
    bars_t = _limit_setup() + [
        (106, 106.5, 99.5, 104),       # 21: касание лимита 100 при open 106
        (104, 104.5, 103.5, 104),      # 22
    ]
    prep_t = hyp.prepare_bars(_series_15m(bars_t), "15m")
    d1 = _defn(entry={"type": "no_wick_retest", "window_hours": 24,
                      "max_wick_frac": 0.0, "min_body_atr": 0.0}, hold=1)
    res_t = hyp.run_symbol(d1, "XAUUSD", prep_t, cost_fn=_cost_fn)
    tr_t = res_t["trades"][0]
    assert tr_t["entry_bar_time"] == int(prep_t["times"][21])
    assert tr_t["entry"] == pytest.approx(100.0)
    assert tr_t["exit_reason"] == "timeout"
    assert tr_t["exit_price"] == pytest.approx(104.0)
    atr_t = float(prep_t["atr14"][20])
    assert tr_t["gross_r"] == pytest.approx(4.0 / atr_t, rel=1e-3)



# ── 3b. правило положительного риска (безубыток при +0.5R) ──────────────────

def test_breakeven_stop_moves_to_entry_after_half_r():
    bars = _limit_setup() + [
        (101, 101.5, 99.5, 101),       # 21: касание лимита 100 → вход
        (101, 102, 100.5, 101.5),      # 22: +0.5R = 101 достигнуто → BE со след. бара
        (100.8, 101, 99.8, 100.2),     # 23: возврат к entry 100 → be_stop
    ]
    prep = hyp.prepare_bars(_series_15m(bars), "15m")
    d = _defn(entry={"type": "no_wick_retest", "window_hours": 24,
                     "max_wick_frac": 0.0, "min_body_atr": 0.0},
              hold=10, breakeven={"at_r": 0.5, "offset_r": 0.0})
    res = hyp.run_symbol(d, "XAUUSD", prep, cost_fn=_cost_fn)
    tr = res["trades"][0]
    assert tr["entry_bar_time"] == int(prep["times"][21])
    assert tr["exit_bar_time"] == int(prep["times"][23])
    assert tr["exit_reason"] == "be_stop"
    assert tr["exit_price"] == pytest.approx(100.0)
    assert tr["gross_r"] == pytest.approx(0.0, abs=1e-6)
    assert tr["bars_held"] == 3

    # без правила тот же вход доходит до стопа −1R
    d_no = _defn(entry={"type": "no_wick_retest", "window_hours": 24,
                        "max_wick_frac": 0.0, "min_body_atr": 0.0}, hold=10)
    bars_stop = _limit_setup() + [
        (101, 101.5, 99.5, 101),
        (101, 102, 100.5, 101.5),
        (100.8, 101, 97, 99),
    ]
    prep_s = hyp.prepare_bars(_series_15m(bars_stop), "15m")
    tr_no = hyp.run_symbol(d_no, "XAUUSD", prep_s, cost_fn=_cost_fn)["trades"][0]
    tr_be = hyp.run_symbol(d, "XAUUSD", prep_s, cost_fn=_cost_fn)["trades"][0]
    assert tr_no["exit_reason"] == "stop" and tr_no["gross_r"] == pytest.approx(-1.0, abs=1e-3)
    assert tr_be["exit_reason"] == "be_stop" and tr_be["gross_r"] == pytest.approx(0.0, abs=1e-6)


def test_breakeven_same_bar_trigger_and_stop_is_conservative():
    bars = _limit_setup() + [
        (101, 101.5, 99.5, 101),       # 21: вход по лимиту 100
        (101, 102, 97, 99),            # 22: +0.5R и стоп 98 в одном баре → стоп
    ]
    prep = hyp.prepare_bars(_series_15m(bars), "15m")
    d = _defn(entry={"type": "no_wick_retest", "window_hours": 24,
                     "max_wick_frac": 0.0, "min_body_atr": 0.0},
              hold=10, breakeven={"at_r": 0.5, "offset_r": 0.0})
    tr = hyp.run_symbol(d, "XAUUSD", prep, cost_fn=_cost_fn)["trades"][0]
    assert tr["exit_reason"] == "stop"
    assert tr["exit_price"] == pytest.approx(tr["stop"])
    assert tr["gross_r"] == pytest.approx(-1.0, abs=1e-3)


def test_breakeven_offset_and_target_after_trigger():
    bars = _limit_setup() + [
        (101, 101.5, 99.5, 101),
        (101, 102, 100.5, 101.5),      # триггер +0.5R
        (101, 101.2, 100.2, 100.8),    # возврат к 100.5 → be_stop с offset 0.25R
    ]
    prep = hyp.prepare_bars(_series_15m(bars), "15m")
    d_off = _defn(entry={"type": "no_wick_retest", "window_hours": 24,
                         "max_wick_frac": 0.0, "min_body_atr": 0.0},
                  hold=10, breakeven={"at_r": 0.5, "offset_r": 0.25})
    atr = float(prep["atr14"][20])
    tr = hyp.run_symbol(d_off, "XAUUSD", prep, cost_fn=_cost_fn)["trades"][0]
    assert tr["exit_reason"] == "be_stop"
    assert tr["exit_price"] == pytest.approx(100.0 + 0.25 * atr)
    assert tr["gross_r"] == pytest.approx(0.25, abs=1e-6)

    bars_t = _limit_setup() + [
        (101, 101.5, 99.5, 101),
        (101, 102, 100.5, 101.5),      # триггер +0.5R
        (101, 106, 100.8, 105.5),      # цель 105 → target
    ]
    prep_t = hyp.prepare_bars(_series_15m(bars_t), "15m")
    d_be = _defn(entry={"type": "no_wick_retest", "window_hours": 24,
                        "max_wick_frac": 0.0, "min_body_atr": 0.0},
                 hold=10, breakeven={"at_r": 0.5, "offset_r": 0.0})
    tr_t = hyp.run_symbol(d_be, "XAUUSD", prep_t, cost_fn=_cost_fn)["trades"][0]
    assert tr_t["exit_reason"] == "target"
    assert tr_t["exit_price"] == pytest.approx(105.0)


def test_breakeven_short_side_moves_stop_to_entry():
    prep = hyp.prepare_bars(_series_15m([
        (100, 100.5, 99.5, 100),
        (100, 100.5, 99, 100),         # шорт от 100, +0.5R = 99 достигнуто
        (100, 100.5, 99.5, 100),       # возврат к entry 100 → be_stop
        (100, 100.5, 99.5, 100),
    ]), "15m")
    ex = hyp._simulate_exit(prep, -1, 102.0, 95.0, 1, 3, entry=100.0,
                            breakeven={"at_r": 0.5, "offset_r": 0.0})
    assert ex["reason"] == "be_stop"
    assert ex["exit_index"] == 2
    assert ex["exit_price"] == pytest.approx(100.0)

# ── 4. POC / TPO ────────────────────────────────────────────────────────────

def _poc_prep(zero_volume=False, short=False):
    vol = 0.0 if zero_volume else 10.0
    bars = []
    if short:
        for _ in range(18):
            bars.append((100, 101, 99, 100, vol))
        bars.append((104, 106, 104, 104.2, 0.0 if zero_volume else 1000.0))
        bars.append((103.6, 104.0, 103.4, 103.5, vol))     # 19: close ниже POC
        bars.append((103.8, 106.5, 103.4, 103.5, vol))     # 20: отторжение от POC
        bars.append((103.5, 104, 102, 102.5, vol))
    else:
        for _ in range(19):
            bars.append((100, 101, 99, 100, vol))
        bars.append((104, 106, 104, 106, 0.0 if zero_volume else 1000.0))
        bars.append((106, 106.2, 103.5, 105.8, vol))       # 20: отбой от POC вверх
        bars.append((106, 106, 100, 100.5, vol))
    return hyp.prepare_bars(_series_15m([b[:5] for b in bars]), "15m"), bars


def test_poc_volume_vs_tpo_profiles_and_zero_volume():
    prep, _ = _poc_prep()
    poc_vol = hyp._poc_series(prep, "volume", 20, 50)
    poc_tpo = hyp._poc_series(prep, "tpo", 20, 50)
    assert 103.9 <= poc_vol[20] <= 106.0      # объём сконцентрирован в баре 19
    assert 99.0 <= poc_tpo[20] <= 102.0       # по времени 19 баров у 100–101
    assert np.isnan(poc_vol[19]) and np.isnan(poc_tpo[19])  # окно ещё неполное

    prep0, _ = _poc_prep(zero_volume=True)
    poc_vol0 = hyp._poc_series(prep0, "volume", 20, 50)
    poc_tpo0 = hyp._poc_series(prep0, "tpo", 20, 50)
    assert np.isnan(poc_vol0[20])             # без объёма volume-POC не строится
    assert np.isfinite(poc_tpo0[20])          # TPO работает без объёма


def test_poc_retest_signal_long_short_and_point_in_time():
    prep, _ = _poc_prep()
    poc = float(hyp._poc_series(prep, "volume", 20, 50)[20])
    assert np.isfinite(poc)
    d = _defn("h_poc", entry={"type": "poc_retest", "method": "volume",
                              "lookback": 20, "bins": 50},
              stop={"type": "atr_multiple", "k": 1.5})
    # бар 20: prev close 106 > POC, low 104.5 <= POC, close 105.8 > POC → long
    assert hyp.signal_at(prep, d, 20) == 1

    # шорт: prev close ниже POC, high касается POC, close ниже POC
    prep_s, _ = _poc_prep(short=True)
    poc_s = float(hyp._poc_series(prep_s, "volume", 20, 50)[20])
    assert 103.5 <= poc_s <= 106.0
    assert float(prep_s["c"][19]) < poc_s
    assert hyp.signal_at(prep_s, d, 20) == -1

    # point-in-time: подмена будущих баров не меняет POC и сигнал на баре 20
    prep_mut, raw = _poc_prep()
    raw_mut = list(raw)
    raw_mut[21] = (200, 210, 190, 205, 5000.0)
    raw_mut.append((50, 60, 40, 55, 9000.0))
    prep_mut = hyp.prepare_bars(_series_15m([b[:5] for b in raw_mut]), "15m")
    assert hyp._poc_series(prep_mut, "volume", 20, 50)[20] == pytest.approx(poc)
    assert hyp.signal_at(prep_mut, d, 20) == 1

    # volume-POC на данных без объёма сигналов не даёт, TPO — даёт
    prep0, _ = _poc_prep(zero_volume=True)
    assert hyp.signal_at(prep0, d, 20) == 0
    d_tpo = _defn("h_poct", entry={"type": "poc_retest", "method": "tpo",
                                   "lookback": 20, "bins": 50},
                  stop={"type": "atr_multiple", "k": 1.5})
    assert 99.0 <= hyp._poc_series(prep0, "tpo", 20, 50)[20] < 102.0
    assert hyp.signal_at(prep0, d_tpo, 20) == 0  # бар 20 не касается TPO-POC


def test_signals_are_causal_truncation_equality():
    rng = np.random.default_rng(7)
    bars = []
    price = 100.0
    for i in range(180):
        o = price
        c = price * (1.0 + float(rng.normal(0.0, 0.004)))
        h = max(o, c) * (1.0 + abs(float(rng.normal(0.0, 0.002))))
        lo = min(o, c) * (1.0 - abs(float(rng.normal(0.0, 0.002))))
        if i % 17 == 0:
            lo = o  # вбросить свечу без нижней тени
        bars.append(_bar(_ts(2025, 1, 1) + i * 900, o, h, lo, c, 1000.0))
        price = c
    defs = [
        _defn("h_a", entry={"type": "no_wick_retest", "window_hours": 24,
                            "max_wick_frac": 0.0, "min_body_atr": 0.0}),
        _defn("h_b", entry={"type": "poc_retest", "method": "volume",
                            "lookback": 20, "bins": 50},
              stop={"type": "atr_multiple", "k": 1.5}),
        _defn("h_c", entry={"type": "poc_retest", "method": "tpo",
                            "lookback": 20, "bins": 50},
              stop={"type": "atr_multiple", "k": 1.5}),
    ]
    full = hyp.prepare_bars(bars, "15m")
    cut = 120
    trunc = hyp.prepare_bars(bars[:cut], "15m")
    for d in defs:
        for i in range(1, cut):
            assert hyp.signal_at(full, d, i) == hyp.signal_at(trunc, d, i), (d["id"], i)


# ── 5. claim-check ──────────────────────────────────────────────────────────

def test_wilson_ci_known_values():
    assert hyp._wilson_ci(0, 0) == (None, None)
    lo, hi = hyp._wilson_ci(9, 10)
    assert lo == pytest.approx(0.5958, abs=0.005)
    assert hi == pytest.approx(0.9821, abs=0.005)
    lo0, hi0 = hyp._wilson_ci(0, 10)
    assert lo0 == 0.0 and 0.25 < hi0 < 0.35


def test_nowick_return_stats_counts_and_censoring():
    flat = (100, 101, 99, 100)
    bars = [flat] * 60
    bars[20] = (100, 102, 100, 101.5)          # бычья без тени, лимит 100
    for k in range(21, 25):
        bars[k] = (101, 102, 100.5, 101.5)     # возврата нет
    bars[23] = (101, 102, 100.0, 101.5)        # возврат на 100 → hit
    bars[30] = (100, 100, 98, 98.5)            # медвежья без тени, лимит 100
    for k in range(31, 35):
        bars[k] = (98, 99.5, 97.5, 98.5)       # high < 100 → miss
    bars[58] = (100, 102, 100, 101.5)          # окно неполное → censored
    prep = hyp.prepare_bars(_series_15m(bars), "15m")
    st = hyp.nowick_return_stats(prep, window_hours=1.0)
    assert st["window_bars"] == 4
    assert st["n"] == 2 and st["hits"] == 1
    assert st["hit_rate"] == pytest.approx(0.5)
    assert st["bull_n"] == 1 and st["bull_hits"] == 1
    assert st["bear_n"] == 1 and st["bear_hits"] == 0
    assert st["censored"] == 1
    assert st["ci_low"] < 0.5 < st["ci_high"]
    # базовая частота возврата к open любой свечи с телом за то же окно
    assert st["baseline_n"] >= 10
    assert 0.0 < st["baseline_rate"] < 1.0

    # пул по двум символам через bars_provider
    bars2 = _series_15m(bars)
    provider = lambda symbol, tf: bars2 if symbol == "XAUUSD" else []
    res = hyp.claim_check_nowick(provider, tf="15m", symbols=["XAUUSD", "BTCUSD"],
                                 window_hours=1.0)
    assert res["pooled"]["n"] == 2 and res["pooled"]["hits"] == 1
    assert res["pooled"]["baseline_n"] > 0
    assert res["pooled"]["baseline_ci_low"] is not None
    assert res["per_symbol"]["BTCUSD"]["n"] == 0
    assert res["per_symbol"]["XAUUSD"]["n"] == 2


# ── 6. сквозной прогон реестра с новыми примитивами ─────────────────────────

def test_run_registry_with_new_primitives(tmp_path):
    rng = np.random.default_rng(11)
    t0 = _ts(2025, 1, 1)
    bars_by_symbol = {}
    for j, sym in enumerate(hyp.ALL_SYMBOLS):
        bars = []
        price = 100.0 + j
        for i in range(400):
            o = price
            c = price * (1.0 + float(rng.normal(0.0005, 0.004)))
            h = max(o, c) * (1.0 + abs(float(rng.normal(0.0, 0.002))))
            lo = min(o, c) * (1.0 - abs(float(rng.normal(0.0, 0.002))))
            if i % 23 == 0:
                lo = o
            elif i % 29 == 0:
                h = o
            vol = 1000.0 if sym in ("XAUUSD", "BTCUSD") else 0.0
            bars.append(_bar(t0 + i * 900, o, h, lo, c, vol))
            price = c
        bars_by_symbol[sym] = bars

    defs = [
        _defn("h_nowick", entry={"type": "no_wick_retest", "window_hours": 24,
                                 "max_wick_frac": 0.0, "min_body_atr": 0.0}),
        _defn("h_pocv", entry={"type": "poc_retest", "method": "volume",
                               "lookback": 20, "bins": 50},
              stop={"type": "atr_multiple", "k": 1.5}),
        _defn("h_poct", entry={"type": "poc_retest", "method": "tpo",
                               "lookback": 20, "bins": 50},
              stop={"type": "atr_multiple", "k": 1.5}),
    ]
    reg = tmp_path / "hypotheses"
    reg.mkdir()
    for d in defs:
        (reg / f"{d['id']}.json").write_text(json.dumps(d), encoding="utf-8")
    res = hyp.run_registry(
        reg, bars_provider=lambda s, tf: bars_by_symbol.get(s, []) if tf == "15m" else [],
        cost_fn=_cost_fn, write=False)
    assert res["n_hypotheses"] == 3
    by_id = {h["id"]: h for h in res["store"]["hypotheses"]}
    assert by_id["h_nowick"]["metrics"]["n"] > 0
    # volume-POC торгует только там, где есть объём (2 символа из 10)
    assert set(by_id["h_pocv"]["metrics"]["per_symbol"].keys()) <= {"XAUUSD", "BTCUSD"}
    assert by_id["h_poct"]["metrics"]["n"] >= by_id["h_pocv"]["metrics"]["n"]
    assert all(h["status"] in ("candidate", "rejected", "insufficient")
               for h in res["store"]["hypotheses"])
