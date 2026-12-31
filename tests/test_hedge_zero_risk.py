"""E5b/E5c zero-risk hedge chain tests (required matrix + holdout gate)."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.journal as journal  # noqa: E402
import liquidity_desk.core.risk_guard as risk_guard  # noqa: E402
import liquidity_desk.core.trading_gates as trading_gates  # noqa: E402
import liquidity_desk.trading.chain as chain  # noqa: E402

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
TEST_CONFIG = {
    "chain_max_depth": 10,
    "growth_cap": 1.25,
    "chain_margin_reserve": 0.25,
    "chain_brier_gate": False,
}


@pytest.fixture
def events_file(tmp_path, monkeypatch):
    path = tmp_path / "agent_events.jsonl"
    monkeypatch.setattr(chain, "AGENT_EVENTS", path)
    monkeypatch.delenv("LD_AGENT_EVENTS", raising=False)
    return path


def _reads_events(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def _state(pnl: float = 10.0, leg_num: int = 1, entry: float = 100.0,
           lot: float = 1.0, side: str = "buy", symbol: str = "GBPJPY",
           chain_id: str = "chain-test") -> chain.ChainState:
    return chain.ChainState(
        chain_id=chain_id,
        symbol=symbol,
        legs=[chain.ChainLeg(leg=leg_num, side=side, entry=entry, lot=lot, pnl=pnl)],
    )


def _signal(**over) -> dict:
    sig = {
        "side": "sell",
        "entry_ref": 110.0,
        "lot": 1.25,
        "m5_bos": True,
        "available_margin": 1000.0,
        "next_leg_margin": 200.0,
        "expires_in_sec": 900,
        "now": NOW,
    }
    sig.update(over)
    return sig


def _market(**over) -> chain.MarketState:
    data = {
        "next_lot": 1.25,
        "side": "sell",
        "m5_bos": True,
        "available_margin": 1000.0,
        "next_leg_margin": 200.0,
    }
    data.update(over)
    return chain.MarketState(**data)


def test_zero_risk_invariant():
    """SL(k+1) -> total P&L(A+B) == 0 within numerical epsilon."""
    st = _state(pnl=10.0)
    cand = chain.compute_chain_leg(st, _signal(), TEST_CONFIG)
    check = chain.sl_formula_check(st, cand)
    assert abs(check["delta"]) <= 1e-6
    assert chain.chain_pnl_at_price(st, cand, cand.sl) == pytest.approx(0.0, abs=1e-6)
    assert cand.p_a == pytest.approx(10.0)
    assert cand.be_stop_on_leg_k == pytest.approx(100.0)
    assert cand.costs_source == "assumption"
    assert cand.costs_measured is False


def test_lot_growth_cap():
    st = _state(pnl=10.0)
    ok, reason = chain.can_extend_chain(
        st, _market(next_lot=1.26, next_leg_margin=100.0), TEST_CONFIG)
    assert ok is False and "cap" in reason.lower()
    ok2, _ = chain.can_extend_chain(
        st, _market(next_lot=1.25, next_leg_margin=100.0), TEST_CONFIG)
    assert ok2 is True


def test_lot_minimum():
    st = _state(pnl=10.0)
    ok, reason = chain.can_extend_chain(
        st, _market(next_lot=0.99, next_leg_margin=100.0), TEST_CONFIG)
    assert ok is False and "below" in reason.lower()
    ok2, _ = chain.can_extend_chain(
        st, _market(next_lot=1.0, next_leg_margin=100.0), TEST_CONFIG)
    assert ok2 is True


def test_depth_limit():
    legs = [chain.ChainLeg(leg=i, side="buy", entry=100.0, lot=1.0,
                           pnl=(10.0 if i == 10 else 0.0),
                           status=("open" if i == 10 else "closed"))
            for i in range(1, 11)]
    st = chain.ChainState(chain_id="depth", symbol="GBPJPY", legs=legs)
    ok, reason = chain.can_extend_chain(st, _market(), TEST_CONFIG)
    assert ok is False and "depth" in reason.lower()
    cand = chain.compute_chain_leg(st, _signal(), TEST_CONFIG)
    assert cand.reason_if_no_candidate and "depth" in cand.reason_if_no_candidate.lower()
    assert cand.leg == 11


def test_margin_reserve():
    st = _state(pnl=10.0)
    ok, reason = chain.can_extend_chain(
        st, _market(available_margin=1000.0, next_leg_margin=800.0), TEST_CONFIG)
    assert ok is False and "margin" in reason.lower()
    ok2, _ = chain.can_extend_chain(
        st, _market(available_margin=1000.0, next_leg_margin=750.0), TEST_CONFIG)
    assert ok2 is True


def test_hedge_profit_required():
    st_zero = _state(pnl=0.0)
    ok, reason = chain.can_extend_chain(st_zero, _market(), TEST_CONFIG)
    assert ok is False and "pnl" in reason.lower()
    st_loss = _state(pnl=-3.5)
    ok2, _ = chain.can_extend_chain(st_loss, _market(), TEST_CONFIG)
    assert ok2 is False


def test_be_transition():
    st = chain.ChainState(
        chain_id="be-chain",
        symbol="GBPJPY",
        legs=[
            chain.ChainLeg(leg=1, side="buy", entry=100.0, lot=1.0, pnl=10.0),
            chain.ChainLeg(leg=2, side="sell", entry=110.0, lot=1.25, pnl=7.5),
        ],
    )
    # one active hedge per leg: cannot extend while both leg k and k+1 are open
    ok_pre, reason_pre = chain.can_extend_chain(st, _market(), TEST_CONFIG)
    assert ok_pre is False and "one active hedge" in reason_pre.lower()
    res = chain.apply_be_exit(st)
    assert res["closed_leg"] == 1 and res["new_a_leg"] == 2
    assert res["be_stop_on_prev"] == pytest.approx(100.0)
    assert res["accumulated_plus"] == pytest.approx(7.5)
    assert st.legs[0].status == "closed" and st.legs[0].exit == pytest.approx(100.0)
    assert st.legs[0].pnl == 0.0 and st.legs[0].closed_reason == "be"
    assert st.legs[1].status == "open"
    cand3 = chain.compute_chain_leg(
        st,
        _signal(side="buy", entry_ref=105.0, lot=1.5, next_leg_margin=100.0),
        TEST_CONFIG,
    )
    assert cand3.leg == 3
    assert cand3.be_stop_on_leg_k == pytest.approx(110.0)
    assert cand3.reason_if_no_candidate is None


def test_sl_exit_ends_chain():
    """D1: SL(k+1) closes the chain; no further candidate can be emitted."""
    st = _state(pnl=10.0)
    cand = chain.compute_chain_leg(st, _signal(), TEST_CONFIG)
    st.legs.append(chain.ChainLeg(
        leg=2, side=cand.side, entry=cand.entry_ref, lot=cand.lot,
        sl=cand.sl, pnl=0.0, status="open"))
    assert chain.can_extend_chain(st, _market(next_lot=1.25), TEST_CONFIG)[0] is False
    res = chain.apply_sl_exit(st, cand.sl)
    assert res["chain_ended"] is True
    assert res["closed_legs"] == [1, 2]
    assert res["accumulated_plus"] == pytest.approx(0.0, abs=1e-6)
    assert st.ended is True and st.ended_reason == "sl"
    assert all(leg.status == "closed" and leg.closed_reason == "sl" for leg in st.legs)
    ok, reason = chain.can_extend_chain(st, _market(), TEST_CONFIG)
    assert ok is False and "ended" in reason.lower()


def test_race_condition(events_file):
    st = _state(pnl=10.0)
    ok, reason = chain.can_extend_chain(st, _market(), TEST_CONFIG)
    assert ok is True
    cand = chain.compute_chain_leg(st, _signal(leg_k_closed=True), TEST_CONFIG)
    assert cand.reason_if_no_candidate == "leg_k closed"
    assert chain.emit_chain_candidate(cand) is None
    ev = chain.emit_chain_candidate_expired(cand, "leg_k closed")
    assert ev["kind"] == "chain_candidate_expired"
    assert ev["reason"] == "leg_k closed"
    rows = _reads_events(events_file)
    assert len(rows) == 1 and rows[0]["kind"] == "chain_candidate_expired"


def test_chain_candidate_event_schema(events_file):
    st = _state(pnl=10.0)
    cand = chain.compute_chain_leg(st, _signal(), TEST_CONFIG)
    ev = chain.emit_chain_candidate(cand)
    required = {
        "ts", "seat", "kind", "chain_id", "leg", "side", "entry_ref",
        "lot", "sl", "be_stop_on_leg_k", "p_a", "expires_ts",
        "costs_source", "costs_measured", "brier_at_emit",
        "reason_if_no_candidate",
    }
    assert set(ev) == required
    assert ev["seat"] == "SNIPER" and ev["kind"] == "chain_candidate"
    assert ev["costs_source"] == "assumption" and ev["costs_measured"] is False
    assert ev["reason_if_no_candidate"] is None
    rows = _reads_events(events_file)
    assert len(rows) == 1 and rows[0]["chain_id"] == cand.chain_id


def test_expires_ts(events_file):
    st = _state(pnl=10.0)
    cand = chain.compute_chain_leg(
        st, _signal(expires_in_sec=60), TEST_CONFIG)
    assert chain.expire_if_due(cand, NOW) is False
    later = NOW + timedelta(seconds=61)
    assert chain.expire_if_due(cand, later) is True
    rows = _reads_events(events_file)
    assert len(rows) == 1
    assert rows[0]["kind"] == "chain_candidate_expired"
    assert rows[0]["reason"] == "expires_ts passed"


def test_brier_gate_off(events_file):
    st = _state(pnl=10.0)
    cfg = {**TEST_CONFIG, "chain_brier_gate": False}
    ok, _ = chain.can_extend_chain(
        st, _market(brier=0.8), cfg)
    assert ok is True
    cand = chain.compute_chain_leg(st, _signal(brier=0.8), cfg)
    assert cand.reason_if_no_candidate is None
    ev = chain.emit_chain_candidate(cand)
    assert ev["kind"] == "chain_candidate"
    assert ev["brier_at_emit"] == pytest.approx(0.8)


def test_brier_gate_on(events_file):
    st = _state(pnl=10.0)
    cfg = {**TEST_CONFIG, "chain_brier_gate": True}
    ok, reason = chain.can_extend_chain(st, _market(brier=0.8), cfg)
    assert ok is False and reason == "brier>0.5"
    cand = chain.compute_chain_leg(st, _signal(brier=0.8), cfg)
    assert cand.reason_if_no_candidate == "brier>0.5"
    ev = chain.emit_chain_candidate(cand)
    assert ev["kind"] == "chain_candidate_blocked"
    assert ev["reason"] == "brier>0.5"
    ok_ok, _ = chain.can_extend_chain(st, _market(brier=0.5), cfg)
    assert ok_ok is True


def test_no_auto_position(tmp_path, monkeypatch, events_file):
    journal_path = tmp_path / "journal.json"
    monkeypatch.setattr(journal, "JOURNAL", journal_path)
    st = _state(pnl=10.0)
    cand = chain.compute_chain_leg(st, _signal(), TEST_CONFIG)
    ev = chain.emit_chain_candidate(cand)
    assert ev is not None
    assert journal_path.exists() is False
    # manual planned-vs-actual entry is a separate user action (D2)
    check = chain.sl_formula_check(st, cand)
    row = journal.record_chain_leg(
        cand, symbol="GBPJPY", tp=105.0, sl_formula_check=check,
        path=journal_path)
    assert row["tag"] == "hedge_risk_zero"
    assert row["chain_id"] == cand.chain_id and row["chain_leg"] == cand.leg
    assert row["be_stop_on_prev"] == pytest.approx(100.0)
    assert row["p_a_at_open"] == pytest.approx(10.0)
    assert row["costs_source"] == "assumption" and row["costs_measured"] is False
    assert row["sl_formula_check"]["delta"] == pytest.approx(0.0, abs=1e-6)
    stats = chain.chainStats(entries=json.loads(journal_path.read_text(encoding="utf-8")))
    assert stats["chains"] == 1 and stats["legs"] == 1 and stats["open"] == 1


def test_martingale_check():
    st_prev_losing = chain.ChainState(
        chain_id="martingale",
        symbol="GBPJPY",
        realized_pnl=5.0,
        legs=[
            chain.ChainLeg(leg=1, side="buy", entry=100.0, lot=1.0, pnl=10.0,
                           status="closed"),
            chain.ChainLeg(leg=2, side="sell", entry=110.0, lot=1.25, pnl=-0.5),
        ],
    )
    ok, reason = chain.can_extend_chain(st_prev_losing, _market(next_lot=1.5), TEST_CONFIG)
    assert ok is False and "pnl" in reason.lower()


def test_sl_formula_exact():
    st = _state(pnl=10.0)
    leg_a = st.legs[0]
    exact = chain.exact_zero_lock_sl(leg_a, 110.0, 1.25, "sell", "GBPJPY")
    exact_nocost = chain.exact_zero_lock_sl(
        leg_a, 110.0, 1.25, "sell", "GBPJPY", include_costs=False)
    cand = chain.compute_chain_leg(st, _signal(), TEST_CONFIG)
    assert cand.sl == pytest.approx(exact, abs=1e-9)
    assert chain.chain_pnl_at_price(st, cand, cand.sl) == pytest.approx(0.0, abs=1e-6)
    # E5b p.2 approximation is tighter than the exact zero-P&L solution (note 10a)
    approx_sl = chain.e5b_approx_sl(leg_a, 110.0, 1.25, "sell", 10.0, "GBPJPY")
    assert approx_sl < exact
    assert approx_sl > 110.0
    # assumption-cost impact on both SL formulas stays within the 1% F8 gate
    cost_delta_pct = abs(exact - exact_nocost) / abs(exact_nocost) * 100.0
    assert cost_delta_pct <= 1.0
    approx_nocost = chain.e5b_approx_sl(
        leg_a, 110.0, 1.25, "sell", 10.0, "GBPJPY", include_costs=False)
    approx_delta_pct = abs(approx_sl - approx_nocost) / abs(approx_nocost) * 100.0
    assert approx_delta_pct <= 1.0


def test_holdout_enforced(tmp_path, monkeypatch):
    cfg_path = tmp_path / "sentinel_config.json"
    cfg_path.write_text(json.dumps({"symbol_gates": {
        "EURUSD": {"enabled": False, "reason": "test: holdout failed"},
        "GBPJPY": {"enabled": True, "reason": "test: holdout passed"},
    }}), encoding="utf-8")
    monkeypatch.setattr(trading_gates, "CONFIG_PATH", cfg_path)
    monkeypatch.setattr(trading_gates, "_CACHE", None)
    monkeypatch.setattr(trading_gates, "_CACHE_MTIME", None)
    monkeypatch.setattr(trading_gates, "_EXTRA", {})
    blocked = risk_guard.pre_trade_check("EURUSD", "buy", 2.0, risk_pct=1.0)
    assert blocked["veto"] is True and blocked["holdout_ok"] is False
    assert blocked["risk_pct"] == 0.0
    allowed = risk_guard.pre_trade_check("GBPJPY", "buy", 2.0, risk_pct=9.0)
    assert allowed["veto"] is False and allowed["risk_pct"] <= 2.0
    priced = risk_guard.pre_trade_check(
        "GBPJPY", "buy", 2.0, entry=195.0, stop=194.0, equity=10_000.0,
        risk_pct=0.5, prices={"GBPJPY": 195.0, "USDJPY": 150.0})
    assert priced["veto"] is False and priced["lots"] is not None
    dd = risk_guard.pre_trade_check("GBPJPY", "buy", 2.0, week_r=-5.0)
    assert dd["veto"] is True and "DD" in dd["reason"]
    atr = risk_guard.pre_trade_check("GBPJPY", "buy", 2.0, atr_ratio=2.6)
    assert atr["veto"] is True and "ATR" in atr["reason"]
    many = risk_guard.pre_trade_check(
        "GBPJPY", "buy", 2.0,
        open_positions=[{"symbol": "EURUSD"}, {"symbol": "DAX"}])
    assert many["veto"] is True and "max_concurrent" in many["reason"]
    corr = risk_guard.pre_trade_check(
        "GBPJPY", "buy", 2.0,
        open_positions=[{"symbol": "EURUSD"}],
        corr_pairs={"EURUSD/GBPJPY": 0.8})
    assert corr["veto"] is True and "corr" in corr["reason"]


def test_holdout_gate_fails_closed_when_trading_gates_unavailable(monkeypatch):
    def broken(_symbol):
        raise RuntimeError("gates module broken")

    monkeypatch.setattr(trading_gates, "is_enabled", broken)
    gate = risk_guard.enforce_holdout("GBPJPY")
    assert gate["veto"] is True and gate["holdout_ok"] is False
    assert "unavailable" in gate["reason"]
    blocked = risk_guard.pre_trade_check("GBPJPY", "buy", 2.0, risk_pct=1.0)
    assert blocked["veto"] is True and blocked["risk_pct"] == 0.0
