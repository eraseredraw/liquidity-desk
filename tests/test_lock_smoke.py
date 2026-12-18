"""Smoke tests for the lock simulators.

The mechanics are exercised by the CLI experiments in docs/LOCK.md; these
tests catch import/runtime regressions on synthetic bars, so CI does not
depend on the network or on cached Yahoo data.
"""

import math
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.research.flip_lock as flip_lock  # noqa: E402
import liquidity_desk.research.lock_grid as lock_grid  # noqa: E402


def bars(n: int = 400) -> list[dict]:
    out = []
    t = 1_767_225_600
    for i in range(n):
        px = 2000 + 50 * math.sin(i / 20) + i * 0.1
        out.append({"time": t + i * 3600, "open": px, "high": px + 3,
                    "low": px - 3, "close": px + 1})
    return out


def test_lock_grid_smoke():
    cfg = lock_grid.Config(balance=10_000, max_loss=100)
    out = lock_grid.LockSim("XAUUSD", bars(), cfg).run()
    assert out["cycles"] >= 1
    assert math.isfinite(out["total_pnl"])
    assert 0 <= out["max_dd_pct"] <= 1000


def test_flip_lock_smoke():
    cfg = flip_lock.FlipConfig(balance=10_000, max_loss=100, signal="ema")
    out = flip_lock.FlipSim("XAUUSD", bars(), cfg).run()
    assert out["cycles"] >= 1
    assert math.isfinite(out["total_pnl"])
    assert out["be_exits"] >= 0
