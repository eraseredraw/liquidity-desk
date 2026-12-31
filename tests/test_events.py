"""Шаг 3 ROADMAP раздела 1: событие → точка.

Приёмка: расширение измеряется по собственным свечам, а не берётся из статьи;
будущие события и дни без бара не производят измерений; холдаут фиксирует
скобку ДО данных и при малой выборке честно сообщает None; ожидание на
default-множителе помечает допущение, а не выдаёт его за мерку. Сеть — только
через подменённый fetcher, живых запросов здесь нет.

Все даты строятся от TODAY (полночь UTC), а не от «сейчас»: тест не должен
зависеть от времени суток, в которое его запустили.
"""

import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

HERE = Path(__file__).parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.data.events as events  # noqa: E402
import liquidity_desk.trading.strategy as strategy  # noqa: E402

TODAY = datetime.now(timezone.utc).date()
NOW = datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def _hist(tmp_path, monkeypatch):
    monkeypatch.setattr(events, "HISTORY_FILE", tmp_path / "event_history.json")


def at(d: date, hh: int = 15, mm: int = 30) -> datetime:
    return datetime.combine(d, time(hh, mm), tzinfo=timezone.utc)


def ev(title: str, country: str, when: datetime) -> dict:
    return {"title": title, "country": country, "impact": "high",
            "date": when.isoformat()}


def bars(days: int, tr: float = 100.0, end: date = TODAY) -> pd.DataFrame:
    """Дневные бары с известным True Range, последний бар — дня `end`."""
    idx, rows = [], []
    for i in range(days):
        d = end - timedelta(days=days - 1 - i)
        c = 25000.0 + i * 10
        idx.append(pd.Timestamp(datetime.combine(d, time(0), tzinfo=timezone.utc)))
        rows.append({"open": c - tr / 2, "high": c + tr / 2,
                     "low": c - tr / 2, "close": c, "volume": 1})
    return pd.DataFrame(rows, index=pd.DatetimeIndex(idx))


def blow_up(df: pd.DataFrame, d: date, half: float) -> pd.DataFrame:
    """Раздуть High/Low бара даты d: TR становится 2*half."""
    i = df.index.tolist()
    pos = [k for k, ts in enumerate(i) if ts.date() == d]
    assert pos, f"бара даты {d} нет в ряду"
    j = pos[0]
    c = float(df["close"].iloc[j])
    out = df.copy()
    out.iloc[j, out.columns.get_loc("high")] = c + half
    out.iloc[j, out.columns.get_loc("low")] = c - half
    return out


# ── измерение расширения ───────────────────────────────────────────────────

def test_expansion_is_measured_not_assumed():
    """Бар события с TR вшестеро больше базлайна -> mult ≈ 6, а не дефолт."""
    d = TODAY - timedelta(days=1)
    df = blow_up(bars(30), d, 300.0)
    out = events.measure_expansion("EURUSD", [ev("US CPI", "US", at(d))], df)
    assert len(out) == 1
    assert out[0]["mult"] == pytest.approx(6.0, abs=0.05)  # TR 600 / базлайн 100


def test_future_event_produces_no_measurement():
    df = bars(30)
    assert events.measure_expansion("EURUSD", [ev("US CPI", "US", at(TODAY + timedelta(days=2)))], df) == []


def test_event_without_bar_is_skipped_not_zeroed():
    """Событие в день, которого нет в свечах (уик-энд): пропуск, а не ноль —
    ноль в истории потом съест медиану и соврёт про ожидание."""
    df = bars(30)
    assert events.measure_expansion("EURUSD", [ev("US NFP", "US", at(TODAY - timedelta(days=40)))], df) == []


def test_only_relevant_country_counts():
    d = TODAY - timedelta(days=1)
    df = bars(30)
    out = events.measure_expansion("EURUSD", [ev("DE Ifo", "DE", at(d)),
                                              ev("US CPI", "US", at(d))], df)
    assert len(out) == 1 and out[0]["title"] == "US CPI"


def test_short_history_yields_nothing():
    df = bars(5)
    assert events.measure_expansion("EURUSD", [ev("US CPI", "US", at(TODAY - timedelta(days=1)))], df) == []


# ── накопление истории ─────────────────────────────────────────────────────

def test_update_history_is_throttled_by_ttl():
    calls = []

    def fake_fetch(ticker, interval, rng):
        calls.append(ticker)
        return bars(30)

    events.update_history([ev("US CPI", "US", at(TODAY - timedelta(days=1)))],
                          fetcher=fake_fetch)
    assert len(calls) == len(strategy.YAHOO_SYMBOLS)
    r2 = events.update_history([], fetcher=fake_fetch)
    assert r2["ran"] is False and r2["reason"] == "throttled"
    assert len(calls) == len(strategy.YAHOO_SYMBOLS)  # сеть не тронута повторно


def test_records_accumulate_once_per_event():
    e = [ev("US CPI", "US", at(TODAY - timedelta(days=1)))]
    r1 = events.update_history(e, fetcher=lambda t, i, rg: bars(30))
    assert r1["ran"] and r1["added"] > 0
    n = r1["records"]
    # форсим TTL: то же событие не должно удвоиться при следующем прогоне
    events.update_history.__defaults__  # noqa: B018 — читаем, что TTL берётся из модуля
    import time as _t
    h = events._load_history()
    h["last_run"] = _t.time() - events.MEASURE_TTL - 1
    events._save_history(h)
    r2 = events.update_history(e, fetcher=lambda t, i, rg: bars(30))
    assert r2["added"] == 0 and r2["records"] == n


def test_total_network_failure_allows_retry_sooner():
    """Все фетчи упали: last_run не обязан занимать сутки, следующий прогон
    попробует через час, а не через 24 часа."""
    def boom(t, i, rg):
        raise RuntimeError("net down")

    before = events.time.time()
    r = events.update_history([ev("US CPI", "US", at(TODAY))], fetcher=boom)
    assert r["ran"] is True and r["added"] == 0
    h = events._load_history()
    # last_run намеренно сдвинут назад: TTL-час остаётся, сутки — нет
    wait = events.MEASURE_TTL - (events.time.time() - h["last_run"])
    assert 3590 <= wait <= 3601, f"повтор разрешён через {wait:.0f} с, ожидался час"
    assert h["last_run"] < before + 2  # не будущее


def test_one_dead_symbol_does_not_stop_the_others():
    """Инструмент без свечей (падение фетча) не отменяет накопление остальных."""
    def half(ticker, interval, rng):
        if ticker == strategy.YAHOO_SYMBOLS["DAX"]:
            raise RuntimeError("no candles")
        return bars(30)

    r = events.update_history([ev("US CPI", "US", at(TODAY - timedelta(days=1)))],
                              fetcher=half)
    assert r["ran"] and r["added"] > 0
    syms = {rec["symbol"] for rec in events._load_history()["records"]}
    assert "DAX" not in syms and "EURUSD" in syms


# ── холдаут: скобка зафиксирована до данных ────────────────────────────────

def test_holdout_is_none_below_four_measurements():
    events._save_history({"schema": events.SCHEMA, "records": [
        {"symbol": "EURUSD", "date": "2026-01-01", "title": "a", "mult": 1.2},
        {"symbol": "EURUSD", "date": "2026-01-02", "title": "b", "mult": 1.3},
        {"symbol": "EURUSD", "date": "2026-01-03", "title": "c", "mult": 0.9},
    ]})
    ho = events.expansion_holdout("EURUSD")
    assert ho["coverage"] is None and ho["n"] == 3
    assert "не измерим" in ho["note"]


def test_holdout_bracket_is_absolute_and_chronological():
    """Медиана трейна 1.0 -> скобка [0.5, 2.0], зафиксированная до взгляда на
    данные. Холдаут — последние 30% хронологии: выброс в конце пойман,
    тот же выброс в прошлом — нет."""
    # n=5: трейн 4 (медиана 1.0), холдаут 1 — выброс 9.0 → покрытие 0
    recs = [{"symbol": "EURUSD", "date": f"2026-01-0{i}", "title": f"t{i}",
             "mult": 1.0} for i in range(1, 5)]
    recs.append({"symbol": "EURUSD", "date": "2026-02-01", "title": "out", "mult": 9.0})
    events._save_history({"schema": events.SCHEMA, "records": recs})
    ho = events.expansion_holdout("EURUSD")
    assert ho["bracket"] == [0.5, 2.0]
    assert ho["n_train"] == 4 and ho["n_holdout"] == 1
    assert ho["coverage"] == 0.0

    # тот же выброс в прошлом: трейн его видит, холдаут — нет → покрытие 1
    recs2 = [{"symbol": "EURUSD", "date": "2026-01-01", "title": "old", "mult": 9.0}] + \
            [{"symbol": "EURUSD", "date": f"2026-01-0{i}", "title": f"t{i}",
              "mult": 1.0} for i in range(2, 6)]
    events._save_history({"schema": events.SCHEMA, "records": recs2})
    assert events.expansion_holdout("EURUSD")["coverage"] == 1.0


# ── ожидание ───────────────────────────────────────────────────────────────

def test_no_upcoming_event_is_said_plainly():
    d = events.expectation("EURUSD", [ev("US CPI", "US", at(TODAY - timedelta(days=1)))])
    assert d["status"] == "no_upcoming" and "event" not in d


def test_default_multiplier_is_marked_as_assumption():
    events._save_history({"schema": events.SCHEMA, "records": [],
                          "symbols": {"EURUSD": {"atr_d1": 150.0, "close": 25000.0}}})
    d = events.expectation("EURUSD", [ev("US CPI", "US", NOW + timedelta(hours=2))])
    assert d["status"] == "ok"
    assert d["mult_source"] == "default" and d["mult"] == events.DEFAULT_MULT
    assert d["expected_range"] == pytest.approx(events.DEFAULT_MULT * 150.0)
    assert d["expected_pct"] == pytest.approx(events.DEFAULT_MULT * 150.0 / 25000.0 * 100, rel=1e-3)
    assert d["event"]["mins_until"] == pytest.approx(120, abs=2)


def test_measured_multiplier_when_history_enough():
    recs = [{"symbol": "EURUSD", "date": f"2026-01-0{i}", "title": f"t{i}", "mult": m}
            for i, m in enumerate([1.2, 1.4, 2.0], start=1)]
    events._save_history({"schema": events.SCHEMA, "records": recs,
                          "symbols": {"EURUSD": {"atr_d1": 100.0, "close": 1000.0}}})
    d = events.expectation("EURUSD", [ev("US CPI", "US", NOW + timedelta(hours=2))])
    assert d["mult_source"] == "measured" and d["mult"] == 1.4
    assert d["expected_range"] == pytest.approx(140.0)


def test_uncovered_symbol_falls_back_to_usd_like_veto():
    """BTCUSD не имеет записи в SYMBOL_CURRENCIES — тот же fallback USD, что и
    в check_news_veto: US-событие релевантно и ему."""
    d = events.expectation("BTCUSD", [ev("US CPI", "US", NOW + timedelta(hours=1))])
    assert d["status"] != "no_upcoming"

def test_expectation_survives_missing_baseline():
    """Событие есть, базлайна нет (инструмент ещё не измерялся): статус
    no_measure, а не падение на арифметике с None."""
    d = events.expectation("EURUSD", [ev("US CPI", "US", NOW + timedelta(hours=1))])
    assert d["status"] == "no_measure"
    assert "expected_range" not in d


def test_broken_history_file_is_ignored_not_fatal():
    events.HISTORY_FILE.write_text("{битый json", encoding="utf-8")
    d = events.expectation("EURUSD", [ev("US CPI", "US", NOW + timedelta(hours=1))])
    assert d["n_measured"] == 0 and d["mult_source"] == "default"


def test_malformed_history_records_and_baseline_are_ignored():
    events._save_history({
        "schema": events.SCHEMA,
        "records": [
            "not-a-dict",
            {"symbol": "EURUSD", "date": "2026-01-01", "mult": float("nan")},
            {"symbol": "EURUSD", "date": "2026-01-02", "mult": float("inf")},
            {"symbol": "EURUSD", "date": "2026-01-03", "mult": 1.5},
            {"symbol": "EURUSD", "date": "2026-01-04", "mult": "bad"},
        ],
        "symbols": {"EURUSD": {"atr_d1": float("nan"), "close": 1000.0}},
    })
    ho = events.expansion_holdout("EURUSD")
    assert ho["n"] == 1 and ho["coverage"] is None
    d = events.expectation("EURUSD", [ev("US CPI", "US", NOW + timedelta(hours=2))])
    assert d["status"] == "no_measure"
    assert d["n_measured"] == 1 and d["mult_source"] == "default"
    assert "expected_range" not in d


def test_update_history_recovers_from_malformed_existing_archive():
    events._save_history({"schema": events.SCHEMA, "records": "broken",
                          "symbols": ["bad"]})
    r = events.update_history(
        [{"bad": True}, ev("US CPI", "US", at(TODAY - timedelta(days=1)))],
        fetcher=lambda t, i, rg: bars(30))
    assert r["ran"] and r["added"] > 0
    h = events._load_history()
    assert isinstance(h["records"], list) and isinstance(h["symbols"], dict)


def test_measure_expansion_skips_non_finite_bar_and_bad_event():
    d = TODAY - timedelta(days=1)
    df = bars(30)
    row = [k for k, ts in enumerate(df.index) if ts.date() == d][0]
    df.iloc[row, df.columns.get_loc("high")] = float("nan")
    df.iloc[row, df.columns.get_loc("low")] = float("nan")
    out = events.measure_expansion("EURUSD", ["bad-event", ev("US CPI", "US", at(d))], df)
    assert out == []
