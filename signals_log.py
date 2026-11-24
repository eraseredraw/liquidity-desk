# -*- coding: utf-8 -*-
"""signals_log.py — журнал сигналов и их фактических исходов.

Зачем: в системе уже было 66 записанных советов (oracle.json) и НОЛЬ разобраных
действий. То есть петля «градация -> измерили WR -> скорректировали градацию»
не существовала. Без неё любое заявление про «80% прибыльных» — желание, а не
факт. Этот модуль закрывает петлю: каждый сигнал фиксируется с ценой входа, SL,
TP и тем, почему он был дан; позже автоматически разбирается по будущим барам.

Конвенция разбора совпадает с backtest.py: при попадании SL и TP в один бар
считается, что первым сработал SL (консервативно). Иначе журнал и бэктест
перестанут быть сравнимы, а сравнимость — единственное, что даёт смысл цифрам.

Тиражи (tier) — это СЛОЙ МАРКИРОВКИ, а не новый фильтр. Он ничего не решает и
никого не запрещает: он пишет, какой критерий не выполнен, чтобы сигнал стал
выше. Ценность каждого тиража измеряется здесь же, в stats(). Числа тиражей
вынесены в TIER_* и являются конвенцией отображения: они не участвуют в расчёте
входа, SL или TP.

Запуск:
    python signals_log.py record     # зафиксировать текущие сигналы из thesis
    python signals_log.py grade      # разобрать открытые записи по барам
    python signals_log.py stats      # WR/ожидание по тиражам, с доверительным интервалом
    python signals_log.py tg         # компактный текст для Telegram
"""
import json
import math
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).parent
LOG_FILE = HERE / "signals_log.json"

# ── конвенция отображения тиражей (не влияет на вход/SL/TP) ─────────────────
TIER_PROX_ATR = 1.0   # зона в пределах 1 ATR от цены => вход «рядом»
TIER_MIN_CONV = 2     # минимум согласных старших ТФ для тиража A

TIERS = {
    "A": "вход: движок дал buy/sell, холдаут пройден, вето нет",
    "B": "точка рядом: направление есть, зона в 1 ATR, но движок ещё молчит",
    "C": "наблюдение: направление есть, зона далеко или холдаут не пройден",
    "D": "нет картины: разнобой ТФ, нет данных или инструмент не валидирован",
}


# ── хранилище ───────────────────────────────────────────────────────────────
def _atomic_write(path: Path, blob: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(blob)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load() -> list:
    """Список записей. Битый или отсутствующий файл => [], но с печатью причины:
    молчаливый [] раньше прятал реальную поломку (advice.py:542, sentinel.py:69)."""
    if not LOG_FILE.is_file():
        return []
    try:
        blob = json.loads(LOG_FILE.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"ВНИМАНИЕ: {LOG_FILE.name} не читается ({exc}); журнал стартует пустым",
              file=sys.stderr)
        return []
    rows = blob.get("signals") if isinstance(blob, dict) else blob
    return rows if isinstance(rows, list) else []


def save(rows: list) -> None:
    _atomic_write(LOG_FILE, json.dumps(
        {"updated": datetime.now(timezone.utc).isoformat(), "signals": rows},
        ensure_ascii=False, indent=1))


def _slug(t: dict) -> str:
    """Стабильный id сигнала: символ + дата бара + сторона. Повторный прогон в
    тот же день не плодит дублей (раньше dedup-метки терялись молча)."""
    day = str(t.get("bar_date") or datetime.now(timezone.utc).date())
    return f"{t['symbol']}_{day}_{t['side']}"


# ── тираж ───────────────────────────────────────────────────────────────────
def classify(sym: str, th: dict) -> dict:
    """Назначить тираж и — главное — что мешает следующему.

    Использует только уже посчитанные поля среза. Новых порогов в расчёт входа
    не вводит: TIER_* влияют лишь на маркировку.
    """
    lv = th.get("levels") or {}
    d = th.get("direction") or {}
    tm = th.get("timing") or {}
    v = th.get("validation") or {}
    atr = lv.get("atr_h1")
    sig = lv.get("engine_signal")
    conv = d.get("conviction") or 0
    ok = bool(v.get("holdout_ok"))
    veto = bool(tm.get("veto"))
    kz = bool(tm.get("kill_zone"))

    # дистанция до ближайшей зоны в ATR: безразмерная, одинакова для золота и DAX
    dist_atr = None
    for k in ("zone_below", "zone_above"):
        lvl = lv.get(k)
        if lvl and lv.get("price") and atr:
            dist_atr = min(dist_atr if dist_atr is not None else 9e9,
                           abs(lvl - lv["price"]) / atr)

    blocking = []
    if sig not in ("buy", "sell"):
        blocking.append("движок не дал вход (цена не в зоне сработать триггеру)")
    if not ok:
        blocking.append("холдаут не пройден — конфиг переобучен"
                        if v else "инструмент не валидирован бэктестом вообще")
    if veto:
        blocking.append(f"новостное вето: {tm.get('veto_reason')}")
    if conv < TIER_MIN_CONV:
        blocking.append(f"согласие ТФ {conv}/3 — мало")
    if dist_atr is not None and dist_atr > TIER_PROX_ATR:
        blocking.append(f"зона в {dist_atr:.1f} ATR — вход не близко")
    if not kz:
        blocking.append(f"вне kill-zone (UTC час {tm.get('utc_hour')}) — "
                        "для FX/индексов это шумовое окно")

    if sig in ("buy", "sell") and ok and not veto and conv >= TIER_MIN_CONV:
        tier = "A"
    elif d.get("direction") in ("long", "short") and dist_atr is not None \
            and dist_atr <= TIER_PROX_ATR:
        tier = "B"
    elif d.get("direction") in ("long", "short"):
        tier = "C"
    else:
        tier = "D"

    return {
        "tier": tier,
        "tier_text": TIERS[tier],
        "blocking": blocking,
        "dist_atr": None if dist_atr is None else round(dist_atr, 2),
        "side": ({"buy": "long", "sell": "short"}.get(sig)
                 or {"long": "long", "short": "short"}.get(d.get("direction"))
                 or "none"),
        "conviction": conv,
        "holdout_ok": ok,
    }


# ── фиксация ────────────────────────────────────────────────────────────────
def record(thesis: dict) -> tuple[int, int]:
    """Добавить новые сигналы. -> (добавлено, уже было)."""
    rows = load()
    seen = {r.get("id") for r in rows}
    added = 0
    now = datetime.now(timezone.utc).isoformat()
    for sym, th in (thesis.get("symbols") or {}).items():
        if not th.get("ok"):
            continue
        cls = classify(sym, th)
        if cls["tier"] == "D" or cls["side"] == "none":
            continue
        lv = th.get("levels") or {}
        rec = {
            "id": _slug({"symbol": sym, "side": cls["side"],
                         "bar_date": str(datetime.now(timezone.utc).date())}),
            "ts": now,
            "symbol": sym,
            "side": cls["side"],
            "tier": cls["tier"],
            "blocking": cls["blocking"],
            "dist_atr": cls["dist_atr"],
            "conviction": cls["conviction"],
            "holdout_ok": cls["holdout_ok"],
            "entry": lv.get("entry") or lv.get("price"),
            "price_at_signal": lv.get("price"),
            "sl": lv.get("sl"),
            "tp": lv.get("tp"),
            "rr": None if not (lv.get("sl") and lv.get("tp") and lv.get("entry"))
                  else round(abs(lv["tp"] - lv["entry"]) /
                             max(abs(lv["entry"] - lv["sl"]), 1e-9), 2),
            "engine_signal": lv.get("engine_signal"),
            "ai_verdict": ((th.get("ai") or {}).get("verdict")),
            "status": "open",
            "r": None,
            "graded": None,
            "source": "thesis",
            "thesis_generated": thesis.get("generated"),
        }
        if rec["id"] in seen:
            # обновляем только тираж и блокирующие условия, не цену
            for r in rows:
                if r.get("id") == rec["id"] and r.get("status") == "open":
                    r.update({k: rec[k] for k in
                              ("tier", "blocking", "dist_atr", "ai_verdict")})
            continue
        rows.append(rec)
        seen.add(rec["id"])
        added += 1
    save(rows)
    return added, len(rows) - added


# ── разбор исходов ──────────────────────────────────────────────────────────
def _first_touch(highs, lows, entry, sl, tp, side, hold):
    """Консервативно: SL раньше TP внутри одного бара (как backtest.py:112-124)."""
    for j in range(len(highs)):
        if j >= hold:
            break
        if side == "long":
            if lows[j] <= sl:
                return "loss", sl
            if highs[j] >= tp:
                return "win", tp
        else:
            if highs[j] >= sl:
                return "loss", sl
            if lows[j] <= tp:
                return "win", tp
    return "flat", None


def grade(force: bool = False) -> dict:
    """Разобрать открытые записи по дневным барам после даты сигнала."""
    rows = load()
    opens = [r for r in rows if r.get("status") == "open"]
    if not opens:
        return {"total": len(rows), "open": 0, "graded_now": 0, "still_open": 0,
                "errors": []}

    from strategy import YAHOO_SYMBOLS, fetch_candles_yahoo
    cache, errors = {}, []
    stats = {"graded_now": 0, "still_open": 0}

    for r in opens:
        sym = r.get("symbol")
        y = YAHOO_SYMBOLS.get(sym)
        if not y:
            errors.append(f"{sym}: нет маппинга в YAHOO_SYMBOLS")
            continue
        entry = r.get("entry")
        sl, tp = r.get("sl"), r.get("tp")
        if not (entry and sl and tp):
            errors.append(f"{r['id']}: неполная геометрия (entry/sl/tp)")
            r["status"] = "invalid"
            continue
        if r.get("side") == "long" and not (sl < entry < tp):
            r["status"] = "invalid"
            errors.append(f"{r['id']}: невозможная геометрия long (sl<entry<tp)")
            continue
        if r.get("side") == "short" and not (tp < entry < sl):
            r["status"] = "invalid"
            errors.append(f"{r['id']}: невозможная геометрия short")
            continue

        try:
            if y not in cache:
                cache[y] = fetch_candles_yahoo(y, "1d", "6mo")
            df = cache[y]
        except Exception as exc:
            errors.append(f"{sym}: свечи не получены ({str(exc)[:80]})")
            continue

        ts_sig = r.get("ts", "")
        try:
            day = datetime.fromisoformat(ts_sig.replace("Z", "+00:00")).date()
        except Exception:
            errors.append(f"{r['id']}: неразбираемая дата {ts_sig!r}")
            continue
        after = df[df.index.date > day]
        if len(after) == 0:
            stats["still_open"] += 1
            continue

        risk = abs(entry - sl)
        res, exitp = _first_touch(after["high"].tolist(), after["low"].tolist(),
                                  entry, sl, tp, r.get("side"), 20)
        if res == "flat" and len(after) < 20:
            stats["still_open"] += 1        # ещё не отработано окно удержания
            continue
        r["status"] = res
        r["graded"] = datetime.now(timezone.utc).isoformat()
        r["exit"] = exitp
        r["bars_held"] = len(after) if res == "flat" else None
        if res == "flat":
            r["r"] = 0.0
        else:
            r["r"] = round((exitp - entry) / risk, 3) if r.get("side") == "long" \
                else round((entry - exitp) / risk, 3)
        stats["graded_now"] += 1

    save(rows)
    return {"total": len(rows), "open": sum(1 for x in rows if x.get("status") == "open"),
            "errors": errors[:10], **stats}


# ── статистика тиражей ──────────────────────────────────────────────────────
def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Уилсоновский интервал для доли: нормальное приближение при малых n врёт,
    а n здесь 5-40."""
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, centre - margin), min(1.0, centre + margin))


def stats() -> dict:
    rows = load()
    closed = [r for r in rows if r.get("status") in ("win", "loss")]
    out = {}
    for tier in sorted(TIERS):
        t = [r for r in closed if r.get("tier") == tier]
        wins = sum(1 for r in t if r["status"] == "win")
        n = len(t)
        lo, hi = wilson(wins, n)
        rs = [r.get("r") for r in t if isinstance(r.get("r"), (int, float))]
        eq = sum(rs) / len(rs) if rs else None
        # максимальная просадка по накопленному R в порядке записи
        equity = peak = dd = 0.0
        for r in sorted(t, key=lambda x: x.get("ts", "")):
            if isinstance(r.get("r"), (int, float)):
                equity += r["r"]
                peak = max(peak, equity)
                dd = max(dd, peak - equity)
        out[tier] = {
            "n_closed": n, "n_open": sum(1 for r in rows
                                         if r.get("tier") == tier and r.get("status") == "open"),
            "wins": wins, "losses": n - wins,
            "winrate": round(wins / n * 100, 1) if n else None,
            "ci_low": round(lo * 100, 1) if n else None,
            "ci_high": round(hi * 100, 1) if n else None,
            "expectancy_r": round(eq, 3) if eq is not None else None,
            "maxdd_r": round(dd, 2),
            "text": TIERS[tier],
        }
    per_sym = {}
    for r in closed:
        per_sym.setdefault(r["symbol"], []).append(r)
    out["_by_symbol"] = {
        s: {"n": len(v), "wins": sum(1 for x in v if x["status"] == "win"),
            "winrate": round(sum(1 for x in v if x["status"] == "win") / len(v) * 100, 1),
            "expectancy_r": round(sum(x.get("r", 0) for x in v) / len(v), 3)}
        for s, v in per_sym.items()
    }
    out["_meta"] = {"total": len(rows),
                    "open": sum(1 for r in rows if r.get("status") == "open"),
                    "invalid": sum(1 for r in rows if r.get("status") == "invalid"),
                    "graded_at": datetime.now(timezone.utc).isoformat()}
    return out


# ── вывод ───────────────────────────────────────────────────────────────────
def report_text(thesis: dict | None = None) -> str:
    """Компактный текст: читается с телефона в Telegram без вёрстки."""
    lines = []
    st = stats()
    meta = st.get("_meta", {})
    lines.append(f"СИГНАЛОВ всего {meta.get('total', 0)} | открытых {meta.get('open', 0)} "
                 f"| разобрано {meta.get('total', 0) - meta.get('open', 0) - meta.get('invalid', 0)}")
    lines.append("")
    for tier in ("A", "B", "C"):
        s = st.get(tier) or {}
        if not s.get("n_closed") and not s.get("n_open"):
            continue
        wr = f"{s['winrate']}%" if s.get("winrate") is not None else "нет данных"
        ci = (f"[{s['ci_low']}–{s['ci_high']}%]"
              if s.get("ci_low") is not None and s.get("n_closed") else "")
        ex = f"{s['expectancy_r']:+.2f}R" if s.get("expectancy_r") is not None else "—"
        lines.append(f"тираж {tier}: закрыто {s.get('n_closed', 0)} | WR {wr} {ci} | "
                     f"ожидание {ex} | просадка {s.get('maxdd_r', 0)}R")
        lines.append(f"   {TIERS[tier]}")
        lines.append("")
    if thesis:
        for row in (thesis.get("summary") or []):
            sym = row["symbol"]
            th = (thesis.get("symbols") or {}).get(sym, {})
            cls = classify(sym, th)
            lv = th.get("levels") or {}
            arrow = {"long": "▲", "short": "▼", "none": "•"}.get(cls["side"], "•")
            lines.append(f"{arrow} {sym} [{cls['tier']}] {lv.get('price')} "
                         f"| {cls['side']} | {cls['conviction']}/3 ТФ | "
                         f"зона {cls['dist_atr']} ATR")
            if cls["blocking"]:
                lines.append(f"   мешает: {cls['blocking'][0]}")
            ai = th.get("ai") or {}
            if ai.get("verdict"):
                lines.append(f"   ИИ: {ai['verdict']} "
                             f"({ai.get('conviction','?')}/5) — {str(ai.get('reason'))[:100]}")
            for h in (th.get("headlines") or [])[:1]:
                lines.append(f"   нов.: {h[:90]}")
    return "\n".join(lines)


if __name__ == "__main__":
    cmd = (sys.argv[1] if len(sys.argv) > 1 else "stats").lower()
    if cmd == "record":
        import thesis as th_mod
        t = th_mod.collect()
        a, kept = record(t)
        print(f"новых сигналов: {a} | уже в журнале: {kept} | всего записей: {len(load())}")
    elif cmd == "grade":
        r = grade()
        print(json.dumps(r, ensure_ascii=False, indent=1))
    elif cmd == "tg":
        import thesis as th_mod
        print(report_text(th_mod.collect()))
    else:
        s = stats()
        for tier in ("A", "B", "C", "D"):
            x = s.get(tier) or {}
            print(f"тираж {tier}: закрыто {x.get('n_closed',0)} (win {x.get('wins',0)}), "
                  f"открыто {x.get('n_open',0)} | WR {x.get('winrate')} "
                  f"CI[{x.get('ci_low')}–{x.get('ci_high')}] | exp {x.get('expectancy_r')}R "
                  f"| dd {x.get('maxdd_r')}R")
        print("\nпо символам:", json.dumps(s.get("_by_symbol"), ensure_ascii=False))
        print("мета:", json.dumps(s.get("_meta"), ensure_ascii=False))
