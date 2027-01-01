#!/usr/bin/env python3
"""Read-only product doctor for Liquidity Desk.

Checks the local install, configs, reports, honest gates/costs status and
optional running server. It never places orders, never mutates state and never
claims profitability; it only separates "manual/paper product works" from
"real-money live trading is validated".

Usage:
    python3 scripts/doctor.py
    python3 scripts/doctor.py --json
    LD_PORT=8765 python3 scripts/doctor.py
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

REQUIRED_MODULES = ("pandas", "numpy", "requests", "fastapi", "uvicorn")
OPTIONAL_MODULES = ("matplotlib",)
REQUIRED_CONFIGS = ("config/risk_guard.json", "config/sentinel_config.json",
                    "config/costs.json")
REQUIRED_REPORTS = ("reports/f9_validation_report.json",
                    "reports/f9b_validation_report.json",
                    "reports/backtest_grid.json")


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _age_days(value) -> float | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return round(max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 86400.0), 1)


def _check(check_id: str, status: str, detail: str) -> dict:
    return {"id": check_id, "status": status, "detail": detail}


def _server_health(port: int) -> dict:
    url = os.environ.get("LD_BASE_URL", f"http://127.0.0.1:{port}").rstrip("/")
    try:
        with urllib.request.urlopen(url + "/api/health", timeout=2.0) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        return {"reachable": True, "url": url, "ok": data.get("ok"),
                "paper_tick_interval_s": data.get("paper_tick_interval_s"),
                "paper_samples_count": data.get("paper_samples_count")}
    except Exception as exc:
        return {"reachable": False, "url": url, "error": f"{type(exc).__name__}: {exc}"}


def collect(port: int | None = None) -> dict:
    port = port if port is not None else int(os.environ.get("LD_PORT", "8000") or 8000)
    checks = []
    py_ok = sys.version_info >= (3, 11)
    checks.append(_check("python", "ok" if py_ok else "fail", sys.version.split()[0]))
    missing = []
    for name in REQUIRED_MODULES:
        try:
            importlib.import_module(name)
        except Exception:
            missing.append(name)
    checks.append(_check("dependencies", "ok" if not missing else "fail",
                         "all required imports work" if not missing
                         else "import failed: " + ", ".join(missing)))
    optional_missing = []
    for name in OPTIONAL_MODULES:
        try:
            importlib.import_module(name)
        except Exception:
            optional_missing.append(name)
    checks.append(_check("optional_dependencies", "ok" if not optional_missing else "warn",
                         "all optional imports present" if not optional_missing
                         else "optional missing (charts disabled): " + ", ".join(optional_missing)))
    missing_cfg = [rel for rel in REQUIRED_CONFIGS if not (ROOT / rel).is_file()]
    checks.append(_check("configs", "ok" if not missing_cfg else "fail",
                         "required configs present" if not missing_cfg
                         else "missing: " + ", ".join(missing_cfg)))
    data_source = (ROOT / "config/data_source.json").is_file()
    checks.append(_check("data_source_keys", "ok" if data_source else "warn",
                         "present" if data_source else "absent (keyless provider chain still works)"))
    missing_reports = [rel for rel in REQUIRED_REPORTS if not (ROOT / rel).is_file()]
    checks.append(_check("reports", "ok" if not missing_reports else "fail",
                         "validation reports present" if not missing_reports
                         else "missing: " + ", ".join(missing_reports)))

    f9 = _read_json(ROOT / "reports/f9_validation_report.json") or {}
    f9b = _read_json(ROOT / "reports/f9b_validation_report.json") or {}
    grid = _read_json(ROOT / "reports/backtest_grid.json") or {}
    f9_verdict = (f9.get("verdict") or {}).get("f9") if isinstance(f9.get("verdict"), dict) else None
    f9b_verdict = (f9b.get("verdict") or {}).get("f9b") if isinstance(f9b.get("verdict"), dict) else None
    grid_age = _age_days(grid.get("generated"))
    checks.append(_check("f9_verdict", "warn" if f9_verdict == "NO-GO" else "ok",
                         f"F9={f9_verdict or 'missing'} (immutable)"))
    checks.append(_check("f9b_verdict", "warn" if f9b_verdict == "NO-GO" else "ok",
                         f"F9b={f9b_verdict or 'missing'} (immutable)"))

    costs_measured = None
    try:
        from liquidity_desk.core import costs
        meta = (costs.load_costs() or {}).get("_meta") or {}
        costs_measured = bool(meta.get("measured"))
        costs_source = str(meta.get("source") or "unknown")
    except Exception as exc:
        costs_source = f"error: {type(exc).__name__}: {exc}"
    checks.append(_check("costs", "ok" if costs_measured else "warn",
                         f"measured={bool(costs_measured)} source={costs_source}"))

    gates_summary = {"stale": [], "overridden": [], "enabled": []}
    try:
        from liquidity_desk.core import trading_gates
        gates = trading_gates.status()
        if isinstance(gates, dict):
            for sym, gate in sorted(gates.items()):
                if not isinstance(gate, dict):
                    continue
                if gate.get("enabled"):
                    gates_summary["enabled"].append(sym)
                if gate.get("snapshot_stale"):
                    gates_summary["stale"].append(sym)
                if gate.get("owner_override"):
                    gates_summary["overridden"].append(sym)
    except Exception as exc:
        gates_summary["error"] = f"{type(exc).__name__}: {exc}"
    stale_or_overridden = sorted(set(gates_summary["stale"]) | set(gates_summary["overridden"]))
    checks.append(_check("gates", "warn" if stale_or_overridden or grid_age is None else "ok",
                         f"enabled={gates_summary['enabled']}; stale={gates_summary['stale']}; "
                         f"override={gates_summary['overridden']}; grid_age_days={grid_age}"))

    paper_state = (ROOT / "var/paper_state.json").is_file()
    samples = 0
    sample_integrity = None
    samples_exist = False
    try:
        from liquidity_desk.trading import paper_samples
        summary = paper_samples.summary()
        samples = int(summary.get("ticks") or 0)
        sample_integrity = summary.get("integrity")
        samples_exist = summary.get("exists", True)
    except Exception as exc:
        sample_integrity = {"ok": False, "issues": [f"{type(exc).__name__}: {exc}"]}
    checks.append(_check("paper_state", "ok" if paper_state else "warn",
                         "present" if paper_state else "absent (created on first paper order/tick)"))
    if not samples_exist:
        samples_status, samples_detail = "warn", "not created yet (no paper ticks)"
    elif not isinstance(sample_integrity, dict) or not sample_integrity.get("ok", True):
        issues = (sample_integrity or {}).get("issue_count",
                                              len((sample_integrity or {}).get("issues") or []))
        samples_status, samples_detail = "fail", f"ticks={samples}; corrupt journal ({issues} issue(s))"
    else:
        samples_status = "ok" if samples > 0 else "warn"
        samples_detail = f"ticks={samples}; integrity=ok"
    checks.append(_check("paper_samples", samples_status, samples_detail))

    health = _server_health(port)
    checks.append(_check("server", "ok" if health.get("reachable") else "warn",
                         f"{health.get('url')} reachable" if health.get("reachable")
                         else f"{health.get('url')} not reachable: {health.get('error')}"))

    core_ok = all(c["status"] != "fail" for c in checks)
    blockers = []
    if f9_verdict == "NO-GO":
        blockers.append("F9 NO-GO (H70 rejected; immutable)")
    if f9b_verdict == "NO-GO":
        blockers.append("F9b NO-GO (fallback rejected; immutable)")
    if costs_measured is not True:
        blockers.append("costs are assumption (measured=false); supply LD_MEASURED_COSTS export")
    if gates_summary["stale"]:
        blockers.append("validation snapshot stale for: " + ", ".join(gates_summary["stale"]))
    if gates_summary["overridden"]:
        blockers.append("owner gate override active: " + ", ".join(gates_summary["overridden"]))
    blockers.append("no broker/live execution adapter; product is manual/paper-only")
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "core_ok": core_ok,
        "manual_paper_ready": core_ok,
        "live_trading_ready": False,
        "checks": checks,
        "gates": gates_summary,
        "costs_measured": costs_measured,
        "f9": f9_verdict,
        "f9b": f9b_verdict,
        "grid_age_days": grid_age,
        "paper_samples_ticks": samples,
        "paper_samples_integrity": sample_integrity,
        "server": health,
        "live_blockers": blockers,
        "note": ("Manual analysis / paper research only. No profitability claim; "
                 "F9/F9b NO-GO; live trading not enabled."),
    }


def render_text(result: dict) -> str:
    lines = ["Liquidity Desk doctor",
             "=====================",
             f"manual/paper product: {'READY' if result['manual_paper_ready'] else 'NOT READY'}",
             f"real-money live trading: {'READY' if result['live_trading_ready'] else 'NOT READY'}",
             ""]
    for check in result["checks"]:
        mark = {"ok": "[OK]", "warn": "[WARN]", "fail": "[FAIL]"}.get(check["status"], "[?]")
        lines.append(f"{mark:6s} {check['id']}: {check['detail']}")
    lines.append("")
    lines.append("Live/money blockers:")
    for item in result["live_blockers"]:
        lines.append(f"  - {item}")
    lines.append("")
    lines.append(result["note"])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Liquidity Desk read-only product doctor")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--port", type=int, default=None, help="local web UI port")
    args = parser.parse_args(argv)
    result = collect(port=args.port)
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else render_text(result))
    return 0 if result["manual_paper_ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
