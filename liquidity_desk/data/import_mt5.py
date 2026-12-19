"""MT5 M1 CSV import helpers (F1).

MT5 exports rows as ``DATE TIME OPEN HIGH LOW CLOSE [TICKVOL] [VOL] [SPREAD]``.
The spread column is the broker spread in MT5 points; it is data, not a
trading signal. No network access and no dependency on the MetaTrader5 package.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import sys
from dataclasses import dataclass
from datetime import datetime, time as dt_time
from pathlib import Path

DATE_FORMATS = ("%Y.%m.%d", "%Y-%m-%d", "%d.%m.%Y")
TIME_FORMATS = ("%H:%M:%S", "%H:%M")
DELIMITERS = ("\t", ";", ",")


@dataclass(frozen=True)
class Bar:
    """One MT5 bar. ``spread`` is in MT5 points, None if column absent."""

    time: datetime
    open: float
    high: float
    low: float
    close: float
    tick_volume: int = 0
    volume: int = 0
    spread: float | None = None


def _parse_date(value: str) -> datetime:
    cleaned = value.strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt)
        except ValueError:
            continue
    raise ValueError(f"bad MT5 date: {value!r}")


def _parse_time(value: str) -> dt_time:
    cleaned = value.strip()
    for fmt in TIME_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).time()
        except ValueError:
            continue
    raise ValueError(f"bad MT5 time: {value!r}")


def _detect_delimiter(line: str) -> str:
    counts = {d: line.count(d) for d in DELIMITERS}
    best = max(counts, key=counts.get)
    return best if counts[best] else ","


def _is_header(row: list[str]) -> bool:
    return bool(row) and (
        row[0].strip().startswith("<")
        or row[0].strip().lower().lstrip("<").rstrip(">") == "date"
    )


def _number(value: str, line_no: int, field: str) -> float:
    text = value.strip().replace(",", ".")
    try:
        number = float(text)
    except ValueError as exc:
        raise ValueError(f"line {line_no}: bad {field}: {value!r}") from exc
    if not math.isfinite(number):
        raise ValueError(f"line {line_no}: non-finite {field}: {value!r}")
    return number


def _integer(value: str, line_no: int, field: str) -> int:
    text = value.strip()
    if not text:
        return 0
    return int(_number(text, line_no, field))


def parse_mt5_csv(path: str | Path) -> list[Bar]:
    """Parse an MT5 M1 CSV/TSV export into Bars, skipping the header row."""
    source = Path(path).expanduser()
    lines = source.read_text(encoding="utf-8-sig").splitlines()
    nonempty = [line for line in lines if line.strip()]
    if not nonempty:
        return []
    delimiter = _detect_delimiter(nonempty[0])
    reader = csv.reader(nonempty, delimiter=delimiter)
    bars: list[Bar] = []
    for line_no, row in enumerate(reader, start=1):
        if not row or not any(cell.strip() for cell in row):
            continue
        if _is_header(row):
            continue
        date_cell, time_cell = row[0], row[1]
        if " " in date_cell.strip() and ":" not in time_cell:
            date_cell, time_cell = date_cell.strip().split(None, 1)
            cells = [date_cell, time_cell, *row[1:]]
        else:
            cells = row
        if len(cells) < 6:
            raise ValueError(f"line {line_no}: expected at least 6 columns, got {len(cells)}")
        stamp = datetime.combine(_parse_date(date_cell), _parse_time(time_cell))
        open_, high, low, close = (_number(cells[i], line_no, name) for i, name in
                                   zip((2, 3, 4, 5), ("open", "high", "low", "close")))
        if min(open_, high, low, close) <= 0:
            raise ValueError(f"line {line_no}: prices must be positive")
        if high < low:
            raise ValueError(f"line {line_no}: high < low")
        tick_volume = _integer(cells[6], line_no, "tick_volume") if len(cells) > 6 else 0
        volume = _integer(cells[7], line_no, "volume") if len(cells) > 7 else 0
        spread = (_number(cells[8], line_no, "spread")
                  if len(cells) > 8 and cells[8].strip() else None)
        bars.append(Bar(stamp, open_, high, low, close, tick_volume, volume, spread))
    return bars


def compute_spread_stats(bars: list[Bar]) -> dict:
    """avg/median/p95/max of MT5-point spreads; p95 is nearest-rank."""
    spreads = sorted(bar.spread for bar in bars if bar.spread is not None)
    if not spreads:
        return {"avg": None, "median": None, "p95": None, "max": None, "count": 0}
    return {
        "avg": statistics.fmean(spreads),
        "median": statistics.median(spreads),
        "p95": spreads[math.ceil(0.95 * len(spreads)) - 1],
        "max": spreads[-1],
        "count": len(spreads),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Import MT5 M1 CSV and print spread stats")
    parser.add_argument("path", type=Path, help="MT5 CSV/TSV export")
    args = parser.parse_args(argv)
    bars = parse_mt5_csv(args.path)
    print(json.dumps({
        "bars": len(bars),
        "first": bars[0].time.isoformat() if bars else None,
        "last": bars[-1].time.isoformat() if bars else None,
        "spread": compute_spread_stats(bars),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
