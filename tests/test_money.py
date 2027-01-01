"""Долларовый пересчёт (лот 0.01 и 0.03): математика, план, сигналы, сценарии."""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone

import pytest

from liquidity_desk.core import sizing
from liquidity_desk.desk import analytics_cache, journal, money, notify, scenarios
from liquidity_desk.desk.models import iso_utc

try:
    from fastapi.testclient import TestClient
except Exception:  # pragma: no cover
    TestClient = None

pytestmark = pytest.mark.skipif(TestClient is None,
                                reason="fastapi TestClient недоступен")


# ── 1. чистая математика ─────────────────────────────────────────────────────

def test_lots_money_usd_quote():
    m = sizing.lots_money("EURUSD", entry=1.0552, stop=1.0532, target=1.0592,
                          prices={}, cost_r=0.07)
    assert m["lots"] == [0.01, 0.03]
    assert m["risk_usd"] == {"0.01": 2.0, "0.03": 6.0}
    assert m["profit_usd"] == {"0.01": 4.0, "0.03": 12.0}
    assert m["profit_net_usd"] == {"0.01": 3.86, "0.03": 11.58}
    assert m["conversion"]["source"] == "fixed"
    assert m["conversion"]["rate"] == 1.0 and m["conversion"]["note"] is None


def test_lots_money_jpy_estimated_conversion():
    m = sizing.lots_money("USDJPY", entry=157.0, stop=156.5, target=158.25,
                          prices={"USDJPY": 157.0}, cost_r=0.1)
    # 0.5 * 100000 * 0.01 / 157 = 3.1847; 1.25 * 1000 / 157 = 7.9618
    assert m["risk_usd"] == {"0.01": 3.18, "0.03": 9.55}
    assert m["profit_usd"] == {"0.01": 7.96, "0.03": 23.89}
    assert m["profit_net_usd"] == {"0.01": 7.64, "0.03": 22.94}
    conv = m["conversion"]
    assert conv["source"] == "estimated" and conv["pair"] == "USDJPY"
    assert conv["pair_price"] == 157.0 and conv["rate"] == pytest.approx(1 / 157, rel=1e-6)
    assert "оценочный" in conv["note"]


def test_lots_money_eur_and_chf_conversion():
    dax = sizing.lots_money("DAX", entry=26585.0, stop=25954.0, target=29107.0,
                            prices={"EURUSD": 1.10})
    # 631 * 1 * 1.10 * 0.01 = 6.941; 2522 * 1.10 * 0.01 = 27.742
    assert dax["risk_usd"] == {"0.01": 6.94, "0.03": 20.82}
    assert dax["profit_usd"] == {"0.01": 27.74, "0.03": 83.23}
    assert dax["conversion"]["pair"] == "EURUSD"
    assert dax["conversion"]["source"] == "estimated"
    chf = sizing.quote_conversion("USDCHF", {"USDCHF": 0.80})
    assert chf["ok"] is True and chf["rate"] == pytest.approx(1.25)
    assert chf["source"] == "estimated"


def test_lots_money_missing_conversion_is_none():
    m = sizing.lots_money("USDJPY", entry=157.0, stop=156.5, target=158.25,
                          prices={})
    assert m["risk_usd"] is None and m["profit_usd"] is None
    assert m["conversion"]["source"] == "unavailable"
    assert "USDJPY" in m["conversion"]["note"]
    assert sizing.quote_conversion("NOPE")["ok"] is False


def test_lots_move_usd_signed():
    prices = {"USDJPY": 157.0}
    short = sizing.lots_move_usd("USDJPY", 157.0, 156.5, "short", prices=prices)
    long_ = sizing.lots_move_usd("USDJPY", 157.0, 156.5, "long", prices=prices)
    assert short["usd"] == {"0.01": 3.18, "0.03": 9.55}
    assert long_["usd"] == {"0.01": -3.18, "0.03": -9.55}
    assert sizing.lots_move_usd("USDJPY", 157.0, 156.5, "flat", prices=prices)["usd"] is None
    assert sizing.lots_move_usd("USDJPY", 157.0, 156.5, "long", prices={})["usd"] is None


def test_signal_money_realized_net_and_gross_fallback():
    closed = {
        "symbol": "EURUSD", "direction": "long", "status": "closed_sl",
        "entry": {"price": 1.0552}, "invalidation": {"price": 1.0532},
        "targets": [{"price": 1.0592, "label": "TP1", "r": 2.0}],
        "outcome": {"r": -1.0, "cost_r": 0.07, "exit_price": 1.0532,
                    "reason": "sl"},
    }
    m = money.signal_money(closed, {})
    assert m["realized_basis"] == "r_net"
    assert m["realized_usd"] == {"0.01": -2.0, "0.03": -6.0}
    assert m["risk_usd"] == {"0.01": 2.0, "0.03": 6.0}
    assert m["profit_usd"] == {"0.01": 4.0, "0.03": 12.0}
    assert m["profit_net_usd"] == {"0.01": 3.86, "0.03": 11.58}

    no_stop = {
        "symbol": "EURUSD", "direction": "short", "entry": {"price": 1.10},
        "invalidation": None, "targets": [],
        "outcome": {"r": 0.5, "exit_price": 1.099},
    }
    g = money.signal_money(no_stop, {})
    assert g["risk_usd"] is None and g["profit_usd"] is None
    assert g["realized_basis"] == "exit_gross"
    assert g["realized_usd"] == {"0.01": 1.0, "0.03": 3.0}


# ── 2. API: план, сигналы, «Сейчас» ─────────────────────────────────────────

def _write_cache(cache_dir, symbol, tf, bars):
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / f"{symbol}_{tf}.json").write_text(json.dumps({
        "symbol": symbol, "tf": tf, "provider": "test",
        "fetched_at": time.time(), "bars": bars}), encoding="utf-8")


@pytest.fixture
def api_env(tmp_path, monkeypatch):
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
    monkeypatch.setenv("LD_DESK_SCENARIOS_STATE", str(tmp_path / "scn_state.json"))
    monkeypatch.setenv("LD_DESK_SCENARIOS_JOURNAL", str(tmp_path / "scn_journal.jsonl"))
    monkeypatch.setenv("LD_DESK_SCENARIOS_STATS", str(tmp_path / "scn_stats.json"))
    monkeypatch.setenv("LD_DESK_SCENARIOS_RUNTIME", str(tmp_path / "scn_rt.json"))
    (tmp_path / "desk_settings.json").write_text(json.dumps({
        "watchlist": ["EURUSD", "USDJPY"], "timeframes": ["15m", "1h", "1d"],
        "locale": "ru", "risk": {"risk_per_trade_pct": 0.5},
    }), encoding="utf-8")
    analytics_cache.invalidate()
    notify.clear_rulebook_cache()
    money.clear_cache()
    yield tmp_path
    analytics_cache.invalidate()
    notify.clear_rulebook_cache()
    money.clear_cache()


@pytest.fixture
def client(api_env):
    from liquidity_desk import desk_app
    return TestClient(desk_app.app, base_url="http://127.0.0.1:8000",
                      client=("127.0.0.1", 50000))


def _bt_closed(i, *, symbol="EURUSD", hit=True):
    known = iso_utc(1_700_000_000 + i * 900)
    return {
        "id": f"bt_orb_{symbol}_{i}", "symbol": symbol, "tf": "15m",
        "direction": "long", "rule_id": "orb_m15", "rule_version": "1",
        "setup_name": "ORB M15", "status": "closed_tp" if hit else "closed_sl",
        "known_at_utc": known, "created_at_utc": known,
        "entry": {"price": 1.0552, "zone": None},
        "invalidation": {"price": 1.0532, "reason": "stop"},
        "targets": [{"price": 1.0592, "label": "TP1", "r": 2.0}],
        "rr": 2.0, "source": "backtest",
        "outcome": {"exit_price": 1.0592 if hit else 1.0532,
                    "exit_at_utc": iso_utc(1_700_000_100 + i * 900),
                    "r": 2.0 if hit else -1.0,
                    "reason": "tp" if hit else "sl",
                    "cost_r": 0.07},
    }


def _fwd(sid, *, symbol="EURUSD", direction="long", entry=1.0552,
         stop=1.0532, target=1.0592):
    known = iso_utc(int(time.time()) - 60)
    return {
        "id": sid, "symbol": symbol, "tf": "15m", "direction": direction,
        "rule_id": "orb_m15", "rule_version": "1", "setup_name": "ORB M15",
        "status": "triggered", "known_at_utc": known, "created_at_utc": known,
        "window_bars": 32,
        "entry": {"price": entry, "zone": None},
        "invalidation": {"price": stop, "reason": "стоп правила"},
        "targets": [{"price": target, "label": "TP1", "r": 2.0}],
        "rr": 2.0, "rationale": {"facts": [], "mechanism": "m",
                                 "rule_summary": "r", "invalidation_text": "i"},
        "stats": None, "context": None, "outcome": None, "source": "forward",
    }


def test_plan_dollar_lots(client):
    for i in range(40):
        journal.record_signal(_bt_closed(i, hit=(i % 2 == 0)))
    sig = _fwd("sig_usd_plan")
    journal.record_signal(sig)
    p = client.get(f"/api/desk/plan/{sig['id']}?deposit=1000&risk_pct=0.5").json()
    dl = p["dollar_lots"]
    assert dl["lots"] == [0.01, 0.03]
    assert dl["risk_usd"] == {"0.01": 2.0, "0.03": 6.0}
    assert dl["profit_usd"] == {"0.01": 4.0, "0.03": 12.0}
    net = dl["profit_net_usd"]
    assert net["0.01"] == pytest.approx(4.0 - p["cost_r"] * 2.0, abs=0.01)
    assert net["0.03"] == pytest.approx(12.0 - p["cost_r"] * 6.0, abs=0.01)
    assert dl["conversion"]["source"] == "fixed"


def test_plan_dollar_lots_jpy_estimated(client, api_env):
    base = 1_700_000_000 // 900 * 900
    bars = [{"time": base + i * 900, "open": 157.0, "high": 157.2,
             "low": 156.8, "close": 157.0, "volume": 0.0} for i in range(10)]
    _write_cache(api_env / "cache", "USDJPY", "15m", bars)
    money.clear_cache()
    sig = _fwd("sig_usd_plan_jpy", symbol="USDJPY", direction="short",
               entry=157.0, stop=157.5, target=156.0)
    journal.record_signal(sig)
    p = client.get(f"/api/desk/plan/{sig['id']}?deposit=1000&risk_pct=0.5").json()
    dl = p["dollar_lots"]
    assert dl["conversion"]["source"] == "estimated"
    assert dl["conversion"]["pair"] == "USDJPY"
    assert "оценочный" in dl["conversion"]["note"]
    # 0.5 * 1000 / 157 = 3.1847; 1.0 * 1000 / 157 = 6.3694
    assert dl["risk_usd"] == {"0.01": 3.18, "0.03": 9.55}
    assert dl["profit_usd"] == {"0.01": 6.37, "0.03": 19.11}


def test_signals_and_now_have_dollar_lots(client):
    for i in range(40):
        journal.record_signal(_bt_closed(i, hit=(i % 2 == 0)))
    live = _fwd("sig_usd_live")
    journal.record_signal(live)
    items = client.get("/api/desk/signals?limit=5").json()["items"]
    by_id = {x["id"]: x for x in items}
    assert by_id[live["id"]]["dollar_lots"]["profit_usd"] == {"0.01": 4.0, "0.03": 12.0}
    closed_items = client.get("/api/desk/signals?limit=45").json()["items"]
    closed = next(x for x in closed_items if x["status"].startswith("closed")
                  and x["outcome"]["r"] == 2.0)
    assert closed["dollar_lots"]["realized_usd"] == {"0.01": 4.0, "0.03": 12.0}
    closed_sl = next(x for x in closed_items if x["status"].startswith("closed")
                     and x["outcome"]["r"] == -1.0)
    assert closed_sl["dollar_lots"]["realized_usd"] == {"0.01": -2.0, "0.03": -6.0}

    now = client.get("/api/desk/now").json()
    active = {s["id"]: s for s in now["active_signals"]}
    assert active[live["id"]]["dollar_lots"]["risk_usd"] == {"0.01": 2.0, "0.03": 6.0}
    card = next(i for i in now["instruments"] if i["symbol"] == "EURUSD")
    assert card["last_signal"]["dollar_lots"]["profit_usd"] == {"0.01": 4.0, "0.03": 12.0}
    detail = client.get(f"/api/desk/signals/{live['id']}").json()
    assert detail["dollar_lots"]["risk_usd"] == {"0.01": 2.0, "0.03": 6.0}

    inst = client.get("/api/desk/instruments/EURUSD").json()
    assert any(s.get("dollar_lots") for s in inst["signals"])


def test_now_today_realized_usd(client):
    now = datetime.now(timezone.utc)
    sig = _fwd("sig_usd_closed_today")
    sig["status"] = "closed_tp"
    sig["outcome"] = {"exit_price": 1.0592, "exit_at_utc": iso_utc(now),
                      "r": 2.0, "reason": "tp", "cost_r": 0.07}
    journal.record_signal(sig)
    now_body = client.get("/api/desk/now").json()
    assert now_body["summary"]["today_realized_usd"] == {"0.01": 4.0, "0.03": 12.0}


# ── 3. сценарии и журнал сценариев ───────────────────────────────────────────

D = datetime(2026, 12, 20, tzinfo=timezone.utc)


def _bar(t, o, h, lo, c):
    return {"time": int(t), "open": float(o), "high": float(h),
            "low": float(lo), "close": float(c)}


def _scenario_history():
    bars = []
    start = D - timedelta(days=4)
    px = 100.0
    for i in range(4 * 96):
        t = start + timedelta(minutes=15 * i)
        up = (i % 7) < 4
        o = px
        c = px + (0.6 if up else -0.6)
        bars.append(_bar(t.timestamp(), o, max(o, c) + 0.7, min(o, c) - 0.7, c))
        px = c
    day_start = D - timedelta(days=1) + timedelta(hours=7)
    for i in range(52):
        t = day_start + timedelta(minutes=15 * i)
        bars.append(_bar(t.timestamp(), 100.1, 100.35, 99.95, 100.1))
    night_start = D - timedelta(days=1) + timedelta(hours=20)
    for i in range(44):
        t = night_start + timedelta(minutes=15 * i)
        bars.append(_bar(t.timestamp(), 100.05, 100.20, 99.90, 100.05))
    morning = D + timedelta(hours=7)
    bars.append(_bar(morning.timestamp(), 100.05, 100.25, 99.95, 100.1))
    bars.append(_bar((morning + timedelta(minutes=15)).timestamp(),
                     100.1, 100.65, 100.05, 100.6))
    return bars


def test_snapshot_scenarios_and_history_have_dollar_lots(monkeypatch, tmp_path):
    monkeypatch.setenv("LD_DESK_SCENARIOS_STATE", str(tmp_path / "state.json"))
    monkeypatch.setenv("LD_DESK_SCENARIOS_JOURNAL", str(tmp_path / "journal.jsonl"))
    monkeypatch.setenv("LD_DESK_SCENARIOS_STATS", str(tmp_path / "stats.json"))
    monkeypatch.setenv("LD_DESK_SCENARIOS_RUNTIME", str(tmp_path / "rt.json"))
    monkeypatch.setenv("LD_DESK_CACHE_DIR", str(tmp_path / "cache"))
    money.clear_cache()
    history = _scenario_history()
    snap = scenarios.build_snapshot(
        D + timedelta(hours=7, minutes=40),
        bars_provider=lambda sym, tf: history if (sym == "EURUSD" and tf == "15m") else [],
        symbols=["EURUSD"], stats={}, events=[])
    inst = snap["instruments"][0]
    with_money = [s for s in inst["scenarios"] if s.get("dollar_lots")]
    assert with_money, "сценарии A/B должны получить dollar_lots"
    for sc in with_money:
        dl = sc["dollar_lots"]
        assert dl["lots"] == [0.01, 0.03]
        assert dl["conversion"]["source"] == "fixed"
        risk = abs(sc["limit_entry"] - sc["sl"]) * 100000 * 0.01
        assert dl["risk_usd"]["0.01"] == pytest.approx(risk, abs=0.01)
        profit = abs(sc["tp"] - sc["limit_entry"]) * 100000 * 0.01
        assert dl["profit_usd"]["0.01"] == pytest.approx(profit, abs=0.01)
    for tf_entry in inst["tfs"].values():
        for sc in tf_entry.get("scenarios") or []:
            if sc.get("kind") != "C":
                assert sc.get("dollar_lots"), f"нет dollar_lots у {sc['scenario_id']}"
    assert all(s.get("dollar_lots") is None for s in inst["scenarios"]
               if s.get("kind") == "C")


def test_snapshot_jpy_uses_estimated_rate(monkeypatch, tmp_path):
    monkeypatch.setenv("LD_DESK_SCENARIOS_STATE", str(tmp_path / "state.json"))
    monkeypatch.setenv("LD_DESK_SCENARIOS_JOURNAL", str(tmp_path / "journal.jsonl"))
    monkeypatch.setenv("LD_DESK_SCENARIOS_STATS", str(tmp_path / "stats.json"))
    monkeypatch.setenv("LD_DESK_SCENARIOS_RUNTIME", str(tmp_path / "rt.json"))
    monkeypatch.setenv("LD_DESK_CACHE_DIR", str(tmp_path / "cache"))
    money.clear_cache()
    history = _scenario_history()
    # Цены EURUSD/JPY: бары 15m с close 100.0; USDJPY 15m в кэше = 150.0
    base = 1_700_000_000 // 900 * 900
    _write_cache(tmp_path / "cache", "USDJPY", "15m", [
        _bar(base + i * 900, 150.0, 150.2, 149.8, 150.0)
        for i in range(10)])
    snap = scenarios.build_snapshot(
        D + timedelta(hours=7, minutes=40),
        bars_provider=lambda sym, tf: history if (sym == "EURJPY" and tf == "15m") else [],
        symbols=["EURJPY"], stats={}, events=[])
    inst = snap["instruments"][0]
    sc = next(s for s in inst["scenarios"] if s.get("dollar_lots"))
    dl = sc["dollar_lots"]
    assert dl["conversion"]["source"] == "estimated"
    assert dl["conversion"]["pair"] == "USDJPY"
    assert dl["conversion"]["pair_price"] == 150.0
    risk = abs(sc["limit_entry"] - sc["sl"]) * 100000 * 0.01 / 150.0
    assert dl["risk_usd"]["0.01"] == pytest.approx(risk, abs=0.01)


def test_scenarios_history_endpoint_money(monkeypatch, tmp_path):
    monkeypatch.setenv("LD_DESK_SCENARIOS_STATE", str(tmp_path / "state.json"))
    monkeypatch.setenv("LD_DESK_SCENARIOS_JOURNAL", str(tmp_path / "journal.jsonl"))
    monkeypatch.setenv("LD_DESK_SCENARIOS_STATS", str(tmp_path / "stats.json"))
    monkeypatch.setenv("LD_DESK_SCENARIOS_RUNTIME", str(tmp_path / "rt.json"))
    monkeypatch.setenv("LD_DESK_CACHE_DIR", str(tmp_path / "cache"))
    money.clear_cache()
    sid = "scn_EURUSD_15m_A_cont"
    created = {
        "event": "created", "ts_utc": "2027-01-01T07:00:00Z",
        "scenario_id": sid, "symbol": "EURUSD", "tf": "15m",
        "kind": "A", "variant": "continuation_up", "title": "A · вверх",
        "direction": "long", "limit_entry": 1.095, "sl": 1.0942,
        "tp": 1.0987, "rr": 2.5, "session": "london",
    }
    tp = {
        "event": "tp", "ts_utc": "2027-01-01T08:00:00Z", "scenario_id": sid,
        "symbol": "EURUSD", "tf": "15m", "kind": "A",
        "bar_utc": "2027-01-01T08:00:00Z", "exit_price": 1.0987,
        "r": 2.5, "reason": "tp",
    }
    (tmp_path / "journal.jsonl").write_text(
        json.dumps(created) + "\n" + json.dumps(tp) + "\n", encoding="utf-8")
    assert scenarios.load_events(), "журнал сценариев должен читаться"
    monkeypatch.setenv("LD_DESK_BG", "0")
    monkeypatch.setenv("LD_DESK_NETWORK", "0")
    from fastapi.testclient import TestClient
    from liquidity_desk import desk_app
    c = TestClient(desk_app.app, base_url="http://127.0.0.1:8000",
                   client=("127.0.0.1", 50000))
    r = c.get("/api/desk/scenarios/history?limit=5")
    assert r.status_code == 200
    items = r.json()["items"]
    assert items
    dl = items[0]["dollar_lots"]
    assert dl["realized_usd"] == {"0.01": 2.0, "0.03": 6.0}
    assert dl["risk_usd"] == {"0.01": 0.8, "0.03": 2.4}
