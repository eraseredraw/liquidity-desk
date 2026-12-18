"""Детерминированные тесты распознавания фигур по закрытым барам."""

import math
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

import liquidity_desk.research.patterns as patterns


def frame(values):
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    rows = []
    for i, (o, h, l, c) in enumerate(values):
        rows.append((start + timedelta(hours=i), {"open": o, "high": h, "low": l, "close": c}))
    df = pd.DataFrame([r[1] for r in rows], index=[r[0] for r in rows])
    return df


def flat(n=25, price=100.0):
    return [(price, price + 0.2, price - 0.2, price) for _ in range(n)]


def bull_flag():
    vals = [(100 + i * 1.0, 101 + i * 1.0, 100 + i * 1.0, 100.5 + i * 1.0) for i in range(12)]
    base = 112.0
    for i in range(10):
        c = base - i * 0.15
        vals.append((c, c + 0.35, c - 0.35, c))
    return frame(flat(18) + vals)


def bear_flag():
    vals = [(112 - i * 1.0, 113 - i * 1.0, 112 - i * 1.0, 111.5 - i * 1.0) for i in range(12)]
    base = 100.0
    for i in range(10):
        c = base + i * 0.15
        vals.append((c, c + 0.35, c - 0.35, c))
    return frame(flat(18) + vals)


def triangle(kind="symmetric"):
    vals = flat(20, 100.0)
    for i in range(24):
        hi = 110 - (0.12 if kind in ("symmetric", "descending") else 0) * i
        lo = 90 + (0.12 if kind in ("symmetric", "ascending") else 0) * i
        zig = 0.25 * (-1 if i % 2 else 1)
        c = (hi + lo) / 2
        vals.append((c, hi + zig, lo + zig, c))
    return frame(vals)


def head_shoulders(inverse=False):
    vals = flat(20, 100.0)
    # Explicit pivots: shoulders ~99/101, head 94, neckline 103, then breakout.
    seq = [100.5, 101, 99, 100.5, 103.5, 97, 95, 94, 96, 103, 99, 101, 103, 104, 104.5]
    for p in seq:
        price = p if inverse else 200 - p
        vals.append((price, price + 0.2, price - 0.2, price))
    return frame(vals + flat(8, 100.0))


def assert_shape(p, name, direction):
    assert p["name"] == name
    assert p["direction"] in ("long", "short")
    if direction:
        assert p["direction"] == direction
    assert p["basis"].startswith("pattern.")
    assert 0 <= p["confidence"] <= 1
    assert p["time_end"] and p["time_start"]
    assert set(p) == {"name", "variant", "direction", "time_start", "time_end",
                      "breakout_level", "invalidation_level", "confidence", "basis", "note"}


@pytest.mark.parametrize("builder,name,variant,direction", [
    (bull_flag, "flag", "bull", "long"),
    (bear_flag, "flag", "bear", "short"),
    (lambda: triangle("symmetric"), "triangle", "symmetric", None),
    (lambda: triangle("ascending"), "triangle", "ascending", "long"),
    (lambda: triangle("descending"), "triangle", "descending", "short"),
    (head_shoulders, "head_and_shoulders", "regular", "short"),
    (lambda: head_shoulders(True), "head_and_shoulders", "inverse", "long"),
])
def test_patterns_detected(builder, name, variant, direction):
    found = patterns.detect_patterns(builder())
    match = next((p for p in found if p["name"] == name and p["variant"] == variant), None)
    assert match is not None, (name, variant, found)
    assert_shape(match, name, direction)


def test_pattern_levels_quote_real_bar_prices():
    bars = bull_flag()
    found = patterns.detect_patterns(bars)
    assert found
    actual = {round(float(v), 8) for row in bars.itertuples() for v in (row.high, row.low, row.close, row.open)}
    for level in patterns.pattern_candidate_levels(bars):
        assert round(level["level"], 8) in actual
        assert level["basis"].startswith("pattern.")
        assert level["direction"] in ("long", "short")
        assert math.isfinite(level["level"])


def test_no_lookahead_older_pattern_is_identical():
    bars = bull_flag()
    full = patterns.detect_patterns(bars)
    shorter = patterns.detect_patterns(bars.iloc[:-1])
    assert full and shorter
    common = {}
    for p in full:
        common[p["time_end"]] = p
    for p in shorter:
        if p["time_end"] in common:
            assert p == common[p["time_end"]]


def test_short_empty_and_broken_frames():
    assert patterns.detect_patterns(None) == []
    assert patterns.detect_patterns(pd.DataFrame()) == []
    assert patterns.detect_patterns(frame(flat(5))) == []
    assert patterns.detect_patterns(frame(flat(30)).rename(columns={"close": "last"})) == []
