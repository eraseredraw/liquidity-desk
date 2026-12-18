"""P2.3: event-setup tier in signals_log.

Acceptance: a tier whose WR for event setups is computed separately with
Wilson CI. The setup label (event|base) is frozen at record time and must not
be recomputed from later data.
"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.signals_log as sl


@pytest.fixture(autouse=True)
def _log(tmp_path, monkeypatch):
    monkeypatch.setattr(sl, "LOG_FILE", tmp_path / "signals_log.json")


def TH(sym, event=None):
    return {"symbols": {sym: {
        "ok": True, "symbol": sym,
        "direction": {"direction": "long", "conviction": 3, "trends": {}},
        "levels": {"price": 100.0, "entry": 99.0, "sl": 98.0, "tp": 103.0,
                   "engine_signal": "buy", "atr_h1": 0.5},
        "timing": {"kill_zone": True, "veto": False},
        "validation": {"holdout_ok": True},
        "event": event,
    }}, "generated": "2026-12-16T20:00:00+00:00"}


def test_setup_label_frozen_at_record_time():
    sl.record(TH("EURUSD", event={"event": {"title": "CPI", "mins_until": 90},
                                  "mult": 1.5, "mult_source": "measured"}))
    sl.record(TH("GBPJPY"))  # no event in window
    rows = {r["symbol"]: r for r in sl.load()}
    assert rows["EURUSD"]["setup"] == "event"
    assert rows["GBPJPY"]["setup"] == "base"
    # later thesis change must not relabel a recorded signal
    sl.record(TH("EURUSD", event=None))
    assert next(r for r in sl.load() if r["symbol"] == "EURUSD")["setup"] == "event"


def test_event_tier_wilson_and_separate_wr():
    # 3 event signals: 2 wins / 1 loss. 2 base signals: 0 wins / 2 losses.
    for i, sym in enumerate(("EURUSD", "GBPJPY", "AUDUSD")):
        sl.record(TH(sym, event={"event": {"title": "NFP", "mins_until": 60},
                                 "mult": 1.4, "mult_source": "default"}))
    sl.record(TH("USDJPY"))
    sl.record(TH("USDCHF"))
    rows = sl.load()
    for r in rows:
        is_event = r["setup"] == "event"
        win = is_event and r["symbol"] in ("EURUSD", "GBPJPY")
        r.update({"status": "win" if win else "loss", "r": 1.5 if win else -1.0})
    sl.save(rows)

    et = sl.stats()["_event_tier"]
    ev = et["event"]
    base = et["base"]
    assert ev["n_closed"] == 3 and ev["wins"] == 2
    assert ev["winrate"] == 66.7
    assert base["n_closed"] == 2 and base["wins"] == 0 and base["winrate"] == 0.0
    # Wilson CI contained by [0,100] and wide for n=3
    assert 0 < ev["ci_low"] < ev["winrate"] < ev["ci_high"] < 100
    lo, hi = sl.wilson(2, 3)
    assert (round(lo * 100, 1), round(hi * 100, 1)) == (ev["ci_low"], ev["ci_high"])


def test_event_tier_measurable_flag():
    sl.record(TH("EURUSD"))
    rows = sl.load()
    rows[0].update({"status": "win", "r": 1.0})
    sl.save(rows)
    base = sl.stats()["_event_tier"]["base"]
    assert base["measurable"] is False  # n=1 < CONTEXT_MIN_N


def test_report_text_shows_setup_block():
    sl.record(TH("EURUSD", event={"event": {"title": "CPI", "mins_until": 30},
                                  "mult": 1.5, "mult_source": "default"}))
    rows = sl.load()
    rows[0].update({"status": "win", "r": 2.0})
    sl.save(rows)
    txt = sl.report_text()
    assert "СЕТАПЫ" in txt and "событие" in txt and "база" in txt
