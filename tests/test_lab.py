"""Лаборатория (/api/desk/lab/*): калькулятор, what-if, heatmap, режим, Монте-Карло, форвард, диагностика."""
from __future__ import annotations

import asyncio
import json
import math
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from liquidity_desk.core import costs as costs_mod
from liquidity_desk.desk import lab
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

    def json(self):
        return json.loads(self.content.decode("utf-8"))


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


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("LD_DESK_JOURNAL", str(tmp_path / "journal.jsonl"))
    monkeypatch.setenv("LD_DESK_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("LD_DESK_FORWARD_STATE", str(tmp_path / "forward.json"))
    monkeypatch.setenv("LD_DESK_FORWARD_DAILY", str(tmp_path / "daily.json"))
    monkeypatch.setenv("LD_DESK_SETTINGS", str(tmp_path / "settings.json"))
    monkeypatch.delenv("LD_MEASURED_COSTS", raising=False)
    monkeypatch.setattr(costs_mod, "MEASURED_COSTS_PATH",
                        tmp_path / "no_costs_measured.json")
    monkeypatch.setenv("LD_DESK_NETWORK", "0")
    lab.clear_caches()
    yield tmp_path
    lab.clear_caches()


def _write_journal(path: Path, signals: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for sig in signals:
            fh.write(json.dumps(sig, ensure_ascii=False) + "\n")


def _write_settings(path: Path, symbols: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "watchlist": [{"symbol": s} for s in symbols],
        "timeframes": ["15m", "1d"],
    }), encoding="utf-8")


def _bars(n: int, end_ts: int, step: int = 900, start: float = 100.0,
          drift: float = 0.05) -> list[dict]:
    out = []
    price = start
    for i in range(n):
        t = end_ts - (n - 1 - i) * step
        wave = math.sin(i / 9.0) * 0.4
        o = price
        c = price + drift + wave
        h = max(o, c) + 0.25
        l = min(o, c) - 0.25
        out.append({"time": t, "open": o, "high": h, "low": l, "close": c,
                    "volume": 100.0 + i})
        price = c
    return out


def _write_cache(cache_dir: Path, symbol: str, tf: str, bars: list[dict],
                 provider: str = "mock") -> None:
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / f"{symbol}_{tf}.json").write_text(json.dumps({
        "symbol": symbol, "tf": tf, "provider": provider,
        "fetched_at": time.time(), "bars": bars,
    }), encoding="utf-8")


def _signal(i: int, *, rule="orb_m15", symbol="BTCUSD", tf="15m",
            hour=3, day=1, r=2.0, gross=None, reason="tp",
            source="backtest", atr=None, regime=None, status=None) -> dict:
    ts = datetime(2027, 1, 1, tzinfo=timezone.utc) + timedelta(days=day - 1)
    ts = ts.replace(hour=hour, minute=5, second=0)
    closed = reason in ("tp", "sl", "timeout", "invalidated")
    if status is None:
        status = f"closed_{reason}" if closed else "triggered"
    ctx: dict = {"strategy": rule}
    if atr is not None:
        ctx["atr"] = atr
    if regime is not None:
        ctx["regime"] = regime
    sig = {
        "id": f"sig_{i}_{rule}_{symbol}_{tf}",
        "rule_id": rule, "rule_version": "1", "setup_name": rule,
        "symbol": symbol, "tf": tf, "direction": "long",
        "status": status, "source": source,
        "known_at_utc": ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "created_at_utc": ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "entry": {"price": 100.0, "zone": None},
        "invalidation": {"price": 95.0, "reason": "stop"},
        "targets": [{"label": "TP1", "price": 110.0, "r": 2.0}],
        "rr": 2.0, "context": ctx, "rationale": {"facts": []},
        "outcome": None,
    }
    if closed:
        gross_v = (r + 0.05) if gross is None else gross
        sig["outcome"] = {
            "reason": reason, "r": r, "gross_r": gross_v, "cost_r": 0.05,
            "costs_measured": False, "costs_source": "assumption",
            "exit_at_utc": (ts + timedelta(hours=2)).strftime(
                "%Y-%m-%dT%H:%M:%SZ"),
            "exit_price": 110.0 if reason == "tp" else 95.0,
            "bars_to_target": 4 if reason == "tp" else None,
        }
    return sig


def _closed_sample(n: int = 40, wins: int = 36, **kw) -> list[dict]:
    out = []
    for i in range(n):
        hit = i < wins
        out.append(_signal(
            i, r=2.0 if hit else -1.05,
            reason="tp" if hit else "sl",
            day=1 + i // 8, hour=[3, 9, 15, 22][i % 4],
            atr=float(i + 1), **kw))
    return out


# ── 1. Калькулятор ─────────────────────────────────────────────────────────

def test_calc_long_full():
    res = lab.calc_trade(symbol="BTCUSD", entry=100.0, stop=95.0,
                         target=110.0, deposit=1000.0, risk_pct=1.0)
    assert res["side"] == "long"
    assert res["risk_distance"] == 5.0
    assert res["risk_pct_of_price"] == 5.0
    assert res["reward_distance"] == 10.0
    assert res["r_multiple"] == 2.0
    assert res["cost_bps"] == 2.0
    assert res["cost_price"] == pytest.approx(0.02)
    assert res["cost_r"] == pytest.approx(0.004)
    assert res["costs_measured"] is False
    assert res["costs_source"] == "assumption"
    assert res["breakeven_winrate"] == pytest.approx(1.004 / 3.0, abs=1e-4)
    assert res["net_r_at_target"] == pytest.approx(1.996)
    assert res["risk_amount"] == 10.0
    assert res["position_units"] == 2.0
    assert res["position_lots"] == 2.0
    assert res["position_notional"] == 200.0
    assert any("assumption" in w for w in res["warnings"])
    assert res["notes"]


def test_calc_short_and_side_inference():
    res = lab.calc_trade(symbol="EURUSD", entry=1.1, stop=1.105,
                         target=1.09, deposit=1000.0, risk_pct=1.0)
    assert res["side"] == "short"
    assert res["r_multiple"] == 2.0
    assert res["risk_distance"] == pytest.approx(0.005)
    assert res["position_units"] == pytest.approx(2000.0)
    assert res["position_lots"] == pytest.approx(0.02)
    assert res["position_notional"] == pytest.approx(2200.0)
    # без target и side — сторона выводится из стопа
    res2 = lab.calc_trade(symbol="BTCUSD", entry=100.0, stop=105.0)
    assert res2["side"] == "short"
    assert res2["r_multiple"] is None
    # явный side важнее target
    res3 = lab.calc_trade(symbol="BTCUSD", entry=100.0, stop=95.0,
                          target=110.0, side="long")
    assert res3["side"] == "long"


def test_calc_without_target():
    res = lab.calc_trade(symbol="XAUUSD", entry=2000.0, stop=1990.0)
    assert res["side"] == "long"
    assert res["target"] is None
    assert res["reward_distance"] is None
    assert res["r_multiple"] is None
    assert res["breakeven_winrate"] is None
    assert res["net_r_at_target"] is None
    assert res["cost_bps"] == 0.8
    assert res["position_units"] == pytest.approx(1.0)


def test_calc_invalid_inputs():
    with pytest.raises(lab.LabError):
        lab.calc_trade(symbol="BTCUSD", entry=0, stop=95)
    with pytest.raises(lab.LabError):
        lab.calc_trade(symbol="BTCUSD", entry=100, stop=100)
    with pytest.raises(lab.LabError):
        lab.calc_trade(symbol="BTCUSD", entry=100, stop=95, side="flat")
    with pytest.raises(lab.LabError):
        lab.calc_trade(symbol="BTCUSD", entry=100, stop=105, side="long")
    with pytest.raises(lab.LabError):
        lab.calc_trade(symbol="BTCUSD", entry=100, stop=95, target=90,
                       side="long")
    with pytest.raises(lab.LabError):
        lab.calc_trade(symbol="NOPE", entry=100, stop=95)
    with pytest.raises(lab.LabError):
        lab.calc_trade(symbol="BTCUSD", entry=100, stop=95, deposit=0)
    with pytest.raises(lab.LabError):
        lab.calc_trade(symbol="BTCUSD", entry=100, stop=95, risk_pct=101)
    err = lab.calc_trade
    with pytest.raises(lab.LabError) as exc:
        err(symbol="NOPE", entry=100, stop=95)
    assert exc.value.status_code == 404


def test_calc_route_errors_and_ok():
    c = _client()
    r = c.get("/api/desk/lab/calc?symbol=BTCUSD&entry=100&stop=95&target=110")
    assert r.status_code == 200
    body = r.json()
    assert body["side"] == "long" and body["r_multiple"] == 2.0
    r = c.get("/api/desk/lab/calc?symbol=BTCUSD&entry=abc&stop=95")
    assert r.status_code == 400
    assert isinstance(r.json()["error"], str)
    r = c.get("/api/desk/lab/calc?symbol=BTCUSD&stop=95")
    assert r.status_code == 400 and "entry" in r.json()["error"]
    r = c.get("/api/desk/lab/calc?symbol=ZZZ&entry=100&stop=95")
    assert r.status_code == 404 and "ZZZ" in r.json()["error"]


# ── 2. What-if ─────────────────────────────────────────────────────────────

def test_whatif_basic_active_and_equity():
    signals = _closed_sample(40, 36)
    res = lab.build_whatif(signals, source="backtest")
    assert res["total_in_journal"] == 40
    m = res["matched"]
    assert m["n"] == 40
    assert m["hit"] == pytest.approx(0.9)
    assert m["verdict"] == "active"
    assert m["oos_n"] == 12
    assert m["oos_avg_r_net"] > 0
    assert m["ci_low"] > 0
    assert m["avg_r_gross"] > m["avg_r_net"]
    assert m["total_r_net"] == pytest.approx(
        round(sum(float(s["outcome"]["r"]) for s in signals), 4))
    assert m["max_dd_r"] <= 0
    assert len(res["equity"]) == 40
    assert res["equity"][-1]["r"] == pytest.approx(m["total_r_net"])
    assert res["combos_tested"] >= 1
    assert "гипотеза" in res["multiple_testing_note"]
    assert res["available"]["regimes"] == []
    assert res["available"]["omitted"] == ["regime"]
    assert set(res["available"]["sessions"]) == {"asia", "london", "ny", "off"}
    assert res["available"]["vol"] == ["high", "low", "mid"]


def test_whatif_filters_session_vol_rule_symbol_tf():
    signals = _closed_sample(40, 36)
    res = lab.build_whatif(signals, session="asia", source="backtest")
    assert res["matched"]["n"] == 10
    assert res["filters"]["session"] == "asia"
    # ATR/цена 1..40%: тертили accuracy — cut_low=13 (13 шт), cut_high=27 (13 шт), mid 14
    res = lab.build_whatif(signals, vol="low", source="backtest")
    assert res["matched"]["n"] == 13
    res = lab.build_whatif(signals, vol="high", source="backtest")
    assert res["matched"]["n"] == 13
    res = lab.build_whatif(signals, vol="mid", source="backtest")
    assert res["matched"]["n"] == 14
    # комбинация фильтров
    res = lab.build_whatif(signals, session="asia", vol="low", source="backtest")
    assert res["matched"]["n"] >= 1
    res = lab.build_whatif(signals, rule="orb_m15", symbol="BTCUSD",
                           tf="15m", source="backtest")
    assert res["matched"]["n"] == 40
    res = lab.build_whatif(signals, rule="nope", source="backtest")
    assert res["matched"]["n"] == 0
    assert res["matched"]["verdict"] == "insufficient"
    assert res["equity"] == []
    with pytest.raises(lab.LabError):
        lab.build_whatif(signals, session="mars")


def test_whatif_verdict_gates():
    small = _closed_sample(10, 8)
    assert lab.build_whatif(small, source="backtest")["matched"]["verdict"] == "insufficient"
    neg = [_signal(i, r=-0.5, reason="sl", day=1 + i // 8, hour=3)
           for i in range(40)]
    res = lab.build_whatif(neg, source="backtest")
    assert res["matched"]["verdict"] == "no_edge"
    # положительное среднее, но широкий разброс → нижняя граница CI ≤ 0 → probation
    mixed = []
    for i in range(40):
        hit = i % 2 == 0
        mixed.append(_signal(i, r=1.5 if hit else -1.0,
                             reason="tp" if hit else "sl",
                             day=1 + i // 8, hour=3))
    res = lab.build_whatif(mixed, source="backtest")
    assert res["matched"]["avg_r_net"] > 0
    assert res["matched"]["ci_low"] <= 0
    assert res["matched"]["verdict"] == "probation"


def test_whatif_source_split_and_regime_absent():
    backtest = _closed_sample(40, 36)
    forward = [_signal(100 + i, source="forward", r=1.5, day=1,
                       hour=9) for i in range(2)]
    signals = backtest + forward
    res = lab.build_whatif(signals, source="all")
    assert res["matched"]["n"] == 42
    res_bt = lab.build_whatif(signals, source="backtest")
    assert res_bt["matched"]["n"] == 40
    res_fw = lab.build_whatif(signals, source="forward")
    assert res_fw["matched"]["n"] == 2
    assert res_fw["matched"]["verdict"] == "insufficient"
    # среза по режиму нет в журнале → пустой список и фильтр отклоняется 400
    with pytest.raises(lab.LabError) as exc:
        lab.build_whatif(signals, regime="trend_up")
    assert exc.value.status_code == 400
    assert exc.value.code == "regime_unavailable"
    assert "режим" in str(exc.value)
    base = lab.build_whatif(signals, source="all")
    assert base["available"]["regimes"] == []
    assert "regime" in base["available"]["omitted"]
    assert "Недоступные срезы: regime" in base["note"]
    with pytest.raises(lab.LabError):
        lab.build_whatif(signals, source="paper")


def test_whatif_regime_slice_when_context_has_regime():
    signals = [
        _signal(0, regime="trend_up", r=2.0, day=1, hour=3),
        _signal(1, regime="trend_up", r=2.0, day=1, hour=9),
        _signal(2, regime="range", r=-1.0, reason="sl", day=1, hour=15),
    ]
    res = lab.build_whatif(signals, regime="trend_up", source="backtest")
    assert res["available"]["regimes"] == ["range", "trend_up"]
    assert res["matched"]["n"] == 2
    res2 = lab.build_whatif(signals, regime="trend_down", source="backtest")
    assert res2["matched"]["n"] == 0
    # htf_bias тоже распознаётся как режим (как в accuracy._regime_of)
    htf = [_signal(10, regime="bullish", r=2.0, day=1, hour=3)]
    res3 = lab.build_whatif(htf, regime="trend_up", source="backtest")
    assert res3["available"]["regimes"] == ["trend_up"]
    assert res3["matched"]["n"] == 1


def test_whatif_route_cached_and_reads_journal():
    path = Path(Path(__import__("os").environ["LD_DESK_JOURNAL"]))
    _write_journal(path, _closed_sample(40, 36))
    c = _client()
    r = c.get("/api/desk/lab/whatif?source=backtest&session=asia")
    assert r.status_code == 200
    body = r.json()
    assert body["matched"]["n"] == 10
    assert body["total_in_journal"] == 40
    assert body["filters"]["session"] == "asia"
    r2 = c.get("/api/desk/lab/whatif?source=backtest&session=asia")
    assert r2.json() == body
    r3 = c.get("/api/desk/lab/whatif?session=mars")
    assert r3.status_code == 400 and isinstance(r3.json()["error"], str)
    r4 = c.get("/api/desk/lab/whatif?regime=trend_up")
    assert r4.status_code == 400
    assert r4.json()["code"] == "regime_unavailable"
    assert "режим" in r4.json()["error"]


# ── 3. Heatmap ─────────────────────────────────────────────────────────────

def test_heatmap_hours_and_dow():
    signals = _closed_sample(40, 36)
    res = lab.build_heatmap(signals)
    assert len(res["rows"]) == 24
    assert len(res["dow"]) == 7
    assert [r["hour"] for r in res["rows"]] == list(range(24))
    assert [d["dow"] for d in res["dow"]] == [1, 2, 3, 4, 5, 6, 7]
    assert sum(r["n"] for r in res["rows"]) == 40
    assert sum(d["n"] for d in res["dow"]) == 40
    for h in (3, 9, 15, 22):
        row = res["rows"][h]
        assert row["n"] == 10
        assert row["hit"] == pytest.approx(0.9)
        assert row["avg_r_net"] is not None
    assert res["rows"][0]["n"] == 0 and res["rows"][0]["hit"] is None
    assert res["rows"][0]["avg_r_net"] is None
    assert res["note"]
    # фильтр по правилу/символу
    other = [_signal(90, rule="d1_breakout", symbol="EURUSD", tf="1d",
                     hour=15, r=-1.0, reason="sl")]
    res2 = lab.build_heatmap(signals + other, rule="d1_breakout")
    assert sum(r["n"] for r in res2["rows"]) == 1
    assert res2["rows"][15]["n"] == 1
    res3 = lab.build_heatmap(signals + other, symbol="EURUSD")
    assert sum(r["n"] for r in res3["rows"]) == 1


def test_heatmap_empty_journal():
    res = lab.build_heatmap([])
    assert len(res["rows"]) == 24 and len(res["dow"]) == 7
    assert all(r["n"] == 0 and r["hit"] is None and r["avg_r_net"] is None
               for r in res["rows"])
    assert res["note"]


def test_heatmap_route():
    path = Path(Path(__import__("os").environ["LD_DESK_JOURNAL"]))
    _write_journal(path, _closed_sample(40, 36))
    r = _client().get("/api/desk/lab/heatmap?rule=orb_m15&symbol=BTCUSD")
    assert r.status_code == 200
    body = r.json()
    assert len(body["rows"]) == 24 and len(body["dow"]) == 7
    assert sum(x["n"] for x in body["rows"]) == 40


# ── 4. Режим рынка ─────────────────────────────────────────────────────────

def _fake_macro(ticker: str) -> dict:
    base = {"^VIX": 15.0, "DX-Y.NYB": 100.0, "^TNX": 4.0,
            "GC=F": 2000.0, "BTC-USD": 50000.0}[ticker]
    step = {"^VIX": 1.0, "DX-Y.NYB": 0.5, "^TNX": 0.05,
            "GC=F": 5.0, "BTC-USD": 500.0}[ticker]
    closes = [base + step * i for i in range(6)]
    return {"closes": closes, "provider": "mock", "stale": False}


def _prepare_symbol_cache(tmp_path: Path, symbols=("BTCUSD", "EURUSD")):
    now_ts = int(datetime.now(timezone.utc).timestamp() // 900 * 900)
    for idx, sym in enumerate(symbols):
        start = 100.0 + idx * 50.0
        _write_cache(tmp_path / "cache", sym, "15m",
                     _bars(3000, now_ts, 900, start=start,
                           drift=0.01 + idx * 0.002))
        daily = _bars(40, now_ts - now_ts % 86400, 86400, start=start,
                      drift=0.1)
        _write_cache(tmp_path / "cache", sym, "1d", daily)
    _write_settings(tmp_path / "settings.json", list(symbols))


def test_regime_with_mocked_macro(tmp_path, monkeypatch):
    _prepare_symbol_cache(tmp_path)
    calls = []

    def fetcher(ticker):
        calls.append(ticker)
        return _fake_macro(ticker)

    monkeypatch.setattr(lab, "_macro_fetcher", fetcher)
    c = _client()
    r = c.get("/api/desk/lab/regime")
    assert r.status_code == 200
    body = r.json()
    assert len(calls) == 5
    assert [m["key"] for m in body["macro"]] == [
        "VIX", "DXY", "US10Y", "XAU", "BTC"]
    vix = body["macro"][0]
    assert vix["value"] == 20.0
    assert vix["chg_1d_pct"] == pytest.approx(5.26, abs=0.01)
    assert vix["chg_1w_pct"] == pytest.approx(33.33, abs=0.01)
    assert vix["provider"] == "mock"
    assert vix["note"]
    gauge = body["risk_gauge"]
    assert 0 <= gauge["score"] <= 100
    assert gauge["label"] in ("risk_on", "neutral", "risk_off")
    comps = gauge["components"]
    assert len(comps) == 5
    total = 50.0 + sum(x["contribution"] for x in comps)
    assert gauge["score"] == pytest.approx(max(0.0, min(100.0, total)), abs=0.11)
    assert gauge["note"]
    syms = body["symbols"]
    assert [s["symbol"] for s in syms] == ["BTCUSD", "EURUSD"]
    for row in syms:
        assert row["price"] is not None
        assert row["chg_1d_pct"] is not None
        assert row["atr_pct"] is not None and row["atr_pct"] > 0
        assert row["atr_percentile"] is not None
        assert row["regime"] in ("trend_up", "trend_down", "range", None)
    corr = body["correlations"]
    assert corr["window"] == "30d" and corr["tf"] == "H1"
    assert corr["symbols"] == ["BTCUSD", "EURUSD"]
    assert len(corr["matrix"]) == 2
    assert corr["matrix"][0][0] == 1.0 and corr["matrix"][1][1] == 1.0
    assert len(body["sources"]) == 2
    assert set(body["sources"][0]) >= {"symbol", "provider", "stale", "age_sec"}
    assert isinstance(body["warnings"], list)
    # повторный запрос — из кэша TTL, провайдер не дёргается
    r2 = c.get("/api/desk/lab/regime")
    assert r2.status_code == 200
    assert len(calls) == 5


def test_regime_partial_macro_failure(tmp_path, monkeypatch):
    _prepare_symbol_cache(tmp_path)

    def fetcher(ticker):
        if ticker in ("^VIX", "GC=F"):
            raise RuntimeError("провайдер недоступен")
        return _fake_macro(ticker)

    monkeypatch.setattr(lab, "_macro_fetcher", fetcher)
    r = _client().get("/api/desk/lab/regime")
    assert r.status_code == 200
    body = r.json()
    by_key = {m["key"]: m for m in body["macro"]}
    assert by_key["VIX"]["value"] is None
    assert "нет данных" in by_key["VIX"]["note"]
    assert by_key["XAU"]["value"] is None
    assert by_key["DXY"]["value"] is not None
    comps = {c["key"]: c for c in body["risk_gauge"]["components"]}
    assert comps["vix_level"]["contribution"] == 0.0
    assert comps["vix_change"]["contribution"] == 0.0
    assert comps["gold_change"]["contribution"] == 0.0
    assert 0 <= body["risk_gauge"]["score"] <= 100
    assert any("VIX" in w for w in body["warnings"])


def test_regime_all_macro_fail_and_missing_symbol_bars(tmp_path, monkeypatch):
    _write_settings(tmp_path / "settings.json", ["DAX"])

    def fetcher(ticker):
        raise RuntimeError("сеть недоступна")

    monkeypatch.setattr(lab, "_macro_fetcher", fetcher)
    r = _client().get("/api/desk/lab/regime")
    assert r.status_code == 200
    body = r.json()
    assert all(m["value"] is None and m["note"] for m in body["macro"])
    assert body["symbols"][0]["symbol"] == "DAX"
    assert body["symbols"][0]["price"] is None
    assert body["correlations"]["symbols"] == []
    assert body["correlations"]["matrix"] == []
    assert any("DAX" in w for w in body["warnings"])
    assert len(body["warnings"]) >= 5


# ── 5. Монте-Карло ─────────────────────────────────────────────────────────

def test_montecarlo_determinism_and_stats():
    kw = dict(winrate=0.45, avg_win_r=2.0, avg_loss_r=-1.0, n_trades=100,
              deposit=1000.0, risk_pct=1.0, runs=2000, seed=42)
    a = lab.simulate_montecarlo(**kw)
    b = lab.simulate_montecarlo(**kw)
    assert a == b
    c = lab.simulate_montecarlo(**{**kw, "seed": 43})
    assert c["stats"]["mean_r"] != a["stats"]["mean_r"]
    st = a["stats"]
    assert st["p5_r"] <= st["median_r"] <= st["p95_r"]
    assert st["p5_r"] <= st["mean_r"] <= st["p95_r"] or st["p5_r"] <= st["p95_r"]
    assert 0.0 <= st["p_profit"] <= 1.0
    assert 0.0 <= st["p_ruin"] <= 1.0
    assert 0.0 <= st["p_dd_gt_10pct"] <= 1.0
    assert st["median_max_dd_pct"] >= 0.0
    assert sum(bin_["count"] for bin_ in a["histogram"]) == 2000
    assert a["params"]["runs"] == 2000 and a["params"]["seed"] == 42
    assert a["note"]


def test_montecarlo_ruin_and_loss_edges():
    # серия убытков при risk_pct=50 и пороге руины 60% — руина почти всегда
    res = lab.simulate_montecarlo(winrate=0.0, avg_win_r=1.0, avg_loss_r=-1.0,
                                  n_trades=5, deposit=1000.0, risk_pct=50.0,
                                  runs=100, seed=1, ruin_pct=60.0)
    assert res["stats"]["p_ruin"] == 1.0
    # без убытков руины нет
    res2 = lab.simulate_montecarlo(winrate=1.0, avg_win_r=1.0,
                                   avg_loss_r=-1.0, n_trades=20,
                                   deposit=1000.0, risk_pct=1.0,
                                   runs=100, seed=1)
    assert res2["stats"]["p_ruin"] == 0.0
    assert res2["stats"]["p_profit"] == 1.0
    # положительный avg_loss_r трактуется как -|avg_loss_r| с оговоркой
    res3 = lab.simulate_montecarlo(winrate=0.5, avg_win_r=1.0, avg_loss_r=1.0,
                                   n_trades=10, deposit=1000.0, risk_pct=1.0,
                                   runs=50, seed=5)
    assert res3["params"]["avg_loss_r"] == -1.0
    assert "положительным" in res3["note"]


def test_montecarlo_validation():
    base = dict(winrate=0.5, avg_win_r=2.0, avg_loss_r=-1.0, n_trades=10,
                deposit=1000.0, risk_pct=1.0, runs=50, seed=1)
    bad_cases = [
        {"winrate": 1.5}, {"winrate": -0.1}, {"avg_win_r": 0},
        {"avg_loss_r": 0}, {"n_trades": 0}, {"n_trades": 10001},
        {"deposit": -1}, {"risk_pct": 0}, {"risk_pct": 101},
        {"runs": 0}, {"runs": 50001}, {"ruin_pct": 0},
    ]
    for patch in bad_cases:
        with pytest.raises(lab.LabError):
            lab.simulate_montecarlo(**{**base, **patch})


def test_montecarlo_route_and_rule_mode():
    path = Path(Path(__import__("os").environ["LD_DESK_JOURNAL"]))
    _write_journal(path, _closed_sample(40, 36))
    c = _client()
    r = c.post("/api/desk/lab/montecarlo", json={
        "winrate": 0.5, "avg_win_r": 2.0, "avg_loss_r": -1.0,
        "n_trades": 50, "deposit": 1000, "risk_pct": 1, "runs": 200, "seed": 7})
    assert r.status_code == 200
    body = r.json()
    assert body["stats"]["p_profit"] >= 0
    assert sum(b["count"] for b in body["histogram"]) == 200
    r_bad = c.post("/api/desk/lab/montecarlo", json={"winrate": 0.5})
    assert r_bad.status_code == 400 and isinstance(r_bad.json()["error"], str)
    # режим rule/symbol: статистика из журнала
    r_rule = c.post("/api/desk/lab/montecarlo", json={
        "rule": "orb_m15", "symbol": "BTCUSD", "runs": 200, "seed": 7})
    assert r_rule.status_code == 200
    body_rule = r_rule.json()
    js = body_rule["params"]["journal_stats"]
    assert js["n"] == 40
    assert js["winrate"] == pytest.approx(0.9)
    assert js["avg_win_r"] == pytest.approx(2.0)
    assert js["avg_loss_r"] == pytest.approx(-1.05)
    assert body_rule["params"]["n_trades"] == 40
    assert "журнала" in body_rule["note"]
    r_missing = c.post("/api/desk/lab/montecarlo", json={
        "rule": "nope", "runs": 10})
    assert r_missing.status_code == 404 and "nope" in r_missing.json()["error"]


# ── 6. Forward-curve ───────────────────────────────────────────────────────

def test_forward_curve_empty_data(tmp_path):
    r = _client().get("/api/desk/lab/forward-curve")
    assert r.status_code == 200
    body = r.json()
    assert body["closed"] == []
    assert body["equity"] == []
    assert body["open"] == []
    assert body["summary"] == {"n_closed": 0, "total_r": 0.0,
                               "max_dd_r": 0.0, "n_open": 0}
    assert body["backtest_avg_r_net"] is None
    assert body["note"]


def test_forward_curve_with_forward_signals(tmp_path):
    now_ts = int(datetime.now(timezone.utc).timestamp() // 900 * 900)
    _write_cache(tmp_path / "cache", "BTCUSD", "15m",
                 _bars(60, now_ts, 900, start=105.0, drift=0.0))
    closed_tp = _signal(101, source="forward", r=2.0, reason="tp", hour=1)
    closed_sl = _signal(102, source="forward", r=-1.0, reason="sl", hour=2,
                        day=2)
    open_sig = _signal(103, source="forward", status="triggered", hour=3)
    backtest = _closed_sample(10, 8)
    path = Path(Path(__import__("os").environ["LD_DESK_JOURNAL"]))
    _write_journal(path, [closed_tp, closed_sl, open_sig] + backtest)
    r = _client().get("/api/desk/lab/forward-curve")
    assert r.status_code == 200
    body = r.json()
    assert body["summary"]["n_closed"] == 2
    assert body["summary"]["total_r"] == pytest.approx(1.0)
    assert body["summary"]["max_dd_r"] == pytest.approx(-1.0)
    assert body["summary"]["n_open"] == 1
    assert len(body["closed"]) == 2
    assert body["closed"][0]["rule"] == "orb_m15"
    assert body["equity"][-1]["r"] == pytest.approx(1.0)
    op = body["open"][0]
    assert op["side"] == "long"
    assert op["entry"] == 100.0 and op["stop"] == 95.0 and op["target"] == 110.0
    assert op["price_source"] == "cache"
    assert op["dist_to_stop_r"] is not None
    assert op["dist_to_target_r"] is not None
    assert op["opened_utc"]
    assert body["backtest_avg_r_net"] is not None


# ── 7. Диагностика ─────────────────────────────────────────────────────────

def test_diag_empty_data(tmp_path):
    _write_settings(tmp_path / "settings.json", ["BTCUSD"])
    r = _client().get("/api/desk/lab/diag")
    assert r.status_code == 200
    body = r.json()
    assert body["server_time_utc"]
    assert body["forward"]["alive"] is False
    assert body["forward"]["last_tick_utc"] is None
    assert body["forward"]["interval_sec"] == 300.0
    assert len(body["sources"]) == 1
    assert body["sources"][0]["symbol"] == "BTCUSD"
    assert body["sources"][0]["stale"] is True
    assert body["costs"]["measured"] is False
    assert body["costs"]["measured_any"] is False
    assert body["costs"]["symbols_measured"] == []
    assert "BTCUSD" in body["costs"]["symbols_assumption"]
    assert body["costs"]["source"] == "assumption"
    assert body["costs"]["coverage_note"]
    assert body["costs"]["symbol_sources"]["BTCUSD"] == "assumption"
    assert isinstance(body["notify"]["configured"], bool)
    assert body["journal"]["n"] == 0
    assert body["journal"]["backtest"] == 0
    assert body["journal"]["forward"] == 0
    assert body["journal"]["file"].endswith("journal.jsonl")


def test_diag_counts_and_forward_state(tmp_path):
    path = Path(Path(__import__("os").environ["LD_DESK_JOURNAL"]))
    now_dt = datetime.now(timezone.utc)
    _write_journal(path, _closed_sample(5, 4) + [
        _signal(50, source="forward", status="triggered"),
        _signal(51, source="forward", r=2.0, reason="tp"),
    ])
    state_path = Path(Path(__import__("os").environ["LD_DESK_FORWARD_STATE"]))
    state_path.write_text(json.dumps({
        "last_tick_utc": now_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "interval_sec": 300.0,
    }), encoding="utf-8")
    _write_settings(tmp_path / "settings.json", ["BTCUSD"])
    r = _client().get("/api/desk/lab/diag")
    assert r.status_code == 200
    body = r.json()
    assert body["forward"]["alive"] is True
    assert body["forward"]["interval_sec"] == 300.0
    assert body["journal"]["n"] == 7
    assert body["journal"]["backtest"] == 5
    assert body["journal"]["forward"] == 2


def test_whatif_new_rules_and_measured_costs():
    new_rules = ("session_extreme_raid", "equal_highs_lows_sweep", "vwap_reclaim")
    signals = []
    idx = 0
    for rid in new_rules:
        for i in range(12):
            hit = i < 6
            sig = _signal(idx, rule=rid, symbol="BTCUSD", tf="15m",
                          hour=[3, 9, 15, 22][i % 4], day=1 + i // 4,
                          r=2.0 if hit else -1.05,
                          reason="tp" if hit else "sl", atr=float(i + 1))
            sig["outcome"]["costs_measured"] = True
            sig["outcome"]["costs_source"] = "kraken-spread+binance_spot"
            signals.append(sig)
            idx += 1
    res = lab.build_whatif(signals, source="backtest")
    assert set(new_rules).issubset(set(res["available"]["rules"]))
    assert res["matched"]["n"] == 36
    assert res["matched"]["costs_measured"] is True
    for rid in new_rules:
        sub = lab.build_whatif(signals, rule=rid, source="backtest")
        assert sub["matched"]["n"] == 12
        assert sub["matched"]["verdict"] == "insufficient"
        assert sub["matched"]["costs_measured"] is True
    # срез по сессии/волатильности работает и на новых правилах
    sub = lab.build_whatif(signals, rule="vwap_reclaim", session="london",
                           source="backtest")
    assert sub["matched"]["n"] == 3
    # если в выборке есть неизмеренные сигналы — costs_measured=false
    unmeasured = _signal(900, rule="vwap_reclaim", symbol="EURUSD", tf="15m",
                         hour=9, r=1.0, atr=5.0)
    res_mix = lab.build_whatif(signals + [unmeasured], rule="vwap_reclaim",
                               source="backtest")
    assert res_mix["matched"]["n"] == 13
    assert res_mix["matched"]["costs_measured"] is False
    hm = lab.build_heatmap(signals, rule="session_extreme_raid")
    assert sum(r["n"] for r in hm["rows"]) == 12


def test_whatif_vol_unavailable_without_atr():
    signals = [_signal(i, r=2.0, day=1, hour=3) for i in range(5)]
    res = lab.build_whatif(signals, source="backtest")
    assert res["available"]["vol"] == []
    assert "vol" in res["available"]["omitted"]
    with pytest.raises(lab.LabError) as exc:
        lab.build_whatif(signals, vol="low", source="backtest")
    assert exc.value.code == "vol_unavailable"
    assert exc.value.status_code == 400


def _crafted_costs(measured_symbols, all_symbols_list, source="public-venues-kraken-binance"):
    symbols = {sym: {} for sym in all_symbols_list}
    assumption = sorted(set(all_symbols_list) - set(measured_symbols))
    return {
        "_meta": {
            "source": source,
            "measured": not assumption,
            "coverage": {
                "measured_symbols": sorted(measured_symbols),
                "assumption_symbols": assumption,
            },
            "note": "Измеренные издержки по покрытым символам; остальные — оценки.",
        },
        "defaults": {},
        "symbols": symbols,
        "_measured_symbols": sorted(measured_symbols),
        "_measured_sources": {sym: "kraken-spread+binance_spot"
                              for sym in measured_symbols},
    }


def test_diag_costs_partial_and_full_coverage(monkeypatch):
    crafted = _crafted_costs(["BTCUSD"], ["BTCUSD", "EURUSD", "XAUUSD"])
    monkeypatch.setattr(lab.costs_mod, "load_costs", lambda force=False: crafted)
    res = lab.build_diag()
    costs = res["costs"]
    assert costs["measured"] is False
    assert costs["measured_any"] is True
    assert costs["symbols_measured"] == ["BTCUSD"]
    assert costs["symbols_assumption"] == ["EURUSD", "XAUUSD"]
    assert costs["source"] == "public-venues-kraken-binance"
    assert "BTCUSD" in costs["coverage_note"]
    assert "допущение" in costs["coverage_note"]
    assert costs["symbol_sources"]["BTCUSD"] == "kraken-spread+binance_spot"
    assert costs["symbol_sources"]["EURUSD"] == "assumption"
    assert costs["note"]

    full = _crafted_costs(["BTCUSD", "EURUSD", "XAUUSD"],
                          ["BTCUSD", "EURUSD", "XAUUSD"])
    monkeypatch.setattr(lab.costs_mod, "load_costs", lambda force=False: full)
    res_full = lab.build_diag()
    assert res_full["costs"]["measured"] is True
    assert res_full["costs"]["measured_any"] is True
    assert res_full["costs"]["symbols_assumption"] == []
    assert "всех инструментов" in res_full["costs"]["coverage_note"]


# ── Регистрация всех 7 роутов в desk_app ───────────────────────────────────

def test_all_lab_routes_registered(tmp_path, monkeypatch):
    _prepare_symbol_cache(tmp_path)
    monkeypatch.setattr(lab, "_macro_fetcher", _fake_macro)
    c = _client()
    checks = [
        c.get("/api/desk/lab/calc?symbol=BTCUSD&entry=100&stop=95&target=110"),
        c.get("/api/desk/lab/whatif"),
        c.get("/api/desk/lab/heatmap"),
        c.get("/api/desk/lab/regime"),
        c.post("/api/desk/lab/montecarlo",
               json={"winrate": 0.5, "avg_win_r": 2.0, "avg_loss_r": -1.0,
                     "n_trades": 20, "runs": 50}),
        c.get("/api/desk/lab/forward-curve"),
        c.get("/api/desk/lab/diag"),
    ]
    for resp in checks:
        assert resp.status_code == 200, resp.content[:200]
    # неизвестный путь под /api/desk/lab/* отдаёт 404 от SPA-роутера
    assert c.get("/api/desk/lab/nope").status_code == 404
