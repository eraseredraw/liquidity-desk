"""Контракт v1.2: backtest≠forward, вердикты/CI, календарь, форвард, тренажёр, калибровка."""
from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from liquidity_desk.desk import (
    accuracy, backfill, context, forward, honesty, journal, replay_engine,
    rulebook,
)
from liquidity_desk.desk.models import iso_utc

try:
    from fastapi.testclient import TestClient
except Exception:  # pragma: no cover
    TestClient = None


class _Resp:
    def __init__(self, status_code, headers, content):
        self.status_code = status_code
        self.headers = {k.decode().lower(): v.decode() for k, v in headers}
        self.content = content

    def json(self):
        return json.loads(self.content.decode("utf-8"))


class _Client:
    def __init__(self, app):
        self.app = app

    def _request(self, method, path, json_body=None):
        body = b"" if json_body is None else json.dumps(json_body).encode()
        path_only, _, query = path.partition("?")
        hdrs = [(b"host", b"127.0.0.1:8000"),
                (b"content-type", b"application/json")]
        scope = {
            "type": "http", "asgi": {"version": "3.0"},
            "http_version": "1.1", "method": method, "scheme": "http",
            "path": path_only, "raw_path": path_only.encode(),
            "query_string": query.encode(), "headers": hdrs,
            "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", 8000),
            "root_path": "",
        }
        result = {}

        async def run():
            sent = False

            async def receive():
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": body,
                            "more_body": False}
                return {"type": "http.disconnect"}

            async def send(msg):
                if msg["type"] == "http.response.start":
                    result["status"] = msg["status"]
                    result["headers"] = msg.get("headers", [])
                elif msg["type"] == "http.response.body":
                    result.setdefault("body", []).append(msg.get("body", b""))

            await self.app(scope, receive, send)

        asyncio.run(run())
        return _Resp(result.get("status", 500), result.get("headers", []),
                     b"".join(result.get("body", [])))

    def get(self, path, **kw):
        return self._request("GET", path)

    def post(self, path, json=None):
        return self._request("POST", path, json_body=json)


def _make_client(app):
    if TestClient is not None:
        return TestClient(app, base_url="http://127.0.0.1:8000",
                          client=("127.0.0.1", 50000))
    return _Client(app)


def _bars(n=80, *, step=900, end_ts=None, start_price=100.0):
    end_ts = end_ts or (int(time.time() // step) * step - step)
    out = []
    price = start_price
    for i in range(n):
        t = end_ts - (n - 1 - i) * step
        drift = 0.05 * ((i % 10) - 4.5)
        o = price
        c = price + drift
        out.append({"time": t, "open": o, "high": max(o, c) + 0.2,
                    "low": min(o, c) - 0.2, "close": c, "volume": 100.0 + i})
        price = c
    return out


def _write_cache(cache_dir: Path, symbol: str, tf: str, bars: list):
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / f"{symbol}_{tf}.json").write_text(json.dumps({
        "symbol": symbol, "tf": tf, "provider": "yahoo",
        "fetched_at": time.time(), "bars": bars,
    }), encoding="utf-8")


def _signal(sid, *, symbol="BTCUSD", rule="orb_m15", tf="15m", status="active",
            source="live", known_at=None, exit_at=None, r=None, strength=None):
    sig = {
        "id": sid, "symbol": symbol, "tf": tf, "direction": "long",
        "rule_id": rule, "rule_version": "1", "setup_name": rule,
        "status": status,
        "created_at_utc": known_at, "known_at_utc": known_at,
        "expires_at_utc": known_at, "window_bars": 32,
        "entry": {"price": 100.0, "zone": None},
        "invalidation": {"price": 90.0, "reason": "stop"},
        "targets": [{"price": 120.0, "label": "TP1", "r": 2.0}],
        "rr": 2.0,
        "rationale": {"facts": [], "mechanism": "m", "rule_summary": "r",
                      "invalidation_text": "i"},
        "stats": None, "context": None, "outcome": None,
        "source": source, "rulebook_status": "probation",
        "bar_time": int(datetime.fromisoformat(
            known_at.replace("Z", "+00:00")).timestamp()),
    }
    if strength is not None:
        sig["strength"] = strength
    if r is not None:
        sig["outcome"] = {
            "exit_price": 120.0 if r > 0 else 90.0,
            "exit_at_utc": exit_at, "r": r, "mfe_r": max(r, 0.0),
            "mae_r": min(r, 0.0), "bars_to_target": 4 if r > 0 else None,
            "reason": "tp" if r > 0 else "sl", "gross_r": r + 0.05,
            "cost_r": 0.05, "costs_measured": False,
            "costs_source": "assumption",
        }
    return sig


def _env(tmp_path, monkeypatch, watchlist=("BTCUSD", "EURUSD")):
    monkeypatch.setenv("LD_DESK_JOURNAL", str(tmp_path / "desk_predictions.jsonl"))
    monkeypatch.setenv("LD_DESK_SETTINGS", str(tmp_path / "desk_settings.json"))
    monkeypatch.setenv("LD_DESK_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("LD_DESK_BG", "0")
    monkeypatch.setenv("LD_DESK_NETWORK", "0")
    monkeypatch.setenv("LD_DESK_FORWARD", "0")
    monkeypatch.setenv("LD_DESK_REPLAY", str(tmp_path / "desk_replay.json"))
    monkeypatch.setenv("LD_DESK_REPLAY_JOURNAL", str(tmp_path / "replay_journal.jsonl"))
    monkeypatch.setenv("LD_DESK_FORWARD_STATE", str(tmp_path / "forward.json"))
    monkeypatch.setenv("LD_DESK_FORWARD_DAILY", str(tmp_path / "forward_daily.json"))
    monkeypatch.setenv("LD_PAPER_STATE", str(tmp_path / "paper_state.json"))
    monkeypatch.setenv("LD_AGENT_EVENTS", str(tmp_path / "agent_events.jsonl"))
    monkeypatch.setenv("LD_D1_SIGNALS", str(tmp_path / "d1_signals.json"))
    monkeypatch.setenv("LD_MTF_SIGNALS", str(tmp_path / "mtf_signals.json"))
    monkeypatch.setenv("LD_SIGNALS_LOG", str(tmp_path / "signals_log.json"))
    (tmp_path / "desk_settings.json").write_text(json.dumps({
        "watchlist": list(watchlist), "timeframes": ["15m", "1h", "1d"],
        "alert_channels": ["telegram"], "locale": "ru",
        "risk": {"risk_per_trade_pct": 0.5, "daily_loss_limit_pct": 2.0,
                 "max_open_positions": 3},
    }), encoding="utf-8")
    return tmp_path


def test_backtest_excluded_from_now_risk_and_accuracy_sources(tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch)
    now = datetime.now(timezone.utc)
    now_iso = iso_utc(now)
    old_iso = iso_utc(now.timestamp() - 86400 * 10)
    journal.record_signal(_signal(
        "live_closed", symbol="BTCUSD", source="live", status="closed_tp",
        known_at=iso_utc(now.timestamp() - 1800), exit_at=now_iso, r=1.5))
    journal.record_signal(_signal(
        "bt_closed", symbol="EURUSD", source="backtest", status="closed_tp",
        known_at=old_iso, exit_at=now_iso, r=5.0))
    journal.record_signal(_signal(
        "bt_closed2", symbol="EURUSD", source="backtest", status="closed_sl",
        known_at=iso_utc(now.timestamp() - 86400 * 11), exit_at=now_iso, r=-1.0))
    journal.record_signal(_signal(
        "bt_active", symbol="BTCUSD", source="backtest", status="active",
        known_at=old_iso))
    c = _make_client(__import__("liquidity_desk.desk_app", fromlist=["app"]).app)

    now_body = c.get("/api/desk/now").json()
    assert now_body["summary"]["closed_today"] == 1
    assert now_body["summary"]["today_realized_r"] == pytest.approx(1.5)
    assert now_body["summary"]["active"] == 0
    assert now_body["summary"]["open_risk_r"] == 0.0
    assert all(s["id"] != "bt_active" for s in now_body["active_signals"])
    btc = next(i for i in now_body["instruments"] if i["symbol"] == "BTCUSD")
    assert btc["state"] == "quiet"

    risk = c.get("/api/desk/risk").json()
    assert risk["today"]["realized_r"] == pytest.approx(1.5)
    assert risk["today"]["open_risk_r"] == 0.0
    assert risk["today"]["used_r"] == 0.0
    assert risk["today"]["remaining_daily_r"] == 4.0

    bt = c.get("/api/desk/accuracy?source=backtest").json()
    assert bt["source"] == "backtest"
    assert bt["groups"] and all(g["source"] == "backtest" for g in bt["groups"])
    assert {g["symbol"] for g in bt["groups"]} == {"EURUSD"}
    g = bt["groups"][0]
    assert len(g["avg_r_ci95"]) == 2 and g["avg_r_ci95"][0] <= g["avg_r_ci95"][1]
    assert g["oos_avg_r"] is not None and g["max_dd_r"] <= 0

    fwd = c.get("/api/desk/accuracy?source=forward").json()
    assert fwd["source"] == "forward"
    assert {g["symbol"] for g in fwd["groups"]} == {"BTCUSD"}
    assert all(g["source"] == "forward" for g in fwd["groups"])
    assert c.get("/api/desk/accuracy").json()["source"] == "backtest"
    assert c.get("/api/desk/accuracy?source=nope").status_code == 400

    st = forward.forward_status(period="all", now=now)
    assert st["sample"]["n_signals"] == 1  # backtest не попадает в форвард
    assert all(x["symbol"] != "EURUSD" for x in st["by_rule"])


def test_calendar_closure_flat_bars_and_unified_stale(tmp_path, monkeypatch):
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    cal_path = tmp_path / "calendar.json"
    cal_path.write_text(json.dumps({
        "_meta": {"source": "test fixture", "verified": True},
        "asset_classes": {
            "forex": {"timezone": "UTC",
                      "full_closures": sorted({today, "2026-12-25"})},
            "crypto": {"timezone": "UTC", "full_closures": []},
        },
    }), encoding="utf-8")
    monkeypatch.setenv("LD_MARKET_CALENDAR", str(cal_path))
    _env(tmp_path, monkeypatch)
    step = 900
    end_ts = int(time.time() // step) * step - step
    bars = _bars(80, end_ts=end_ts)
    flat_ts = end_ts + step
    unaligned_ts = end_ts + 1
    bars.append({"time": unaligned_ts, "open": 100.0, "high": 100.5,
                 "low": 99.5, "close": 100.2, "volume": 10.0})
    bars.append({"time": flat_ts, "open": 100.0, "high": 100.0,
                 "low": 100.0, "close": 100.0, "volume": 0.0})
    bars = sorted(bars, key=lambda b: b["time"])
    _write_cache(tmp_path / "cache", "EURUSD", "15m", bars)
    _write_cache(tmp_path / "cache", "BTCUSD", "15m", bars)
    c = _make_client(__import__("liquidity_desk.desk_app", fromlist=["app"]).app)

    health = c.get("/api/desk/health").json()
    now_body = c.get("/api/desk/now").json()
    hs = {s["symbol"]: s for s in health["data"]["sources"]}
    inst = {i["symbol"]: i for i in now_body["instruments"]}
    assert hs["EURUSD"]["market_closed"] is True
    assert hs["BTCUSD"]["market_closed"] is False
    assert inst["EURUSD"]["market_closed"] is True
    assert inst["EURUSD"]["session"] == "Рынок закрыт"
    assert inst["EURUSD"]["kill_zone"] is None
    for sym in ("EURUSD", "BTCUSD"):
        assert hs[sym]["stale"] == inst[sym]["stale"]
        assert abs(hs[sym]["age_sec"] - inst[sym]["data_age_sec"]) <= 2.0

    card = c.get("/api/desk/instruments/EURUSD").json()
    assert card["session"] == "Рынок закрыт"
    assert card["kill_zone"] is None
    times = [b["time"] for b in card["candles"]["bars"]]
    assert iso_utc(flat_ts) not in times
    assert iso_utc(unaligned_ts) not in times
    for b in card["candles"]["bars"]:
        assert not (b["open"] == b["high"] == b["low"] == b["close"])

    # та же календарная проверка напрямую на фиксированной дате
    dt_closed = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
    assert context.market_closed("EURUSD", dt_closed) is True
    assert context.session_label(dt_closed, "EURUSD") == "Рынок закрыт"
    assert context.kill_zone_label("EURUSD", dt_closed) is None
    assert context.market_closed("BTCUSD", dt_closed) is False


def test_backfill_degenerate_filter_and_skip_reasons(monkeypatch):
    assert backfill._degenerate_reason("BTCUSD", 100.0, 99.999, 0.001) \
        == "risk_distance_below_0.05pct"
    from liquidity_desk.core import costs
    monkeypatch.setattr(costs, "cost_r", lambda *a, **k: {"cost_r": 0.6})
    assert "cost_r_above_0.5R" in backfill._degenerate_reason(
        "BTCUSD", 100.0, 99.0, 1.0)

    bars = [{"time": 1000 + i * 900, "open": 100.0, "high": 101.0,
             "low": 99.0, "close": 100.0, "volume": 1.0} for i in range(5)]
    reasons = []
    ev = {"side": 1, "signal_bar": 1, "entry_bar": 2, "stop": 99.999, "tp_r": 2.0}
    assert backfill._m15_signal(ev, bars, "BTCUSD", "orb_m15",
                                reasons=reasons) is None
    assert reasons == ["risk_distance_below_0.05pct"]

    monkeypatch.setattr(backfill, "generate_m15_signals", _fake_gen)
    res = backfill.backfill_signals(
        symbols=["XAUUSD"], rules=("orb_m15",),
        bars_by_key={("XAUUSD", "15m"): bars},
        journal_path=Path("/tmp/never_used_journal.jsonl"), allow_network=False)
    assert res["skipped"]["XAUUSD:15m:skipped_signals"] == {
        "count": 1, "reasons": {"risk_distance_below_0.05pct": 1}}


def _fake_gen(symbol, bars, rules, skip_reasons=None):
    if skip_reasons is not None:
        skip_reasons.append("risk_distance_below_0.05pct")
    return [], 1


def test_forward_next_open_all_rules_late_and_rulebook(monkeypatch):
    step = 900
    end_ts = int(time.time() // step) * step - step
    bars15 = _bars(70, end_ts=end_ts)
    next_open = 222.0
    bars15.append({"time": end_ts + step, "open": next_open, "high": 223.0,
                   "low": 221.0, "close": 222.5, "volume": 50.0})
    now_dt = datetime.fromtimestamp(end_ts + step + 5, tz=timezone.utc)

    def fake_load(symbol, tf="15m", **kw):
        if tf == "15m":
            return {"bars": bars15, "provider": "yahoo", "source": "cache"}
        return {"bars": [], "provider": None, "source": "none"}

    monkeypatch.setattr(context, "load_bars", fake_load)
    monkeypatch.setattr(replay_engine, "bot_signal", lambda rule, rows, sym, tf: {
        "side": "long", "entry": 100.0, "stop": 99.0, "tp_r": 2.0,
        "window_bars": 32,
    })
    sigs = forward._scan_symbol("BTCUSD", now_dt, "fwd_v12")
    rules = {s["rule_id"] for s in sigs}
    assert rules == {"orb_m15", "liquidity_sweep_m15", "bos_fvg_retest_m15",
                     "ema_pullback_m15", "session_extreme_raid",
                     "equal_highs_lows_sweep", "vwap_reclaim"}
    for s in sigs:
        assert s["entry"]["price"] == next_open
        assert s["late"] is False
        assert s["late_sec"] == 5.0
        assert s["targets"][0]["price"] > next_open

    close_ts = end_ts + step
    late_dt = datetime.fromtimestamp(close_ts + step + 1, tz=timezone.utc)
    late_sig = forward._forward_signal(
        "BTCUSD", "15m", "orb_m15", "long", 100.0, 99.0, 102.0, 2.0,
        end_ts, 32, now_dt=late_dt, run_id="fwd_late", facts=[],
        rule_summary="r")
    assert late_sig["late"] is True
    assert late_sig["late_sec"] > 900

    book = rulebook.get_rulebook([])
    ids = {r["id"] for r in book["rules"]}
    assert {"d1_breakout", "orb_m15", "liquidity_sweep_m15",
            "bos_fvg_retest_m15", "ema_pullback_m15",
            "session_extreme_raid", "equal_highs_lows_sweep", "vwap_reclaim",
            "positive_risk_pyramid"} <= ids

    wins = [_signal(f"w{i}", rule="orb_m15", source="backtest", status="closed_tp",
                    known_at=iso_utc(1_700_000_000 + i * 900),
                    exit_at=iso_utc(1_700_000_100 + i * 900), r=2.0)
            for i in range(40)]
    losses = [_signal(f"l{i}", rule="d1_breakout", tf="1d", source="backtest",
                      status="closed_sl",
                      known_at=iso_utc(1_700_000_000 + i * 86400),
                      exit_at=iso_utc(1_700_000_100 + i * 86400), r=-1.0)
              for i in range(40)]
    agg = {r["id"]: r["status"] for r in rulebook.get_rulebook(wins + losses)["rules"]}
    assert agg["orb_m15"] == "active"
    assert agg["d1_breakout"] == "retired"



def test_forward_scans_new_m15_rules_with_real_bot_signal(monkeypatch):
    day0 = int(datetime(2027, 1, 2, 0, 0, tzinfo=timezone.utc).timestamp())
    bars15 = []
    for k in range(40):
        t = day0 - (40 - k) * 900
        bars15.append({"time": t, "open": 100.0, "high": 100.5,
                       "low": 99.5, "close": 100.0, "volume": 100.0})
    for k in range(28):
        hi = 101.0 if k % 2 == 0 else 100.6
        lo = 99.0 if k % 2 == 1 else 99.4
        bars15.append({"time": day0 + k * 900, "open": 100.0, "high": hi,
                       "low": lo, "close": 100.0, "volume": 100.0})
    signal_ts = day0 + 7 * 3600
    bars15.append({"time": signal_ts, "open": 100.2, "high": 101.8,
                   "low": 100.1, "close": 100.6, "volume": 150.0})
    next_open = 100.6
    bars15.append({"time": signal_ts + 900, "open": next_open, "high": 100.7,
                   "low": 98.5, "close": 98.8, "volume": 120.0})
    now_dt = datetime.fromtimestamp(signal_ts + 900 + 5, tz=timezone.utc)

    def fake_load(symbol, tf="15m", **kw):
        if tf == "15m":
            return {"bars": bars15, "provider": "yahoo", "source": "cache"}
        return {"bars": [], "provider": None, "source": "none"}

    monkeypatch.setattr(context, "load_bars", fake_load)
    sigs = forward._scan_symbol("BTCUSD", now_dt, "fwd_new")
    raid = [s for s in sigs if s["rule_id"] == "session_extreme_raid"]
    assert len(raid) == 1
    sig = raid[0]
    assert sig["direction"] == "short" and sig["window_bars"] == 20
    assert sig["entry"]["price"] == next_open
    assert sig["invalidation"]["price"] > 101.8
    assert sig["late"] is False
    assert sig["source"] == "forward"
    assert sig["setup_name"] == "Рейд азиатского экстремума M15"
    assert sig["rationale"]["mechanism"]


def test_trainer_truncates_endpoints_and_hides_last_bar(tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch)
    step = 900
    end_ts = int(time.time() // step) * step - step
    bars = _bars(120, end_ts=end_ts)
    _write_cache(tmp_path / "cache", "BTCUSD", "15m", bars)
    _write_cache(tmp_path / "cache", "BTCUSD", "1d", _bars(60, step=86400, end_ts=end_ts))
    c = _make_client(__import__("liquidity_desk.desk_app", fromlist=["app"]).app)
    r = c.post("/api/desk/replay/sessions",
               json={"symbol": "BTCUSD", "tf": "15m", "warmup_bars": 50})
    assert r.status_code == 201, r.json()
    created = r.json()
    assert "last_bar_utc" not in json.dumps(created)
    sid = created["session"]["id"]
    cursor_iso = created["cursor_bar_utc"]
    cursor_dt = datetime.fromisoformat(cursor_iso.replace("Z", "+00:00"))
    past_iso = iso_utc(cursor_dt - timedelta(hours=1))
    future_iso = iso_utc(cursor_dt + timedelta(hours=1))
    journal.record_signal(_signal("sig_past", symbol="BTCUSD", known_at=past_iso))
    journal.record_signal(_signal("sig_future", symbol="BTCUSD", known_at=future_iso))
    journal.record_signal(_signal("sig_bt", symbol="BTCUSD", source="backtest",
                                  known_at=past_iso, status="closed_tp",
                                  exit_at=past_iso, r=1.0))

    sess = c.get(f"/api/desk/replay/sessions/{sid}").json()
    assert "last_bar_utc" not in json.dumps(sess)
    lst = c.get("/api/desk/replay/sessions").json()
    assert "last_bar_utc" not in json.dumps(lst)

    sigs = c.get("/api/desk/signals?symbol=BTCUSD").json()
    ids = {s["id"] for s in sigs["items"]}
    assert "sig_past" in ids and "sig_future" not in ids
    assert sigs["training"] == {"active": True, "session_id": sid,
                                "cursor_bar_utc": cursor_iso}
    assert c.get("/api/desk/signals/sig_future").status_code == 404

    card = c.get("/api/desk/instruments/BTCUSD").json()
    assert card["training"] == {"active": True, "session_id": sid,
                                "cursor_bar_utc": cursor_iso}
    card_ids = {s["id"] for s in card["signals"]}
    assert "sig_past" in card_ids and "sig_future" not in card_ids
    assert all(b["time"] <= cursor_iso for b in card["candles"]["bars"])

    now_body = c.get("/api/desk/now").json()
    btc = next(i for i in now_body["instruments"] if i["symbol"] == "BTCUSD")
    assert btc["training"] == {"active": True, "session_id": sid,
                               "cursor_bar_utc": cursor_iso}
    assert (btc["last_signal"] or {}).get("id") != "sig_future"
    assert all(s["id"] != "sig_future" for s in now_body["active_signals"])


def test_validation_includes_calibration():
    empty = honesty.build_honesty([])
    assert empty["calibration"] == []
    sigs = []
    for i in range(40):
        strength = 5 if i < 20 else 2
        hit = (i % 2 == 0) if i < 20 else (i % 4 == 0)
        sigs.append(_signal(
            f"cal_{i}", rule="orb_m15", source="backtest",
            status="closed_tp" if hit else "closed_sl",
            known_at=iso_utc(1_700_000_000 + i * 900),
            exit_at=iso_utc(1_700_000_100 + i * 900),
            r=2.0 if hit else -1.0, strength=strength))
    payload = honesty.build_honesty(sigs)
    rows = payload["calibration"]
    assert rows
    for row in rows:
        assert {"bucket", "claimed_strength", "claimed_hit_rate",
                "actual_hit_rate", "n"} <= set(row)
    strong = next(r for r in rows if r["claimed_strength"] == 5.0)
    weak = next(r for r in rows if r["claimed_strength"] == 2.0)
    assert strong["actual_hit_rate"] > weak["actual_hit_rate"]
    assert strong["claimed_hit_rate"] > weak["claimed_hit_rate"]
