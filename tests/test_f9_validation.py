"""F9 validation protocol tests: split, tiers, bootstrap, WF, MT, kill/GO,
H70, lookahead, graceful offline skip, event schema, oracle applicability."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.trading.validation_f9 as v9  # noqa: E402
import liquidity_desk.trading.setups_backtest as sb  # noqa: E402


def _trade(i: int, net_r: float, *, tier: str = "B", ts: str | None = None) -> dict:
    return {
        "symbol": "EURUSD", "setup": "breakout", "side": "long",
        "entry": 100.0, "sl": 99.0, "tp": 102.0,
        "entry_ts": ts or f"2025-{1 + i // 28:02d}-{1 + i % 28:02d}T00:00:00+00:00",
        "result": "win" if net_r > 0 else "loss",
        "bars_held": 10, "days": 0.4,
        "gross_r": net_r + 0.1, "cost_r": 0.1, "net_r": net_r,
        "measured": False, "cost_source": "assumption", "win": net_r > 0,
        "tier": tier,
    }


def _monthly_trades(n: int = 18, edge: float = 0.4) -> list[dict]:
    stamps = pd.date_range("2024-01-15", periods=n, freq="MS", tz="UTC")
    rows = []
    for i, ts in enumerate(stamps):
        net = edge if i % 2 == 0 else -1.0
        rows.append(_trade(i, net, ts=(ts + pd.Timedelta(days=5)).isoformat()))
    return rows


def _df(n: int = 120) -> pd.DataFrame:
    idx = pd.date_range("2025-01-01", periods=n, freq="1h", tz="UTC")
    closes = [100.0 + (i % 7) * 0.1 for i in range(n)]
    return pd.DataFrame({
        "open": closes, "high": [c + 0.5 for c in closes],
        "low": [c - 0.5 for c in closes], "close": closes,
    }, index=idx)


def test_split_dev_oos_holdout_chronological():
    trades = [_trade(i, 1.0 if i % 2 else -1.0) for i in range(20)]
    out = v9.split_dev_oos_holdout(list(reversed(trades)))
    assert len(out["dev"]) == 10 and len(out["oos"]) == 5
    assert len(out["holdout"]) == 5
    stamps = [t["entry_ts"] for t in out["dev"] + out["oos"] + out["holdout"]]
    assert stamps == sorted(stamps)
    assert out["ranges"]["holdout"]["n"] == 5
    assert out["boundaries"] == {"k_dev": 10, "k_oos": 15, "total": 20}


def test_tier_tables_required_metrics_and_flags():
    rows = [_trade(i, 2.0 if i < 3 else -1.0, tier="B") for i in range(5)]
    rows += [_trade(i, 1.0, tier="A") for i in range(4)]
    split = v9.evaluate_split(rows)
    assert set(split["tiers"]) == {"A", "B", "C", "D"}
    b = split["tiers"]["B"]
    for key in ("n", "winrate", "wilson_95", "wilson_low", "wilson_high",
                "expR_net", "PF", "maxDD", "required_win_rate",
                "costs_measured", "costs_source"):
        assert key in b
    assert b["n"] == 5 and b["wilson_95"][0] <= b["winrate"] <= b["wilson_95"][1]
    assert b["PF"] == pytest.approx(6.0 / 2.0, abs=1e-3)
    assert b["required_win_rate"] is not None and b["maxDD"] >= 1.0
    assert b["costs_measured"] is False and b["costs_source"] == "assumption"
    assert split["tiers"]["A"]["n"] == 4
    empty = split["tiers"]["C"]
    assert empty["n"] == 0 and empty["winrate"] is None
    assert empty["wilson_95"] is None and empty["PF"] is None


def test_bootstrap_1000_deterministic_on_exp_and_wr():
    rows = [_trade(i, 1.5 if i % 3 else -1.0) for i in range(30)]
    a = v9.evaluate_split(rows)
    b = v9.evaluate_split(rows)
    assert a["bootstrap"] == b["bootstrap"]
    assert a["bootstrap"]["n_boot"] == 1000
    exp = a["bootstrap"]["exp_r"]
    wr = a["bootstrap"]["winrate_pct"]
    assert set(exp) >= {"mean", "low", "high"}
    assert set(wr) >= {"mean", "low", "high"}
    assert exp["low"] <= exp["mean"] <= exp["high"]
    assert wr["low"] <= wr["mean"] <= wr["high"]
    assert a["p_value"] == b["p_value"]
    assert a["costs_measured"] is False and a["costs_source"] == "assumption"


def test_walk_forward_12x3_in_cell():
    cell = v9.evaluate_cell("breakout_h1", "EURUSD", _monthly_trades(),
                            df=None, lookahead=False)
    wf = cell["walk_forward"]
    assert wf["params"] == {"train_months": 12, "test_months": 3}
    windows = wf["windows"]
    assert len(windows) >= 2
    for w in windows:
        tr0, tr1 = pd.Timestamp(w["train_start"]), pd.Timestamp(w["train_end"])
        te0, te1 = pd.Timestamp(w["test_start"]), pd.Timestamp(w["test_end"])
        assert tr0 + pd.DateOffset(months=12) == tr1
        assert te0 + pd.DateOffset(months=3) == te1
        assert tr1 == te0
    for left, right in zip(windows, windows[1:]):
        assert pd.Timestamp(left["test_end"]) <= pd.Timestamp(right["test_start"])
    assert set(cell["splits"]) == {"dev", "oos", "holdout"}
    assert cell["tier"] == "B"
    assert cell["costs_measured"] is False


def test_kill_criterion_wilson_upper_below_required():
    summary = {"n_closed": 100, "net_exp": 0.05, "winrate_net": 40.0,
               "ci_high": 48.0, "required_win_rate": 60.0, "measured": False}
    kill = sb.kill_criteria(summary)
    assert kill["killed"] is True and kill["wilson_kill"] is True
    assert kill["wilson_upper"] == 48.0 and kill["required_win_rate"] == 60.0
    assert any("Wilson" in r for r in kill["reasons"])
    alive = sb.kill_criteria({"n_closed": 100, "net_exp": 0.2,
                              "winrate_net": 65.0, "ci_high": 70.0,
                              "required_win_rate": 60.0, "measured": False})
    assert alive["killed"] is False and alive["wilson_kill"] is False


def test_go_criteria_and_h70_confirmed_vs_rejected():
    passing = {"n_closed": 60, "net_exp": 0.5, "winrate_net": 72.0,
               "ci_low": 60.5, "ci_high": 80.0, "required_win_rate": 55.0}
    cell_ok = {"setup": "breakout_h1", "symbol": "EURUSD",
               "splits": {"holdout": {"summary": passing}}}
    h70 = v9.evaluate_h70([cell_ok])
    assert h70["verdict"] == "confirmed" and h70["status"] == "Y"
    assert h70["confirmed"] is True and len(h70["confirmed_cells"]) == 1

    weak = {"n_closed": 60, "net_exp": -0.2, "winrate_net": 42.0,
            "ci_low": 31.0, "ci_high": 53.0, "required_win_rate": 62.0}
    cell_bad = {"setup": "reversal_m5", "symbol": "GBPJPY",
                "splits": {"holdout": {"summary": weak}}}
    h70b = v9.evaluate_h70([cell_bad])
    assert h70b["verdict"] == "rejected" and h70b["status"] == "N"
    fb = h70b["fallback_form"]
    assert fb["stop_atr"] == 1.0 and fb["target_atr"] == [3.0, 4.0]
    assert fb["expected_wr_pct"] == [30, 45]
    assert "positive" in fb["expectancy"]
    # GO gate (edge claim) is exp>=+0.3R & n>=20
    assert sb.go_criteria(passing)["go"] is True
    assert sb.go_criteria(weak)["go"] is False
    # WR70 claim additionally needs n>=50 and Wilson-low>=60%
    no_low = dict(passing, ci_low=58.0)
    assert sb.go_criteria(no_low, claim_wr70=True)["go"] is False
    assert sb.go_criteria(passing, claim_wr70=True)["go"] is True
    small = dict(passing, n_closed=30, ci_low=65.0)
    assert sb.go_criteria(small, claim_wr70=True)["go"] is False


def test_multiple_testing_bonferroni_holm_bh():
    bonf = sb.bonferroni_adjust([0.01, 0.04, 0.5])
    assert bonf["adjusted"] == [0.03, 0.12, 1.0]
    assert bonf["rejected"] == [True, False, False]
    assert bonf["k_tests"] == 3
    bh = sb.bh_adjust([0.01, 0.04, 0.5])
    assert bh["k_tests"] == 3 and len(bh["adjusted"]) == 3
    assert bh["adjusted"][0] <= bh["adjusted"][1] <= bh["adjusted"][2]


def test_lookahead_audit_passes_on_synthetic_series():
    df = _df(120)
    res = v9.lookahead_audit(df, "breakout", "EURUSD", hold_bars=5)
    assert res["passed"] is True
    assert res["zones_match"] and res["trades_match"]
    assert res["future_perturbation_match"] and res["entry_is_bar_open"]
    short = v9.lookahead_audit(df.iloc[:40], "breakout", "EURUSD")
    assert short["passed"] is False and short["reason"] == "insufficient_bars"


def test_graceful_skip_without_network_and_no_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(v9, "LOCK_CACHE", tmp_path / "lock")
    monkeypatch.setattr(v9, "CACHE_DIR", tmp_path / "f9")
    monkeypatch.setattr(v9, "LOCK_CACHE", tmp_path / "lock")
    monkeypatch.setattr(sb, "_fetch_for_backtest",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline")))
    report = v9.run_validation(symbols={"EURUSD": "EURUSD=X"},
                               kinds=("breakout_h1",))
    assert report["cells_count"] == 0
    err = report["symbols"]["EURUSD"]["breakout_h1"]
    assert "offline" in err["error"] or "no breakout_h1 data" in err["error"]
    assert err["costs_measured"] is False and err["costs_source"] == "assumption"
    assert report["verdict"]["f9"] == "NO-GO"
    assert report["h70"]["verdict"] == "rejected"
    assert v9.validate_report_schema(report) == []


def test_cache_fallback_without_network(tmp_path, monkeypatch):
    df = _df(80)
    lock = tmp_path / "lock"
    v9._write_cache(df, lock / "EURUSD_1h_2y.json")
    monkeypatch.setattr(v9, "LOCK_CACHE", lock)
    monkeypatch.setattr(v9, "CACHE_DIR", tmp_path / "f9")
    monkeypatch.setattr(sb, "_fetch_for_backtest",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no net")))
    out, source = v9.load_market_data("EURUSD", "EURUSD=X", "breakout_h1")
    assert source == "cache" and len(out) == 80
    assert list(out.columns) == ["open", "high", "low", "close"]


def test_run_validation_schema_and_multiple_testing_counts(monkeypatch):
    trades = _monthly_trades(18)
    monkeypatch.setattr(v9, "load_market_data",
                        lambda sym, yahoo, kind: (_df(120), "cache"))
    monkeypatch.setattr(sb, "run_event_backtest",
                        lambda *a, **k: [dict(t) for t in trades])
    monkeypatch.setattr(v9, "lookahead_audit",
                        lambda *a, **k: {"passed": True, "trades_compared": 1})
    report = v9.run_validation(symbols={"EURUSD": "EURUSD=X"},
                               kinds=("breakout_h1", "reversal_m5"))
    assert v9.validate_report_schema(report) == []
    assert report["cells_count"] == 2
    mt = report["multiple_testing"]
    assert mt["cells_count"] == 2
    assert len(mt["tests"]) == 2
    assert mt["bonferroni"]["k_tests"] == 2
    assert mt["holm"]["k_tests"] == 2 and mt["bh"]["k_tests"] == 2
    assert len(report["tables"]) == 2 * 3 * 4
    assert all(r["costs_measured"] is False
               and r["costs_source"] == "assumption" for r in report["tables"])
    assert report["lookahead"]["all_passed"] is True
    assert report["oracle_comparison"]["applicable"] is False
    assert report["costs"]["costs_measured"] is False
    assert report["verdict"]["costs_source"] == "assumption"


def test_event_recording_schema(tmp_path):
    report = {
        "cells_count": 20,
        "kill_summary": {"killed_count": 20},
        "go_summary": {"go_count": 0},
        "h70": {"verdict": "rejected", "status": "N"},
        "verdict": {"f9": "NO-GO", "costs_measured": False,
                    "costs_source": "assumption"},
    }
    path = tmp_path / "agent_events.jsonl"
    ev = v9.emit_validation_event(report, path=path)
    rows = [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) == 1 and rows[0] == ev
    assert set(ev) == {"ts", "seat", "kind", "text", "artifact"}
    assert ev["seat"] == "CHIEF" and ev["kind"] == "validation_f9"
    assert ev["artifact"]["verdict"] == "NO-GO"
    assert ev["artifact"]["h70"] == "rejected"
    assert ev["artifact"]["costs_measured"] is False
    assert ev["artifact"]["costs_source"] == "assumption"
    assert "T" in ev["ts"]


def test_validate_report_schema_rejects_broken():
    broken = {"schema_version": "bad", "phase": "F9"}
    errors = v9.validate_report_schema(broken)
    assert any("schema_version" in e for e in errors)
    assert any("missing costs" in e for e in errors)
    assert any("verdict.f9" in e for e in errors)
