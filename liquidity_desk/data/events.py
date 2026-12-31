"""Шаг 3 ROADMAP раздела 1: событие → точка.

«Будет CPI в 15:30» — это новость, а не ожидание. Модуль превращает событие
в число: во сколько раз расширяется дневной диапазон в день high-impact
события относительно базлайна ATR(d1), измеренное по собственным свечам, а не
взятое из статьи. Источник событий — только текущая неделя (faireconomy),
поэтому история накапливается: каждый суточный прогон дописывает прошедшие
события в event_history.json. Пока измерений меньше MIN_MEASURED, ожидание
идёт на дефолтном множителе с явной пометкой "default" — допущение не
выдаётся за измеренное.

Холдаут обязателен по приёмке ROADMAP: событийный фильтр — первое условие
отбора, добавленное поверх 972 комбинаций грида, то есть ещё один слой
multiple-comparisons. Поэтому скобка покрытия HOLDOUT_BRACKET фиксируется до
взгляда на данные, а покрытие считается по последним HOLDOUT_FRAC измерений
хронологически; при малой выборке результат честно None, а не выдумка.
"""

import json
import math
import os
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parents[2]
HISTORY_FILE = HERE / "var" / "event_history.json"
SCHEMA = 1  # смена структуры: файлы без v игнорируются, накопление с нуля

MEASURE_TTL = 86400          # измерения не чаще раза в сутки: d1 живёт день
BASELINE_BARS = 14           # базлайн — медиана TR 14 баров ДО дня события
MIN_MEASURED = 3             # ниже — default-множитель с пометкой
DEFAULT_MULT = 1.5           # допущение до накопления истории, не вывод
HOLDOUT_FRAC = 0.3           # последние 30% измерений — холдаут
HOLDOUT_BRACKET = (0.5, 2.0)  # скобка вокруг медианы трейна, зафиксирована до данных


def _load_history() -> dict:
    try:
        data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        return {}  # мусор или прежняя схема: начинаем накопление заново
    return data


def _save_history(h: dict) -> None:
    # best-effort: ошибка записи (диск, гонка процессов) не имеет права ронять
    # тезис — измерения потеряются, следующий прогон накопит заново
    try:
        tmp = HISTORY_FILE.with_suffix(f".tmp-{os.getpid()}-{time.time_ns()}")
        tmp.write_text(json.dumps(h, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, HISTORY_FILE)
    except OSError:
        pass


def _finite_num(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)))


def _event_dt(ev: dict):
    """ISO-дата события -> aware datetime UTC, иначе None."""
    if not isinstance(ev, dict):
        return None
    s = str(ev.get("date", "") or "")
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc)


def _relevant(symbol: str, ev: dict) -> bool:
    """Страна события совпадает с валютой инструмента — тот же правило, что и
    в check_news_veto; у инструмента вне SYMBOL_CURRENCIES (BTCUSD) fallback
    USD, как и в вето."""
    if not isinstance(ev, dict):
        return False
    import liquidity_desk.data.econ_calendar as ec
    currencies = ec.SYMBOL_CURRENCIES.get(symbol, ["USD"])
    country = str(ev.get("country", "")).upper()
    return any(ec.RELEVANT_COUNTRIES.get(c, "") == country or c in country
               for c in currencies)


def _day_tr(d1):
    """True Range дневных баров: max(H−L, |H−prevC|, |L−prevC|)."""
    import pandas as pd
    pc = d1["close"].shift(1)
    return pd.concat([d1["high"] - d1["low"],
                      (d1["high"] - pc).abs(),
                      (d1["low"] - pc).abs()], axis=1).max(axis=1)


def measure_expansion(symbol: str, events: list, d1) -> list:
    """Расширение дневного диапазона в день события против базлайна
    ATR(d1) из предыдущих BASELINE_BARS баров.

    Только прошедшие события и только дни, где бар реально есть: уик-энд без
    бара — событие пропускается, а не угадывается нулём. -> записи
    {symbol, title, country, date, mult}."""
    if d1 is None or len(d1) <= BASELINE_BARS + 1:
        return []
    tr = _day_tr(d1)
    by_day = {}
    for i, ts in enumerate(d1.index):
        d = ts.date()
        if d not in by_day:
            by_day[d] = i
    now = datetime.now(timezone.utc)
    out = []
    for ev in events or []:
        if not _relevant(symbol, ev):
            continue
        edt = _event_dt(ev)
        if edt is None or edt > now:
            continue
        i = by_day.get(edt.date())
        if i is None or i < BASELINE_BARS:
            continue  # бара нет (уик-энд) или не хватает истории до базлайна
        base = float(tr.iloc[i - BASELINE_BARS:i].median())
        event_tr = float(tr.iloc[i])
        if not (math.isfinite(base) and base > 0
                and math.isfinite(event_tr) and event_tr >= 0):
            continue  # нулевой/битый базлайн или TR бара — не делим и не выдумываем
        out.append({
            "symbol": symbol,
            "title": str(ev.get("title", "")),
            "country": str(ev.get("country", "")).upper(),
            "date": edt.date().isoformat(),
            "mult": round(event_tr / base, 3),
        })
    return out


def update_history(events: list = None, fetcher=None, now: float = None) -> dict:
    """Накопить событийные измерения по всем инструментам.

    Сеть — не чаще MEASURE_TTL: d1 обновляется раз в сутки, и каждый прогон
    тезиса не обязан дёргать Yahoo шесть раз зря. Полный провал фетча не
    ставит last_run: следующий прогон повторит попытку через час, а не сутки.
    """
    now = now if now is not None else time.time()
    h = _load_history()
    last = h.get("last_run", 0)
    if now - last < MEASURE_TTL:
        return {"ran": False, "reason": "throttled", "age_h": round((now - last) / 3600, 1)}

    if events is None:
        try:
            import liquidity_desk.data.econ_calendar as ec
            events = ec.fetch_calendar()
        except Exception:
            events = []

    if fetcher is None:
        from liquidity_desk.trading.strategy import fetch_candles_yahoo as fetcher
    import liquidity_desk.trading.strategy as strategy

    added, ok_any = 0, False
    records = h.get("records")
    if not isinstance(records, list):
        records = []
        h["records"] = records
    seen = {(r.get("symbol"), r.get("date"), r.get("title"))
            for r in records if isinstance(r, dict)}
    symbols = h.get("symbols")
    if not isinstance(symbols, dict):
        symbols = {}
        h["symbols"] = symbols
    for symbol, ticker in strategy.YAHOO_SYMBOLS.items():
        try:
            d1 = fetcher(ticker, "1d", "2y")
        except Exception:
            continue  # инструмент без свечей сегодня: накопится с другим прогоном
        ok_any = True
        recs = measure_expansion(symbol, events, d1)
        new = [r for r in recs if (r["symbol"], r["date"], r["title"]) not in seen]
        records.extend(new)
        seen.update((r["symbol"], r["date"], r["title"]) for r in new)
        added += len(new)
        if len(d1) >= BASELINE_BARS:
            tr = _day_tr(d1)
            atr_d1 = float(tr.iloc[-BASELINE_BARS:].median())
            close = float(d1["close"].iloc[-1])
            if math.isfinite(atr_d1) and math.isfinite(close):
                symbols[symbol] = {
                    "atr_d1": round(atr_d1, 6),
                    "close": round(close, 6),
                    "measured_at": now,
                }

    h["schema"] = SCHEMA
    # полный провал сети: разрешаем повтор через час вместо суточного простоя
    h["last_run"] = now if ok_any else now - (MEASURE_TTL - 3600)
    _save_history(h)
    return {"ran": True, "added": added, "records": len(records)}


def expansion_holdout(symbol: str) -> dict:
    """Попадание измеренного расширения в скобку, зафиксированную ДО данных.

    Трейн — первые 70% хронологии, холдаут — последние 30%. Покрытие — доля
    холдаут-измерений внутри [0.5, 2.0]×медиана трейна. n<4: измерение
    невозможно, и это сообщается как None, а не как удачная цифра."""
    raw = _load_history().get("records")
    if not isinstance(raw, list):
        raw = []
    recs = sorted([r for r in raw
                   if isinstance(r, dict) and r.get("symbol") == symbol
                   and _finite_num(r.get("mult"))],
                  key=lambda r: str(r.get("date", "")))
    n = len(recs)
    if n < 4:
        return {"n": n, "coverage": None,
                "note": f"выборка n={n} < 4: холдаут не измерим, вывод по нему не строится"}
    k = n - max(1, int(n * HOLDOUT_FRAC))
    train, hold = recs[:k], recs[k:]
    med = statistics.median(float(r["mult"]) for r in train)
    lo, hi = HOLDOUT_BRACKET[0] * med, HOLDOUT_BRACKET[1] * med
    hits = sum(1 for r in hold if lo <= float(r["mult"]) <= hi)
    return {"n": n, "n_train": len(train), "n_holdout": len(hold),
            "train_median": round(med, 2),
            "bracket": [round(lo, 3), round(hi, 3)],
            "coverage": round(hits / len(hold), 2)}


def expectation(symbol: str, events: list, now: datetime = None) -> dict:
    """Ожидание по ближайшему событию инструмента — чистое вычисление по файлу
    истории и уже полученному календарю, сети здесь нет.

    {"status": ok|no_upcoming|no_measure, "mult", "mult_source": measured|default,
     "n_measured", "event": {title, country, date, mins_until},
     "expected_range": в цене, "expected_pct": %, "holdout": {...}}"""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    h = _load_history()
    raw = h.get("records")
    if not isinstance(raw, list):
        raw = []
    recs = [r for r in raw
            if isinstance(r, dict) and r.get("symbol") == symbol
            and _finite_num(r.get("mult"))]

    up = past = None
    for ev in events or []:
        if not _relevant(symbol, ev):
            continue
        edt = _event_dt(ev)
        if edt is None:
            continue
        if edt > now:
            if up is None or edt < up[0]:
                up = (edt, ev)
        elif past is None or edt > past[0]:
            past = (edt, ev)  # ближайшее ПРОШЕДШЕЕ: фаза «после цифры»

    measured = len(recs)
    mult_source = "measured" if measured >= MIN_MEASURED else "default"
    mult = (statistics.median(float(r["mult"]) for r in recs)
            if mult_source == "measured" else DEFAULT_MULT)
    symbols = h.get("symbols")
    if not isinstance(symbols, dict):
        symbols = {}
    base = symbols.get(symbol)
    if not isinstance(base, dict):
        base = {}
    atr, close = base.get("atr_d1"), base.get("close")
    atr = float(atr) if _finite_num(atr) and float(atr) > 0 else None
    close = float(close) if _finite_num(close) and float(close) > 0 else None

    out = {
        "status": "ok" if (up and atr) else ("no_measure" if up else "no_upcoming"),
        "mult": round(mult, 2), "mult_source": mult_source,
        "n_measured": measured,
        "measured_at": base.get("measured_at"),
        "holdout": expansion_holdout(symbol),
    }
    if up:
        edt, ev = up
        out["event"] = {"title": str(ev.get("title", "")),
                        "country": str(ev.get("country", "")).upper(),
                        "date": edt.isoformat(),
                        "mins_until": int((edt - now).total_seconds() / 60)}
        if atr:
            out["expected_range"] = round(mult * atr, 6)
            if close:
                out["expected_pct"] = round(mult * atr / close * 100, 2)
    # прошедшее событие отдаётся независимо от статуса: «цифра вышла час назад»
    # — факт, который меняет план сильнее, чем ожидание; status отвечает только
    # за предстоящее, за прошедший размах отвечает mins_since + тот же ожидаемый
    if past:
        edt, ev = past
        out["past"] = {"title": str(ev.get("title", "")),
                       "country": str(ev.get("country", "")).upper(),
                       "date": edt.isoformat(),
                       "mins_since": int((now - edt).total_seconds() / 60)}
    return out
