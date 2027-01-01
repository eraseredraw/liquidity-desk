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


def test_session_of_buckets():
    assert m.session_of("2026-12-23T02:00:00+00:00") == "asia"
    assert m.session_of("2026-12-23T08:00:00+00:00") == "europe"
    assert m.session_of("2026-12-23T14:00:00+00:00") == "europe_us_overlap"
    assert m.session_of("2026-12-23T18:00:00+00:00") == "us"
    assert m.session_of("2026-12-23T23:00:00+00:00") == "rolling"
    assert m.session_of("bad") is None


