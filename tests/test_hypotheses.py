"""Конвейер гипотез: реестр, движок примитивов, гейты, хранилище, CLI, форвард."""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone

import numpy as np
import pytest

from liquidity_desk.desk import forward
from liquidity_desk.desk import hypotheses as hyp
from liquidity_desk.desk.models import iso_utc

try:
    from fastapi.testclient import TestClient
except Exception:  # pragma: no cover
    TestClient = None


def _ts(year, month, day, hour=0, minute=0):
    return int(datetime(year, month, day, hour, minute, tzinfo=timezone.utc).timestamp())


def _bar(t, o, h, l, c, v=100.0):
    return {"time": int(t), "open": float(o), "high": float(h),
            "low": float(l), "close": float(c), "volume": float(v)}


def _flat(t, price=100.0, span=0.5, v=100.0):
    return _bar(t, price, price + span, price - span, price, v)


def _defn(hid="h_test", *, entry, stop=None, target=None, hold=5, direction="both",
          tf="1d", symbols=None, filters=None, execution="market", family="other",
          horizon="swing", title=None, notes="test"):
    return {
        "id": hid,
        "title": title or hid,
        "family": family,
        "horizon": horizon,
        "tf": tf,
        "symbols": list(symbols or ["ALL"]),
        "direction": direction,
        "entry": entry,
        "stop": stop or {"type": "atr_multiple", "k": 1.0},
        "target": target or {"type": "r_multiple", "r": 1.0},
        "hold_bars": hold,
        "execution": execution,
        "filters": filters or {},
        "notes": notes,
        "registered_at": "2027-01-01",
    }


def _write_registry(path, defs):
    path.mkdir(parents=True, exist_ok=True)
    for d in defs:
        (path / f"{d['id']}.json").write_text(json.dumps(d, ensure_ascii=False),
                                              encoding="utf-8")


# ── синтетические бары для сквозных прогонов ─────────────────────────────────

def _rnd_bars(seed, n=500, start=None, base=100.0, drift=0.008, vol=0.008):
    start = _ts(2025, 1, 1) if start is None else start
    rng = np.random.default_rng(seed)
    bars = []
    price = base
    for i in range(n):
        t = start + i * 86400
        o = price
        c = price * (1.0 + float(rng.normal(drift, vol)))
        hi = max(o, c) * (1.0 + abs(float(rng.normal(0.0, vol * 0.4))))
        lo = min(o, c) * (1.0 - abs(float(rng.normal(0.0, vol * 0.4))))
        bars.append(_bar(t, o, hi, lo, c, 1000.0))
        price = c
    return bars


def _synth_registry_defs():
    return [
        _defn("h_cand", entry={"type": "donchian_breakout", "lookback": 3},
              stop={"type": "atr_multiple", "k": 1.5},
              target={"type": "r_multiple", "r": 1.5}, hold=8, direction="long",
              family="breakout", horizon="swing"),
        _defn("h_cand2", entry={"type": "donchian_breakout", "lookback": 4},
              stop={"type": "atr_multiple", "k": 1.5},
              target={"type": "r_multiple", "r": 1.5}, hold=8, direction="long",
              family="breakout", horizon="swing"),
        _defn("h_cand3", entry={"type": "donchian_breakout", "lookback": 2},
              stop={"type": "atr_multiple", "k": 1.5},
              target={"type": "r_multiple", "r": 1.5}, hold=8, direction="long",
              family="breakout", horizon="swing"),
        _defn("h_lose", entry={"type": "rsi_mean_reversion", "period": 2, "low": 5,
                               "high": 95},
              stop={"type": "atr_multiple", "k": 1.5},
              target={"type": "r_multiple", "r": 1.0}, hold=8, direction="short",
              family="mean_reversion", horizon="swing"),
        _defn("h_few", entry={"type": "donchian_breakout", "lookback": 500},
              stop={"type": "atr_multiple", "k": 1.5},
              target={"type": "r_multiple", "r": 1.5}, hold=8, direction="long",
              family="breakout", horizon="swing"),
    ]


def _synth_bars():
    return {s: _rnd_bars(1000 + i, n=500, base=100.0 + 10 * i)
            for i, s in enumerate(hyp.ALL_SYMBOLS)}


@pytest.fixture(scope="module")
def synth_run(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("hyp_synth")
    reg = tmp / "hypotheses"
    _write_registry(reg, _synth_registry_defs())
    bars = _synth_bars()

    def bars_provider(symbol, tf):
        return bars.get(symbol, []) if tf == "1d" else []

    def cost_fn(symbol, entry, stop, days, execution):
        return {"cost_r": 0.02, "measured": False, "source": "test",
                "cost_model": "test"}

    res = hyp.run_registry(reg, bars_provider=bars_provider, cost_fn=cost_fn,
                           write=False)
    return {"res": res, "reg": reg, "bars": bars, "tmp": tmp}


# ── 1. схема и загрузчик реестра ─────────────────────────────────────────────

def test_valid_definition_passes_and_defaults_applied():
    raw = _defn("h_ok", entry={"type": "ema_pullback"},
                stop={"type": "atr_multiple", "k": 2.0},
                target={"type": "r_multiple", "r": 2.0})
    raw.pop("execution")
    raw.pop("notes")
    assert hyp.validate_hypothesis(raw, filename="h_ok.json") == []
    norm = hyp._normalize_definition(raw)
    assert norm["execution"] == "market"
    assert norm["entry"]["fast"] == 50 and norm["entry"]["slow"] == 200
    assert norm["entry"]["rsi_period"] == 2 and norm["entry"]["rsi_max"] == 10
    assert norm["entry"]["touch_ema"] == 20
    assert norm["stop"]["atr_period"] == 14
    assert set(norm["filters"]) >= {"session", "vol_bucket", "trend", "hour_utc", "dow"}


def test_validation_reports_clear_errors():
    raw = _defn("Bad-ID", entry={"type": "nope"}, stop={"type": "x"},
                target={"type": "r_multiple", "r": -1}, hold=0)
    raw["family"] = "magic"
    raw["horizon"] = "annual"
    raw["tf"] = "5m"
    raw["direction"] = "sideways"
    raw["symbols"] = ["NOPE"]
    raw["filters"] = {"vol_bucket": "extreme", "trend": "maybe",
                      "hour_utc": [25], "dow": [0], "session": ["mars"],
                      "bogus": 1}
    raw["registered_at"] = "01.01.2027"
    errs = hyp.validate_hypothesis(raw, filename="h_ok.json")
    joined = "\n".join(errs)
    assert "id:" in joined and "Bad-ID" in joined
    assert "family:" in joined and "horizon:" in joined
    assert "tf:" in joined and "direction:" in joined
    assert "symbols: неизвестные" in joined
    assert "entry.type" in joined and "stop.type" in joined
    assert "target.r" in joined and "hold_bars" in joined
    assert "filters: неизвестные ключи" in joined
    assert "filters.session" in joined and "filters.vol_bucket" in joined
    assert "filters.trend" in joined and "filters.hour_utc" in joined
    assert "filters.dow" in joined and "registered_at" in joined


def test_id_must_match_filename_and_vwap_only_intraday():
    raw = _defn("h_one", entry={"type": "vwap_reclaim"}, tf="4h")
    errs = hyp.validate_hypothesis(raw, filename="h_two.json")
    assert any("не совпадает с именем файла" in e for e in errs)
    assert any("vwap_reclaim" in e and "15m/1h" in e for e in errs)


def test_fixed_pct_is_fraction_and_validated():
    raw = _defn("h_pct", entry={"type": "donchian_breakout", "lookback": 5},
                stop={"type": "fixed_pct", "pct": 0.05})
    assert hyp.validate_hypothesis(raw) == []
    raw["stop"]["pct"] = 2.0
    assert any("stop.pct" in e for e in hyp.validate_hypothesis(raw))
    raw["stop"]["pct"] = 1.0
    assert any("stop.pct" in e for e in hyp.validate_hypothesis(raw))


def test_symbols_all_must_be_alone():
    raw = _defn("h_all", entry={"type": "donchian_breakout", "lookback": 5},
                symbols=["ALL", "EURUSD"])
    errs = hyp.validate_hypothesis(raw)
    assert any("ALL" in e for e in errs)


def test_load_registry_missing_empty_and_errors(tmp_path):
    assert hyp.load_registry(tmp_path / "missing") == []
    empty = tmp_path / "empty"
    empty.mkdir()
    assert hyp.load_registry(empty) == []
    assert hyp.registry_hash([]).startswith("sha256:")

    good = _defn("h_good", entry={"type": "donchian_breakout", "lookback": 5})
    _write_registry(empty, [good])
    defs = hyp.load_registry(empty)
    assert [d["id"] for d in defs] == ["h_good"]
    assert defs[0]["execution"] == "market"
    h1 = hyp.registry_hash(defs)
    assert h1 == hyp.registry_hash(hyp.load_registry(empty))

    bad_dir = tmp_path / "bad"
    bad_dir.mkdir()
    bad = _defn("h_bad", entry={"type": "donchian_breakout", "lookback": 1})
    (bad_dir / "h_bad.json").write_text(json.dumps(bad), encoding="utf-8")
    (bad_dir / "broken.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(hyp.HypothesisRegistryError) as excinfo:
        hyp.load_registry(bad_dir)
    text = str(excinfo.value)
    assert "broken.json" in text and "JSON" in text
    assert "h_bad.json" in text and "lookback" in text
    assert hyp.load_registry(bad_dir, strict=False) == []


# ── 2. BH-FDR, DSR, PBO на известных примерах ────────────────────────────────

def test_bh_fdr_known_example():
    q = hyp.bh_fdr({"a": 0.001, "b": 0.01, "c": 0.04, "d": 0.5})
    assert q["a"] == pytest.approx(0.004)
    assert q["b"] == pytest.approx(0.02)
    assert q["c"] == pytest.approx(0.04 * 4 / 3)
    assert q["d"] == pytest.approx(0.5)
    assert hyp.bh_fdr({}) == {}
    assert hyp.bh_fdr({"x": 1.0, "y": 1.0}) == {"x": 1.0, "y": 1.0}


def test_deflated_sharpe_paper_example():
    # Bailey & López de Prado (2014): SR 2.5 annual, 250 ppy, T=1250, N=100,
    # V[SR]=0.5 annual, skew -3, raw kurtosis 10 -> DSR 0.9004.
    ppy = 250.0
    sr = 2.5 / math.sqrt(ppy)
    sr_var = 0.5 / ppy
    dsr = hyp.deflated_sharpe(sr, 1250, -3.0, 10.0, 100, sr_var)
    assert dsr == pytest.approx(0.9004, abs=1e-4)
    # PSR без дефляции выше DSR при том же Sharpe
    assert hyp.psr(sr, 1250, -3.0, 10.0, 0.0) > dsr
    # SR0 растёт с числом испытаний
    assert hyp.expected_max_sr(100, sr_var) > hyp.expected_max_sr(10, sr_var) > 0
    assert hyp.expected_max_sr(1, sr_var) == 0.0


def test_dsr_matrix_and_pbo_on_known_examples():
    rng = np.random.default_rng(42)
    noise = rng.normal(0.0, 1.0, size=(400, 12))
    res_noise = hyp.pbo_cscv(noise, blocks=16)
    assert res_noise["n_splits"] == math.comb(16, 8)
    assert 0.35 <= res_noise["pbo"] <= 0.65
    planted = noise.copy()
    planted[:, 0] += 0.6
    res_planted = hyp.pbo_cscv(planted, blocks=16)
    assert res_planted["pbo"] == 0.0
    assert hyp.pbo_cscv(noise[:, :1])["pbo"] is None
    assert hyp.pbo_cscv(noise[:5])["pbo"] is None

    # DSR по матрице: сильный столбец против шумовых проходит, шумовой — нет
    mat = np.zeros((300, 4))
    mat[:, 0] = rng.normal(0.16, 0.5, size=300)
    for j in (1, 2, 3):
        mat[:, j] = rng.normal(0.0, 0.5, size=300)
    info = hyp.deflated_sharpe_matrix(mat, n_trials=4, columns=["best", "a", "b", "c"])
    assert info["T"] == 300 and info["n_trials"] == 4
    assert info["per_column"]["best"]["dsr"] > 0.95
    assert info["per_column"]["a"]["dsr"] < 0.95
    assert hyp.deflated_sharpe_matrix(np.zeros((0, 0)))["per_column"] == {}


# ── 3. примитивы входа на синтетике ──────────────────────────────────────────

def test_entry_donchian_breakout_long_and_short():
    t0 = _ts(2025, 1, 1)
    bars = []
    for i in range(30):
        t = t0 + i * 86400
        if i == 20:
            bars.append(_bar(t, 100, 106, 99.5, 105))
        elif i == 25:
            bars.append(_bar(t, 100, 100.5, 94, 95))
        else:
            bars.append(_bar(t, 100, 101, 99, 100))
    prep = hyp.prepare_bars(bars, "1d")
    d = _defn(entry={"type": "donchian_breakout", "lookback": 5})
    sigs = {i: hyp.signal_at(prep, d, i) for i in range(30)}
    assert sigs[20] == 1 and sigs[25] == -1
    assert all(sigs[i] == 0 for i in range(30) if i not in (20, 25))
    # direction фильтрует сторону
    d_long = _defn(entry={"type": "donchian_breakout", "lookback": 5}, direction="long")
    assert hyp.signal_at(prep, d_long, 20) == 1
    assert hyp.signal_at(prep, d_long, 25) == 0


def test_entry_ema_pullback_long_and_short():
    t0 = _ts(2025, 1, 1)
    bars = []
    price = 100.0
    for i in range(42):
        t = t0 + i * 86400
        if i < 34:
            o, c = price, price + 0.5
            bars.append(_bar(t, o, c + 0.1, o - 0.1, c))
            price = c
        elif i in (34, 35):
            o, c = price, price - 1.5
            bars.append(_bar(t, o, o + 0.1, c - 0.1, c))
            price = c
        elif i == 36:
            o, c = price, price + 1.8
            bars.append(_bar(t, o, c + 0.1, min(o, c) - 0.5, c))
            price = c
        else:
            o, c = price, price + 0.5
            bars.append(_bar(t, o, c + 0.1, o - 0.1, c))
            price = c
    prep = hyp.prepare_bars(bars, "1d")
    d = _defn(entry={"type": "ema_pullback", "fast": 5, "slow": 10,
                     "rsi_period": 2, "rsi_max": 10, "touch_ema": 5})
    assert hyp.signal_at(prep, d, 36) == 1
    assert all(hyp.signal_at(prep, d, i) == 0 for i in range(36))

    bars_s = []
    price = 200.0
    for i in range(42):
        t = t0 + i * 86400
        if i < 34:
            o, c = price, price - 0.5
            bars_s.append(_bar(t, o, o + 0.1, c - 0.1, c))
            price = c
        elif i in (34, 35):
            o, c = price, price + 1.5
            bars_s.append(_bar(t, o, c + 0.1, o - 0.1, c))
            price = c
        elif i == 36:
            o, c = price, price - 1.8
            bars_s.append(_bar(t, o, max(o, c) + 0.5, c - 0.1, c))
            price = c
        else:
            o, c = price, price - 0.5
            bars_s.append(_bar(t, o, o + 0.1, c - 0.1, c))
            price = c
    prep_s = hyp.prepare_bars(bars_s, "1d")
    assert hyp.signal_at(prep_s, d, 36) == -1
    assert all(hyp.signal_at(prep_s, d, i) == 0 for i in range(36))


def test_entry_momentum_continuation():
    t0 = _ts(2025, 1, 1)
    bars = []
    price = 100.0
    for i in range(260):
        t = t0 + i * 86400
        o, c = price, price + 0.5
        bars.append(_bar(t, o, c + 0.1, o - 0.1, c))
        price = c
    prep = hyp.prepare_bars(bars, "1d")
    d = _defn(entry={"type": "momentum_continuation", "lookback": 5})
    assert hyp.signal_at(prep, d, 199) == 1
    assert all(hyp.signal_at(prep, d, i) == 0 for i in range(199))
    # падающий тренд — короткая сторона
    bars_dn = []
    price = 200.0
    for i in range(260):
        t = t0 + i * 86400
        o, c = price, price - 0.5
        bars_dn.append(_bar(t, o, o + 0.1, c - 0.1, c))
        price = c
    prep_dn = hyp.prepare_bars(bars_dn, "1d")
    assert hyp.signal_at(prep_dn, d, 199) == -1


def test_entry_compression_breakout():
    t0 = _ts(2025, 1, 1)
    bars = []
    for i in range(300):
        t = t0 + i * 86400
        if i < 292:
            bars.append(_bar(t, 100, 101, 99, 100))
        elif i < 299:
            bars.append(_bar(t, 100, 100.1, 99.9, 100))
        else:
            bars.append(_bar(t, 100, 100.6, 100.0, 100.5))
    prep = hyp.prepare_bars(bars, "1d")
    d = _defn(entry={"type": "compression_breakout", "range_bars": 7,
                     "atr_pctile_max": 25, "lookback": 252})
    assert hyp.signal_at(prep, d, 299) == 1
    assert all(hyp.signal_at(prep, d, i) == 0 for i in range(299))
    bars_dn = [dict(b) for b in bars]
    bars_dn[299] = _bar(t0 + 299 * 86400, 100, 100.0, 99.4, 99.5)
    prep_dn = hyp.prepare_bars(bars_dn, "1d")
    assert hyp.signal_at(prep_dn, d, 299) == -1


def test_entry_rsi_mean_reversion():
    t0 = _ts(2025, 1, 1)
    bars = []
    for i in range(25):
        t = t0 + i * 86400
        if i < 20:
            o = c = 100.0
        elif i == 20:
            o, c = 100.0, 99.0
        elif i == 21:
            o, c = 99.0, 98.0
        elif i == 22:
            o, c = 98.0, 98.5
        else:
            o = c = 98.5
        bars.append(_bar(t, o, max(o, c) + 0.1, min(o, c) - 0.1, c))
    prep = hyp.prepare_bars(bars, "1d")
    d = _defn(entry={"type": "rsi_mean_reversion", "period": 2, "low": 5, "high": 95})
    assert hyp.signal_at(prep, d, 22) == 1
    assert all(hyp.signal_at(prep, d, i) == 0 for i in range(22))
    # зеркально вверх -> short
    bars_up = []
    for i in range(25):
        t = t0 + i * 86400
        if i < 20:
            o = c = 100.0
        elif i == 20:
            o, c = 100.0, 101.0
        elif i == 21:
            o, c = 101.0, 102.0
        elif i == 22:
            o, c = 102.0, 101.5
        else:
            o = c = 101.5
        bars_up.append(_bar(t, o, max(o, c) + 0.1, min(o, c) - 0.1, c))
    prep_up = hyp.prepare_bars(bars_up, "1d")
    assert hyp.signal_at(prep_up, d, 22) == -1


def test_entry_vwap_reclaim_and_volume_requirement():
    t0 = _ts(2025, 1, 1, 7, 0)
    bars = []
    for i in range(10):
        t = t0 + i * 900
        if i == 5:
            bars.append(_bar(t, 99.8, 100.4, 99.0, 100.3))
        else:
            bars.append(_bar(t, 100, 100.5, 99.5, 100.0))
    prep = hyp.prepare_bars(bars, "15m")
    d = _defn(entry={"type": "vwap_reclaim", "anchor_utc": "07:00",
                     "min_volume_ratio": 0.8}, tf="15m")
    assert hyp.signal_at(prep, d, 4) == 0
    assert hyp.signal_at(prep, d, 5) == 1
    # без объёма (FX-котировки) сигнала нет
    no_vol = [dict(b, volume=0.0) for b in bars]
    prep_nv = hyp.prepare_bars(no_vol, "15m")
    assert all(hyp.signal_at(prep_nv, d, i) == 0 for i in range(10))
    # шорт: прокол вверх и возврат закрытием ниже VWAP
    bars_s = []
    for i in range(10):
        t = t0 + i * 900
        if i == 5:
            bars_s.append(_bar(t, 100.2, 101.0, 99.6, 99.7))
        else:
            bars_s.append(_bar(t, 100, 100.5, 99.5, 100.0))
    prep_s = hyp.prepare_bars(bars_s, "15m")
    assert hyp.signal_at(prep_s, d, 5) == -1


def test_entry_funding_extreme_contrarian_and_availability():
    t0 = _ts(2025, 1, 1)
    bars = [_flat(t0 + i * 86400, 100.0, 0.5) for i in range(20)]
    prep = hyp.prepare_bars(bars, "1d")
    funding = []
    for i in range(20):
        close_t = t0 + i * 86400 + 86400
        for k in range(9):
            funding.append({"time": close_t - k * 28800, "rate": 0.0002})
    funding.sort(key=lambda r: r["time"])
    d = _defn(entry={"type": "funding_extreme", "window_days": 3,
                     "threshold_pct": 0.05},
              stop={"type": "fixed_pct", "pct": 0.01},
              target={"type": "r_multiple", "r": 1.0}, hold=3)
    res = hyp.run_symbol(d, "BTCUSD", prep, funding=funding, close_at_end=True)
    assert len(res["trades"]) >= 1
    assert all(tr["direction"] == "short" for tr in res["trades"])
    assert res["trades"][0]["signal_bar_time"] == int(prep["times"][1])
    # отрицательный фандинг -> long
    funding_neg = [{"time": r["time"], "rate": -r["rate"]} for r in funding]
    res_long = hyp.run_symbol(d, "BTCUSD", prep, funding=funding_neg, close_at_end=True)
    assert len(res_long["trades"]) >= 1
    assert all(tr["direction"] == "long" for tr in res_long["trades"])
    # нет данных фандинга -> сделок нет
    res_empty = hyp.run_symbol(d, "BTCUSD", prep, funding=[], close_at_end=True)
    assert res_empty["trades"] == []
    # порог выше суммы -> нет сигнала
    d_hi = _defn(entry={"type": "funding_extreme", "window_days": 3,
                        "threshold_pct": 5.0},
                 stop={"type": "fixed_pct", "pct": 0.01},
                 target={"type": "r_multiple", "r": 1.0}, hold=3)
    assert hyp.run_symbol(d_hi, "BTCUSD", prep, funding=funding,
                          close_at_end=True)["trades"] == []


# ── 4. стопы и цели ──────────────────────────────────────────────────────────

def test_geometry_stops_and_targets():
    t0 = _ts(2025, 1, 1)
    bars = [_bar(t0 + i * 86400, 100, 101, 99, 100) for i in range(100)]
    prep = hyp.prepare_bars(bars, "1d")
    assert prep["atr14"][50] == pytest.approx(2.0)

    d_atr = _defn(entry={"type": "donchian_breakout", "lookback": 3},
                  stop={"type": "atr_multiple", "k": 2.0},
                  target={"type": "r_multiple", "r": 3.0})
    geo = hyp.compute_geometry(prep, d_atr, 50, 1, 100.0)
    assert geo["stop"] == pytest.approx(96.0)
    assert geo["target"] == pytest.approx(112.0)
    assert geo["risk_dist"] == pytest.approx(4.0)
    geo_s = hyp.compute_geometry(prep, d_atr, 50, -1, 100.0)
    assert geo_s["stop"] == pytest.approx(104.0)
    assert geo_s["target"] == pytest.approx(88.0)

    d_swing = _defn(entry={"type": "donchian_breakout", "lookback": 3},
                    stop={"type": "swing_extreme", "lookback": 5, "buffer_atr": 0.1},
                    target={"type": "band_opposite", "lookback": 5})
    geo2 = hyp.compute_geometry(prep, d_swing, 50, 1, 100.0)
    assert geo2["stop"] == pytest.approx(99.0 - 0.1 * 2.0)
    assert geo2["target"] == pytest.approx(101.0)
    geo2_s = hyp.compute_geometry(prep, d_swing, 50, -1, 100.0)
    assert geo2_s["stop"] == pytest.approx(101.0 + 0.1 * 2.0)
    assert geo2_s["target"] == pytest.approx(99.0)

    d_pct = _defn(entry={"type": "donchian_breakout", "lookback": 3},
                  stop={"type": "fixed_pct", "pct": 0.02},
                  target={"type": "r_multiple", "r": 2.0})
    geo3 = hyp.compute_geometry(prep, d_pct, 50, 1, 100.0)
    assert geo3["stop"] == pytest.approx(98.0)
    assert geo3["target"] == pytest.approx(104.0)
    geo3_s = hyp.compute_geometry(prep, d_pct, 50, -1, 100.0)
    assert geo3_s["stop"] == pytest.approx(102.0)
    assert geo3_s["target"] == pytest.approx(96.0)

    # вырожденная геометрия -> None (стоп по ту же сторону от входа)
    d_bad = _defn(entry={"type": "donchian_breakout", "lookback": 3},
                  stop={"type": "fixed_pct", "pct": 0.02},
                  target={"type": "band_opposite", "lookback": 5})
    assert hyp.compute_geometry(prep, d_bad, 50, 1, 102.0) is None


# ── 5. исполнение: next-open, stop-first, таймаут, издержки ─────────────────

def _exec_bars(stop_both=True):
    t0 = _ts(2025, 1, 1)
    bars = []
    for i in range(20):
        t = t0 + i * 86400
        if i < 10:
            bars.append(_bar(t, 100, 100.5, 99.5, 100.0))
        elif i == 10:
            bars.append(_bar(t, 100, 101.0, 99.5, 101.0))
        elif i == 11:
            bars.append(_bar(t, 102.0, 102.2, 101.5, 102.0))
        elif i == 12:
            if stop_both:
                bars.append(_bar(t, 102.0, 107.0, 99.0, 102.0))
            else:
                bars.append(_bar(t, 102.0, 103.0, 101.5, 102.5))
        elif i in (13, 14):
            bars.append(_bar(t, 102.5, 103.0, 101.5, 102.2))
        elif i == 15:
            bars.append(_bar(t, 102.2, 103.0, 101.5, 102.4))
        else:
            bars.append(_bar(t, 102.4, 102.8, 101.8, 102.5))
    return bars


def test_next_open_entry_stop_first_and_timeout():
    bars = _exec_bars(stop_both=True)
    d = _defn(entry={"type": "donchian_breakout", "lookback": 3},
              stop={"type": "fixed_pct", "pct": 0.02},
              target={"type": "r_multiple", "r": 2.0}, hold=5, direction="long")
    trades = hyp.backtest_hypothesis(
        d, {"EURUSD": bars}, cost_fn=lambda s, e, st, dd, x: {"cost_r": 0.1})
    assert len(trades) == 1
    tr = trades[0]
    assert tr["signal_bar_time"] == int(bars[10]["time"])
    assert tr["entry_bar_time"] == int(bars[11]["time"])
    assert tr["entry"] == pytest.approx(102.0)  # open t+1, не close t
    assert tr["stop"] == pytest.approx(99.96)
    assert tr["target"] == pytest.approx(106.08)
    assert tr["exit_reason"] == "stop"  # в одном баре и стоп, и цель -> стоп
    assert tr["exit_price"] == pytest.approx(99.96)
    assert tr["gross_r"] == pytest.approx(-1.0)
    assert tr["cost_r"] == pytest.approx(0.1)
    assert tr["net_r"] == pytest.approx(-1.1)
    assert tr["bars_held"] == 2
    assert tr["status"] == "closed"

    # таймаут hold_bars=5: вход бар 11, бары 11..15, выход по close бара 15
    bars_to = _exec_bars(stop_both=False)
    trades_to = hyp.backtest_hypothesis(
        d, {"EURUSD": bars_to}, cost_fn=lambda s, e, st, dd, x: {"cost_r": 0.1})
    first = trades_to[0]
    assert first["exit_reason"] == "timeout"
    assert first["exit_bar_time"] == int(bars_to[15]["time"])
    assert first["exit_price"] == pytest.approx(102.4)
    assert first["bars_held"] == 5
    expected_gross = (102.4 - 102.0) / (102.0 - 99.96)
    assert first["gross_r"] == pytest.approx(round(expected_gross, 4))
    assert first["net_r"] == pytest.approx(round(expected_gross - 0.1, 4))


def test_gap_stop_and_end_of_data():
    t0 = _ts(2025, 1, 1)
    bars = [_bar(t0 + i * 86400, 100, 100.5, 99.5, 100.0) for i in range(10)]
    bars.append(_bar(t0 + 10 * 86400, 100, 101.0, 99.5, 101.0))  # сигнал
    bars.append(_bar(t0 + 11 * 86400, 102.0, 102.2, 101.5, 102.0))  # вход 102
    bars.append(_bar(t0 + 12 * 86400, 95.0, 96.0, 94.0, 95.5))  # гэп ниже стопа
    d = _defn(entry={"type": "donchian_breakout", "lookback": 3},
              stop={"type": "fixed_pct", "pct": 0.02},
              target={"type": "r_multiple", "r": 2.0}, hold=5, direction="long")
    trades = hyp.backtest_hypothesis(
        d, {"EURUSD": bars}, cost_fn=lambda s, e, st, dd, x: {"cost_r": 0.0})
    assert trades[0]["exit_reason"] == "gap_stop"
    assert trades[0]["exit_price"] == pytest.approx(95.0)
    assert trades[0]["gross_r"] < -1.0

    # конец данных раньше таймаута в бэктесте -> end_of_data
    short = bars[:12]
    trades_end = hyp.backtest_hypothesis(
        d, {"EURUSD": short}, cost_fn=lambda s, e, st, dd, x: {"cost_r": 0.0})
    assert trades_end[0]["exit_reason"] == "end_of_data"
    assert trades_end[0]["exit_price"] == pytest.approx(102.0)

    # forward-режим: та же позиция остаётся open, не закрывается
    prep = hyp.prepare_bars(short, "1d")
    res = hyp.run_symbol(d, "EURUSD", prep, allow_last=True, close_at_end=False)
    assert res["trades"] == []
    assert len(res["open"]) == 1 and res["open"][0]["status"] == "open"
    assert res["open"][0]["entry"] == pytest.approx(102.0)


def test_missing_next_bar_skips_and_allow_last_pending():
    t0 = _ts(2025, 1, 1)
    bars = [_bar(t0 + i * 86400, 100, 100.5, 99.5, 100.0) for i in range(10)]
    bars.append(_bar(t0 + 10 * 86400, 100, 101.0, 99.5, 101.0))  # сигнал на последнем
    d = _defn(entry={"type": "donchian_breakout", "lookback": 3},
              stop={"type": "fixed_pct", "pct": 0.02},
              target={"type": "r_multiple", "r": 2.0}, hold=5, direction="long")
    assert hyp.backtest_hypothesis(d, {"EURUSD": bars}) == []
    prep = hyp.prepare_bars(bars, "1d")
    res = hyp.run_symbol(d, "EURUSD", prep, allow_last=True, close_at_end=False)
    assert res["trades"] == [] and res["open"] == []
    assert len(res["pending"]) == 1
    assert res["pending"][0]["signal_bar_time"] == int(bars[-1]["time"])
    assert res["pending"][0]["entry"] is None
    assert res["pending"][0]["direction"] == "long"


def test_costs_market_and_maker_both_models():
    from liquidity_desk.core.costs import cost_r as core_cost_r
    from liquidity_desk.desk import experiments as exp_mod
    market = hyp.default_trade_cost("EURUSD", 1.1, 1.09, 2.0, "market")
    ref = core_cost_r("EURUSD", 1.1, 1.09, days=2.0)
    assert market["cost_r"] == pytest.approx(ref["cost_r"])
    assert market["measured"] is False
    maker = hyp.default_trade_cost("BTCUSD", 50000.0, 49000.0, 2.0, "maker_both")
    ref_maker = exp_mod.cost_for_signal("BTCUSD", 50000.0, 1000.0, 2.0)
    assert maker["cost_r"] == pytest.approx(ref_maker["cost_r"])
    assert maker["measured"] == ref_maker["measured"]
    assert maker["source"] == ref_maker["source"]


# ── 6. отсутствие look-ahead (truncation) ────────────────────────────────────

def _trunc_bars(n=320):
    t0 = _ts(2025, 1, 1, 0, 0)
    rng = np.random.default_rng(7)
    bars = []
    price = 100.0
    for i in range(n):
        t = t0 + i * 3600
        o = price
        c = price * (1.0 + float(rng.normal(0.0002, 0.004)))
        hi = max(o, c) * (1.0 + abs(float(rng.normal(0, 0.001))))
        lo = min(o, c) * (1.0 - abs(float(rng.normal(0, 0.001))))
        bars.append(_bar(t, o, hi, lo, c, 100.0 if i % 5 else 0.0))
        price = c
    return bars


def test_truncation_signals_identical_on_prefix():
    bars = _trunc_bars(320)
    t0 = _ts(2025, 1, 1)
    defs = [
        _defn(entry={"type": "donchian_breakout", "lookback": 5}),
        _defn(entry={"type": "ema_pullback", "fast": 5, "slow": 10,
                     "rsi_period": 2, "rsi_max": 30, "touch_ema": 5}),
        _defn(entry={"type": "momentum_continuation", "lookback": 5}),
        _defn(entry={"type": "compression_breakout", "range_bars": 7,
                     "atr_pctile_max": 60, "lookback": 60}),
        _defn(entry={"type": "rsi_mean_reversion", "period": 2, "low": 20, "high": 80}),
        _defn(entry={"type": "vwap_reclaim", "anchor_utc": "07:00",
                     "min_volume_ratio": 0.5}, tf="1h"),
        _defn(entry={"type": "donchian_breakout", "lookback": 5},
              filters={"session": ["london"], "vol_bucket": "low",
                       "trend": "with", "hour_utc": [7, 8, 9], "dow": [1, 2, 3]}),
    ]
    full = hyp.prepare_bars(bars, "1h")
    funding = [{"time": float(t0 + k * 28800), "rate": 0.0001 * ((k % 7) - 3)}
               for k in range(200)]
    defs.append(_defn(entry={"type": "funding_extreme", "window_days": 3,
                             "threshold_pct": 0.01}))
    for p in (80, 160, 240, len(bars) - 1):
        prefix = bars[:p]
        prep_p = hyp.prepare_bars(prefix, "1h")
        for d in defs:
            fs_full = (hyp._funding_window_pct(funding, full["times"], 3600, 3)
                       if d["entry"]["type"] == "funding_extreme" else None)
            fs_pre = (hyp._funding_window_pct(funding, prep_p["times"], 3600, 3)
                      if d["entry"]["type"] == "funding_extreme" else None)
            for i in range(1, p):
                s_full = hyp.signal_at(full, d, i, funding_sums=fs_full)
                s_pre = hyp.signal_at(prep_p, d, i, funding_sums=fs_pre)
                assert s_pre == s_full, (p, d["entry"]["type"], i, s_pre, s_full)
    # будущие бары не влияют на сигнал в прошлом
    changed = [dict(b) for b in bars]
    for b in changed[200:]:
        b["high"] *= 3.0
        b["low"] *= 0.3
        b["close"] *= 2.0
    prep_changed = hyp.prepare_bars(changed, "1h")
    d = defs[0]
    for i in range(1, 200):
        assert hyp.signal_at(prep_changed, d, i) == hyp.signal_at(full, d, i)


def test_truncation_trades_prefix_matches_full():
    bars = _trunc_bars(320)
    d = _defn(entry={"type": "donchian_breakout", "lookback": 5},
              stop={"type": "atr_multiple", "k": 1.5},
              target={"type": "r_multiple", "r": 1.5}, hold=8, direction="both")
    full_trades = hyp.backtest_hypothesis(
        d, {"EURUSD": bars}, cost_fn=lambda s, e, st, dd, x: {"cost_r": 0.05})
    assert len(full_trades) >= 1
    p = 200
    pre_trades = hyp.backtest_hypothesis(
        d, {"EURUSD": bars[:p]}, cost_fn=lambda s, e, st, dd, x: {"cost_r": 0.05})
    full_early = [t for t in full_trades
                  if t["exit_bar_time"] <= int(bars[p - 1]["time"])
                  and t["exit_reason"] != "end_of_data"]
    assert [(t["signal_bar_time"], t["entry"], t["exit_price"], t["exit_reason"])
            for t in pre_trades[:len(full_early)]] == [
        (t["signal_bar_time"], t["entry"], t["exit_price"], t["exit_reason"])
        for t in full_early]


# ── 7. фильтры point-in-time ─────────────────────────────────────────────────

def test_filters_session_hour_dow():
    t0 = _ts(2025, 1, 6, 0, 0)  # понедельник 2025-01-06
    bars = []
    for i in range(48):
        bars.append(_flat(t0 + i * 3600, 100.0, 0.5))
    prep = hyp.prepare_bars(bars, "1h")
    d = _defn(entry={"type": "donchian_breakout", "lookback": 2},
              filters={"session": ["london"]})
    assert hyp.filters_pass(prep, d, 7, 1) is True   # 07:00 UTC
    assert hyp.filters_pass(prep, d, 9, 1) is True
    assert hyp.filters_pass(prep, d, 10, 1) is False  # 10:00 UTC вне окна
    assert hyp.filters_pass(prep, d, 3, 1) is False
    d_h = _defn(entry={"type": "donchian_breakout", "lookback": 2},
                filters={"hour_utc": [7, 8]})
    assert hyp.filters_pass(prep, d_h, 7, 1) is True
    assert hyp.filters_pass(prep, d_h, 8, 1) is True
    assert hyp.filters_pass(prep, d_h, 9, 1) is False
    d_dow = _defn(entry={"type": "donchian_breakout", "lookback": 2},
                  filters={"dow": [1]})
    assert hyp.filters_pass(prep, d_dow, 0, 1) is True   # понедельник
    assert hyp.filters_pass(prep, d_dow, 24, 1) is False  # вторник


def test_filters_trend_and_vol_bucket_point_in_time():
    t0 = _ts(2025, 1, 1)
    bars = []
    price = 100.0
    for i in range(260):
        t = t0 + i * 86400
        o, c = price, price + 0.5
        bars.append(_bar(t, o, c + 0.1, o - 0.1, c))
        price = c
    prep = hyp.prepare_bars(bars, "1d")
    d_with = _defn(entry={"type": "momentum_continuation", "lookback": 5},
                   filters={"trend": "with"})
    d_against = _defn(entry={"type": "momentum_continuation", "lookback": 5},
                      filters={"trend": "against"})
    assert hyp.filters_pass(prep, d_with, 230, 1) is True
    assert hyp.filters_pass(prep, d_with, 230, -1) is False
    assert hyp.filters_pass(prep, d_against, 230, 1) is False
    assert hyp.filters_pass(prep, d_against, 230, -1) is True

    # vol_bucket по тертилям ATR(14)/price на трейлинг-окне 252
    bars_v = []
    for i in range(320):
        t = t0 + i * 86400
        span = 3.0 if (i < 100 or i >= 240) else 0.2
        bars_v.append(_bar(t, 100, 100 + span, 100 - span, 100))
    prep_v = hyp.prepare_bars(bars_v, "1d")
    rank = prep_v["atr_pct_rank"]
    assert np.isfinite(rank[100]) and rank[100] < 1.0 / 3.0
    assert np.isfinite(rank[319]) and rank[319] > 2.0 / 3.0
    mid_idx = next(i for i in range(60, len(rank))
                   if np.isfinite(rank[i]) and 1.0 / 3.0 < rank[i] < 2.0 / 3.0)
    d_low = _defn(entry={"type": "donchian_breakout", "lookback": 2},
                  filters={"vol_bucket": "low"})
    d_high = _defn(entry={"type": "donchian_breakout", "lookback": 2},
                   filters={"vol_bucket": "high"})
    d_mid = _defn(entry={"type": "donchian_breakout", "lookback": 2},
                  filters={"vol_bucket": "mid"})
    assert hyp.filters_pass(prep_v, d_low, 100, 1) is True
    assert hyp.filters_pass(prep_v, d_high, 100, 1) is False
    assert hyp.filters_pass(prep_v, d_high, 319, 1) is True
    assert hyp.filters_pass(prep_v, d_low, 319, 1) is False
    assert hyp.filters_pass(prep_v, d_mid, mid_idx, 1) is True
    assert hyp.filters_pass(prep_v, d_mid, 100, 1) is False
    assert hyp.filters_pass(prep_v, d_mid, 319, 1) is False


# ── 8. метрики ───────────────────────────────────────────────────────────────

def _mk_trades(n, net_r, start_ts=None, symbol="EURUSD", tf="1d"):
    start_ts = _ts(2025, 1, 1) if start_ts is None else start_ts
    out = []
    for i in range(n):
        t = start_ts + i * 86400
        out.append({
            "hypothesis_id": "h", "symbol": symbol, "tf": tf,
            "direction": "long", "side": 1,
            "signal_bar_time": t, "signal_utc": iso_utc(t),
            "entry_bar_time": t + 86400, "entry_utc": iso_utc(t + 86400),
            "exit_time": t + 86400, "exit_bar_time": t + 86400,
            "exit_utc": iso_utc(t + 2 * 86400),
            "entry": 100.0, "stop": 99.0, "target": 101.0, "risk_dist": 1.0,
            "exit_price": 100.0 + net_r, "exit_reason": "target",
            "bars_held": 1, "hold_days": 1.0,
            "gross_r": net_r + 0.05, "cost_r": 0.05, "net_r": net_r,
            "status": "closed",
        })
    return out


def test_metrics_oos_bootstrap_per_symbol_year_equity():
    trades = _mk_trades(100, 0.5)
    for i, tr in enumerate(trades):
        tr["net_r"] = 1.0 if i < 70 else -0.1
        tr["gross_r"] = tr["net_r"] + 0.05
    trades[0]["symbol"] = "BTCUSD"
    trades[99]["signal_bar_time"] = _ts(2026, 1, 1)
    trades[99]["entry_bar_time"] = _ts(2026, 1, 2)
    trades[99]["exit_time"] = _ts(2026, 1, 2)
    trades[99]["exit_utc"] = iso_utc(_ts(2026, 1, 3))
    m = hyp.compute_trade_metrics(trades, resamples=500, seed=1)
    assert m["n"] == 100 and m["n_oos"] == 30
    assert m["hit_rate"] == pytest.approx(0.7)
    assert m["avg_r_net"] == pytest.approx(round((70 * 1.0 - 30 * 0.1) / 100, 4))
    assert m["avg_r_net_oos"] == pytest.approx(-0.1)
    assert m["total_r_net"] == pytest.approx(67.0)
    assert m["cost_r_avg"] == pytest.approx(0.05)
    assert m["max_dd_r"] <= 0.0
    assert set(m["per_symbol"]) == {"EURUSD", "BTCUSD"}
    assert m["per_symbol"]["BTCUSD"]["n"] == 1
    assert set(m["per_year"]) == {"2025", "2026"}
    assert len(m["equity"]) <= hyp.EQUITY_MAX_POINTS
    assert m["equity"][-1]["r"] == pytest.approx(67.0)
    assert m["ci_low"] is not None and m["ci_low"] > 0
    assert m["p_value"] < 0.05
    assert 0 < m["ci_low"] < m["avg_r_net"] < m["ci_high"]

    empty = hyp.compute_trade_metrics([])
    assert empty["n"] == 0 and empty["avg_r_net"] is None and empty["equity"] == []
    assert empty["p_value"] == 1.0

    boot = hyp.bootstrap_mean([1.0, 1.0, 1.0], resamples=200, seed=1)
    assert boot["ci_low"] == pytest.approx(1.0)
    assert boot["p_value"] == pytest.approx(1.0 / 201.0)
    assert hyp.bootstrap_mean([])["p_value"] == 1.0


def test_equity_downsampled_to_200_and_max_dd():
    trades = _mk_trades(500, 0.1)
    for i, tr in enumerate(trades):
        tr["net_r"] = 1.0 if i % 2 == 0 else -2.0
    m = hyp.compute_trade_metrics(trades, resamples=100, seed=1)
    assert len(m["equity"]) <= 200
    assert m["max_dd_r"] < 0


# ── 9. гейты и вердикты ──────────────────────────────────────────────────────

def _gate_metrics(**overrides):
    per_symbol = {s: {"n": 10, "total_r_net": 1.0, "avg_r_net": 0.1, "hit_rate": 0.5}
                  for s in hyp.ALL_SYMBOLS}
    per_year = {"2025": {"n": 40, "total_r_net": 5.0, "avg_r_net": 0.1, "hit_rate": 0.5},
                "2026": {"n": 30, "total_r_net": 3.0, "avg_r_net": 0.1, "hit_rate": 0.5}}
    base = {
        "n": 70, "n_oos": 21, "hit_rate": 0.6, "avg_r_gross": 0.2,
        "avg_r_net": 0.15, "avg_r_net_oos": 0.1, "ci_low": 0.05,
        "ci_high": 0.25, "p_value": 0.0005, "total_r_net": 10.5,
        "max_dd_r": -1.0, "cost_r_avg": 0.05,
        "per_symbol": per_symbol, "per_year": per_year, "equity": [],
    }
    base.update(overrides)
    return base


def _evaluate(metrics, *, q=0.01, dsr=0.97, pbo=0.2):
    return hyp._evaluate_hypothesis(_defn(entry={"type": "donchian_breakout",
                                                  "lookback": 5}),
                                    metrics, q_value=q, dsr_value=dsr,
                                    pbo_value=pbo)


def test_gate_candidate_requires_all_conditions():
    status, gates, reasons = _evaluate(_gate_metrics())
    assert status == "candidate" and reasons == []
    assert gates["fdr_q"] == pytest.approx(0.01) and gates["fdr_ok"] is True
    assert gates["dsr"] == pytest.approx(0.97) and gates["dsr_ok"] is True
    assert gates["pbo"] == pytest.approx(0.2) and gates["pbo_ok"] is True
    assert gates["ci_positive"] is True
    assert gates["symbols_positive"] is True and gates["symbols_positive_count"] == 10
    assert gates["years_positive"] is True
    assert gates["years_positive_share"] == pytest.approx(1.0)


def test_gate_insufficient_on_small_samples():
    status, gates, reasons = _evaluate(_gate_metrics(n=29, n_oos=20))
    assert status == "insufficient" and "n_lt_30" in reasons
    status, gates, reasons = _evaluate(_gate_metrics(n=70, n_oos=19))
    assert status == "insufficient" and "oos_n_lt_20" in reasons
    assert gates["n_ok"] is False or gates["oos_n_ok"] is False


def test_gate_rejected_reasons_each_gate():
    cases = [
        ({"avg_r_net": 0.0}, {"q": 0.01, "dsr": 0.97, "pbo": 0.2}, "avg_r_net_le_0"),
        ({"avg_r_net_oos": -0.01}, {"q": 0.01, "dsr": 0.97, "pbo": 0.2},
         "avg_r_net_oos_le_0"),
        ({"hit_rate": 0.0}, {"q": 0.01, "dsr": 0.97, "pbo": 0.2}, "hit_rate_le_0"),
        ({"ci_low": -0.01}, {"q": 0.01, "dsr": 0.97, "pbo": 0.2}, "ci_low_le_0"),
        ({}, {"q": 0.2, "dsr": 0.97, "pbo": 0.2}, "fdr_q_gt_0.05"),
        ({}, {"q": 0.01, "dsr": 0.5, "pbo": 0.2}, "dsr_lt_0.95"),
        ({}, {"q": 0.01, "dsr": 0.97, "pbo": 0.6}, "pbo_ge_0.5_or_na"),
        ({}, {"q": 0.01, "dsr": 0.97, "pbo": None}, "pbo_ge_0.5_or_na"),
    ]
    for overrides, kw, expected in cases:
        status, gates, reasons = _evaluate(_gate_metrics(**overrides), **kw)
        assert status == "rejected", (expected, status, reasons)
        assert expected in reasons, (expected, reasons)

    sym_bad = {s: {"n": 10, "total_r_net": 1.0} for s in hyp.ALL_SYMBOLS[:5]}
    status, gates, reasons = _evaluate(_gate_metrics(per_symbol=sym_bad))
    assert status == "rejected" and "symbols_positive_lt_6" in reasons
    assert gates["symbols_positive"] is False and gates["symbols_positive_count"] == 5

    years_bad = {"2025": {"n": 40, "total_r_net": 1.0},
                 "2026": {"n": 30, "total_r_net": -1.0},
                 "2024": {"n": 10, "total_r_net": -1.0}}
    status, gates, reasons = _evaluate(_gate_metrics(per_year=years_bad))
    assert status == "rejected" and "years_positive_lt_50pct" in reasons
    assert gates["years_positive_share"] == pytest.approx(round(1.0 / 3.0, 4))


# ── 10. сквозной прогон реестра на синтетике ─────────────────────────────────

def test_registry_end_to_end_statuses_store_and_gates(synth_run):
    res = synth_run["res"]
    store = res["store"]
    assert store["schema_version"] == "hypotheses_v1"
    assert store["registry_hash"].startswith("sha256:")
    assert store["updated_at_utc"]
    by_id = {h["id"]: h for h in store["hypotheses"]}
    assert by_id["h_cand"]["status"] == "candidate"
    assert by_id["h_lose"]["status"] == "rejected"
    assert by_id["h_few"]["status"] == "insufficient"
    assert "n_lt_30" in by_id["h_few"]["status_reasons"]
    assert "avg_r_net_le_0" in by_id["h_lose"]["status_reasons"]

    counts = store["counts"]
    assert counts["total"] == 5
    assert counts["candidate"] == 3
    assert counts["rejected"] == 1
    assert counts["insufficient"] == 1
    assert counts["promoted"] == 0

    mt = store["multiple_testing"]
    assert mt["n_tested"] == 5 and mt["fdr_q"] == 0.05
    assert mt["pbo"] is not None and mt["pbo"] < 0.5
    assert mt["dsr_sr0"] is not None
    assert "note" in mt and mt["note"]

    cand = by_id["h_cand"]
    m = cand["metrics"]
    g = cand["gates"]
    for key in ("n", "n_oos", "hit_rate", "avg_r_gross", "avg_r_net",
                "avg_r_net_oos", "ci_low", "total_r_net", "max_dd_r",
                "cost_r_avg", "per_symbol", "per_year", "equity"):
        assert key in m
    assert m["n"] >= 30 and m["n_oos"] >= 20
    assert m["avg_r_net"] > 0 and m["avg_r_net_oos"] > 0
    assert m["ci_low"] > 0 and m["hit_rate"] > 0
    assert len(m["equity"]) <= 200
    assert len(cand["trades"]) <= 50
    for key in ("fdr_q", "dsr", "pbo", "ci_positive", "symbols_positive",
                "years_positive"):
        assert key in g
    assert g["fdr_q"] <= 0.05 and g["dsr"] >= 0.95 and g["pbo"] < 0.5
    assert g["ci_positive"] is True and g["symbols_positive"] is True
    assert g["years_positive"] is True
    assert g["symbols_positive_count"] >= 6
    assert len(m["per_symbol"]) == 10

    few = by_id["h_few"]
    assert few["metrics"]["n"] == 0
    assert few["metrics"]["equity"] == []
    assert few["gates"]["dsr"] == 0.0
    assert few["gates"]["fdr_q"] == 1.0
    assert res["elapsed_sec"] >= 0.0


def test_run_registry_empty_and_writes_store_atomically(tmp_path):
    empty = tmp_path / "hypotheses"
    empty.mkdir()
    store_path = tmp_path / "desk_hypotheses.json"
    res = hyp.run_registry(empty, store_file=store_path, now=_ts(2027, 1, 1, 12, 0))
    assert res["counts"] == {"total": 0, "candidate": 0, "rejected": 0,
                             "insufficient": 0, "promoted": 0}
    assert res["multiple_testing"]["n_tested"] == 0
    saved = hyp.load_store(store_path)
    assert saved["schema_version"] == "hypotheses_v1"
    assert saved["hypotheses"] == []
    assert saved["updated_at_utc"] == "2027-01-01T12:00:00Z"
    assert not list(tmp_path.glob(".*tmp*"))
    # нет файла -> пустой store без падения
    assert hyp.load_store(tmp_path / "missing.json") == {}


def test_funding_hypothesis_without_funding_is_insufficient(tmp_path):
    reg = tmp_path / "hypotheses"
    d = _defn("h_fund", entry={"type": "funding_extreme", "window_days": 3,
                               "threshold_pct": 0.05},
              stop={"type": "fixed_pct", "pct": 0.01},
              target={"type": "r_multiple", "r": 1.0}, hold=3,
              family="funding", horizon="swing", symbols=["BTCUSD"])
    _write_registry(reg, [d])
    bars = {"BTCUSD": [_flat(_ts(2025, 1, 1) + i * 86400) for i in range(40)]}
    res = hyp.run_registry(reg, bars_provider=lambda s, tf: bars.get(s, []),
                           funding_provider=lambda s: [], write=False)
    rec = res["store"]["hypotheses"][0]
    assert rec["status"] == "insufficient"
    assert "funding_data_unavailable" in rec["status_reasons"]


def test_direction_and_symbol_filter_in_registry(tmp_path):
    reg = tmp_path / "hypotheses"
    d = _defn("h_sym", entry={"type": "donchian_breakout", "lookback": 3},
              stop={"type": "atr_multiple", "k": 1.5},
              target={"type": "r_multiple", "r": 1.5}, hold=8,
              direction="long", symbols=["EURUSD"])
    _write_registry(reg, [d])
    bars = {"EURUSD": _rnd_bars(1, n=120), "BTCUSD": _rnd_bars(2, n=120)}
    res = hyp.run_registry(reg, bars_provider=lambda s, tf: bars.get(s, []),
                           cost_fn=lambda s, e, st, dd, x: {"cost_r": 0.0},
                           write=False)
    rec = res["store"]["hypotheses"][0]
    assert rec["metrics"]["n"] > 0
    assert set(rec["metrics"]["per_symbol"]) == {"EURUSD"}
    assert rec["metrics"]["n"] < 60  # один символ, выборка мала -> insufficient
    assert rec["status"] == "insufficient"


# ── 11. хранилище и CLI ──────────────────────────────────────────────────────

def test_cli_run_list_show_on_empty_registry(tmp_path, capsys, monkeypatch):
    empty = tmp_path / "hypotheses"
    empty.mkdir()
    store = tmp_path / "desk_hypotheses.json"
    monkeypatch.setenv("LD_DESK_HYPOTHESES", str(store))
    rc = hyp.main(["run", "--registry", str(empty), "--offline",
                   "--store", str(store)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "гипотез: 0" in out and "candidate: 0" in out
    assert store.is_file()

    rc = hyp.main(["run", "--registry", str(empty), "--offline",
                   "--store", str(store), "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["schema_version"] == "hypotheses_v1"
    assert payload["hypotheses"] == []

    rc = hyp.main(["list", "--store", str(store)])
    assert rc == 0 and "хранилище пусто" in capsys.readouterr().out
    rc = hyp.main(["list", "--store", str(store), "--json"])
    assert rc == 0 and json.loads(capsys.readouterr().out)["hypotheses"] == []
    rc = hyp.main(["show", "nope", "--store", str(store)])
    assert rc == 1 and "не найдена" in capsys.readouterr().out


def test_cli_invalid_registry_returns_2(tmp_path, capsys):
    reg = tmp_path / "hypotheses"
    reg.mkdir()
    (reg / "bad.json").write_text(json.dumps({"id": "bad", "title": "x"}),
                                  encoding="utf-8")
    rc = hyp.main(["run", "--registry", str(reg), "--offline",
                   "--store", str(tmp_path / "s.json")])
    assert rc == 2
    out = capsys.readouterr().out
    assert "ошибка реестра" in out and "bad.json" in out


def test_cli_run_show_promote_with_synthetic_data(tmp_path, capsys, monkeypatch):
    reg = tmp_path / "hypotheses"
    _write_registry(reg, _synth_registry_defs())
    bars = _synth_bars()
    store = tmp_path / "desk_hypotheses.json"
    fwd = tmp_path / "desk_hyp_forward.json"
    journal = tmp_path / "desk_hyp_forward.jsonl"
    monkeypatch.setattr(hyp, "load_hyp_bars",
                        lambda symbol, tf, **kw: bars.get(symbol, []) if tf == "1d" else [])
    monkeypatch.setattr(hyp, "load_funding", lambda symbol, **kw: [])
    rc = hyp.main(["run", "--registry", str(reg), "--offline", "--store", str(store),
                   "--forward", str(fwd)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "candidate:" in out and "h_cand" in out
    saved = hyp.load_store(store)
    assert saved["counts"]["candidate"] >= 1

    rc = hyp.main(["list", "--store", str(store), "--json"])
    assert rc == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["counts"]["total"] == 5
    assert all("metrics" in h and "gates" in h for h in listed["hypotheses"])

    rc = hyp.main(["show", "h_cand", "--store", str(store), "--forward", str(fwd),
                   "--journal", str(journal), "--json"])
    assert rc == 0
    detail = json.loads(capsys.readouterr().out)
    assert detail["id"] == "h_cand"
    assert detail["status"] == "candidate"
    assert detail["definition"]["entry"]["type"] == "donchian_breakout"
    assert detail["per_symbol"] and detail["per_year"]
    assert len(detail["equity"]) <= 200
    assert len(detail["trades"]) <= 50
    assert detail["forward_paper"]["promoted"] is False

    rc = hyp.main(["promote", "h_cand", "--store", str(store), "--forward", str(fwd),
                   "--json"])
    assert rc == 0
    prom = json.loads(capsys.readouterr().out)
    assert prom["ok"] is True and prom["promoted_to_forward"] is True
    assert prom["forward"]["status"] == "promoted"
    assert hyp.load_store(store)["counts"]["promoted"] == 1
    fwd_state = json.loads(fwd.read_text(encoding="utf-8"))
    assert "h_cand" in fwd_state["promoted"]
    assert fwd_state["promoted"]["h_cand"]["status"] == "promoted"

    rc = hyp.main(["promote", "h_few", "--store", str(store), "--forward", str(fwd),
                   "--json"])
    assert rc == 1
    bad = json.loads(capsys.readouterr().out)
    assert bad["ok"] is False and bad["error"] == "not_candidate"

    rc = hyp.main(["show", "h_cand", "--store", str(store), "--forward", str(fwd),
                   "--journal", str(journal)])
    assert rc == 0
    assert "статус: candidate" in capsys.readouterr().out


# ── 12. promote + tick_forward: изоляция и paper-трекинг ────────────────────

def _forward_store(tmp_path, synth_run):
    store = tmp_path / "desk_hypotheses.json"
    fwd = tmp_path / "desk_hyp_forward.json"
    journal = tmp_path / "desk_hyp_forward.jsonl"
    hyp.save_store(synth_run["res"]["store"], store)
    return store, fwd, journal


def _fwd_bars(stage):
    """Бары EURUSD для форвардного теста: stage=0 последний бар — сигнал."""
    t0 = _ts(2026, 1, 1)
    bars = [_flat(t0 + i * 86400, 100.0, 0.5) for i in range(20)]
    t_sig = t0 + 20 * 86400
    bars.append(_bar(t_sig, 100, 102.2, 99.8, 102.0))
    if stage >= 1:
        bars.append(_bar(t_sig + 86400, 102.5, 103.0, 102.2, 102.8))
    if stage >= 2:
        bars.append(_bar(t_sig + 2 * 86400, 102.8, 106.0, 102.4, 102.9))
    return bars, t_sig


def test_promote_only_candidate_and_idempotent(tmp_path, synth_run):
    store, fwd, journal = _forward_store(tmp_path, synth_run)
    bad = hyp.promote("h_lose", store_file=store, forward_file=fwd,
                      now=_ts(2026, 1, 1))
    assert bad["ok"] is False and bad["error"] == "not_candidate"
    assert bad["status_code"] == 409
    missing = hyp.promote("nope", store_file=store, forward_file=fwd)
    assert missing["ok"] is False and missing["error"] == "not_found"
    empty = hyp.promote("h_cand", store_file=tmp_path / "nope.json",
                        forward_file=fwd)
    assert empty["ok"] is False and empty["error"] == "store_missing"

    now = _ts(2026, 1, 20, 12, 0)
    ok = hyp.promote("h_cand", store_file=store, forward_file=fwd, now=now)
    assert ok["ok"] is True and ok["promoted_to_forward"] is True
    assert ok["forward"]["status"] == "promoted"
    assert ok["forward"]["promoted_at_utc"] == "2026-01-20T12:00:00Z"
    saved = hyp.load_store(store)
    rec = next(h for h in saved["hypotheses"] if h["id"] == "h_cand")
    assert rec["promoted_to_forward"] is True
    assert saved["counts"]["promoted"] == 1
    # повторный promote идемпотентен
    again = hyp.promote("h_cand", store_file=store, forward_file=fwd, now=now)
    assert again["ok"] is True and again["promoted_to_forward"] is True
    assert saved["counts"]["promoted"] == 1
    # store с новым прогоном сохраняет promoted_to_forward
    res2 = hyp.run_registry(synth_run["reg"], bars_provider=lambda s, tf: (
        synth_run["bars"].get(s, []) if tf == "1d" else []),
        cost_fn=lambda s, e, st, dd, x: {"cost_r": 0.02},
        store_file=store, forward_file=fwd, write=True)
    rec2 = next(h for h in res2["store"]["hypotheses"] if h["id"] == "h_cand")
    assert rec2["promoted_to_forward"] is True
    assert res2["store"]["counts"]["promoted"] == 1


def test_tick_forward_pending_open_closed_and_isolation(tmp_path, synth_run, monkeypatch):
    store, fwd, journal = _forward_store(tmp_path, synth_run)
    prod = tmp_path / "desk_predictions.jsonl"
    monkeypatch.setenv("LD_DESK_JOURNAL", str(prod))
    monkeypatch.setenv("LD_DESK_HYP_FORWARD", str(fwd))
    monkeypatch.setenv("LD_DESK_HYP_FORWARD_JOURNAL", str(journal))

    bars0, t_sig = _fwd_bars(0)
    promote_at = t_sig - 3600
    ok = hyp.promote("h_cand", store_file=store, forward_file=fwd, now=promote_at)
    assert ok["ok"] is True

    # тик без продвинутых гипотез — no-op без записи файлов
    empty_fwd = tmp_path / "empty_forward.json"
    empty_journal = tmp_path / "empty_journal.jsonl"
    noop = hyp.tick_forward(now_dt=t_sig + 90000, allow_network=False,
                            forward_file=empty_fwd, journal_file=empty_journal,
                            bars_provider=lambda s, tf: [])
    assert noop["promoted"] == 0 and noop["created"] == 0
    assert not empty_fwd.exists() and not empty_journal.exists()

    def cost_fn(s, e, st, dd, x):
        return {"cost_r": 0.05, "measured": False, "source": "test",
                "cost_model": "test"}

    # 1) сигнал на последнем закрытом баре -> pending (entry ещё неизвестен)
    now1 = t_sig + 86400 + 10
    res1 = hyp.tick_forward(
        now_dt=now1, allow_network=False, symbols=["EURUSD"],
        forward_file=fwd, journal_file=journal,
        bars_provider=lambda s, tf: bars0 if s == "EURUSD" and tf == "1d" else [],
        cost_fn=cost_fn)
    assert res1["created"] == 1 and res1["graded"] == 0
    assert res1["n_open"] == 1 and res1["n_closed"] == 0
    rows = hyp.load_forward_journal(journal)
    assert len(rows) == 1
    row = next(iter(rows.values()))
    assert row["source"] == "hyp_forward" and row["hypothesis_id"] == "h_cand"
    assert row["symbol"] == "EURUSD" and row["status"] == "open"
    assert row["entry"] is None and row["signal_bar_time"] == t_sig
    assert row["direction"] == "long"
    lines_1 = len(journal.read_text(encoding="utf-8").strip().splitlines())
    assert lines_1 == 1

    # 2) следующий бар закрылся -> вход по open t+1, позиция открыта
    bars1, _ = _fwd_bars(1)
    now2 = t_sig + 2 * 86400 + 10
    res2 = hyp.tick_forward(
        now_dt=now2, allow_network=False, symbols=["EURUSD"],
        forward_file=fwd, journal_file=journal,
        bars_provider=lambda s, tf: bars1 if s == "EURUSD" and tf == "1d" else [],
        cost_fn=cost_fn)
    assert res2["created"] == 0 and res2["updated"] == 1
    assert res2["n_open"] == 1 and res2["n_closed"] == 0
    row2 = hyp.load_forward_journal(journal)[row["id"]]
    assert row2["entry"] == pytest.approx(102.5)
    assert row2["stop"] < row2["entry"] < row2["target"]
    assert row2["status"] == "open"
    lines_2 = len(journal.read_text(encoding="utf-8").strip().splitlines())
    assert lines_2 == 1  # одна строка на уникальный сигнал, снимок обновлён

    # 3) бар закрылся по цели -> closed, stop-first грейдинг, статистика
    bars2, _ = _fwd_bars(2)
    now3 = t_sig + 3 * 86400 + 10
    res3 = hyp.tick_forward(
        now_dt=now3, allow_network=False, symbols=["EURUSD"],
        forward_file=fwd, journal_file=journal,
        bars_provider=lambda s, tf: bars2 if s == "EURUSD" and tf == "1d" else [],
        cost_fn=cost_fn)
    assert res3["updated"] == 1 and res3["graded"] == 1
    assert res3["n_open"] == 0 and res3["n_closed"] == 1
    row3 = hyp.load_forward_journal(journal)[row["id"]]
    assert row3["status"] == "closed" and row3["exit_reason"] == "target"
    assert row3["gross_r"] == pytest.approx(1.5)
    assert row3["net_r"] == pytest.approx(1.45)
    stats = hyp.forward_status("h_cand", forward_path=fwd, journal_path=journal)
    assert stats["promoted"] is True and stats["n_closed"] == 1
    assert stats["n_open"] == 0
    assert stats["avg_r_net"] == pytest.approx(1.45)
    lines_3 = len(journal.read_text(encoding="utf-8").strip().splitlines())
    assert lines_3 == 1
    closed_text = journal.read_text(encoding="utf-8")

    # 4) повторный тик и изменённые будущие бары не перегрейдят закрытую запись
    bars_alt, _ = _fwd_bars(2)
    bars_alt[-1] = _bar(bars_alt[-1]["time"], 102.8, 103.0, 102.4, 102.9)
    res4 = hyp.tick_forward(
        now_dt=now3 + 3600, allow_network=False, symbols=["EURUSD"],
        forward_file=fwd, journal_file=journal,
        bars_provider=lambda s, tf: bars_alt if s == "EURUSD" and tf == "1d" else [],
        cost_fn=lambda s, e, st, dd, x: {"cost_r": 0.05})
    assert res4["created"] == 0 and res4["updated"] == 0
    assert journal.read_text(encoding="utf-8") == closed_text
    row4 = hyp.load_forward_journal(journal)[row["id"]]
    assert row4["status"] == "closed" and row4["exit_reason"] == "target"
    assert not list(journal.parent.glob(f".{journal.name}.tmp*"))

    # прод-журнал и посторонние файлы не тронуты
    assert not prod.exists()
    text = journal.read_text(encoding="utf-8")
    assert "hyp_forward" in text and "h_cand" in text
    fwd_state = json.loads(fwd.read_text(encoding="utf-8"))
    assert fwd_state["stats"]["h_cand"]["n_closed"] == 1
    assert fwd_state["last_tick_utc"] == iso_utc(now3 + 3600)


def test_tick_forward_cli_and_forward_status(tmp_path, synth_run, capsys, monkeypatch):
    store, fwd, journal = _forward_store(tmp_path, synth_run)
    bars0, t_sig = _fwd_bars(0)
    hyp.promote("h_cand", store_file=store, forward_file=fwd, now=t_sig - 3600)
    monkeypatch.setattr(hyp, "load_hyp_bars",
                        lambda symbol, tf, **kw: bars0 if symbol == "EURUSD" and tf == "1d" else [])
    monkeypatch.setattr(hyp, "load_funding", lambda symbol, **kw: [])
    rc = hyp.main(["tick-forward", "--offline", "--forward", str(fwd),
                   "--journal", str(journal), "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert "promoted" in payload and "stats" in payload
    status = hyp.forward_status(forward_path=fwd, journal_path=journal)
    assert status["schema_version"] == "hyp_forward_v1"
    assert status["promoted"]["h_cand"]["promoted"] is True
    missing = hyp.forward_status("nope", forward_path=fwd, journal_path=journal)
    assert missing["promoted"] is False and missing["n_open"] == 0


def test_forward_tick_calls_tick_forward_isolated(tmp_path, synth_run, monkeypatch):
    store, fwd, journal = _forward_store(tmp_path, synth_run)
    bars0, t_sig = _fwd_bars(0)
    hyp.promote("h_cand", store_file=store, forward_file=fwd, now=t_sig - 3600)

    prod = tmp_path / "desk_predictions.jsonl"
    monkeypatch.setenv("LD_DESK_HYP_FORWARD", str(fwd))
    monkeypatch.setenv("LD_DESK_HYP_FORWARD_JOURNAL", str(journal))
    monkeypatch.setenv("LD_DESK_JOURNAL", str(prod))
    monkeypatch.setenv("LD_DESK_SETTINGS", str(tmp_path / "desk_settings.json"))
    monkeypatch.setenv("LD_DESK_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("LD_DESK_BG", "0")
    monkeypatch.setenv("LD_DESK_FORWARD", "0")
    monkeypatch.setenv("LD_DESK_NETWORK", "0")
    monkeypatch.setenv("LD_DESK_ALERTS", "0")
    monkeypatch.setenv("LD_DESK_FORWARD_STATE", str(tmp_path / "forward.json"))
    monkeypatch.setenv("LD_DESK_FORWARD_DAILY", str(tmp_path / "forward_daily.json"))
    monkeypatch.setenv("LD_DESK_EXPERIMENTS", str(tmp_path / "experiments.jsonl"))
    monkeypatch.setenv("LD_DESK_REPLAY", str(tmp_path / "replay.json"))
    monkeypatch.setenv("LD_DESK_REPLAY_JOURNAL", str(tmp_path / "replay_journal.jsonl"))
    (tmp_path / "desk_settings.json").write_text(
        json.dumps({"watchlist": ["EURUSD"], "timeframes": ["15m", "1d"],
                    "locale": "ru"}), encoding="utf-8")
    monkeypatch.setattr(hyp, "load_hyp_bars",
                        lambda symbol, tf, **kw: bars0 if symbol == "EURUSD" and tf == "1d" else [])
    monkeypatch.setattr(hyp, "load_funding", lambda symbol, **kw: [])

    now = datetime.fromtimestamp(t_sig + 86400 + 10, timezone.utc)
    res = forward.tick(now=now, allow_network=False, symbols=["EURUSD"])
    assert "hypotheses" in res
    assert res["hypotheses"]["promoted"] == 1
    assert res["hypotheses"]["created"] == 1
    assert res["hypotheses"]["n_open"] == 1
    assert res["errors"] == []
    rows = hyp.load_forward_journal(journal)
    assert len(rows) == 1
    assert next(iter(rows.values()))["source"] == "hyp_forward"
    if prod.exists():
        text = prod.read_text(encoding="utf-8")
        assert "hyp_forward" not in text and "h_cand" not in text
