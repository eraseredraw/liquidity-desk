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

def test_gym_next_open_fill_and_stop_first_and_r_accounting():
    bars = _flat_bars(260)
    # бар 200: сигнал на вход; бар 201: и стоп, и цель внутри диапазона
    bars[200] = {"time": bars[200]["time"], "open": 100.0, "high": 100.6,
                 "low": 99.4, "close": 100.0, "volume": 1.0}
    bars[201] = {"time": bars[201]["time"], "open": 100.5, "high": 112.0,
                 "low": 98.0, "close": 100.0, "volume": 1.0}
    pol = _OncePolicy(200, {"action": "enter", "side": "long", "type": "market",
                            "stop": 99.0, "target": 110.0, "size_r": 1.0,
                            "expires_bars": 1, "rationale": "тест входа"})
    res = ra.run_session(pol, "EURUSD", "15m",
                         start_at_utc=iso_utc(int(bars[200]["time"])),
                         warmup_bars=60, max_bars=5, seed=1, bars=bars)
    assert len(res["trades"]) == 1
    t = res["trades"][0]
    assert t["entry"] == pytest.approx(100.5)  # open следующего бара
    assert t["fill_utc"] == iso_utc(int(bars[201]["time"]))
    assert t["exit_reason"] == "sl"            # stop-first
    # R считается от планового входа (close сигнала 100.0) и стопа 99.0
    assert t["r_gross"] == pytest.approx((99.0 - 100.5) / 1.0, abs=1e-3)
    assert t["r_net"] == pytest.approx(t["r_gross"] - t["cost_r"], abs=1e-3)
    assert res["stats"]["n"] == 1 and res["stats"]["hit_rate"] == 0.0
    # цель внутри диапазона без стопа -> tp
    bars2 = [dict(b) for b in bars]
    bars2[201] = {"time": bars[201]["time"], "open": 100.5, "high": 112.0,
                  "low": 99.5, "close": 111.0, "volume": 1.0}
    pol2 = _OncePolicy(200, {"action": "enter", "side": "long", "type": "market",
                             "stop": 99.0, "target": 110.0, "size_r": 1.0,
                             "expires_bars": 1})
    res2 = ra.run_session(pol2, "EURUSD", "15m",
                          start_at_utc=iso_utc(int(bars[200]["time"])),
                          warmup_bars=60, max_bars=5, seed=1, bars=bars2)
    t2 = res2["trades"][0]
    assert t2["exit_reason"] == "tp"
    # цель 110 при плановом риске 1.0 (100.0 - 99.0): (110 - 100.5) / 1.0
    assert t2["r_gross"] == pytest.approx((110.0 - 100.5) / 1.0, abs=1e-3)
    assert t2["r_net"] == pytest.approx(t2["r_gross"] - t2["cost_r"], abs=1e-3)
    # rr вместо target
    pol3 = _OncePolicy(200, {"action": "enter", "side": "long", "type": "market",
                             "stop": 99.0, "rr": 2.0, "size_r": 1.0})
    res3 = ra.run_session(pol3, "EURUSD", "15m",
                          start_at_utc=iso_utc(int(bars[200]["time"])),
                          warmup_bars=60, max_bars=5, seed=1, bars=bars2)
    t3 = res3["trades"][0]
    assert t3["exit_reason"] == "tp"
    # rr=2 от close 100.0 и стопа 99.0 -> цель 102; фил 100.5 -> 1.5R
    assert t3["r_gross"] == pytest.approx(1.5, abs=1e-3)


def test_gym_finish_closes_open_position_at_last_close():
    bars = _flat_bars(260)
    bars[200] = {"time": bars[200]["time"], "open": 100.0, "high": 100.4,
                 "low": 99.6, "close": 100.0, "volume": 1.0}
    pol = _OncePolicy(200, {"action": "enter", "side": "long", "type": "market",
                            "stop": 90.0, "target": 150.0, "size_r": 1.0})
    res = ra.run_session(pol, "EURUSD", "15m",
                         start_at_utc=iso_utc(int(bars[200]["time"])),
                         warmup_bars=60, max_bars=3, seed=1, bars=bars)
    assert len(res["trades"]) == 1
    t = res["trades"][0]
    assert t["exit_reason"] == "session_end"
    assert t["exit_utc"] == iso_utc(int(bars[203]["time"]))
    assert t["bars_held"] >= 1
    assert res["bars_stepped"] == 3
    assert res["summary"]["action"] == "session_end"


def test_gym_be_and_trailing_modify():
    bars = _flat_bars(260)
    bars[200] = {"time": bars[200]["time"], "open": 100.0, "high": 100.4,
                 "low": 99.6, "close": 100.0, "volume": 1.0}
    # вход long: стоп 99 (1R), цель 110 (10R); бар 201 даёт MFE 1.5R
    bars[201] = {"time": bars[201]["time"], "open": 100.0, "high": 101.5,
                 "low": 99.8, "close": 101.2, "volume": 1.0}
    bars[202] = {"time": bars[202]["time"], "open": 101.2, "high": 101.3,
                 "low": 100.0, "close": 100.1, "volume": 1.0}
    be_policy = _OncePolicy(200, {"action": "enter", "side": "long", "type": "market",
                                  "stop": 99.0, "target": 110.0, "size_r": 1.0})
    # после входа управляем позицией: BE после +1R
    class _BeThenPass(ra.BasePolicy):
        def __init__(self):
            super().__init__({"id": "be", "title": "be"})

        def act(self, obs: dict) -> dict:
            if obs["cursor"] == 200:
                return {"action": "enter", "side": "long", "type": "market",
                        "stop": 99.0, "target": 110.0, "size_r": 1.0}
            if obs["cursor"] == 201 and obs["positions"]:
                return {"action": "modify", "trade_id": obs["positions"][0]["id"],
                        "modify": "be", "reason": "be_after_1R",
                        "rationale": "перенос в БУ после +1R"}
            return {"action": "pass", "reason": "wait"}

    res = ra.run_session(_BeThenPass(), "EURUSD", "15m",
                         start_at_utc=iso_utc(int(bars[200]["time"])),
                         warmup_bars=60, max_bars=6, seed=1, bars=bars)
    t = res["trades"][0]
    assert t["exit_reason"] == "be"
    assert t["r_gross"] == pytest.approx(0.0, abs=1e-6)
    assert any(d.get("action") == "modify" and d.get("modify") == "be"
               for d in res["decisions"])
    # трейлинг: MFE 1.5R -> стоп на entry + (1.5 - 0.5) * 1R = 101.0
    class _TrailPolicy(ra.BasePolicy):
        def __init__(self):
            super().__init__({"id": "trail", "title": "trail"})

        def act(self, obs: dict) -> dict:
            if obs["cursor"] == 200:
                return {"action": "enter", "side": "long", "type": "market",
                        "stop": 99.0, "target": 110.0, "size_r": 1.0}
            if obs["cursor"] == 201 and obs["positions"]:
                return {"action": "modify", "trade_id": obs["positions"][0]["id"],
                        "modify": "move_stop", "stop": 101.0,
                        "reason": "trail_0.5R", "rationale": "трейлинг 101.0"}
            return {"action": "pass", "reason": "wait"}

    res2 = ra.run_session(_TrailPolicy(), "EURUSD", "15m",
                          start_at_utc=iso_utc(int(bars[200]["time"])),
                          warmup_bars=60, max_bars=6, seed=1, bars=bars)
    t2 = res2["trades"][0]
    assert t2["r_gross"] == pytest.approx(1.0, abs=1e-3)
    assert any(d.get("action") == "modify" and d.get("modify") == "move_stop"
               for d in res2["decisions"])
    # параметризованная политика сама ставит БУ после +1R на пробое
    bo = _flat_bars(260)
    bo[200] = {"time": bo[200]["time"], "open": 100.0, "high": 101.5,
               "low": 99.9, "close": 101.2, "volume": 1.0}
    bo[201] = {"time": bo[201]["time"], "open": 101.2, "high": 103.0,
               "low": 101.0, "close": 102.5, "volume": 1.0}
    bo[202] = {"time": bo[202]["time"], "open": 102.5, "high": 102.6,
               "low": 100.5, "close": 101.0, "volume": 1.0}
    pol = ra.build_policy(_breakout_policy(be_at=1.0))
    res3 = ra.run_session(pol, "EURUSD", "15m",
                          start_at_utc=iso_utc(int(bo[200]["time"])),
                          warmup_bars=60, max_bars=6, seed=1, bars=bo)
    assert any(d.get("action") == "modify" and d.get("modify") == "be"
               for d in res3["decisions"])
    assert res3["trades"][0]["exit_reason"] == "be"
    assert res3["trades"][0]["r_gross"] == pytest.approx(0.0, abs=1e-6)
    assert be_policy.at_cursor == 200


# ── политики ─────────────────────────────────────────────────────────────────

def test_param_policy_filters_and_determinism():
    bars = _bars(240, drift=0.0)
    last = dict(bars[219])
    last["close"] = 104.0
    last["high"] = 104.5
    visible = bars[:219] + [last]
    obs = {"symbol": "EURUSD", "tf": "15m", "cursor": 219, "positions": [],
           "visible": visible, "features": ra.compute_features(visible),
           "settings": {"risk_pct": 0.5}, "bar_time": int(last["time"])}
    act = ra.build_policy(_breakout_policy()).act(obs)
    assert act["action"] == "enter" and act["side"] == "long"
    assert act["stop"] < obs["features"]["close"] < act["target"]
    assert act["rr"] if "rr" in act else act["target"] > act["features"]["close"]
    assert "пробой 20" in act["rationale"]
    # фильтр издержек
    act_cost = ra.build_policy(_breakout_policy(max_cost_r=0.00001)).act(obs)
    assert act_cost["action"] == "skip" and act_cost["reason"] == "cost"
    # фильтр часов
    hour = obs["features"]["hour"]
    act_hour = ra.build_policy(_breakout_policy(
        hour_start=(hour + 1) % 24, hour_end=(hour + 2) % 24)).act(obs)
    assert act_hour["action"] == "skip" and act_hour["reason"] == "hour"
    # тренд против: разворот вниз на растущем тренде
    up = _bars(240, drift=0.05)
    down_last = dict(up[219])
    down_last["close"] = 92.0
    down_last["low"] = 91.5
    visible_down = up[:219] + [down_last]
    obs_down = {**obs, "visible": visible_down,
                "features": ra.compute_features(visible_down)}
    assert obs_down["features"]["trend"] > 0
    act_trend = ra.build_policy(_breakout_policy(trend_filter="with")).act(obs_down)
    assert act_trend["action"] == "skip" and act_trend["reason"] == "trend"
    # лимит сделок за сессию
    lim_pol = ra.build_policy(_breakout_policy(max_trades_per_session=1))
    first = lim_pol.act(obs)
    assert first["action"] == "enter"
    second = lim_pol.act(obs)
    assert second["action"] == "pass" and second["reason"] == "max_trades"


def test_rule_d1_policy_places_order_with_rationale():
    bars = _daily_bars()
    start_utc = iso_utc(int(bars[59]["time"]))
    pol = ra.make_policy("d1_test", "D1 тест", "rule", "1d",
                         rule_id="d1_breakout", window_bars=20)
    journal = []
    res = ra.run_session(pol, "BTCUSD", "1d", start_at_utc=start_utc,
                         warmup_bars=50, max_bars=5, seed=3, bars=bars,
                         journal=journal)
    orders = [d for d in res["decisions"] if d["action"] == "enter"]
    assert len(orders) == 1
    assert orders[0]["rule_id"] == "d1_breakout"
    assert "d1_breakout" in orders[0]["rationale"]
    assert res["trades"], "сделка должна закрыться до конца сессии"
    trade = res["trades"][0]
    assert trade["side"] == "long"
    assert trade["entry"] == pytest.approx(130.0)
    assert trade["r_net"] is not None and math.isfinite(trade["r_net"])
    assert any(r.get("action") == "session_end" for r in journal)


def test_random_policy_deterministic_and_pass_zero():
    bars = _bars(400, drift=0.2)
    start_utc = iso_utc(int(bars[200]["time"]))
    res1 = ra.run_session(ra.RANDOM_POLICY, "AAA", "15m", start_at_utc=start_utc,
                          warmup_bars=60, max_bars=40, seed=21, bars=bars)
    res2 = ra.run_session(ra.RANDOM_POLICY, "AAA", "15m", start_at_utc=start_utc,
                          warmup_bars=60, max_bars=40, seed=21, bars=bars)
    assert res1["decisions"] == res2["decisions"]
    assert res1["trades"] == res2["trades"]
    res_other = ra.run_session(ra.RANDOM_POLICY, "AAA", "15m", start_at_utc=start_utc,
                               warmup_bars=60, max_bars=40, seed=22, bars=bars)
    assert res_other["decisions"] != res1["decisions"] or res1["summary"]["orders"] == 0
    res_pass = ra.run_session(ra.PASS_POLICY, "AAA", "15m", start_at_utc=start_utc,
                              warmup_bars=60, max_bars=40, seed=21, bars=bars)
    assert res_pass["trades"] == []
    assert res_pass["decisions"] == []
    assert res_pass["summary"]["orders"] == 0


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


def test_metrics_and_error_analysis():
    trades = [_trade(r_net=r, cost=c, reason=rs, hour=hr)
              for r, c, rs, hr in ((1.8, 0.1, "tp", 10), (-1.1, 0.2, "sl", 12),
                                   (0.0, 0.3, "be", 10), (-0.8, 0.4, "timeout", 23))]
    m = ra.compute_policy_metrics(trades, resamples=200, seed=1, sessions_count=2)
    assert m["n"] == 4 and m["n_sessions"] == 2
    assert m["avg_r_net"] == pytest.approx(-0.025, abs=1e-6)
    assert m["avg_r_gross"] == pytest.approx(0.225, abs=1e-6)
    assert m["cost_r_avg"] == pytest.approx(0.25, abs=1e-6)
    assert m["hit_rate"] == pytest.approx(0.25)
    assert m["ci_low"] <= m["avg_r_net"] <= m["ci_high"]
    assert m["exit_reasons"]["tp"]["n"] == 1
    assert m["per_symbol"]["EURUSD"]["n"] == 4
    assert m["preliminary"] is True
    empty = ra.compute_policy_metrics([], sessions_count=3)
    assert empty["n"] == 0 and empty["avg_r_net"] is None
    err = ra.analyze_errors(trades)
    assert err["n"] == 4
    assert err["by_cost"]["cost>0.3"]["n"] == 1
    assert err["by_trend"]["aligned"]["n"] == 4
    assert err["findings"]
    assert ra.analyze_errors([])["n"] == 0


def test_multiple_testing_bh_dsr_pbo():
    trades_by_id = {}
    for i, pid in enumerate(("p1", "p2", "p3")):
        rows = []
        for k in range(12):
            sid = f"s{k}"
            r = 0.4 - 0.05 * i + (0.2 if k % 2 else -0.1) + 0.01 * i
            rows.append(_trade(policy_id=pid, session_id=sid, r_net=r,
                               exit_ts=1_750_000_000 + k * 900))
        trades_by_id[pid] = rows
    metrics = {pid: ra.compute_policy_metrics(rows, resamples=200, seed=1)
               for pid, rows in trades_by_id.items()}
    session_ids = [f"s{k}" for k in range(12)]
    mat, cols = ra.build_session_matrix(trades_by_id, session_ids)
    assert mat.shape == (12, 3) and cols == ["p1", "p2", "p3"]
    mt = ra.multiple_testing(metrics, trades_by_id, mat, n_trials=3, blocks=8)
    assert mt["n_trials"] == 3
    assert set(mt["fdr_q"]) == {"p1", "p2", "p3"}
    assert all(0.0 <= q <= 1.0 for q in mt["fdr_q"].values())
    assert set(mt["dsr"]) == {"p1", "p2", "p3"}
    assert mt["pbo"]["pbo"] is not None and 0.0 <= mt["pbo"]["pbo"] <= 1.0
    dsr = ra.deflated_sharpe_for(trades_by_id["p1"], n_trials=3,
                                 sr_var=mt["sr_var"])
    assert dsr is not None and 0.0 <= dsr <= 1.0


def test_gates_and_verdict():
    strong = {
        "n": 60, "avg_r_net": 0.3, "ci_low": 0.1, "ci_high": 0.5,
        "per_symbol": {s: {"n": 6, "avg_r_net": 0.2} for s in
                       ("EURUSD", "GBPUSD", "AUDUSD", "USDJPY", "DAX", "BTCUSD")},
    }
    halves = {"first_half": {"avg_r_net": 0.2}, "second_half": {"avg_r_net": 0.4}}
    weak_oos = {"n": 40, "avg_r_net": -0.05, "ci_low": -0.2, "ci_high": 0.1,
                "per_symbol": {"EURUSD": {"n": 10, "avg_r_net": -0.05}}}
    gates = ra.evaluate_gates(
        strong, strong, q_value=0.01, dsr_value=0.97, pbo_value=0.3,
        baselines_oos={"random": {"n": 30, "avg_r_net": -0.1},
                       "orb_m15": {"n": 30, "avg_r_net": 0.02}},
        baseline_ids=["random", "orb_m15"], oos_sessions=40, halves=halves)
    assert all(g["ok"] for g in gates.values())
    verdict = ra.decide_verdict("p1", gates, strong, strong)
    assert verdict["edge_found"] is True and verdict["status"] == "candidate"
    gates_fail = ra.evaluate_gates(
        strong, weak_oos, q_value=0.4, dsr_value=0.5, pbo_value=0.6,
        baselines_oos={"random": {"n": 30, "avg_r_net": -0.1}},
        baseline_ids=["random"], oos_sessions=40,
        halves={"first_half": {"avg_r_net": -0.1}, "second_half": {"avg_r_net": 0.05}})
    verdict2 = ra.decide_verdict("p1", gates_fail, strong, weak_oos)
    assert verdict2["edge_found"] is False and verdict2["status"] == "no_edge"
    assert "oos_avg_r_net" in verdict2["failed_gates"]
    assert "oos_halves_positive" in verdict2["failed_gates"]
    small = {"n": 5, "avg_r_net": 0.1, "ci_low": -0.1, "ci_high": 0.3,
             "per_symbol": {}}
    gates_small = ra.evaluate_gates(
        small, small, q_value=0.5, dsr_value=0.5, pbo_value=0.5,
        baselines_oos={}, baseline_ids=[], oos_sessions=5)
    verdict3 = ra.decide_verdict("p1", gates_small, small, small)
    assert verdict3["status"] == "insufficient_data"
    verdict4 = ra.decide_verdict(None, {}, {}, {})
    assert verdict4["status"] == "insufficient_data"


# ── расписание, фазы, CLI ────────────────────────────────────────────────────

def test_build_sessions_chronological_split():
    bars_by_key = {}
    start_ts = 1_750_000_000
    for sym in ("AAA", "BBB"):
        bars_by_key[(sym, "15m")] = _bars(1600, step=900, start_ts=start_ts, drift=0.0)
        bars_by_key[(sym, "1h")] = _bars(400, step=3600, start_ts=start_ts, drift=0.0)
    plan = ra.build_sessions(bars_by_key, ["AAA", "BBB"], ["15m", "1h"],
                             train_per_tf=4, oos_per_tf=4,
                             horizon_by_tf={"15m": 40, "1h": 30},
                             warmup_by_tf={"15m": 60, "1h": 60}, seed=1)
    train, oos = plan["train"], plan["oos"]
    assert len(train) == 8 and len(oos) == 8
    assert plan["cutoff_ts"] is not None
    # единая дата-граница: все train раньше всех OOS по всем ТФ
    assert max(d["start_ts"] for d in train) <= plan["cutoff_ts"] < min(
        d["start_ts"] for d in oos)
    for tf in ("15m", "1h"):
        tr = [d for d in train if d["tf"] == tf]
        oo = [d for d in oos if d["tf"] == tf]
        assert len(tr) == 4 and len(oo) == 4
        assert max(d["start_ts"] for d in tr) < min(d["start_ts"] for d in oo)
        for sym in ("AAA", "BBB"):
            trs = sorted([d for d in tr if d["symbol"] == sym], key=lambda d: d["start_idx"])
            oos_s = sorted([d for d in oo if d["symbol"] == sym], key=lambda d: d["start_idx"])
            for d in trs + oos_s:
                assert d["start_idx"] >= 60
                assert d["start_idx"] + d["horizon"] < len(bars_by_key[(sym, tf)])
            if trs and oos_s:
                assert max(d["start_idx"] + d["horizon"] for d in trs) <= min(
                    d["start_idx"] for d in oos_s)
    plan2 = ra.build_sessions(bars_by_key, ["AAA", "BBB"], ["15m", "1h"],
                              train_per_tf=4, oos_per_tf=4,
                              horizon_by_tf={"15m": 40, "1h": 30},
                              warmup_by_tf={"15m": 60, "1h": 60}, seed=1)
    assert plan == plan2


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


def test_cli_train_validate_play_smoke(tmp_path, monkeypatch):
    loader = _synthetic_loader()
    monkeypatch.setattr(ra, "_default_bars_loader", loader)
    out = str(tmp_path / "cli")
    rc = ra.main(["--train", "--symbols", "AAA,BBB", "--tfs", "15m",
                  "--train-per-tf", "2", "--oos-per-tf", "2", "--seed", "3",
                  "--resamples", "100", "--out-dir", out])
    assert rc == 0
    assert (tmp_path / "cli" / "state.json").is_file()
    rc = ra.main(["--validate", "--out-dir", out, "--resamples", "100"])
    assert rc == 0
    assert (tmp_path / "cli" / "report.json").is_file()
    rc = ra.main(["--validate", "--out-dir", out])
    assert rc == 1  # повторная валидация без --force запрещена
    rc = ra.main(["--play", "AAA", "15m", "--policy", "pass", "--bars", "12",
                  "--seed", "3", "--out-dir", out])
    assert rc == 0
    rc = ra.main(["show", "--out-dir", out])
    assert rc == 0
    rc = ra.main(["show", "--out-dir", out, "--json"])
    assert rc == 0


def test_render_diary_train_only_and_full():
    train_report = {
        "meta": {"generated_at_utc": "2027-01-01T00:00:00Z", "symbols": ["EURUSD"],
                 "tfs": ["15m"], "train_sessions": 2, "oos_sessions": 2,
                 "train_window": "a..b", "oos_window": "c..d", "horizon": {"15m": 40},
                 "warmup": {"15m": 200}, "seed": 1, "elapsed_sec": 1.0,
                 "load_sec": 0.1, "train_sec": 0.5, "oos_sec": 0.0},
        "train": {
            "baselines": {"pass": {"n": 0}},
            "error_analysis": {"findings": ["Издержки: тест"]},
            "hypotheses": {"h1": {"n": 10, "avg_r_net": 0.1}},
            "refinements": ["h1_r1"],
            "candidate_id": "h1",
            "multiple_testing": {"n_trials": 2, "fdr_q": {"h1": 0.2},
                                 "dsr": {"h1": 0.4},
                                 "pbo": {"pbo": 0.5, "blocks": 16, "n_splits": 100,
                                         "T": 20, "N": 2},
                                 "dsr_note": "trade-level", "sr_var_source": "x"},
        },
        "caveats": ["оговорка"],
    }
    text = ra.render_diary(train_report)
    assert "| h1 |" in text and "Ещё не проводился" in text
    full = json.loads(json.dumps(train_report))
    full["validation"] = {
        "candidate_id": "h1", "sessions": 2, "n_trials": 2, "dsr": 0.4,
        "candidate_metrics": {"n": 10, "avg_r_net": 0.05,
                              "per_symbol": {"EURUSD": {"n": 10, "avg_r_net": 0.05}}},
        "baselines": {"random": {"n": 5, "avg_r_net": -0.1}},
        "halves": {"first_half": {"n": 5, "avg_r_net": 0.1},
                   "second_half": {"n": 5, "avg_r_net": 0.0}},
    }
    full["verdict"] = {"status": "no_edge", "edge_found": False,
                       "text": "Край не подтверждён."}
    full["gates"] = {"oos_n": {"value": 10, "threshold": 20, "ok": False}}
    text2 = ra.render_diary(full)
    assert "Held-out OOS" in text2 and "Вердикт" in text2 and "| random |" in text2
