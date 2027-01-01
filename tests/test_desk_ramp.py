"""desk ramp: формулы positive risk, BE, gap stress, q_add, ratchet, replay."""
from __future__ import annotations

import json

import pytest

from liquidity_desk.desk import ramp


def _legs():
    return [
        {"leg": 1, "entry": 100.0, "stop": 90.0, "initial_stop": 90.0,
         "size": 1.0, "side": "long", "status": "open"},
    ]


def test_locked_r_negative_at_initial_and_positive_after_be():
    legs = _legs()
    r0, size = 10.0, 1.0
    lr0 = ramp.locked_r(legs, r0, size, "EURUSD", "long")
    assert lr0 < 0 and ramp.open_risk_r(legs, r0, size, "EURUSD", "long") > 0
    legs[0]["stop"] = 101.0
    lr1 = ramp.locked_r(legs, r0, size, "EURUSD", "long")
    assert lr1 > 0
    assert ramp.open_risk_r(legs, r0, size, "EURUSD", "long") == 0.0






def test_gap_stress_r_single_and_two_legs():
    legs = _legs()
    gap = ramp.gap_stress_r(legs, 10.0, 1.0, "EURUSD", "long")
    assert gap == round(-1.0 - ramp.cost_price(100.0, "EURUSD") / 10.0, 4)
    legs.append({"leg": 2, "entry": 110.0, "stop": 101.0, "initial_stop": 101.0,
                 "size": 0.5, "side": "long", "status": "open"})
    gap2 = ramp.gap_stress_r(legs, 10.0, 1.0, "EURUSD", "long", gap_price=90.0)
    assert gap2 < gap


def test_q_add_ladder_and_budget_cap():
    r0_money = 100.0 * 10.0 * 1.0  # contract EURUSD 100000, r0_price 10 -> 1R = 1e6
    r0_money = ramp.r0_money(10.0, 1.0, "EURUSD")
    assert r0_money == 10.0 * 1.0 * 100000
    # без открытого риска: аддон 0.5 от базы
    q1 = ramp.q_add(1.0, 1, r0_money, 0.0, 110.0, 101.0, "EURUSD")
    assert q1 == 0.5
    # остаток бюджета меньше желаемого: 100$ риска / (9 * 100000) = 0.00011 -> < min_lot
    q_cap = ramp.q_add(1.0, 1, r0_money, r0_money - 100.0, 110.0, 101.0, "EURUSD")
    assert q_cap == 0.0
    # остаток 450$ / (9*100000) = 0.0005 -> всё ещё < 0.01
    q_mid = ramp.q_add(1.0, 1, r0_money, r0_money - 450.0, 110.0, 109.0, "EURUSD")
    assert q_mid == 0.0
    # остаток позволяет 0.3 лота, но лестница режет до 0.5/0.25
    q_ladder = ramp.q_add(1.0, 2, r0_money, 0.0, 120.0, 110.0, "EURUSD")
    assert q_ladder == 0.25
    # округление вниз до шага 0.01
    q_step = ramp.q_add(0.15, 1, 10_000_000.0, 0.0, 110.0, 105.0, "EURUSD")
    assert q_step == 0.07  # 0.5*0.15=0.075 -> вниз до 0.07
    # бюджет исчерпан
    assert ramp.q_add(1.0, 1, r0_money, r0_money, 110.0, 105.0, "EURUSD") == 0.0




def _signal():
    return {
        "id": "sig_replay", "symbol": "EURUSD", "tf": "15m", "direction": "long",
        "entry": {"price": 100.0}, "invalidation": {"price": 90.0},
        "targets": [{"price": 120.0, "label": "TP1", "r": 2.0}],
        "window_bars": 5, "bar_time": 1767225600,
    }


def _bars(*rows):
    base = 1767225600
    return [{"time": base + (i + 1) * 900, "open": o, "high": h, "low": l,
             "close": c, "volume": 1.0} for i, (o, h, l, c) in enumerate(rows)]
