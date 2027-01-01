"""indicator.py — композитный индикатор входа по всем данным снимка.

Собирает в один прозрачный скор 0–100 то, что уже посчитано в тезисе:
тренды W1/D1/H4/H1, холдаут-валидацию, сигнал движка и геометрию, близость
зоны в ATR, торговую сессию, сентимент розницы, RSI, новости и событие.
Сверху добавляет условный план входа (из движка или projection.py) и
историческую статистику бэктеста — с честной пометкой, что издержки пока
assumption, а подтверждённого net-эджа нет.

Это НЕ вероятность прибыли и НЕ исполненный ордер. Скор — эвристическая
сходимость признаков. Никаких сетевых вызовов и подглядывания в будущее:
функция build() читает только переданный снимок.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

HERE = Path(__file__).resolve().parents[2]
SETUPS_REPORT = HERE / "reports" / "setups_backtest_report.json"

WEIGHTS = {
    "trend": 25,
    "validation": 25,
    "engine": 20,
    "proximity": 15,
    "timing": 10,
    "context": 5,
}

DISCLAIMER = (
    "Эвристический скор сходимости сигналов, не вероятность прибыли и не ордер. "
    "Подтверждённого net-эджа по истории нет: издержки — assumption, "
    "19 из 20 конфигов бэктеста убиты. Торгуй только на демо или деньгами, "
    "которые готов потерять; риск на сделку ≤ 0.5–2%."
)

NEWS_SIGN_RE = re.compile(r"знак\s*([+-]?\d+)")
TREND_KEYS = ("trend_w1", "trend_d1", "trend_h4", "trend_h1")


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _rr(entry, sl, tp, side) -> float | None:
    if not (_is_num(entry) and _is_num(sl) and _is_num(tp)):
        return None
    risk = abs(entry - sl)
    reward = abs(tp - entry)
    if risk <= 0 or reward <= 0:
        return None
    if side == "long" and not (sl < entry < tp):
        return None
    if side == "short" and not (tp < entry < sl):
        return None
    return round(reward / risk, 2)


def _side(row: dict) -> str:
    lv = row.get("levels") or {}
    sig = lv.get("engine_signal")
    if sig == "buy":
        return "long"
    if sig == "sell":
        return "short"
    d = ((row.get("direction") or {}).get("direction"))
    return d if d in ("long", "short") else "none"


def _news_sign(news) -> int | None:
    """Знак новостного фона из строки тезиса («... · знак -1 · 2 заг.»)."""
    if isinstance(news, dict):
        s = news.get("asset_sign")
        return int(s) if _is_num(s) else None
    if not isinstance(news, str) or not news:
        return None
    if "нет новостей" in news or "новостей нет" in news:
        return None
    m = NEWS_SIGN_RE.search(news)
    return int(m.group(1)) if m else None


def _news_match(side: str, sign: int | None) -> str:
    if sign is None:
        return "no_data"
    if sign == 0:
        return "neutral"
    want = 1 if side == "long" else -1
    return "supports" if sign == want else "contradicts"


def _sentiment_match(side: str, bias) -> str:
    if bias not in ("buy", "sell"):
        return "neutral"
    # FXSSI контрарианен: bias=buy значит толпа в шортах, сигнал в лонг.
    want = "buy" if side == "long" else "sell"
    return "supports" if bias == want else "contradicts"


def _event_info(row: dict) -> dict:
    ev = row.get("event") or {}
    status = ev.get("status")
    up = ev.get("event") if isinstance(ev.get("event"), dict) else {}
    mins = up.get("mins_until")
    mins = int(mins) if _is_num(mins) else None
    info = {
        "status": status,
        "mult": ev.get("mult"),
        "mult_source": ev.get("mult_source"),
        "n_measured": ev.get("n_measured"),
        "title": up.get("title"),
        "date": up.get("date"),
        "mins_until": mins,
        "expected_range": ev.get("expected_range"),
        "expected_pct": ev.get("expected_pct"),
    }
    past = ev.get("past") if isinstance(ev.get("past"), dict) else {}
    if past:
        info["past"] = {
            "title": past.get("title"),
            "date": past.get("date"),
            "mins_since": past.get("mins_since"),
        }
    return info


def _effective_kill_zone(tm: dict, sym: str | None = None) -> tuple[bool, str | None]:
    """Kill-zone из снимка, перепроверенная по единой таблице sessions.py.

    Вне окна sessions.kill_zone гейт не даёт timing=10 даже если снимок
    устарел или пришёл из другой таблицы. Крипта торгуется 24/7.
    """
    from datetime import datetime, timezone
    from liquidity_desk.core import sessions
    tm = tm or {}
    name = tm.get("kill_zone_name")
    hour = tm.get("utc_hour")
    if sessions.is_crypto_symbol(sym):
        return True, "24/7"
    if _is_num(hour) and 0 <= int(hour) <= 23:
        at = datetime(2000, 1, 1, int(hour), tzinfo=timezone.utc)
        in_kz, session_name = sessions.kill_zone(at, sym)
        if not in_kz:
            return False, None
        return True, name or session_name
    return bool(tm.get("kill_zone")), name


def _components(row: dict, side: str, news_block: dict, event: dict,
                sym: str | None = None) -> tuple[dict, list]:
    """Вернуть компоненты скора и расшифровку вклада каждого слагаемого."""
    lv = row.get("levels") or {}
    d = row.get("direction") or {}
    v = row.get("validation") or {}
    tm = row.get("timing") or {}
    reasons: list[dict] = []
    comps: dict[str, dict] = {}

    # 1. Тренды по старшим ТФ (до 25).
    trends = d.get("trends") or {}
    want = "bullish" if side == "long" else "bearish" if side == "short" else ""
    aligned = [k.replace("trend_", "").upper() for k in TREND_KEYS if want and trends.get(k) == want]
    trend_pts = round(WEIGHTS["trend"] * len(aligned) / len(TREND_KEYS), 1) if want else 0.0
    trend_note = (f"тренды {len(aligned)}/4 за {want}" if want
                  else "направления нет — тренды не считаются")
    comps["trend"] = {"value": trend_pts, "max": WEIGHTS["trend"], "note": trend_note}
    if trend_pts:
        reasons.append({"delta": trend_pts, "text": trend_note + (f" ({', '.join(aligned)})" if aligned else "")})

    # 2. Холдаут-валидация конфига (до 25) — не только очки, но и жёсткий гейт.
    ok = v.get("holdout_ok")
    h = v.get("holdout") or {}
    if ok is True:
        htxt = ""
        if _is_num(h.get("winrate")):
            htxt = f" (WR {float(h['winrate']):.1f}%, n={h.get('trades', '—')})"
        val_pts = float(WEIGHTS["validation"])
        val_note = "холдаут пройден" + htxt
    elif ok is False:
        val_pts = 0.0
        val_note = "холдаут не пройден — конфиг переобучен"
    else:
        val_pts = 0.0
        val_note = "холдаута нет — инструмент не валидирован"
    comps["validation"] = {"value": val_pts, "max": WEIGHTS["validation"], "note": val_note}
    reasons.append({"delta": val_pts, "text": val_note})

    # 3. Сигнал движка + валидная геометрия RR (до 20).
    sig = lv.get("engine_signal")
    want_sig = "buy" if side == "long" else "sell" if side == "short" else None
    rr = _rr(lv.get("entry"), lv.get("sl"), lv.get("tp"), side)
    eng_pts = 0.0
    if want_sig and sig == want_sig:
        eng_pts = 12.0
        if rr is not None and rr >= 1.5:
            eng_pts += 8.0
        elif rr is not None and rr >= 1.0:
            eng_pts += 5.0
        elif rr is not None:
            eng_pts += 2.0
        eng_note = f"сигнал движка {sig.upper()}" + (f", RR 1:{rr:.2f}" if rr is not None else ", геометрии нет")
    else:
        eng_note = f"движок молчит ({sig or 'neutral'}) — нужен триггер"
    comps["engine"] = {"value": eng_pts, "max": WEIGHTS["engine"], "note": eng_note}
    reasons.append({"delta": eng_pts, "text": eng_note})

    # 4. Близость зоны входа в ATR (до 15).
    dist = row.get("dist_atr")
    if side != "none" and _is_num(dist):
        if dist <= 0.5:
            prox_pts = 15.0
        elif dist <= 1.0:
            prox_pts = 12.0
        elif dist <= 2.0:
            prox_pts = 6.0
        elif dist <= 4.0:
            prox_pts = 2.0
        else:
            prox_pts = 0.0
        prox_note = f"зона в {float(dist):.2f} ATR" + (" — близко" if dist <= 1.0 else " — далеко")
    else:
        prox_pts = 0.0
        prox_note = "дистанция до зоны неизвестна"
    comps["proximity"] = {"value": prox_pts, "max": WEIGHTS["proximity"], "note": prox_note}
    reasons.append({"delta": prox_pts, "text": prox_note})

    # 5. Сессия и вето (до 10).
    from liquidity_desk.core import sessions
    veto = bool(tm.get("veto"))
    kz, kz_name = _effective_kill_zone(tm, sym)
    hour = tm.get("utc_hour")
    if veto:
        tim_pts = 0.0
        tim_note = f"новостное вето: {tm.get('veto_reason') or 'причина не указана'}"
    elif kz:
        tim_pts = 10.0
        tim_note = f"kill-zone: {sessions.kill_zone_label(kz_name)} (UTC {hour})"
    else:
        tim_pts = 3.0
        tim_note = f"вне активной kill-zone — тонкий рынок (UTC {hour})"
    comps["timing"] = {"value": tim_pts, "max": WEIGHTS["timing"], "note": tim_note}
    reasons.append({"delta": tim_pts, "text": tim_note})

    # 6. Контекст ±5: сентимент, новости, RSI, близкое событие.
    ctx_items: list[tuple[float, str]] = []
    sent = row.get("sentiment") or {}
    sb = sent.get("bias")
    sm = _sentiment_match(side, sb)
    if sm == "supports":
        ctx_items.append((2.0, f"розница контрарианно за {side} (bias {sb})"))
    elif sm == "contradicts":
        ctx_items.append((-2.0, f"розница контрарианно против {side} (bias {sb})"))

    sign = news_block.get("sign")
    nm = news_block.get("match")
    if nm == "supports":
        ctx_items.append((2.0, f"новости поддерживают {side} (знак {sign:+d})"))
    elif nm == "contradicts":
        ctx_items.append((-2.0, f"новости противоречат {side} (знак {sign:+d})"))
    elif sign == 0:
        ctx_items.append((0.0, "новости нейтральны"))

    rsi = lv.get("rsi_h1")
    if side != "none" and _is_num(rsi):
        if side == "long":
            if rsi <= 30:
                ctx_items.append((2.0, f"RSI H1 {rsi:.1f} — перепроданность"))
            elif rsi >= 70:
                ctx_items.append((-2.0, f"RSI H1 {rsi:.1f} — перекупленность"))
        else:
            if rsi >= 70:
                ctx_items.append((2.0, f"RSI H1 {rsi:.1f} — перекупленность"))
            elif rsi <= 30:
                ctx_items.append((-2.0, f"RSI H1 {rsi:.1f} — перепроданность"))

    mins = event.get("mins_until")
    if event.get("status") == "ok" and _is_num(mins) and mins <= 60:
        ctx_items.append((-3.0, f"событие «{event.get('title') or '?'}» через {mins} мин"))

    raw_ctx = sum(x for x, _ in ctx_items)
    ctx_pts = max(-5.0, min(5.0, raw_ctx))
    comps["context"] = {
        "value": ctx_pts,
        "max": WEIGHTS["context"],
        "note": " · ".join(t for _, t in ctx_items) or "контекст нейтрален",
    }
    for delta, text in ctx_items:
        if delta:
            reasons.append({"delta": delta, "text": text})
    if not ctx_items:
        reasons.append({"delta": 0.0, "text": "контекст нейтрален (нет новостей/сентимента)"})

    return comps, reasons


def _plan(row: dict, proj_row: dict | None, side: str,
          entry_ready: bool = False) -> dict | None:
    lv = row.get("levels") or {}
    sig = lv.get("engine_signal")
    want_sig = "buy" if side == "long" else "sell" if side == "short" else None
    entry, sl, tp = lv.get("entry"), lv.get("sl"), lv.get("tp")
    if want_sig and sig == want_sig and _is_num(entry) and _is_num(sl) and _is_num(tp):
        return {
            "source": "engine", "side": side, "trigger": entry,
            "sl": sl, "tp": tp, "rr": _rr(entry, sl, tp, side),
            "conditional": not entry_ready, "condition": f"сигнал движка {sig}",
            "note": ("геометрия правила движка" if entry_ready
                     else "геометрия движка, но гейты не все пройдены — не вход"),
        }
    if side in ("long", "short") and isinstance(proj_row, dict):
        cands = [e for e in (proj_row.get("conditional_entries") or [])
                 if isinstance(e, dict) and e.get("side") == side
                 and _is_num(e.get("trigger_level"))]
        valid = [e for e in cands
                 if _is_num(e.get("sl")) and _is_num(e.get("tp"))
                 and _rr(e["trigger_level"], e["sl"], e["tp"], side) is not None]
        pool = valid or cands
        if pool:
            e = max(pool, key=lambda x: _rr(x["trigger_level"], x.get("sl"), x.get("tp"), side) or 0)
            return {
                "source": "projection", "side": side,
                "trigger": e["trigger_level"], "sl": e.get("sl"), "tp": e.get("tp"),
                "rr": _rr(e["trigger_level"], e.get("sl"), e.get("tp"), side),
                "probability_pct": e.get("probability_pct"),
                "distance_pct": e.get("distance_pct"),
                "conditional": True,
                "condition": e.get("condition"),
                "note": "условный сценарий зоны (не ордер)",
            }
    if side in ("long", "short"):
        lvl = lv.get("zone_above") if side == "short" else lv.get("zone_below")
        if _is_num(lvl):
            return {
                "source": "zone_level", "side": side, "trigger": lvl,
                "sl": None, "tp": None, "rr": None, "conditional": True,
                "condition": f"касание {lvl}",
                "note": "только уровень зоны; SL/TP по проекции недоступны",
            }
    return None


def _historical(sym: str, row: dict, report: dict | None) -> dict:
    v = row.get("validation") or {}
    h = v.get("holdout") or {}
    oos = v.get("oos") or {}
    combos = []
    for name, block in ((report or {}).get("symbols", {}).get(sym) or {}).items():
        if not isinstance(block, dict):
            continue
        s = block.get("summary") or {}
        k = block.get("kill") or {}
        combos.append({
            "setup": name,
            "n_closed": s.get("n_closed"),
            "winrate_net": s.get("winrate_net"),
            "ci_low": s.get("ci_low"),
            "ci_high": s.get("ci_high"),
            "gross_exp": s.get("gross_exp"),
            "net_exp": s.get("net_exp"),
            "measured": bool(s.get("measured")),
            "killed": bool(k.get("killed")),
        })
    best = None
    if combos:
        best = max(combos, key=lambda c: c["net_exp"] if _is_num(c["net_exp"]) else -1e9)
    costs = (report or {}).get("costs") or {}
    measured_costs = bool(costs.get("measured"))
    verified = bool(
        measured_costs and combos
        and any((not c["killed"]) and _is_num(c["net_exp"]) and c["net_exp"] > 0 for c in combos)
    )
    return {
        "holdout_ok": v.get("holdout_ok"),
        "holdout": {"n": h.get("trades"), "winrate": h.get("winrate"), "exp": h.get("exp")},
        "oos": {"n": oos.get("trades"), "winrate": oos.get("winrate"), "exp": oos.get("exp")},
        "setups": combos,
        "best_setup": best,
        "costs_measured": measured_costs,
        "costs_note": costs.get("note"),
        "verified_edge": verified,
        "note": ("есть измеренный положительный net-эдж" if verified else
                 "подтверждённого измеренного net-эджа нет: издержки — assumption, "
                 "исторический бэктест в минусе или не прошёл холдаут"),
    }


def score_symbol(sym: str, row: dict, proj_row: dict | None = None,
                 report: dict | None = None) -> dict:
    """Собрать индикатор по одному инструменту из снимка тезиса."""
    if not isinstance(row, dict) or row.get("ok") is False:
        return {
            "symbol": sym, "ok": False, "action": "none", "side": "none",
            "score": 0.0, "components": {}, "reasons": [],
            "error": (row or {}).get("error", "нет данных"),
            "no_lookahead": True,
        }
    lv = row.get("levels") or {}
    d = row.get("direction") or {}
    v = row.get("validation") or {}
    tm = row.get("timing") or {}
    side = _side(row)
    news_line = row.get("news") or ""
    sign = _news_sign(news_line)
    news_block = {
        "line": news_line,
        "sign": sign,
        "match": _news_match(side, sign) if side != "none" else "no_data",
        "headlines": list(row.get("headlines") or [])[:5],
    }
    event = _event_info(row)
    comps, reasons = _components(row, side, news_block, event, sym=sym)
    score = round(max(0.0, min(100.0, sum(c["value"] for c in comps.values()))), 1)

    dist = row.get("dist_atr")
    rr = _rr(lv.get("entry"), lv.get("sl"), lv.get("tp"), side)
    sig = lv.get("engine_signal")
    raw_holdout_ok = v.get("holdout_ok") is True
    override = None
    try:
        import liquidity_desk.core.trading_gates as trading_gates
        override = trading_gates.holdout_override(sym)
    except Exception:
        override = None
    holdout_ok = raw_holdout_ok or override is not None
    kz_gate, _kz_name = _effective_kill_zone(tm, sym)
    want_sig = "buy" if side == "long" else "sell" if side == "short" else None
    minutes = event.get("mins_until")
    imminent = bool(event.get("status") == "ok" and _is_num(minutes) and minutes <= 60)
    gates = {
        "side": side in ("long", "short"),
        "direction": (d.get("direction") == side) if side != "none" else False,
        "holdout": holdout_ok,
        "engine": bool(want_sig and sig == want_sig),
        "geometry": rr is not None and rr >= 1.0,
        "tier_a": row.get("tier") == "A",
        "kill_zone": kz_gate,
        "no_veto": not bool(tm.get("veto")),
        "near_zone": _is_num(dist) and dist <= 1.0,
        "no_imminent_event": not imminent,
    }
    entry_ready = all(gates.values())
    if entry_ready:
        action = "entry"
    elif side != "none" and (holdout_ok or (_is_num(dist) and dist <= 1.0)):
        action = "watch"
    elif side != "none":
        action = "observe"
    else:
        action = "none"

    plan = _plan(row, proj_row, side, entry_ready)
    blocking = list(row.get("blocking") or [])
    missing = [k for k, ok in gates.items() if not ok]
    if action == "entry":
        hint = "все гейты пройдены — сигнал к входу по плану"
    elif action == "watch":
        hint = "направление валидно, но вход ещё не сработал: ждать триггер зоны"
    elif action == "observe":
        hint = "только наблюдение: нет валидного эджа/движок молчит"
    else:
        hint = "направления нет — ждать"

    return {
        "symbol": sym,
        "ok": True,
        "action": action,
        "hint": hint,
        "side": side,
        "score": score,
        "tier": row.get("tier"),
        "engine_signal": sig or "neutral",
        "holdout_ok": holdout_ok,
        "holdout_raw_ok": raw_holdout_ok,
        "holdout_override": bool(override is not None),
        "dist_atr": dist,
        "rr": rr,
        "entry_ready": entry_ready,
        "gates": gates,
        "missing_gates": missing,
        "blocking": blocking,
        "components": comps,
        "reasons": reasons,
        "plan": plan,
        "price": lv.get("price"),
        "levels": {
            "support": lv.get("support"),
            "resistance": lv.get("resistance"),
            "zone_below": lv.get("zone_below"),
            "zone_above": lv.get("zone_above"),
            "equilibrium": lv.get("equilibrium"),
            "fib": lv.get("fib"),
            "rsi_h1": lv.get("rsi_h1"),
            "atr_h1": lv.get("atr_h1"),
        },
        "news": news_block,
        "sentiment": {
            "bias": (row.get("sentiment") or {}).get("bias"),
            "buy_pct": (row.get("sentiment") or {}).get("buy_pct"),
            "match": _sentiment_match(side, (row.get("sentiment") or {}).get("bias")),
        },
        "event": event,
        "historical": _historical(sym, row, report),
        "no_lookahead": True,
    }


def _report_cache() -> dict:
    if not hasattr(_report_cache, "_cache"):
        _report_cache._cache = {"path": None, "mtime": None, "data": {}}
    return _report_cache._cache


def load_report(path: str | Path | None = None) -> dict:
    """Прочитать setups_backtest_report.json с кэшем по mtime."""
    p = Path(path) if path else SETUPS_REPORT
    if not p.is_file():
        return {}
    try:
        st = p.stat()
        cache = _report_cache()
        if cache["path"] == str(p) and cache["mtime"] == st.st_mtime:
            return cache["data"]
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
        cache.update({"path": str(p), "mtime": st.st_mtime, "data": data})
        return data
    except (OSError, ValueError):
        return {}


def build(thesis: dict | None, projection: dict | None = None,
          report: dict | None = None, generated: str | None = None) -> dict:
    """Построить индикатор по всем инструментам снимка."""
    symbols_in = (thesis or {}).get("symbols") or {}
    proj_symbols = (projection or {}).get("symbols") or {}
    out = {}
    for sym, row in symbols_in.items():
        out[sym] = score_symbol(sym, row, proj_symbols.get(sym), report)
    if not out:
        return {
            "kind": "indicator", "status": "no_snapshot", "generated": generated,
            "disclaimer": DISCLAIMER, "weights": WEIGHTS, "symbols": {},
            "summary": {"counts": {}, "order": [], "entry_ready": []},
        }
    prio = {"entry": 0, "watch": 1, "observe": 2, "none": 3}
    order = sorted(out, key=lambda s: (prio.get(out[s]["action"], 9), -out[s]["score"]))
    counts = {k: 0 for k in prio}
    for s in out.values():
        counts[s["action"]] = counts.get(s["action"], 0) + 1
    return {
        "kind": "indicator",
        "status": "ok",
        "generated": generated or (thesis or {}).get("generated"),
        "snapshot_at": (thesis or {}).get("generated"),
        "forecast_id": (projection or {}).get("forecast_id"),
        "disclaimer": DISCLAIMER,
        "weights": WEIGHTS,
        "summary": {
            "counts": counts,
            "order": order,
            "entry_ready": [s for s in order if out[s]["entry_ready"]],
            "top": [
                {"symbol": s, "action": out[s]["action"], "score": out[s]["score"],
                 "side": out[s]["side"], "tier": out[s].get("tier")}
                for s in order[:5]
            ],
        },
        "symbols": out,
    }
