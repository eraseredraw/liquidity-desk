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
    now = datetime(2027, 1, 2, 6, 0, tzinfo=timezone.utc)
    res = forward.tick(now=now, allow_network=False, symbols=["BTCUSD"])
    assert res["scanned"] == 1
    assert res["created"] >= 1
    assert res["errors"] == []
    assert res["report_date"] == "2027-01-01"
    assert not forward.lock_path().exists()

    sigs = [s for s in journal.load_signals() if s.get("source") == "forward"]
    assert len(sigs) == res["created"]
    d1 = [s for s in sigs if s.get("rule_id") == "d1_breakout"]
    assert len(d1) == 1
    sig = d1[0]
    last_bar = _daily_bars()[-1]
    assert sig["late"] is True  # запись через 30ч после закрытия D1-бара > tf=24ч
    assert sig["known_at_utc"] == iso_utc(last_bar["time"] + 86400 + 5)
    assert sig["detected_at_utc"] == iso_utc(now)
    assert sig["forward_run_id"].startswith("fwd_")
    assert sig["snapshot_hash"].startswith("sha256:")
    assert sig["tf"] == "1d" and sig["symbol"] == "BTCUSD"
    assert sig["status"] not in ("closed_tp", "closed_sl")
    assert sig["source"] == "forward"

    rep = forward.get_report("2027-01-01")
    assert rep is not None
    assert rep["date_utc"] == "2027-01-01"
    assert rep["msk_date"] == "2027-01-01"
    assert rep["signals_created"] == len(sigs)
    assert rep["by_rule"].get("d1_breakout") == 1
    assert rep["late"] == 1  # D1-сигнал записан позже tf после закрытия бара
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
    # запись через 30ч после закрытия D1-бара: late, в живую выборку не входит
    assert st["sample"]["n_late"] == len(sigs)
    assert st["sample"]["n_open"] == 0
    assert st["sample"]["n_closed"] == 0
    st_all = forward.forward_status(period="all", now=now, include_late=True)
    assert st_all["sample"]["n_open"] == len(sigs)
    assert st["daily_reports"][0]["date_utc"] == "2027-01-01"


def test_tick_marks_late_signals(forward_env):
    now = datetime(2027, 1, 5, 6, 0, tzinfo=timezone.utc)
    res = forward.tick(now=now, allow_network=False, symbols=["BTCUSD"])
    assert res["created"] >= 1
    sigs = [s for s in journal.load_signals() if s.get("source") == "forward"]
    assert sigs and all(s["late"] is True for s in sigs)
    st = forward.forward_status(period="all", now=now)
    assert st["sample"]["n_late"] == len(sigs)
    assert st["sample"]["n_live"] == 0
    assert st["sample"]["n_signals"] == len(sigs)
    assert st["summary"]["n"] == 0
    assert any("не входят в живую выборку" in c for c in st["caveats"])
    st2 = forward.forward_status(period="all", now=now, include_late=True)
    assert any("включены в выборку" in c for c in st2["caveats"])


def test_forward_status_live_vs_late_closed_and_filters(forward_env):
    now = datetime(2027, 1, 10, 12, 0, tzinfo=timezone.utc)
    t1 = iso_utc(now.timestamp() - 2 * 86400)
    t2 = iso_utc(now.timestamp() - 2 * 86400 + 3600)
    exit1 = iso_utc(now.timestamp() - 86400)
    live_sig = _make_signal("sig_live_1", r=1.0, late=False,
                            known_at=t1, exit_at=exit1)
    late_sig = _make_signal("sig_late_1", r=-0.5, late=True,
                            known_at=t2, exit_at=exit1,
                            status="closed_sl", reason="sl")
    journal.record_signal(live_sig, now=now)
    journal.record_signal(late_sig, now=now)

    st = forward.forward_status(period="all", now=now)
    assert st["summary"]["n"] == 1
    assert st["summary"]["hit_rate"] == 1.0
    assert st["summary"]["avg_r"] == 1.0
    assert st["summary"]["sum_r"] == 1.0
    assert st["summary"]["max_losing_streak"] == 0
    assert st["sample"]["n_live"] == 1
    assert st["sample"]["n_late"] == 1
    assert st["sample"]["n_closed"] == 1
    assert len(st["by_rule"]) == 1
    assert st["by_rule"][0]["n"] == 1
    assert st["by_rule"][0]["verdict"] == "insufficient"
    assert len(st["equity_curve"]["points"]) == 1
    assert st["equity_curve"]["points"][0]["cum_r"] == 1.0
    assert st["equity_curve"]["points"][0]["signal_id"] == "sig_live_1"
    assert any("1 сигналов записаны с опозданием" in c for c in st["caveats"])

    st_all = forward.forward_status(period="all", now=now, include_late=True)
    assert st_all["summary"]["n"] == 2
    assert st_all["summary"]["avg_r"] == pytest.approx(0.25)
    assert st_all["summary"]["sum_r"] == pytest.approx(0.5)
    assert st_all["sample"]["n_closed"] == 2

    assert forward.forward_status(period="all", now=now,
                                  symbol="EURUSD")["summary"]["n"] == 0
    assert forward.forward_status(period="all", now=now,
                                  rule_id="orb_m15")["summary"]["n"] == 0
    assert forward.forward_status(period="all", now=now,
                                  symbol="BTCUSD",
                                  rule_id="d1_breakout")["summary"]["n"] == 1
    # 7d: сигналы 2-дневной давности ещё входят; сдвигаем now на 10 дней — нет
    later = now + timedelta(days=10)
    assert forward.forward_status(period="all", now=later)["summary"]["n"] == 1
    assert forward.forward_status(period="7d", now=later)["summary"]["n"] == 0


def test_forward_api_tick_reports_health(forward_env):
    c = _make_client(__import__("liquidity_desk.desk_app", fromlist=["app"]).app)
    before = c.get("/api/desk/forward").json()
    assert before["summary"]["n"] == 0
    health0 = c.get("/api/desk/health").json()
    fwd0 = next(s for s in health0["services"] if s["name"] == "forward")
    assert fwd0["alive"] is False
    assert "last_beat_utc" in fwd0 and "age_sec" in fwd0

    evil = c.post("/api/desk/forward/tick", json={},
                  headers={"Origin": "https://evil.example"})
    assert evil.status_code == 403

    now = datetime.now(timezone.utc).replace(microsecond=0)
    seeded = forward.tick(now=now, allow_network=False, symbols=["BTCUSD"])
    assert seeded["scanned"] == 1
    assert seeded["errors"] == []
    prev_day = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    assert seeded["report_date"] == prev_day

    after = c.get("/api/desk/forward").json()
    assert after["status"]["alive"] is True
    assert after["status"]["last_tick_utc"] == iso_utc(now)
    assert after["sample"]["started_at_utc"] == iso_utc(now)
    health = c.get("/api/desk/health").json()
    fwd = next(s for s in health["services"] if s["name"] == "forward")
    assert fwd["alive"] is True
    assert fwd["last_beat_utc"] == iso_utc(now)

    rep = c.get(f"/api/desk/forward/reports?date={prev_day}")
    assert rep.status_code == 200
    rb = rep.json()["report"]
    assert rb["date_utc"] == prev_day
    for key in ("msk_date", "signals_created", "closed", "hit_rate",
                "avg_r", "open", "late", "by_rule", "costs_measured"):
        assert key in rb
    assert c.get("/api/desk/forward/reports?date=1999-01-01").status_code == 404
    assert c.get("/api/desk/forward/reports").status_code == 400

    tick = c.post("/api/desk/forward/tick", json={},
                  headers={"Origin": "http://127.0.0.1:8000"})
    assert tick.status_code == 200
    tb = tick.json()
    for key in ("ran_at_utc", "scanned", "created", "graded",
                "report_date", "errors", "server_time_utc"):
        assert key in tb
    assert isinstance(tb["errors"], list)
    assert not parse_iso(tb["ran_at_utc"]) is None


def test_forward_orb_m15_real_bot_signal_on_last_closed_bar(monkeypatch):
    from liquidity_desk.desk import context
    start = int(datetime(2026, 11, 30, 16, 0, tzinfo=timezone.utc).timestamp())
    bars15 = []
    for i in range(60):
        bars15.append({"time": start + i * 900, "open": 100.0,
                       "high": 100.4, "low": 99.6, "close": 100.0,
                       "volume": 100.0})
    bars15.append({"time": start + 60 * 900, "open": 100.0, "high": 100.8,
                   "low": 99.4, "close": 100.2, "volume": 100.0})
    bars15.append({"time": start + 61 * 900, "open": 100.2, "high": 101.6,
                   "low": 100.1, "close": 101.4, "volume": 100.0})
    bars15.append({"time": start + 62 * 900, "open": 101.4, "high": 101.6,
                   "low": 101.2, "close": 101.5, "volume": 100.0})
    now_dt = datetime(2026, 12, 1, 7, 35, tzinfo=timezone.utc)

    def fake_load(symbol, tf="15m", **kw):
        if tf == "15m":
            return {"bars": bars15, "provider": "yahoo", "source": "cache"}
        return {"bars": [], "provider": None, "source": "none"}

    monkeypatch.setattr(context, "load_bars", fake_load)
    sigs = forward._scan_symbol("BTCUSD", now_dt, "fwd_orb")
    orb = [s for s in sigs if s["rule_id"] == "orb_m15"]
    assert len(orb) == 1
    sig = orb[0]
    assert sig["direction"] == "long"
    assert sig["entry"]["price"] == pytest.approx(101.4)
    assert sig["invalidation"]["price"] == pytest.approx(99.4)
    assert sig["targets"][0]["price"] == pytest.approx(101.4 + 2.0 * 2.0)
    assert sig["window_bars"] == 32
    assert sig["late"] is False
    assert sig["source"] == "forward"

    # будущие бары и high/low/close формирующегося бара не влияют на сигнал
    bars_future = [dict(b) for b in bars15]
    bars_future[62] = {"time": bars15[62]["time"], "open": 101.4,
                       "high": 999.0, "low": 1.0, "close": 500.0,
                       "volume": 100.0}
    bars_future.append({"time": bars15[62]["time"] + 900, "open": 500.0,
                        "high": 999.0, "low": 1.0, "close": 900.0,
                        "volume": 100.0})
    monkeypatch.setattr(
        context, "load_bars",
        lambda symbol, tf="15m", **kw: {"bars": bars_future}
        if tf == "15m" else {"bars": []})
    sigs2 = forward._scan_symbol("BTCUSD", now_dt, "fwd_orb2")
    orb2 = [s for s in sigs2 if s["rule_id"] == "orb_m15"]
    assert len(orb2) == 1
    assert orb2[0]["entry"] == sig["entry"]
    assert orb2[0]["invalidation"] == sig["invalidation"]
    assert orb2[0]["targets"] == sig["targets"]

    # без пробоя на последнем закрытом баре сигнала orb_m15 нет
    no_break = list(bars15[:61])
    no_break.append({"time": bars15[61]["time"], "open": 100.0, "high": 100.7,
                     "low": 99.9, "close": 100.3, "volume": 100.0})
    no_break.append(bars15[62])
    monkeypatch.setattr(
        context, "load_bars",
        lambda symbol, tf="15m", **kw: {"bars": no_break}
        if tf == "15m" else {"bars": []})
    sigs3 = forward._scan_symbol("BTCUSD", now_dt, "fwd_orb3")
    assert [s for s in sigs3 if s["rule_id"] == "orb_m15"] == []
