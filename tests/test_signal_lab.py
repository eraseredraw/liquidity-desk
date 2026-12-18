"""Smoke tests for the signal research bench.

Synthetic bars only: these catch import errors, crashes and obviously broken
geometry (e.g. a detector that fires on every bar). The statistical work runs
from the CLI and is documented in docs/SIGNALS.md.
"""

import math
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.research.pattern_lab as pattern_lab  # noqa: E402
import liquidity_desk.research.reversion_lab as reversion_lab  # noqa: E402
import liquidity_desk.research.reversal_lab as reversal_lab  # noqa: E402
import liquidity_desk.research.trend_lab as trend_lab  # noqa: E402
from liquidity_desk.research.flip_lock import _atr  # noqa: E402


def bars(n: int = 900, period: int = 37) -> list[dict]:
    out = []
    t = 1_767_225_600
    for i in range(n):
        px = 2000 + 60 * math.sin(i / period) + i * 0.05
        out.append({"time": t + i * 3600, "open": px,
                    "high": px + 2, "low": px - 2, "close": px + 1})
    return out


def test_rule_set_fires():
    """A smooth sine series will not trigger every rule (a 0.25 ATR buffer
    above a 48-bar high is rarely cleared), but the set must not be dead and
    every emitted signal must be well formed."""
    rows = bars()
    fired = 0
    for name, fn in reversal_lab.RULES.items():
        sigs = fn(rows)
        fired += 1 if sigs else 0
        for s in sigs:
            assert s["side"] in (1, -1), name
            assert 0 <= s["bar"] < len(rows), name
    assert fired >= len(reversal_lab.RULES) // 2


def test_payoff_is_finite():
    rows = bars()
    sigs = reversal_lab.RULES["donch24"](rows)
    r = reversal_lab.payoff(rows, sigs, "XAUUSD", tp=4, sl=1, horizon=60)
    assert r and math.isfinite(r["exp_atr"])
    assert -4.5 < r["exp_atr"] < 4.5


def test_reversion_events_and_forward():
    rows = bars()
    ev = reversion_lab.events(rows, m=12, n=1.0)
    assert ev
    res = reversion_lab.forward(rows, ev, "XAUUSD", k=12)
    assert res and all(math.isfinite(x) for x in res)


def test_pattern_detectors_do_not_fire_everywhere():
    rows = bars()
    atr = _atr(rows, 14)
    for name, fn in pattern_lab.PATTERNS.items():
        sigs = fn(rows, atr)
        assert len(sigs) < len(rows) // 5, f"{name} fires too often"
        assert all(s["side"] in (1, -1) for s in sigs)


def test_resample_aggregates_bars():
    rows = bars(200)
    h4 = trend_lab.resample(rows, 4)
    assert 45 <= len(h4) <= 55
    assert h4[0]["open"] == rows[0]["open"]
    assert max(x["high"] for x in h4) == max(x["high"] for x in rows)
