# -*- coding: utf-8 -*-
"""Forward paper scoreboard: closed virtual trades decide model continuation."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.paper_scoreboard as sb  # noqa: E402
import liquidity_desk.trading.paper_engine as pe  # noqa: E402


def _state(tmp_path, orders_by_account: dict) -> Path:
    accounts = {}
    for name in pe.ACCOUNTS:
        if name == pe.DEFAULT_ACCOUNT:
            continue
        accounts[name] = {"orders": orders_by_account.get(name, []),
                          "signals": [], "events": []}
    state = {"version": pe.STATE_VERSION, "accounts": accounts,
             "orders": orders_by_account.get(pe.DEFAULT_ACCOUNT, []),
             "signals": [], "events": []}
    path = tmp_path / "paper_state.json"
    path.write_text(json.dumps(state), encoding="utf-8")
    return path


def _closed(n: int, closed_r: float) -> list[dict]:
    return [{"id": f"o{i}", "symbol": "EURUSD", "status": "closed",
             "closed_r": closed_r, "costs_measured": False} for i in range(n)]


def test_collecting_before_min_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "STATE", _state(tmp_path, {
        "d1_breakout": _closed(19, -0.5)}))
    card = sb.account_scorecard("d1_breakout")
    assert card["status"] == "collecting"
    assert card["allowed"] is True
    assert card["closed"] == 19
    assert card["remaining_to_verdict"] == 1
    assert sb.model_allowed("d1_breakout")[0] is True


def test_demoted_after_20_negative_closed(tmp_path, monkeypatch):
    orders = _closed(20, -0.25) + [
        {"id": "open1", "symbol": "EURUSD", "status": "open"},
        {"id": "pend1", "symbol": "XAUUSD", "status": "pending"},
    ]
    monkeypatch.setattr(pe, "STATE", _state(tmp_path, {"d1_breakout": orders}))
    card = sb.account_scorecard("d1_breakout")
    assert card["status"] == "demoted"
    assert card["allowed"] is False
    assert card["closed"] == 20 and card["open"] == 1 and card["pending"] == 1
    assert card["avg_closed_r"] == -0.25
    assert card["profit_factor"] == 0.0
    assert card["remaining_to_verdict"] == 0
    assert sb.model_allowed("d1_breakout")[0] is False


def test_active_after_20_positive_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "STATE", _state(tmp_path, {
        "intraday": _closed(20, 0.3)}))
    card = sb.account_scorecard("intraday")
    assert card["status"] == "active"
    assert card["allowed"] is True
    assert card["avg_closed_r"] == 0.3
    assert card["profit_factor"] == 99.0


def test_scoreboard_lists_all_accounts_without_mutating_state(tmp_path, monkeypatch):
    path = _state(tmp_path, {"d1_breakout": _closed(20, -0.1),
                             "intraday": _closed(5, 0.2)})
    monkeypatch.setattr(pe, "STATE", path)
    before = path.read_text(encoding="utf-8")
    board = sb.scoreboard()
    assert board["status"] == "ok"
    assert set(board["accounts"]) == set(pe.ACCOUNTS)
    assert board["accounts"]["d1_breakout"]["status"] == "demoted"
    assert board["accounts"]["intraday"]["status"] == "collecting"
    assert board["min_closed"] == 20
    assert "20" in board["rule"]
    assert path.read_text(encoding="utf-8") == before


def test_scoreboard_ignores_closed_without_numeric_r(tmp_path, monkeypatch):
    orders = [{"id": "bad", "status": "closed", "closed_r": None}]
    monkeypatch.setattr(pe, "STATE", _state(tmp_path, {"d1_breakout": orders}))
    card = sb.account_scorecard("d1_breakout")
    assert card["closed"] == 0 and card["status"] == "collecting"


def test_d1_run_once_blocks_signals_when_model_demoted(tmp_path, monkeypatch):
    from liquidity_desk.trading import d1_breakout

    monkeypatch.setattr(pe, "STATE", _state(tmp_path, {
        "d1_breakout": _closed(20, -0.2)}))
    sig = {"symbol": "EURUSD", "dir": "buy", "entry": 1.1, "sl": 1.09,
           "tp": 1.14, "rr": 4.0, "bar_date": "2026-12-30"}
    monkeypatch.setattr(d1_breakout, "scan",
                        lambda *a, **k: (([sig], {"EURUSD": 1.1})
                                         if k.get("return_prices") else [sig]))
    monkeypatch.setattr(d1_breakout, "place_paper_orders",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no order")))
    monkeypatch.setattr(d1_breakout, "notify", lambda *a, **k: [])
    result = d1_breakout.run_once(notify_tg=True, record=True, agents=False)
    assert result["signals"] == []
    assert result["markers"] == []
    assert result["demoted"]["status"] == "demoted"


def test_mtf_run_once_blocks_signals_when_model_demoted(tmp_path, monkeypatch):
    from liquidity_desk.trading import mtf_signals

    monkeypatch.setattr(pe, "STATE", _state(tmp_path, {
        "intraday": _closed(20, -0.2)}))
    sig = {"symbol": "EURUSD", "timeframe": "15m", "model": "orb_m15",
           "dir": "buy", "entry": 1.1, "sl": 1.09, "tp": 1.14, "rr": 2.0}
    monkeypatch.setattr(mtf_signals, "scan",
                        lambda *a, **k: (([sig], {"EURUSD": 1.1})
                                         if k.get("return_prices") else [sig]))
    monkeypatch.setattr(mtf_signals, "place_paper_orders",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no order")))
    monkeypatch.setattr(mtf_signals, "notify", lambda *a, **k: [])
    result = mtf_signals.run_once(notify_tg=True, record=True, agents=False)
    assert result["signals"] == []
    assert result["markers"] == []
    assert result["demoted"]["status"] == "demoted"


def test_scoreboard_api_route(monkeypatch, tmp_path):
    import liquidity_desk.webui as webui

    monkeypatch.setattr(pe, "STATE", _state(tmp_path, {
        "d1_breakout": _closed(20, -0.2)}))
    body = webui.paper_scoreboard_route()
    assert body["status"] == "ok"
    assert body["accounts"]["d1_breakout"]["allowed"] is False
