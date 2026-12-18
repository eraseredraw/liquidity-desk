"""Tests for consensus-layer removal (PLAN P2.1).

signals_cache.json / positions.json had readers but no producer, so the
consensus veto and ×1.5 risk boost were unreachable. All call sites removed
from advice.py; signals_watch.py stays as a standalone CLI.
"""

import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent.parent
sys.path.insert(0, str(HERE))

import liquidity_desk.trading.advice as advice


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setattr(advice, "_CACHE", None) if hasattr(advice, "_CACHE") else None


def test_build_advice_source_has_no_consensus_calls():
    """Source-level guard: no consensus calls survive in build_advice.
    Full build_advice needs a complete market analysis dict; its contract is
    covered by live render tests. Here we lock the removal itself."""
    src = (HERE / "liquidity_desk" / "trading" / "advice.py").read_text(encoding="utf-8")
    for dead in ("signals_consensus", "signals_load_cache", "signals_load_positions",
                 "consensus_boost", 'cons["direction"]'):
        assert dead not in src, f"dead consensus call remains: {dead}"


def test_risk_guard_signature_has_no_cons():
    import inspect
    params = inspect.signature(advice.risk_guard).parameters
    assert "cons" not in params
    assert "cfg" in params


def test_no_consensus_boost_in_config():
    cfg = advice.load_risk_guard()
    assert "consensus_boost" not in cfg


@pytest.mark.slow
def test_advice_module_does_not_import_signals_watch():
    code = (
        f"import sys; sys.path.insert(0, {str(HERE)!r}); from liquidity_desk.trading import advice; "
        "print('signals_watch' in sys.modules)"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True,
                         text=True, timeout=30, check=False).stdout.strip()
    assert out == "False"
