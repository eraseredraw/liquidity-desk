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


def test_fresh_signal_created_and_alerted_but_stale_not(forward_env, monkeypatch):
    from liquidity_desk.desk import context
    bars = _orb_15m_bars()
    now = datetime(2026, 12, 1, 7, 35, tzinfo=timezone.utc)
    cache = forward_env["tmp"] / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / "EURUSD_15m.json").write_text(json.dumps({
        "symbol": "EURUSD", "tf": "15m", "provider": "test",
        "fetched_at": now.timestamp(), "bars": bars}), encoding="utf-8")
    captured = []

    def fake_process(signals, state, *, now=None):
        captured.append([s.get("id") for s in signals
                         if s.get("source") != "backtest"])
        return {"sent": 0, "dry_run": 1, "closed": 0, "failed": 0, "skipped": 0}

    monkeypatch.setattr(forward.notify_mod, "process_signals", fake_process)
    res = forward.tick(now=now, allow_network=False, symbols=["EURUSD"])
    assert res["errors"] == []
    assert res["created"] == 1
    sigs = [s for s in journal.load_signals() if s.get("source") == "forward"]
    assert len(sigs) == 1
    assert sigs[0]["rule_id"] == "orb_m15"
    assert sigs[0]["late"] is False
    assert sigs[0]["entry"]["price"] == pytest.approx(101.4)
    assert sigs[0]["invalidation"]["price"] == pytest.approx(99.4)
    assert captured[-1] == [sigs[0]["id"]]

    # тот же сигнальный бар, но кэш устарел (последний закрытый бар старше tf):
    # не создаём и не алертим
    stale_cache = forward_env["tmp"] / "stale_cache"
    stale_cache.mkdir(parents=True, exist_ok=True)
    stale_bars = bars[:62]
    (stale_cache / "EURUSD_15m.json").write_text(json.dumps({
        "symbol": "EURUSD", "tf": "15m", "provider": "test",
        "fetched_at": now.timestamp(), "bars": stale_bars}), encoding="utf-8")
    monkeypatch.setenv("LD_DESK_CACHE_DIR", str(stale_cache))
    monkeypatch.setenv("LD_DESK_FORWARD_STATE",
                       str(forward_env["tmp"] / "forward_stale.json"))
    later = datetime(2026, 12, 1, 7, 50, tzinfo=timezone.utc)
    res2 = forward.tick(now=later, allow_network=False, symbols=["EURUSD"])
    assert res2["created"] == 0
    assert res2["skipped_reasons"].get("late_skip", 0) >= 1
    assert len([s for s in journal.load_signals()
                if s.get("source") == "forward"]) == 1
    assert captured[-1] == [sigs[0]["id"]]


def test_forward_filter_rejects_cost_and_risk(monkeypatch):
    from liquidity_desk.desk import context

    def make_bars(*, high, low, signal_close, next_open):
        start = int(datetime(2026, 11, 30, 16, 0, tzinfo=timezone.utc).timestamp())
        bars = [{"time": start + i * 900, "open": 50000.0, "high": high,
                 "low": low, "close": 50000.0, "volume": 100.0}
                for i in range(60)]
        bars.append({"time": start + 60 * 900, "open": 50000.0, "high": high,
                     "low": low, "close": 50000.0, "volume": 100.0})
        bars.append({"time": start + 61 * 900, "open": 50000.0,
                     "high": signal_close + 5.0, "low": 49995.0,
                     "close": signal_close, "volume": 100.0})
        bars.append({"time": start + 62 * 900, "open": next_open,
                     "high": next_open + 10.0, "low": next_open - 5.0,
                     "close": next_open + 5.0, "volume": 100.0})
        return bars

    now = datetime(2026, 12, 1, 7, 35, tzinfo=timezone.utc)
    # cost_r = 50000*0.0020283/30 = 3.38R > 0.5R (risk/entry 0.06% проходит)
    cost_bars = make_bars(high=50010.0, low=49990.0, signal_close=50015.0,
                          next_open=50020.0)
    monkeypatch.setattr(context, "load_bars",
                        lambda symbol, tf="15m", **kw: {"bars": cost_bars}
                        if tf == "15m" else {"bars": []})
    reasons = []
    sigs = forward._scan_symbol("BTCUSD", now, "fwd_cost", reasons=reasons)
    assert [s for s in sigs if s["rule_id"] == "orb_m15"] == []
    assert "cost_r_above_0.5R" in reasons

    # risk/entry = 1.1/50000 = 0.0022% < 0.05%
    risk_bars = make_bars(high=50000.0, low=49999.5, signal_close=50000.5,
                          next_open=50000.6)
    monkeypatch.setattr(context, "load_bars",
                        lambda symbol, tf="15m", **kw: {"bars": risk_bars}
                        if tf == "15m" else {"bars": []})
    reasons2 = []
    sigs2 = forward._scan_symbol("BTCUSD", now, "fwd_risk", reasons=reasons2)
    assert [s for s in sigs2 if s["rule_id"] == "orb_m15"] == []
    assert "risk_distance_below_0.05pct" in reasons2


def test_prune_invalid_removes_only_bad_forward_and_cleans_alerts(
        forward_env, capsys):
    tmp = forward_env["tmp"]
    now = datetime(2027, 1, 1, 14, 0, tzinfo=timezone.utc)
    future = iso_utc(now.timestamp() + 86400)
    past = iso_utc(now.timestamp() - 3600)

    def fwd(sid, *, rule="orb_m15", symbol="EURUSD", tf="15m",
            entry=100.0, stop=99.5, late=False, expires=future):
        return {
            "id": sid, "source": "forward", "rule_id": rule, "symbol": symbol,
            "tf": tf, "direction": "long", "status": "triggered",
            "entry": {"price": entry, "zone": None},
            "invalidation": {"price": stop, "reason": "стоп"},
            "targets": [{"price": entry + 2 * (entry - stop), "label": "TP1",
                         "r": 2.0}],
            "late": late, "expires_at_utc": expires,
            "known_at_utc": iso_utc(now.timestamp() - 3600),
            "created_at_utc": iso_utc(now.timestamp() - 3500),
            "detected_at_utc": iso_utc(now.timestamp() - 3500),
            "window_bars": 32, "outcome": None, "rule_version": "1",
        }

    backtest_line = json.dumps({
        "id": "bt_keep_1", "source": "backtest", "rule_id": "orb_m15",
        "symbol": "EURUSD", "tf": "15m", "status": "closed_tp",
        "outcome": {"r": 1.5, "reason": "tp"},
    }, ensure_ascii=False)
    rows = [
        backtest_line,
        json.dumps(fwd("fwd_valid"), ensure_ascii=False),
        json.dumps(fwd("fwd_late", late=True), ensure_ascii=False),
        json.dumps(fwd("fwd_expired", expires=past), ensure_ascii=False),
        json.dumps(fwd("fwd_cost", symbol="BTCUSD", entry=50000.0,
                       stop=49970.0), ensure_ascii=False),
        json.dumps(fwd("fwd_risk", entry=100.0, stop=99.98), ensure_ascii=False),
        json.dumps(fwd("fwd_d1_late", rule="d1_breakout", tf="1d", late=True),
                   ensure_ascii=False),
    ]
    jpath = journal.journal_path()
    jpath.parent.mkdir(parents=True, exist_ok=True)
    jpath.write_text("\n".join(rows) + "\n", encoding="utf-8")
    state = {
        "alerts": {rid: {"symbol": "EURUSD", "message_id": i + 1}
                   for i, rid in enumerate(["fwd_valid", "fwd_late",
                                            "fwd_expired", "fwd_cost",
                                            "fwd_risk", "fwd_d1_late"])},
        "signals_total": 6, "runs": 3,
    }
    forward.state_path().write_text(json.dumps(state), encoding="utf-8")

    dry = forward.prune_invalid(dry_run=True, now=now)
    assert dry["removed_n"] == 4
    reasons = {r["id"]: r["reason"] for r in dry["removed"]}
    assert reasons == {
        "fwd_late": "late_skip",
        "fwd_expired": "expired",
        "fwd_cost": "cost_r_above_0.5R",
        "fwd_risk": "risk_distance_below_0.05pct",
    }
    assert dry["kept_forward"] == 2
    assert jpath.read_text(encoding="utf-8") == "\n".join(rows) + "\n"
    assert dry["backup"] is None
    assert json.loads(forward.state_path().read_text(encoding="utf-8"))["alerts"]

    rc = forward.main(["--prune-invalid", "--dry-run"])
    assert rc == 0
    cli_dry = json.loads(capsys.readouterr().out)
    assert cli_dry["dry_run"] is True and cli_dry["removed_n"] == 4

    res = forward.prune_invalid(now=now)
    assert res["removed_n"] == 4
    assert res["kept_forward"] == 2
    assert res["alerts_removed"] == ["fwd_cost", "fwd_expired", "fwd_late",
                                     "fwd_risk"]
    text_after = jpath.read_text(encoding="utf-8")
    assert backtest_line in text_after.splitlines()
    for rid in ("fwd_valid", "fwd_d1_late"):
        assert rid in text_after
    for rid in ("fwd_late", "fwd_expired", "fwd_cost", "fwd_risk"):
        assert rid not in text_after
    backup = Path(res["backup"])
    assert backup.is_file()
    assert backup.read_text(encoding="utf-8") == "\n".join(rows) + "\n"
    state_after = json.loads(forward.state_path().read_text(encoding="utf-8"))
    assert sorted(state_after["alerts"]) == ["fwd_d1_late", "fwd_valid"]
    assert state_after["signals_total"] == 2
    assert Path(res["state_backup"]).is_file()

    again = forward.prune_invalid(now=now)
    assert again["removed_n"] == 0
    assert again["backup"] is None
    assert jpath.read_text(encoding="utf-8") == text_after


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
