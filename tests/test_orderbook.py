"""Deterministic tests for the offline L2 order-book analytics foundation."""

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

import liquidity_desk.data.orderbook as ob  # noqa: E402
from liquidity_desk import webui  # noqa: E402


def _event(kind, ts, **kw):
    return {
        "kind": kind,
        "ts": ts,
        "exchange": "kraken",
        "symbol": "EURUSD",
        "asset_class": "forex",
        "source": "operator_export",
        **kw,
    }


def _snap(ts, seq, bids=((100.0, 2.0), (99.9, 3.0)), asks=((100.1, 1.0), (100.2, 4.0))):
    return _event("snapshot", ts, sequence=seq, bids=list(bids), asks=list(asks))


def test_unavailable_by_default_and_api_has_no_dataset(monkeypatch):
    res = ob.analyze_orderbook([])
    assert res["status"] == "UNAVAILABLE"
    assert res["usable"] is False
    assert res["metrics"] is None
    assert res["read_only"] is True
    assert res["production_change_allowed"] is False
    monkeypatch.delenv(ob.ENV_DATA, raising=False)
    body = webui.orderbook_data()
    assert body["configured_dataset"] is False
    assert body["orderbook"]["status"] == "UNAVAILABLE"
    assert body["orderbook"]["reasons"] == ["no_local_l2_dataset"]


def test_valid_snapshots_metrics_and_source():
    events = [
        _snap(1000.0, 1, bids=((100.0, 2.0), (99.9, 3.0)), asks=((100.1, 1.0), (100.2, 4.0))),
        _snap(1001.0, 2, bids=((100.0, 4.0), (99.9, 3.0)), asks=((100.1, 1.0), (100.2, 4.0))),
    ]
    res = ob.analyze_orderbook(events, now=1001.0, depth_levels=2)
    assert res["status"] == "VALID"
    assert res["usable"] is True
    assert res["metrics_suppressed"] is False
    assert res["source"] == {"exchange": "kraken", "symbol": "EURUSD",
                             "asset_class": "forex", "source": "operator_export"}
    assert res["event_counts"] == {"snapshot": 2, "delta": 0, "trade": 0}
    m = res["metrics"]
    # mid = 100.05, microprice = (100*1 + 100.1*4)/5 = 100.08
    assert m["top_of_book"]["mid"] == pytest.approx(100.05)
    assert m["top_of_book"]["microprice"] == pytest.approx(100.08)
    assert m["top_of_book"]["microprice_bias_bps"] > 0
    assert m["top_of_book"]["spread"] == pytest.approx(0.1)
    assert m["depth_imbalance"]["by_depth"]["1"]["imbalance"] == pytest.approx(0.6)
    assert m["depth_imbalance"]["by_depth"]["2"]["imbalance"] == pytest.approx(1.0 / 6.0)
    assert m["depth_imbalance"]["imbalance_change_latest"] > 0
    # bid qty +2, ask unchanged -> level1 OFI +2
    assert m["ofi"]["level1_latest"] == pytest.approx(2.0)
    assert m["ofi"]["level1_cumulative"] == pytest.approx(2.0)
    assert m["ofi"]["observations"] == 1
    assert m["trade_flow"] is None
    assert "Executed trade prints" in res["data_requirements"]["trade_flow"]


def test_delta_updates_and_trade_flow():
    events = [
        _snap(1000.0, 1),
        _event("delta", 1000.5, sequence=2, side="bid", price=100.0, size=5.0),
        _event("trade", 1000.6, price=100.1, size=3.0, side="buy"),
        _event("delta", 1000.7, sequence=3, side="ask", price=100.1, size=0.0),
        _event("trade", 1000.8, price=100.1, size=2.0, side="sell"),
    ]
    res = ob.analyze_orderbook(events, now=1001.0)
    assert res["status"] == "VALID"
    assert res["event_counts"] == {"snapshot": 1, "delta": 2, "trade": 2}
    m = res["metrics"]
    assert m["top_of_book"]["best_bid"] == 100.0
    assert m["top_of_book"]["best_ask"] == 100.2
    assert m["ofi"]["observations"] == 2
    assert m["ofi"]["level1_cumulative"] == pytest.approx(4.0)  # +3 bid, +1 ask removal
    assert m["trade_flow"]["buy_volume"] == 3.0
    assert m["trade_flow"]["sell_volume"] == 2.0
    assert m["trade_flow"]["delta"] == 1.0
    assert m["trade_flow"]["trade_count"] == 2
    assert m["trade_flow"]["heuristic"] is True


def test_quality_statuses_suppress_metrics():
    base = _snap(1000.0, 1)
    nxt = _snap(1001.0, 2, bids=((100.05, 3.0),), asks=((100.1, 1.0),))
    crossed = _snap(1002.0, 3, bids=((100.3, 1.0),), asks=((100.2, 1.0),))

    stale = ob.analyze_orderbook([base], now=1010.0, stale_after_s=5.0)
    assert stale["status"] == "STALE"
    assert stale["metrics"] is None
    assert stale["metrics_suppressed"] is True

    gap = ob.analyze_orderbook([base, _snap(1001.0, 4)], now=1001.0)
    assert gap["status"] == "DESYNCED"
    assert "sequence_gap" in gap["reasons"]
    assert gap["metrics"] is None

    ooo = ob.analyze_orderbook([nxt, base], now=1001.0)
    assert ooo["status"] == "DESYNCED"
    assert "out_of_order_timestamp" in ooo["reasons"]

    xbook = ob.analyze_orderbook([base, crossed], now=1002.0)
    assert xbook["status"] == "INCOMPLETE"
    assert "crossed_or_locked_book" in xbook["reasons"]
    assert xbook["metrics"] is None

    bad = ob.analyze_orderbook([base, {"kind": "snapshot", "ts": 1001.0}], now=1001.0)
    assert bad["status"] == "INCOMPLETE"
    assert "missing_exchange" in bad["reasons"]

    mixed = ob.analyze_orderbook([base, _event("snapshot", 1001.0, sequence=2,
                                               exchange="binance", symbol="BTCUSDC",
                                               asset_class="crypto",
                                               bids=[[100, 1]], asks=[[101, 1]])], now=1001.0)
    assert mixed["status"] == "INCOMPLETE"
    assert "mixed_streams" in mixed["reasons"]

    delta_first = ob.analyze_orderbook(
        [_event("delta", 1000.0, sequence=1, side="bid", price=100.0, size=1.0)], now=1000.0)
    assert delta_first["status"] == "INCOMPLETE"
    assert "delta_before_snapshot" in delta_first["reasons"]


def test_trade_only_stream_is_incomplete_without_crashing():
    res = ob.analyze_orderbook(
        [_event("trade", 1000.0, price=100.1, size=1.0, side="buy")], now=1000.0)
    assert res["status"] == "INCOMPLETE"
    assert "no_book_state" in res["reasons"]
    assert res["metrics"] is None and res["usable"] is False


def test_noop_delta_does_not_create_ofi():
    events = [
        _snap(1000.0, 1),
        _event("delta", 1001.0, sequence=2, side="bid", price=100.0, size=2.0),
    ]
    res = ob.analyze_orderbook(events, now=1001.0)
    assert res["status"] == "VALID"
    ofi = res["metrics"]["ofi"]
    assert ofi["level1_latest"] == 0.0
    assert ofi["level1_cumulative"] == 0.0
    assert ofi["multi_level_latest"] == 0.0


def test_cancellation_replenishment_counts_once_per_transition():
    added = ob.analyze_orderbook(
        [_snap(1000.0, 1), _snap(1001.0, 2, bids=((100.0, 4.0), (99.9, 3.0)))],
        now=1001.0)
    flow = added["metrics"]["cancellation_replenishment"]
    assert flow["depth_added"] == 2.0 and flow["depth_removed"] == 0.0
    assert flow["depth_added_per_s"] == 2.0 and flow["depth_removed_per_s"] == 0.0
    removed = ob.analyze_orderbook(
        [_snap(1000.0, 1), _snap(1001.0, 2, bids=((100.0, 2.0),))],
        now=1001.0)
    flow2 = removed["metrics"]["cancellation_replenishment"]
    assert flow2["depth_removed"] == 3.0 and flow2["net_depth_change"] == -3.0
    assert flow2["depth_removed_per_s"] == 3.0


def test_absorption_uses_the_aggressed_side_best_level():
    events = [
        _snap(1000.0, 1, bids=((100.0, 1.0), (99.9, 1.0)),
              asks=((100.1, 5.0), (100.2, 5.0))),
        _event("trade", 1000.5, price=100.1, size=2.0, side="buy"),
        _snap(1001.0, 2, bids=((100.0, 1.0), (99.9, 1.0)),
              asks=((100.1, 5.0), (100.2, 5.0))),
    ]
    res = ob.analyze_orderbook(events, now=1001.0, absorption_min_qty=2.0)
    assert res["status"] == "VALID"
    assert res["metrics"]["trade_flow"]["absorption_candidates"] == 1


def test_file_loader_collector_and_path_safety(tmp_path, monkeypatch):
    monkeypatch.setattr(ob, "ORDERBOOK_DIR", tmp_path)
    target = tmp_path / "kraken_EURUSD.jsonl"
    assert ob.append_event(_snap(1000.0, 1), path=target)["ok"] is True
    assert ob.append_event(_snap(1001.0, 2), path=target)["kind"] == "snapshot"
    events = ob.load_events(target)
    res = ob.analyze_orderbook(events, now=1001.0)
    assert res["status"] == "VALID"
    assert res["event_counts"]["snapshot"] == 2
    with pytest.raises(ValueError, match="invalid orderbook event"):
        ob.append_event({"kind": "trade", "ts": 1}, path=target)
    with pytest.raises(ValueError, match="var/orderbook"):
        ob.safe_data_path("../escape.jsonl")
    assert ob.configured_path() is None
    monkeypatch.setenv(ob.ENV_DATA, "kraken_EURUSD.jsonl")
    assert ob.configured_path() == target.resolve()
    monkeypatch.setenv(ob.ENV_DATA, "../escape.jsonl")
    with pytest.raises(ValueError, match="var/orderbook"):
        ob.configured_path()


def test_api_with_local_dataset_and_symbol_filter(tmp_path, monkeypatch):
    monkeypatch.setattr(ob, "ORDERBOOK_DIR", tmp_path)
    monkeypatch.setenv(ob.ENV_DATA, "kraken_EURUSD.json")
    now = time.time()
    data = [_snap(now - 1.0, 1),
            _event("trade", now - 0.5, price=100.1, size=1.0, side="buy")]
    (tmp_path / "kraken_EURUSD.json").write_text(json.dumps(data), encoding="utf-8")
    body = webui.orderbook_data(symbol="eurusd", stale_after_s=10.0)
    assert body["configured_dataset"] is True
    assert body["orderbook"]["status"] == "VALID"
    assert body["orderbook"]["metrics"]["trade_flow"]["trade_count"] == 1
    with pytest.raises(webui.HTTPException) as exc:
        webui.orderbook_data(symbol="BTCUSD", stale_after_s=10.0)
    assert exc.value.status_code == 422


def test_cli_outputs_json(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ob, "ORDERBOOK_DIR", tmp_path)
    now = time.time()
    (tmp_path / "feed.jsonl").write_text(
        json.dumps(_snap(now - 1.0, 1)) + "\n" + json.dumps(_snap(now - 0.5, 2)) + "\n",
        encoding="utf-8")
    assert ob.main(["--file", "feed.jsonl", "--stale-after-s", "10"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "VALID"
    assert payload["metrics"]["ofi"]["observations"] == 1
