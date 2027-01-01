"""Тесты headless-агента тренажёра: gym, анти-утечка, политики, цикл, CLI."""
from __future__ import annotations

import json
import math
import random

import pytest

from liquidity_desk.desk.models import iso_utc
from liquidity_desk.research import replay_agent as ra


def _bars(n=400, step=900, start_ts=1_750_000_000, base=100.0, drift=0.02):
    out = []
    price = base
    rnd = random.Random(42)
    for i in range(n):
        price = price + drift + rnd.uniform(-0.4, 0.4)
        o = price - 0.1
        c = price
        h = max(o, c) + 0.5
        l = min(o, c) - 0.5
        out.append({"time": start_ts + i * step, "open": round(o, 6),
                    "high": round(h, 6), "low": round(l, 6),
                    "close": round(c, 6), "volume": 100.0 + i})
    return out


def _flat_bars(n=260, price=100.0, start_ts=1_750_000_000, step=900):
    out = []
    for i in range(n):
        out.append({"time": start_ts + i * step, "open": price, "high": price + 0.4,
                    "low": price - 0.4, "close": price, "volume": 100.0 + i})
    return out


def _daily_bars(n=90, start_ts=1_700_000_000, breakout_close=130.0):
    out = []
    for i in range(n):
        t = start_ts + i * 86400
        if i < 59:
            o, c, h, l = 100.0, 100.0 + (0.5 if i % 2 else -0.5), 101.0, 99.0
        elif i == 59:
            o, c, h, l = 100.0, breakout_close, breakout_close + 1.0, 99.0
        elif i == 60:
            o, c, h, l = breakout_close, breakout_close + 1.0, breakout_close + 2.0, breakout_close - 1.0
        else:
            o = breakout_close + 1.0
            c = o
            h = o + 1.0
            l = o - 1.0
        out.append({"time": t, "open": o, "high": h, "low": l,
                    "close": c, "volume": 100.0 + i})
    return out


def _breakout_policy(**patch):
    pol = ra.make_policy("test_breakout", "Тест-пробой", "breakout", "15m",
                         entry_type="breakout", lookback=20, stop_atr=1.5,
                         tp_r=2.0, window_bars=20)
    pol.update(patch)
    return pol


class _OncePolicy(ra.BasePolicy):
    """Тестовая политика: на заданном курсоре возвращает заданное действие."""

    def __init__(self, at_cursor: int, action: dict):
        super().__init__({"id": "once", "title": "once"})
        self.at_cursor = at_cursor
        self.action = action
        self.seen_cursors = []

    def act(self, obs: dict) -> dict:
        self.seen_cursors.append(obs["cursor"])
        if obs["cursor"] == self.at_cursor:
            return dict(self.action)
        return {"action": "pass", "reason": "wait"}


class _RecordingPolicy(ra.BasePolicy):
    def __init__(self, inner: ra.BasePolicy):
        super().__init__({"id": "rec", "title": "rec"})
        self.inner = inner
        self.records = []

    def reset(self, seed: int) -> None:
        super().reset(seed)
        self.inner.reset(seed)

    def act(self, obs: dict) -> dict:
        feats = dict(obs.get("features") or {})
        self.records.append({
            "cursor": obs["cursor"],
            "bar_time": obs["bar_time"],
            "visible_len": obs["visible_len"],
            "last_visible_time": int(obs["visible"][-1]["time"]),
            "features": feats,
            "positions": [dict(p) for p in obs["positions"]],
            "realized_r": obs["realized_r"],
            "equity": obs["equity"],
            "settings": dict(obs["settings"]),
        })
        return self.inner.act(obs)


# ── признаки и анти-утечка ───────────────────────────────────────────────────

def test_features_causal_and_future_invariant():
    bars = _bars(300)
    feats = ra.compute_features(bars[:220])
    assert feats["close"] == round(bars[219]["close"], 8)
    assert 0.0 <= feats["vol_rank"] <= 1.0
    assert feats["trend"] in (-1, 0, 1)
    assert "prior_high_20" in feats and "rsi2" in feats
    mutated = [dict(b) for b in bars]
    for b in mutated[220:]:
        for key in ("open", "high", "low", "close"):
            b[key] *= 3.0
    assert ra.compute_features(mutated[:220]) == feats


def test_truncation_obs_and_decisions_identical_without_future():
    bars = _bars(400, drift=0.2)
    cut = 235
    mutated = [dict(b) for b in bars]
    for b in mutated[cut:]:
        for key in ("open", "high", "low", "close"):
            b[key] *= 2.5
    start_utc = iso_utc(int(bars[200]["time"]))
    rec1 = _RecordingPolicy(ra.build_policy(_breakout_policy()))
    rec2 = _RecordingPolicy(ra.build_policy(_breakout_policy()))
    res1 = ra.run_session(rec1, "AAA", "15m", start_at_utc=start_utc,
                          warmup_bars=60, max_bars=60, seed=11, bars=bars)
    res2 = ra.run_session(rec2, "AAA", "15m", start_at_utc=start_utc,
                          warmup_bars=60, max_bars=60, seed=11, bars=mutated)
    obs1 = [r for r in rec1.records if r["cursor"] < cut]
    obs2 = [r for r in rec2.records if r["cursor"] < cut]
    assert obs1 and obs1 == obs2
    for rec in rec1.records:
        assert rec["visible_len"] == rec["cursor"] + 1
        assert rec["last_visible_time"] == int(bars[rec["cursor"]]["time"])
    dec1 = [d for d in res1["decisions"] if int(d["cursor"]) < cut]
    dec2 = [d for d in res2["decisions"] if int(d["cursor"]) < cut]
    assert dec1 == dec2
    assert any(d["action"] == "enter" for d in res1["decisions"])
    cut_ts = int(bars[cut]["time"])
    tr1 = [t for t in res1["trades"] if t["exit_ts"] < cut_ts]
    tr2 = [t for t in res2["trades"] if t["exit_ts"] < cut_ts]
    assert tr1 == tr2
    # журнал решений не содержит баров правее курсора решения
    for rec in res1["decisions"]:
        assert rec["cursor"] < 200 + 60


# ── gym: исполнение, next-open, stop-first, R-учёт, finish ───────────────────







# ── политики ─────────────────────────────────────────────────────────────────







# ── метрики, ошибки, множественные сравнения, вердикт ───────────────────────

def _trade(policy_id="p1", session_id="s1", r_net=0.5, cost=0.1, reason="tp",
           symbol="EURUSD", hour=10, trend=1, vol_rank=0.6, side="long",
           exit_ts=1_750_000_000, fill_ts=1_749_990_000):
    return {
        "policy_id": policy_id, "session_id": session_id, "symbol": symbol,
        "tf": "15m", "split": "train", "side": side, "rule_id": None,
        "entry": 100.0, "initial_stop": 99.0, "r_net": r_net,
        "r_gross": round(r_net + cost, 4), "cost_r": cost,
        "exit_reason": reason, "mfe_r": 1.2, "mae_r": -0.4, "bars_held": 5,
        "window_bars": 20, "created_ts": fill_ts - 900, "fill_ts": fill_ts,
        "exit_ts": exit_ts, "signal_bar_utc": iso_utc(fill_ts - 900),
        "fill_utc": iso_utc(fill_ts), "exit_utc": iso_utc(exit_ts),
        "cost_est_r": cost, "rationale": "тест",
        "features": {"hour": hour, "trend": trend, "vol_rank": vol_rank,
                     "atr_pct": 0.5},
    }








# ── расписание, фазы, CLI ────────────────────────────────────────────────────



def _synthetic_loader():
    bars_by_key = {
        ("AAA", "15m"): _bars(420, drift=0.2),
        ("BBB", "15m"): _bars(420, drift=-0.2),
    }
    return lambda sym, tf: bars_by_key[(sym, tf)]


def test_train_validate_phases_end_to_end(tmp_path):
    hyps = [
        _breakout_policy(),
        _breakout_policy(id="test_breakout_trend", title="Тест-пробой тренд",
                         trend_filter="with"),
    ]
    baselines = [ra.PASS_POLICY, ra.RANDOM_POLICY,
                 ra.make_policy("orb_m15", "ORB M15", "rule", "15m",
                                rule_id="orb_m15", window_bars=32)]
    loader = _synthetic_loader()
    report = ra.run_learning_loop(
        symbols=["AAA", "BBB"], tfs=["15m"], train_per_tf=2, oos_per_tf=2,
        horizon_by_tf={"15m": 25}, warmup_by_tf={"15m": 60},
        out_dir=tmp_path, seed=3, resamples=200, hypotheses=hyps,
        baselines=baselines, bars_loader=loader, log_print=False)
    meta = report["meta"]
    assert meta["train_sessions"] == 2 and meta["oos_sessions"] == 2
    assert report["train"]["candidate_id"] in report["train"]["tested"]
    assert report["validation"]["candidate_id"] == report["train"]["candidate_id"]
    assert report["validation"]["single_run"] is True
    assert report["verdict"]["edge_found"] is False
    assert report["verdict"]["status"] in ("no_edge", "insufficient_data")
    for name in ("state.json", "train_report.json", "validation.json",
                 "report.json", "decisions.jsonl", "decisions_train.jsonl",
                 "decisions_oos.jsonl", "diary.md", "run.log",
                 "signal_cache.json"):
        assert (tmp_path / name).is_file(), name
    state = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert state["candidate_id"] == report["train"]["candidate_id"]
    assert state["n_trials"] >= len(hyps)
    assert state["train_sessions"] and state["oos_sessions"]
    diary = (tmp_path / "diary.md").read_text(encoding="utf-8")
    assert "Дневник обучения" in diary and "Held-out OOS" in diary
    assert "Вердикт" in diary
    log_text = (tmp_path / "run.log").read_text(encoding="utf-8")
    assert "train старт:" in log_text and "validate готов:" in log_text
    with pytest.raises(ra.AlreadyValidatedError):
        ra._validate_phase_impl(state, out_dir=tmp_path, bars_loader=loader,
                                resamples=200, log_print=False)
    # повтор с force разрешён (тот же кандидат, тот же OOS-период)
    report2 = ra._validate_phase_impl(state, out_dir=tmp_path, bars_loader=loader,
                                      resamples=200, force=True, log_print=False)
    assert report2["validation"]["candidate_id"] == state["candidate_id"]
