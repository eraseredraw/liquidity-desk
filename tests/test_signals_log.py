"""Журнал: петля «записал → разобрал → посчитал».

Приёмка: снимок контекста фиксируется в момент записи и потом не меняется;
срезы контекста считаются только по закрытым сделкам и при n<CONTEXT_MIN_N
помечены «не измеримо»; Wilson-граница обязательно выводится рядом; конвенция
«SL раньше TP внутри одного бара» совпадает с backtest.py. Лог — во временном
файле, сеть не трогается.
"""

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.signals_log as sl  # noqa: E402


@pytest.fixture(autouse=True)
def _log(tmp_path, monkeypatch):
    monkeypatch.setattr(sl, "LOG_FILE", tmp_path / "signals_log.json")


def TH(sym: str, tier: str = "A", event: dict | None = None,
       volume_z: float | None = None, tline: str | None = None) -> dict:
    """Минимальный тезис, который record() принимает без сети."""
    return {
        "symbols": {sym: {
            "ok": True, "symbol": sym, "tier": tier, "tier_text": "",
            "direction": {"direction": "long", "conviction": 3, "agree_tf": 3,
                          "trends": {"trend_d1": "bullish", "trend_h4": "bullish"},
                          "reasons": [], "risks": []},
            "levels": {"price": 100.0, "entry": 99.0, "sl": 98.0, "tp": 103.0,
                       "engine_signal": "buy", "rsi_h1": 55.0, "atr_h1": 0.5,
                       "volume_z_d1": volume_z, "tline_break": tline},
            "timing": {"kill_zone": True, "veto": False},
            "validation": {"holdout_ok": True},
            "event": event,
        }},
        "generated": "2026-11-24T20:00:00+00:00",
    }


# ── запись и разбор ────────────────────────────────────────────────────────

def test_record_then_grade_roundtrip():
    added, already, ids = sl.record(TH("EURUSD"))
    assert added == 1 and ids and "EURUSD" in ids[0]
    rows = sl.load()
    assert rows[0]["status"] == "open" and rows[0]["tier"] == "A"
    # повторная запись того же сигнала: дедуп по id, цена не трогается
    added2, already2, _ = sl.record(TH("EURUSD"))
    assert added2 == 0 and already2 >= 1
    assert sl.load()[0]["entry"] == 99.0


def test_context_snapshot_is_frozen_at_record_time():
    """Снимок пишется при записи: тезис с другим контекстом позже не должен
    изменить уже открытую запись — иначе сравнение исходов подгоняется."""
    sl.record(TH("XAUUSD", event={"event": {"title": "CPI", "mins_until": 120},
                                   "mult": 1.5, "mult_source": "default"}))
    # сигнал перед CPI: событийный сетап виден сразу
    r = sl.load()[0]
    assert r["ctx"]["event"] == "CPI" and r["ctx"]["event_mins"] == 120
    # тот же id, другой контекст: цена и ctx не переписываются
    sl.record(TH("XAUUSD", event=None, tline="sell"))
    r2 = [x for x in sl.load() if x["symbol"] == "XAUUSD"][0]
    assert r2["ctx"]["event"] == "CPI" and r2["ctx"]["tline_break"] is None


def test_past_event_is_snapshotted_as_negative_minutes_and_reaches_event_after():
    """Положительное event_mins = до; отрицательное = после. Ось after не должна
    быть мёртвой: expectation отдаёт past.mins_since, а журнал хранит signed mins."""
    sl.record(TH("EURUSD", event={"past": {"title": "CPI", "mins_since": 45},
                                  "mult": 1.4, "mult_source": "default"}))
    row = sl.load()[0]
    assert row["ctx"]["event"] == "CPI"
    assert row["ctx"]["event_mins"] == -45
    row.update({"status": "win", "r": 1.5})
    sl.save([row])
    ctx = sl.stats()["_context"]
    assert ctx["event_after"]["n_closed"] == 1
    assert ctx["event_after"]["winrate"] == 100.0
    assert ctx["event_before"]["n_closed"] == 0


def test_event_windows_can_be_snapshotted_simultaneously():
    sl.record(TH("EURUSD", event={
        "event": {"title": "FOMC", "mins_until": 180},
        "past": {"title": "CPI", "mins_since": 60},
    }))
    ctx = sl.load()[0]["ctx"]
    assert ctx["event_before_mins"] == 180
    assert ctx["event_after_mins"] == -60
    assert ctx["event_before_title"] == "FOMC"
    assert ctx["event_after_title"] == "CPI"


def test_calendar_unknown_is_not_mislabeled_no_event():
    sl.record(TH("EURUSD"))
    row = sl.load()[0]
    row.update({"status": "win", "r": 1.0})
    row["ctx"].update({"calendar_status": "error", "event": None})
    sl.save([row])
    ctx = sl.stats()["_context"]
    assert ctx["event_calendar_unknown"]["n_closed"] == 1
    assert ctx["no_event"]["n_closed"] == 0


def test_grade_uses_sl_first_touch_convention(monkeypatch):
    """SL и TP внутри одного бара -> loss (конвенция backtest.py:112)."""
    sl.record(TH("EURUSD"))
    rows = sl.load()
    r = rows[0]
    r["ts"] = "2026-01-02T10:00:00+00:00"
    sl.save(rows)
    import pandas as pd
    from datetime import datetime, timezone
    bar = pd.DataFrame(
        {"open": [99.5], "high": [103.5], "low": [97.5], "close": [100.0], "volume": [1]},
        index=pd.DatetimeIndex([pd.Timestamp(datetime(2026, 1, 3, tzinfo=timezone.utc))]))
    monkeypatch.setattr(sl, "_FETCH_OVERRIDE", lambda y, i, rg: bar)
    out = sl.grade()
    assert out["graded_now"] == 1
    assert sl.load()[0]["status"] == "loss"


def test_stats_buckets_by_context_and_reports_min_n():
    """Срезы считаются по закрытым сделкам; ниже CONTEXT_MIN_N — measurable=False."""
    thesis = TH("EURUSD", event={"event": {"title": "CPI", "mins_until": 90},
                                 "mult": 1.5, "mult_source": "measured"},
                volume_z=2.1, tline="buy")
    sl.record(thesis)
    rows = sl.load()
    rows[0].update({"status": "win", "r": 2.0})
    sl.save(rows)
    st = sl.stats()
    ctx = st["_context"]
    assert ctx["event_before"]["n_closed"] == 1
    assert ctx["event_after"]["n_closed"] == 0 and ctx["event_after"]["winrate"] is None
    assert ctx["tline_break"]["n_closed"] == 1
    assert ctx["volume_high"]["n_closed"] == 1
    for b in (ctx["event_before"], ctx["tline_break"]):
        assert b["measurable"] is False and b["ci_low"] is not None  # копилка, не вывод
    assert st["A"]["n_closed"] == 1 and st["A"]["winrate"] == 100.0


def test_report_text_mentions_context_only_when_present():
    assert sl.report_text() is not None
    sl.record(TH("EURUSD", tline="buy"))
    rows = sl.load()
    rows[0].update({"status": "loss", "r": -1.0})
    sl.save(rows)
    txt = sl.report_text()
    assert "КОНТЕКСТ" in txt and "пробой трендовой" in txt and "мало, копим" in txt


def _closed_rows(tier: str, wins: int, losses: int) -> list[dict]:
    rows = []
    for i in range(wins + losses):
        rows.append({"symbol": "EURUSD", "side": "long", "tier": tier,
                     "status": "win" if i < wins else "loss",
                     "ts": f"2026-01-{(i % 28) + 1:02d}T10:00:00+00:00",
                     "r": 1.0 if i < wins else -1.0, "rr": 2.0})
    return rows


def test_edge_verdict_honest_on_small_n_and_ci_overlap():
    # 10/10: Wilson-граница выше 50, но n<100 — преимущества не объявляем.
    assert "нет преимущества" in sl.edge_verdict(10, 10)
    # 100/10? корректный вызов: 100 wins на 100 закрытых — верх/низ выше 50.
    assert sl.edge_verdict(100, 100) == "измеримое преимущество"
    # 0/10: весь CI ниже 50 — честный анти-эдж.
    assert sl.edge_verdict(0, 10) == "анти-эдж"
    # 5/10: CI накрывает 50.
    assert sl.edge_verdict(5, 10).startswith("нет преимущества")


def test_stats_and_report_do_not_claim_advantage_on_small_n():
    sl.save(_closed_rows("A", 10, 0))
    st = sl.stats()
    assert st["A"]["n_closed"] == 10
    assert st["A"]["edge"] == "нет преимущества (CI накрывает 50%) · n<100 — копим"
    txt = sl.report_text()
    assert "нет преимущества" in txt
    assert "измеримое преимущество" not in txt


def test_stats_reports_real_advantage_only_at_n_100():
    sl.save(_closed_rows("A", 100, 0))
    st = sl.stats()
    assert st["A"]["edge"] == "измеримое преимущество"
    assert "измеримое преимущество" in sl.report_text()


# ── ось пирамиды ────────────────────────────────────────────────────────────

def test_pyramid_axis_records_what_geometry_allowed():
    """Геометрия TH: вход 99, стоп 98, цель 103 → R=1, цель в 4R: аддонов два.
    Число фиксируется при записи и показывает, сколько блоков ПОЗВОЛЯЛА геометрия,
    а не сколько добавил человек."""
    sl.record(TH("EURUSD"))
    assert sl.load()[0]["ctx"]["addons_allowed"] == 2


def test_classification_measures_zone_in_planned_direction_only():
    th = TH("EURUSD")["symbols"]["EURUSD"]
    th["direction"]["direction"] = "short"
    th["levels"].update({"price": 100.0, "zone_below": 100.0,
                         "zone_above": 112.0, "atr_h1": 1.0,
                         "engine_signal": "neutral"})
    c = sl.classify("EURUSD", th)
    assert c["dist_atr"] == 12.0
    assert c["tier"] == "C"
    assert "B" not in c["tier_text"]


def test_pyramid_axis_splits_closed_trades_and_keeps_unknown_out():
    """None (не посчиталось) не должно попадать ни в «разрешена», ни в «не влезает»:
    иначе неизвестное станет группой и срез начнёт врать."""
    sl.record(TH("EURUSD"))
    rows = sl.load()
    rows[0].update({"status": "win", "r": 3.0})
    rows[0]["ctx"]["addons_allowed"] = None
    rows[0]["ctx"]["volume_z_d1"] = None
    sl.save(rows)
    ctx = sl.stats()["_context"]
    assert ctx["pyramid_allowed"]["n_closed"] == 0
    assert ctx["pyramid_none"]["n_closed"] == 0
    assert ctx["pyramid_allowed"]["winrate"] is None


def test_pyramid_axis_counts_allowed_and_forbidden():
    sl.record(TH("EURUSD"))                      # аддоны возможны
    rows = sl.load()
    rows[0].update({"status": "win", "r": 3.0})
    rows[0]["ctx"]["addons_allowed"] = 2
    # вторая сделка без возможности пирамиды: строкой сразу, потому что
    # record() берёт геометрию из среза, а нам нужен лишь факт в журнале
    rows.append(dict(rows[0], id="GBPUSD-long-2026-01-02", symbol="GBPUSD",
                     status="loss", r=-1.0,
                     ctx=dict(rows[0]["ctx"], addons_allowed=0)))
    sl.save(rows)
    ctx = sl.stats()["_context"]
    assert ctx["pyramid_allowed"]["n_closed"] == 1
    assert ctx["pyramid_allowed"]["winrate"] == 100.0
    assert ctx["pyramid_none"]["n_closed"] == 1
    assert ctx["pyramid_none"]["winrate"] == 0.0
    assert "пирамида разрешена" in sl.report_text()


def test_stats_ignores_malformed_rows_and_non_finite_values(tmp_path, monkeypatch):
    monkeypatch.setattr(sl, "LOG_FILE", tmp_path / "signals_log.json")
    sl.save([
        "not-a-dict",
        {"status": "win", "tier": "A", "symbol": "EURUSD",
         "r": float("nan"), "rr": float("inf"), "ctx": None},
        {"status": "win", "tier": "A", "symbol": "EURUSD", "r": 1.5, "rr": 2.0,
         "ctx": {"tline_break": "buy", "volume_z_d1": float("nan"),
                 "addons_allowed": None}},
        {"status": "loss", "tier": "A", "r": "bad", "ctx": ["bad"]},
    ])
    st = sl.stats()
    assert st["A"]["n_closed"] == 3
    assert st["A"]["expectancy_r"] == 1.5
    assert st["A"]["rr_median"] == 2.0
    assert st["A"]["maxdd_r"] == 0.0
    assert st["_by_symbol"]["EURUSD"]["expectancy_r"] == 1.5
    assert st["_by_symbol"]["?"]["expectancy_r"] is None
    assert st["_context"]["tline_break"]["n_closed"] == 1
    assert st["_context"]["volume_high"]["n_closed"] == 0
    assert st["_context"]["pyramid_allowed"]["n_closed"] == 0
    assert st["_context"]["pyramid_none"]["n_closed"] == 0


def test_grade_marks_malformed_geometry_invalid_without_fetch(tmp_path, monkeypatch):
    monkeypatch.setattr(sl, "LOG_FILE", tmp_path / "signals_log.json")
    monkeypatch.setattr(sl, "_FETCH_OVERRIDE",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no fetch")))
    sl.save([
        {"id": "badnum", "symbol": "EURUSD", "status": "open", "side": "long",
         "entry": "x", "sl": 1, "tp": 2, "tier": "A",
         "ts": "2026-01-01T00:00:00+00:00"},
        {"id": "badside", "symbol": "EURUSD", "status": "open", "side": "none",
         "entry": 100, "sl": 99, "tp": 102, "tier": "A",
         "ts": "2026-01-01T00:00:00+00:00"},
    ])
    out = sl.grade()
    assert out["graded_now"] == 0
    assert len(out["errors"]) == 2
    assert all(r["status"] == "invalid" for r in sl.load())
