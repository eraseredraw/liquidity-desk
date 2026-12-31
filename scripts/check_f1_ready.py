"""F1 readiness gate: secrets, measured costs and MT5 M1 exports.

Read-only: never rewrites config or data. Every check is a pure function of
paths, so the CLI works both in the repo and in unit tests with tmp_path.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from liquidity_desk.data.import_mt5 import compute_spread_stats, parse_mt5_csv  # noqa: E402
from liquidity_desk.data.validate_costs import validate_costs  # noqa: E402

DATA_SOURCE = ROOT / "config" / "data_source.json"
COSTS = ROOT / "config" / "costs.json"
MT5_DIR = ROOT / "data" / "mt5"

MIN_SPAN_DAYS = 180
PLACEHOLDER_MARKERS = ("YOUR", "PLACEHOLDER", "CHANGE_ME", "REPLACE_ME", "EXAMPLE", "XXXXXX")


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str


def _load_json(path: Path) -> tuple[dict | None, str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, f"missing: {path}"
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"unreadable JSON: {type(exc).__name__}: {exc}"
    if not isinstance(data, dict):
        return None, "top level must be a JSON object"
    return data, ""


def _is_placeholder(value: object) -> bool:
    if not isinstance(value, str) or not value.strip():
        return True
    upper = value.strip().upper()
    return any(marker in upper for marker in PLACEHOLDER_MARKERS)


def check_data_source_exists(path: Path = DATA_SOURCE) -> Check:
    """Local secrets file must exist; it is gitignored and never committed."""
    if path.is_file():
        return Check("data_source.json exists", True, str(path))
    return Check("data_source.json exists", False, f"missing: {path}")


def check_provider_keys(path: Path = DATA_SOURCE) -> Check:
    """TwelveData key is mandatory; Finnhub may be empty but not a stub."""
    cfg, error = _load_json(path)
    if cfg is None:
        return Check("provider keys", False, error)
    if _is_placeholder(cfg.get("twelvedata_key")):
        return Check("provider keys", False, "twelvedata_key missing / empty / placeholder")
    finnhub = cfg.get("finnhub_key", "")
    if finnhub and _is_placeholder(finnhub):
        return Check("provider keys", False, "finnhub_key is a placeholder")
    return Check("provider keys", True, "TwelveData key set; Finnhub not a placeholder")


def check_costs_measured(path: Path = COSTS) -> Check:
    """_meta must mark real measured costs from a named source."""
    cfg, error = _load_json(path)
    if cfg is None:
        return Check("costs measured flag", False, error)
    meta = cfg.get("_meta")
    if not isinstance(meta, dict):
        return Check("costs measured flag", False, "_meta missing")
    if meta.get("measured") is not True:
        return Check("costs measured flag", False, "_meta.measured must be true")
    source = meta.get("source")
    if not isinstance(source, str) or not source.strip() or source.strip().lower() == "assumption":
        return Check("costs measured flag", False, "_meta.source must be real, not 'assumption'")
    return Check("costs measured flag", True, f"source={source.strip()}")


def check_costs_valid(path: Path = COSTS) -> Check:
    """Full schema gate via the F1 validator (no file writes)."""
    ok, errors = validate_costs(path)
    if ok:
        return Check("costs schema valid", True, "all fields present and numeric")
    detail = "; ".join(errors[:3])
    if len(errors) > 3:
        detail += f" (+{len(errors) - 3} more)"
    return Check("costs schema valid", False, detail)


def check_measured_env() -> Check:
    """LD_MEASURED_COSTS points to a valid measured file with provenance."""
    env_path = os.environ.get("LD_MEASURED_COSTS", "").strip()
    if not env_path:
        return Check("measured costs env", False,
                     "LD_MEASURED_COSTS not set (assumption path)")
    path = Path(env_path).expanduser()
    ok, errors = validate_costs(path)
    if not ok:
        detail = "; ".join(errors[:3])
        if len(errors) > 3:
            detail += f" (+{len(errors) - 3} more)"
        return Check("measured costs env", False, detail)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return Check("measured costs env", False, f"unreadable: {exc}")
    meta = data.get("_meta") or {}
    prov = meta.get("provenance")
    if not isinstance(prov, dict) or not isinstance(prov.get("symbols"), dict):
        return Check("measured costs env", False, "provenance envelope missing")
    return Check("measured costs env", True,
                 f"{path} source={meta.get('source')} symbols={len(data.get('symbols') or {})}")


def check_mt5_exports(directory: Path = MT5_DIR) -> Check:
    """Exports exist, parse, carry SPREAD and cover at least six months."""
    if not directory.is_dir():
        return Check("MT5 M1 exports", False, f"missing directory: {directory}")
    files = sorted(directory.glob("*.csv"))
    if not files:
        return Check("MT5 M1 exports", False, f"no *.csv in {directory}")
    problems: list[str] = []
    bars_total = 0
    spreads_total = 0
    for path in files:
        try:
            bars = parse_mt5_csv(path)
        except (OSError, ValueError, UnicodeError) as exc:
            problems.append(f"{path.name}: {type(exc).__name__}: {exc}")
            continue
        if not bars:
            problems.append(f"{path.name}: no bars")
            continue
        stats = compute_spread_stats(bars)
        if not stats["count"]:
            problems.append(f"{path.name}: no SPREAD data")
            continue
        span = (bars[-1].time - bars[0].time).days
        if span < MIN_SPAN_DAYS:
            problems.append(f"{path.name}: span {span}d < {MIN_SPAN_DAYS}d")
            continue
        bars_total += len(bars)
        spreads_total += stats["count"]
    if problems:
        detail = "; ".join(problems[:3])
        if len(problems) > 3:
            detail += f" (+{len(problems) - 3} more)"
        return Check("MT5 M1 exports", False, detail)
    detail = f"{len(files)} files, {bars_total} bars, {spreads_total} spreads, >= {MIN_SPAN_DAYS}d each"
    return Check("MT5 M1 exports", True, detail)


def run_checks(root: Path = ROOT) -> list[Check]:
    """All F1 gates in the order shown by the CLI."""
    return [
        check_data_source_exists(root / "config" / "data_source.json"),
        check_provider_keys(root / "config" / "data_source.json"),
        check_costs_measured(root / "config" / "costs.json"),
        check_costs_valid(root / "config" / "costs.json"),
        check_measured_env(),
        check_mt5_exports(root / "data" / "mt5"),
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check F1 unblock readiness (read-only)")
    parser.add_argument("--root", type=Path, default=ROOT, help="repo root (default: parent of scripts/)")
    args = parser.parse_args(argv)
    checks = run_checks(args.root)
    for check in checks:
        status = "OK  " if check.ok else "FAIL"
        print(f"{status} {check.name}: {check.detail}")
    passed = sum(check.ok for check in checks)
    print(f"\n{passed}/{len(checks)} checks OK")
    if passed != len(checks):
        print("F1 still BLOCKED — see docs/MT5_EXPORT_GUIDE.md", file=sys.stderr)
        return 1
    print("F1 READY — real keys, measured costs and M1 exports are in place")
    return 0


if __name__ == "__main__":
    sys.exit(main())
