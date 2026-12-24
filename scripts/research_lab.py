#!/usr/bin/env python3
"""Offline research-lab runner (Phase 3, paper-only, zero budget).

Explicit CLI invocation is the opt-in. The runner reads a local attributed
dataset and a list of preregistered experiment specs, executes one resumable
cycle, and appends results to a JSONL file. It never calls network services,
never touches broker/live execution, never mutates paper orders or production
strategies/risk limits, and rejects HOLDOUT specs.

Dataset JSON schema:
    {"data": {"GBPJPY": [{"time": ..., "open": ..., "high": ..., "low": ...,
                           "close": ...}, ...]},
     "provenance": {"GBPJPY": {"symbol": "GBPJPY", "provider": "yahoo",
                                "source_symbol": "GBPJPY=X",
                                "instrument_fidelity": "exact",
                                "interval": "1h"}}}

Specs JSON schema: either a JSON list of experiment specs or {"specs": [...]}.

Usage:
    python scripts/research_lab.py --dataset data.json --specs specs.json
    python scripts/research_lab.py --dataset data.json --specs specs.json \
        --results var/research_results.jsonl
    python scripts/research_lab.py --orchestrate --dataset data.json \
        --specs specs.json --registry var/research_registry.jsonl
    python scripts/research_lab.py --overview --results var/research_results.jsonl
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from liquidity_desk.research import research_lab as lab  # noqa: E402


def _load_json(path: Path, label: str):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"cannot read {label} {path}: {exc}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dataset", default=None, help="attributed OHLC dataset JSON")
    ap.add_argument("--specs", default=None, help="experiment specs JSON")
    ap.add_argument("--results", default=None, help="append-only JSONL results path")
    ap.add_argument("--registry", default=None, help="append-only research registry JSONL")
    ap.add_argument("--control", default=None, help="research pause/resume control JSON")
    ap.add_argument("--single-snapshot", default=None,
                    help="read-only single_entry paper snapshot JSON (for --orchestrate)")
    ap.add_argument("--lot-snapshot", default=None,
                    help="read-only lot_acceleration paper snapshot JSON (for --orchestrate)")
    ap.add_argument("--max-experiments", type=int, default=3,
                    help="resource limit for one orchestrated cycle (1..20)")
    ap.add_argument("--orchestrate", action="store_true",
                    help="run full observe→hypothesize→run→challenge→recommend cycle")
    ap.add_argument("--overview", action="store_true",
                    help="print read-only research overview/report JSON and exit")
    ap.add_argument("--now", default=None, help="fixed ISO timestamp for reproducibility")
    args = ap.parse_args(argv)

    if args.overview:
        from liquidity_desk.research import research_orchestrator as orch
        try:
            overview = orch.build_overview(
                None, None,
                results_path=Path(args.results) if args.results else None,
                registry_path=Path(args.registry) if args.registry else None,
                control_path=Path(args.control) if args.control else None)
        except (ValueError, OSError) as exc:
            raise SystemExit(f"overview failed: {exc}")
        print(json.dumps(overview, ensure_ascii=False, indent=2))
        return 0

    if not args.dataset or not args.specs:
        raise SystemExit("--dataset и --specs обязательны (или используйте --overview)")
    dataset = _load_json(Path(args.dataset), "dataset")
    if not isinstance(dataset, dict):
        raise SystemExit("dataset JSON must be an object with 'data' and 'provenance'")
    specs_raw = _load_json(Path(args.specs), "specs")
    specs = specs_raw.get("specs") if isinstance(specs_raw, dict) else specs_raw
    if not isinstance(specs, list):
        raise SystemExit("specs JSON must be a list or {'specs': [...]}")
    data = dataset.get("data") or {}
    provenance = dataset.get("provenance") or {}

    if args.orchestrate:
        from liquidity_desk.research import research_orchestrator as orch
        single = (_load_json(Path(args.single_snapshot), "single snapshot")
                  if args.single_snapshot else None)
        lot = (_load_json(Path(args.lot_snapshot), "lot snapshot")
               if args.lot_snapshot else None)
        try:
            outcome = orch.research_cycle(
                specs, data, provenance,
                single_snapshot=single, lot_snapshot=lot,
                results_path=Path(args.results) if args.results else None,
                registry_path=Path(args.registry) if args.registry else None,
                control_path=Path(args.control) if args.control else None,
                now=args.now, enabled=True, max_experiments=args.max_experiments)
        except (ValueError, OSError) as exc:
            raise SystemExit(f"orchestrated cycle failed: {exc}")
    else:
        outcome = lab.autonomous_cycle(
            specs, data, provenance,
            results_path=Path(args.results) if args.results else None,
            now=args.now,
            enabled=True,
        )
    print(json.dumps(outcome, ensure_ascii=False, indent=2))
    return 0 if outcome.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
