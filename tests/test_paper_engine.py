"""Virtual trading terminal: deterministic engine + Risk Engine authority.

Isolated state file; no broker, no AI order authority, no invented prices.
"""

import json
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.trading.paper_engine as pe  # noqa: E402
import liquidity_desk.webui as webui  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "STATE", tmp_path / "paper_state.json")
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: None)


PRICES = {"GBPJPY": {"price": 206.2}, "USDJPY": {"price": 150.0},
          "EURUSD": {"price": 1.1}, "XAUUSD": {"price": 3600.0}}


def order_req(**kw):
    return {"symbol": "GBPJPY", "side": "buy", "entry": 206.2,
            "stop": 205.2, "tp": 208.2, "risk_pct": 0.5,
            "hypothesis": "hypothesis annotation", **kw}


def test_validate_uses_risk_engine_and_costs():
    d = pe.validate_order(pe._empty(), order_req(), PRICES)
    assert d["veto"] is False
    assert d["lots"] == pytest.approx(0.74)
    assert d["risk_pct"] == pytest.approx(0.5)
    assert d["rr"] == pytest.approx(2.0)
    assert d["guard"]["veto"] is False
    assert d["costs_measured"] is False
    assert d["cost_r"] > 0
    # Hard cap 2% from risk_guard/sizing.
    capped = pe.validate_order(pe._empty(), order_req(risk_pct=5.0), PRICES)
    assert capped["risk_pct"] <= 2.0 + 1e-9


def test_vetoes_geometry_holdout_duplicate_and_max_concurrent(monkeypatch):
    import liquidity_desk.core.trading_gates as trading_gates
    st = pe._empty()
    assert pe.validate_order(st, order_req(side="buy", stop=207.0))["veto"]
    gates = trading_gates.status()
    assert gates["XAUUSD"]["enabled"] is True
    gate_disabled = dict(gates)
    gate_disabled["XAUUSD"] = {"enabled": False, "reason": "тестовый holdout veto"}
    monkeypatch.setattr(trading_gates, "status", lambda force=False: gate_disabled)
    assert pe.validate_order(st, order_req(symbol="XAUUSD"))["veto"]
    assert "тестовый holdout veto" in pe.validate_order(st, order_req(symbol="XAUUSD"))["reason"]
    assert pe.validate_order(st, order_req(symbol="NOPE"))["veto"]
    assert pe.validate_order(st, order_req(side="hold"))["veto"]
    assert pe.validate_order(st, order_req(entry=-1))["veto"]

    first = pe.place_order(order_req(), PRICES)
    assert first["ok"] is True
    assert first["order"]["status"] == "open"
    assert first["order"]["hypothesis"] == "hypothesis annotation"
    assert first["order"]["marked_bars"] == []
    assert pe.validate_order(pe.load_state(), order_req(), PRICES)["reason"] == (
        "уже есть открытая вирт-позиция по символу")
    # Second instrument hits max_concurrent = 2 only after opening another;
    # here EURUSD is allowed by gates and should be second slot.
    second = pe.place_order(order_req(symbol="EURUSD", entry=1.1, stop=1.09,
                                      tp=1.12), PRICES)
    assert second["ok"] is True
    third = pe.validate_order(pe.load_state(), order_req(symbol="GBPUSD", entry=1.3,
                                                         stop=1.29, tp=1.32), PRICES)
    assert third["veto"] and "max_concurrent" in third["reason"]


def test_mark_to_bars_settles_sl_tp_once_and_updates_equity():
    order = pe.place_order(order_req(), PRICES)["order"]
    bars = [{"time": 100, "high": 206.5, "low": 206.0},
            {"time": 101, "high": 206.6, "low": 205.0},  # hits stop
            {"time": 102, "high": 209.0, "low": 206.0}]
    res = pe.mark_to_bars({"GBPJPY": bars}, PRICES)
    assert res["touched"] == 1 and res["open"] == 0
    snap = pe.snapshot()
    closed = snap["orders"][0]
    assert closed["status"] == "closed" and closed["close_reason"] == "sl"
    assert closed["exit"] == pytest.approx(205.2)
    assert closed["gross_r"] == pytest.approx(-1.0)
    assert closed["closed_r"] < closed["gross_r"]  # costs deducted
    assert closed["costs_measured"] is False
    assert snap["realized_r"] == pytest.approx(closed["closed_r"])
    assert snap["stats"]["closed"] == 1 and snap["stats"]["winrate"] == 0.0
    # Replay of the same bars must be a no-op.
    assert pe.mark_to_bars({"GBPJPY": bars}, PRICES)["touched"] == 0
    assert pe.snapshot()["stats"]["closed"] == 1


def test_tp_hit_and_conservative_both_hit_and_manual_close():
    a = pe.place_order(order_req(), PRICES)["order"]
    b = pe.place_order(order_req(symbol="EURUSD", entry=1.1, stop=1.09,
                                 tp=1.12), PRICES)["order"]
    # Both SL and TP inside one bar: conservative stop wins.
    pe.mark_to_bars({"GBPJPY": [{"time": 200, "high": 209.0, "low": 204.0}]}, PRICES)
    assert pe.snapshot()["orders"][1]["close_reason"] == "sl"
    # TP-only bar closes on target.
    pe.mark_to_bars({"EURUSD": [{"time": 201, "high": 1.13, "low": 1.095}]}, PRICES)
    closed = next(o for o in pe.snapshot()["orders"] if o["id"] == b["id"])
    assert closed["close_reason"] == "tp" and closed["gross_r"] > 0
    assert closed["closed_r"] < closed["gross_r"]

    c = pe.place_order(order_req(), PRICES)["order"]
    assert pe.close_order(c["id"], {})["ok"] is False
    done = pe.close_order(c["id"], PRICES)
    assert done["ok"] and done["order"]["close_reason"] == "manual"
    assert pe.close_order(c["id"], PRICES)["ok"] is False


def test_api_routes_and_paper_isolation(monkeypatch):
    monkeypatch.setattr(webui, "_paper_prices", lambda: PRICES)
    empty = webui.paper_snapshot()
    assert empty["status"] == "ok" and empty["stats"]["closed"] == 0
    assert "не заявляется" in empty["note"]
    assert not pe.STATE.exists()

    with pytest.raises(HTTPException):
        webui.paper_validate("not a dict")
    valid = webui.paper_validate(order_req())
    assert valid["veto"] is False and valid["lots"] > 0
    opened = webui.paper_open(order_req())
    assert opened["ok"] is True
    assert webui.paper_snapshot()["stats"]["open"] == 1
    assert webui.paper_mark()["touched"] == 0
    closed = webui.paper_close(opened["order"]["id"])["order"]
    assert closed["status"] == "closed"
    assert webui.paper_snapshot()["stats"]["closed"] == 1
    assert pe.STATE.is_file()
    # Legacy journal files are untouched (absent in a clean CI checkout).
    legacy = ROOT / "var" / "journal.json"
    if legacy.is_file():
        assert order_req()["hypothesis"] not in legacy.read_text(encoding="utf-8")


def test_paper_page_and_nav_wiring():
    html = (ROOT / "web" / "paper.html").read_text(encoding="utf-8")
    for asset in ("/tokens.css", "/components.css", "/i18n.js", "/mode.js", "/shell.js", "/strip.js"):
        assert asset in html
    assert "data-ld-strip" in html
    assert ":root" not in html
    assert webui.paper_page().status_code == 200
    shell = (ROOT / "web" / "shell.js").read_text(encoding="utf-8")
    i18n = (ROOT / "web" / "i18n.js").read_text(encoding="utf-8")
    assert '"/paper": "shell.page.paper"' in shell
    assert '"shell.nav.paper"' in shell
    assert i18n.count('"shell.nav.paper"') == 2
    assert i18n.count('"shell.page.paper"') == 2
