"""Форвард: тик, late-флаг, дневной отчёт, статус и API."""
from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from liquidity_desk.desk import forward, journal
from liquidity_desk.desk.models import iso_utc, parse_iso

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


def _daily_bars():
    start = int(datetime(2026, 10, 3, tzinfo=timezone.utc).timestamp())
    out = []
    for i in range(90):
        t = start + i * 86400
        if i < 89:
            o, c, h, l = 100.0, 100.0 + (0.5 if i % 2 else -0.5), 101.0, 99.0
        else:
            o, c, h, l = 100.0, 130.0, 131.0, 99.0
        out.append({"time": t, "open": o, "high": h, "low": l, "close": c,
                    "volume": 100.0 + i})
    return out


def _write_daily(cache_dir: Path):
    cache_dir.mkdir(parents=True, exist_ok=True)
    payload = {"symbol": "BTCUSD", "tf": "1d", "provider": "yahoo",
               "fetched_at": time.time(), "bars": _daily_bars()}
    (cache_dir / "BTCUSD_1d.json").write_text(json.dumps(payload),
                                              encoding="utf-8")


@pytest.fixture
def forward_env(tmp_path, monkeypatch):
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
    monkeypatch.setenv("LD_DESK_FORWARD_INTERVAL_SEC", "60")
    monkeypatch.setenv("LD_DESK_FORWARD_SYMBOLS", "BTCUSD")
    monkeypatch.setenv("LD_PAPER_STATE", str(tmp_path / "paper_state.json"))
    monkeypatch.setenv("LD_AGENT_EVENTS", str(tmp_path / "agent_events.jsonl"))
    monkeypatch.setenv("LD_D1_SIGNALS", str(tmp_path / "d1_signals.json"))
    monkeypatch.setenv("LD_MTF_SIGNALS", str(tmp_path / "mtf_signals.json"))
    monkeypatch.setenv("LD_SIGNALS_LOG", str(tmp_path / "signals_log.json"))
    (tmp_path / "desk_settings.json").write_text(
        json.dumps({"watchlist": ["BTCUSD"], "timeframes": ["15m", "1d"],
                    "locale": "ru"}), encoding="utf-8")
    _write_daily(tmp_path / "cache")
    return {"tmp": tmp_path}


def _make_signal(sid, *, r, late, rule_id="d1_breakout", symbol="BTCUSD",
                 known_at, exit_at, status="closed_tp", reason="tp"):
    return {
        "id": sid, "symbol": symbol, "tf": "1d", "direction": "long",
        "rule_id": rule_id, "rule_version": "1", "setup_name": "D1 Donchian-20",
        "status": status, "created_at_utc": known_at,
        "known_at_utc": known_at, "expires_at_utc": known_at,
        "window_bars": 20, "entry": {"price": 130.0, "zone": None},
        "invalidation": {"price": 120.0, "reason": "стоп"},
        "targets": [{"price": 150.0, "label": "TP1", "r": 2.0}], "rr": 2.0,
        "rationale": {"facts": [], "mechanism": "m", "rule_summary": "r",
                      "invalidation_text": "i"},
        "stats": None, "context": None, "source": "forward",
        "rulebook_status": "probation", "bar_time": 1798675200,
        "forward_run_id": "fwd_test", "detected_at_utc": known_at,
        "late": late,
        "outcome": {
            "status": status, "r": r, "r_gross": r + 0.05, "cost_r": 0.05,
            "reason": reason, "exit_at_utc": exit_at, "exit_price": 150.0,
            "mfe_r": 2.0, "mae_r": -0.2, "bars_to_target": 5,
            "costs_measured": False, "costs_source": "assumption-fallback",
        },
    }


def test_forward_status_n0_is_honest_and_api(forward_env):
    now = datetime(2027, 1, 1, 6, 0, tzinfo=timezone.utc)
    st = forward.forward_status(period="30d", now=now)
    assert st["server_time_utc"] == iso_utc(now)
    assert st["summary"]["n"] == 0
    assert st["summary"]["hit_rate"] is None
    assert st["summary"]["avg_r"] is None
    assert st["summary"]["sum_r"] is None
    assert st["summary"]["max_dd_r"] is None
    assert st["summary"]["costs_measured"] is False
    assert st["preliminary"] is True
    assert st["status"]["alive"] is False
    assert st["status"]["last_tick_utc"] is None
    assert st["sample"]["n_signals"] == 0
    assert st["sample"]["started_at_utc"] is None
    assert st["sample"]["days"] == 0
    assert st["by_rule"] == []
    assert st["open_positions"] == []
    assert st["equity_curve"]["points"] == []
    assert st["daily_reports"] == []
    assert any("Сигналов ещё нет" in c for c in st["caveats"])

    c = _make_client(__import__("liquidity_desk.desk_app", fromlist=["app"]).app)
    r = c.get("/api/desk/forward")
    assert r.status_code == 200
    body = r.json()
    assert body["summary"]["n"] == 0
    assert body["summary"]["hit_rate"] is None
    assert any("Сигналов ещё нет" in x for x in body["caveats"])
    assert c.get("/api/desk/forward?period=1y").status_code == 400


def test_tick_creates_signal_idempotent_and_daily_report(forward_env):
    now = datetime(2027, 1, 1, 6, 0, tzinfo=timezone.utc)
    res = forward.tick(now=now, allow_network=False, symbols=["BTCUSD"])
    assert res["scanned"] == 1
    assert res["created"] >= 1
    assert res["errors"] == []
    assert res["report_date"] == "2026-12-31"
    assert not forward.lock_path().exists()

    sigs = [s for s in journal.load_signals() if s.get("source") == "forward"]
    assert len(sigs) == res["created"]
    d1 = [s for s in sigs if s.get("rule_id") == "d1_breakout"]
    assert len(d1) == 1
    sig = d1[0]
    last_bar = _daily_bars()[-1]
    assert sig["late"] is False  # запись через 6ч после закрытия D1-бара <= tf=24ч
    assert sig["known_at_utc"] == iso_utc(last_bar["time"] + 86400 + 5)
    assert sig["detected_at_utc"] == iso_utc(now)
    assert sig["forward_run_id"].startswith("fwd_")
    assert sig["snapshot_hash"].startswith("sha256:")
    assert sig["tf"] == "1d" and sig["symbol"] == "BTCUSD"
    assert sig["status"] not in ("closed_tp", "closed_sl")
    assert sig["source"] == "forward"

    rep = forward.get_report("2026-12-31")
    assert rep is not None
    assert rep["date_utc"] == "2026-12-31"
    assert rep["msk_date"] == "2026-12-31"
    assert rep["signals_created"] == 0  # known_at сигнала 2027-01-01
    assert rep["by_rule"] == {}
    assert rep["late"] == 0
    assert rep["costs_measured"] is False
    assert "generated_at_utc" in rep

    res2 = forward.tick(now=now, allow_network=False, symbols=["BTCUSD"])
    assert res2["created"] == 0
    assert res2["report_date"] is None
    assert res2["errors"] == []
    sigs2 = [s for s in journal.load_signals() if s.get("source") == "forward"]
    assert len(sigs2) == len(sigs)
    state = forward.load_state()
    assert state["runs"] == 2
    assert state["started_at_utc"] == iso_utc(now)
    assert state["last_tick_utc"] == iso_utc(now)
    assert state["signals_total"] == len(sigs)

    # файловая блокировка: второй процесс пропускает тик
    forward.lock_path().parent.mkdir(parents=True, exist_ok=True)
    forward.lock_path().write_text("999999", encoding="utf-8")
    try:
        locked = forward.tick(now=now, allow_network=False, symbols=["BTCUSD"])
        assert locked.get("skipped") == "locked"
        assert locked["created"] == 0
    finally:
        forward.lock_path().unlink(missing_ok=True)

    st = forward.forward_status(period="all", now=now)
    assert st["status"]["alive"] is True
    assert st["status"]["last_tick_utc"] == iso_utc(now)
    assert st["status"]["age_sec"] == 0.0
    assert st["status"]["next_tick_utc"] == iso_utc(now.timestamp() + 60)
    assert st["status"]["runs_today"] == 2
    assert st["sample"]["started_at_utc"] == iso_utc(now)
    assert st["sample"]["n_signals"] == len(sigs)
    assert st["sample"]["n_late"] == 0
    assert st["sample"]["n_open"] == len(sigs)
    assert st["sample"]["n_closed"] == 0
    st_all = forward.forward_status(period="all", now=now, include_late=True)
    assert st_all["sample"]["n_open"] == len(sigs)
    assert st["daily_reports"][0]["date_utc"] == "2026-12-31"


def test_tick_skips_late_and_stale_signals(forward_env, monkeypatch):
    now = datetime(2027, 1, 5, 6, 0, tzinfo=timezone.utc)
    captured = []
    monkeypatch.setattr(
        forward.notify_mod, "process_signals",
        lambda signals, state, *, now=None: captured.append(
            [s.get("id") for s in signals if s.get("source") != "backtest"]
        ) or {"sent": 0, "dry_run": 0, "closed": 0, "failed": 0, "skipped": 0})
    res = forward.tick(now=now, allow_network=False, symbols=["BTCUSD"])
    assert res["created"] == 0
    assert res["skipped_reasons"].get("late_skip", 0) >= 1
    assert res["errors"] == []
    sigs = [s for s in journal.load_signals() if s.get("source") == "forward"]
    assert sigs == []
    assert captured == [[]]
    assert res["alerts"]["sent"] == 0
    st = forward.forward_status(period="all", now=now)
    assert st["sample"]["n_signals"] == 0
    assert st["sample"]["n_late"] == 0
    assert st["summary"]["n"] == 0


def _orb_15m_bars():
    start = int(datetime(2026, 11, 30, 16, 0, tzinfo=timezone.utc).timestamp())
    bars = [{"time": start + i * 900, "open": 100.0, "high": 100.4,
             "low": 99.6, "close": 100.0, "volume": 100.0} for i in range(60)]
    bars.append({"time": start + 60 * 900, "open": 100.0, "high": 100.8,
                 "low": 99.4, "close": 100.2, "volume": 100.0})
    bars.append({"time": start + 61 * 900, "open": 100.2, "high": 101.6,
                 "low": 100.1, "close": 101.4, "volume": 100.0})
    bars.append({"time": start + 62 * 900, "open": 101.4, "high": 101.6,
                 "low": 101.2, "close": 101.5, "volume": 100.0})
    return bars
