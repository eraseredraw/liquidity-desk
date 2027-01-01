"""Дневник трейдера: upsert/delete/валидация/404, недельная агрегация, пустое состояние."""
from __future__ import annotations

import asyncio
import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from liquidity_desk.desk import diary, journal
from liquidity_desk.desk.models import normalize_signal

NOW = "2027-01-01T10:00:00Z"


def _sig(sid, *, known, status="closed_tp", r=1.0, symbol="BTCUSD",
         tf="15m", rule="orb_m15", direction="long", source="backtest"):
    outcome = None
    if status.startswith("closed"):
        outcome = {"exit_price": 120.0, "exit_at_utc": known, "r": r,
                   "mfe_r": 2.1, "mae_r": -0.2, "bars_to_target": 4,
                   "reason": "tp" if r >= 0 else "sl",
                   "gross_r": r, "cost_r": 0.0,
                   "costs_measured": False, "costs_source": "assumption"}
    return normalize_signal({
        "id": sid, "symbol": symbol, "tf": tf, "direction": direction,
        "rule_id": rule, "rule_version": "1", "setup_name": "ORB M15",
        "known_at_utc": known, "created_at_utc": known,
        "expires_at_utc": known, "window_bars": 32,
        "entry": {"price": 100.0, "zone": None},
        "invalidation": {"price": 90.0, "reason": "stop"},
        "targets": [{"price": 120.0, "label": "TP1", "r": 2.0}],
        "rr": 2.0,
        "rationale": {"facts": [], "mechanism": "m", "rule_summary": "r",
                      "invalidation_text": "i"},
        "status": status, "outcome": outcome, "source": source,
    })


def _write_journal(tmp_path: Path, signals: list[dict]) -> Path:
    path = tmp_path / "desk_predictions.jsonl"
    for sig in signals:
        journal.record_signal(sig, path=path)
    return path


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path, monkeypatch):
    monkeypatch.setenv("LD_DESK_DIARY", str(tmp_path / "desk_diary.json"))
    monkeypatch.setenv("LD_DESK_JOURNAL", str(tmp_path / "desk_predictions.jsonl"))


@pytest.fixture
def diary_env(tmp_path, monkeypatch):
    monkeypatch.setenv("LD_DESK_DIARY", str(tmp_path / "desk_diary.json"))
    monkeypatch.setenv("LD_DESK_JOURNAL", str(tmp_path / "desk_predictions.jsonl"))
    monkeypatch.setenv("LD_DESK_SETTINGS", str(tmp_path / "desk_settings.json"))
    monkeypatch.setenv("LD_DESK_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("LD_DESK_BG", "0")
    monkeypatch.setenv("LD_DESK_NETWORK", "0")
    (tmp_path / "desk_settings.json").write_text(
        json.dumps({"watchlist": ["BTCUSD"], "locale": "ru"}), encoding="utf-8")
    return tmp_path


# --------------------------- storage / validation ---------------------------

def test_upsert_persists_atomic_with_version_and_preserves_created(tmp_path):
    path = tmp_path / "desk_diary.json"
    first = diary.upsert("sig_a", "took", note="  по плану  ", outcome_r=1.23456,
                         path=path, now="2027-01-01T09:00:00Z")
    assert first["signal_id"] == "sig_a"
    assert first["action"] == "took"
    assert first["note"] == "по плану"
    assert first["outcome_r"] == 1.2346
    assert first["created_utc"] == "2027-01-01T09:00:00Z"
    assert first["updated_utc"] == "2027-01-01T09:00:00Z"

    blob = json.loads(path.read_text(encoding="utf-8"))
    assert blob["version"] == diary.SCHEMA_VERSION
    assert set(blob["entries"]) == {"sig_a"}
    assert blob["entries"]["sig_a"]["action"] == "took"
    leftovers = [p.name for p in tmp_path.iterdir()
                 if p.name.startswith("desk_diary.json.tmp") or p.name.endswith(".lock")]
    assert leftovers == []

    second = diary.upsert("sig_a", "against", note="передумал", outcome_r=-0.5,
                          path=path, now="2027-01-01T09:30:00Z")
    assert second["created_utc"] == "2027-01-01T09:00:00Z"
    assert second["updated_utc"] == "2027-01-01T09:30:00Z"
    assert second["action"] == "against"
    assert len(diary.load_diary(path)["entries"]) == 1


def test_skipped_clears_outcome_r(tmp_path):
    path = tmp_path / "desk_diary.json"
    diary.upsert("sig_a", "took", outcome_r=2.0, path=path)
    entry = diary.upsert("sig_a", "skipped", outcome_r=2.0, path=path)
    assert entry["action"] == "skipped"
    assert entry["outcome_r"] is None


def test_validation_rejects_bad_action_note_outcome(tmp_path):
    path = tmp_path / "desk_diary.json"
    with pytest.raises(ValueError):
        diary.upsert("sig_a", "buy", path=path)
    with pytest.raises(ValueError):
        diary.upsert("sig_a", "", path=path)
    with pytest.raises(ValueError):
        diary.upsert("", "took", path=path)
    with pytest.raises(ValueError):
        diary.upsert("sig_a", "took", note=123, path=path)
    with pytest.raises(ValueError):
        diary.upsert("sig_a", "took", note="x" * (diary.MAX_NOTE_LEN + 1), path=path)
    with pytest.raises(ValueError):
        diary.upsert("sig_a", "took", outcome_r="1.5", path=path)
    with pytest.raises(ValueError):
        diary.upsert("sig_a", "took", outcome_r=True, path=path)
    with pytest.raises(ValueError):
        diary.upsert("sig_a", "took", outcome_r=float("nan"), path=path)
    with pytest.raises(ValueError):
        diary.upsert("sig_a", "took", outcome_r=float("inf"), path=path)
    assert not path.exists()


def test_delete_removes_entry_and_is_idempotent(tmp_path):
    path = tmp_path / "desk_diary.json"
    diary.upsert("sig_a", "took", path=path)
    diary.upsert("sig_b", "skipped", path=path)
    assert diary.delete("sig_a", path=path) is True
    assert set(diary.load_diary(path)["entries"]) == {"sig_b"}
    assert diary.delete("sig_a", path=path) is False
    assert diary.delete("", path=path) is False


def test_concurrent_upserts_keep_all_entries(tmp_path):
    path = tmp_path / "desk_diary.json"
    errors = []

    def worker(i):
        try:
            diary.upsert(f"sig_{i}", "took", note=f"n{i}", path=path)
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert len(diary.load_diary(path)["entries"]) == 12


def test_empty_state(tmp_path):
    payload = diary.list_entries(path=tmp_path / "desk_diary.json",
                                 signals=[], now=NOW)
    assert payload["entries"] == []
    summary = payload["summary"]
    assert summary["took_n"] == summary["skipped_n"] == summary["against_n"] == 0
    assert summary["total_signals"] == 0
    assert summary["discipline_share"] is None
    assert summary["you_r"] is None
    assert summary["system_r"] == 0.0
    assert summary["missed_r"] == 0.0
    assert summary["delta_r"] is None
    assert summary["discipline_share_def"] == diary.DISCIPLINE_SHARE_DEF
    weekly = diary.weekly(path=tmp_path / "desk_diary.json", signals=[], now=NOW)
    assert weekly["weeks"] == []
    assert weekly["note"]


# --------------------------- aggregation ---------------------------

def _weekly_fixture(tmp_path):
    signals = [
        _sig("s_took_outcome", known="2026-12-22T10:00:00Z", r=2.0),
        _sig("s_took_fallback", known="2026-12-23T10:00:00Z",
             status="closed_sl", r=-1.0),
        _sig("s_skipped", known="2026-12-29T10:00:00Z", r=1.0),
        _sig("s_against", known="2026-12-30T10:00:00Z",
             status="closed_sl", r=-1.0),
        _sig("s_open_took", known="2026-12-30T12:00:00Z",
             status="triggered", r=None),
        _sig("s_against_unspec", known="2026-12-30T14:00:00Z", r=1.0),
        _sig("s_no_diary", known="2026-12-30T16:00:00Z",
             status="closed_sl", r=-0.5),
        _sig("s_old", known="2026-12-15T10:00:00Z", r=3.0),
    ]
    _write_journal(tmp_path, signals)
    path = tmp_path / "desk_diary.json"
    diary.upsert("s_took_outcome", "took", note="по плану", outcome_r=1.5,
                 path=path, now="2026-12-22T11:00:00Z")
    diary.upsert("s_took_fallback", "took", path=path,
                 now="2026-12-23T11:00:00Z")
    diary.upsert("s_skipped", "skipped", note="не был у терминала", path=path,
                 now="2026-12-29T11:00:00Z")
    diary.upsert("s_against", "against", outcome_r=0.5, path=path,
                 now="2026-12-30T11:00:00Z")
    diary.upsert("s_open_took", "took", path=path, now="2026-12-30T13:00:00Z")
    diary.upsert("s_against_unspec", "against", path=path,
                 now="2026-12-30T15:00:00Z")
    diary.upsert("s_old", "took", outcome_r=3.0, path=path,
                 now="2026-12-15T11:00:00Z")
    return path


def test_weekly_aggregation_all_actions(tmp_path):
    path = _weekly_fixture(tmp_path)
    payload = diary.weekly(path=path, weeks=3, now=NOW)
    weeks = {w["week_start"]: w for w in payload["weeks"]}
    assert list(weeks) == ["2026-12-28", "2026-12-21", "2026-12-14"]
    assert payload["note"]

    w21 = weeks["2026-12-21"]
    assert w21["system_r"] == pytest.approx(1.0)
    assert w21["you_r"] == pytest.approx(0.5)
    assert w21["delta_r"] == pytest.approx(-0.5)
    assert w21["took_n"] == 2 and w21["skipped_n"] == 0 and w21["against_n"] == 0
    assert w21["missed_r"] == pytest.approx(0.0)
    assert w21["against_r"] == pytest.approx(0.0)
    assert w21["unspecified_n"] == 1

    w28 = weeks["2026-12-28"]
    assert w28["system_r"] == pytest.approx(0.5)
    assert w28["you_r"] == pytest.approx(0.5)
    assert w28["delta_r"] == pytest.approx(0.0)
    assert w28["took_n"] == 1 and w28["skipped_n"] == 1 and w28["against_n"] == 2
    assert w28["missed_r"] == pytest.approx(1.0)
    assert w28["against_r"] == pytest.approx(0.5)
    assert w28["unspecified_n"] == 1
    assert w28["system_closed_n"] == 4

    w14 = weeks["2026-12-14"]
    assert w14["system_r"] == pytest.approx(3.0)
    assert w14["you_r"] == pytest.approx(3.0)
    assert w14["delta_r"] == pytest.approx(0.0)
    assert w14["took_n"] == 1

    two = diary.weekly(path=path, weeks=2, now=NOW)
    assert [w["week_start"] for w in two["weeks"]] == ["2026-12-28", "2026-12-21"]


def test_weekly_skipped_only_gives_zero_you_r(tmp_path):
    signals = [_sig("s_skip", known="2026-12-29T10:00:00Z", r=1.5)]
    _write_journal(tmp_path, signals)
    path = tmp_path / "desk_diary.json"
    diary.upsert("s_skip", "skipped", path=path)
    w = diary.weekly(path=path, weeks=1, now=NOW)["weeks"][0]
    assert w["you_r"] == 0.0
    assert w["system_r"] == pytest.approx(1.5)
    assert w["delta_r"] == pytest.approx(-1.5)
    assert w["missed_r"] == pytest.approx(1.5)


def test_weekly_no_diary_entries_but_closed_signals(tmp_path):
    signals = [_sig("s1", known="2026-12-29T10:00:00Z", r=1.0)]
    _write_journal(tmp_path, signals)
    w = diary.weekly(path=tmp_path / "desk_diary.json", weeks=1, now=NOW)["weeks"][0]
    assert w["system_r"] == pytest.approx(1.0)
    assert w["you_r"] is None
    assert w["delta_r"] is None
    assert w["marked_n"] == 0
    assert w["missed_r"] == 0.0


def test_weekly_ignores_open_and_missing_signals(tmp_path):
    signals = [
        _sig("s_open", known="2026-12-29T10:00:00Z", status="triggered", r=None),
    ]
    _write_journal(tmp_path, signals)
    path = tmp_path / "desk_diary.json"
    diary.upsert("s_open", "took", path=path, now="2026-12-29T11:00:00Z")
    diary.upsert("ghost", "took", path=path, now="2026-12-29T11:00:00Z")
    payload = diary.weekly(path=path, weeks=1, now=NOW)
    assert len(payload["weeks"]) == 1
    w = payload["weeks"][0]
    assert w["system_r"] == 0.0
    assert w["you_r"] is None
    assert w["unspecified_n"] == 0
    assert w["took_n"] == 2
    assert w["week_start"] == "2026-12-28"


def test_list_entries_summary_and_period(tmp_path):
    path = _weekly_fixture(tmp_path)
    payload = diary.list_entries(path=path, period="30d", limit=100, now=NOW)
    s = payload["summary"]
    assert s["took_n"] == 4 and s["skipped_n"] == 1 and s["against_n"] == 2
    assert s["marked_n"] == 7
    assert s["total_signals"] == 8
    assert s["discipline_share"] == pytest.approx(0.875)
    assert s["you_r"] == pytest.approx(4.0)
    assert s["system_r"] == pytest.approx(4.5)
    assert s["missed_r"] == pytest.approx(1.0)
    assert s["against_r"] == pytest.approx(0.5)
    assert s["delta_r"] == pytest.approx(-0.5)
    assert s["unspecified_n"] == 2
    assert len(payload["entries"]) == 7
    assert payload["entries"][0]["signal_id"] == "s_against_unspec"
    by_id = {e["signal_id"]: e for e in payload["entries"]}
    took = by_id["s_took_outcome"]
    assert took["action"] == "took"
    assert took["note"] == "по плану"
    assert took["outcome_r"] == pytest.approx(1.5)
    sig = took["signal"]
    assert sig["rule"] == "orb_m15"
    assert sig["symbol"] == "BTCUSD"
    assert sig["tf"] == "15m"
    assert sig["direction"] == "long"
    assert sig["entry"] == pytest.approx(100.0)
    assert sig["stop"] == pytest.approx(90.0)
    assert sig["target"] == pytest.approx(120.0)
    assert sig["status"] == "closed_tp"
    assert sig["r"] == pytest.approx(2.0)
    assert sig["r_net"] == pytest.approx(2.0)
    assert sig["opened_utc"] == "2026-12-22T10:00:00Z"

    short = diary.list_entries(path=path, period="7d", limit=100, now=NOW)
    s7 = short["summary"]
    assert s7["total_signals"] == 5
    assert s7["marked_n"] == 4
    assert s7["discipline_share"] == pytest.approx(0.8)
    assert s7["you_r"] == pytest.approx(0.5)
    assert s7["system_r"] == pytest.approx(0.5)
    assert {e["signal_id"] for e in short["entries"]} == {
        "s_skipped", "s_against", "s_open_took", "s_against_unspec"}

    limited = diary.list_entries(path=path, period="30d", limit=2, now=NOW)
    assert len(limited["entries"]) == 2
    assert limited["summary"]["marked_n"] == 7

    with pytest.raises(ValueError):
        diary.list_entries(path=path, period="1y", now=NOW)
    with pytest.raises(ValueError):
        diary.list_entries(path=path, limit=0, now=NOW)
    with pytest.raises(ValueError):
        diary.weekly(path=path, weeks=0, now=NOW)


# --------------------------- API ---------------------------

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

    def delete(self, path):
        return self._request("DELETE", path)


@pytest.fixture
def client(diary_env):
    try:
        from fastapi.testclient import TestClient
        from liquidity_desk import desk_app
        return TestClient(desk_app.app, base_url="http://127.0.0.1:8000",
                          client=("127.0.0.1", 50000))
    except Exception:  # pragma: no cover
        from liquidity_desk import desk_app
        return _Client(desk_app.app)


def _api_signals(tmp_path):
    now = datetime.now(timezone.utc)
    monday = (now - timedelta(days=now.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0)
    week = monday - timedelta(days=7)
    t_tp = week + timedelta(days=1, hours=10)
    t_sl = week + timedelta(days=2, hours=10)
    fmt = lambda dt: dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    _write_journal(tmp_path, [
        _sig("sig_tp", known=fmt(t_tp), r=2.0),
        _sig("sig_sl", known=fmt(t_sl),
             status="closed_sl", r=-1.0, symbol="EURUSD"),
    ])
    return week.strftime("%Y-%m-%d")


def test_api_entry_crud_and_validation(client, diary_env):
    week_start = _api_signals(diary_env)
    r = client.post("/api/desk/diary/entry", json={
        "signal_id": "sig_tp", "action": "took", "note": "взял", "outcome_r": 1.5})
    assert r.status_code == 200
    entry = r.json()["entry"]
    assert entry["signal_id"] == "sig_tp"
    assert entry["action"] == "took"
    assert entry["note"] == "взял"
    assert entry["outcome_r"] == pytest.approx(1.5)
    assert entry["created_utc"] and entry["updated_utc"]

    r = client.post("/api/desk/diary/entry", json={
        "signal_id": "sig_sl", "action": "skipped", "note": None})
    assert r.status_code == 200
    assert r.json()["entry"]["outcome_r"] is None

    r = client.get("/api/desk/diary?period=30d")
    assert r.status_code == 200
    body = r.json()
    assert body["period"] == "30d"
    assert len(body["entries"]) == 2
    assert body["summary"]["took_n"] == 1
    assert body["summary"]["skipped_n"] == 1
    assert body["summary"]["system_r"] == pytest.approx(1.0)
    assert body["summary"]["you_r"] == pytest.approx(1.5)
    assert body["summary"]["missed_r"] == pytest.approx(-1.0)
    assert body["summary"]["delta_r"] == pytest.approx(0.5)
    assert body["summary"]["total_signals"] == 2
    assert body["summary"]["discipline_share"] == pytest.approx(1.0)

    r = client.get("/api/desk/diary/weekly?weeks=8")
    assert r.status_code == 200
    weekly = r.json()
    assert weekly["note"]
    by_week = {w["week_start"]: w for w in weekly["weeks"]}
    assert by_week[week_start]["system_r"] == pytest.approx(1.0)
    assert by_week[week_start]["missed_r"] == pytest.approx(-1.0)

    r = client.delete("/api/desk/diary/entry/sig_tp")
    assert r.status_code == 200
    assert r.json()["ok"] is True
    r = client.delete("/api/desk/diary/entry/sig_tp")
    assert r.status_code == 200
    assert r.json()["ok"] is True
    body = client.get("/api/desk/diary").json()
    assert [e["signal_id"] for e in body["entries"]] == ["sig_sl"]


def test_api_400_validation(client, diary_env):
    _api_signals(diary_env)
    r = client.post("/api/desk/diary/entry", json={"signal_id": "sig_tp", "action": "buy"})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "bad_request"
    r = client.post("/api/desk/diary/entry", json={"signal_id": "sig_tp", "action": "took", "outcome_r": "abc"})
    assert r.status_code == 400
    r = client.post("/api/desk/diary/entry", json={"signal_id": "sig_tp", "action": "took", "outcome_r": True})
    assert r.status_code == 400
    r = client.post("/api/desk/diary/entry", json={"action": "took"})
    assert r.status_code == 400
    r = client.get("/api/desk/diary?period=1y")
    assert r.status_code == 400
    r = client.get("/api/desk/diary?limit=abc")
    assert r.status_code == 400
    r = client.get("/api/desk/diary?limit=0")
    assert r.status_code == 400
    r = client.get("/api/desk/diary/weekly?weeks=0")
    assert r.status_code == 400
    r = client.get("/api/desk/diary/weekly?weeks=abc")
    assert r.status_code == 400


def test_api_404_unknown_signal(client, diary_env):
    _api_signals(diary_env)
    r = client.post("/api/desk/diary/entry", json={"signal_id": "nope", "action": "took"})
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"
    r = client.post("/api/desk/diary/entry", json={"signal_id": "nope", "action": "bad"})
    assert r.status_code == 400


def test_api_empty_state(client, diary_env):
    body = client.get("/api/desk/diary").json()
    assert body["entries"] == []
    assert body["summary"]["you_r"] is None
    assert body["summary"]["delta_r"] is None
    weekly = client.get("/api/desk/diary/weekly").json()
    assert weekly["weeks"] == []
    assert weekly["note"]
