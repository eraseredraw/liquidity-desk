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


def test_combined_be_weighted_average():
    legs = [
        {"entry": 100.0, "stop": 90.0, "size": 1.0, "status": "open"},
        {"entry": 110.0, "stop": 100.0, "size": 0.5, "status": "open"},
    ]
    assert ramp.combined_be(legs) == pytest.approx((100 + 55) / 1.5)
    assert ramp.combined_be([]) is None


def test_be_stop_price_and_cost_buffer():
    be = ramp.be_stop_price(100.0, 10.0, "long", 0.05)
    assert be == 100.5
    be_short = ramp.be_stop_price(100.0, 10.0, "short", 0.05)
    assert be_short == 99.5
    buf = ramp.cost_buffer_r("EURUSD", 100.0, 90.0)
    assert buf["cost_r"] > 0 and buf["measured"] is False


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


def test_ratchet_stop_only_toward_profit_and_never_beyond_price():
    assert ramp.ratchet_stop(90.0, 95.0, "long", 110.0) == 95.0
    assert ramp.ratchet_stop(95.0, 92.0, "long", 110.0) == 95.0
    assert ramp.ratchet_stop(90.0, 115.0, "long", 110.0) == 90.0
    assert ramp.ratchet_stop(110.0, 105.0, "short", 90.0) == 105.0
    assert ramp.ratchet_stop(105.0, 108.0, "short", 90.0) == 105.0
    assert ramp.ratchet_stop(110.0, 85.0, "short", 90.0) == 110.0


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


def test_replay_fail_closed_when_measured_false():
    bars = _bars((100, 112, 99, 111), (112, 113, 108, 109), (109, 121, 108, 120))
    res = ramp.replay_signal(_signal(), bars, measured=False)
    assert res["managed_executed"] is False
    assert len(res["legs"]) == 1  # аддон не исполнен
    assert res["closed"] is True and res["exit_reason"] == "tp"
    assert any(e["kind"] == "closed" for e in res["events"])


def test_replay_with_measured_executes_be_and_addon():
    bars = _bars(
        (100, 112, 99, 111),   # +1R -> BE + триггер аддона на следующем открытии
        (112, 116, 110, 115),  # аддон fill 112, стоп 101 -> locked > 0
        (115, 121, 114, 120),  # цель 120 -> closed_tp
    )
    res = ramp.replay_signal(_signal(), bars, measured=True)
    assert res["managed_executed"] is True
    assert len(res["legs"]) == 2
    kinds = [e["kind"] for e in res["events"]]
    assert "be_reached" in kinds and "addon_filled" in kinds
    assert res["closed"] is True and res["exit_reason"] == "tp"
    assert res["basket_r"] > 0
    assert res["positive_risk"] is True
    assert res["legs"][1]["entry"] == 112.0  # next-open fill


def test_replay_stop_first_and_gap():
    bars = _bars((100, 130, 80, 125))  # касается и цели, и стопа в одном баре
    res = ramp.replay_signal(_signal(), bars, measured=True)
    assert res["closed"] is True and res["exit_reason"] == "sl"
    assert res["basket_r"] < 0


def test_replay_timeout():
    bars = _bars(
        (100, 102, 99, 101), (101, 103, 100, 102), (102, 104, 101, 103),
        (103, 105, 102, 104), (104, 106, 103, 105),
    )
    res = ramp.replay_signal(_signal(), bars, measured=True)
    assert res["closed"] is True and res["exit_reason"] == "timeout"
    assert res["state"] == "closed_timeout"


def test_replay_signals_aggregate_metrics():
    bars = _bars((100, 112, 99, 111), (112, 116, 110, 115), (115, 121, 114, 120))
    out = ramp.replay_signals([_signal()], {("EURUSD", "15m"): bars}, measured=True)
    m = out["metrics"]
    assert m["n"] == 1 and m["closed"] == 1
    assert m["hit_rate"] == 1.0 and m["avg_r"] > 0
    assert m["ramp_rate"] == 1.0
    assert out["results"][0]["signal_id"] == "sig_replay"


def test_build_ramp_payload_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("LD_AGENT_EVENTS", str(tmp_path / "none.jsonl"))
    monkeypatch.setenv("LD_PAPER_STATE", str(tmp_path / "none.json"))
    payload = ramp.build_ramp_payload()
    assert payload["chains"] == []
    assert payload["summary"]["chains_active"] == 0
    assert payload["summary"]["locked_r_total"] == 0
    assert payload["note"]
    assert "mechanism" in payload["rules"] and "be_rules" in payload["rules"]


def test_build_ramp_payload_reads_events_and_paper(tmp_path):
    events = tmp_path / "agent_events.jsonl"
    events.write_text(json.dumps({
        "ts": "2027-01-01T00:00:00+00:00", "kind": "chain_candidate",
        "chain_id": "chain_1", "leg": 1, "side": "buy", "entry_ref": 100.0,
        "lot": 0.1, "sl": 90.0, "be_stop_on_leg_k": 100.0, "p_a": 0.0,
        "expires_ts": "2027-01-01T01:00:00+00:00", "costs_source": "assumption",
        "costs_measured": False, "brier_at_emit": 0.2,
    }) + "\n", encoding="utf-8")
    paper = tmp_path / "paper_state.json"
    paper.write_text(json.dumps({"accounts": {"lot_acceleration": {"orders": [{
        "id": "ord_1", "symbol": "BTCUSD", "side": "buy", "entry": 100.0,
        "stop": 105.0, "lots": 0.01, "status": "open",
        "signal": {"stop": 90.0}, "opened_at": "2027-01-01T00:00:00+00:00",
        "costs_measured": False,
    }]}}}), encoding="utf-8")
    payload = ramp.build_ramp_payload(events_path=events, paper_state_path=paper)
    ids = {c["id"] for c in payload["chains"]}
    assert "chain_1" in ids
    assert "paper_lot_acceleration_ord_1" in ids
    paper_chain = next(c for c in payload["chains"] if c["id"] == "paper_lot_acceleration_ord_1")
    assert paper_chain["positive_risk"] is True
    assert paper_chain["locked_r"] > 0
    assert payload["summary"]["chains_active"] >= 1
    assert payload["summary"]["positive_risk_chains"] >= 1
