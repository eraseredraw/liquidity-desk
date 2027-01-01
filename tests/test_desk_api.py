"""desk_app API: все эндпоинты через TestClient (формы, 404, stale, settings)."""
from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from liquidity_desk.desk import journal
from liquidity_desk.desk.models import iso_utc

try:
    from fastapi.testclient import TestClient
except Exception:  # pragma: no cover - fallback when httpx/httpx2 недоступен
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


def _make_client(app):
    if TestClient is not None:
        return TestClient(app, base_url="http://127.0.0.1:8000",
                          client=("127.0.0.1", 50000))
    return _FallbackClient(app)


def _bars(n=80, end_ts=None, step=900, start_price=100.0):
    end_ts = end_ts or int(time.time() // step * step) - step
    out = []
    price = start_price
    for i in range(n):
        t = end_ts - (n - 1 - i) * step
        drift = 0.05 * ((i % 10) - 4.5)
        o = price
        c = price + drift
        h = max(o, c) + 0.2
        l = min(o, c) - 0.2
        out.append({"time": t, "open": o, "high": h, "low": l, "close": c,
                    "volume": 100.0 + i})
        price = c
    return out


def _write_cache(cache_dir: Path, symbol: str, tf: str, bars: list, *,
                 fetched_at: float | None = None, provider: str = "yahoo"):
    cache_dir.mkdir(parents=True, exist_ok=True)
    payload = {"symbol": symbol, "tf": tf, "provider": provider,
               "fetched_at": fetched_at if fetched_at is not None else time.time(),
               "bars": bars}
    (cache_dir / f"{symbol}_{tf}.json").write_text(
        json.dumps(payload), encoding="utf-8")


@pytest.fixture
def desk_env(tmp_path, monkeypatch):
    monkeypatch.setenv("LD_DESK_JOURNAL", str(tmp_path / "desk_predictions.jsonl"))
    monkeypatch.setenv("LD_DESK_SETTINGS", str(tmp_path / "desk_settings.json"))
    monkeypatch.setenv("LD_DESK_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("LD_DESK_BG", "0")
    monkeypatch.setenv("LD_DESK_NETWORK", "0")
    monkeypatch.setenv("LD_PAPER_STATE", str(tmp_path / "paper_state.json"))
    monkeypatch.setenv("LD_AGENT_EVENTS", str(tmp_path / "agent_events.jsonl"))
    monkeypatch.setenv("LD_D1_SIGNALS", str(tmp_path / "d1_signals.json"))
    monkeypatch.setenv("LD_MTF_SIGNALS", str(tmp_path / "mtf_signals.json"))
    monkeypatch.setenv("LD_SIGNALS_LOG", str(tmp_path / "signals_log.json"))

    now = datetime.now(timezone.utc)
    now_iso = iso_utc(now)
    today = now.strftime("%Y-%m-%d")

    settings = {
        "watchlist": ["BTCUSD", "EURUSD"],
        "timeframes": ["15m", "1h", "1d"],
        "alert_channels": ["telegram"],
        "locale": "ru",
        "risk": {"risk_per_trade_pct": 0.5, "daily_loss_limit_pct": 2.0,
                 "max_open_positions": 3},
    }
    (tmp_path / "desk_settings.json").write_text(
        json.dumps(settings), encoding="utf-8")

    bars = _bars(80)
    bars.insert(-3, {"time": bars[-4]["time"] + 1, "open": 0, "high": 0,
                     "low": 0, "close": 100.0, "volume": 0})
    _write_cache(tmp_path / "cache", "BTCUSD", "15m", bars)
    _write_cache(tmp_path / "cache", "BTCUSD", "1d", _bars(60, step=86400,
                                                          end_ts=int(now.timestamp()) - 3600))

    sigs = [
        {
            "id": "sig_active_btc", "symbol": "BTCUSD", "tf": "15m",
            "direction": "long", "rule_id": "orb_m15", "rule_version": "1",
            "setup_name": "ORB M15", "status": "active",
            "created_at_utc": now_iso, "known_at_utc": now_iso,
            "expires_at_utc": now_iso, "window_bars": 32,
            "entry": {"price": 100.0, "zone": None},
            "invalidation": {"price": 90.0, "reason": "stop"},
            "targets": [{"price": 120.0, "label": "TP1", "r": 2.0}],
            "rr": 2.0, "rationale": {"facts": [], "mechanism": "m",
                                     "rule_summary": "r", "invalidation_text": "i"},
            "stats": None, "context": None, "outcome": None,
            "source": "live", "rulebook_status": "probation",
        },
        {
            "id": "sig_tp_btc", "symbol": "BTCUSD", "tf": "15m",
            "direction": "long", "rule_id": "orb_m15", "rule_version": "1",
            "setup_name": "ORB M15", "status": "closed_tp",
            "created_at_utc": iso_utc(now.timestamp() - 300),
            "known_at_utc": iso_utc(now.timestamp() - 300),
            "expires_at_utc": now_iso, "window_bars": 32,
            "entry": {"price": 100.0, "zone": None},
            "invalidation": {"price": 90.0, "reason": "stop"},
            "targets": [{"price": 120.0, "label": "TP1", "r": 2.0}],
            "rr": 2.0, "rationale": {"facts": [], "mechanism": "m",
                                     "rule_summary": "r", "invalidation_text": "i"},
            "stats": None, "context": None, "source": "live",
            "outcome": {"exit_price": 120.0, "exit_at_utc": now_iso, "r": 1.95,
                        "mfe_r": 2.1, "mae_r": -0.2, "bars_to_target": 4,
                        "reason": "tp", "gross_r": 2.0, "cost_r": 0.05,
                        "costs_measured": False, "costs_source": "assumption"},
        },
        {
            "id": "sig_sl_eur", "symbol": "EURUSD", "tf": "15m",
            "direction": "short", "rule_id": "orb_m15", "rule_version": "1",
            "setup_name": "ORB M15", "status": "closed_sl",
            "created_at_utc": "2026-12-30T00:00:00Z",
            "known_at_utc": "2026-12-30T00:15:05Z",
            "expires_at_utc": "2026-12-30T08:15:00Z", "window_bars": 32,
            "entry": {"price": 1.1, "zone": None},
            "invalidation": {"price": 1.11, "reason": "stop"},
            "targets": [{"price": 1.08, "label": "TP1", "r": 2.0}],
            "rr": 2.0, "rationale": {"facts": [], "mechanism": "m",
                                     "rule_summary": "r", "invalidation_text": "i"},
            "stats": None, "context": None, "source": "backtest",
            "outcome": {"exit_price": 1.11, "exit_at_utc": "2026-12-30T03:00:00Z",
                        "r": -1.05, "mfe_r": 0.1, "mae_r": -1.0,
                        "bars_to_target": None, "reason": "sl", "gross_r": -1.0,
                        "cost_r": 0.05, "costs_measured": False,
                        "costs_source": "assumption"},
        },
    ]
    for sig in sigs:
        journal.record_signal(sig)

    paper = {"accounts": {
        "d1_breakout": {"orders": [{
            "id": "ord_d1_closed", "symbol": "BTCUSD", "side": "buy",
            "entry": 100.0, "stop": 90.0, "tp": 140.0, "rr": 4.0, "lots": 0.01,
            "status": "closed", "opened_at": "2026-12-20T00:00:00+00:00",
            "closed_at": "2026-12-22T00:00:00+00:00", "exit": 140.0,
            "close_reason": "tp", "gross_r": 4.0, "closed_r": 3.95,
            "cost_r": 0.05, "costs_measured": False, "costs_source": "assumption",
            "mfe_r": 4.1, "mae_r": -0.3, "strategy": "d1_breakout",
            "strategy_version": "1", "max_hold_bars": 20,
            "max_hold_timeframe": "1d", "hypothesis": "Donchian",
        }]},
        "lot_acceleration": {"orders": [{
            "id": "ord_ramp_1", "symbol": "BTCUSD", "side": "buy",
            "entry": 100.0, "stop": 105.0, "lots": 0.01, "status": "open",
            "signal": {"stop": 90.0}, "opened_at": now_iso,
            "costs_measured": False,
        }]},
    }}
    (tmp_path / "paper_state.json").write_text(json.dumps(paper), encoding="utf-8")
    return tmp_path


@pytest.fixture
def client(desk_env):
    from liquidity_desk import desk_app
    return _make_client(desk_app.app)


def test_health_shape_and_stale(client):
    r = client.get("/api/desk/health")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["server_time_utc"].endswith("Z")
    assert set(body["sentinel"]) >= {"alive", "last_beat_utc", "age_sec"}
    assert set(body["data"]) >= {"stale", "sources"}
    syms = {s["symbol"]: s for s in body["data"]["sources"]}
    assert syms["BTCUSD"]["stale"] is False
    assert syms["EURUSD"]["stale"] is True  # кэша нет — честный stale
    assert body["data"]["stale"] is True
    names = {s["name"] for s in body["services"]}
    assert {"desk_app", "sentinel"} <= names


def test_now_shape_instruments_and_active_signals(client):
    r = client.get("/api/desk/now")
    assert r.status_code == 200
    body = r.json()
    assert body["server_time_utc"].endswith("Z")
    summary = body["summary"]
    for key in ("armed", "triggered", "active", "closed_today",
                "today_realized_r", "open_risk_r", "next_event"):
        assert key in summary
    assert summary["active"] == 1
    assert summary["closed_today"] == 1
    assert summary["today_realized_r"] == pytest.approx(1.95)
    inst = {i["symbol"]: i for i in body["instruments"]}
    assert set(inst) == {"BTCUSD", "EURUSD"}
    btc = inst["BTCUSD"]
    for key in ("symbol", "name", "precision", "price", "change_24h_pct",
                "session", "kill_zone", "state", "active_signal_id",
                "last_signal", "nearest_level_up", "nearest_level_down",
                "data_age_sec", "stale"):
        assert key in btc
    assert btc["state"] == "active"
    assert btc["active_signal_id"] == "sig_active_btc"
    assert btc["price"] and btc["price"] > 0
    assert btc["stale"] is False
    assert inst["EURUSD"]["state"] == "quiet"
    assert inst["EURUSD"]["stale"] is True
    assert any(s["id"] == "sig_active_btc" for s in body["active_signals"])


def test_signals_list_filters_and_pagination(client):
    r = client.get("/api/desk/signals")
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 3
    assert len(body["items"]) == 3
    assert body["items"][0]["id"] == "sig_active_btc"  # новые сверху
    for item in body["items"]:
        assert "stats" in item and "rulebook_status" in item
    backtest_item = next(i for i in body["items"] if i["id"] == "sig_sl_eur")
    assert backtest_item["stats"]["n"] >= 1
    assert body["items"][0]["stats"]["n"] == 0  # live-сигнал не в backtest-статистике
    filtered = client.get("/api/desk/signals?status=closed_tp,closed_sl").json()
    assert filtered["total"] == 2
    assert {i["id"] for i in filtered["items"]} == {"sig_tp_btc", "sig_sl_eur"}
    by_sym = client.get("/api/desk/signals?symbol=EURUSD").json()
    assert by_sym["total"] == 1
    by_rule = client.get("/api/desk/signals?rule_id=orb_m15&limit=1&offset=1").json()
    assert by_rule["total"] == 3 and len(by_rule["items"]) == 1
    none = client.get("/api/desk/signals?rule_id=nope").json()
    assert none["total"] == 0 and none["items"] == []


def test_signal_detail_and_404(client):
    r = client.get("/api/desk/signals/sig_tp_btc")
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == "sig_tp_btc"
    assert body["outcome"]["r"] == 1.95
    assert body["server_time_utc"].endswith("Z")
    missing = client.get("/api/desk/signals/does_not_exist")
    assert missing.status_code == 404
    err = missing.json()
    assert err["error"]["code"] == "not_found"
    assert "does_not_exist" in err["error"]["message"]


def test_instrument_card_shape_and_404(client):
    r = client.get("/api/desk/instruments/BTCUSD")
    assert r.status_code == 200
    body = r.json()
    for key in ("symbol", "name", "precision", "price", "change_24h_pct",
                "server_time_utc", "freshness", "session", "kill_zone",
                "regime", "htf_bias", "microstructure", "levels", "zones",
                "candles", "signals", "context_notes"):
        assert key in body
    assert body["symbol"] == "BTCUSD" and body["precision"] == 2
    assert body["freshness"]["stale"] is False
    assert body["freshness"]["provider"] == "yahoo"
    assert body["freshness"]["last_bar_utc"].endswith("Z")
    assert body["regime"]["trend"] in ("range", "up", "down")
    assert body["htf_bias"] in ("bullish", "bearish", "neutral")
    assert set(body["microstructure"]) == {"spread_bps", "volume_vs_avg",
                                           "funding_pct", "oi_change_pct"}
    assert body["candles"]["tf"] == "15m"
    assert len(body["candles"]["bars"]) > 10
    for bar in body["candles"]["bars"]:
        assert bar["open"] > 0 and bar["high"] >= bar["low"]
        assert bar["time"].endswith("Z")
    assert set(body["levels"]) == {"up", "down"}
    assert len(body["levels"]["up"]) + len(body["levels"]["down"]) > 0
    assert any(s["id"] == "sig_active_btc" for s in body["signals"])
    assert isinstance(body["context_notes"], list) and body["context_notes"]

    stale = client.get("/api/desk/instruments/EURUSD").json()
    assert stale["freshness"]["stale"] is True
    assert stale["price"] is None
    assert stale["candles"]["bars"] == []
    unknown = client.get("/api/desk/instruments/NOPE")
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "not_found"


def test_accuracy_and_rulebook(client):
    r = client.get("/api/desk/accuracy")
    assert r.status_code == 200
    body = r.json()
    assert body["generated_at_utc"].endswith("Z")
    assert body["server_time_utc"].endswith("Z")
    assert body["groups"]
    g = body["groups"][0]
    for key in ("rule_id", "rule_version", "setup_name", "symbol", "tf", "n",
                "hit_rate", "hit_rate_ci", "oos_n", "oos_hit_rate", "avg_r",
                "avg_r_ci95", "oos_avg_r", "max_dd_r", "source",
                "avg_time_to_target_bars", "false_rate", "max_losing_streak",
                "verdict", "caveat"):
        assert key in g
    assert body["source"] == "backtest"
    assert g["source"] == "backtest"
    assert g["verdict"] == "insufficient"
    assert g["caveat"]
    assert len(g["avg_r_ci95"]) == 2
    assert g["max_dd_r"] <= 0
    filtered = client.get("/api/desk/accuracy?symbol=EURUSD").json()
    assert all(x["symbol"] == "EURUSD" for x in filtered["groups"])
    fwd = client.get("/api/desk/accuracy?source=forward").json()
    assert fwd["source"] == "forward"
    assert all(g["source"] == "forward" for g in fwd["groups"])
    assert all(g["symbol"] != "EURUSD" for g in fwd["groups"])  # backtest скрыт
    assert client.get("/api/desk/accuracy?source=bogus").status_code == 400

    rb = client.get("/api/desk/rulebook").json()
    assert rb["rules"]
    ids = {x["id"] for x in rb["rules"]}
    assert {"d1_breakout", "orb_m15", "pyramid_v1"} <= ids
    for rule in rb["rules"]:
        for key in ("id", "version", "name", "hypothesis", "mechanism",
                    "conditions", "target_rule", "invalidation_rule",
                    "window_bars", "tf", "status", "stats", "updated_at_utc"):
            assert key in rule
        assert rule["status"] in ("active", "probation", "retired")


def test_honesty_shape(client):
    r = client.get("/api/desk/honesty")
    assert r.status_code == 200
    body = r.json()
    assert body["verdict"] in ("valid", "caveats", "invalid")
    assert body["verdict"] == "caveats"
    assert isinstance(body["backtest_vs_paper"], list)
    strategies = {x["strategy"] for x in body["backtest_vs_paper"]}
    assert {"d1_breakout", "orb_m15", "pyramid_v1"} <= strategies
    for item in body["backtest_vs_paper"]:
        assert set(item) >= {"strategy", "period", "backtest", "paper", "diff_note"}
        assert set(item["backtest"]) >= {"trades", "hit_rate", "avg_r"}
        assert set(item["paper"]) >= {"trades", "hit_rate", "avg_r"}
    d1 = next(x for x in body["backtest_vs_paper"] if x["strategy"] == "d1_breakout")
    assert d1["backtest"]["trades"] > 0
    assert d1["paper"]["trades"] == 1
    assert body["data_health"]["ok"] is True
    assert isinstance(body["data_health"]["warnings"], list)
    cs = body["cost_sensitivity"]
    assert set(cs) >= {"gross_avg_r", "net_avg_r", "breakeven_cost_bps"}
    assert cs["gross_avg_r"] is not None
    assert body["notes"]


def test_ramp_endpoint_empty_and_with_chain(client, desk_env):
    r = client.get("/api/desk/ramp")
    assert r.status_code == 200
    body = r.json()
    assert set(body["summary"]) >= {"chains_active", "positive_risk_chains",
                                    "locked_r_total", "worst_case_r"}
    assert "mechanism" in body["rules"] and "be_rules" in body["rules"]
    ids = {c["id"] for c in body["chains"]}
    assert "paper_lot_acceleration_ord_ramp_1" in ids
    paper_chain = next(c for c in body["chains"]
                       if c["id"] == "paper_lot_acceleration_ord_ramp_1")
    assert paper_chain["positive_risk"] is True
    assert paper_chain["locked_r"] > 0
    assert paper_chain["limits"]["max_depth"] == 10
    assert body["summary"]["positive_risk_chains"] >= 1

    (desk_env / "agent_events.jsonl").write_text(json.dumps({
        "ts": "2027-01-01T00:00:00+00:00", "kind": "chain_candidate",
        "chain_id": "chain_api_1", "leg": 1, "side": "buy", "entry_ref": 100.0,
        "lot": 0.1, "sl": 90.0, "be_stop_on_leg_k": 100.0, "p_a": 0.0,
        "costs_measured": False,
    }) + "\n", encoding="utf-8")
    again = client.get("/api/desk/ramp").json()
    chain = next(c for c in again["chains"] if c["id"] == "chain_api_1")
    assert chain["state"] in ("candidate", "positive_risk")
    assert chain["legs"][0]["entry"] == 100.0
    assert chain["legs"][0]["status"] == "open"


def test_risk_endpoint(client):
    body = client.get("/api/desk/risk").json()
    assert body["server_time_utc"].endswith("Z")
    assert body["account"] == {
        "equity": 1000, "currency": "USD", "risk_per_trade_pct": 0.5,
        "daily_loss_limit_pct": 2.0, "max_open_positions": 3,
    }
    assert body["today"]["realized_r"] == pytest.approx(1.95)
    assert body["today"]["open_risk_r"] == 1.0
    assert body["today"]["trades_closed"] == 1
    assert body["today"]["daily_limit_r"] == 4.0
    assert body["today"]["used_r"] == 1.0  # открытый риск 1R; прибыль не увеличивает использование
    assert body["today"]["remaining_daily_r"] == 3.0


def test_settings_get_includes_available_symbols(client):
    r = client.get("/api/desk/settings")
    assert r.status_code == 200
    body = r.json()
    assert body["server_time_utc"].endswith("Z")
    assert body["locale"] == "ru"
    assert [w["symbol"] for w in body["watchlist"]] == ["BTCUSD", "EURUSD"]
    assert body["watchlist"][0]["name"] == "Bitcoin"
    assert body["watchlist"][0]["precision"] == 2
    assert len(body["available_symbols"]) == 10
    assert {"symbol", "name", "precision"} <= set(body["available_symbols"][0])
    assert "timeframes" in body and "alert_channels" in body and "risk" in body


def test_settings_post_partial_persists_and_returns_full(client, desk_env):
    r = client.post("/api/desk/settings", json={
        "watchlist": ["BTCUSD", {"symbol": "XAUUSD"}],
        "locale": "en",
        "risk": {"risk_per_trade_pct": 1.0, "max_open_positions": 2},
    })
    assert r.status_code == 200
    body = r.json()
    assert [w["symbol"] for w in body["watchlist"]] == ["BTCUSD", "XAUUSD"]
    assert body["locale"] == "en"
    assert body["risk"]["risk_per_trade_pct"] == 1.0
    assert body["risk"]["daily_loss_limit_pct"] == 2.0
    assert body["risk"]["max_open_positions"] == 2
    assert len(body["available_symbols"]) == 10
    assert body["server_time_utc"].endswith("Z")
    saved = json.loads((desk_env / "desk_settings.json").read_text(encoding="utf-8"))
    assert saved["locale"] == "en"
    again = client.get("/api/desk/settings").json()
    assert again["locale"] == "en"
    assert [w["symbol"] for w in again["watchlist"]] == ["BTCUSD", "XAUUSD"]


def test_settings_post_validation_and_origin(client):
    bad_sym = client.post("/api/desk/settings", json={"watchlist": ["NOPE"]})
    assert bad_sym.status_code == 400
    assert bad_sym.json()["error"]["code"] == "validation_error"
    bad_risk = client.post("/api/desk/settings",
                           json={"risk": {"risk_per_trade_pct": -1}})
    assert bad_risk.status_code == 400
    bad_tf = client.post("/api/desk/settings", json={"timeframes": ["99m"]})
    assert bad_tf.status_code == 400
    bad_json = client.post("/api/desk/settings", json=None)
    assert bad_json.status_code == 400
    evil = client.post("/api/desk/settings", json={"locale": "ru"},
                       headers={"Origin": "https://evil.example"})
    assert evil.status_code == 403
    assert evil.json()["error"]["code"] == "forbidden"


def test_static_root_vendor_and_unknown_api(client):
    root = client.get("/")
    assert root.status_code == 200
    assert "text/html" in root.headers.get("content-type", "")
    vendor = client.get("/vendor_lwc.js")
    assert vendor.status_code == 200
    assert "javascript" in vendor.headers.get("content-type", "")
    missing = client.get("/api/desk/unknown-endpoint")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


def test_validation_alias_matches_honesty(client):
    honesty = client.get("/api/desk/honesty")
    validation = client.get("/api/desk/validation")
    assert honesty.status_code == 200 and validation.status_code == 200
    assert set(validation.json()) == set(honesty.json())
    for key in ("verdict", "backtest_vs_paper", "data_health",
                "cost_sensitivity", "notes", "server_time_utc"):
        assert key in validation.json()
    assert "честн" not in json.dumps(validation.json(), ensure_ascii=False).lower()


def test_rulebook_has_positive_risk_pyramid_and_ramp_has_stats(client):
    book = client.get("/api/desk/rulebook").json()
    rule = next(r for r in book["rules"] if r["id"] == "positive_risk_pyramid")
    assert rule["status"] in ("active", "probation", "retired")
    assert "stats" in rule and "caveat" in rule["stats"]
    ramp_payload = client.get("/api/desk/ramp").json()
    assert "stats" in ramp_payload
    stats = ramp_payload["stats"]
    for key in ("n", "ramp_rate", "positive_risk_share", "avg_r",
                "max_dd_r", "worst_tail_r", "verdict", "caveat"):
        assert key in stats
