"""Validate a measured costs file (config/costs.json or costs_measured.json).

An assumption-based config must fail this check: measured=true and a real
source are mandatory, and every cost field must be present and numeric.
Per-symbol measured/source/fetched_at flags are checked when present (legacy
rows without flags count as measured); measured=false rows must carry
source='assumption'. This module only reads the file; it never rewrites it.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

REQUIRED_FIELDS = ("spread_pct", "commission_pct", "swap_pct_per_day")
OPTIONAL_FIELDS = ("slippage_pct",)
PROVENANCE_SECTIONS = ("spread", "commission", "swap", "slippage", "symbols")


def _check_field(row: dict, prefix: str, field: str) -> list[str]:
    label = f"{prefix}.{field}"
    if field not in row:
        return [f"{label} missing"]
    value = row[field]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return [f"{label} must be a number"]
    if not math.isfinite(value) or value < 0:
        return [f"{label} must be finite and >= 0"]
    if field == "spread_pct" and value == 0:
        return [f"{label} must be > 0 for a measured spread"]
    return []


def _check_fields(row: dict, prefix: str) -> list[str]:
    errors: list[str] = []
    for field in REQUIRED_FIELDS:
        errors.extend(_check_field(row, prefix, field))
    for field in OPTIONAL_FIELDS:
        if field in row:
            errors.extend(_check_field(row, prefix, field))
    return errors


def _check_symbol_flags(symbol: str, row: dict) -> list[str]:
    """Per-symbol measured/source/fetched_at flags (legacy rows = measured)."""
    prefix = f"symbols.{symbol}"
    errors: list[str] = []
    if "measured" in row:
        measured = row["measured"]
        if not isinstance(measured, bool):
            errors.append(f"{prefix}.measured must be a boolean")
        elif measured:
            source = row.get("source")
            if not isinstance(source, str) or not source.strip():
                errors.append(f"{prefix}.source must be a non-empty string")
            elif source.strip().lower() == "assumption":
                errors.append(f"{prefix}.source must not be 'assumption' when measured=true")
            fetched_at = row.get("fetched_at")
            if not isinstance(fetched_at, str) or not fetched_at.strip():
                errors.append(f"{prefix}.fetched_at must be a non-empty string")
        else:
            source = row.get("source")
            if not isinstance(source, str) or not source.strip():
                errors.append(f"{prefix}.source must be a non-empty string")
            elif source.strip().lower() != "assumption":
                errors.append(f"{prefix}.source must be 'assumption' when measured=false")
            if "fetched_at" in row:
                fetched_at = row.get("fetched_at")
                if not isinstance(fetched_at, str) or not fetched_at.strip():
                    errors.append(f"{prefix}.fetched_at must be a non-empty string")
    else:
        if "source" in row:
            source = row["source"]
            if not isinstance(source, str) or not source.strip():
                errors.append(f"{prefix}.source must be a non-empty string")
            elif source.strip().lower() == "assumption":
                errors.append(f"{prefix}.source must not be 'assumption'")
        if "fetched_at" in row:
            fetched_at = row.get("fetched_at")
            if not isinstance(fetched_at, str) or not fetched_at.strip():
                errors.append(f"{prefix}.fetched_at must be a non-empty string")
    return errors


def validate_costs(path: str | Path) -> tuple[bool, list[str]]:
    """Return (is_valid, reasons) for a costs.json file."""
    source = Path(path).expanduser()
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False, [f"missing file: {source}"]
    except (OSError, json.JSONDecodeError) as exc:
        return False, [f"unreadable JSON: {type(exc).__name__}: {exc}"]
    if not isinstance(data, dict):
        return False, ["top level must be a JSON object"]

    errors: list[str] = []
    meta = data.get("_meta")
    if not isinstance(meta, dict):
        errors.append("_meta missing")
    else:
        if meta.get("measured") is not True:
            errors.append("_meta.measured must be true")
        source_name = meta.get("source")
        if not isinstance(source_name, str) or not source_name.strip():
            errors.append("_meta.source must be a non-empty string")
        elif source_name.strip().lower() == "assumption":
            errors.append("_meta.source must not be 'assumption'")
        date_value = meta.get("date")
        if not isinstance(date_value, str) or not date_value.strip():
            errors.append("_meta.date must be a non-empty string")

    defaults = data.get("defaults")
    if not isinstance(defaults, dict):
        errors.append("defaults missing")
    else:
        errors.extend(_check_fields(defaults, "defaults"))

    symbols = data.get("symbols")
    measured_expected: list[str] = []
    assumption_expected: list[str] = []
    if not isinstance(symbols, dict) or not symbols:
        errors.append("symbols must be a non-empty object")
    else:
        for symbol, row in symbols.items():
            if not isinstance(row, dict):
                errors.append(f"symbols.{symbol} must be an object")
                continue
            errors.extend(_check_fields(row, f"symbols.{symbol}"))
            errors.extend(_check_symbol_flags(symbol, row))
            if row.get("measured") is False:
                assumption_expected.append(symbol)
            else:
                measured_expected.append(symbol)
        if not measured_expected:
            errors.append("at least one symbol must be measured=true")

    coverage = meta.get("coverage") if isinstance(meta, dict) else None
    if isinstance(coverage, dict) and isinstance(symbols, dict) and symbols:
        covered = coverage.get("measured_symbols")
        if isinstance(covered, list) and sorted(map(str, covered)) != sorted(measured_expected):
            errors.append("_meta.coverage.measured_symbols does not match symbols rows")
        assumed = coverage.get("assumption_symbols")
        if isinstance(assumed, list) and sorted(map(str, assumed)) != sorted(assumption_expected):
            errors.append("_meta.coverage.assumption_symbols does not match symbols rows")

    prov = meta.get("provenance") if isinstance(meta, dict) else None
    if prov is not None:
        if not isinstance(prov, dict):
            errors.append("_meta.provenance must be an object")
        else:
            for section in PROVENANCE_SECTIONS:
                if not isinstance(prov.get(section), dict):
                    errors.append(f"_meta.provenance.{section} missing")
            prov_symbols = prov.get("symbols")
            if isinstance(prov_symbols, dict) and isinstance(symbols, dict):
                for symbol in symbols:
                    if symbol not in prov_symbols:
                        errors.append(
                            f"_meta.provenance.symbols.{symbol} missing")
                    elif not isinstance(prov_symbols.get(symbol), dict):
                        errors.append(
                            f"_meta.provenance.symbols.{symbol} must be an object")
    return not errors, errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate measured costs.json")
    parser.add_argument("path", type=Path, help="path to costs.json")
    args = parser.parse_args(argv)
    ok, errors = validate_costs(args.path)
    if ok:
        print(f"OK: {args.path} is measured and complete")
        return 0
    print(f"INVALID: {args.path}", file=sys.stderr)
    for error in errors:
        print(f"  - {error}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
