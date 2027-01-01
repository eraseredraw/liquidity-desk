"""Тренажёр: чистый движок replay_engine (исполнение, stop-first, БУ, R, stats)."""
from __future__ import annotations

import pytest

from liquidity_desk.desk import replay_engine as replay
from liquidity_desk.desk.replay_engine import ReplayError

START = 1_700_000_000


def make_bars(n=100, step=900, price=100.0, start_ts=START):
    out = []
    for i in range(n):
        out.append({"time": start_ts + i * step, "open": price,
                    "high": price + 1.0, "low": price - 1.0,
                    "close": price, "volume": 100.0 + i})
    return out


def set_bar(bars, i, *, o=None, h=None, l=None, c=None):
    b = bars[i]
    if o is not None:
        b["open"] = o
    if h is not None:
        b["high"] = h
    if l is not None:
        b["low"] = l
    if c is not None:
        b["close"] = c


def new_session(bars, **kw):
    return replay.create_session("BTCUSD", "15m", bars, warmup_bars=50, **kw)


def test_create_session_defaults_and_validation():
    bars = make_bars(100)
    sess = new_session(bars)
    assert sess["data"]["cursor"] == 50
    assert sess["data"]["bars_total"] == 100
    assert sess["data"]["data_hash"].startswith("sha256:")
    assert sess["status"] == "active"
    assert sess["stats"]["preliminary"] is True
    assert "bars" not in sess
    from liquidity_desk.core.costs import symbol_costs
    assert sess["settings"]["costs_measured"] is symbol_costs("BTCUSD")["measured"]

    with pytest.raises(ReplayError) as e:
        replay.create_session("BTCUSD", "5m", bars, warmup_bars=50)
    assert e.value.status_code == 400 and e.value.code == "bad_request"

    with pytest.raises(ReplayError) as e:
        replay.create_session("BTCUSD", "15m", make_bars(60), warmup_bars=50)
    assert e.value.status_code == 422 and e.value.code == "insufficient_history"
    assert "Доступно 60 баров" in str(e.value)

    with pytest.raises(ReplayError) as e:
        replay.create_session("BTCUSD", "15m", bars, warmup_bars=50, risk_pct=0)
    assert e.value.status_code == 400

    with pytest.raises(ReplayError) as e:
        replay.create_session("BTCUSD", "15m", bars, warmup_bars=50,
                              bot_rule_id="nope")
    assert e.value.status_code == 400

    with pytest.raises(ReplayError) as e:
        replay.create_session("BTCUSD", "1h", bars, warmup_bars=50,
                              bot_rule_id="orb_m15")
    assert e.value.status_code == 400
    assert "недоступно" in str(e.value)

    s2 = new_session(bars, random_start=True, seed=7)
    assert s2["settings"]["bot_seed"] == 7
    assert 50 <= s2["data"]["cursor"] <= 79


def test_market_fills_next_open_and_target_hit():
    bars = make_bars(100)
    sess = new_session(bars)
    vis = bars[:51]
    res = replay.place_order(sess, {"side": "long", "type": "market",
                                    "stop": 90, "target": 110}, vis)
    trade = res["trade"]
    assert trade["status"] == "pending"
    assert trade["entry"] == 100.0
    assert trade["risk_money"] == 5.0
    assert trade["lots"] > 0

    step = replay.step_session(sess, bars, 1)
    assert step["fills"][0]["price"] == bars[51]["open"] == 100.0
    assert trade["status"] == "open"
    assert trade["entry_fill"] == 100.0
    assert trade["fill_bar_utc"] == replay.iso_utc(bars[51]["time"])
    assert len(step["bars"]) == 1

    set_bar(bars, 52, o=100, h=111, l=99, c=105)
    step2 = replay.step_session(sess, bars, 1)
    closed = step2["closed"][0]
    assert closed["status"] == "closed"
    assert closed["close_reason"] == "tp"
    assert closed["r_gross"] == 1.0
    cost = closed["cost_r"]
    assert closed["r"] == round(1.0 - cost, 4)
    assert closed["exit"]["price"] == 110.0
    assert closed["exit"]["bars_held"] == 2
    stats = step2["stats"]["user"]
    assert stats["closed"] == 1 and stats["win_rate"] == 1.0
    assert stats["sum_r"] == closed["r"]
    assert stats["preliminary"] is True




def test_stop_first_when_bar_hits_stop_and_target():
    bars = make_bars(100)
    sess = new_session(bars)
    replay.place_order(sess, {"side": "long", "type": "market",
                              "stop": 90, "target": 110}, bars[:51])
    replay.step_session(sess, bars, 1)
    set_bar(bars, 52, o=100, h=111, l=89, c=100)
    step = replay.step_session(sess, bars, 1)
    tr = step["closed"][0]
    assert tr["close_reason"] == "sl"
    assert tr["exit"]["price"] == 90.0
    assert tr["r_gross"] == -1.0
    assert tr["r"] == round(-1.0 - tr["cost_r"], 4)

    bars2 = make_bars(100)
    s2 = new_session(bars2)
    replay.place_order(s2, {"side": "short", "type": "market",
                            "stop": 110, "target": 90}, bars2[:51])
    replay.step_session(s2, bars2, 1)
    set_bar(bars2, 52, o=100, h=111, l=89, c=100)
    step = replay.step_session(s2, bars2, 1)
    assert step["closed"][0]["close_reason"] == "sl"
    assert step["closed"][0]["exit"]["price"] == 110.0
