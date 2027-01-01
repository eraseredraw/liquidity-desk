"""Тренажёр: бот-правила, исполнение на open следующего бара, «я vs система»."""
from __future__ import annotations

import pytest

from liquidity_desk.desk import replay_engine as replay
from liquidity_desk.desk.replay_engine import ReplayError


def daily_bars(n=90, start_ts=1_700_000_000, breakout_close=130.0):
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


def test_d1_breakout_bot_signal_only_on_breakout_bar():
    bars = daily_bars()
    assert replay.bot_signal("d1_breakout", bars[:59], "BTCUSD", "1d") is None
    sig = replay.bot_signal("d1_breakout", bars[:60], "BTCUSD", "1d")
    assert sig is not None
    assert sig["rule_id"] == "d1_breakout"
    assert sig["side"] == "long"
    assert sig["entry"] == pytest.approx(130.0)
    assert sig["stop"] < sig["entry"] < sig["target"]
    assert sig["window_bars"] == 20
    assert sig["rule_version"] == "1"
    assert replay.bot_signal("d1_breakout", bars[:60], "BTCUSD", "1d") == sig
    assert replay.bot_signal("d1_breakout", bars[:60], "BTCUSD", "15m") is None
    assert replay.bot_signal("orb_m15", bars[:60], "BTCUSD", "1d") is None
    assert replay.bot_signal("unknown_rule", bars[:60], "BTCUSD", "1d") is None
    # добавление будущих баров не влияет на уже видимый сигнал
    assert replay.bot_signal("d1_breakout", bars[:60], "BTCUSD", "1d") == sig


def test_bot_market_order_fills_next_open_and_separate_stats():
    bars = daily_bars()
    sess = replay.create_session("BTCUSD", "1d", bars, warmup_bars=50,
                                 bot_rule_id="d1_breakout", seed=1)
    assert sess["bot"]["rule_id"] == "d1_breakout"
    assert sess["bot"]["status"] == "probation"
    # пользовательская сделка на том же баре
    replay.place_order(sess, {"side": "long", "type": "market",
                              "stop": 90, "target": 200}, bars[:51])

    step = replay.step_session(sess, bars, 9)
    assert step["cursor"] == 59
    bot_trades = [t for t in sess["trades"] if t["source"] == "bot"]
    assert len(bot_trades) == 1
    bt = bot_trades[0]
    assert bt["status"] == "pending"
    assert bt["rule_id"] == "d1_breakout"
    assert bt["created_bar_utc"] == replay.iso_utc(bars[59]["time"])
    assert step["bot"]["new_action"] is not None
    assert step["bot"]["new_action"]["rule_id"] == "d1_breakout"
    assert step["bot"]["new_action"]["side"] == "long"

    step2 = replay.step_session(sess, bars, 1)
    assert step2["cursor"] == 60
    assert bt["status"] == "open"
    assert bt["entry_fill"] == bars[60]["open"]
    assert bt["fill_bar_utc"] == replay.iso_utc(bars[60]["time"])
    assert any(f["source"] == "bot" for f in step2["fills"])
    assert [t["id"] for t in step2["bot"]["trades"]] == [bt["id"]]

    # пока бот в позиции, новых сигналов он не открывает
    for _ in range(3):
        replay.step_session(sess, bars, 1)
    assert len([t for t in sess["trades"] if t["source"] == "bot"]) == 1

    stats = sess["stats"]
    assert stats["user"]["trades"] == 1
    assert stats["bot"]["trades"] == 1
    assert stats["bot"]["closed"] == 0
    assert stats["user"]["closed"] == 0


def test_bot_timeout_closes_by_window_and_stats_separate():
    bars = daily_bars()
    sess = replay.create_session("BTCUSD", "1d", bars, warmup_bars=50,
                                 bot_rule_id="d1_breakout")
    replay.step_session(sess, bars, 9)
    replay.step_session(sess, bars, 1)
    bt = [t for t in sess["trades"] if t["source"] == "bot"][0]
    assert bt["status"] == "open"
    for _ in range(20):
        step = replay.step_session(sess, bars, 1)
        if bt["status"] == "closed":
            break
    assert bt["status"] == "closed"
    assert bt["close_reason"] in ("timeout", "sl", "tp")
    assert bt["r"] is not None
    stats = sess["stats"]
    assert stats["bot"]["closed"] == 1
    assert stats["user"]["closed"] == 0
    assert stats["user"]["sum_r"] == 0.0


def test_bot_wrong_timeframe_rejected():
    bars = daily_bars()
    with pytest.raises(ReplayError) as e:
        replay.create_session("BTCUSD", "1h", bars, warmup_bars=50,
                              bot_rule_id="d1_breakout")
    assert e.value.status_code == 400
    with pytest.raises(ReplayError) as e:
        replay.create_session("BTCUSD", "15m", bars, warmup_bars=50,
                              bot_rule_id="d1_breakout")
    assert e.value.status_code == 400
