"""Phase E (S7): cancel API for pending orders + paper UI fields.

The paper page is a read/write surface over the deterministic paper engine:
pending orders can be cancelled explicitly, and the snapshot exposes order
type, fill, expiry, ambiguity and honest cost provenance for rendering.
"""

import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.trading.paper_engine as pe  # noqa: E402
import liquidity_desk.webui as webui  # noqa: E402


PRICES = {"GBPJPY": {"price": 206.2}, "USDJPY": {"price": 150.0},
          "EURUSD": {"price": 1.1}, "XAUUSD": {"price": 3600.0}}
FIXED_NOW = "2023-11-17T17:00:00+00:00"
T0 = 1_700_000_000


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "STATE", tmp_path / "paper_state.json")
    monkeypatch.setattr(pe, "_now", lambda: FIXED_NOW)
    monkeypatch.delenv(pe.PAPER_AUTO_ENV, raising=False)
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: None)


def _limit_req(**kw):
    req = {"symbol": "GBPJPY", "side": "buy", "type": "limit",
           "entry": 205.2, "stop": 204.2, "tp": 207.2, "risk_pct": 0.5,
           "expires_at": T0 + 48 * 3600, "setup_id": "setup-ui"}
    req.update(kw)
    return req


def test_cancel_route_cancels_pending_and_snapshot_reports_it():
    placed = pe.place_order(_limit_req(), PRICES)
    assert placed["ok"] is True
    order_id = placed["order"]["id"]
    assert placed["order"]["status"] == "pending"

    out = webui.paper_cancel(order_id, {"reason": "сетап отменён"})
    assert out["ok"] is True
    assert out["order"]["status"] == "cancelled"
    assert out["order"]["cancel_reason"] == "сетап отменён"
    assert out["order"]["cancelled_at"] == FIXED_NOW

    snap = pe.snapshot()
    order = next(o for o in snap["orders"] if o["id"] == order_id)
    assert order["status"] == "cancelled"
    assert snap["stats"]["cancelled"] == 1 and snap["stats"]["pending"] == 0
    assert snap["stats"]["execution_level"]["cancel_rate"] == 100.0
    # Terminal status is immutable.
    again = webui.paper_cancel(order_id, {})
    assert again["ok"] is False and "pending" in again["reason"]


def test_cancel_route_default_reason_and_open_or_missing_errors():
    placed = pe.place_order(_limit_req(), PRICES)
    out = webui.paper_cancel(placed["order"]["id"], {})
    assert out["ok"] is True and out["order"]["cancel_reason"] == "cancelled by owner"
    long_reason = "x" * 500
    placed2 = pe.place_order(_limit_req(symbol="EURUSD", entry=1.1,
                                        stop=1.09, tp=1.12), PRICES)
    out2 = webui.paper_cancel(placed2["order"]["id"], {"reason": long_reason})
    assert out2["ok"] is True and len(out2["order"]["cancel_reason"]) == 300

    market = pe.place_order({
        "symbol": "GBPJPY", "side": "buy", "entry": 206.2, "stop": 205.2,
        "tp": 208.2, "risk_pct": 0.5}, PRICES)
    assert market["ok"] is True
    open_res = webui.paper_cancel(market["order"]["id"], {})
    assert open_res["ok"] is False and "pending" in open_res["reason"]
    missing = webui.paper_cancel("no-such-order", {})
    assert missing["ok"] is False and "не найден" in missing["reason"]


def test_cancel_route_validates_body_types():
    placed = pe.place_order(_limit_req(), PRICES)
    order_id = placed["order"]["id"]
    with pytest.raises(HTTPException) as exc:
        webui.paper_cancel(order_id, "not-a-dict")
    assert exc.value.status_code == 422
    with pytest.raises(HTTPException) as exc2:
        webui.paper_cancel(order_id, {"reason": 123})
    assert exc2.value.status_code == 422
    # Invalid body never mutates the pending order.
    assert pe.locate_order(order_id)[1]["status"] == "pending"


def test_paper_page_exposes_cancel_controls_and_order_fields():
    html = (ROOT / "web" / "paper.html").read_text(encoding="utf-8")
    for needle in ("/cancel", "data-cancel", "expires_h", "setup_id",
                   "data-close", "fillCell", "costCell", "execStats"):
        assert needle in html
