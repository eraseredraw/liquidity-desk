"""API реестра гипотез (/api/desk/hypotheses/*): пустое хранилище, список,
детали, 404, promote candidate/rejected, битый JSON → 503."""
from __future__ import annotations

import asyncio
import json
import sys
import types
from pathlib import Path

import pytest

from liquidity_desk.desk import hypotheses_api
from liquidity_desk.desk_app import app

try:
    from fastapi.testclient import TestClient
except Exception:  # pragma: no cover - fallback when httpx недоступен
    TestClient = None


class _Resp:
    def __init__(self, status_code, headers, content):
        self.status_code = status_code
        self.headers = {k.decode().lower(): v.decode() for k, v in headers}
        self.content = content

    @property
    def text(self):
        return self.content.decode("utf-8")

    def json(self):
        return json.loads(self.text)


class _Client:
    def __init__(self, app_obj):
        self.app = app_obj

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


def _client():
    if TestClient is not None:
        return TestClient(app, base_url="http://127.0.0.1:8000",
                          client=("127.0.0.1", 50000))
    return _Client(app)


@pytest.fixture()
def paths(tmp_path, monkeypatch):
    store = tmp_path / "desk_hypotheses.json"
    fwd_state = tmp_path / "desk_hyp_forward.json"
    fwd_log = tmp_path / "desk_hyp_forward.jsonl"
    monkeypatch.setenv("LD_DESK_HYPOTHESES", str(store))
    monkeypatch.setenv("LD_DESK_HYP_FORWARD", str(fwd_state))
    monkeypatch.setenv("LD_DESK_HYP_FORWARD_LOG", str(fwd_log))
    monkeypatch.delenv("LD_API_TOKEN", raising=False)
    monkeypatch.setattr(hypotheses_api, "DEFAULT_STORE", store)
    monkeypatch.setattr(hypotheses_api, "DEFAULT_FORWARD_STATE", fwd_state)
    monkeypatch.setattr(hypotheses_api, "DEFAULT_FORWARD_LOG", fwd_log)
    return {"store": store, "fwd_state": fwd_state, "fwd_log": fwd_log}


def _equity(n: int, step: float = 0.1) -> list[dict]:
    return [{"t": f"2026-01-{(i % 28) + 1:02d}T00:00:00Z", "r": round(i * step, 3)}
            for i in range(n)]


def _trades(n: int) -> list[dict]:
    return [{"symbol": "EURUSD", "side": "long", "bar_time": "2026-01-01T00:00:00Z",
             "net_r": round(0.1 * (i % 5) - 0.1, 3), "exit_reason": "timeout"}
            for i in range(n)]


def _item(hyp_id: str, status: str, *, promoted: bool = False,
          equity_n: int = 80, trades_n: int = 10) -> dict:
    return {
        "id": hyp_id,
        "title": f"Гипотеза {hyp_id}",
        "family": "breakout",
        "horizon": "swing",
        "tf": "4h",
        "status": status,
        "promoted_to_forward": promoted,
        "definition": {
            "id": hyp_id,
            "title": f"Гипотеза {hyp_id}",
            "family": "breakout",
            "horizon": "swing",
            "tf": "4h",
            "symbols": ["ALL"],
            "direction": "long",
            "entry": {"type": "donchian_breakout", "lookback": 20},
            "stop": {"type": "atr_multiple", "k": 2.0, "atr_period": 14},
            "target": {"type": "r_multiple", "r": 2.0},
            "hold_bars": 30,
            "execution": "market",
            "filters": {"session": None, "trend": "with"},
            "notes": "Проверяем пробой канала Дончиана.",
            "registered_at": "2027-01-01",
        },
        "metrics": {
            "n": 120,
            "n_oos": 36,
            "hit_rate": 0.41,
            "avg_r_gross": 0.08,
            "avg_r_net": 0.04,
            "avg_r_net_oos": 0.03,
            "ci_low": 0.01,
            "total_r_net": 4.8,
            "max_dd_r": -2.1,
            "cost_r_avg": 0.04,
            "per_symbol": {
                "EURUSD": {"n": 20, "avg_r_net": 0.12, "total_r_net": 2.4},
                "BTCUSD": {"n": 18, "avg_r_net": -0.05, "total_r_net": -0.9},
            },
            "per_year": {
                "2025": {"n": 60, "avg_r_net": 0.06, "total_r_net": 3.6},
                "2026": {"n": 60, "avg_r_net": 0.02, "total_r_net": 1.2},
            },
            "equity": _equity(equity_n),
        },
        "gates": {
            "fdr_q": 0.031,
            "dsr": 0.97,
            "pbo": 0.31,
            "ci_positive": True,
            "symbols_positive": 7,
            "years_positive": 2,
        },
        "equity": _equity(equity_n),
        "trades": _trades(trades_n),
    }


def _store(items: list[dict], **extra) -> dict:
    data = {
        "schema_version": "hypotheses_v1",
        "updated_at_utc": "2027-01-01T12:00:00Z",
        "registry_hash": "abc123",
        "counts": {"total": len(items), "candidate": 1, "rejected": 1,
                   "insufficient": 1, "promoted": 1},
        "multiple_testing": {
            "n_tested": 24, "fdr_q": 0.05,
            "note": "BH-FDR по 24 гипотезам реестра.",
        },
        "hypotheses": items,
    }
    data.update(extra)
    return data


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _fixture_store(paths, **kw) -> list[dict]:
    items = [
        _item("h4_donchian20_swing", "candidate", equity_n=250, trades_n=80),
        _item("h1_ema_pullback", "rejected"),
        _item("m15_vwap_reclaim", "insufficient"),
        _item("d1_momentum3", "promoted", promoted=True),
    ]
    _write(paths["store"], _store(items, **kw))
    return items


# ── список / пустое состояние ───────────────────────────────────────────────

def test_empty_store_returns_200_empty_list_with_note(paths):
    client = _client()
    resp = client.get("/api/desk/hypotheses")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["hypotheses"] == []
    assert data["counts"] == {"total": 0, "candidate": 0, "rejected": 0,
                              "insufficient": 0, "promoted": 0}
    assert data["schema_version"] == "hypotheses_v1"
    assert data["updated_at_utc"] is None
    assert data["multiple_testing"]["n_tested"] == 0
    assert data["multiple_testing"]["fdr_q"] == 0.05
    assert "python -m liquidity_desk.desk.hypotheses run" in data["note"]
    assert "Реестр гипотез ещё не считался" in data["note"]


def test_list_fixture_counts_truncates_equity_and_keeps_metrics(paths):
    _fixture_store(paths)
    client = _client()
    resp = client.get("/api/desk/hypotheses")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["counts"] == {"total": 4, "candidate": 1, "rejected": 1,
                              "insufficient": 1, "promoted": 1}
    assert data["multiple_testing"]["n_tested"] == 24
    assert data["multiple_testing"]["fdr_q"] == 0.05
    assert data["updated_at_utc"] == "2027-01-01T12:00:00Z"
    assert data["registry_hash"] == "abc123"
    assert len(data["hypotheses"]) == 4
    cand = next(h for h in data["hypotheses"] if h["id"] == "h4_donchian20_swing")
    assert cand["status"] == "candidate"
    assert cand["promoted_to_forward"] is False
    assert cand["metrics"]["n"] == 120
    assert cand["metrics"]["avg_r_net"] == 0.04
    assert cand["metrics"]["avg_r_net_oos"] == 0.03
    assert cand["gates"]["dsr"] == 0.97
    assert len(cand["equity"]) <= 60
    assert len(cand["equity"]) == 60
    assert cand["equity"][0]["r"] == 0.0
    assert cand["equity"][-1]["r"] == pytest.approx(24.9)
    promoted = next(h for h in data["hypotheses"] if h["id"] == "d1_momentum3")
    assert promoted["promoted_to_forward"] is True
    assert "note" not in data


# ── детали ──────────────────────────────────────────────────────────────────

def test_detail_candidate_shape_and_limits(paths):
    _fixture_store(paths)
    client = _client()
    resp = client.get("/api/desk/hypotheses/h4_donchian20_swing")
    assert resp.status_code == 200, resp.text
    d = resp.json()
    assert d["id"] == "h4_donchian20_swing"
    assert d["status"] == "candidate"
    assert d["definition"]["entry"] == {"type": "donchian_breakout", "lookback": 20}
    assert d["definition"]["hold_bars"] == 30
    assert d["metrics"]["n_oos"] == 36
    assert d["gates"]["fdr_q"] == 0.031
    assert d["gates"]["ci_positive"] is True
    assert d["gates"]["symbols_positive"] == 7
    assert d["gates"]["years_positive"] == 2
    assert d["per_symbol"]["EURUSD"]["avg_r_net"] == 0.12
    assert d["per_year"]["2025"]["n"] == 60
    assert len(d["equity"]) <= 200
    assert len(d["equity"]) == 200
    assert d["equity"][0]["r"] == 0.0
    assert d["equity"][-1]["r"] == pytest.approx(24.9)
    assert len(d["trades"]) <= 50
    assert len(d["trades"]) == 50
    assert d["forward_paper"] is None


def test_detail_promoted_reads_forward_paper(paths):
    _fixture_store(paths)
    _write(paths["fwd_state"], {
        "hypotheses": {
            "d1_momentum3": {"status": "promoted",
                             "promoted_at_utc": "2027-01-01T12:05:00Z"}
        }
    })
    lines = [
        {"hypothesis_id": "d1_momentum3", "status": "closed", "net_r": 0.5},
        {"hypothesis_id": "d1_momentum3", "status": "closed", "net_r": -0.2},
        {"hypothesis_id": "d1_momentum3", "status": "open"},
        {"hypothesis_id": "other_hyp", "status": "closed", "net_r": 9.9},
    ]
    paths["fwd_log"].write_text(
        "\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    client = _client()
    resp = client.get("/api/desk/hypotheses/d1_momentum3")
    assert resp.status_code == 200, resp.text
    d = resp.json()
    fp = d["forward_paper"]
    assert fp is not None
    assert fp["promoted"] is True
    assert fp["n_open"] == 1
    assert fp["n_closed"] == 2
    assert fp["avg_r_net"] == pytest.approx(0.15)
    assert fp["promoted_at_utc"] == "2027-01-01T12:05:00Z"


def test_detail_not_found_and_bad_id(paths):
    _fixture_store(paths)
    client = _client()
    resp = client.get("/api/desk/hypotheses/nope_missing")
    assert resp.status_code == 404
    assert "не найдена" in resp.json()["error"]
    bad = client.get("/api/desk/hypotheses/BAD-ID!")
    assert bad.status_code == 400
    assert "id" in bad.json()["error"].lower()


# ── промоушен ───────────────────────────────────────────────────────────────

def test_promote_candidate_calls_engine_and_returns_forward(paths, monkeypatch):
    _fixture_store(paths)
    calls = []

    fake = types.ModuleType("liquidity_desk.desk.hypotheses")

    def promote(hyp_id):
        calls.append(hyp_id)
        return {"ok": True, "forward": {"n_open": 1, "n_closed": 2,
                                        "avg_r_net": 0.15}}

    fake.promote = promote
    monkeypatch.setitem(sys.modules, "liquidity_desk.desk.hypotheses", fake)
    client = _client()
    resp = client.post("/api/desk/hypotheses/h4_donchian20_swing/promote")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["ok"] is True
    assert data["promoted_to_forward"] is True
    assert data["forward"]["promoted"] is True
    assert data["forward"]["n_open"] == 1
    assert data["forward"]["n_closed"] == 2
    assert data["forward"]["avg_r_net"] == pytest.approx(0.15)
    assert calls == ["h4_donchian20_swing"]


def test_promote_merges_forward_journal_written_by_engine(paths, monkeypatch):
    _fixture_store(paths)
    fake = types.ModuleType("liquidity_desk.desk.hypotheses")

    def promote(hyp_id):
        _write(paths["fwd_state"], {hyp_id: {"status": "promoted"}})
        paths["fwd_log"].write_text(
            json.dumps({"hypothesis_id": hyp_id, "status": "open"}) + "\n",
            encoding="utf-8")
        return True

    fake.promote = promote
    monkeypatch.setitem(sys.modules, "liquidity_desk.desk.hypotheses", fake)
    client = _client()
    resp = client.post("/api/desk/hypotheses/h4_donchian20_swing/promote")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["ok"] is True
    assert data["forward"]["promoted"] is True
    assert data["forward"]["n_open"] == 1
    assert data["forward"]["n_closed"] == 0
    assert data["forward"]["avg_r_net"] is None


@pytest.mark.parametrize("hyp_id,needle", [
    ("h1_ema_pullback", "rejected"),
    ("m15_vwap_reclaim", "insufficient"),
    ("d1_momentum3", "уже продвинута"),
])
def test_promote_non_candidate_returns_409_without_engine(paths, monkeypatch,
                                                          hyp_id, needle):
    _fixture_store(paths)
    called = []
    fake = types.ModuleType("liquidity_desk.desk.hypotheses")
    fake.promote = lambda x: called.append(x) or {"ok": True}
    monkeypatch.setitem(sys.modules, "liquidity_desk.desk.hypotheses", fake)
    client = _client()
    resp = client.post(f"/api/desk/hypotheses/{hyp_id}/promote")
    assert resp.status_code == 409, resp.text
    data = resp.json()
    assert needle in data["error"]
    assert data["code"] in ("not_candidate", "already_promoted")
    assert called == []


def test_promote_unknown_id_404(paths):
    _fixture_store(paths)
    client = _client()
    resp = client.post("/api/desk/hypotheses/nope_missing/promote")
    assert resp.status_code == 404
    assert "не найдена" in resp.json()["error"]


def test_promote_engine_unavailable_503(paths, monkeypatch):
    _fixture_store(paths)
    monkeypatch.setitem(sys.modules, "liquidity_desk.desk.hypotheses", None)
    client = _client()
    resp = client.post("/api/desk/hypotheses/h4_donchian20_swing/promote")
    assert resp.status_code == 503, resp.text
    data = resp.json()
    assert data["code"] == "engine_unavailable"
    assert "Движок гипотез недоступен" in data["error"]


def test_promote_engine_value_error_maps_to_409(paths, monkeypatch):
    _fixture_store(paths)
    fake = types.ModuleType("liquidity_desk.desk.hypotheses")

    def promote(hyp_id):
        raise ValueError("гейты не пройдены")

    fake.promote = promote
    monkeypatch.setitem(sys.modules, "liquidity_desk.desk.hypotheses", fake)
    client = _client()
    resp = client.post("/api/desk/hypotheses/h4_donchian20_swing/promote")
    assert resp.status_code == 409
    assert "гейты не пройдены" in resp.json()["error"]


def test_promote_missing_store_503(paths):
    client = _client()
    resp = client.post("/api/desk/hypotheses/h4_donchian20_swing/promote")
    assert resp.status_code == 503
    assert "Реестр гипотез ещё не рассчитан" in resp.json()["error"]


# ── битое хранилище / санитизация ───────────────────────────────────────────

def test_broken_json_returns_503_for_list_detail_and_promote(paths):
    paths["store"].write_text("{не json", encoding="utf-8")
    client = _client()
    for method, path in (
        ("GET", "/api/desk/hypotheses"),
        ("GET", "/api/desk/hypotheses/h4_donchian20_swing"),
        ("POST", "/api/desk/hypotheses/h4_donchian20_swing/promote"),
    ):
        resp = client.get(path) if method == "GET" else client.post(path)
        assert resp.status_code == 503, f"{method} {path}: {resp.status_code} {resp.text}"
        data = resp.json()
        assert isinstance(data["error"], str) and "повреждено" in data["error"]
        assert data["code"] == "storage_unavailable"


def test_wrong_store_shape_returns_503(paths):
    _write(paths["store"], {"hypotheses": {"not": "a list"}})
    client = _client()
    resp = client.get("/api/desk/hypotheses")
    assert resp.status_code == 503
    assert "hypotheses" in resp.json()["error"]


def test_non_finite_numbers_are_sanitized_to_null(paths):
    item = _item("h4_donchian20_swing", "candidate")
    item["metrics"]["avg_r_net"] = float("nan")
    item["metrics"]["ci_low"] = float("inf")
    raw = json.dumps(_store([item]), ensure_ascii=False)
    raw = raw.replace('"avg_r_net": NaN', '"avg_r_net": NaN')
    paths["store"].write_text(raw, encoding="utf-8")
    client = _client()
    resp = client.get("/api/desk/hypotheses")
    assert resp.status_code == 200, resp.text
    assert "NaN" not in resp.text
    assert "Infinity" not in resp.text
    data = resp.json()
    cand = data["hypotheses"][0]
    assert cand["metrics"]["avg_r_net"] is None
    assert cand["metrics"]["ci_low"] is None
    detail = client.get("/api/desk/hypotheses/h4_donchian20_swing")
    assert detail.status_code == 200
    assert "NaN" not in detail.text
    assert detail.json()["metrics"]["avg_r_net"] is None
