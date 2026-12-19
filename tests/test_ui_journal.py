"""Server sync for the UI trade journal (P1 #8)."""

import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from liquidity_desk.core import ui_journal  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(ui_journal, "FILE", tmp_path / "ui_journal.json")


def sample_entry():
    return {
        "id": "c1", "at": "2026-12-18T10:00:00+00:00", "symbol": "EURUSD",
        "side": "long", "entry": 1.1, "stop": 1.09, "tp": 1.13, "lots": 0.1,
        "status": "closed", "exit": 1.12, "pnl": 200, "r": 2,
        "setup": "zone", "comment": "test", "forecast_id": "f1",
    }


def test_r_and_pnl_match_ui_contract():
    entry = sample_entry()
    assert ui_journal.trade_r(entry) == pytest.approx(2.0)
    assert ui_journal.trade_pnl_usd(entry) == pytest.approx(200.0)
    short = {"symbol": "EURUSD", "side": "short", "entry": 1.1, "stop": 1.11,
             "exit": 1.08, "lots": 0.2}
    assert ui_journal.trade_r(short) == pytest.approx(2.0)
    assert ui_journal.trade_pnl_usd(short) == pytest.approx(400.0)
    # Non-USD quote needs an explicit rate; never invent one.
    jpy = {"symbol": "USDJPY", "side": "short", "entry": 150, "stop": 151,
           "exit": 148, "lots": 0.01, "pnl": 12.3}
    assert ui_journal.trade_r(jpy) == pytest.approx(2.0)
    assert ui_journal.trade_pnl_usd(jpy) is None


def test_roundtrip_persists_all_fields():
    entry = sample_entry()
    saved = ui_journal.save_entries([entry])
    assert saved["updated_at"] > 0
    got = ui_journal.load_entries()
    assert len(got) == 1
    for key in ("entry", "exit", "r", "pnl", "setup", "comment", "forecast_id"):
        assert got[0][key] == entry[key]
    assert ui_journal.payload()["stats"]["closed"] == 1


def test_summary_by_symbol_and_setup():
    entries = [
        sample_entry(),
        {**sample_entry(), "id": "o1", "symbol": "XAUUSD", "setup": "engine",
         "status": "open", "exit": None, "pnl": None, "r": None},
        {**sample_entry(), "id": "c2", "symbol": "XAUUSD", "setup": "zone",
         "side": "short", "entry": 3700, "stop": 3720, "exit": 3660,
         "lots": 0.02, "pnl": 80, "r": 2},
    ]
    st = ui_journal.summarize(entries)
    assert st["n"] == 3 and st["closed"] == 2 and st["open"] == 1
    assert st["pnl"] == 280
    assert st["winrate_pct"] == 100.0
    assert st["by_symbol"]["XAUUSD"]["closed"] == 1
    assert st["by_symbol"]["XAUUSD"]["open"] == 1
    assert st["by_setup"]["zone"]["pnl"] == 280
    assert set(st["by_setup"]) == {"zone", "engine"}


def test_addons_planned_and_actual_are_separate_totals():
    entries = [
        {**sample_entry(), "id": "a1", "addons_planned": 2, "addons_actual": 1},
        {**sample_entry(), "id": "a2", "addons_planned": 0, "addons_actual": 2},
        {**sample_entry(), "id": "a3"},
    ]
    st = ui_journal.summarize(entries)
    assert st["addons_planned_total"] == 2
    assert st["addons_actual_total"] == 3
    assert ui_journal.summarize([])["addons_planned_total"] is None
    assert ui_journal.summarize([])["addons_actual_total"] is None


def test_merge_updates_by_id_and_appends_new():
    ui_journal.save_entries([sample_entry()])
    updated = {**sample_entry(), "comment": "updated"}
    added = {**sample_entry(), "id": "o2", "status": "open", "exit": None}
    ui_journal.save_entries([updated, added], mode="merge")
    got = ui_journal.load_entries()
    assert [e["id"] for e in got] == ["c1", "o2"]
    assert got[0]["comment"] == "updated"


def test_invalid_payload_rejected():
    with pytest.raises(ValueError):
        ui_journal.save_entries({"not": "a list"})
    with pytest.raises(ValueError):
        ui_journal.save_entries([1, 2])
    with pytest.raises(ValueError):
        ui_journal.save_entries([], mode="wat")


def test_api_get_put_import_roundtrip(monkeypatch):
    import liquidity_desk.webui as webui

    assert webui.ui_journal_get()["entries"] == []
    out = webui.ui_journal_put({"entries": [sample_entry()]})
    assert out["ok"] is True and len(out["entries"]) == 1
    assert out["stats"]["by_setup"]["zone"]["n"] == 1
    imported = webui.ui_journal_import({"entries": [
        {**sample_entry(), "id": "o1", "status": "open", "exit": None},
    ]})
    assert [e["id"] for e in imported["entries"]] == ["c1", "o1"]
    with pytest.raises(HTTPException) as exc:
        webui.ui_journal_put({"entries": "nope"})
    assert exc.value.status_code == 422


def test_ui_has_server_sync_and_import_i18n():
    html = (ROOT / "web" / "desk_v2.html").read_text(encoding="utf-8")
    for needle in ('"/api/ui-journal"', 'id="jImport"', "syncJournalToServer",
                   "loadJournalFromServer", "forecast_id", "setup:", "comment:"):
        assert needle in html, f"desk_v2.html без {needle}"
    i18n = (ROOT / "web" / "i18n.js").read_text(encoding="utf-8")
    for key in ('"v2.journal.import"', '"v2.journal.importBad"', '"v2.journal.setup"'):
        assert i18n.count(key) == 2, f"{key} должен быть в ru и en"
