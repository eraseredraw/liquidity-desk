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


def test_limit_and_stop_fills_and_expire():
    bars = make_bars(100)
    sess = new_session(bars)
    replay.place_order(sess, {"side": "long", "type": "limit", "entry": 99,
                              "stop": 90, "target": 110, "expires_bars": 3},
                       bars[:51])
    set_bar(bars, 51, o=100, h=101, l=99.5, c=100)
    step = replay.step_session(sess, bars, 1)
    assert step["fills"] == []
    t = sess["trades"][0]
    assert t["status"] == "pending"
    set_bar(bars, 52, o=100, h=101, l=98, c=100)
    step = replay.step_session(sess, bars, 1)
    assert step["fills"][0]["price"] == 99.0
    assert t["status"] == "open"

    bars2 = make_bars(100)
    s2 = new_session(bars2)
    replay.place_order(s2, {"side": "long", "type": "limit", "entry": 99,
                            "stop": 90, "target": 110}, bars2[:51])
    set_bar(bars2, 51, o=97, h=98, l=96, c=97)
    replay.step_session(s2, bars2, 1)
    assert s2["trades"][0]["entry_fill"] == 97.0

    bars3 = make_bars(100)
    s3 = new_session(bars3)
    replay.place_order(s3, {"side": "long", "type": "stop", "entry": 105,
                            "stop": 100, "target": 115}, bars3[:51])
    set_bar(bars3, 51, o=103, h=106, l=102, c=105)
    replay.step_session(s3, bars3, 1)
    assert s3["trades"][0]["entry_fill"] == 105.0

    bars4 = make_bars(100)
    s4 = new_session(bars4)
    replay.place_order(s4, {"side": "long", "type": "stop", "entry": 105,
                            "stop": 100, "target": 115}, bars4[:51])
    set_bar(bars4, 51, o=108, h=109, l=107, c=108)
    replay.step_session(s4, bars4, 1)
    assert s4["trades"][0]["entry_fill"] == 108.0

    bars5 = make_bars(100)
    s5 = new_session(bars5)
    replay.place_order(s5, {"side": "long", "type": "limit", "entry": 90,
                            "stop": 80, "target": 110, "expires_bars": 2},
                       bars5[:51])
    for _ in range(3):
        step = replay.step_session(s5, bars5, 1)
    tr = s5["trades"][0]
    assert tr["status"] == "expired"
    assert step["cancelled"] and step["cancelled"][0]["close_reason"] == "expired"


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


def test_be_requires_plus_1r_and_stop_in_be_is_minus_cost():
    bars = make_bars(100)
    sess = new_session(bars)
    replay.place_order(sess, {"side": "long", "type": "market",
                              "stop": 90, "target": 120}, bars[:51])
    replay.step_session(sess, bars, 1)
    trade = sess["trades"][0]
    set_bar(bars, 52, o=100, h=106, l=99, c=100)
    replay.step_session(sess, bars, 1)
    assert trade["mfe_r"] == pytest.approx(0.6)
    assert trade["mae_r"] == pytest.approx(-0.1)
    with pytest.raises(ReplayError) as e:
        replay.modify_trade(sess, trade["id"], "be", bars[:53])
    assert e.value.status_code == 409
    assert e.value.code == "be_not_available"
    assert str(e.value) == "БУ доступен после +1R"

    set_bar(bars, 53, o=100, h=111, l=99, c=105)
    replay.step_session(sess, bars, 1)
    assert trade["mfe_r"] >= 1.0
    res = replay.modify_trade(sess, trade["id"], "be", bars[:54])
    assert trade["be_moved"] is True
    assert trade["stop"] == trade["entry_fill"] == 100.0
    assert res["positions"]

    set_bar(bars, 54, o=100, h=121, l=100, c=110)
    step = replay.step_session(sess, bars, 1)
    tr = step["closed"][0]
    assert tr["close_reason"] == "be"
    assert tr["r_gross"] == 0.0
    assert tr["r"] == round(-tr["cost_r"], 4)
    assert tr["r"] < 0

    bars2 = make_bars(100)
    s2 = new_session(bars2)
    replay.place_order(s2, {"side": "long", "type": "market",
                            "stop": 90, "target": 120}, bars2[:51])
    replay.step_session(s2, bars2, 1)
    t2 = s2["trades"][0]
    set_bar(bars2, 52, o=100, h=111, l=99, c=105)
    replay.step_session(s2, bars2, 1)
    replay.modify_trade(s2, t2["id"], "be", bars2[:53])
    set_bar(bars2, 53, o=105, h=121, l=101, c=110)
    step2 = replay.step_session(s2, bars2, 1)
    tr2 = step2["closed"][0]
    assert tr2["close_reason"] == "tp"
    assert tr2["r_gross"] == pytest.approx(2.0)
    assert tr2["r"] == round(2.0 - tr2["cost_r"], 4)


def test_mfe_mae_only_from_visible_bars():
    bars = make_bars(100)
    sess = new_session(bars)
    replay.place_order(sess, {"side": "long", "type": "market",
                              "stop": 90, "target": 120}, bars[:51])
    replay.step_session(sess, bars, 1)
    trade = sess["trades"][0]
    set_bar(bars, 52, o=100, h=106, l=98, c=100)
    set_bar(bars, 53, o=100, h=200, l=1, c=100)
    replay.step_session(sess, bars, 1)
    assert trade["mfe_r"] == pytest.approx(0.6)
    assert trade["mae_r"] == pytest.approx(-0.2)
    assert trade["status"] == "open"


def test_data_end_closes_open_and_cancels_pending():
    bars = make_bars(71)
    sess = new_session(bars)
    replay.place_order(sess, {"side": "long", "type": "market",
                              "stop": 90, "target": 120}, bars[:51])
    replay.place_order(sess, {"side": "long", "type": "limit", "entry": 50,
                              "stop": 40, "target": 80, "expires_bars": 100},
                       bars[:51])
    replay.step_session(sess, bars, 10)
    step = replay.step_session(sess, bars, 10)
    assert step["cursor"] == 70
    assert step["finished"] is True
    assert step["can_step"] is False
    assert sess["status"] == "finished"
    open_tr = sess["trades"][0]
    pend = sess["trades"][1]
    assert open_tr["status"] == "closed"
    assert open_tr["close_reason"] == "data_end"
    assert open_tr["exit"]["price"] == bars[70]["close"]
    assert pend["status"] == "cancelled"
    with pytest.raises(ReplayError) as e:
        replay.step_session(sess, bars, 1)
    assert e.value.status_code == 409


def test_modify_close_cancel_move_stop_and_target():
    bars = make_bars(100)
    sess = new_session(bars)
    replay.place_order(sess, {"side": "long", "type": "market",
                              "stop": 90, "target": 110}, bars[:51])
    replay.step_session(sess, bars, 1)
    tr = sess["trades"][0]
    with pytest.raises(ReplayError) as e:
        replay.modify_trade(sess, tr["id"], "move_stop", bars[:52], stop=95)
    assert e.value.status_code == 400
    set_bar(bars, 51, o=100, h=105, l=99, c=104)
    replay.modify_trade(sess, tr["id"], "move_stop", bars[:52], stop=101)
    assert tr["stop"] == 101.0
    with pytest.raises(ReplayError) as e:
        replay.modify_trade(sess, tr["id"], "move_target", bars[:52], target=103)
    assert e.value.status_code == 400
    replay.modify_trade(sess, tr["id"], "move_target", bars[:52], target=112)
    assert tr["target"] == 112.0
    assert tr["rr"] == pytest.approx(1.2)
    res = replay.modify_trade(sess, tr["id"], "close", bars[:52])
    assert res["trade"]["status"] == "closed"
    assert res["trade"]["close_reason"] == "manual"
    assert res["trade"]["exit"]["price"] == 104.0

    bars2 = make_bars(100)
    s2 = new_session(bars2)
    replay.place_order(s2, {"side": "long", "type": "limit", "entry": 95,
                            "stop": 90, "target": 110}, bars2[:51])
    pend = s2["trades"][0]
    replay.modify_trade(s2, pend["id"], "cancel", bars2[:51])
    assert pend["status"] == "cancelled"
    assert pend["close_reason"] == "cancelled"


def test_reveal_requires_flat_and_marks_peeked():
    bars = make_bars(100)
    sess = new_session(bars)
    replay.place_order(sess, {"side": "long", "type": "market",
                              "stop": 90, "target": 110}, bars[:51])
    with pytest.raises(ReplayError) as e:
        replay.reveal_session(sess, bars, confirm=True)
    assert e.value.status_code == 409 and e.value.code == "position_open"
    assert "Закройте позицию" in str(e.value)

    replay.modify_trade(sess, sess["trades"][0]["id"], "cancel", bars[:51])
    with pytest.raises(ReplayError) as e:
        replay.reveal_session(sess, bars, confirm=False)
    assert e.value.status_code == 400
    res = replay.reveal_session(sess, bars, count=5, confirm=True)
    assert len(res["future_bars"]) == 5
    assert res["future_bars"][0]["time"] == replay.iso_utc(bars[51]["time"])
    assert res["banner"].startswith("Будущее раскрыто")
    assert sess["revealed"] is True and sess["peeked"] is True
    assert sess["status"] == "finished"
    with pytest.raises(ReplayError) as e:
        replay.place_order(sess, {"side": "long", "type": "market",
                                  "stop": 90, "target": 110}, bars[:51])
    assert e.value.status_code == 409 and e.value.code == "session_revealed"
    with pytest.raises(ReplayError) as e:
        replay.step_session(sess, bars, 1)
    assert e.value.status_code == 409


def test_finish_session_summary_and_peeked_note():
    bars = make_bars(100)
    sess = new_session(bars)
    replay.place_order(sess, {"side": "long", "type": "market",
                              "stop": 90, "target": 110}, bars[:51])
    replay.step_session(sess, bars, 1)
    res = replay.finish_session(sess, bars)
    assert sess["status"] == "finished"
    assert sess["trades"][0]["status"] == "closed"
    assert sess["trades"][0]["close_reason"] == "manual"
    assert "Сессия завершена" in res["summary_text"]
    assert "сделок нет" not in res["summary_text"]

    bars2 = make_bars(100)
    s2 = new_session(bars2)
    s2["peeked"] = True
    res2 = replay.finish_session(s2, bars2)
    assert "с подсмотром" in res2["summary_text"]


def test_compute_stats_and_aggregate_journal():
    def tr(r, mfe=1.0, mae=-0.5, source="user", rule_id=None):
        return {"status": "closed", "r": r, "size_r": 1.0, "mfe_r": mfe,
                "mae_r": mae, "source": source, "rule_id": rule_id,
                "closed_at_utc": "2027-01-01T00:00:00Z",
                "symbol": "BTCUSD", "tf": "15m"}

    trades = [tr(1.0), tr(-1.0), tr(-1.0), tr(2.0),
              tr(0.5, source="bot", rule_id="orb_m15")]
    st = replay.compute_stats(trades, {"risk_pct": 0.5})
    assert st["user"]["closed"] == 4
    assert st["user"]["win_rate"] == 0.5
    assert st["user"]["avg_r"] == 0.25
    assert st["user"]["sum_r"] == 1.0
    assert st["user"]["max_dd_r"] == -2.0
    assert st["user"]["max_losing_streak"] == 2
    assert st["user"]["preliminary"] is True
    assert st["bot"]["closed"] == 1
    assert st["preliminary"] is True

    entries = [
        {"source": "user", "r": 1.0, "mfe_r": 1.2, "mae_r": -0.2,
         "closed_at_utc": "2027-01-01T00:00:00Z", "symbol": "BTCUSD",
         "tf": "15m", "peeked": False},
        {"source": "bot", "rule_id": "orb_m15", "r": -0.5, "mfe_r": 0.3,
         "mae_r": -0.8, "closed_at_utc": "2027-01-01T01:00:00Z",
         "symbol": "BTCUSD", "tf": "15m", "peeked": False},
        {"source": "user", "r": 5.0, "mfe_r": 5.0, "mae_r": 0.0,
         "closed_at_utc": "2027-01-01T02:00:00Z", "symbol": "BTCUSD",
         "tf": "15m", "peeked": True},
    ]
    agg = replay.aggregate_journal(entries, now=START + 3600)
    assert agg["user"]["trades"] == 1
    assert agg["bot"]["trades"] == 1
    assert agg["by_rule"][0]["rule_id"] == "orb_m15"
    assert any("Тренировка" in c for c in agg["caveats"])
    agg2 = replay.aggregate_journal(entries, include_peeked=True,
                                    now=START + 3600)
    assert agg2["user"]["trades"] == 2
    assert agg2["user"]["sum_r"] == 6.0
