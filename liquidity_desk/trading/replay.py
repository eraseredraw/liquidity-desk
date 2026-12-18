# -*- coding: utf-8 -*-
"""replay.py — walk-forward реплей движка на исторических барах.

Зачем: живая петля обратной связи даёт ~10 символов × 36 ч на прогноз,
выборка для статистики растёт неделями. Реплей прогоняет ТЕ ЖЕ формулы,
пороги и валидатор на исторических барах, обрезанных по момент снимка,
и накапливает сотни исходов за минуты.

Изоляция: прогнозы пишутся в ОТДЕЛЬНЫЙ журнал (env LD_VERDICT_LOG,
по умолчанию replay_journal.json), чтобы живая статистика ассистента
не смешивалась с механическим прогоном. Оценка исходов — тот же
grade_assistant() по закрытым H1-барам.

Протокол честности (зафиксирован до прогона, менять задним числом нельзя):
- Точка времени T: движку доступны только бары, ЗАКРЫВШИЕСЯ <= T.
  H1: начало бара + 1 ч <= T. D1: только полные дни (< T.date()).
  Незакрытый бар в снимок не попадает — вживую движок видит формирующийся
  бар, реплей сознательно строже: лучше недосмотреть, чем подсмотреть.
- Календарь, новости и FXSSI в реплее отключены: точных исторических
  значений этих слоёв у нас нет. Слой отсутствует, а не подделан —
  это видно в report ("layers_absent").
- Прогноз механический: правило зафиксировано константами ниже ДО прогона.
  Поле model честно помечает отсутствие LLM — это измерение движка,
  а не мнения модели.
- Оценка — grade_assistant() без изменений: те же пороги ZONE_POST_TOUCH_BARS,
  SETTLE_GRACE_HOURS, полоса сценария ATR·√N/2·0.5.

Использование:
  LD_PATTERNS=0 python replay.py --days 24 --step 6          # прогон
  LD_PATTERNS=0 python replay.py --grade                     # оценка исходов
  LD_PATTERNS=0 python replay.py --report replay_report.json # сводка
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

if not os.environ.get("LD_PATTERNS"):
    os.environ["LD_PATTERNS"] = "0"  # слои паттернов тянут сеть — в реплее выключены

HERE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(HERE))

if not os.environ.get("LD_VERDICT_LOG"):
    os.environ["LD_VERDICT_LOG"] = str(HERE / "var" / "replay_journal.json")

# ── зафиксированное механическое правило прогноза ───────────────────────────
PROB = {  # (up, down, sideways) — целые, сумма 100
    "buy": (45, 20, 35),
    "sell": (20, 45, 35),
    "neutral": (30, 30, 40),
}
ZONE_REACTION_PCT = 40          # субъективный вес реакции зоны, 0..100
VERDICT_OF_SIGNAL = {"buy": "long", "sell": "short"}
MODEL_TAG = "replay-mechanical-v2 (no LLM, fixed rule, closed bars H1/D1/M15/M5)"
HORIZON_HOURS = 36
RESPONSE_LAG_MIN = 2            # симулированная задержка «ассистент ответил»
GRADE_FETCH_MARGIN_H = 4        # запас после горизонта, чтобы бар точно был

COND = {
    "zone_below": "касание {level} и закрытие H1 выше уровня",
    "zone_above": "касание {level} и закрытие H1 ниже уровня",
}
DIR_OF_ZONE = {"zone_below": "up", "zone_above": "down"}


def _fmt_level(sym: str, level: float) -> str:
    return f"{level:.3f}" if abs(level) < 100 else f"{level:.1f}"


def mechanical_forecast(packed: dict) -> dict:
    """Детерминированный прогноз из упакованного снимка. Без LLM, без случайности."""
    symbols = {}
    for sym, s in (packed.get("symbols") or {}).items():
        price = s.get("price")
        if not s.get("ok") or price is None:
            symbols[sym] = {
                "verdict": "skip", "bias": "none", "conviction": 1,
                "scenario_probabilities": None, "reversal_zones": [],
                "reason": "реплей: нет цены/уровней в обрезанном снимке",
                "plan": "", "invalidates": "",
                "data_trust": "исторические бары Yahoo, обрезанные по моменту снимка",
            }
            continue
        signal = (s.get("engine_signal") or {}).get("signal") \
            if isinstance(s.get("engine_signal"), dict) else s.get("engine_signal")
        verdict = VERDICT_OF_SIGNAL.get(signal, "wait")
        up, down, side = PROB.get(signal or "neutral", PROB["neutral"])
        zones = []
        seen_levels = set()
        # Сначала пробуем H1-levels из candidate_reversal_levels
        for cand in (s.get("candidate_reversal_levels") or []):
            basis = cand.get("basis")
            level = cand.get("level")
            if not isinstance(level, (int, float)) or isinstance(level, bool):
                continue
            direction = DIR_OF_ZONE.get(basis)
            if direction is None and basis == "mtf.m15" and isinstance(price, (int, float)):
                if level < price:
                    direction = "up"
                elif level > price:
                    direction = "down"
            if direction not in ("up", "down"):
                continue
            if level in seen_levels:
                continue
            seen_levels.add(level)
            cond_key = "zone_below" if direction == "up" else "zone_above"
            zones.append({
                "basis": basis, "level": level,
                "direction_after_touch": direction,
                "condition": COND[cond_key].format(level=_fmt_level(sym, level)),
                "reaction_probability_pct": ZONE_REACTION_PCT,
                "_source_tf": "m15" if basis == "mtf.m15" else "h1",
            })
        # Добавляем M15 MTF-уровни (если есть), но не больше 3-х зон total
        mtf_levels = s.get("mtf", {}).get("m15") or []
        for level in mtf_levels:
            if not isinstance(level, (int, float)) or isinstance(level, bool):
                continue
            if level in seen_levels:
                continue
            seen_levels.add(level)
            if level < price:
                direction = "up"
            elif level > price:
                direction = "down"
            else:
                continue
            cond_key = "zone_below" if direction == "up" else "zone_above"
            zones.append({
                "basis": "mtf.m15", "level": level,
                "direction_after_touch": direction,
                "condition": COND[cond_key].format(level=_fmt_level(sym, level)),
                "reaction_probability_pct": ZONE_REACTION_PCT,
                "_source_tf": "m15",
            })
        # Оставляем только первые 3 зоны (как раньше), но теперь с разбивкой по source_tf
        zones.sort(key=lambda z: (z["_source_tf"] != "h1", abs(z["level"] - price)))
        zones = zones[:3]
        # _source_tf оставляем в словаре, чтобы report мог различать H1 и M15 зоны
        symbols[sym] = {
            "verdict": verdict,
            "bias": verdict if verdict in ("long", "short") else "none",
            "conviction": 2,
            "scenario_probabilities": {"up_pct": up, "down_pct": down, "sideways_pct": side},
            "reversal_zones": zones,
            "reason": f"реплей: движок {signal or 'neutral'}; зоны из обрезанной истории",
            "plan": "механика: только реакция на зоны, подтверждение закрытием H1",
            "invalidates": "закрытие H1 за зоной без реакции = зона пробита",
            "data_trust": "исторические бары Yahoo, обрезанные по моменту снимка; "
                          "новости/календарь/FXSSI в реплее отсутствуют",
        }
    return {"symbols": symbols,
            "market_read": "реплей: механический прогноз из обрезанной истории, без внешних слоёв",
            "total_risk_note": "правило зафиксировано до прогона; не калиброванная статистика"}


def _truncate_fetcher(d1, h1, at: datetime, m15=None, m5=None):
    """fetcher(yahoo, interval, range) -> фрейм, обрезанный по момент at.

    Только бары, ЗАКРЫВШИЕСЯ <= at:
    - 1d: полные дни (date < at.date());
    - 1h: начало + 1 ч <= at;
    - 15m/5m: начало + 15/5 мин <= at (нужны для MTF-уровней движка).
    """
    import copy

    def fetcher(yahoo_symbol: str, interval: str, range_: str):
        if interval == "1d":
            frame = d1
            if frame is None or frame.empty:
                return frame
            out = frame[frame.index < at.replace(hour=0, minute=0, second=0, microsecond=0)]
            return out.copy()
        if interval in ("1h", "60min"):
            frame = h1
            if frame is None or frame.empty:
                return frame
            ends = frame.index + timedelta(hours=1)
            out = frame[ends <= at]
            return out.copy()
        if interval in ("15m", "5m"):
            frame = m15 if interval == "15m" else m5
            if frame is None or frame.empty:
                return frame
            step = timedelta(minutes=15 if interval == "15m" else 5)
            ends = frame.index + step
            out = frame[ends <= at]
            return out.copy()
        raise ValueError(f"replay fetcher: interval {interval} не поддержан")

    return fetcher


def _simulated_timing(at: datetime) -> dict:
    from liquidity_desk.trading.strategy import in_kill_zone
    kz, name = in_kill_zone(at)
    return {"kill_zone": kz, "kill_zone_name": name,
            "utc_hour": at.hour, "veto": False, "veto_reason": None}


def snapshot_thesis(at: datetime, raw: dict, symbols: list[str]) -> dict:
    """Срез движка на момент at из заранее загруженных баров."""
    import liquidity_desk.trading.strategy as strategy
    import liquidity_desk.data.thesis as thesis_mod

    entries, errors = {}, {}
    for sym in symbols:
        yahoo = strategy.YAHOO_SYMBOLS.get(sym)
        if not yahoo:
            errors[sym] = "нет тикера"
            continue
        try:
            fetcher = _truncate_fetcher(raw[sym]["d1"], raw[sym]["h1"], at,
                                        m15=raw[sym].get("m15"), m5=raw[sym].get("m5"))
            if raw[sym]["h1"] is not None and len(raw[sym]["h1"].loc[
                    raw[sym]["h1"].index + timedelta(hours=1) <= at]) < 60:
                errors[sym] = "меньше 60 закрытых H1 баров на момент снимка"
                continue
            ana = strategy.analyze_symbol(sym, yahoo, fetcher=fetcher)
            ctx = {"analysis": {sym: ana}, "grid": None, "sentiment": {},
                   "news": {sym: "новостей нет"}, "headlines": {sym: []},
                   "veto": {}, "events": {}, "cal": {"ok": False, "status": "replay_off"},
                   "errors": {}}
            t = thesis_mod.build_thesis(sym, ctx)
            t["timing"] = _simulated_timing(at)
            entries[sym] = t
        except Exception as exc:
            errors[sym] = f"{type(exc).__name__}: {str(exc)[:120]}"
    return {
        "generated": at.isoformat(),
        "source": ("replay: исторические бары Yahoo, обрезанные по моменту снимка; "
                   "новости/календарь/FXSSI/паттерны отключены"),
        "symbols": entries,
        "errors": errors,
        "calendar": {"ok": False, "status": "replay_off", "stale": False, "events": 0},
        "breadth": None,
        "sentiment_meta": None,
    }


def _pin_response_time(record_id: str, at: datetime) -> None:
    """grade_assistant якорит исход по forecast_at (время ответа). Вживую ответ
    приходит через минуты после снимка; в реплее ставим at + RESPONSE_LAG_MIN,
    иначе цель горизонта уехала бы в реальное будущее и исходы не оценились."""
    import liquidity_desk.core.verdict_log as verdict_log
    resp = (at + timedelta(minutes=RESPONSE_LAG_MIN)).isoformat()
    with verdict_log._locked():
        data = verdict_log._load()
        for rec in data["records"]:
            if rec.get("id") == record_id:
                rec["created_at"] = resp
                rec["request_at"] = resp
                rec["response_at"] = resp
                rec["forecast_at"] = resp
                rec["timestamp_semantics"] = (
                    "replay: response_at is simulated as snapshot + "
                    f"{RESPONSE_LAG_MIN} min; snapshot_at is the historical cut time")
                rec["replay"] = True
                verdict_log._save(data)
                return


def load_raw(symbols: list[str]) -> dict:
    import liquidity_desk.trading.strategy as strategy
    raw = {}
    for sym in symbols:
        yahoo = strategy.YAHOO_SYMBOLS[sym]
        item = {}
        for key, interval, rng in (("d1", "1d", "6mo"), ("h1", "1h", "2mo"),
                                   ("m15", "15m", "60d"), ("m5", "5m", "1mo")):
            try:
                item[key] = strategy.fetch_candles_yahoo(yahoo, interval, rng)
            except Exception as exc:
                if key in ("d1", "h1"):
                    raise
                item[key] = None
                print(f"  {sym} {interval}: {type(exc).__name__}: {str(exc)[:80]}", flush=True)
        raw[sym] = item
        print(f"  {sym}: d1={len(item['d1'])} h1={len(item['h1'])} "
              f"m15={0 if item['m15'] is None else len(item['m15'])} "
              f"m5={0 if item['m5'] is None else len(item['m5'])}", flush=True)
    return raw


def run(days: int, step_h: int, symbols: list[str], max_snapshots: int | None,
        symbols_filter: list[str] | None = None) -> dict:
    import liquidity_desk.trading.strategy as strategy
    import liquidity_desk.llm.verdict as verdict
    import liquidity_desk.core.verdict_log as verdict_log

    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    earliest = now - timedelta(days=days)          # снимки старше ~1 мес не оценит
    times = []
    t = earliest
    while t <= now - timedelta(hours=HORIZON_HOURS + GRADE_FETCH_MARGIN_H):
        times.append(t)
        t += timedelta(hours=step_h)
    if max_snapshots:
        times = times[:max_snapshots]
    print(f"реплей: {len(times)} снимков, шаг {step_h} ч, символы: {', '.join(symbols)}",
          flush=True)

    raw = load_raw(symbols)
    if symbols_filter:
        symbols = symbols_filter

    written, errors = 0, []
    h1_zone_count = 0
    m15_zone_count = 0
    started = time.time()
    for i, at in enumerate(times, 1):
        market = snapshot_thesis(at, raw, symbols)
        if market["errors"]:
            errors.append({at.isoformat(): market["errors"]})
        if not market["symbols"]:
            continue
        packed = verdict.market_snapshot(market)
        forecast = mechanical_forecast(packed)
        # Считаем зоны по времени
        for sym, item in (forecast.get("symbols") or {}).items():
            for z in (item.get("reversal_zones") or []):
                src = z.get("_source_tf", "unknown")
                if src == "h1":
                    h1_zone_count += 1
                elif src == "m15":
                    m15_zone_count += 1
        try:
            rec = verdict_log.record_assistant(
                market, {**forecast, "market_snapshot": packed}, model=MODEL_TAG,
                horizon_hours=HORIZON_HOURS, entrypoint="replay")
            _pin_response_time(rec["id"], at)
            written += 1
        except Exception as exc:
            errors.append({at.isoformat(): f"record: {type(exc).__name__}: {str(exc)[:150]}"})
        if i % 10 == 0 or i == len(times):
            rate = (time.time() - started) / i
            print(f"  [{i}/{len(times)}] записей: {written}, "
                  f"зон H1={h1_zone_count} M15={m15_zone_count}, {rate:.1f} с/снимок", flush=True)
    return {"snapshots": len(times), "records": written, "errors": errors,
            "h1_zone_count": h1_zone_count, "m15_zone_count": m15_zone_count}


def grade() -> dict:
    import liquidity_desk.core.verdict_log as verdict_log
    return verdict_log.grade_assistant(force=True)


def report(out_path: str | None = None) -> dict:
    import liquidity_desk.core.verdict_log as verdict_log
    data = verdict_log._load()
    per = {}
    for rec in data["records"]:
        if rec.get("record_type") != "assistant_forecast":
            continue
        for sym, item in (rec.get("symbols") or {}).items():
            row = per.setdefault(sym, {
                "n": 0, "direction": {"hit": 0, "miss": 0, "other": 0, "not_measurable": 0},
                "zones": {"touched": 0, "reacted": 0, "failed": 0, "not_measurable": 0,
                          "h1_zones": 0, "m15_zones": 0, "other_zones": 0},
                "brier": [], "skips": 0})
            action = item.get("action")
            row["n"] += 1
            if action == "skip":
                row["skips"] += 1
                continue
            ho = item.get("hourly_outcome") or {}
            status = ho.get("status")
            dh = ho.get("direction_hit")
            if status == "graded" and dh == 1:
                row["direction"]["hit"] += 1
            elif status == "graded" and dh == -1:
                row["direction"]["miss"] += 1
            elif status == "not_measurable":
                row["direction"]["not_measurable"] += 1
            else:
                row["direction"]["other"] += 1
            for z in (item.get("reversal_zones") or []):
                zo = z.get("outcome") or {}
                st = zo.get("status")
                src = z.get("_source_tf")  # can be None for old records
                # Если старый формат (без _source_tf) — считаем за H1 зоны
                if src is None:
                    src = "h1"
                zone_key = src + "_zones" if src in ("h1", "m15") else "other_zones"
                if st == "touched_reacted":
                    row["zones"]["touched"] += 1
                    row["zones"]["reacted"] += 1
                    row["zones"][zone_key] += 1
                elif st == "touched_failed":
                    row["zones"]["touched"] += 1
                    row["zones"]["failed"] += 1
                    row["zones"][zone_key] += 1
                elif st in ("touched_inconclusive", "touched_no_followup"):
                    row["zones"]["touched"] += 1
                elif st == "not_measurable":
                    row["zones"]["not_measurable"] += 1
            so = item.get("scenario_outcome") or {}
            if isinstance(so.get("brier_score"), (int, float)):
                row["brier"].append(float(so["brier_score"]))
    summary = {}
    for sym, row in per.items():
        graded = row["direction"]["hit"] + row["direction"]["miss"]
        ztot = row["zones"]["reacted"] + row["zones"]["failed"]
        summary[sym] = {
            "n": row["n"],
            "direction_graded": graded,
            "direction_hit_rate": round(row["direction"]["hit"] / graded, 3) if graded else None,
            "direction_not_measurable": row["direction"]["not_measurable"],
            "zones_graded": ztot,
            "zone_reaction_rate": round(row["zones"]["reacted"] / ztot, 3) if ztot else None,
            "brier_mean": round(sum(row["brier"]) / len(row["brier"]), 4) if row["brier"] else None,
            "skips": row["skips"],
            # H1/M15 разбивка зон (для отдельного цвета/вкладки в UI)
            "zones": row["zones"],
            "h1_zones": row["zones"]["h1_zones"],
            "m15_zones": row["zones"]["m15_zones"],
        }
    out = {"generated": datetime.now(timezone.utc).isoformat(),
           "model": MODEL_TAG, "journal": str(verdict_log.LOG_FILE),
           "layers_absent": ["news", "calendar", "fxssi", "patterns"],
           "protocol": {"closed_bars_only": True,
                        "horizon_hours": HORIZON_HOURS,
                        "intervals": ["5m", "15m", "1h", "1d"],
                        "intervals_absent": ["1wk"],
                        "prob_table": {k: list(v) for k, v in PROB.items()}},
           "per_symbol": summary}
    text = json.dumps(out, ensure_ascii=False, indent=1)
    if out_path:
        Path(out_path).write_text(text, encoding="utf-8")
    print(text)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="walk-forward replay движка")
    ap.add_argument("--days", type=int, default=24)
    ap.add_argument("--step", type=int, default=6, help="шаг между снимками, ч")
    ap.add_argument("--symbols", type=str, default="",
                    help="запятая-разделённый список; пусто = основной набор")
    ap.add_argument("--only", type=str, default="",
                    help="прогноз только для этих символов (снимок по всем)")
    ap.add_argument("--max-snapshots", type=int, default=None)
    ap.add_argument("--grade", action="store_true")
    ap.add_argument("--report", type=str, default=None)
    args = ap.parse_args()

    if args.symbols:
        symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    else:
        from liquidity_desk.trading.strategy import SYMBOL_PARAMS
        symbols = list(SYMBOL_PARAMS.keys())
    only = [s.strip().upper() for s in args.only.split(",") if s.strip()] or None

    if args.grade:
        res = grade()
        print(json.dumps({k: v for k, v in res.items() if k != "log"},
                         ensure_ascii=False)[:2000])
        return 0
    if args.report:
        report(args.report)
        return 0

    res = run(args.days, args.step, symbols, args.max_snapshots, only)
    print(json.dumps({"snapshots": res["snapshots"], "records": res["records"],
                      "errors": len(res["errors"])}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
