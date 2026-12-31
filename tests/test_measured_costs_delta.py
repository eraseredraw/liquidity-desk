# -*- coding: utf-8 -*-
"""Tests for F9/F9b measured-vs-assumption cost delta (F1 step 2)."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.costs as costs  # noqa: E402
import liquidity_desk.research.measured_costs_delta as delta  # noqa: E402


def _measured_file(tmp_path: Path, symbols: list[str] | None = None,
                   name: str = "measured.json") -> Path:
    syms = list(costs.DEFAULT_SYMBOLS) if symbols is None else symbols
    row = {
        "spread_pct": 0.00012,
        "commission_pct": 0.00005,
        "swap_pct_per_day": 0.00002,
        "slippage_pct": 0.00002,
    }
    data = {
        "_meta": {"measured": True, "source": "mt5-demo-2026-12-31",
                  "date": "2026-12-31"},
        "defaults": dict(row),
        "symbols": {s: dict(row) for s in syms},
    }
    path = tmp_path / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _split(net_dev: float, net_oos: float, net_hold: float,
           measured: bool = True, source: str = "measured") -> dict:
    def part(n: int, net: float, wr: float) -> dict:
        summary = {"n_closed": n, "net_exp": net, "gross_exp": net + 0.05,
                   "winrate_net": wr, "costs_measured": measured,
                   "costs_source": source}
        return {"summary": summary, "costs_measured": measured,
                "costs_source": source}

    return {
        "costs_measured": measured,
        "costs_source": source,
        "splits": {
            "dev": part(10, net_dev, 0.4),
            "oos": part(20, net_oos, 0.42),
            "holdout": part(15, net_hold, 0.45),
        },
    }


def _f9_report(verdict: str, cells: dict[str, dict], measured: bool,
               source: str) -> dict:
    symbols: dict[str, dict] = {}
    for key, cell in cells.items():
        sym, kind = key.split(":")
        symbols.setdefault(sym, {})[kind] = cell
    return {
        "verdict": {"f9": verdict},
        "costs": {"measured": measured, "source": source},
        "symbols": symbols,
    }


def _f9b_report(verdict: str, cells: dict[str, dict], measured: bool,
                source: str) -> dict:
    symbols: dict[str, dict] = {}
    for key, cell in cells.items():
        sym, kind, tkey = key.split(":")
        symbols.setdefault(sym, {}).setdefault(kind, {})[tkey] = cell
    return {
        "verdict": {"f9b": verdict},
        "costs": {"measured": measured, "source": source},
        "symbols": symbols,
    }


def _baseline_files(tmp_path: Path) -> tuple[Path, Path, dict]:
    f9 = _f9_report(
        "NO-GO",
        {"EURUSD:zone_liquidity": _split(0.10, 0.20, 0.30, False, "assumption"),
         "XAUUSD:zone_liquidity": _split(-0.10, -0.20, -0.30, False, "assumption")},
        False, "assumption",
    )
    f9b = _f9b_report(
        "NO-GO",
        {"EURUSD:zone_liquidity:t1": _split(0.05, 0.10, 0.15, False, "assumption")},
        False, "assumption",
    )
    p9 = tmp_path / "f9.json"
    p9b = tmp_path / "f9b.json"
    p9.write_text(json.dumps(f9), encoding="utf-8")
    p9b.write_text(json.dumps(f9b), encoding="utf-8")
    return p9, p9b, {"f9": f9, "f9b": f9b}


def test_blocked_without_env_writes_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(costs.MEASURED_COSTS_ENV, raising=False)
    env = delta.measured_env_status()
    assert env["status"] == "BLOCKED"
    assert env["costs_source"] == "assumption"
    assert env["measured"] is False

    def _boom():
        raise AssertionError("runner must not be called when BLOCKED")

    out = tmp_path / "delta.json"
    payload = delta.run_delta(out_path=out, runner_f9=_boom, runner_f9b=_boom)
    assert payload["status"] == "BLOCKED"
    assert payload["costs_source"] == "assumption"
    assert payload["measured"] is False
    assert not out.exists()

    assert delta.main(["--out", str(out), "--no-write"]) == 0
    assert delta.main(["--out", str(out), "--no-write", "--strict"]) == 2
    assert not out.exists()
    assert "BLOCKED" in capsys.readouterr().out


def test_blocked_with_invalid_measured_file(tmp_path, monkeypatch):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"_meta": {"measured": False, "source": "assumption"},
                               "defaults": {}, "symbols": {}}), encoding="utf-8")
    monkeypatch.setenv(costs.MEASURED_COSTS_ENV, str(bad))
    env = delta.measured_env_status()
    assert env["status"] == "BLOCKED"
    assert env["measured"] is False
    assert "rejected" in env["reason"]

    missing = tmp_path / "missing.json"
    monkeypatch.setenv(costs.MEASURED_COSTS_ENV, str(missing))
    assert delta.measured_env_status()["status"] == "BLOCKED"

    out = tmp_path / "delta.json"
    payload = delta.run_delta(out_path=out)
    assert payload["status"] == "BLOCKED"
    assert not out.exists()


def test_delta_math_with_full_coverage(tmp_path, monkeypatch):
    measured = _measured_file(tmp_path)
    monkeypatch.setenv(costs.MEASURED_COSTS_ENV, str(measured))
    p9, p9b, base = _baseline_files(tmp_path)
    out = tmp_path / "delta.json"

    measured_f9 = _f9_report(
        "NO-GO",
        {"EURUSD:zone_liquidity": _split(0.06, 0.12, 0.18),
         "XAUUSD:zone_liquidity": _split(-0.16, -0.26, -0.38)},
        True, "mt5-demo-2026-12-31",
    )
    measured_f9b = _f9b_report(
        "GO",
        {"EURUSD:zone_liquidity:t1": _split(0.01, 0.04, 0.08)},
        True, "mt5-demo-2026-12-31",
    )
    payload = delta.run_delta(
        out_path=out, assumption_f9_path=p9, assumption_f9b_path=p9b,
        runner_f9=lambda: measured_f9, runner_f9b=lambda: measured_f9b,
    )
    assert payload["status"] == "OK"
    assert payload["measured"] is True
    assert payload["costs_source"] == "mt5-demo-2026-12-31"
    assert payload["coverage"]["missing_symbols"] == []

    f9 = payload["delta"]["f9"]
    assert f9["verdict_changed"] is False
    assert f9["delta"]["cells_compared"] == 2
    eur = f9["delta"]["cells"]["EURUSD:zone_liquidity"]
    assert eur["delta_net_exp"] == {
        "dev": pytest.approx(-0.04),
        "oos": pytest.approx(-0.08),
        "holdout": pytest.approx(-0.12),
    }
    assert eur["measured"]["holdout"]["costs_source"] == "measured"
    assert eur["measured"]["holdout"]["costs_measured"] is True
    assert eur["assumption"]["holdout"]["costs_measured"] is False
    xau = f9["delta"]["cells"]["XAUUSD:zone_liquidity"]
    assert xau["delta_net_exp"]["holdout"] == pytest.approx(-0.08)
    assert f9["delta"]["mean_delta_holdout_net_exp"] == pytest.approx(-0.10)
    assert f9["delta"]["mean_delta_oos_net_exp"] == pytest.approx(-0.07)

    f9b = payload["delta"]["f9b"]
    assert f9b["verdict_changed"] is True
    assert f9b["assumption_verdict"] == "NO-GO"
    assert f9b["measured_verdict"] == "GO"
    assert f9b["delta"]["cells"]["EURUSD:zone_liquidity:t1"]["delta_net_exp"]["holdout"] == \
        pytest.approx(-0.07)

    written = json.loads(out.read_text(encoding="utf-8"))
    assert written["status"] == "OK"
    assert written["delta"]["f9"]["delta"]["cells_compared"] == 2
    # immutable assumption baseline files are only read, never rewritten
    assert json.loads(p9.read_text(encoding="utf-8")) == base["f9"]
    assert json.loads(p9b.read_text(encoding="utf-8")) == base["f9b"]


def test_partial_coverage_reports_missing_symbols(tmp_path, monkeypatch):
    measured = _measured_file(tmp_path, symbols=["EURUSD"], name="partial.json")
    monkeypatch.setenv(costs.MEASURED_COSTS_ENV, str(measured))
    env = delta.measured_env_status()
    assert env["status"] == "PARTIAL"
    assert env["measured"] is False
    assert env["covered_symbols"] == ["EURUSD"]
    assert "XAUUSD" in env["missing_symbols"]

    p9, p9b, _ = _baseline_files(tmp_path)
    out = tmp_path / "delta.json"
    payload = delta.run_delta(
        out_path=out, assumption_f9_path=p9, assumption_f9b_path=p9b,
        runner_f9=lambda: _f9_report(
            "NO-GO", {"EURUSD:zone_liquidity": _split(0.06, 0.12, 0.18)},
            True, "mt5-demo-2026-12-31"),
        runner_f9b=lambda: _f9b_report(
            "NO-GO", {"EURUSD:zone_liquidity:t1": _split(0.01, 0.04, 0.08)},
            True, "mt5-demo-2026-12-31"),
    )
    assert payload["status"] == "PARTIAL"
    assert payload["measured"] is False
    assert payload["delta"]["f9"]["delta"]["cells_only_assumption"] == [
        "XAUUSD:zone_liquidity"]
    assert out.is_file()


def test_sample_mismatch_is_rejected_without_writing(tmp_path, monkeypatch):
    measured = _measured_file(tmp_path)
    monkeypatch.setenv(costs.MEASURED_COSTS_ENV, str(measured))
    base_f9 = _f9_report("NO-GO", {
        "EURUSD:zone_liquidity": {**_split(0.10, 0.20, 0.30, False, "assumption"),
                                  "data": {"bars": 100, "start": "a", "end": "b"}},
    }, False, "assumption")
    base_f9b = _f9b_report("NO-GO", {
        "EURUSD:zone_liquidity:t1": {**_split(0.05, 0.10, 0.15, False, "assumption"),
                                     "data": {"bars": 50, "start": "a", "end": "b"}},
    }, False, "assumption")
    p9 = tmp_path / "f9.json"
    p9b = tmp_path / "f9b.json"
    p9.write_text(json.dumps(base_f9), encoding="utf-8")
    p9b.write_text(json.dumps(base_f9b), encoding="utf-8")
    out = tmp_path / "delta.json"
    payload = delta.run_delta(
        out_path=out, assumption_f9_path=p9, assumption_f9b_path=p9b,
        runner_f9=lambda: _f9_report("NO-GO", {
            "EURUSD:zone_liquidity": {**_split(0.06, 0.12, 0.18),
                                      "data": {"bars": 101, "start": "a", "end": "c"}},
        }, True, "mt5-demo-2026-12-31"),
        runner_f9b=lambda: _f9b_report("NO-GO", {
            "EURUSD:zone_liquidity:t1": {**_split(0.01, 0.04, 0.08),
                                         "data": {"bars": 50, "start": "a", "end": "b"}},
        }, True, "mt5-demo-2026-12-31"),
    )
    assert payload["status"] == "SAMPLE_MISMATCH"
    assert payload["mismatch_count"] == 1
    assert payload["mismatches"][0]["report"] == "f9"
    assert not out.exists()


def test_default_runners_are_pinned_to_cache(tmp_path, monkeypatch):
    import os
    from liquidity_desk.trading import validation_f9, validation_f9b
    measured = _measured_file(tmp_path)
    monkeypatch.setenv(costs.MEASURED_COSTS_ENV, str(measured))
    monkeypatch.delenv("LD_F9_PREFER_CACHE", raising=False)
    base_f9 = _f9_report("NO-GO", {
        "EURUSD:zone_liquidity": {**_split(0.10, 0.20, 0.30, False, "assumption"),
                                  "data": {"bars": 100, "start": "a", "end": "b"}},
    }, False, "assumption")
    base_f9b = _f9b_report("NO-GO", {
        "EURUSD:zone_liquidity:t1": {**_split(0.05, 0.10, 0.15, False, "assumption"),
                                     "data": {"bars": 50, "start": "a", "end": "b"}},
    }, False, "assumption")
    p9 = tmp_path / "f9.json"
    p9b = tmp_path / "f9b.json"
    p9.write_text(json.dumps(base_f9), encoding="utf-8")
    p9b.write_text(json.dumps(base_f9b), encoding="utf-8")
    seen = {}

    def run_f9():
        seen["f9"] = os.environ.get("LD_F9_PREFER_CACHE")
        return _f9_report("NO-GO", {
            "EURUSD:zone_liquidity": {**_split(0.06, 0.12, 0.18),
                                      "data": {"bars": 100, "start": "a", "end": "b"}},
        }, True, "mt5-demo-2026-12-31")

    def run_f9b():
        seen["f9b"] = os.environ.get("LD_F9_PREFER_CACHE")
        return _f9b_report("NO-GO", {
            "EURUSD:zone_liquidity:t1": {**_split(0.01, 0.04, 0.08),
                                         "data": {"bars": 50, "start": "a", "end": "b"}},
        }, True, "mt5-demo-2026-12-31")

    monkeypatch.setattr(validation_f9, "run_validation", run_f9)
    monkeypatch.setattr(validation_f9b, "run_validation", run_f9b)
    out = tmp_path / "delta.json"
    payload = delta.run_delta(out_path=out, assumption_f9_path=p9,
                              assumption_f9b_path=p9b)
    assert payload["status"] == "OK"
    assert seen == {"f9": "1", "f9b": "1"}
    assert os.environ.get("LD_F9_PREFER_CACHE") is None
    assert out.is_file()


def test_baseline_missing_returns_error(tmp_path, monkeypatch):
    measured = _measured_file(tmp_path)
    monkeypatch.setenv(costs.MEASURED_COSTS_ENV, str(measured))
    out = tmp_path / "delta.json"
    payload = delta.run_delta(
        out_path=out, assumption_f9_path=tmp_path / "none.json",
        assumption_f9b_path=tmp_path / "none2.json",
        runner_f9=lambda: (_ for _ in ()).throw(AssertionError("no run")),
        runner_f9b=lambda: (_ for _ in ()).throw(AssertionError("no run")),
    )
    assert payload["status"] == "BASELINE_MISSING"
    assert not out.exists()
