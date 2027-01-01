"""Anti-leak тренажёра: обрезанные бары, уровни/зоны/бот без будущего."""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest

from liquidity_desk.desk import replay_engine as replay
from liquidity_desk.desk.models import iso_utc

try:
    from fastapi.testclient import TestClient
except Exception:  # pragma: no cover
    TestClient = None


class _Resp:
    def __init__(self, status_code: int, headers: list, content: bytes):
        self.status_code = status_code
        self.headers = {k.decode().lower(): v.decode() for k, v in headers}
        self.content = content

    def json(self):
        return json.loads(self.content.decode("utf-8"))


class _Client:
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
        return _Resp(result.get("status", 500), result.get("headers", []),
                     b"".join(result.get("body", [])))

    def get(self, path, **kw):
        return self._request("GET", path, headers=kw.get("headers"))

    def post(self, path, json=None, headers=None):
        return self._request("POST", path, json_body=json, headers=headers)


def _make_client(app):
    if TestClient is not None:
        return TestClient(app, base_url="http://127.0.0.1:8000",
                          client=("127.0.0.1", 50000))
    return _Client(app)


def _bars(n=120, step=900, end_ts=None, price=100.0):
    end_ts = end_ts or int(time.time() // step * step) - step
    out = []
    for i in range(n):
        wave = 3.0 * ((i % 7) - 3) / 3.0
        o = price + wave
        c = price + wave + (0.6 if i % 2 else -0.6)
        h = max(o, c) + 0.8
        l = min(o, c) - 0.8
        out.append({"time": end_ts - (n - 1 - i) * step, "open": o,
                    "high": h, "low": l, "close": c, "volume": 100.0 + i})
    return out


def _write_cache(cache_dir: Path, symbol: str, tf: str, bars: list):
    cache_dir.mkdir(parents=True, exist_ok=True)
    payload = {"symbol": symbol, "tf": tf, "provider": "yahoo",
               "fetched_at": time.time(), "bars": bars}
    (cache_dir / f"{symbol}_{tf}.json").write_text(
        json.dumps(payload), encoding="utf-8")


@pytest.fixture
def leak_env(tmp_path, monkeypatch):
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
    (tmp_path / "desk_settings.json").write_text(
        json.dumps({"watchlist": ["BTCUSD"], "timeframes": ["15m", "1d"],
                    "locale": "ru"}), encoding="utf-8")
    bars = _bars(120)
    for i in range(51, 120):
        bars[i].update(open=98765.0, high=98766.0, low=98764.0,
                       close=98765.43, volume=999.0)
    _write_cache(tmp_path / "cache", "BTCUSD", "15m", bars)
    return {"bars": bars}


def _has_big_num(obj, limit=50000.0):
    if isinstance(obj, dict):
        return any(_has_big_num(v, limit) for v in obj.values())
    if isinstance(obj, list):
        return any(_has_big_num(v, limit) for v in obj)
    return isinstance(obj, (int, float)) and not isinstance(obj, bool)         and abs(float(obj)) > limit


def _walk_bars(obj):
    if isinstance(obj, dict):
        if {"time", "open", "high", "low", "close"} <= set(obj):
            yield obj
        for v in obj.values():
            yield from _walk_bars(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk_bars(v)


def test_levels_and_zones_use_only_visible_bars(leak_env):
    bars = leak_env["bars"]
    visible = bars[:51]
    lz_vis = replay.levels_zones(visible)
    lz_full = replay.levels_zones(bars)
    assert lz_vis != lz_full
    assert replay.levels_zones(list(visible)) == lz_vis

    c = _make_client(__import__("liquidity_desk.desk_app", fromlist=["app"]).app)
    created = c.post("/api/desk/replay/sessions",
                     json={"symbol": "BTCUSD", "tf": "15m",
                           "warmup_bars": 50}).json()
    sid = created["session"]["id"]
    assert created["levels"] == lz_vis["levels"]
    assert created["zones"] == lz_vis["zones"]
    assert not _has_big_num(created)
    assert len(created["bars"]) == 51

    got = c.get(f"/api/desk/replay/sessions/{sid}?bars=1").json()
    assert got["levels"] == lz_vis["levels"]
    assert got["zones"] == lz_vis["zones"]
    assert not _has_big_num(got)
    for b in got["bars"]:
        assert b["time"] <= created["cursor_bar_utc"]

    step = c.post(f"/api/desk/replay/sessions/{sid}/step",
                  json={"count": 2}).json()
    lz_after = replay.levels_zones(bars[:53])
    assert step["levels"] == lz_after["levels"]
    assert step["zones"] == lz_after["zones"]
    assert len(step["bars"]) == 2
    for b in step["bars"]:
        assert b["time"] <= step["cursor_bar_utc"]


def test_all_non_reveal_responses_have_no_future_bars(leak_env):
    bars = leak_env["bars"]
    c = _make_client(__import__("liquidity_desk.desk_app", fromlist=["app"]).app)
    created = c.post("/api/desk/replay/sessions",
                     json={"symbol": "BTCUSD", "tf": "15m",
                           "warmup_bars": 50}).json()
    sid = created["session"]["id"]
    responses = [created]
    responses.append(c.get("/api/desk/replay/sessions").json())
    responses.append(c.get(f"/api/desk/replay/sessions/{sid}").json())
    responses.append(c.get(f"/api/desk/replay/sessions/{sid}?bars=1").json())
    responses.append(c.post(f"/api/desk/replay/sessions/{sid}/orders",
                            json={"side": "long", "type": "market",
                                  "stop": 90, "target": 600}).json())
    responses.append(c.post(f"/api/desk/replay/sessions/{sid}/step",
                            json={"count": 1}).json())
    responses.append(c.post(f"/api/desk/replay/sessions/{sid}/finish",
                            json={}).json())
    responses.append(c.get("/api/desk/replay/stats").json())
    responses.append(c.get("/api/desk/replay/journal").json())
    for resp in responses:
        cursor_iso = ((resp.get("cursor_bar_utc")
                       or (resp.get("session") or {}).get("cursor_bar_utc"))
                      if isinstance(resp, dict) else None)
        if cursor_iso:
            for b in _walk_bars(resp):
                assert b["time"] <= cursor_iso
    for early in responses[:4]:
        assert not _has_big_num(early)

    # reveal — единственный ответ с будущими барами
    created2 = c.post("/api/desk/replay/sessions",
                      json={"symbol": "BTCUSD", "tf": "15m",
                            "warmup_bars": 50}).json()
    sid2 = created2["session"]["id"]
    rv = c.post(f"/api/desk/replay/sessions/{sid2}/reveal",
                json={"bars": 2, "confirm": True}).json()
    assert len(rv["future_bars"]) == 2
    assert all(b["close"] == 98765.43 for b in rv["future_bars"])


def test_bot_decisions_do_not_depend_on_future_bars():
    def daily(n=90):
        out = []
        start = 1_700_000_000
        for i in range(n):
            t = start + i * 86400
            if i < 59:
                o, c, h, l = 100.0, 100.0 + (0.5 if i % 2 else -0.5), 101.0, 99.0
            elif i == 59:
                o, c, h, l = 100.0, 130.0, 131.0, 99.0
            elif i == 60:
                o, c, h, l = 130.0, 131.0, 132.0, 129.0
            else:
                o, c, h, l = 131.0, 131.0, 132.0, 130.0
            out.append({"time": t, "open": o, "high": h, "low": l,
                        "close": c, "volume": 100.0 + i})
        return out

    bars_a = daily()
    bars_b = daily()
    for i in range(61, len(bars_b)):
        bars_b[i].update(open=555.0, high=556.0, low=554.0, close=555.0)

    sess_a = replay.create_session("BTCUSD", "1d", bars_a, warmup_bars=50,
                                   bot_rule_id="d1_breakout", seed=3)
    sess_b = replay.create_session("BTCUSD", "1d", bars_b, warmup_bars=50,
                                   bot_rule_id="d1_breakout", seed=3)
    for _ in range(10):
        step_a = replay.step_session(sess_a, bars_a, 1)
        step_b = replay.step_session(sess_b, bars_b, 1)
        assert step_a["bot"]["new_action"] == step_b["bot"]["new_action"]
        assert step_a["stats"] == step_b["stats"]
    assert sess_a["data"]["cursor"] == 60
    assert sess_a["trades"] and sess_b["trades"]
    ta, tb = sess_a["trades"][0], sess_b["trades"][0]
    assert ta["status"] == tb["status"] == "open"
    assert ta["side"] == tb["side"] and ta["stop"] == tb["stop"]
    assert ta["entry_fill"] == tb["entry_fill"] == bars_a[60]["open"]
    # до бар-59 сигналов бота не было (будущий пробой не виден)
    assert ta["created_bar_utc"] == iso_utc(bars_a[59]["time"])
    assert replay.bot_signal("d1_breakout", bars_a[:59], "BTCUSD", "1d") is None
    sig = replay.bot_signal("d1_breakout", bars_a[:60], "BTCUSD", "1d")
    assert sig is not None and sig["side"] == "long"
    assert replay.bot_signal("d1_breakout", bars_a[:60], "BTCUSD", "1d") == sig
