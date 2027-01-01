"""API тренажёра /api/desk/replay/* (TestClient или ASGI-fallback)."""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest

from liquidity_desk.desk.models import iso_utc

try:
    from fastapi.testclient import TestClient
except Exception:  # pragma: no cover
    TestClient = None


class _FallbackResponse:
    def __init__(self, status_code: int, headers: list, content: bytes):
        self.status_code = status_code
        self.headers = {k.decode().lower(): v.decode() for k, v in headers}
        self.content = content

    def json(self):
        return json.loads(self.content.decode("utf-8"))

    @property
    def text(self):
        return self.content.decode("utf-8")


class _FallbackClient:
    def __init__(self, app):
        self.app = app

    def _request(self, method, path, json_body=None, headers=None):
        body = b"" if json_body is None else json.dumps(json_body).encode("utf-8")
        path_only, _, query = path.partition("?")
        hdrs = [(b"host", b"127.0.0.1:8000"),
                (b"content-type", b"application/json")]
        for k, v in (headers or {}).items():
            hdrs.append((k.lower().encode(), str(v).encode()))
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": method, "scheme": "http", "path": path_only,
            "raw_path": path_only.encode(), "query_string": query.encode(),
            "headers": hdrs, "client": ("127.0.0.1", 50000),
            "server": ("127.0.0.1", 8000), "root_path": "",
        }
        result = {}

        async def run():
            sent = False

            async def receive():
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return {"type": "http.disconnect"}

            async def send(msg):
                if msg["type"] == "http.response.start":
                    result["status"] = msg["status"]
                    result["headers"] = msg.get("headers", [])
                elif msg["type"] == "http.response.body":
                    result.setdefault("body", []).append(msg.get("body", b""))

            await self.app(scope, receive, send)

        asyncio.run(run())
        return _FallbackResponse(result.get("status", 500), result.get("headers", []),
                                 b"".join(result.get("body", [])))

    def get(self, path, **kw):
        return self._request("GET", path, headers=kw.get("headers"))

    def post(self, path, json=None, headers=None):
        return self._request("POST", path, json_body=json, headers=headers)

    def delete(self, path, headers=None):
        return self._request("DELETE", path, headers=headers)


def _make_client(app):
    if TestClient is not None:
        return TestClient(app, base_url="http://127.0.0.1:8000",
                          client=("127.0.0.1", 50000))
    return _FallbackClient(app)


def make_bars(n=120, step=900, end_ts=None, price=100.0):
    end_ts = end_ts or int(time.time() // step * step) - step
    out = []
    for i in range(n):
        out.append({"time": end_ts - (n - 1 - i) * step,
                    "open": price, "high": price + 1.0, "low": price - 1.0,
                    "close": price, "volume": 100.0 + i})
    return out


def write_cache(cache_dir: Path, symbol: str, tf: str, bars: list):
    cache_dir.mkdir(parents=True, exist_ok=True)
    payload = {"symbol": symbol, "tf": tf, "provider": "yahoo",
               "fetched_at": time.time(), "bars": bars}
    (cache_dir / f"{symbol}_{tf}.json").write_text(
        json.dumps(payload), encoding="utf-8")


@pytest.fixture
def replay_env(tmp_path, monkeypatch):
    monkeypatch.setenv("LD_DESK_JOURNAL", str(tmp_path / "desk_predictions.jsonl"))
    monkeypatch.setenv("LD_DESK_SETTINGS", str(tmp_path / "desk_settings.json"))
    monkeypatch.setenv("LD_DESK_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("LD_DESK_BG", "0")
    monkeypatch.setenv("LD_DESK_FORWARD", "0")
    monkeypatch.setenv("LD_DESK_NETWORK", "0")
    monkeypatch.setenv("LD_DESK_REPLAY", str(tmp_path / "desk_replay.json"))
    monkeypatch.setenv("LD_DESK_REPLAY_JOURNAL", str(tmp_path / "replay_journal.jsonl"))
    monkeypatch.setenv("LD_DESK_FORWARD_STATE", str(tmp_path / "forward.json"))
    monkeypatch.setenv("LD_DESK_FORWARD_DAILY", str(tmp_path / "forward_daily.json"))
    monkeypatch.setenv("LD_PAPER_STATE", str(tmp_path / "paper_state.json"))
    monkeypatch.setenv("LD_AGENT_EVENTS", str(tmp_path / "agent_events.jsonl"))
    monkeypatch.setenv("LD_D1_SIGNALS", str(tmp_path / "d1_signals.json"))
    monkeypatch.setenv("LD_MTF_SIGNALS", str(tmp_path / "mtf_signals.json"))
    monkeypatch.setenv("LD_SIGNALS_LOG", str(tmp_path / "signals_log.json"))
    settings = {
        "watchlist": ["BTCUSD", "EURUSD"],
        "timeframes": ["15m", "1h", "1d"],
        "alert_channels": ["telegram"], "locale": "ru",
        "risk": {"risk_per_trade_pct": 0.5, "daily_loss_limit_pct": 2.0,
                 "max_open_positions": 3},
    }
    (tmp_path / "desk_settings.json").write_text(
        json.dumps(settings), encoding="utf-8")
    bars = make_bars(120)
    write_cache(tmp_path / "cache", "BTCUSD", "15m", bars)
    write_cache(tmp_path / "cache", "BTCUSD", "1d", make_bars(80, step=86400))
    write_cache(tmp_path / "cache", "EURUSD", "15m", make_bars(60))
    return {"tmp": tmp_path, "bars": bars}


def _client():
    from liquidity_desk import desk_app
    return _make_client(desk_app.app)


def test_replay_options(replay_env):
    c = _client()
    r = c.get("/api/desk/replay/options")
    assert r.status_code == 200
    body = r.json()
    assert body["server_time_utc"].endswith("Z")
    assert body["timeframes"] == ["15m", "1h", "4h", "1d"]
    assert any(s["symbol"] == "BTCUSD" for s in body["symbols"])
    av = {(a["symbol"], a["tf"]): a for a in body["availability"]}
    assert av[("BTCUSD", "15m")]["bars"] == 120
    assert av[("BTCUSD", "15m")]["source"] == "cache"
    assert av[("BTCUSD", "15m")]["from_utc"].endswith("Z")
    rules = {x["id"]: x for x in body["rules"]}
    assert set(rules) == {"orb_m15", "liquidity_sweep_m15",
                          "bos_fvg_retest_m15", "ema_pullback_m15",
                          "session_extreme_raid", "equal_highs_lows_sweep",
                          "vwap_reclaim", "d1_breakout"}
    assert rules["orb_m15"]["tf"] == ["15m"]
    assert rules["d1_breakout"]["tf"] == ["1d"]
    assert rules["orb_m15"]["status"] in ("probation", "active", "retired")
    assert body["defaults"]["warmup_bars"] == 200
    assert body["defaults"]["min_warmup_bars"] == 50
    assert body["defaults"]["cost_r_assumption"] == 0.05


def test_create_session_validation_and_visible_bars(replay_env):
    c = _client()
    r = c.post("/api/desk/replay/sessions",
               json={"symbol": "BTCUSD", "tf": "15m", "warmup_bars": 50,
                     "random_start": True, "seed": 11})
    assert r.status_code == 201
    body = r.json()
    sess = body["session"]
    sid = sess["id"]
    cur = body["cursor"]
    assert 50 <= cur <= 99
    assert body["cursor_bar_utc"] == iso_utc(replay_env["bars"][cur]["time"])
    assert len(body["bars"]) == cur + 1
    assert body["bars"][-1]["time"] == iso_utc(replay_env["bars"][cur]["time"])
    assert body["can_step"] is True
    assert body["seed"] == 11
    assert sess["settings"]["bot_seed"] == 11
    assert sess["data"]["bars_total"] == 120
    assert "bars" not in sess
    assert "levels" in body and "zones" in body
    assert body["server_time_utc"].endswith("Z")
    cursor_iso = body["cursor_bar_utc"]
    for bar in body["bars"]:
        assert bar["time"] <= cursor_iso

    bad = c.post("/api/desk/replay/sessions", json={"symbol": "NOPE", "tf": "15m"})
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "bad_request"
    bad = c.post("/api/desk/replay/sessions", json={"symbol": "BTCUSD", "tf": "5m"})
    assert bad.status_code == 400
    bad = c.post("/api/desk/replay/sessions",
                 json={"symbol": "EURUSD", "tf": "15m", "warmup_bars": 50})
    assert bad.status_code == 422
    err = bad.json()["error"]
    assert err["code"] == "insufficient_history"
    assert "Доступно 60 баров" in err["message"]

    lst = c.get("/api/desk/replay/sessions").json()
    assert lst["active_session_id"] == sid
    assert any(it["id"] == sid for it in lst["items"])
    assert lst["items"][0]["bars_total"] == 120

    got = c.get(f"/api/desk/replay/sessions/{sid}").json()
    assert got["bars"] is None
    assert got["cursor"] == cur
    assert got["session"]["settings"]["risk_pct"] == 0.5
    got_bars = c.get(f"/api/desk/replay/sessions/{sid}?bars=1").json()
    assert len(got_bars["bars"]) == cur + 1
    assert c.get("/api/desk/replay/sessions/rps_missing").status_code == 404


def test_step_orders_modify_reveal_and_persistence(replay_env):
    c = _client()
    sid = c.post("/api/desk/replay/sessions",
                 json={"symbol": "BTCUSD", "tf": "15m", "warmup_bars": 50}
                 ).json()["session"]["id"]
    bars = replay_env["bars"]

    step = c.post(f"/api/desk/replay/sessions/{sid}/step",
                  json={"count": 2, "expected_cursor": 50})
    assert step.status_code == 200
    st = step.json()
    assert st["cursor"] == 52
    assert len(st["bars"]) == 2
    assert st["bars"][-1]["time"] == iso_utc(bars[52]["time"])
    assert st["can_step"] is True
    conflict = c.post(f"/api/desk/replay/sessions/{sid}/step",
                      json={"count": 1, "expected_cursor": 50})
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "cursor_conflict"
    assert c.post(f"/api/desk/replay/sessions/{sid}/step",
                  json={"count": 0}).status_code == 400
    assert c.post(f"/api/desk/replay/sessions/{sid}/step",
                  json={"count": 11}).status_code == 400

    order = c.post(f"/api/desk/replay/sessions/{sid}/orders",
                   json={"side": "long", "type": "market", "stop": 90,
                         "target": 120})
    assert order.status_code == 200
    tr = order.json()["trade"]
    tid = tr["id"]
    assert tr["status"] == "pending"
    assert order.json()["positions"]

    step2 = c.post(f"/api/desk/replay/sessions/{sid}/step", json={"count": 1}).json()
    assert step2["fills"][0]["price"] == bars[53]["open"]
    assert step2["positions"][0]["entry_fill"] == bars[53]["open"]

    be = c.post(f"/api/desk/replay/sessions/{sid}/trades/{tid}/modify",
                json={"action": "be"})
    assert be.status_code == 409
    assert be.json()["error"]["code"] == "be_not_available"
    assert be.json()["error"]["message"] == "БУ доступен после +1R"

    bad = c.post(f"/api/desk/replay/sessions/{sid}/orders",
                 json={"side": "long", "type": "market", "stop": 110,
                       "target": 120})
    assert bad.status_code == 400

    close = c.post(f"/api/desk/replay/sessions/{sid}/trades/{tid}/modify",
                   json={"action": "close"})
    assert close.status_code == 200
    assert close.json()["trade"]["status"] == "closed"
    assert close.json()["trade"]["close_reason"] == "manual"
    missing = c.post(f"/api/desk/replay/sessions/{sid}/trades/trd_999/modify",
                     json={"action": "close"})
    assert missing.status_code == 404

    limit = c.post(f"/api/desk/replay/sessions/{sid}/orders",
                   json={"side": "long", "type": "limit", "entry": 90,
                         "stop": 80, "target": 110, "expires_bars": 5}).json()
    lid = limit["trade"]["id"]
    cancel = c.post(f"/api/desk/replay/sessions/{sid}/trades/{lid}/modify",
                    json={"action": "cancel"})
    assert cancel.status_code == 200
    assert cancel.json()["trade"]["status"] == "cancelled"

    # персистентность: store читается с диска, курсор сохранён
    from liquidity_desk.desk import replay_store
    saved = replay_store.get_session(sid)
    assert saved["data"]["cursor"] == 53
    assert saved["trades"][0]["status"] == "closed"

    stats_clean = c.get("/api/desk/replay/stats?include_peeked=false").json()
    assert stats_clean["user"]["trades"] == 1
    assert stats_clean["user"]["preliminary"] is True
    assert stats_clean["sessions"]["total"] == 1
    assert stats_clean["sessions"]["clean"] == 1

    reveal = c.post(f"/api/desk/replay/sessions/{sid}/reveal",
                    json={"bars": 3, "confirm": True})
    assert reveal.status_code == 200
    rv = reveal.json()
    assert len(rv["future_bars"]) == 3
    assert rv["future_bars"][0]["time"] == iso_utc(bars[54]["time"])
    assert rv["peeked"] is True
    assert rv["banner"].startswith("Будущее раскрыто")
    assert rv["session"]["status"] == "finished"

    assert c.post(f"/api/desk/replay/sessions/{sid}/orders",
                  json={"side": "long", "type": "market", "stop": 90,
                        "target": 120}).status_code == 409
    assert c.post(f"/api/desk/replay/sessions/{sid}/step",
                  json={"count": 1}).status_code == 409

    stats_clean2 = c.get("/api/desk/replay/stats?include_peeked=false").json()
    assert stats_clean2["user"]["trades"] == 0
    assert stats_clean2["sessions"]["peeked"] == 1
    assert stats_clean2["sessions"]["clean"] == 0
    stats_all = c.get("/api/desk/replay/stats?include_peeked=true").json()
    assert stats_all["user"]["trades"] == 1
    assert stats_all["period"] == "30d"
    assert any("Тренировка" in x for x in stats_all["caveats"])
    assert c.get("/api/desk/replay/stats?period=1y").status_code == 400

    journal = c.get("/api/desk/replay/journal?clean=true").json()
    assert journal["total"] == 0
    journal_all = c.get("/api/desk/replay/journal").json()
    assert journal_all["total"] == 1
    item = journal_all["items"][0]
    assert item["session_id"] == sid and item["peeked"] is True
    assert item["symbol"] == "BTCUSD" and item["tf"] == "15m"
    assert c.get("/api/desk/replay/journal?source=bad").status_code == 400


def test_reveal_requires_flat_and_finish_and_delete(replay_env):
    c = _client()
    sid = c.post("/api/desk/replay/sessions",
                 json={"symbol": "BTCUSD", "tf": "15m", "warmup_bars": 50}
                 ).json()["session"]["id"]
    c.post(f"/api/desk/replay/sessions/{sid}/orders",
           json={"side": "long", "type": "market", "stop": 90, "target": 120})
    r = c.post(f"/api/desk/replay/sessions/{sid}/reveal",
               json={"bars": "all", "confirm": True})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "position_open"

    fin = c.post(f"/api/desk/replay/sessions/{sid}/finish", json={})
    assert fin.status_code == 200
    fb = fin.json()
    assert fb["session_status"] == "finished"
    assert "Сессия завершена" in fb["summary_text"]
    assert fb["session"]["status"] == "finished"

    d = c.delete(f"/api/desk/replay/sessions/{sid}")
    assert d.status_code == 200
    assert d.json()["deleted"] is True
    assert c.delete(f"/api/desk/replay/sessions/{sid}").status_code == 404
    assert c.get("/api/desk/replay/sessions").json()["active_session_id"] is None


def test_origin_protection_and_now_session_short(replay_env):
    c = _client()
    r = c.post("/api/desk/replay/sessions",
               json={"symbol": "BTCUSD", "tf": "15m", "warmup_bars": 50},
               headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "forbidden"
    ok = c.post("/api/desk/replay/sessions",
                json={"symbol": "BTCUSD", "tf": "15m", "warmup_bars": 50},
                headers={"Origin": "http://127.0.0.1:8000"})
    assert ok.status_code == 201

    now = c.get("/api/desk/now").json()
    assert now["instruments"]
    for inst in now["instruments"]:
        assert inst["session"] != "(False, None)"
        assert "(" not in str(inst.get("kill_zone") or "")
        assert inst.get("session_label")
        assert inst["session"] in ("Азия", "Лондон", "Нью-Йорк",
                                   "Тихий океан", "24/7", "—",
                                   "Рынок закрыт")
