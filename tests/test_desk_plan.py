"""«План сделки»: GET /api/desk/plan/{signal_id} — размер, издержки, выборка, чек-лист."""
from __future__ import annotations

import json
import time

import pytest

from liquidity_desk.desk import analytics_cache, journal, notify
from liquidity_desk.desk.models import iso_utc

try:
    from fastapi.testclient import TestClient
except Exception:  # pragma: no cover
    TestClient = None

pytestmark = pytest.mark.skipif(TestClient is None,
                                reason="fastapi TestClient недоступен")


def _bars(n=80, end_ts=None, step=900, start_price=150.0):
    end_ts = end_ts or int(time.time() // step * step) - step
    out = []
    price = start_price
    for i in range(n):
        t = end_ts - (n - 1 - i) * step
        o = price
        c = price + 0.02
        out.append({"time": t, "open": o, "high": max(o, c) + 0.1,
                    "low": min(o, c) - 0.1, "close": c, "volume": 100.0})
        price = c
    return out


def _write_cache(cache_dir, symbol, tf, bars):
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / f"{symbol}_{tf}.json").write_text(json.dumps({
        "symbol": symbol, "tf": tf, "provider": "test",
        "fetched_at": time.time(), "bars": bars}), encoding="utf-8")


@pytest.fixture
def plan_env(tmp_path, monkeypatch):
    monkeypatch.setenv("LD_DESK_JOURNAL", str(tmp_path / "desk_predictions.jsonl"))
    monkeypatch.setenv("LD_DESK_SETTINGS", str(tmp_path / "desk_settings.json"))
    monkeypatch.setenv("LD_DESK_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("LD_DESK_DIARY", str(tmp_path / "desk_diary.json"))
    monkeypatch.setenv("LD_DESK_FORWARD_STATE", str(tmp_path / "forward.json"))
    monkeypatch.setenv("LD_DESK_FORWARD_DAILY", str(tmp_path / "forward_daily.json"))
    monkeypatch.setenv("LD_DESK_REPLAY", str(tmp_path / "replay.json"))
    monkeypatch.setenv("LD_DESK_REPLAY_JOURNAL", str(tmp_path / "replay_journal.jsonl"))
    monkeypatch.setenv("LD_DESK_BG", "0")
    monkeypatch.setenv("LD_DESK_NETWORK", "0")
    monkeypatch.setenv("LD_PAPER_STATE", str(tmp_path / "paper_state.json"))
    monkeypatch.setenv("LD_AGENT_EVENTS", str(tmp_path / "agent_events.jsonl"))
    monkeypatch.setenv("LD_D1_SIGNALS", str(tmp_path / "d1_signals.json"))
    monkeypatch.setenv("LD_MTF_SIGNALS", str(tmp_path / "mtf_signals.json"))
    monkeypatch.setenv("LD_SIGNALS_LOG", str(tmp_path / "signals_log.json"))
    (tmp_path / "desk_settings.json").write_text(json.dumps({
        "watchlist": ["EURUSD", "EURJPY", "DAX", "XAUUSD"],
        "timeframes": ["15m", "1h", "1d"],
        "alert_channels": ["telegram"], "locale": "ru",
        "risk": {"risk_per_trade_pct": 0.5, "daily_loss_limit_pct": 2.0,
                 "max_open_positions": 3},
    }), encoding="utf-8")
    analytics_cache.invalidate()
    notify.clear_rulebook_cache()
    yield tmp_path
    analytics_cache.invalidate()
    notify.clear_rulebook_cache()


@pytest.fixture
def client(plan_env):
    from liquidity_desk import desk_app
    return TestClient(desk_app.app, base_url="http://127.0.0.1:8000",
                      client=("127.0.0.1", 50000))


def _bt_closed(i, *, rule_id="orb_m15", symbol="EURUSD", tf="15m", hit=True,
               r=None, direction="long"):
    r_val = r if r is not None else (2.0 if hit else -1.0)
    known = iso_utc(1_700_000_000 + i * 900)
    return {
        "id": f"bt_{rule_id}_{symbol}_{i}", "symbol": symbol, "tf": tf,
        "direction": direction, "rule_id": rule_id, "rule_version": "1",
        "setup_name": rule_id.upper(), "status": "closed_tp" if hit else "closed_sl",
        "known_at_utc": known, "created_at_utc": known,
        "entry": {"price": 1.0552, "zone": None},
        "invalidation": {"price": 1.0532, "reason": "stop"},
        "targets": [{"price": 1.0592, "label": "TP1", "r": 2.0}],
        "rr": 2.0, "source": "backtest",
        "outcome": {"exit_price": 1.0592 if hit else 1.0532,
                    "exit_at_utc": iso_utc(1_700_000_100 + i * 900),
                    "r": r_val, "reason": "tp" if hit else "sl",
                    "gross_r": r_val + 0.07, "cost_r": 0.07,
                    "costs_measured": False, "costs_source": "assumption"},
    }


def _fwd(sid, *, symbol="EURUSD", tf="15m", rule_id="orb_m15",
         direction="long", entry=1.0552, stop=1.0532, target=1.0592,
         rr=2.0, window_bars=32):
    known = "2027-01-01T08:00:05Z"
    return {
        "id": sid, "symbol": symbol, "tf": tf, "direction": direction,
        "rule_id": rule_id, "rule_version": "1", "setup_name": "ORB M15",
        "status": "triggered", "known_at_utc": known, "created_at_utc": known,
        "expires_at_utc": "2027-01-01T16:00:00Z", "window_bars": window_bars,
        "entry": {"price": entry, "zone": None},
        "invalidation": {"price": stop, "reason": "стоп правила"},
        "targets": [{"price": target, "label": "TP1", "r": rr}],
        "rr": rr, "rationale": {"facts": [], "mechanism": "m",
                                "rule_summary": "r", "invalidation_text": "i"},
        "stats": None, "context": None, "outcome": None, "source": "forward",
    }


def _seed_active_orb(symbol="EURUSD", n=40, **kw):
    for i in range(n):
        journal.record_signal(_bt_closed(i, rule_id="orb_m15", symbol=symbol,
                                         hit=(i % 2 == 0), **kw))


def test_plan_long_active_rule_fields(client, plan_env):
    _seed_active_orb()
    sig = _fwd("sig_plan_long")
    journal.record_signal(sig)
    r = client.get(f"/api/desk/plan/{sig['id']}?deposit=1000&risk_pct=0.5")
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["signal_id"] == sig["id"] and p["symbol"] == "EURUSD"
    assert p["direction"] == "long" and p["rule_id"] == "orb_m15"
    assert p["rule_status"] == "active" and p["rule_known"] is True
    assert p["rule_name"] == "ORB M15"
    assert p["entry"] == pytest.approx(1.0552)
    assert p["stop"] == pytest.approx(1.0532)
    assert p["target"] == pytest.approx(1.0592)
    assert p["rr"] == pytest.approx(2.0)
    assert p["risk_distance"] == pytest.approx(0.002)
    assert p["risk_pct_of_price"] == pytest.approx(0.002 / 1.0552 * 100, abs=1e-3)
    assert p["deposit"] == pytest.approx(1000.0)
    assert p["risk_pct"] == pytest.approx(0.5)
    assert p["risk_amount"] == pytest.approx(5.0)
    assert p["costs_measured"] is False and p["costs_source"] == "assumption"
    assert p["cost_r_basis"] == "estimate_window"
    assert p["cost_r_days"] == pytest.approx(32 * 900 / 86400, abs=1e-3)
    assert p["cost_r"] == pytest.approx(0.0668, abs=0.005)
    assert p["breakeven_winrate"] == pytest.approx(
        (1 + p["cost_r"]) / 3.0, abs=1e-3)
    assert p["breakeven_winrate_gross"] == pytest.approx(1.0 / 3.0, abs=1e-3)
    assert p["net_r_at_target"] == pytest.approx(2.0 - p["cost_r"], abs=1e-3)
    ps = p["position_size"]
    assert ps["veto"] is False and ps["lots"] == pytest.approx(0.02)
    assert ps["min_lot"] == pytest.approx(0.01)
    assert ps["units"] == pytest.approx(2000.0)
    assert ps["contract"] == pytest.approx(100000.0)
    assert ps["notional_usd"] == pytest.approx(0.02 * 100000 * 1.0552, abs=0.01)
    assert ps["required_margin_usd"] == pytest.approx(
        ps["notional_usd"] / 30.0, abs=0.01)
    assert ps["risk_actual_usd"] == pytest.approx(4.0)
    assert ps["risk_at_min_lot_usd"] == pytest.approx(2.0)
    assert ps["reason"] == ""
    s = p["sample"]
    assert s["n"] == 40 and s["hit"] == pytest.approx(0.5)
    assert s["avg_r_net"] == pytest.approx(0.5)
    assert s["oos_n"] == 12 and s["oos_avg_r_net"] == pytest.approx(0.5)
    assert s["forward_n_closed"] == 0 and s["forward_avg_r_net"] is None
    assert s["costs_measured"] is False and s["costs_source"] == "assumption"
    assert s["group"]["symbol"] == "EURUSD" and s["group"]["n"] == 40
    assert s["group"]["verdict"] == "active"
    checks = {c["id"]: c for c in p["checklist"]}
    assert checks["rule_active"]["ok"] is True
    assert checks["costs_measured"]["ok"] is False
    assert checks["sample_size"]["ok"] is True
    assert checks["forward_sample"]["ok"] is False
    assert checks["target_edge"]["ok"] is True
    assert checks["position_size"]["ok"] is True
    assert checks["risk_limit"]["ok"] is True
    joined = " | ".join(p["warnings"])
    assert "издержки assumption" in joined
    assert "форвард-выборка пуста" in joined
    assert "probation" not in joined
    assert p["diary"] is None


def test_plan_short_and_different_deposit_risk(client, plan_env):
    _seed_active_orb()
    sig = _fwd("sig_plan_short", direction="short", entry=1.10, stop=1.102,
               target=1.096, rr=2.0)
    journal.record_signal(sig)
    r = client.get(f"/api/desk/plan/{sig['id']}?deposit=2000&risk_pct=0.75")
    p = r.json()
    assert r.status_code == 200
    assert p["direction"] == "short" and p["risk_amount"] == pytest.approx(15.0)
    assert p["risk_distance"] == pytest.approx(0.002)
    ps = p["position_size"]
    assert ps["lots"] == pytest.approx(0.07)
    assert ps["units"] == pytest.approx(7000.0)
    assert ps["risk_actual_usd"] == pytest.approx(14.0)
    assert ps["notional_usd"] == pytest.approx(0.07 * 100000 * 1.10, abs=0.01)

    small = client.get(
        f"/api/desk/plan/{sig['id']}?deposit=50&risk_pct=0.5").json()
    assert small["risk_amount"] == pytest.approx(0.25)
    sp = small["position_size"]
    assert sp["veto"] is True and sp["lots"] is None
    assert "минимальный лот 0.01" in sp["reason"]
    assert sp["risk_at_min_lot_usd"] == pytest.approx(2.0)
    assert sp["min_lot_required_deposit_usd"] == pytest.approx(400.0, abs=0.5)
    warn = " | ".join(small["warnings"])
    assert "минимальный лот 0.01 превышает риск" in warn
    assert "нужен депозит ≥ $400.00" in warn
    checks = {c["id"]: c for c in small["checklist"]}
    assert checks["position_size"]["ok"] is False


def test_plan_probation_and_retired_warn_not_trade(client, plan_env):
    prob = _fwd("sig_prob")
    journal.record_signal(prob)
    r = client.get(f"/api/desk/plan/{prob['id']}")
    assert r.status_code == 200
    p = r.json()
    assert p["rule_status"] == "probation" and p["rule_known"] is True
    assert p["deposit"] == pytest.approx(1000.0)
    assert p["risk_pct"] == pytest.approx(0.5)
    assert any("probation — не торговать, только наблюдение" in w
               for w in p["warnings"])
    checks = {c["id"]: c for c in p["checklist"]}
    assert checks["rule_active"]["ok"] is False

    for i in range(40):
        journal.record_signal(_bt_closed(i, rule_id="liquidity_sweep_m15",
                                         hit=False))
    ret = _fwd("sig_ret", rule_id="liquidity_sweep_m15")
    journal.record_signal(ret)
    analytics_cache.invalidate()
    notify.clear_rulebook_cache()
    r2 = client.get(f"/api/desk/plan/{ret['id']}")
    assert r2.status_code == 200
    p2 = r2.json()
    assert p2["rule_status"] == "retired"
    assert any("retired — не торговать, только наблюдение" in w
               for w in p2["warnings"])


def test_plan_unknown_rule_status(client, plan_env):
    sig = _fwd("sig_mystery", rule_id="mystery_rule")
    journal.record_signal(sig)
    p = client.get(f"/api/desk/plan/{sig['id']}").json()
    assert p["rule_status"] == "unknown" and p["rule_known"] is False
    assert any("статус правила неизвестен" in w for w in p["warnings"])
    checks = {c["id"]: c for c in p["checklist"]}
    assert checks["rule_active"]["ok"] is False


def test_plan_jpy_conversion_missing_and_present(client, plan_env):
    sig = _fwd("sig_ej", symbol="EURJPY", tf="1d", rule_id="d1_breakout",
               entry=172.1230011, stop=174.18544443, target=163.87322778,
               rr=4.0, window_bars=20)
    journal.record_signal(sig)
    missing = client.get(
        f"/api/desk/plan/{sig['id']}?deposit=100000&risk_pct=0.5").json()
    assert missing["position_size"]["veto"] is True
    assert "USDJPY" in missing["position_size"]["reason"]
    assert any("нет курса конвертации" in w for w in missing["warnings"])

    _write_cache(plan_env / "cache", "USDJPY", "15m", _bars(80, start_price=150.0))
    p = client.get(
        f"/api/desk/plan/{sig['id']}?deposit=100000&risk_pct=0.5").json()
    ps = p["position_size"]
    assert ps["veto"] is False
    assert ps["lots"] == pytest.approx(0.36)
    assert ps["units"] == pytest.approx(36000.0)
    assert ps["quote_to_usd"] == pytest.approx(1 / 151.6, rel=1e-3)
    assert ps["risk_actual_usd"] < 500.0
    assert ps["risk_at_min_lot_usd"] > 0


def test_plan_closed_signal_uses_outcome_cost(client, plan_env):
    _seed_active_orb()
    closed = _fwd("sig_closed")
    closed["status"] = "closed_tp"
    closed["outcome"] = {"exit_price": 1.0592, "exit_at_utc": "2027-01-01T09:00:00Z",
                         "r": 1.85, "reason": "tp", "gross_r": 2.0,
                         "cost_r": 0.15, "costs_measured": False,
                         "costs_source": "assumption"}
    journal.record_signal(closed)
    p = client.get(f"/api/desk/plan/{closed['id']}").json()
    assert p["cost_r"] == pytest.approx(0.15)
    assert p["cost_r_basis"] == "outcome"
    assert p["net_r_at_target"] == pytest.approx(1.85)
    assert p["breakeven_winrate"] == pytest.approx(1.15 / 3.0, abs=1e-3)


def test_plan_validation_errors_and_risk_clamp(client, plan_env):
    _seed_active_orb()
    sig = _fwd("sig_val")
    journal.record_signal(sig)
    assert client.get("/api/desk/plan/nope").status_code == 404
    for q in ("deposit=0", "deposit=-5", "deposit=abc", "risk_pct=0",
              "risk_pct=150", "risk_pct=xyz"):
        r = client.get(f"/api/desk/plan/{sig['id']}?{q}")
        assert r.status_code == 400, q
        assert r.json()["error"]["code"] == "bad_request"
    clamped = client.get(
        f"/api/desk/plan/{sig['id']}?deposit=1000&risk_pct=5").json()
    assert clamped["risk_pct"] == pytest.approx(2.0)
    assert clamped["risk_pct_requested"] == pytest.approx(5.0)
    assert clamped["risk_pct_clamped"] is True
    assert clamped["risk_amount"] == pytest.approx(20.0)
    assert any("risk_guard" in w for w in clamped["warnings"])
    checks = {c["id"]: c for c in clamped["checklist"]}
    assert checks["risk_limit"]["ok"] is False


def test_plan_alias_route_and_diary_entry(client, plan_env):
    _seed_active_orb()
    sig = _fwd("sig_diary")
    journal.record_signal(sig)
    r = client.get(f"/api/desk/signals/{sig['id']}/plan?deposit=1000&risk_pct=0.5")
    assert r.status_code == 200
    assert r.json()["signal_id"] == sig["id"]
    post = client.post("/api/desk/diary/entry",
                       json={"signal_id": sig["id"], "action": "took"})
    assert post.status_code == 200
    p = client.get(f"/api/desk/plan/{sig['id']}").json()
    assert p["diary"] and p["diary"]["action"] == "took"


def test_plan_active_rule_with_negative_rule_average_warns(client, plan_env):
    _seed_active_orb(symbol="EURUSD", n=40)
    for i in range(200):
        journal.record_signal(_bt_closed(i, rule_id="orb_m15", symbol="XAUUSD",
                                         hit=False))
    sig = _fwd("sig_mixed")
    journal.record_signal(sig)
    analytics_cache.invalidate()
    notify.clear_rulebook_cache()
    p = client.get(f"/api/desk/plan/{sig['id']}").json()
    assert p["rule_status"] == "active"
    assert p["sample"]["avg_r_net"] < 0
    assert any("средний R по всем группам ≤ 0" in w for w in p["warnings"])
    assert p["sample"]["group"]["verdict"] == "active"
