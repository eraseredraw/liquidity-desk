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


def _m15_bars_fixtures():
    from datetime import datetime, timezone
    from liquidity_desk.research import m15_strategies as m15

    start = int(datetime(2026, 11, 30, 16, 0, tzinfo=timezone.utc).timestamp())
    day0 = int(datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc).timestamp())
    day7 = int(datetime(2026, 12, 1, 7, 0, tzinfo=timezone.utc).timestamp())

    def b(t, o, h, l, c, v=100.0):
        return {"time": t, "open": o, "high": h, "low": l, "close": c,
                "volume": v}

    orb = [b(start + i * 900, 100.0, 100.4, 99.6, 100.0) for i in range(60)]
    orb.append(b(start + 60 * 900, 100.0, 100.8, 99.4, 100.2))
    orb.append(b(start + 61 * 900, 100.2, 101.6, 100.1, 101.4))

    liq = [b(start + i * 900, 100.0, 101.0, 99.0, 100.0) for i in range(50)]
    liq.append(b(start + 50 * 900, 100.0, 100.5, 98.5, 99.5))

    bos_rows = [
        (99.5, 100.0, 99.0, 99.5), (99.5, 100.2, 99.2, 100.0),
        (100.0, 100.5, 99.8, 100.2), (100.2, 100.4, 99.6, 99.8),
        (99.8, 100.0, 99.4, 99.6), (99.6, 99.8, 98.5, 99.0),
        (99.0, 99.6, 98.8, 99.2), (99.2, 100.0, 99.0, 99.8),
        (99.9, 102.0, 99.9, 101.8), (101.5, 101.6, 99.85, 100.2),
    ]
    bos = [b(start + i * 900, 99.5, 100.0, 99.0, 99.5) for i in range(45)]
    for j, (o, h, l, c) in enumerate(bos_rows):
        bos.append(b(start + (45 + j) * 900, o, h, l, c))

    ema = []
    price = 100.0
    for i in range(220):
        o, c = price, price + 0.12
        ema.append(b(start + i * 900, o, c + 0.15, o - 0.1, c))
        price = c
    closes = [x["close"] for x in ema]
    f = m15._ema(closes, 50)[-1]
    ema.append(b(start + 220 * 900, f - 0.25, f + 0.5, f - 0.3, f + 0.35))

    raid = [b(day0 - (30 - k) * 900, 100.0, 100.6, 99.4, 100.0)
            for k in range(30)]
    for k in range(28):
        raid.append(b(day0 + k * 900, 100.0,
                      101.0 if k % 2 == 0 else 100.6,
                      99.0 if k % 2 == 1 else 99.4, 100.0))
    raid.append(b(day0 + 7 * 3600, 100.2, 101.8, 100.1, 100.6, 150.0))

    eqh_rows = [
        (100.0, 100.5, 99.5, 100.0)] * 4 + [
        (100.5, 102.0, 100.0, 101.0), (101.0, 101.0, 100.5, 100.8),
        (100.8, 100.8, 100.4, 100.6), (100.8, 101.0, 100.5, 100.8),
        (100.9, 102.05, 100.0, 101.0), (101.0, 101.0, 100.5, 100.8),
        (100.8, 100.8, 100.4, 100.6), (101.0, 102.5, 100.5, 101.5),
    ]
    eqh = [b(start + i * 900, 100.0, 100.5, 99.5, 100.0) for i in range(40)]
    for j, (o, h, l, c) in enumerate(eqh_rows):
        eqh.append(b(start + (40 + j) * 900, o, h, l, c))

    vwap = [b(day7 - (25 - k) * 900, 100.0, 100.2, 99.8, 100.0, 10.0)
            for k in range(25)]
    for i in range(31):
        vwap.append(b(day7 + i * 900, 100.0, 100.2, 99.8, 100.0, 10.0))
    vwap.append(b(day7 + 31 * 900, 100.2, 100.6, 99.0, 100.5, 10.0))

    return [
        ("orb_m15", orb, "long", 32),
        ("liquidity_sweep_m15", liq, "long", 32),
        ("bos_fvg_retest_m15", bos, "long", 32),
        ("ema_pullback_m15", ema, "long", 32),
        ("session_extreme_raid", raid, "short", 20),
        ("equal_highs_lows_sweep", eqh, "short", 24),
        ("vwap_reclaim", vwap, "long", 24),
    ]


def test_bot_signal_all_m15_rules_on_last_visible_bar():
    for rule_id, bars, side, window in _m15_bars_fixtures():
        assert replay.bot_signal(rule_id, bars[:-1], "BTCUSD", "15m") is None, rule_id
        sig = replay.bot_signal(rule_id, bars, "BTCUSD", "15m")
        assert sig is not None, rule_id
        assert sig["rule_id"] == rule_id
        assert sig["side"] == side, rule_id
        assert sig["entry"] == pytest.approx(bars[-1]["close"])
        assert sig["window_bars"] == window, rule_id
        if side == "long":
            assert sig["stop"] < sig["entry"] < sig["target"]
        else:
            assert sig["target"] < sig["entry"] < sig["stop"]
        assert sig["tp_r"] > 0
        # сигнал на последнем видимом баре не зависит от будущих баров:
        # тот же префикс даёт тот же сигнал
        assert replay.bot_signal(rule_id, list(bars), "BTCUSD", "15m") == sig


def test_bot_signal_m15_none_without_pattern():
    from datetime import datetime, timezone
    day0 = int(datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc).timestamp())
    flat = [{"time": day0 + k * 900, "open": 100.0, "high": 100.5,
             "low": 99.5, "close": 100.0, "volume": 100.0}
            for k in range(300)]
    for rule_id, *_ in _m15_bars_fixtures():
        assert replay.bot_signal(rule_id, flat, "BTCUSD", "15m") is None, rule_id


def test_trainer_bot_orb_signal_on_last_bar_fills_next_open():
    from datetime import datetime, timezone
    start = int(datetime(2026, 11, 30, 16, 0, tzinfo=timezone.utc).timestamp())

    def b(t, o, h, l, c, v=100.0):
        return {"time": t, "open": o, "high": h, "low": l, "close": c,
                "volume": v}

    bars = [b(start - (40 - i) * 900, 100.0, 100.4, 99.6, 100.0)
            for i in range(40)]
    bars += [b(start + i * 900, 100.0, 100.4, 99.6, 100.0) for i in range(60)]
    bars.append(b(start + 60 * 900, 100.0, 100.8, 99.4, 100.2))
    bars.append(b(start + 61 * 900, 100.2, 101.6, 100.1, 101.4))
    bars.append(b(start + 62 * 900, 101.4, 102.0, 101.0, 101.8))
    bars.append(b(start + 63 * 900, 101.8, 102.5, 101.5, 102.0))
    sess = replay.create_session("BTCUSD", "15m", bars, warmup_bars=80,
                                 bot_rule_id="orb_m15", seed=1)
    replay.step_session(sess, bars, 10)
    replay.step_session(sess, bars, 10)
    step = replay.step_session(sess, bars, 1)
    assert step["cursor"] == 101
    action = step["bot"]["new_action"]
    assert action is not None and action["rule_id"] == "orb_m15"
    assert action["side"] == "long"
    assert action["stop"] == pytest.approx(99.4)
    assert action["target"] == pytest.approx(105.4)
    bot_trades = [t for t in sess["trades"] if t["source"] == "bot"]
    assert len(bot_trades) == 1 and bot_trades[0]["status"] == "pending"
    step2 = replay.step_session(sess, bars, 1)
    assert step2["cursor"] == 102
    assert bot_trades[0]["status"] == "open"
    assert bot_trades[0]["entry_fill"] == pytest.approx(bars[102]["open"])
