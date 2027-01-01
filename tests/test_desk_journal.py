"""desk journal: append-only, idempotency, status transitions, immutability."""
from __future__ import annotations

from liquidity_desk.desk import journal
from liquidity_desk.desk.models import normalize_signal


def _sig(**over):
    base = normalize_signal({
        "id": "sig_a", "symbol": "BTCUSD", "direction": "long", "tf": "15m",
        "rule_id": "orb_m15", "setup_name": "ORB M15",
        "known_at_utc": "2027-01-01T00:15:05Z",
        "created_at_utc": "2027-01-01T00:15:02Z",
        "window_bars": 32, "status": "triggered",
        "entry": {"price": 100.0, "zone": None},
        "invalidation": {"price": 90.0, "reason": "stop"},
        "targets": [{"price": 120.0, "label": "TP1", "r": 2.0}],
        "rr": 2.0,
        "rationale": {"facts": [], "mechanism": "m", "rule_summary": "r",
                      "invalidation_text": "i"},
        "source": "live",
    })
    base.update(over)
    return base


def test_record_creates_and_is_idempotent(tmp_path):
    path = tmp_path / "desk_predictions.jsonl"
    sig = _sig()
    first = journal.record_signal(sig, path=path)
    assert first["created"] is True
    second = journal.record_signal(sig, path=path)
    assert second["created"] is False and second["updated"] is False
    assert journal.count_lines(path) == 1
    loaded = journal.load_signals(path)
    assert len(loaded) == 1
    assert loaded[0]["id"] == "sig_a"
    assert loaded[0]["status"] == "triggered"


def test_transition_appends_and_preserves_immutables(tmp_path):
    path = tmp_path / "desk_predictions.jsonl"
    journal.record_signal(_sig(), path=path)
    outcome = {"exit_price": 120.0, "exit_at_utc": "2027-01-01T01:00:00Z",
               "r": 1.9, "mfe_r": 2.1, "mae_r": -0.2, "bars_to_target": 4,
               "reason": "tp", "gross_r": 2.0, "cost_r": 0.1,
               "costs_measured": False, "costs_source": "assumption"}
    res = journal.append_transition("sig_a", "closed_tp", outcome, path=path)
    assert res is not None and res["status"] == "closed_tp"
    assert journal.count_lines(path) == 2
    loaded = journal.get_signal("sig_a", path=path)
    assert loaded["status"] == "closed_tp"
    assert loaded["outcome"]["r"] == 1.9
    # immutable fields from the first record survive
    assert loaded["created_at_utc"] == "2027-01-01T00:15:02Z"
    assert loaded["entry"]["price"] == 100.0


def test_closed_record_outcome_is_immutable(tmp_path):
    path = tmp_path / "desk_predictions.jsonl"
    journal.record_signal(_sig(), path=path)
    journal.append_transition("sig_a", "closed_sl",
                              {"r": -1.0, "reason": "sl"}, path=path)
    lines_before = journal.count_lines(path)
    res = journal.append_transition("sig_a", "closed_tp",
                                    {"r": 2.0, "reason": "tp"}, path=path)
    assert res["status"] == "closed_sl"
    assert journal.count_lines(path) == lines_before
    again = journal.record_signal(_sig(status="active", outcome=None), path=path)
    assert again["updated"] is False
    assert journal.get_signal("sig_a", path=path)["status"] == "closed_sl"


def test_unknown_transition_returns_none(tmp_path):
    path = tmp_path / "desk_predictions.jsonl"
    assert journal.append_transition("missing", "closed_tp", {}, path=path) is None


def test_load_signals_newest_first_and_ignores_corrupt_lines(tmp_path):
    path = tmp_path / "desk_predictions.jsonl"
    journal.record_signal(_sig(id="sig_old", known_at_utc="2027-01-01T00:00:00Z"), path=path)
    journal.record_signal(_sig(id="sig_new", known_at_utc="2027-01-02T00:00:00Z"), path=path)
    with path.open("a", encoding="utf-8") as fh:
        fh.write("{broken json\n")
    loaded = journal.load_signals(path)
    assert [s["id"] for s in loaded] == ["sig_new", "sig_old"]
