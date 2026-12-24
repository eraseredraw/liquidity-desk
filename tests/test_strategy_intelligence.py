"""Phase 2 strategy intelligence: regime diagnostics, signal adapter, stats, registry."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.trading.paper_engine as pe  # noqa: E402
import liquidity_desk.trading.strategy_intelligence as si  # noqa: E402
from liquidity_desk.core.symbols import SYMBOL_PARAMS  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_state(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "STATE", tmp_path / "paper_state.json")
    monkeypatch.delenv(pe.PAPER_AUTO_ENV, raising=False)


def bars_from_closes(closes):
    out = []
    prev = closes[0]
    for i, close in enumerate(closes):
        open_ = prev
        hi = max(open_, close) + 0.15
        lo = min(open_, close) - 0.15
        out.append({"time": 1_700_000_000 + i * 3600, "open": open_, "high": hi,
                    "low": lo, "close": close})
        prev = close
    return out


def gbpjpy_analysis(**overrides):
    data = {
        "symbol": "GBPJPY", "last_price": 198.0, "signal": "buy", "tradable": True,
        "params": dict(SYMBOL_PARAMS["GBPJPY"]),
        "h1_ema200": 205.0, "trend_h4": "bullish", "trend_d1": "bullish",
        "trend_w1": "bullish", "liquidity_pool_below": 197.5,
        "liquidity_pool_above": 205.0, "nearest_support": 190.0,
        "nearest_resistance": 210.0, "atr_h1": 0.4, "rsi_h1": 40.0,
        "volume_z_d1": 1.1, "confluence": True, "gate_mode": "trade",
    }
    data.update(overrides)
    return data


def test_regime_classifier_is_deterministic_and_diagnostic_only():
    up = si.classify_regime(bars_from_closes([100 + i * 0.5 for i in range(80)]))
    assert up["regime"] == "trend_up" and up["diagnostic_only"] is True
    assert up["bars"] == 80 and up["atr"] > 0

    down = si.classify_regime(bars_from_closes([140 - i * 0.5 for i in range(80)]))
    assert down["regime"] == "trend_down"

    flat = si.classify_regime(bars_from_closes([100 + (0.05 if i % 2 else -0.05)
                                                for i in range(80)]))
    assert flat["regime"] == "range"

    crash_bars = bars_from_closes([100 + (0.05 if i % 2 else -0.05) for i in range(79)])
    crash_bars.append({"time": crash_bars[-1]["time"] + 3600, "open": 100.0,
                       "high": 120.0, "low": 80.0, "close": 100.0})
    assert si.classify_regime(crash_bars)["regime"] == "volatile"

    assert si.classify_regime([])["regime"] == "unknown"
    assert si.classify_regime(bars_from_closes([100.0] * 59))["regime"] == "unknown"
    broken = bars_from_closes([100 + i * 0.1 for i in range(70)])
    broken[5]["high"] = 1.0  # high below open/close
    assert si.classify_regime(broken)["regime"] == "unknown"
    duplicated = bars_from_closes([100 + i * 0.1 for i in range(70)])
    duplicated[-1]["time"] = duplicated[-2]["time"]
    assert si.classify_regime(duplicated)["regime"] == "unknown"


def test_build_signal_uses_existing_engine_and_returns_none_for_wait():
    assert si.build_signal(gbpjpy_analysis(signal="neutral"), symbol="GBPJPY",
                           signal_id="s0", bar_time=1_700_000_000) is None
    assert si.build_signal(gbpjpy_analysis(tradable=False), symbol="GBPJPY",
                           signal_id="s0", bar_time=1_700_000_000) is None
    # Analysis says buy, but features do not support it -> fail closed.
    assert si.build_signal(gbpjpy_analysis(trend_w1="bearish"), symbol="GBPJPY",
                           signal_id="s0", bar_time=1_700_000_000) is None
    # Wrong symbol / unknown strategy / invalid geometry are rejected.
    assert si.build_signal(gbpjpy_analysis(), symbol="EURUSD", signal_id="s0",
                           bar_time=1_700_000_000) is None
    assert si.build_signal(gbpjpy_analysis(), symbol="GBPJPY", strategy="other",
                           signal_id="s0", bar_time=1_700_000_000) is None
    bad_geometry = gbpjpy_analysis(nearest_resistance=195.0)  # buy TP below entry
    assert si.build_signal(bad_geometry, symbol="GBPJPY", signal_id="s0",
                           bar_time=1_700_000_000) is None

    analysis = gbpjpy_analysis()
    sig = si.build_signal(analysis, symbol="GBPJPY", signal_id="sig-build-1",
                          bar_time=1_700_000_000)
    assert sig is not None
    assert sig["side"] == "buy" and sig["entry"] == pytest.approx(198.0)
    assert sig["stop"] == pytest.approx(197.5 * SYMBOL_PARAMS["GBPJPY"]["sl_buf"])
    assert sig["tp"] == pytest.approx(210.0 * SYMBOL_PARAMS["GBPJPY"]["tp_buf"])
    assert sig["strategy"] == "single_entry"
    assert sig["strategy_version"] == pe.STRATEGY_VERSIONS["single_entry"]
    assert sig["params_fingerprint"] == si.params_fingerprint(SYMBOL_PARAMS["GBPJPY"])
    assert sig["expires_at"] == 1_700_000_000 + 7200
    assert sig["source"] == "strategy.analyze_symbol+strategy_signal"

    lot_sig = si.build_signal(analysis, symbol="GBPJPY", strategy="lot_acceleration",
                              signal_id="sig-build-2", bar_time=1_700_000_000)
    assert lot_sig is not None
    assert lot_sig["strategy_version"] == pe.STRATEGY_VERSIONS["lot_acceleration"]

    # Mutating analysis after building cannot change the emitted snapshot.
    analysis["params"]["sl_buf"] = 0.5
    assert sig["params"]["sl_buf"] == SYMBOL_PARAMS["GBPJPY"]["sl_buf"]


def test_built_signal_flows_through_paper_lifecycle_to_independent_account():
    bar_time = 1_700_000_000
    sig = si.build_signal(gbpjpy_analysis(), symbol="GBPJPY",
                          strategy="lot_acceleration", signal_id="sig-live-1",
                          bar_time=bar_time)
    assert sig is not None
    now = bar_time + 3610
    quality = {"ok": True, "symbol": "GBPJPY", "bar_time": bar_time,
               "price": sig["entry"], "provider": "yahoo",
               "source_symbol": "GBPJPY=X", "instrument_fidelity": "exact"}
    prices = {"GBPJPY": sig["entry"], "USDJPY": 150.0}
    res = pe.process_signal(sig, prices, data_quality=quality, now=now,
                            enabled=True, account="lot_acceleration")
    assert res["ok"] is True and res["status"] == "opened"
    order = res["order"]
    assert order["strategy"] == "lot_acceleration"
    assert order["strategy_version"] == si.strategy_version("lot_acceleration")
    assert order["signal"]["params_fingerprint"] == sig["params_fingerprint"]
    assert pe.snapshot("single_entry")["stats"]["open"] == 0
    assert pe.snapshot("lot_acceleration")["stats"]["open"] == 1

    # Expired variant in the other account never opens.
    expired = si.build_signal(gbpjpy_analysis(), symbol="GBPJPY",
                              signal_id="sig-live-2", bar_time=bar_time)
    expired_quality = dict(quality, price=expired["entry"])
    late = pe.process_signal(expired, prices, data_quality=expired_quality,
                             now=bar_time + 8000, enabled=True)
    assert late["status"] == "expired"
    assert pe.snapshot("single_entry")["stats"]["open"] == 0


def _closed_orders(values, start_ts=1000.0, step=10.0, symbol="GBPJPY"):
    out = []
    for i, r in enumerate(values):
        out.append({
            "id": f"o{i}", "status": "closed", "symbol": symbol,
            "closed_at": si.datetime.fromtimestamp(
                start_ts + i * step, tz=si.timezone.utc).isoformat(),
            "closed_r": r, "gross_r": r + 0.02,
            "gross_pnl_usd": r * 100.0, "cost_money": 2.0,
            "pnl_usd": r * 100.0 - 2.0, "costs_source": "assumption",
            "costs_measured": False,
        })
    return out


def _snapshot(account, strategy, orders):
    return {
        "account": account, "strategy": strategy,
        "strategy_version": pe.STRATEGY_VERSIONS[strategy],
        "orders": orders, "equity": 100_000.0, "cash": 99_000.0,
        "realized_r": sum(o.get("closed_r", 0.0) for o in orders),
        "stats": {"open": sum(1 for o in orders if o.get("status") == "open"),
                  "signals": {"total": 0, "opened": 0}},
    }


def test_account_diagnostics_honest_verdicts_and_sample_size():
    empty = _snapshot("single_entry", "single_entry", [])
    diag = si.account_diagnostics(empty, n_boot=50)
    assert diag["verdict"] == "NO_TRADES" and diag["n"] == 0
    assert diag["winrate_pct"] is None and diag["avg_r"] is None

    few = _snapshot("single_entry", "single_entry", _closed_orders([0.5] * 10))
    diag = si.account_diagnostics(few, n_boot=100)
    assert diag["verdict"] == "INSUFFICIENT_SAMPLE" and diag["n"] == 10
    assert diag["sample_sufficient"] is False and diag["wins"] == 10
    assert diag["profit_factor"] is None  # no losses

    good = _snapshot("single_entry", "single_entry", _closed_orders([0.4] * 35 + [-0.2] * 5))
    diag = si.account_diagnostics(good, n_boot=100)
    assert diag["verdict"] == "CANDIDATE_EDGE_PAPER_ONLY_NOT_INDEPENDENTLY_VALIDATED"
    assert diag["n"] == 40 and diag["wins"] == 35 and diag["losses"] == 5
    assert diag["winrate_pct"] == 87.5
    lo, hi = diag["winrate_wilson_95_pct"]
    assert lo < 87.5 < hi
    assert diag["avg_r_bootstrap_95"][0] > 0
    assert diag["profit_factor"] is not None
    assert diag["costs_measured"] is False and diag["costs_sources"] == ["assumption"]
    assert "не заявление" in diag["note"]

    negative = _snapshot("lot_acceleration", "lot_acceleration",
                         _closed_orders([-0.3] * 40))
    diag = si.account_diagnostics(negative, n_boot=100)
    assert diag["verdict"] == "NO_EDGE_PROVEN_PAPER_ONLY"


def test_compare_accounts_uses_common_window_and_never_claims_profitability():
    single = _snapshot("single_entry", "single_entry",
                       _closed_orders([0.3] * 30, start_ts=1000.0, step=50.0))
    lot = _snapshot("lot_acceleration", "lot_acceleration",
                    _closed_orders([0.2] * 30, start_ts=1500.0, step=50.0))
    res = si.compare_accounts(single, lot, n_boot=50)
    assert res["common_window"] == {"start": 1500.0, "end": 2450.0}
    # Both closed-trade sets are cut to the identical overlap window.
    assert res["strategies"]["single_entry"]["n"] == 20
    assert res["strategies"]["lot_acceleration"]["n"] == 20
    # Fewer than min_trades in overlap -> insufficient data, no leader.
    assert res["verdict"] == "INSUFFICIENT_DATA" and res["leader_by_avg_r"] is None
    assert res["same_symbols"] is True

    empty = _snapshot("single_entry", "single_entry", [])
    res = si.compare_accounts(empty, lot, n_boot=50)
    assert res["common_window"] is None and res["verdict"] == "INSUFFICIENT_DATA"

    many_single = _snapshot("single_entry", "single_entry",
                            _closed_orders([0.3] * 35, start_ts=1000.0, step=10.0))
    many_lot = _snapshot("lot_acceleration", "lot_acceleration",
                         _closed_orders([0.2] * 35, start_ts=1000.0, step=10.0))
    res = si.compare_accounts(many_single, many_lot, n_boot=50)
    assert res["verdict"] == "PAPER_ONLY_COMPARISON_NO_PROFITABILITY_CLAIM"
    assert res["leader_by_avg_r"] == "single_entry"
    assert "не заявление" in res["note"]


def test_experiment_registry_append_only_and_rejects_holdout(tmp_path):
    path = tmp_path / "experiments.json"
    assert si.load_experiments(path) == []
    fp = si.default_params_fingerprint("GBPJPY")
    first = si.register_experiment("exp-1", strategy="single_entry",
                                   hypothesis="zone liquidity baseline",
                                   params_fp=fp, path=path)
    assert first["ok"] is True and first["duplicate"] is False
    assert first["experiment"]["strategy_version"] == "single-entry-v1"

    again = si.register_experiment("exp-1", strategy="single_entry",
                                   hypothesis="zone liquidity baseline",
                                   params_fp=fp, path=path)
    assert again["ok"] is True and again["duplicate"] is True
    assert len(si.load_experiments(path)) == 1

    conflict = si.register_experiment("exp-1", strategy="single_entry",
                                      hypothesis="changed hypothesis",
                                      params_fp=fp, path=path)
    assert conflict["ok"] is False and "уже существует" in conflict["reason"]
    assert len(si.load_experiments(path)) == 1

    holdout = si.register_experiment("exp-2", strategy="single_entry",
                                     hypothesis="tune on holdout", split="HOLDOUT",
                                     path=path)
    assert holdout["ok"] is False and "HOLDOUT" in holdout["reason"]
    bad = si.register_experiment("exp-3", strategy="other", hypothesis="x", path=path)
    assert bad["ok"] is False
    assert json.loads(path.read_text(encoding="utf-8"))["experiments"][0]["experiment_id"] == "exp-1"

    path.write_text("{broken", encoding="utf-8")
    with pytest.raises(ValueError):
        si.load_experiments(path)
    broken = si.register_experiment("exp-4", strategy="lot_acceleration",
                                    hypothesis="x", path=path)
    assert broken["ok"] is False


def test_diagnostics_report_cost_headroom_and_double_cost_stress():
    orders = _closed_orders([0.4] * 35 + [-0.2] * 5)
    for order in orders:
        order["cost_r"] = 0.05
    snap = _snapshot("single_entry", "single_entry", orders)
    diag = si.account_diagnostics(snap, n_boot=100)
    assert diag["avg_gross_r"] == pytest.approx(0.345, abs=1e-4)
    assert diag["avg_cost_r"] == pytest.approx(0.05)
    assert diag["breakeven_cost_r"] == pytest.approx(0.345, abs=1e-4)
    assert diag["stress_2x_cost_net_r"] == pytest.approx(0.245, abs=1e-4)
    empty = si.account_diagnostics(_snapshot("single_entry", "single_entry", []),
                                   n_boot=10)
    assert empty["avg_gross_r"] is None and empty["breakeven_cost_r"] is None
    assert empty["stress_2x_cost_net_r"] is None


def test_strategy_intelligence_routes_fail_closed_and_register(tmp_path, monkeypatch):
    from fastapi import HTTPException
    import liquidity_desk.webui as webui

    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: None)
    monkeypatch.setattr(si, "EXPERIMENTS_FILE", tmp_path / "strategy_experiments.json")

    with pytest.raises(HTTPException):
        webui.strategy_regime("NOPE")
    no_data = webui.strategy_regime("GBPJPY")
    assert no_data["regime"] == "unknown" and no_data["diagnostic_only"] is True
    assert no_data["data_quality"]["ok"] is False

    bar_time = int(si.datetime.now(si.timezone.utc).timestamp()) // 3600 * 3600 - 3600
    candles = [{"time": bar_time - (79 - i) * 3600, "open": 100.0 + i * 0.5,
                "high": 100.6 + i * 0.5, "low": 99.9 + i * 0.5,
                "close": 100.0 + i * 0.5} for i in range(80)]
    cache = {"symbol": "GBPJPY", "interval": "1h", "fetched_at": bar_time + 3600,
             "provider": "yahoo", "source_symbol": "GBPJPY=X",
             "instrument_fidelity": "exact", "candles": candles}
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: cache)
    regime = webui.strategy_regime("gbpjpy")
    assert regime["regime"] in ("trend_up", "trend_down", "range", "volatile")
    assert regime["diagnostic_only"] is True and regime["bars"] == 80
    assert regime["data_quality"]["ok"] is True

    paper = webui.strategy_paper()
    assert set(paper["strategies"]) == {"single_entry", "lot_acceleration"}
    assert paper["verdict"] in ("INSUFFICIENT_DATA",
                                "PAPER_ONLY_COMPARISON_NO_PROFITABILITY_CLAIM")

    assert webui.strategy_experiments() == {"experiments": []}
    created = webui.strategy_experiment_register({
        "experiment_id": "route-exp-1", "strategy": "single_entry",
        "hypothesis": "paper hypothesis", "params_fp": "abc"})
    assert created["ok"] is True and created["duplicate"] is False
    assert len(webui.strategy_experiments()["experiments"]) == 1

    with pytest.raises(HTTPException):
        webui.strategy_experiment_register({
            "experiment_id": "route-exp-2", "strategy": "single_entry",
            "hypothesis": "sealed", "split": "HOLDOUT"})
    with pytest.raises(HTTPException):
        webui.strategy_experiment_register("not-a-dict")
