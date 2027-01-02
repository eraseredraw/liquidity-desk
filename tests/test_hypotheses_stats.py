"""Audit of multiple-testing math in hypotheses.py: BH-FDR, DSR, PBO (CSCV).

The tests compare the module against independent reference implementations
and verify that run_registry feeds the whole registry (all hypotheses,
including zero-trade columns) into each correction.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pytest

from liquidity_desk.desk import hypotheses as hyp

ROOT = Path(__file__).resolve().parents[1]
N01 = NormalDist()
EULER_GAMMA = 0.5772156649015329


# ── reference implementations ────────────────────────────────────────────────

def _ref_bh(p_values: dict[str, float]) -> dict[str, float]:
    items = sorted(((k, float(v)) for k, v in p_values.items()), key=lambda kv: (kv[1], kv[0]))
    m = len(items)
    q = {}
    running = 1.0
    for idx in range(m - 1, -1, -1):
        running = min(running, items[idx][1] * m / (idx + 1))
        q[items[idx][0]] = min(1.0, running)
    return q


def _ref_psr(sr: float, T: int, skew: float, kurt: float, sr_star: float = 0.0) -> float:
    v = 1.0 - skew * sr + (kurt - 1.0) / 4.0 * sr ** 2
    return float(N01.cdf((sr - sr_star) * math.sqrt(T - 1) / math.sqrt(v)))


def _ref_sr0(n: int, var: float) -> float:
    if n < 2 or var <= 0:
        return 0.0
    return math.sqrt(var) * ((1 - EULER_GAMMA) * N01.inv_cdf(1 - 1 / n)
                             + EULER_GAMMA * N01.inv_cdf(1 - 1 / (n * math.e)))


def _ref_sr(x: np.ndarray) -> float:
    sd = float(np.std(x, ddof=1))
    return 0.0 if not sd > 0 else float(np.mean(x) / sd)


def _ref_skew_kurt(x: np.ndarray) -> tuple[float, float]:
    m = float(np.mean(x))
    d = x - m
    m2 = float(np.mean(d ** 2))
    if m2 <= 0:
        return 0.0, 3.0
    return float(np.mean(d ** 3) / m2 ** 1.5), float(np.mean(d ** 4) / m2 ** 2)


def _ref_pbo(M: np.ndarray, S: int) -> float:
    from itertools import combinations
    T, N = M.shape
    usable = T - (T % S)
    blocks = np.split(M[T - usable:], S)
    b_sum = np.stack([b.sum(axis=0) for b in blocks])
    b_sq = np.stack([(b ** 2).sum(axis=0) for b in blocks])
    b_n = np.array([len(b) for b in blocks], dtype=float)

    def sr(s, sq, n):
        mean = s / n
        var = (sq - s * s / n) / (n - 1.0)
        out = np.zeros_like(s)
        ok = var > 0
        out[ok] = mean[ok] / np.sqrt(var[ok])
        return out

    below = 0
    combs = list(combinations(range(S), S // 2))
    for comb in combs:
        sel = list(comb)
        oos = [i for i in range(S) if i not in sel]
        sr_is = sr(b_sum[sel].sum(0), b_sq[sel].sum(0), b_n[sel].sum())
        sr_oos = sr(b_sum[oos].sum(0), b_sq[oos].sum(0), b_n[oos].sum())
        best = int(np.argmax(sr_is))
        v = sr_oos[best]
        rank = ((sr_oos < v).sum() + (sr_oos <= v).sum() + 1) / 2.0
        lam = rank / (N + 1.0)
        if lam <= 0.5:
            below += 1
    return below / len(combs)


# ── BH-FDR ───────────────────────────────────────────────────────────────────

def test_bh_fdr_matches_reference_and_handles_all_trials():
    p = {"a": 0.001, "b": 0.02, "c": 0.04, "d": 0.5, "e": 1.0}
    got = hyp.bh_fdr(p)
    ref = _ref_bh(p)
    for k in p:
        assert got[k] == pytest.approx(ref[k], abs=1e-12)
    # m = 5, not the number of "promising" trials
    assert got["a"] == pytest.approx(0.005, abs=1e-12)
    assert all(0.0 <= v <= 1.0 for v in got.values())
    # q-values are monotone in p
    ordered = sorted(p, key=lambda k: p[k])
    for a, b in zip(ordered, ordered[1:]):
        assert got[a] <= got[b] + 1e-12
    assert hyp.bh_fdr({}) == {}


# ── DSR / PSR ────────────────────────────────────────────────────────────────

def test_psr_and_deflated_sharpe_match_reference():
    for sr, T, skew, kurt in [(0.05, 500, 0.0, 3.0), (0.1, 250, -1.5, 8.0),
                              (-0.02, 1000, 0.5, 4.0)]:
        assert hyp.psr(sr, T, skew, kurt) == pytest.approx(
            _ref_psr(sr, T, skew, kurt), abs=1e-12)
        assert hyp.psr(sr, T, skew, kurt, sr_star=0.02) == pytest.approx(
            _ref_psr(sr, T, skew, kurt, 0.02), abs=1e-12)
        for n_trials, var in [(1, 0.001), (10, 0.002), (58, 0.0056)]:
            sr0 = hyp.expected_max_sr(n_trials, var)
            assert sr0 == pytest.approx(_ref_sr0(n_trials, var), abs=1e-12)
            got = hyp.deflated_sharpe(sr, T, skew, kurt, n_trials, var)
            assert got == pytest.approx(_ref_psr(sr, T, skew, kurt, sr0), abs=1e-12)


def test_deflated_sharpe_paper_example_and_trial_count_monotonicity():
    # Bailey & Lopez de Prado (2014) example: DSR 0.9004
    sr_annual, ppy, T, n_trials, sr_var_annual = 2.5, 250, 1250, 100, 0.5
    dsr = hyp.deflated_sharpe(sr_annual / math.sqrt(ppy), T, -3.0, 10.0,
                              n_trials, sr_var_annual / ppy)
    assert dsr == pytest.approx(0.9004, abs=0.001)
    # more trials -> higher SR0 -> lower DSR
    vals = [hyp.deflated_sharpe(0.1, 500, 0.0, 3.0, n, 0.01)
            for n in (2, 10, 50, 200, 1000)]
    assert all(a > b for a, b in zip(vals, vals[1:]))


def test_deflated_sharpe_matrix_uses_all_columns_and_raw_kurtosis():
    rng = np.random.default_rng(7)
    T, N = 200, 4
    mat = rng.normal(0.01, 0.1, size=(T, N))
    mat[:, 3] = 0.0  # never traded -> stays in as Sharpe 0
    cols = ["a", "b", "c", "zero"]
    res = hyp.deflated_sharpe_matrix(mat, columns=cols)
    srs = np.array([_ref_sr(mat[:, j]) for j in range(N)])
    v_sr = float(np.var(srs, ddof=1))
    assert res["n_trials"] == N
    assert res["T"] == T
    assert res["v_sr"] == pytest.approx(v_sr, abs=1e-8)
    sr0 = _ref_sr0(N, v_sr)
    assert res["sr0"] == pytest.approx(sr0, abs=1e-6)
    for j, col in enumerate(cols):
        skew, kurt = _ref_skew_kurt(mat[:, j])
        assert kurt >= 1.0 + skew ** 2
        assert res["per_column"][col]["sharpe_per_period"] == pytest.approx(srs[j], abs=1e-6)
        assert res["per_column"][col]["skew"] == pytest.approx(skew, abs=1e-4)
        assert res["per_column"][col]["kurt_raw"] == pytest.approx(kurt, abs=1e-4)
        expected = _ref_psr(srs[j], T, skew, kurt, sr0)
        assert res["per_column"][col]["dsr"] == pytest.approx(expected, abs=1e-4)
    assert res["per_column"]["zero"]["sharpe_per_period"] == 0.0
    expected_zero = _ref_psr(0.0, T, 0.0, 3.0, sr0)
    assert res["per_column"]["zero"]["dsr"] == pytest.approx(expected_zero, abs=1e-4)
    # explicit n_trials larger than the matrix columns raises SR0 and lowers DSR
    more = hyp.deflated_sharpe_matrix(mat, n_trials=200, columns=cols)
    assert more["sr0"] > res["sr0"]
    assert more["per_column"]["a"]["dsr"] <= res["per_column"]["a"]["dsr"]


# ── PBO ──────────────────────────────────────────────────────────────────────

def test_pbo_cscv_reference_cases():
    # in-sample winner flips between halves -> PBO 1.0
    A = np.array([1.0, 2.0, 1.0, 2.0, -1.0, -2.0, -1.0, -2.0])
    B = -A
    flip = hyp.pbo_cscv(np.column_stack([A, B]), blocks=2)
    assert flip["pbo"] == 1.0
    assert flip["n_splits"] == 2
    # same winner in both halves -> PBO 0.0
    C = np.array([1.0, 2.0, 1.0, 2.0, 1.0, 2.0, 1.0, 2.0])
    persist = hyp.pbo_cscv(np.column_stack([C, -C]), blocks=2)
    assert persist["pbo"] == 0.0
    # random matrix matches the independent reference implementation
    rng = np.random.default_rng(13)
    M = rng.normal(0.0, 0.05, size=(80, 5))
    got = hyp.pbo_cscv(M, blocks=4)
    assert got["pbo"] == pytest.approx(_ref_pbo(M, 4), abs=1e-4)
    assert got["blocks"] == 4
    assert got["n_splits"] == 6
    # degenerate inputs return None rather than a fake number
    assert hyp.pbo_cscv(M[:, :1], blocks=4)["pbo"] is None
    assert hyp.pbo_cscv(M[:4], blocks=4)["pbo"] is None


# ── whole-registry coverage in run_registry ──────────────────────────────────

def _ts(year, month, day):
    return int(datetime(year, month, day, tzinfo=timezone.utc).timestamp())


def _bars(seed, n=260):
    rng = np.random.default_rng(seed)
    start = _ts(2025, 1, 1)
    price = 100.0
    out = []
    for i in range(n):
        o = price
        c = price * (1.0 + float(rng.normal(0.0005, 0.01)))
        hi = max(o, c) * 1.005
        lo = min(o, c) * 0.995
        out.append({"time": start + i * 86400, "open": o, "high": hi,
                    "low": lo, "close": c, "volume": 100.0})
        price = c
    return out


def test_run_registry_feeds_whole_registry_into_fdr_dsr_pbo(tmp_path, monkeypatch):
    src = json.loads((ROOT / "hypotheses" / "d1_donchian10_swing.json").read_text())
    reg = tmp_path / "hypotheses"
    reg.mkdir()
    defs = [
        dict(src, id="h_a"),
        dict(src, id="h_b", entry={"type": "donchian_breakout", "lookback": 12}),
        dict(src, id="h_c", entry={"type": "donchian_breakout", "lookback": 5000}),
    ]
    for d in defs:
        (reg / f"{d['id']}.json").write_text(json.dumps(d), encoding="utf-8")

    captured: dict[str, object] = {}
    orig_fdr = hyp.bh_fdr
    orig_dsr = hyp.deflated_sharpe_matrix
    orig_pbo = hyp.pbo_cscv

    def fdr_spy(p_values):
        captured["fdr_keys"] = set(p_values)
        captured["fdr_p"] = dict(p_values)
        return orig_fdr(p_values)

    def dsr_spy(matrix, **kwargs):
        captured["dsr_shape"] = np.asarray(matrix).shape
        captured["dsr_n_trials"] = kwargs.get("n_trials")
        captured["dsr_columns"] = list(kwargs.get("columns") or [])
        return orig_dsr(matrix, **kwargs)

    def pbo_spy(matrix, **kwargs):
        captured["pbo_shape"] = np.asarray(matrix).shape
        return orig_pbo(matrix, **kwargs)

    monkeypatch.setattr(hyp, "bh_fdr", fdr_spy)
    monkeypatch.setattr(hyp, "deflated_sharpe_matrix", dsr_spy)
    monkeypatch.setattr(hyp, "pbo_cscv", pbo_spy)

    bars = _bars(31)
    result = hyp.run_registry(
        reg, bars_provider=lambda sym, tf: bars if tf == "1d" else [],
        funding_provider=lambda sym: [], resamples=50, write=False)
    store = result["store"]
    assert store["counts"]["total"] == 3
    assert captured["fdr_keys"] == {"h_a", "h_b", "h_c"}
    assert captured["dsr_shape"][1] == 3
    assert captured["dsr_n_trials"] == 3
    assert captured["dsr_columns"] == ["h_a", "h_b", "h_c"]
    assert captured["pbo_shape"][1] == 3
    # q-values in the store are the BH q-values over all three hypotheses
    q_ref = _ref_bh(captured["fdr_p"])
    for rec in store["hypotheses"]:
        assert rec["gates"]["fdr_q"] == pytest.approx(q_ref[rec["id"]], abs=1e-6)
    h_c = next(r for r in store["hypotheses"] if r["id"] == "h_c")
    assert h_c["metrics"]["n"] == 0
    assert h_c["status"] == "insufficient"
