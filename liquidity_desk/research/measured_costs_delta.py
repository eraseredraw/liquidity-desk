# -*- coding: utf-8 -*-
"""measured_costs_delta.py — F9/F9b delta on measured costs vs assumption.

Recomputes F9 and F9b validation under the operator-supplied measured costs
(``LD_MEASURED_COSTS``) and reports the delta in net expectancy per cell and
verdicts against the immutable assumption-based reports. Without a valid
export the tool returns ``status=BLOCKED`` and writes nothing; it never
rewrites ``reports/f9*_validation_report.json``.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path

from liquidity_desk.core import costs as core_costs
from liquidity_desk.data.validate_costs import validate_costs

HERE = Path(__file__).resolve().parents[2]
REPORT_F9 = HERE / "reports" / "f9_validation_report.json"
REPORT_F9B = HERE / "reports" / "f9b_validation_report.json"
DELTA_REPORT = HERE / "reports" / "f9_measured_costs_delta.json"


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def measured_env_status() -> dict:
    """Status of the LD_MEASURED_COSTS opt-in path (BLOCKED/PARTIAL/OK)."""
    env_path = os.environ.get(core_costs.MEASURED_COSTS_ENV, "").strip()
    if not env_path:
        return {
            "status": "BLOCKED",
            "reason": "LD_MEASURED_COSTS is not set; assumption costs stay active",
            "costs_source": "assumption",
            "measured": False,
        }
    path = Path(env_path).expanduser()
    ok, errors = validate_costs(path)
    if not ok:
        return {
            "status": "BLOCKED",
            "reason": "measured costs file rejected: " + "; ".join(errors[:5]),
            "costs_source": "assumption",
            "measured": False,
            "measured_file": str(path),
        }
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "status": "BLOCKED",
            "reason": f"measured costs unreadable: {type(exc).__name__}: {exc}",
            "costs_source": "assumption",
            "measured": False,
            "measured_file": str(path),
        }
    meta = data.get("_meta") or {}
    covered = sorted((data.get("symbols") or {}).keys())
    missing = sorted(set(core_costs.DEFAULT_SYMBOLS) - set(covered))
    status = "OK" if not missing else "PARTIAL"
    return {
        "status": status,
        "costs_source": str(meta.get("source") or "measured"),
        "measured": status == "OK",
        "measured_file": str(path),
        "date": meta.get("date"),
        "covered_symbols": covered,
        "missing_symbols": missing,
        "provenance_present": isinstance(meta.get("provenance"), dict),
    }


def _split_metrics(cell: dict) -> dict:
    out = {}
    for tier in ("dev", "oos", "holdout"):
        part = (cell.get("splits") or {}).get(tier) or {}
        summary = part.get("summary") or {}
        out[tier] = {
            "n_closed": summary.get("n_closed"),
            "net_exp": summary.get("net_exp"),
            "gross_exp": summary.get("gross_exp"),
            "winrate_net": summary.get("winrate_net"),
            "costs_measured": bool(part.get("costs_measured", summary.get("costs_measured", False))),
            "costs_source": part.get("costs_source", summary.get("costs_source", "assumption")),
        }
    return out


def extract_f9_cells(report: dict) -> dict[str, dict]:
    cells: dict[str, dict] = {}
    for sym, kinds in (report.get("symbols") or {}).items():
        if not isinstance(kinds, dict):
            continue
        for kind, cell in kinds.items():
            if not isinstance(cell, dict) or cell.get("error"):
                continue
            cells[f"{sym}:{kind}"] = {
                "symbol": sym, "setup": kind,
                "splits": _split_metrics(cell),
            }
    return cells


def extract_f9b_cells(report: dict) -> dict[str, dict]:
    cells: dict[str, dict] = {}
    for sym, kinds in (report.get("symbols") or {}).items():
        if not isinstance(kinds, dict):
            continue
        for kind, blocks in kinds.items():
            if not isinstance(blocks, dict):
                continue
            for tkey, cell in blocks.items():
                if not isinstance(cell, dict) or cell.get("error"):
                    continue
                cells[f"{sym}:{kind}:{tkey}"] = {
                    "symbol": sym, "setup": kind, "target_key": tkey,
                    "splits": _split_metrics(cell),
                }
    return cells


def _num_delta(measured, assumption):
    if not isinstance(measured, (int, float)) or not isinstance(assumption, (int, float)):
        return None
    return round(float(measured) - float(assumption), 6)


def _delta_section(assumption_cells: dict, measured_cells: dict) -> dict:
    per_cell = {}
    for key in sorted(set(assumption_cells) & set(measured_cells)):
        a = assumption_cells[key]["splits"]
        m = measured_cells[key]["splits"]
        per_cell[key] = {
            "assumption": a,
            "measured": m,
            "delta_net_exp": {
                tier: _num_delta(m[tier]["net_exp"], a[tier]["net_exp"])
                for tier in ("dev", "oos", "holdout")
            },
        }
    holdout_deltas = [c["delta_net_exp"]["holdout"] for c in per_cell.values()
                      if c["delta_net_exp"]["holdout"] is not None]
    oos_deltas = [c["delta_net_exp"]["oos"] for c in per_cell.values()
                  if c["delta_net_exp"]["oos"] is not None]
    return {
        "cells_compared": len(per_cell),
        "cells_only_assumption": sorted(set(assumption_cells) - set(measured_cells)),
        "cells_only_measured": sorted(set(measured_cells) - set(assumption_cells)),
        "mean_delta_holdout_net_exp": (
            round(sum(holdout_deltas) / len(holdout_deltas), 6) if holdout_deltas else None),
        "mean_delta_oos_net_exp": (
            round(sum(oos_deltas) / len(oos_deltas), 6) if oos_deltas else None),
        "cells": per_cell,
    }


def compute_delta(assumption_f9: dict, measured_f9: dict,
                  assumption_f9b: dict, measured_f9b: dict) -> dict:
    return {
        "f9": {
            "assumption_verdict": (assumption_f9.get("verdict") or {}).get("f9"),
            "measured_verdict": (measured_f9.get("verdict") or {}).get("f9"),
            "verdict_changed": ((assumption_f9.get("verdict") or {}).get("f9")
                                != (measured_f9.get("verdict") or {}).get("f9")),
            "assumption_costs": assumption_f9.get("costs"),
            "measured_costs": measured_f9.get("costs"),
            "delta": _delta_section(extract_f9_cells(assumption_f9),
                                    extract_f9_cells(measured_f9)),
        },
        "f9b": {
            "assumption_verdict": (assumption_f9b.get("verdict") or {}).get("f9b"),
            "measured_verdict": (measured_f9b.get("verdict") or {}).get("f9b"),
            "verdict_changed": ((assumption_f9b.get("verdict") or {}).get("f9b")
                                != (measured_f9b.get("verdict") or {}).get("f9b")),
            "assumption_costs": assumption_f9b.get("costs"),
            "measured_costs": measured_f9b.get("costs"),
            "delta": _delta_section(extract_f9b_cells(assumption_f9b),
                                    extract_f9b_cells(measured_f9b)),
        },
    }


def _sample_signature(d: dict) -> dict:
    return {"bars": d.get("bars"), "start": d.get("start"), "end": d.get("end")}


def _f9_signatures(report: dict) -> dict:
    out = {}
    for sym, kinds in (report.get("symbols") or {}).items():
        if not isinstance(kinds, dict):
            continue
        for kind, cell in kinds.items():
            if isinstance(cell, dict) and isinstance(cell.get("data"), dict):
                out[f"{sym}:{kind}"] = _sample_signature(cell["data"])
    return out


def _f9b_signatures(report: dict) -> dict:
    out = {}
    for sym, kinds in (report.get("symbols") or {}).items():
        if not isinstance(kinds, dict):
            continue
        for kind, blocks in kinds.items():
            if not isinstance(blocks, dict):
                continue
            for tkey, cell in blocks.items():
                if isinstance(cell, dict) and isinstance(cell.get("data"), dict):
                    out[f"{sym}:{kind}:{tkey}"] = _sample_signature(cell["data"])
    return out


def sample_mismatches(baseline: dict, measured: dict, label: str) -> list[dict]:
    """Reject comparisons where the frozen baseline and the measured rerun did
    not use the exact same candle sample (bars/start/end per cell)."""
    base_sig = _f9_signatures(baseline) if label == "f9" else _f9b_signatures(baseline)
    meas_sig = _f9_signatures(measured) if label == "f9" else _f9b_signatures(measured)
    if not base_sig:
        return []
    out = []
    for cell, sig in base_sig.items():
        if cell not in meas_sig:
            out.append({"report": label, "cell": cell,
                        "reason": "missing in measured run", "baseline": sig})
        elif meas_sig[cell] != sig:
            out.append({"report": label, "cell": cell,
                        "reason": "sample changed",
                        "baseline": sig, "measured": meas_sig[cell]})
    for cell, sig in meas_sig.items():
        if cell not in base_sig:
            out.append({"report": label, "cell": cell,
                        "reason": "unexpected cell in measured run",
                        "measured": sig})
    return out


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def run_delta(*, out_path: Path | str | None = DELTA_REPORT,
              assumption_f9_path: Path | str = REPORT_F9,
              assumption_f9b_path: Path | str = REPORT_F9B,
              runner_f9=None, runner_f9b=None, write: bool = True) -> dict:
    """Compute F9/F9b measured-vs-assumption delta; BLOCKED without export."""
    env = measured_env_status()
    if env["status"] == "BLOCKED":
        return {
            "status": "BLOCKED",
            "generated": _iso_now(),
            "costs_source": env.get("costs_source", "assumption"),
            "measured": False,
            "reason": env.get("reason"),
            "measured_file": env.get("measured_file"),
            "note": "No valid LD_MEASURED_COSTS export: assumption costs stay active; F9/F9b reports untouched.",
        }
    assumption_f9 = _read_json(Path(assumption_f9_path))
    assumption_f9b = _read_json(Path(assumption_f9b_path))
    if not assumption_f9 or not assumption_f9b:
        return {
            "status": "BASELINE_MISSING",
            "generated": _iso_now(),
            "costs_source": env.get("costs_source"),
            "measured": env.get("measured"),
            "reason": "assumption baseline reports f9/f9b not found",
        }
    default_runners = runner_f9 is None or runner_f9b is None
    if runner_f9 is None:
        from liquidity_desk.trading import validation_f9
        runner_f9 = validation_f9.run_validation
    if runner_f9b is None:
        from liquidity_desk.trading import validation_f9b
        runner_f9b = validation_f9b.run_validation
    # Pin the default runners to local closed-bar caches so the measured rerun
    # uses the same candle sample as the frozen assumption baseline; if the
    # sample differs, reject the comparison instead of blaming costs.
    prev_prefer = os.environ.get("LD_F9_PREFER_CACHE")
    if default_runners:
        os.environ["LD_F9_PREFER_CACHE"] = "1"
    try:
        measured_f9 = runner_f9()
        measured_f9b = runner_f9b()
    finally:
        if default_runners:
            if prev_prefer is None:
                os.environ.pop("LD_F9_PREFER_CACHE", None)
            else:
                os.environ["LD_F9_PREFER_CACHE"] = prev_prefer
    mismatches = (sample_mismatches(assumption_f9, measured_f9, "f9")
                  + sample_mismatches(assumption_f9b, measured_f9b, "f9b"))
    if mismatches:
        return {
            "status": "SAMPLE_MISMATCH",
            "generated": _iso_now(),
            "costs_source": env.get("costs_source"),
            "measured": env.get("measured"),
            "measured_file": env.get("measured_file"),
            "reason": ("measured rerun used a different candle sample than the "
                       "frozen assumption baseline; delta is not attributable to costs"),
            "mismatches": mismatches[:20],
            "mismatch_count": len(mismatches),
        }
    payload = {
        "status": env["status"],
        "generated": _iso_now(),
        "costs_source": env.get("costs_source"),
        "measured": env.get("measured"),
        "measured_file": env.get("measured_file"),
        "coverage": {
            "covered_symbols": env.get("covered_symbols"),
            "missing_symbols": env.get("missing_symbols"),
        },
        "provenance_present": env.get("provenance_present"),
        "note": ("Descriptive delta of net expectancy under measured costs vs the "
                 "immutable assumption F9/F9b reports; F9/F9b protocol, gates and "
                 "evidence reports are not modified."),
        "delta": compute_delta(assumption_f9, measured_f9,
                               assumption_f9b, measured_f9b),
    }
    if write and out_path is not None:
        target = Path(out_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                          encoding="utf-8")
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Recompute F9/F9b on measured costs and show delta vs assumption")
    parser.add_argument("--out", type=Path, default=DELTA_REPORT)
    parser.add_argument("--no-write", action="store_true")
    parser.add_argument("--strict", action="store_true",
                        help="exit 2 when F1 measured costs are BLOCKED")
    args = parser.parse_args(argv)
    payload = run_delta(out_path=args.out, write=not args.no_write)
    print(json.dumps({
        "status": payload.get("status"),
        "costs_source": payload.get("costs_source"),
        "measured": payload.get("measured"),
        "reason": payload.get("reason"),
        "out": None if args.no_write or payload.get("status") == "BLOCKED" else str(args.out),
        "f9": {
            "verdict": ((payload.get("delta") or {}).get("f9") or {}).get("measured_verdict"),
            "mean_delta_holdout": (((payload.get("delta") or {}).get("f9") or {})
                                   .get("delta") or {}).get("mean_delta_holdout_net_exp"),
        },
        "f9b": {
            "verdict": ((payload.get("delta") or {}).get("f9b") or {}).get("measured_verdict"),
            "mean_delta_holdout": (((payload.get("delta") or {}).get("f9b") or {})
                                   .get("delta") or {}).get("mean_delta_holdout_net_exp"),
        },
    }, ensure_ascii=False, indent=2))
    if args.strict and payload.get("status") == "BLOCKED":
        return 2
    if payload.get("status") == "SAMPLE_MISMATCH":
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
