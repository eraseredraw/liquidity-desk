"""Economic calendar: empty-success is known empty; errors/stale fail closed."""

import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.data.thesis as thesis  # noqa: E402


SYMBOLS = ["EURUSD", "BTCUSD"]
CURRENCIES = {"EURUSD": ["EUR", "USD"]}


def test_empty_success_is_not_a_veto():
    veto, uncovered = thesis._calendar_guards(
        SYMBOLS, CURRENCIES, {"status": "ok", "stale": False, "events": []},
        lambda _symbol: (_ for _ in ()).throw(AssertionError("must not fetch veto")),
    )
    assert veto["EURUSD"] == {"veto": False, "reason": None}
    assert veto["BTCUSD"]["veto"] is True
    assert "unknown" in veto["BTCUSD"]["reason"]
    assert uncovered == ["BTCUSD"]


def test_calendar_error_blocks_covered_symbols():
    veto, _ = thesis._calendar_guards(
        ["EURUSD"], CURRENCIES, {"status": "error", "stale": False, "events": []},
        lambda _symbol: {"veto": False},
    )
    assert veto["EURUSD"] == {"veto": True, "reason": "calendar unavailable"}


def test_stale_calendar_blocks_covered_symbols():
    veto, _ = thesis._calendar_guards(
        ["EURUSD"], CURRENCIES, {"status": "ok", "stale": True, "events": []},
        lambda _symbol: {"veto": False},
    )
    assert veto["EURUSD"] == {"veto": True, "reason": "calendar stale"}


def test_fresh_calendar_delegates_veto_check():
    veto, _ = thesis._calendar_guards(
        ["EURUSD"], CURRENCIES,
        {"status": "ok", "stale": False, "events": [{"title": "CPI"}]},
        lambda symbol: {"veto": True, "reason": symbol + " CPI"},
    )
    assert veto["EURUSD"] == {"veto": True, "reason": "EURUSD CPI"}
