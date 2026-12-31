"""Phase 1 paper lifecycle: independent ledgers, immutable snapshots, opt-in auto."""

import json
import sys
import time
from datetime import datetime, timedelta, timezone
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
    monkeypatch.delenv(pe.PAPER_AUTO_ENV, raising=False)
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: None)


PRICES = {"GBPJPY": {"price": 206.2}, "USDJPY": {"price": 150.0},
          "EURUSD": {"price": 1.1}, "XAUUSD": {"price": 3600.0}}


def order_req(**kw):
    return {"symbol": "GBPJPY", "side": "buy", "entry": 206.2,
            "stop": 205.2, "tp": 208.2, "risk_pct": 0.5,
            "hypothesis": "phase1 lifecycle", **kw}


def _legacy_state() -> dict:
    return {
        "version": 1,
        "equity": 100_000.0,
        "cash": 100_000.0,
        "realized_pnl": 0.0,
        "realized_r": 0.0,
        "orders": [{
            "id": "legacy-open-1", "opened_at": "2026-12-20T10:00:00+00:00",
            "status": "open", "symbol": "GBPJPY", "side": "buy",
            "entry": 206.2, "stop": 205.2, "tp": 208.2, "lots": 0.74,
            "rr": 2.0, "risk_pct": 0.5, "risk_money": 100.0,
            "cost_r": 0.02, "cost_money": 2.0,
            "costs_measured": False, "costs_source": "assumption",
            "hypothesis": "user legacy order", "hypothesis_source": "owner",
            "plan_source": "manual", "marked_bars": [],
            "closed_at": None, "exit": None, "close_reason": None,
            "gross_r": None, "closed_r": None, "pnl_usd": None,
        }],
        "events": [{"ts": "2026-12-20T10:00:00+00:00", "kind": "order_opened",
                    "id": "legacy-open-1"}],
        "created_at": "2026-12-20T09:00:00+00:00",
        "updated_at": "2026-12-20T10:00:00+00:00",
    }


def _signal(signal_id="sig-1", **kw):
    bar = int(time.time()) // 3600 * 3600 - 3600
    base = {
        "signal_id": signal_id, "symbol": "GBPJPY", "side": "buy",
        "entry": 206.2, "stop": 205.2, "tp": 208.2, "risk_pct": 0.5,
        "bar_time": bar, "hypothesis": "auto paper",
    }
    base.update(kw)
    return base


def _quality(signal, **kw):
    return {"ok": True, "symbol": signal["symbol"],
            "bar_time": signal["bar_time"], "price": signal["entry"],
            "provider": "yahoo", "source_symbol": "GBPJPY=X",
            "instrument_fidelity": "exact", **kw}


def _flat_prices():
    return {key: value["price"] for key, value in PRICES.items()}


def test_legacy_state_migrates_in_memory_without_rewriting_or_losing_position():
    pe.STATE.write_text(json.dumps(_legacy_state(), ensure_ascii=False, indent=2),
                        encoding="utf-8")
    before = pe.STATE.read_text(encoding="utf-8")

    state = pe.load_state()
    snap = pe.snapshot()
    assert pe.STATE.read_text(encoding="utf-8") == before  # read-only load
    assert state["version"] == 2
    assert snap["account"] == "single_entry"
    assert snap["stats"]["open"] == 1 and snap["stats"]["closed"] == 0
    assert snap["orders"][0]["id"] == "legacy-open-1"
    assert snap["orders"][0]["hypothesis"] == "user legacy order"
    assert snap["cash"] == pytest.approx(100_000.0)
    assert snap["accounts"]["lot_acceleration"]["open"] == 0
    assert snap["accounts"]["lot_acceleration"]["equity"] == pe.EQUITY_DEFAULT

    # A trade on the other independent ledger must not consume or rewrite the
    # legacy position/cash of single_entry.
    placed = pe.place_order(order_req(symbol="EURUSD", entry=1.1, stop=1.09,
                                      tp=1.12), PRICES, account="lot_acceleration")
    assert placed["ok"] is True and placed["account"] == "lot_acceleration"

    single = pe.snapshot("single_entry")
    lot = pe.snapshot("lot_acceleration")
    assert single["stats"]["open"] == 1
    assert [o["id"] for o in single["orders"]] == ["legacy-open-1"]
    assert single["cash"] == pytest.approx(100_000.0)
    assert lot["stats"]["open"] == 1
    assert lot["orders"][0]["symbol"] == "EURUSD"
    raw = json.loads(pe.STATE.read_text(encoding="utf-8"))
    assert raw["orders"][0]["id"] == "legacy-open-1"
    assert raw["accounts"]["lot_acceleration"]["orders"][0]["symbol"] == "EURUSD"


def test_independent_ledgers_settlement_and_stats_are_isolated():
    first = pe.place_order(order_req(), PRICES)["order"]
    second = pe.place_order(
        order_req(symbol="EURUSD", entry=1.1, stop=1.09, tp=1.12),
        PRICES, account="lot_acceleration")["order"]

    closed = pe.close_order(first["id"], PRICES)
    assert closed["ok"] and closed["account"] == "single_entry"
    single = pe.snapshot("single_entry")
    lot = pe.snapshot("lot_acceleration")
    assert single["stats"]["closed"] == 1 and single["stats"]["open"] == 0
    assert single["cash"] < 100_000.0  # cost charged on zero gross move
    assert lot["stats"]["closed"] == 0 and lot["stats"]["open"] == 1
    assert lot["cash"] == pytest.approx(100_000.0)
    assert lot["realized_r"] == 0.0
    assert lot["orders"][0]["id"] == second["id"]
    assert pe.close_order(second["id"], PRICES)["account"] == "lot_acceleration"

    # mark_to_bars on the default ledger must not touch lot_acceleration.
    a = pe.place_order(order_req(symbol="EURUSD", entry=1.1, stop=1.09,
                                 tp=1.12), PRICES)["order"]
    opened = datetime.fromisoformat(a["opened_at"])
    bar_time = int((opened + timedelta(seconds=5)).timestamp())
    bars = {"EURUSD": [{"time": bar_time, "high": 1.13, "low": 1.095}]}
    assert pe.mark_to_bars(bars, PRICES, account="single_entry")["touched"] == 1
    assert pe.snapshot("single_entry")["stats"]["closed"] == 2
    assert pe.snapshot("lot_acceleration")["stats"]["closed"] == 1

    all_result = pe.mark_to_bars({}, PRICES, account="all")
    assert set(all_result["accounts"]) == {"single_entry", "lot_acceleration", "d1_breakout", "intraday"}


def test_order_freezes_strategy_version_signal_and_data_quality():
    signal = {"signal_id": "manual-sig-1", "source": "test",
              "features": {"score": 72}}
    quality = {"ok": True, "provider": "yahoo", "bar_time": 1000, "price": 206.2}
    placed = pe.place_order(
        order_req(signal=signal, data_quality=quality, signal_id="manual-sig-1"),
        PRICES, account="lot_acceleration")
    assert placed["ok"] is True
    order = placed["order"]
    assert order["strategy"] == "lot_acceleration"
    assert order["strategy_version"] == pe.STRATEGY_VERSIONS["lot_acceleration"]
    assert order["signal_id"] == "manual-sig-1"

    # Caller-side mutation after submission must not alter the stored snapshot.
    signal["features"]["score"] = 1
    quality["ok"] = False
    stored = pe.snapshot("lot_acceleration")["orders"][0]
    assert stored["signal"]["features"]["score"] == 72
    assert stored["data_quality"]["ok"] is True

    # Settlement keeps the immutable metadata.
    done = pe.close_order(order["id"], PRICES)["order"]
    assert done["strategy"] == "lot_acceleration"
    assert done["signal"]["features"]["score"] == 72
    assert done["strategy_version"] == pe.STRATEGY_VERSIONS["lot_acceleration"]

    # A strategy cannot be routed into the wrong independent ledger.
    wrong = pe.place_order(order_req(strategy="lot_acceleration"), PRICES)
    assert wrong["veto"] is True and "не соответствует счёту" in wrong["reason"]
    default = pe.place_order(order_req(symbol="EURUSD", entry=1.1, stop=1.09,
                                       tp=1.12), PRICES)["order"]
    assert default["strategy"] == "single_entry"
    assert default["strategy_version"] == pe.STRATEGY_VERSIONS["single_entry"]
    assert "signal" in default and "signal_id" in default


def test_auto_lifecycle_is_disabled_by_default():
    result = pe.process_signal(_signal(), _flat_prices(), data_quality={})
    assert result["ok"] is True and result["status"] == "disabled"
    assert result["opened"] is False
    assert not pe.STATE.exists()
    snap = pe.snapshot()
    assert snap["stats"]["open"] == 0
    assert snap["stats"]["signals"]["total"] == 0


def test_auto_lifecycle_opens_dedupes_and_keeps_ledgers_independent():
    signal = _signal("auto-open-1")
    quality = _quality(signal)
    now = signal["bar_time"] + 3610
    result = pe.process_signal(signal, _flat_prices(), data_quality=quality,
                               now=now, enabled=True)
    assert result["ok"] is True and result["status"] == "opened"
    assert result["opened"] is True
    order = result["order"]
    assert order["strategy"] == "single_entry"
    assert order["strategy_version"] == pe.STRATEGY_VERSIONS["single_entry"]
    assert order["signal_id"] == "auto-open-1"
    assert order["signal"]["symbol"] == "GBPJPY"
    assert order["data_quality"]["provider"] == "yahoo"
    assert order["plan_source"] == "auto:single_entry"

    again = pe.process_signal(signal, _flat_prices(), data_quality=quality,
                              now=now, enabled=True)
    assert again["ok"] is True and again["status"] == "duplicate"
    assert again["opened"] is False and again["order_id"] == order["id"]
    assert pe.snapshot()["stats"]["open"] == 1
    assert pe.snapshot()["stats"]["signals"]["opened"] == 1

    conflict = dict(signal, stop=205.5)
    bad = pe.process_signal(conflict, _flat_prices(), data_quality=quality,
                            now=now, enabled=True)
    assert bad["ok"] is False and bad["status"] == "conflict"
    assert pe.snapshot()["stats"]["open"] == 1

    lot = pe.process_signal(_signal("auto-lot-1", bar_time=signal["bar_time"]),
                            _flat_prices(), data_quality=quality, now=now,
                            enabled=True, account="lot_acceleration")
    assert lot["ok"] is True and lot["opened"] is True
    assert lot["order"]["strategy"] == "lot_acceleration"
    assert pe.snapshot("single_entry")["stats"]["open"] == 1
    assert pe.snapshot("lot_acceleration")["stats"]["open"] == 1

    wrong = pe.process_signal(
        _signal("auto-wrong-1", strategy="single_entry",
                bar_time=signal["bar_time"]),
        _flat_prices(), data_quality=quality, now=now,
        enabled=True, account="lot_acceleration")
    assert wrong["ok"] is False and wrong["status"] == "rejected"
    assert "не соответствует счёту" in wrong["reason"]
    assert pe.snapshot("lot_acceleration")["stats"]["open"] == 1


def test_auto_lifecycle_expired_missed_and_rejected_signals_never_open():
    bar = int(time.time()) // 3600 * 3600 - 3600
    now = bar + 3610

    expired = _signal("sig-expired", bar_time=bar)
    res = pe.process_signal(expired, _flat_prices(),
                            data_quality=_quality(expired),
                            now=bar + 7200, enabled=True)
    assert res["ok"] is False and res["status"] == "expired"

    missed = _signal("sig-missed", bar_time=bar)
    res = pe.process_signal(missed, _flat_prices(),
                            data_quality=_quality(missed, bar_time=bar + 3600),
                            now=now, enabled=True)
    assert res["ok"] is False and res["status"] == "missed"

    no_quality = _signal("sig-noq", bar_time=bar)
    res = pe.process_signal(no_quality, _flat_prices(),
                            data_quality={"ok": False, "reason": "снимок устарел"},
                            now=now, enabled=True)
    assert res["status"] == "rejected" and "качество данных" in res["reason"]

    moved = _signal("sig-moved", bar_time=bar)
    res = pe.process_signal(moved, _flat_prices(),
                            data_quality=_quality(moved, price=206.3),
                            now=now, enabled=True)
    assert res["status"] == "rejected" and "не совпадает" in res["reason"]

    # Risk Engine authority: missing USDJPY conversion must veto even an
    # otherwise valid signal/quality pair.
    risk = _signal("sig-risk", bar_time=bar)
    no_fx = {"GBPJPY": 206.2, "EURUSD": 1.1}
    res = pe.process_signal(risk, no_fx, data_quality=_quality(risk),
                            now=now, enabled=True)
    assert res["status"] == "rejected" and "USDJPY" in res["reason"]

    snap = pe.snapshot()
    assert snap["stats"]["open"] == 0 and snap["stats"]["closed"] == 0
    signals = snap["stats"]["signals"]
    assert signals["total"] == 5
    assert signals["expired"] == 1 and signals["missed"] == 1
    assert signals["rejected"] == 3 and signals["opened"] == 0


def test_auto_lifecycle_and_paper_settlement_survive_restart_recovery():
    signal = _signal("sig-recovery")
    quality = _quality(signal)
    now = signal["bar_time"] + 3610
    opened = pe.process_signal(signal, _flat_prices(), data_quality=quality,
                               now=now, enabled=True)
    order = opened["order"]

    # Simulate restart: every later read comes from the persisted state file.
    reopened_state = pe.load_state()
    assert reopened_state["orders"][0]["id"] == order["id"]
    assert reopened_state["signals"][0]["signal_id"] == "sig-recovery"

    ts = int((datetime.fromisoformat(order["opened_at"])
              + timedelta(seconds=5)).timestamp())
    bars = {"GBPJPY": [{"time": ts, "high": 209.0, "low": 206.0}]}
    marked = pe.mark_to_bars(bars, PRICES)
    assert marked["touched"] == 1
    snap = pe.snapshot()
    assert snap["stats"]["closed"] == 1
    closed = snap["orders"][0]
    assert closed["close_reason"] == "tp"
    assert closed["signal_id"] == "sig-recovery"
    assert closed["strategy"] == "single_entry"
    assert snap["signals"][0]["status"] == "opened"
    assert snap["signals"][0]["order_id"] == order["id"]

    # Replaying the same bar/signal after restart is a no-op, not a duplicate.
    assert pe.mark_to_bars(bars, PRICES)["touched"] == 0
    again = pe.process_signal(signal, _flat_prices(), data_quality=quality,
                              now=now, enabled=True)
    assert again["status"] == "duplicate" and again["order_id"] == order["id"]
    assert pe.snapshot()["stats"]["closed"] == 1
    assert pe.snapshot()["stats"]["signals"]["total"] == 1


def test_auto_lifecycle_requires_explicit_opt_in_and_explicit_false_overrides_env(monkeypatch):
    signal = _signal("sig-env-1")
    quality = _quality(signal)
    now = signal["bar_time"] + 3610
    monkeypatch.setenv(pe.PAPER_AUTO_ENV, "1")
    forced_off = pe.process_signal(signal, _flat_prices(), data_quality=quality,
                                   now=now, enabled=False)
    assert forced_off["status"] == "disabled" and not pe.STATE.exists()
    opened = pe.process_signal(signal, _flat_prices(), data_quality=quality, now=now)
    assert opened["ok"] is True and opened["status"] == "opened"
    assert pe.snapshot()["stats"]["open"] == 1


def test_webui_paper_accounts_are_routed_and_isolated(monkeypatch):
    cache = {
        "symbol": "GBPJPY", "interval": "1h", "fetched_at": int(time.time()),
        "provider": "yahoo", "source_symbol": "GBPJPY=X",
        "instrument_fidelity": "exact",
        "candles": [{"time": int(time.time()) // 3600 * 3600 - 7200,
                     "open": 206.2, "high": 206.4, "low": 206.0, "close": 206.2}],
    }
    monkeypatch.setattr(webui, "_paper_prices", lambda: PRICES)
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: cache)

    with pytest.raises(HTTPException):
        webui.paper_snapshot("nope")
    with pytest.raises(HTTPException):
        webui.paper_open({**order_req(), "account": "nope"})
    with pytest.raises(HTTPException):
        webui.paper_validate({**order_req(), "account": "nope"})
    with pytest.raises(HTTPException):
        webui.paper_close("missing", account="nope")

    opened = webui.paper_open({**order_req(), "account": "lot_acceleration"})
    assert opened["ok"] is True and opened["order"]["account"] == "lot_acceleration"
    assert opened["order"]["data_quality"]["ok"] is True
    assert webui.paper_snapshot()["stats"]["open"] == 0
    lot = webui.paper_snapshot("lot_acceleration")
    assert lot["stats"]["open"] == 1 and lot["account"] == "lot_acceleration"

    marked = webui.paper_mark()
    assert marked["touched"] == 0
    assert set(marked["accounts"]) == {"single_entry", "lot_acceleration", "d1_breakout", "intraday"}

    closed = webui.paper_close(opened["order"]["id"])
    assert closed["ok"] is True and closed["account"] == "lot_acceleration"
    assert webui.paper_snapshot("lot_acceleration")["stats"]["closed"] == 1
    assert webui.paper_snapshot()["stats"]["closed"] == 0
