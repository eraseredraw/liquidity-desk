# -*- coding: utf-8 -*-
"""bar_archive.py — append-only local archive of closed 5m/15m/1h/1d bars.

Yahoo limits M15 history to ~60 days, so the validated M15 ORB model is
re-checked on a short window. This module keeps a growing local archive in
``var/history/{SYMBOL}_{timeframe}.json`` (runtime, gitignored): every loop
pass merges freshly fetched closed bars by timestamp, deduplicates and sorts
them. No synthetic bars, no network here — it only stores rows already
fetched by the scanners (or present in local caches).

CLI:
  python -m liquidity_desk.data.bar_archive --from-cache   # backfill from caches
  python -m liquidity_desk.data.bar_archive --status       # show archive summary
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE_DIR = ROOT / "var" / "history"
TIMEFRAMES = ("5m", "15m", "1h", "1d")
INTERVAL_SECONDS = {"5m": 300, "15m": 900, "1h": 3600, "1d": 86400}


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _clean(rows) -> list[dict]:
    out = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        try:
            t = int(row["time"])
            o, h, l, c = (float(row["open"]), float(row["high"]),
                          float(row["low"]), float(row["close"]))
        except (KeyError, TypeError, ValueError):
            continue
        if t <= 0 or not all(math.isfinite(v) and v > 0 for v in (o, h, l, c)):
            continue
        if h < l or h < max(o, c) or l > min(o, c):
            continue
        row_out = {"time": t, "open": o, "high": h, "low": l, "close": c}
        vol = row.get("volume")
        if vol is not None:
            try:
                vol = float(vol)
            except (TypeError, ValueError):
                vol = None
            if vol is not None and math.isfinite(vol) and vol >= 0:
                row_out["volume"] = vol
        out.append(row_out)
    return out


def archive_path(symbol: str, timeframe: str, *, root: Path | str | None = None) -> Path:
    base = Path(root) if root is not None else ARCHIVE_DIR
    sym = str(symbol or "").strip().upper()
    tf = str(timeframe or "").strip().lower()
    if not sym or not sym.replace("_", "").isalnum():
        raise ValueError("bad symbol")
    if tf not in TIMEFRAMES:
        raise ValueError("timeframe must be one of 5m/15m/1h/1d")
    return base / f"{sym}_{tf}.json"


def load_archive(symbol: str, timeframe: str, *, root: Path | str | None = None) -> dict:
    path = archive_path(symbol, timeframe, root=root)
    if not path.is_file():
        return {"symbol": symbol.upper(), "timeframe": timeframe.lower(), "rows": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"symbol": symbol.upper(), "timeframe": timeframe.lower(), "rows": []}
    if not isinstance(data, dict):
        return {"symbol": symbol.upper(), "timeframe": timeframe.lower(), "rows": []}
    data["rows"] = _clean(data.get("rows"))
    return data


def archive_rows(symbol: str, timeframe: str, rows, *, root: Path | str | None = None,
                 source: str = "cache") -> dict:
    """Merge incoming bars into the archive; idempotent by timestamp."""
    sym, tf = symbol.upper(), timeframe.lower()
    path = archive_path(sym, tf, root=root)
    data = load_archive(sym, tf, root=root)
    existing = {int(r["time"]): r for r in data.get("rows") or []}
    before = len(existing)
    for row in _clean(rows):
        existing[int(row["time"])] = row
    merged = [existing[t] for t in sorted(existing)]
    if not merged:
        return {"symbol": sym, "timeframe": tf, "added": 0, "total": 0,
                "path": str(path), "first": None, "last": None}
    payload = {
        "symbol": sym, "timeframe": tf,
        "updated_at": _iso_now(), "source": source,
        "rows": merged,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    return {
        "symbol": sym, "timeframe": tf,
        "added": len(merged) - before, "total": len(merged),
        "first": merged[0]["time"], "last": merged[-1]["time"],
        "path": str(path),
    }


def _cache_rows(path: Path, key: str) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    return _clean(data.get(key) or [])


def _cache_rows_final(path: Path, key: str, timeframe: str) -> list[dict]:
    """Cache rows that were already closed when the snapshot was fetched.

    A cached payload can contain the still-forming last bar; only rows whose
    bar end (time + interval) is <= fetched_at are admitted. Snapshots without
    fetched_at are rejected (fail closed) rather than guessing finality.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    try:
        fetched_at = float(data["fetched_at"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return []
    if not math.isfinite(fetched_at) or fetched_at <= 0:
        return []
    step = INTERVAL_SECONDS[timeframe]
    return [r for r in _clean(data.get(key) or [])
            if r["time"] + step <= fetched_at]


def archive_from_caches(*, root: Path | str | None = None,
                        cache_dir: Path | str | None = None) -> dict:
    """Backfill from existing local caches (candles 15m/1h, f9 5m, lock H1)."""
    base = Path(root) if root is not None else ROOT
    caches = Path(cache_dir) if cache_dir is not None else base / "var" / "cache"
    results = []
    for path in sorted((caches / "candles").glob("*_15m_60d.json")):
        sym = path.name[: -len("_15m_60d.json")]
        results.append(archive_rows(sym, "15m", _cache_rows_final(path, "candles", "15m"),
                                    root=root, source="cache:15m_60d"))
    for path in sorted((caches / "candles").glob("*_1h_*.json")):
        sym = path.name.split("_1h_")[0]
        results.append(archive_rows(sym, "1h", _cache_rows_final(path, "candles", "1h"),
                                    root=root, source="cache:1h"))
    for path in sorted((caches / "lock").glob("*_1h_2y.json")):
        sym = path.name[: -len("_1h_2y.json")]
        results.append(archive_rows(sym, "1h", _cache_rows(path, "rows"),
                                    root=root, source="cache:lock_h1_2y"))
    for path in sorted((caches / "f9").glob("*_5m_1mo.json")):
        sym = path.name[: -len("_5m_1mo.json")]
        rows = _cache_rows(path, "candles") or _cache_rows(path, "rows")
        results.append(archive_rows(sym, "5m", rows, root=root, source="cache:f9_5m_1mo"))
    return {"generated": _iso_now(), "files": results,
            "total_rows": sum(r["total"] for r in results),
            "added_rows": sum(r["added"] for r in results)}


def status(*, root: Path | str | None = None) -> dict:
    base = Path(root) if root is not None else ARCHIVE_DIR
    out = []
    for path in sorted(base.glob("*.json")) if base.is_dir() else []:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            rows = data.get("rows") or []
            out.append({
                "file": path.name, "symbol": data.get("symbol"),
                "timeframe": data.get("timeframe"), "rows": len(rows),
                "first": rows[0]["time"] if rows else None,
                "last": rows[-1]["time"] if rows else None,
                "updated_at": data.get("updated_at"),
            })
        except (OSError, ValueError):
            continue
    return {"generated": _iso_now(), "dir": str(base), "archives": out}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Local closed-bar archive")
    parser.add_argument("--from-cache", action="store_true",
                        help="merge existing local caches into var/history")
    parser.add_argument("--status", action="store_true",
                        help="print archive summary")
    args = parser.parse_args(argv)
    if args.from_cache:
        print(json.dumps(archive_from_caches(), ensure_ascii=False, indent=1))
    if args.status or not args.from_cache:
        print(json.dumps(status(), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
