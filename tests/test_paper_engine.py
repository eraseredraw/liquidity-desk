"""Virtual trading terminal: deterministic engine + Risk Engine authority.

Isolated state file; no broker, no AI order authority, no invented prices.
"""

import json
import time
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.trading.paper_engine as pe  # noqa: E402
import liquidity_desk.webui as webui  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "STATE", tmp_path / "paper_state.json")
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: None)


PRICES = {"GBPJPY": {"price": 206.2}, "USDJPY": {"price": 150.0},
          "EURUSD": {"price": 1.1}, "XAUUSD": {"price": 3600.0}}


def later_bar(order, seconds=1):
    opened = datetime.fromisoformat(order["opened_at"])
    return int((opened + timedelta(seconds=seconds)).timestamp())


def fresh_paper_cache():
    now = int(time.time())
    bar_time = now // 3600 * 3600 - 7200
    return {
        "symbol": "GBPJPY", "interval": "1h", "fetched_at": now,
        "provider": "yahoo", "source_symbol": "GBPJPY=X",
        "instrument_fidelity": "exact",
        "candles": [{"time": bar_time, "open": 206.2, "close": 206.2,
                     "high": 206.4, "low": 206.0}],
    }


def order_req(**kw):
    return {"symbol": "GBPJPY", "side": "buy", "entry": 206.2,
            "stop": 205.2, "tp": 208.2, "risk_pct": 0.5,
            "hypothesis": "hypothesis annotation", **kw}


def test_validate_uses_risk_engine_and_costs():
    d = pe.validate_order(pe._empty(), order_req(), PRICES)
    assert d["veto"] is False
    assert d["lots"] == pytest.approx(0.74)
    assert d["risk_pct"] == pytest.approx(0.5)
    assert d["rr"] == pytest.approx(2.0)
    assert d["guard"]["veto"] is False
    assert d["costs_measured"] is False
    assert d["cost_r"] > 0
    # Hard cap 2% from risk_guard/sizing.
    capped = pe.validate_order(pe._empty(), order_req(risk_pct=5.0), PRICES)
    assert capped["risk_pct"] <= 2.0 + 1e-9


def test_vetoes_geometry_holdout_duplicate_and_max_concurrent(monkeypatch):
    import liquidity_desk.core.trading_gates as trading_gates
    st = pe._empty()
    assert pe.validate_order(st, order_req(side="buy", stop=207.0))["veto"]
    gates = trading_gates.status()
    assert gates["XAUUSD"]["enabled"] is True
    gate_disabled = dict(gates)
    gate_disabled["XAUUSD"] = {"enabled": False, "reason": "тестовый holdout veto"}
    monkeypatch.setattr(trading_gates, "status", lambda force=False: gate_disabled)
    assert pe.validate_order(st, order_req(symbol="XAUUSD"))["veto"]
    assert "тестовый holdout veto" in pe.validate_order(st, order_req(symbol="XAUUSD"))["reason"]
    assert pe.validate_order(st, order_req(symbol="NOPE"))["veto"]
    assert pe.validate_order(st, order_req(side="hold"))["veto"]
    assert pe.validate_order(st, order_req(entry=-1))["veto"]

    first = pe.place_order(order_req(), PRICES)
    assert first["ok"] is True
    assert first["order"]["status"] == "open"
    assert first["order"]["hypothesis"] == "hypothesis annotation"
    assert first["order"]["marked_bars"] == []
    assert pe.validate_order(pe.load_state(), order_req(), PRICES)["reason"] == (
        "уже есть открытая вирт-позиция по символу")
    # Second instrument hits max_concurrent = 2 only after opening another;
    # here EURUSD is allowed by gates and should be second slot.
    second = pe.place_order(order_req(symbol="EURUSD", entry=1.1, stop=1.09,
                                      tp=1.12), PRICES)
    assert second["ok"] is True
    third = pe.validate_order(pe.load_state(), order_req(symbol="GBPUSD", entry=1.3,
                                                         stop=1.29, tp=1.32), PRICES)
    assert third["veto"] and "max_concurrent" in third["reason"]


def test_paper_validate_returns_min_lot_deposit_hint_on_veto(monkeypatch):
    monkeypatch.setattr(webui, "_paper_prices", lambda: PRICES)
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: fresh_paper_cache())
    st = pe._empty()
    acct = pe._account(st)
    acct["equity"] = 100.0
    acct["cash"] = 100.0
    pe.save_state(st)
    res = webui.paper_validate(order_req())
    assert res["veto"] is True and "минимальный лот" in res["reason"]
    hint = res["min_lot_required_deposit"]
    assert hint and hint["min_lot"] == 0.01
    assert hint["required_deposit_usd"] > 100.0
    assert hint["measured"] is False and hint["source"] == "assumption"
    ok_state = pe._empty()
    pe.save_state(ok_state)
    ok = webui.paper_validate(order_req())
    assert ok["veto"] is False and ok["min_lot_required_deposit"] is None


def test_mark_to_bars_settles_sl_tp_once_and_updates_equity():
    order = pe.place_order(order_req(), PRICES)["order"]
    start = later_bar(order)
    bars = [{"time": start, "high": 206.5, "low": 206.0},
            {"time": start + 1, "high": 206.6, "low": 205.0},  # hits stop
            {"time": start + 2, "high": 209.0, "low": 206.0}]
    res = pe.mark_to_bars({"GBPJPY": bars}, PRICES)
    assert res["touched"] == 1 and res["open"] == 0
    snap = pe.snapshot()
    closed = snap["orders"][0]
    assert closed["status"] == "closed" and closed["close_reason"] == "sl"
    assert closed["exit"] == pytest.approx(205.2)
    assert closed["gross_r"] == pytest.approx(-1.0)
    assert closed["closed_r"] < closed["gross_r"]  # costs deducted
    assert closed["costs_measured"] is False
    assert snap["realized_r"] == pytest.approx(closed["closed_r"])
    assert snap["stats"]["closed"] == 1 and snap["stats"]["winrate"] == 0.0
    # Replay of the same bars must be a no-op.
    assert pe.mark_to_bars({"GBPJPY": bars}, PRICES)["touched"] == 0
    assert pe.snapshot()["stats"]["closed"] == 1


def test_tp_hit_and_conservative_both_hit_and_manual_close():
    a = pe.place_order(order_req(), PRICES)["order"]
    b = pe.place_order(order_req(symbol="EURUSD", entry=1.1, stop=1.09,
                                 tp=1.12), PRICES)["order"]
    # Both SL and TP inside one bar: conservative stop wins.
    pe.mark_to_bars({"GBPJPY": [{"time": later_bar(b), "high": 209.0, "low": 204.0}]}, PRICES)
    assert pe.snapshot()["orders"][1]["close_reason"] == "sl"
    # TP-only bar closes on target.
    pe.mark_to_bars({"EURUSD": [{"time": later_bar(b) + 1, "high": 1.13, "low": 1.095}]}, PRICES)
    closed = next(o for o in pe.snapshot()["orders"] if o["id"] == b["id"])
    assert closed["close_reason"] == "tp" and closed["gross_r"] > 0
    assert closed["closed_r"] < closed["gross_r"]

    c = pe.place_order(order_req(), PRICES)["order"]
    assert pe.close_order(c["id"], {})["ok"] is False
    done = pe.close_order(c["id"], PRICES)
    assert done["ok"] and done["order"]["close_reason"] == "manual"
    assert pe.close_order(c["id"], PRICES)["ok"] is False


def test_mark_ignores_history_before_order_opened():
    order = pe.place_order(order_req(), PRICES)["order"]
    before = int(datetime.fromisoformat(order["opened_at"]).timestamp()) - 3600
    # A historical stop touch must not close an order opened afterwards.
    result = pe.mark_to_bars(
        {"GBPJPY": [{"time": before, "high": 207.0, "low": 204.0}]}, PRICES)
    assert result["touched"] == 0 and result["open"] == 1

    # The first later closed bar can settle it normally.
    result = pe.mark_to_bars(
        {"GBPJPY": [{"time": later_bar(order), "high": 207.0, "low": 204.0}]}, PRICES)
    assert result["touched"] == 1 and result["open"] == 0
    assert pe.snapshot()["orders"][0]["close_reason"] == "sl"


def test_settlement_cost_is_based_on_initial_risk_not_gross_pnl():
    order = pe.place_order(order_req(), PRICES)["order"]
    closed = pe.close_order(order["id"], PRICES)["order"]
    assert closed["gross_pnl_usd"] == pytest.approx(0.0)
    assert closed["cost_money"] > 0
    assert closed["pnl_usd"] == pytest.approx(-closed["cost_money"])
    assert closed["closed_r"] < 0


def test_mark_does_not_restate_equity_when_an_open_order_cannot_be_priced():
    pe.place_order(order_req(), PRICES)
    pe.place_order(order_req(symbol="EURUSD", entry=1.1, stop=1.09,
                             tp=1.12), PRICES)
    before = pe.snapshot()["equity"]

    result = pe.mark_to_bars({}, {"EURUSD": {"price": 1.12}})

    assert result["equity_updated"] is False
    assert result["equity"] == before
    assert pe.snapshot()["stats"]["open"] == 2


def test_manual_close_requires_exact_quote_conversion_for_usd_pnl():
    order = pe.place_order(order_req(), PRICES)["order"]

    result = pe.close_order(order["id"], {"GBPJPY": {"price": 207.0}})

    assert result["ok"] is False
    assert "FX-курса" in result["reason"]
    assert pe.snapshot()["stats"]["open"] == 1


def test_mark_retries_touched_bar_when_exact_quote_conversion_is_missing():
    order = pe.place_order(order_req(), PRICES)["order"]
    bar = {"time": later_bar(order), "high": 206.5, "low": 204.0}

    result = pe.mark_to_bars({"GBPJPY": [bar]}, {"GBPJPY": 206.0})

    assert result["touched"] == 0
    assert pe.snapshot()["stats"]["open"] == 1
    assert pe.snapshot()["orders"][0]["marked_bars"] == []


def test_paper_sizing_rejects_missing_conversion_instead_of_using_fallback_rates():
    import liquidity_desk.trading.alerts as alerts

    assert alerts.quote_to_usd("GBPJPY", {"GBPJPY": 206.2}) == 0.0
    assert alerts.quote_to_usd("EURJPY", {"EURJPY": 160.0}) == 0.0
    flat_prices = {key: value["price"] for key, value in PRICES.items()}
    flat_prices["EURUSD"] = 1.1
    assert alerts.quote_to_usd("GBPJPY", flat_prices) == pytest.approx(1 / 150.0)
    assert alerts.quote_to_usd("EURJPY", flat_prices) == pytest.approx(1 / 150.0)
    assert alerts.lot_for("GBPJPY", 206.2, 205.2, 100_000, 0.5,
                          {"GBPJPY": 206.2, "USDJPY": 0}) is None


def test_api_routes_and_paper_isolation(monkeypatch):
    monkeypatch.setattr(webui, "_paper_prices", lambda: PRICES)
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: fresh_paper_cache())
    empty = webui.paper_snapshot()
    assert empty["status"] == "ok" and empty["stats"]["closed"] == 0
    assert "не заявляется" in empty["note"]
    assert not pe.STATE.exists()

    with pytest.raises(HTTPException):
        webui.paper_validate("not a dict")
    valid = webui.paper_validate(order_req())
    assert valid["veto"] is False and valid["lots"] > 0
    opened = webui.paper_open(order_req())
    assert opened["ok"] is True
    assert webui.paper_snapshot()["stats"]["open"] == 1
    assert webui.paper_mark()["touched"] == 0
    closed = webui.paper_close(opened["order"]["id"])["order"]
    assert closed["status"] == "closed"
    assert webui.paper_snapshot()["stats"]["closed"] == 1
    assert pe.STATE.is_file()
    # Legacy journal files are untouched (absent in a clean CI checkout).
    legacy = ROOT / "var" / "journal.json"
    if legacy.is_file():
        assert order_req()["hypothesis"] not in legacy.read_text(encoding="utf-8")


@pytest.mark.parametrize(("changes", "reason"), [
    ({"symbol": "EURUSD"}, "не совпадает"),
    ({"instrument_fidelity": "proxy"}, "точный"),
    ({"provider": "unknown-provider"}, "провайдер"),
    ({"provider": "forged"}, "неизвестный провайдер"),
    ({"source_symbol": "GBPJPY"}, "атрибуция"),
    ({"provider": None}, "не атрибутирован провайдер"),
    ({"fetched_at": 1}, "устарел"),
    ({"candles": [{"time": int(time.time()) + 3600, "open": 1.0,
                   "high": 1.1, "low": 0.9, "close": 1.0}]}, "завершённой"),
    ({"interval": "15m"}, "интервал"),
])
def test_paper_open_fails_closed_on_untrusted_market_data(monkeypatch, changes, reason):
    cache = {**fresh_paper_cache(), **changes}
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: cache)
    result = webui.paper_open(order_req())
    assert result["ok"] is False and result["veto"] is True
    assert reason in result["reason"]
    assert pe.snapshot()["stats"]["open"] == 0


def test_paper_data_quality_accepts_recent_closed_exact_source():
    result = webui._paper_data_quality("GBPJPY", fresh_paper_cache())
    assert result["ok"] is True
    assert result["provider"] == "yahoo"
    assert result["instrument_fidelity"] == "exact"


def test_paper_data_quality_rejects_snapshot_before_bar_close():
    cache = fresh_paper_cache()
    cache["fetched_at"] = cache["candles"][-1]["time"] + 3500
    result = webui._paper_data_quality("GBPJPY", cache)
    assert result["ok"] is False
    assert "до закрытия" in result["reason"]


def test_paper_data_quality_rejects_fresh_snapshot_with_stale_bar():
    now = int(time.time())
    old_bar = now - webui.PAPER_MAX_BAR_AGE_S - 7200
    cache = fresh_paper_cache()
    cache["fetched_at"] = now
    cache["candles"] = [{"time": old_bar, "open": 206.2, "high": 206.4,
                         "low": 206.0, "close": 206.2}]

    result = webui._paper_data_quality("GBPJPY", cache, now=now)

    assert result["ok"] is False
    assert "устарела" in result["reason"]


def test_paper_mark_and_manual_close_fail_closed_when_data_is_stale(monkeypatch):
    order = pe.place_order(order_req(), PRICES)["order"]
    stale = {**fresh_paper_cache(), "fetched_at": 1}
    stale["candles"] = [{"time": later_bar(order), "open": 205.0, "close": 205.0,
                         "high": 206.0, "low": 204.0}]
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: stale)

    marked = webui.paper_mark()
    assert marked["touched"] == 0
    assert marked["data_quality"]["GBPJPY"]["ok"] is False
    assert pe.snapshot()["stats"]["open"] == 1

    closed = webui.paper_close(order["id"])
    assert closed["ok"] is False
    assert closed["data_quality"]["ok"] is False
    assert pe.snapshot()["stats"]["open"] == 1


def test_paper_mark_uses_only_completed_bar_when_cache_has_live_bar(monkeypatch):
    order = pe.place_order(order_req(), PRICES)["order"]
    now = time.time()
    live_bar = int(now // 3600 * 3600)
    complete = live_bar - 3600
    state = pe.load_state()
    state["orders"][0]["opened_at"] = datetime.fromtimestamp(
        complete - 3600, tz=timezone.utc).isoformat()
    pe.save_state(state)
    cache = fresh_paper_cache()
    cache["fetched_at"] = now
    cache["candles"] = [
        {"time": complete, "open": 206.2, "high": 206.5,
         "low": 205.5, "close": 206.0},
        {"time": live_bar, "open": 206.2, "high": 206.5,
         "low": 204.0, "close": 205.0},
    ]
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: cache)

    marked = webui.paper_mark()
    assert marked["touched"] == 0
    assert pe.snapshot()["orders"][0]["status"] == "open"


def test_paper_prices_uses_completed_close_not_live_bar(monkeypatch):
    now = time.time()
    live_bar = int(now // 3600 * 3600)
    completed = live_bar - 3600
    cache = fresh_paper_cache()
    cache["fetched_at"] = now
    # Contiguous history: completed close (206.2) + the live (non-final) bar
    # with a different close (207.5). Quality must use the completed close.
    cache["candles"] = [
        {"time": completed, "open": 206.0, "high": 206.5,
         "low": 205.8, "close": 206.2},
        {"time": live_bar, "open": 207.0, "high": 208.0,
         "low": 206.0, "close": 207.5},
    ]
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: cache)

    prices = webui._paper_prices()
    assert prices["GBPJPY"]["price"] == 206.2
    assert prices["GBPJPY"]["bar_time"] == completed


def test_paper_prices_falls_back_for_conversion_when_quality_rejects(monkeypatch):
    now = time.time()
    completed = int(now // 3600 * 3600) - 3600
    cache = fresh_paper_cache()
    cache.update({
        "symbol": "USDJPY", "source_symbol": "USDJPY=X",
        "instrument_fidelity": "proxy", "fetched_at": now,
        "candles": [
            {"time": completed - 3600, "open": 162.0, "high": 162.2,
             "low": 161.8, "close": 162.1},
            {"time": completed, "open": 162.1, "high": 162.5,
             "low": 162.0, "close": 162.4},
        ],
    })
    monkeypatch.setattr(webui, "_candles_peek",
                        lambda sym, *a, **kw: cache if sym == "USDJPY" else None)

    assert webui._paper_data_quality("USDJPY", cache)["ok"] is False
    prices = webui._paper_prices()
    assert prices["USDJPY"]["price"] == 162.4
    assert prices["USDJPY"]["bar_time"] == completed
    assert prices["USDJPY"]["quality_fallback"]
    assert "GBPJPY" not in prices


def test_paper_page_and_nav_wiring():
    html = (ROOT / "web" / "paper.html").read_text(encoding="utf-8")
    for asset in ("/tokens.css", "/components.css", "/i18n.js", "/mode.js", "/shell.js", "/strip.js"):
        assert asset in html
    assert "data-ld-strip" in html
    assert "min_lot_required_deposit" in html
    assert "нужен депозит" in html
    assert ":root" not in html
    assert webui.paper_page().status_code == 200
    shell = (ROOT / "web" / "shell.js").read_text(encoding="utf-8")
    i18n = (ROOT / "web" / "i18n.js").read_text(encoding="utf-8")
    assert '"/paper": "shell.page.paper"' in shell
    assert '"shell.nav.paper"' in shell
    assert i18n.count('"shell.nav.paper"') == 2
    assert i18n.count('"shell.page.paper"') == 2


# ── swap accrual over the actual holding period (days=0 fix) ─────────────────

def _settle_direct(days_offset):
    result = pe.place_order(order_req(), PRICES)
    assert result["ok"] is True
    state = pe.load_state()
    acct = pe._account(state, "single_entry")
    order = acct["orders"][0]
    opened = datetime.fromisoformat(order["opened_at"]).timestamp()
    return pe._settle(state, acct, order, 208.2, "tp", PRICES,
                      exit_epoch=opened + days_offset * 86400)


def test_settle_charges_swap_for_multi_day_position():
    import liquidity_desk.core.costs as costs
    settled = _settle_direct(3)
    expected = costs.net_r(2.0, "GBPJPY", 206.2, 205.2, days=3)
    assert settled["holding_days"] == pytest.approx(3.0)
    assert settled["swap_pct"] == pytest.approx(3 * 0.00002, abs=1e-9)
    assert settled["closed_r"] == pytest.approx(expected["net_r"], abs=1e-3)


def test_settle_same_day_charges_no_swap():
    import liquidity_desk.core.costs as costs
    settled = _settle_direct(0)
    expected = costs.net_r(2.0, "GBPJPY", 206.2, 205.2, days=0)
    assert settled["holding_days"] == 0.0
    assert settled["swap_pct"] == pytest.approx(0.0, abs=1e-12)
    assert settled["closed_r"] == pytest.approx(expected["net_r"], abs=1e-3)


def test_settle_before_entry_epoch_is_clamped_to_zero():
    settled = _settle_direct(-5)
    assert settled["holding_days"] == 0.0


def test_time_exit_closes_intraday_order_after_max_hold_bars():
    req = order_req(strategy="intraday", risk_pct=0.25, max_hold_bars=2,
                    signal={"bar_time": int(time.time()) - 900})
    res = pe.place_order(req, PRICES, account="intraday")
    assert res["ok"] is True
    order = res["order"]
    cutoff = int(datetime.fromisoformat(order["opened_at"]).timestamp())
    signal_t = cutoff - 900
    state = pe.load_state()
    acct = pe._account(state, "intraday")
    acct["orders"][0]["max_hold_from"] = signal_t
    acct["orders"][0]["signal"]["bar_time"] = signal_t
    pe.save_state(state)
    base = {"open": 206.2, "high": 206.5, "low": 206.0}
    bar_entry = {**base, "time": cutoff, "close": 206.4}
    bar_next = {**base, "time": cutoff + 900, "close": 207.0}
    first = pe.mark_to_bars(
        {"GBPJPY": [bar_entry]}, PRICES, account="all",
        account_candles={"intraday": {"GBPJPY": [bar_entry]}},
        account_timeframes={"intraday": "15m"})
    assert first["accounts"]["intraday"]["touched"] == 0
    assert pe.snapshot("intraday")["stats"]["open"] == 1
    second = pe.mark_to_bars(
        {"GBPJPY": [bar_entry, bar_next]}, PRICES, account="all",
        account_candles={"intraday": {"GBPJPY": [bar_entry, bar_next]}},
        account_timeframes={"intraday": "15m"})
    assert second["accounts"]["intraday"]["touched"] == 1
    snap = pe.snapshot("intraday")
    closed = snap["orders"][0]
    assert closed["status"] == "closed" and closed["close_reason"] == "time"
    assert closed["exit"] == pytest.approx(207.0)
    assert closed["closed_r"] > 0


def test_time_exit_is_disabled_when_candle_timeframe_does_not_match():
    req = order_req(strategy="intraday", risk_pct=0.25, max_hold_bars=2,
                    signal={"bar_time": int(time.time()) - 900})
    order = pe.place_order(req, PRICES, account="intraday")["order"]
    cutoff = int(datetime.fromisoformat(order["opened_at"]).timestamp())
    signal_t = cutoff - 900
    state = pe.load_state()
    acct = pe._account(state, "intraday")
    acct["orders"][0]["max_hold_from"] = signal_t
    acct["orders"][0]["signal"]["bar_time"] = signal_t
    pe.save_state(state)
    bars = [{"time": cutoff + i * 3600, "open": 206.2, "high": 206.5,
             "low": 206.0, "close": 206.4} for i in range(3)]
    res = pe.mark_to_bars(
        {"GBPJPY": bars}, PRICES, account="all",
        account_candles={"intraday": {"GBPJPY": bars}},
        account_timeframes={"intraday": "1h"})
    assert res["accounts"]["intraday"]["touched"] == 0
    assert pe.snapshot("intraday")["stats"]["open"] == 1


def test_d1_time_exit_uses_daily_bars_and_20_day_default():
    req = order_req(strategy="d1_breakout", risk_pct=0.5,
                    signal={"bar_time": int(time.time()) - 86400})
    order = pe.place_order(req, PRICES, account="d1_breakout")["order"]
    cutoff = int(datetime.fromisoformat(order["opened_at"]).timestamp())
    signal_t = cutoff - 86400
    state = pe.load_state()
    acct = pe._account(state, "d1_breakout")
    acct["orders"][0]["max_hold_from"] = signal_t
    acct["orders"][0]["signal"]["bar_time"] = signal_t
    pe.save_state(state)
    bars = [{"time": signal_t + 86400 * i, "open": 206.2, "high": 206.5,
             "low": 206.0, "close": 206.4} for i in range(1, 21)]
    res = pe.mark_to_bars(
        {"GBPJPY": bars}, PRICES, account="all",
        account_candles={"d1_breakout": {"GBPJPY": bars}},
        account_timeframes={"d1_breakout": "1d"})
    assert res["accounts"]["d1_breakout"]["touched"] == 1
    closed = pe.snapshot("d1_breakout")["orders"][0]
    assert closed["status"] == "closed" and closed["close_reason"] == "time"
    assert closed["exit"] == pytest.approx(206.4)
