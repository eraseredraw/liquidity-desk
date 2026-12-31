"""Deterministic tests for shared metrics + full paper loop E2E fixture."""

import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from liquidity_desk.core import metrics as m  # noqa: E402
from liquidity_desk.core import signal_registry as reg  # noqa: E402
from liquidity_desk.core.symbols import SYMBOL_PARAMS  # noqa: E402
from liquidity_desk.trading import paper_engine as pe  # noqa: E402
from liquidity_desk.trading import shadow_mode as sm  # noqa: E402
from liquidity_desk.trading.strategy_intelligence import build_signal  # noqa: E402


def test_sharpe_sortino_and_max_drawdown():
    assert m.sharpe_sortino([]) == {"n": 0, "sharpe": None, "sortino": None,
                                    "mean": None, "stdev": None, "downside_dev": None}
    flat = m.sharpe_sortino([0.0, 0.0, 0.0])
    assert flat["sharpe"] is None and flat["sortino"] is None
    vals = [1.0, -0.5, 2.0, -1.0, 0.5]
    ss = m.sharpe_sortino(vals)
    assert ss["n"] == 5 and ss["sharpe"] > 0 and ss["sortino"] > ss["sharpe"]
    annual = m.sharpe_sortino(vals, periods_per_year=m.H1_BARS_PER_YEAR)
    assert abs(annual["sharpe"] - ss["sharpe"] * (m.H1_BARS_PER_YEAR ** 0.5)) < 0.01
    assert m.max_drawdown([0, 1, 2, 1, 3]) == pytest.approx(0.5, abs=1e-6)


def test_summarize_trades_sessions_strategies_and_verdict():
    def trade(r, ts, strategy="single_entry", regime="sideways_range", usd=None,
              measured=False, bars=3):
        return {"net_r": r, "net_usd": usd, "entry_ts": ts,
                "strategy": strategy, "regime": regime,
                "costs_measured": measured, "bars_in_market": bars}

    rows = [
        trade(1.5, "2026-12-23T02:00:00+00:00", usd=150.0),      # asia
        trade(-1.0, "2026-12-23T08:00:00+00:00", usd=-100.0),    # europe
        trade(2.0, "2026-12-23T14:00:00+00:00", usd=200.0,
              strategy="lot_acceleration", regime="trend_up"),   # overlap
        trade(0.5, "2026-12-23T18:00:00+00:00", usd=50.0),       # us
    ]
    s = m.summarize_trades(rows)
    assert s["n"] == 4 and s["wins"] == 3 and s["losses"] == 1
    assert s["win_rate"] == 0.75 and s["expectancy_r"] == 0.75
    assert s["profit_factor"] == 4.0 and s["net_usd"] == 300.0
    assert s["exposure_bars"] == 12 and s["consecutive_losses_max"] == 1
    assert set(s["by_session"]) == {"asia", "europe", "europe_us_overlap", "us"}
    assert s["by_strategy"]["lot_acceleration"]["expectancy_r"] == 2.0
    assert s["by_regime"]["trend_up"]["n"] == 1
    assert s["costs_measured"] is False and s["independently_validated"] is False
    assert s["verdict"] == "INSUFFICIENT_SAMPLE"
    assert s["sufficient_sample"] is False
    assert m.summarize_trades([])["verdict"] == "NO_TRADES"
    many = [trade(0.2, "2026-12-23T14:00:00+00:00", measured=True) for _ in range(30)]
    big = m.summarize_trades(many)
    assert big["verdict"] == "CANDIDATE_EDGE_PAPER_ONLY_NOT_INDEPENDENTLY_VALIDATED"
    assert big["costs_measured"] is True and big["sufficient_sample"] is True


def test_equity_metrics_exposure_and_validation():
    points = [{"equity": 100000.0, "in_market": False},
              {"equity": 101000.0, "in_market": True},
              {"equity": 100500.0, "in_market": True},
              {"equity": 102000.0, "in_market": False}]
    out = m.equity_metrics(points)
    assert out["total_return_pct"] == 2.0
    assert out["max_drawdown_pct"] == pytest.approx((101000 - 100500) / 101000 * 100,
                                                     abs=1e-4)
    assert out["sharpe"] is not None and out["sortino"] is not None
    assert out["exposure_pct"] == 50.0
    assert out["independently_validated"] is False
    with pytest.raises(ValueError, match="finite positive"):
        m.equity_metrics([100.0, -5.0])


def test_summarize_trades_drawdown_is_peak_to_trough_and_usd_is_finite():
    rows = [
        {"net_r": 2.0, "net_usd": 20.0},
        {"net_r": -1.0, "net_usd": -10.0},
        {"net_r": -1.0, "net_usd": "bad"},
        {"net_r": 3.0, "net_usd": 30.0},
    ]
    s = m.summarize_trades(rows)
    # cumulative R: 2 -> 1 -> 0 -> 3; worst peak-to-trough is 2R (2 -> 0),
    # not the full range max-min = 3R.
    assert s["max_drawdown_r"] == 2.0
    assert s["max_drawdown_pct"] == 1.0
    assert s["net_usd"] == 40.0
    # cumulative USD: 20 -> 10 -> 40; worst drawdown is 10 USD (20 -> 10).
    assert s["max_drawdown_usd"] == 10.0


def test_shadow_metrics_realize_barrier_r_not_barrier_bar_close():
    sig = {"signal_id": "s-tp", "symbol": "EURUSD", "side": "buy",
           "strategy": "single_entry", "strategy_version": "v1",
           "params_fingerprint": "fp", "entry": 1.1, "stop": 1.095,
           "tp": 1.11, "source_timestamp": 1700000000}
    tp_outcome = sm.evaluate_bars(
        sig, [{"time": 1, "high": 1.112, "low": 1.099, "close": 1.105}])
    assert tp_outcome["outcome"] == "tp_hit" and tp_outcome["target_r"] == 2.0
    rows = m.from_shadow_observations(
        [{"signal_id": "s-tp", "snapshot": sig, "outcome": tp_outcome}])
    assert rows[0]["net_r"] == 2.0
    assert rows[0]["outcome"] == "tp_hit"

    sl_sig = dict(sig, signal_id="s-sl")
    sl_outcome = sm.evaluate_bars(
        sl_sig, [{"time": 1, "high": 1.101, "low": 1.094, "close": 1.099}])
    assert sl_outcome["outcome"] == "sl_hit"
    sl_rows = m.from_shadow_observations(
        [{"signal_id": "s-sl", "snapshot": sl_sig, "outcome": sl_outcome}])
    assert sl_rows[0]["net_r"] == -1.0


def test_session_of_buckets():
    assert m.session_of("2026-12-23T02:00:00+00:00") == "asia"
    assert m.session_of("2026-12-23T08:00:00+00:00") == "europe"
    assert m.session_of("2026-12-23T14:00:00+00:00") == "europe_us_overlap"
    assert m.session_of("2026-12-23T18:00:00+00:00") == "us"
    assert m.session_of("2026-12-23T23:00:00+00:00") == "rolling"
    assert m.session_of("bad") is None


def test_end_to_end_fixture_market_to_signal_risk_paper_metrics(monkeypatch, tmp_path):
    """Deterministic: features -> canonical signal -> risk -> paper -> close -> metrics."""
    monkeypatch.setattr(pe, "STATE", tmp_path / "paper_state.json")
    monkeypatch.setattr(sm, "DEFAULT_PATH", tmp_path / "shadow.jsonl")
    monkeypatch.setattr(reg, "DEFAULT_PATH", tmp_path / "registry.jsonl")
    import liquidity_desk.webui as webui

    live = int(time.time()) // 3600 * 3600
    prices = {"GBPJPY": 206.0, "USDJPY": 150.0}
    # Deterministic synthetic H1 bars, generated from the canonical feature set.
    analysis = {
        "symbol": "GBPJPY", "tradable": True, "signal": "buy",
        "last_price": 206.0, "h1_ema200": 207.0,
        "trend_h4": "bullish", "trend_d1": "bullish", "trend_w1": "bullish",
        "trend_h1": "bearish",
        "liquidity_pool_below": 205.5, "liquidity_pool_above": None,
        "nearest_support": 204.0, "nearest_resistance": 208.0,
        "params": SYMBOL_PARAMS["GBPJPY"], "atr_h1": 0.5,
        "rsi_h1": 55.0, "confluence": 4,
    }
    from liquidity_desk.trading.strategy_signal import signal_from_features
    computed = signal_from_features(
        analysis["last_price"], analysis["h1_ema200"], analysis["trend_h4"],
        analysis["trend_d1"], analysis["liquidity_pool_below"],
        analysis["liquidity_pool_above"], analysis["nearest_support"],
        analysis["nearest_resistance"], analysis["params"],
        w1_trend=analysis["trend_w1"])
    assert computed["signal"] == "buy"

    sig = build_signal(analysis, symbol="GBPJPY", strategy="single_entry",
                       signal_id="e2e-gbpjpy-1", bar_time=live,
                       setup_id="setup-e2e")
    assert sig is not None and sig["entry"] == 206.0
    assert sig["stop"] == pytest.approx(computed["sl"], abs=1e-8)
    assert sig["tp"] == pytest.approx(computed["tp"], abs=1e-8)

    # Universal registry: immutable candidate -> analyzed -> approved -> active.
    reg.register_candidate({**sig, "source_timestamp": live,
                            "provider": "yahoo", "source_symbol": "GBPJPY=X",
                            "data_quality": {"ok": True}},
                           path=tmp_path / "registry.jsonl")
    reg.transition("e2e-gbpjpy-1", "ANALYZING", reason="fixture",
                   path=tmp_path / "registry.jsonl")

    # Shadow Mode: observation-only, no order, no capital.
    observed = sm.record_observation(sig, path=tmp_path / "shadow.jsonl")
    assert observed["status"] == "OBSERVED"

    # Risk Engine authoritative: order plan through validate_order + place_order.
    req = {k: v for k, v in sig.items() if k != "expires_at"}
    req.update({"type": "market", "data_quality": {"ok": True},
                "plan_source": "e2e_fixture"})
    state = pe._empty()
    plan = pe.validate_order(state, req, prices)
    assert plan["veto"] is False and plan["lots"] > 0
    assert plan["margin"]["measured"] is False
    opened, order = pe._open_in_state(state, req, prices, None)
    assert opened["ok"] is True and order["status"] == "open"
    pe.save_state(state)

    # Position management: closed H1 bars settle TP conservatively.
    bars = [
        {"time": live + 3600, "open": 206.0, "high": 206.6,
         "low": 205.8, "close": 206.4},
        {"time": live + 7200, "open": 206.4, "high": 210.0,
         "low": 206.2, "close": 209.8},
    ]
    mark = pe.mark_to_bars({"GBPJPY": bars}, prices)
    assert mark["touched"] == 1 and mark["open"] == 0
    closed = pe.load_state()["orders"][0]
    assert closed["status"] == "closed" and closed["close_reason"] == "tp"
    assert closed["closed_r"] > 0 and closed["pnl_usd"] > 0
    assert closed["costs_measured"] is False

    # Lifecycle completion in both ledgers.
    reg.transition("e2e-gbpjpy-1", "APPROVED", reason="risk pass",
                   path=tmp_path / "registry.jsonl")
    reg.transition("e2e-gbpjpy-1", "ACTIVE",
                   paper_execution_ref={"order_id": closed["id"]},
                   path=tmp_path / "registry.jsonl")
    reg.transition("e2e-gbpjpy-1", "COMPLETED", reason="tp",
                   path=tmp_path / "registry.jsonl")
    evaluated = sm.evaluate_outcome("e2e-gbpjpy-1", bars, horizon_bars=10,
                                    path=tmp_path / "shadow.jsonl")
    assert evaluated["outcome"]["outcome"] == "tp_hit"
    assert evaluated["outcome"]["costs_included"] is False

    # Research metrics from both journals via shared definitions + read-only API.
    report = m.combined_report(
        paper_orders=[closed],
        shadow_observations=sm.load_observations(path=tmp_path / "shadow.jsonl"),
        equity_points=[{"equity": 100000.0, "in_market": False},
                       {"equity": 100000.0 + closed["pnl_usd"], "in_market": True}],
    )
    assert report["paper"]["n"] == 1 and report["shadow"]["n"] == 1
    assert report["paper"]["costs_measured"] is False
    assert report["shadow"]["costs_measured"] is False
    assert report["equity"]["exposure_pct"] == 50.0
    assert report["independently_validated"] is False
    assert reg.summary(path=tmp_path / "registry.jsonl")["by_status"] == {"COMPLETED": 1}
    assert webui.shared_metrics()["paper"]["n"] == 1
