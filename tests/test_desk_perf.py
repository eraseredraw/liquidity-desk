"""Производительность desk_app на большом журнале (~5000 сигналов): кэши и ответы."""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest

from liquidity_desk.desk import journal, ramp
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


def _signal_line(i: int, base_ts: int, *, replay: bool) -> str:
    sym = "BTCUSD" if (replay or i % 2 == 0) else "EURUSD"
    tf = "15m" if (replay or i % 3) else "1d"
    rule = "orb_m15" if i % 2 == 0 else "d1_breakout"
    known_ts = base_ts + i * 900
    closed = i % 5 != 0
    status = ("closed_tp" if i % 2 == 0 else "closed_sl") if closed else "active"
    outcome = None
    if closed:
        r = 1.5 if status == "closed_tp" else -1.0
        outcome = {
            "status": status, "r": r, "r_gross": r + 0.05, "cost_r": 0.05,
            "reason": "tp" if status == "closed_tp" else "sl",
            "exit_at_utc": iso_utc(known_ts + 1800), "exit_price": 101.0,
            "mfe_r": 1.8, "mae_r": -0.3, "bars_to_target": 4,
            "costs_measured": False, "costs_source": "assumption-fallback",
        }
    rec = {
        "id": f"sig_perf_{i:05d}", "symbol": sym, "tf": tf,
        "direction": "long", "rule_id": rule, "rule_version": "1",
        "setup_name": rule, "status": status,
        "created_at_utc": iso_utc(known_ts),
        "known_at_utc": iso_utc(known_ts),
        "expires_at_utc": iso_utc(known_ts + 3600),
        "window_bars": 20,
        "entry": {"price": 100.0, "zone": None},
        "invalidation": {"price": 90.0, "reason": "stop"},
        "targets": [{"price": 110.0, "label": "TP1", "r": 2.0}],
        "rr": 2.0,
        "rationale": {"facts": [], "mechanism": "m", "rule_summary": "r",
                      "invalidation_text": "i"},
        "stats": None, "context": None, "outcome": outcome,
        "source": "backtest" if replay else "live",
        "rulebook_status": "probation", "bar_time": known_ts,
        "event": "created", "recorded_at_utc": iso_utc(known_ts),
    }
    return json.dumps(rec, ensure_ascii=False, sort_keys=True)


def _write_bars(cache_dir: Path, symbol: str, tf: str, n: int = 120):
    cache_dir.mkdir(parents=True, exist_ok=True)
    base = 1_700_000_000 // 900 * 900
    bars = [{"time": base + i * 900, "open": 100.0, "high": 101.0,
             "low": 99.0, "close": 100.0, "volume": 100.0 + i}
            for i in range(n)]
    (cache_dir / f"{symbol}_{tf}.json").write_text(json.dumps({
        "symbol": symbol, "tf": tf, "provider": "yahoo",
        "fetched_at": time.time(), "bars": bars,
    }), encoding="utf-8")


@pytest.fixture
def big_env(tmp_path, monkeypatch):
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
    # не читать реальный var/history в perf-тесте
    from liquidity_desk.data import bar_archive
    from liquidity_desk.desk import hypothesis_data
    monkeypatch.setattr(bar_archive, "ARCHIVE_DIR", tmp_path / "history")
    monkeypatch.setattr(hypothesis_data, "DEFAULT_ARCHIVE_DIR", tmp_path / "history")
    (tmp_path / "desk_settings.json").write_text(json.dumps({
        "watchlist": ["BTCUSD", "EURUSD"], "timeframes": ["15m", "1d"],
        "locale": "ru",
    }), encoding="utf-8")
    _write_bars(tmp_path / "cache", "BTCUSD", "15m")
    base_ts = 1_700_000_000
    lines = []
    for i in range(5000):
        replay = i < 50
        lines.append(_signal_line(i, base_ts, replay=replay))
    journal_path = tmp_path / "desk_predictions.jsonl"
    journal_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert journal_path.stat().st_size > 1_000_000
    return {"tmp": tmp_path, "journal": journal_path}


def _timed(fn):
    t0 = time.perf_counter()
    out = fn()
    return out, time.perf_counter() - t0


def test_large_journal_cached_endpoints_fast_and_correct(big_env):
    c = _make_client(__import__("liquidity_desk.desk_app", fromlist=["app"]).app)
    tmp = big_env["tmp"]

    r1, d1 = _timed(lambda: c.get("/api/desk/signals?limit=20"))
    assert r1.status_code == 200 and r1.json()["total"] == 5000
    assert len(r1.json()["items"]) == 20
    r2, d2 = _timed(lambda: c.get("/api/desk/signals?limit=20"))
    assert r2.status_code == 200 and r2.json()["total"] == 5000
    assert d1 < 5.0 and d2 < 1.0
    filtered = c.get("/api/desk/signals?symbol=EURUSD&status=active").json()
    assert filtered["total"] > 0
    assert all(x["symbol"] == "EURUSD" and x["status"] == "active"
               for x in filtered["items"])
    detail = c.get("/api/desk/signals/sig_perf_00001")
    assert detail.status_code == 200
    assert detail.json()["id"] == "sig_perf_00001"

    acc1, ad1 = _timed(lambda: c.get("/api/desk/accuracy"))
    assert acc1.status_code == 200
    groups1 = acc1.json()["groups"]
    assert groups1 and sum(g["n"] for g in groups1) > 0
    acc2, ad2 = _timed(lambda: c.get("/api/desk/accuracy"))
    assert acc2.json()["groups"] == groups1
    assert ad1 < 3.0 and ad2 < 0.5
    filt = c.get("/api/desk/accuracy?symbol=BTCUSD&tf=15m").json()
    assert filt["groups"]
    assert all(g["symbol"] == "BTCUSD" and g["tf"] == "15m"
               for g in filt["groups"])

    val1, vd1 = _timed(lambda: c.get("/api/desk/validation"))
    assert val1.status_code == 200 and val1.json()["verdict"] in (
        "valid", "caveats", "invalid")
    val2, vd2 = _timed(lambda: c.get("/api/desk/validation"))
    assert val2.status_code == 200 and vd1 < 3.0 and vd2 < 0.5
    assert "честн" not in json.dumps(val2.json(), ensure_ascii=False).lower()

    now1, nd1 = _timed(lambda: c.get("/api/desk/now"))
    assert now1.status_code == 200
    assert len(now1.json()["instruments"]) == 2
    assert len(now1.json()["active_signals"]) > 0
    now2, nd2 = _timed(lambda: c.get("/api/desk/now"))
    assert now2.status_code == 200 and nd1 < 3.0 and nd2 < 1.0

    rb, rbd = _timed(lambda: c.get("/api/desk/rulebook"))
    assert rb.status_code == 200 and rbd < 3.0
    ids = {x["id"] for x in rb.json()["rules"]}
    assert {"d1_breakout", "orb_m15", "positive_risk_pyramid"} <= ids

    # ramp: первый запрос не блокируется тяжёлым replay, затем кэш
    ramp1, rmp1 = _timed(lambda: c.get("/api/desk/ramp"))
    assert ramp1.status_code == 200 and "stats" in ramp1.json()
    assert rmp1 < 3.0
    deadline = time.time() + 5.0
    while time.time() < deadline:
        payload = ramp.ramp_stats_cached()
        if not payload.get("warming") and (tmp / "cache" / "ramp_stats.json").is_file():
            break
        time.sleep(0.05)
    assert not ramp.ramp_stats_cached().get("warming")
    assert (tmp / "cache" / "ramp_stats.json").is_file()
    calls = []
    orig = ramp.ramp_stats_from_signals

    def _spy(*args, **kwargs):
        calls.append(1)
        return orig(*args, **kwargs)

    ramp.ramp_stats_from_signals = _spy
    try:
        ramp2, rmp2 = _timed(lambda: c.get("/api/desk/ramp"))
        ramp3, rmp3 = _timed(lambda: c.get("/api/desk/ramp"))
    finally:
        ramp.ramp_stats_from_signals = orig
    assert ramp2.status_code == 200 and ramp3.status_code == 200
    assert "stats" in ramp2.json() and not ramp2.json()["stats"].get("warming")
    assert calls == []
    assert rmp2 < 0.5 and rmp3 < 0.5

    opt1, od1 = _timed(lambda: c.get("/api/desk/replay/options"))
    assert opt1.status_code == 200
    av = {(a["symbol"], a["tf"]) for a in opt1.json()["availability"]}
    assert ("BTCUSD", "15m") in av
    opt2, od2 = _timed(lambda: c.get("/api/desk/replay/options"))
    assert opt2.status_code == 200 and od1 < 5.0 and od2 < 0.5

    fwd1, fd1 = _timed(lambda: c.get("/api/desk/forward"))
    assert fwd1.status_code == 200 and fd1 < 2.0
    fwd2, fd2 = _timed(lambda: c.get("/api/desk/forward"))
    assert fwd2.status_code == 200 and fd2 < 0.5

    for name in ("analytics_accuracy.json", "analytics_rulebook.json",
                 "analytics_validation.json", "analytics_replay_options.json",
                 "ramp_stats.json"):
        assert (tmp / "cache" / name).is_file(), name

    # индекс журнала обновляется после записи
    journal.record_signal({
        "id": "sig_perf_new", "symbol": "BTCUSD", "tf": "15m",
        "direction": "long", "rule_id": "orb_m15", "rule_version": "1",
        "status": "active", "known_at_utc": iso_utc(1_800_000_000),
        "created_at_utc": iso_utc(1_800_000_000), "source": "live",
    }, now=1_800_000_000)
    after = c.get("/api/desk/signals?limit=1").json()
    assert after["total"] == 5001
    assert after["items"][0]["id"] == "sig_perf_new"
