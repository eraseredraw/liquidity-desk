# -*- coding: utf-8 -*-
"""build_measured_costs.py — convert real broker exports into measured costs.

Input:
  * MT5 M1 CSV/TSV exports in a directory (default ``data/mt5``), one file per
    symbol, e.g. ``EURUSD_M1.csv`` (or a custom ``export_file`` in the spec);
  * broker spec JSON with per-symbol ``digits``, ``commission_pct``,
    ``swap_pct_per_day`` and ``slippage_pct`` plus source metadata.

The converter computes ``spread_pct`` from the export (p95 of per-bar
``spread_points * 10^-digits / close``), validates the export span and SPREAD
column, and writes a measured-costs file with a provenance envelope. It never
writes a measured file unless every input is valid; there is no fallback to
assumptions here. ``LD_MEASURED_COSTS`` then points to the output file.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import sys
from pathlib import Path

from liquidity_desk.data.import_mt5 import compute_spread_stats, parse_mt5_csv
from liquidity_desk.data.validate_costs import validate_costs

DEFAULT_MIN_DAYS = 180
SCHEMA_VERSION = 2
MODEL_VERSION = "costs-v2"
EXPORT_SUFFIXES = (".csv", ".tsv", ".txt")


class MeasuredCostsError(ValueError):
    """Raised when an export/spec is not valid for measured costs."""


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _finite_nonneg(value, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MeasuredCostsError(f"{label} must be a number")
    val = float(value)
    if not math.isfinite(val) or val < 0:
        raise MeasuredCostsError(f"{label} must be finite and >= 0")
    return val


def load_broker_spec(path: str | Path) -> dict:
    """Read and validate the broker spec JSON (commission/swap/slippage/digits)."""
    source = Path(path).expanduser()
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise MeasuredCostsError(f"spec file not found: {source}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise MeasuredCostsError(f"spec unreadable: {type(exc).__name__}: {exc}") from exc
    if not isinstance(data, dict):
        raise MeasuredCostsError("spec top level must be an object")
    meta = data.get("_meta")
    if not isinstance(meta, dict):
        raise MeasuredCostsError("spec _meta missing")
    src = meta.get("source")
    if not isinstance(src, str) or not src.strip() or src.strip().lower() == "assumption":
        raise MeasuredCostsError("spec _meta.source must be a real non-assumption string")
    date = meta.get("date")
    if not isinstance(date, str) or not date.strip():
        raise MeasuredCostsError("spec _meta.date is required")
    symbols = data.get("symbols")
    if not isinstance(symbols, dict) or not symbols:
        raise MeasuredCostsError("spec symbols must be a non-empty object")
    clean: dict[str, dict] = {}
    errors: list[str] = []
    for symbol, row in symbols.items():
        sym = str(symbol).strip().upper()
        if not sym or not isinstance(row, dict):
            errors.append(f"symbols.{symbol} must be an object")
            continue
        try:
            digits = row.get("digits")
            if isinstance(digits, bool) or not isinstance(digits, int) or not 0 <= digits <= 8:
                raise MeasuredCostsError("digits must be an integer 0..8")
            clean[sym] = {
                "digits": digits,
                "commission_pct": _finite_nonneg(row.get("commission_pct"), f"symbols.{sym}.commission_pct"),
                "swap_pct_per_day": _finite_nonneg(row.get("swap_pct_per_day"), f"symbols.{sym}.swap_pct_per_day"),
                "slippage_pct": _finite_nonneg(row.get("slippage_pct"), f"symbols.{sym}.slippage_pct"),
                "export_file": str(row.get("export_file") or "").strip() or None,
            }
        except MeasuredCostsError as exc:
            errors.append(f"symbols.{sym}: {exc}")
    if errors:
        raise MeasuredCostsError("; ".join(errors))
    return {
        "source": src.strip(),
        "date": date.strip(),
        "note": str(meta.get("note") or ""),
        "broker": str(meta.get("broker") or ""),
        "symbols": clean,
    }


def find_export(mt5_dir: Path, symbol: str, export_file: str | None = None) -> Path:
    """Locate the M1 export file for a symbol (exact name or case-insensitive)."""
    if export_file:
        candidate = mt5_dir / export_file
        if candidate.is_file():
            return candidate
        raise MeasuredCostsError(f"{symbol}: export_file not found: {candidate}")
    exact = mt5_dir / f"{symbol}_M1.csv"
    if exact.is_file():
        return exact
    wanted = {f"{symbol}_m1{s}" for s in EXPORT_SUFFIXES}
    matches = [p for p in sorted(mt5_dir.iterdir())
               if p.is_file() and p.name.lower() in wanted]
    if len(matches) == 1:
        return matches[0]
    raise MeasuredCostsError(
        f"{symbol}: no M1 export {symbol}_M1.csv/.tsv/.txt in {mt5_dir}")


def _p95(values: list[float]) -> float:
    ordered = sorted(values)
    idx = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return float(ordered[idx])


def build_symbol_costs(symbol: str, export_path: Path, spec_row: dict,
                       *, min_days: float = DEFAULT_MIN_DAYS) -> tuple[dict, dict]:
    """Compute measured cost fields + provenance entry for one symbol."""
    try:
        bars = parse_mt5_csv(export_path)
    except (OSError, ValueError, UnicodeError) as exc:
        raise MeasuredCostsError(f"{symbol}: export unreadable: {exc}") from exc
    if not bars:
        raise MeasuredCostsError(f"{symbol}: export has no bars")
    times = [b.time for b in bars]
    if any(times[i] >= times[i + 1] for i in range(len(times) - 1)):
        raise MeasuredCostsError(f"{symbol}: export timestamps must be strictly increasing")
    missing = sum(1 for b in bars if b.spread is None)
    if missing:
        raise MeasuredCostsError(f"{symbol}: SPREAD column missing in {missing} rows")
    span_days = (times[-1] - times[0]).total_seconds() / 86400.0
    if span_days < float(min_days):
        raise MeasuredCostsError(
            f"{symbol}: export span {span_days:.1f}d < required {min_days}d")
    point_size = 10.0 ** (-int(spec_row["digits"]))
    spread_pct_values = []
    for bar in bars:
        if bar.spread is None or bar.close <= 0:
            raise MeasuredCostsError(f"{symbol}: invalid bar for spread_pct")
        spread_pct_values.append(float(bar.spread) * point_size / float(bar.close))
    spread_pct = _p95(spread_pct_values)
    if not (spread_pct > 0):
        raise MeasuredCostsError(f"{symbol}: measured spread_pct must be > 0")
    spread_points = compute_spread_stats(bars)
    row = {
        "spread_pct": round(spread_pct, 12),
        "commission_pct": spec_row["commission_pct"],
        "swap_pct_per_day": spec_row["swap_pct_per_day"],
        "slippage_pct": spec_row["slippage_pct"],
    }
    provenance = {
        "measured_fields": ["spread_pct", "commission_pct", "swap_pct_per_day", "slippage_pct"],
        "sources": {
            "spread_pct": "mt5-m1-export",
            "commission_pct": "broker_spec",
            "swap_pct_per_day": "broker_spec",
            "slippage_pct": "broker_spec",
        },
        "spread": {
            "file": str(export_path),
            "sha256": _sha256(export_path),
            "rows": len(bars),
            "first": times[0].isoformat(),
            "last": times[-1].isoformat(),
            "span_days": round(span_days, 3),
            "digits": int(spec_row["digits"]),
            "method": "p95 nearest-rank of spread_points * 10^-digits / close",
            "spread_points": spread_points,
            "spread_pct_p95": round(spread_pct, 12),
        },
    }
    return row, provenance


def build_measured_costs(mt5_dir: str | Path, spec_path: str | Path,
                         out_path: str | Path | None = None, *,
                         min_days: float = DEFAULT_MIN_DAYS) -> dict:
    """Build a measured-costs file from broker exports; fail loudly on any issue."""
    mt5_path = Path(mt5_dir).expanduser()
    spec_file = Path(spec_path).expanduser()
    if not mt5_path.is_dir():
        raise MeasuredCostsError(f"mt5 export directory not found: {mt5_path}")
    spec = load_broker_spec(spec_file)
    symbols_out: dict[str, dict] = {}
    prov_symbols: dict[str, dict] = {}
    errors: list[str] = []
    for sym, spec_row in spec["symbols"].items():
        try:
            export = find_export(mt5_path, sym, spec_row.get("export_file"))
            row, prov = build_symbol_costs(sym, export, spec_row, min_days=min_days)
            symbols_out[sym] = row
            prov_symbols[sym] = prov
        except MeasuredCostsError as exc:
            errors.append(str(exc))
    if errors:
        raise MeasuredCostsError("; ".join(errors))
    defaults = {
        field: max(row[field] for row in symbols_out.values())
        for field in ("spread_pct", "commission_pct", "swap_pct_per_day", "slippage_pct")
    }
    generated = dt.datetime.now(dt.timezone.utc).isoformat()
    payload = {
        "_meta": {
            "source": spec["source"],
            "measured": True,
            "date": spec["date"],
            "schema_version": SCHEMA_VERSION,
            "model_version": MODEL_VERSION,
            "generated_at": generated,
            "broker": spec["broker"],
            "note": spec["note"] or "measured from broker exports (MT5 M1 + broker spec)",
            "provenance": {
                "schema_version": 1,
                "model": MODEL_VERSION,
                "spec_file": str(spec_file),
                "spec_sha256": _sha256(spec_file),
                "spread": {
                    "source": "mt5-m1-export",
                    "method": "p95 nearest-rank of spread_points * 10^-digits / close",
                },
                "commission": {"source": "broker_spec", "file": str(spec_file)},
                "swap": {"source": "broker_spec", "file": str(spec_file)},
                "slippage": {"source": "broker_spec", "file": str(spec_file)},
                "symbols": prov_symbols,
            },
        },
        "defaults": defaults,
        "symbols": symbols_out,
    }
    target = Path(out_path).expanduser() if out_path else None
    if target is not None:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        ok, check_errors = validate_costs(tmp)
        if not ok:
            tmp.unlink(missing_ok=True)
            raise MeasuredCostsError("generated file failed validation: " + "; ".join(check_errors))
        tmp.replace(target)
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build measured costs JSON from MT5 exports")
    parser.add_argument("--mt5-dir", type=Path, default=Path("data/mt5"))
    parser.add_argument("--spec", type=Path, required=True,
                        help="broker spec JSON (digits/commission/swap/slippage)")
    parser.add_argument("--out", type=Path, default=Path("data/measured_costs.json"))
    parser.add_argument("--min-days", type=float, default=DEFAULT_MIN_DAYS)
    args = parser.parse_args(argv)
    try:
        payload = build_measured_costs(args.mt5_dir, args.spec, args.out,
                                       min_days=args.min_days)
    except MeasuredCostsError as exc:
        print(f"INVALID: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({
        "out": str(args.out),
        "source": payload["_meta"]["source"],
        "measured": payload["_meta"]["measured"],
        "symbols": sorted(payload["symbols"]),
        "generated_at": payload["_meta"]["generated_at"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
