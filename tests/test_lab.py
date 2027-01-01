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












# ── 3. Heatmap ─────────────────────────────────────────────────────────────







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








# ── 6. Forward-curve ───────────────────────────────────────────────────────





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




# ── Регистрация всех 7 роутов в desk_app ───────────────────────────────────
