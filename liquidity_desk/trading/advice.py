"""advice.py — the trading monster: analysis + stats + memory + advice.

Usage:
  python advice.py                 # full scan, all symbols
  python advice.py --symbol XAUUSD
  python advice.py --no-mem        # skip mempalace lookups/writes
"""

import argparse
import hashlib
import json
import math
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from liquidity_desk.trading.strategy import SYMBOL_PARAMS, YAHOO_SYMBOLS, analyze_all, correlation_matrix
from liquidity_desk.trading.strategy import asian_range, in_kill_zone, m5_break_of_structure
from liquidity_desk.trading.trade_signal import fetch_news, news_for_symbol, news_bias

try:
    from liquidity_desk.data.econ_calendar import check_news_veto
except Exception:
    check_news_veto = None

HERE = Path(__file__).resolve().parents[2]
# Portable defaults: env first, then the conventional home layout. The old
# absolute Windows paths made every mempalace call dead outside that machine.
PALACE = Path(os.environ.get("MEMPALACE_PALACE", str(Path.home() / ".mempalace" / "palace")))
MEM_REPO = Path(os.environ.get("MEMPALACE_REPO", str(Path.home() / "Projects" / "mempalace-memory-system" / "mempalace")))
WING = "trading"
ROOM = "hall_advice"
ADVICE_DIR = HERE / "var" / "advices"
DISCLAIMER = (
    "DISCLAIMER: advice is a probability framework, not a guarantee. "
    "Risk 1-2% per trade, demo first, adapt or stop."
)


def mem_available() -> bool:
    try:
        if not PALACE.exists():
            return False
        sys.path.insert(0, str(MEM_REPO))
        import mempalace  # noqa: F401
        return True
    except Exception:
        return False


def mem_search(query: str, n: int = 4) -> list:
    try:
        if not mem_available():
            return []
        import mempalace.searcher as ms
        return ms.search(query, str(PALACE), wing=WING, n_results=n)
    except Exception:
        return []


def mem_write(text: str, room: str, source: str) -> bool:
    try:
        if not mem_available():
            return False
        import mempalace.palace as mp
        from mempalace.miner import add_drawer
        collection = mp.get_collection(str(PALACE))
        drawer_id = f"drawer_{WING}_{room}_{hashlib.sha256((source + text).encode()).hexdigest()[:24]}"
        metadata = {
            "wing": WING,
            "room": room,
            "source_file": source,
            "chunk_index": 0,
            "added_by": "trade_monster",
            "filed_at": datetime.now(timezone.utc).isoformat(),
        }
        collection.upsert(documents=[text], ids=[drawer_id], metadatas=[metadata])
        return True
    except Exception:
        return False


def load_backtest() -> dict:
    path = HERE / "reports" / "backtest_stats.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _load_journal_safe() -> list:
    """Битый/не-list journal.json не должен ронять dump_state в palace."""
    path = HERE / "var" / "journal.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def load_journal_stats() -> dict:
    path = HERE / "var" / "journal.json"
    if not path.exists():
        return {}
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    closed = [e for e in entries if isinstance(e, dict) and e.get("status") in ("win", "loss")]
    if not closed:
        return {"closed": 0}
    wins = sum(1 for e in closed if e["status"] == "win")
    r_total = sum(e.get("r", 0.0) for e in closed)
    win_rs = [e.get("r", 0.0) for e in closed if e["status"] == "win" and e.get("r", 0.0) > 0]
    loss_rs = [abs(e.get("r", 0.0)) for e in closed if e["status"] == "loss" and e.get("r", 0.0) < 0]
    avg_win = sum(win_rs) / len(win_rs) if win_rs else None
    avg_loss = sum(loss_rs) / len(loss_rs) if loss_rs else None
    return {
        "closed": len(closed),
        "wins": wins,
        "winrate": round(wins / len(closed) * 100, 1),
        "total_r": round(r_total, 2),
        "expectancy": round(r_total / len(closed), 3),
        "avg_win_r": round(avg_win, 3) if avg_win else None,
        "avg_loss_r": round(avg_loss, 3) if avg_loss else None,
        "rr": round(avg_win / avg_loss, 3) if avg_win and avg_loss else None,
    }


def confidence(bt: dict, jr: dict) -> tuple:
    score = 50.0
    reasons = []
    if bt and bt.get("trades_closed", 0) >= 10:
        wr, exp = bt.get("winrate", 0.0), bt.get("expectancy_r", 0.0)
        if wr >= 45 and exp > 0.2:
            score += 20
            reasons.append(f"backtest: {bt['trades_closed']} сделок, winrate {wr}%, ожидание {exp:+.2f}R")
        elif wr < 40:
            score -= 15
            if exp > 0:
                reasons.append(f"бэктест нестабильный: winrate {wr}% при ожидании {exp:+.2f}R "
                               f"(низкий WR, мало сделок)")
            else:
                reasons.append(f"бэктест отрицательный: winrate {wr}%, ожидание {exp:+.2f}R")
    else:
        score -= 10
        reasons.append("бэктеста мало/нет — гоняй backtest.py")
    if jr.get("closed", 0) >= 3:
        if jr.get("winrate", 0) >= 50 and jr.get("total_r", 0) > 0:
            score += 10
            reasons.append(f"реальные сделки: {jr['closed']}, winrate {jr['winrate']}%, {jr['total_r']:+.1f}R")
        elif jr.get("total_r", 0) < 0:
            score -= 15
            reasons.append(f"реальные сделки в минусе: {jr['total_r']:+.1f}R — ревизия")
    return max(0, min(95, score)), reasons


def entry_score(a: dict, bt: dict, jr: dict, news_bias_d: dict, zone_dist_pct: float) -> tuple:
    score, reasons = 0, []
    if zone_dist_pct is not None and zone_dist_pct <= 0.5:
        score += 30
        reasons.append(f"цена в зоне входа (дист {zone_dist_pct:.2f}%)")
    elif zone_dist_pct is not None and zone_dist_pct <= 2:
        score += 10
        reasons.append(f"цена близко к зоне ({zone_dist_pct:.2f}%)")
    else:
        dist_txt = f"{zone_dist_pct:.2f}%" if zone_dist_pct is not None else "n/a"
        reasons.append(f"цена далеко от зоны ({dist_txt})")
    if a.get("confluence"):
        score += 20
        reasons.append("confluence H1/H4")
    trends = [a.get("trend_d1"), a.get("trend_h4"), a.get("trend_h1")]
    aligned = len([t for t in trends if t == "bullish"]) == 3 or len([t for t in trends if t == "bearish"]) == 3
    if aligned:
        score += 20
        reasons.append("тренды D1+H4+H1 согласованы")
    elif len([t for t in trends if t == "bullish"]) >= 2 or len([t for t in trends if t == "bearish"]) >= 2:
        score += 10
        reasons.append("большинство ТФ в одну сторону")
    else:
        reasons.append("разнобой трендов по ТФ")
    if bt and bt.get("trades_closed", 0) >= 10:
        if bt.get("expectancy_r", 0) > 0:
            score += 10
            reasons.append(f"бэктест +{bt['expectancy_r']}R ожидание")
        else:
            score -= 15
            reasons.append(f"бэктест минус ({bt['expectancy_r']}R)")
    if jr and jr.get("closed", 0) >= 3:
        if jr.get("total_r", 0) > 0:
            score += 10
            reasons.append(f"журнал {jr['total_r']:+.1f}R")
        else:
            score -= 15
            reasons.append(f"журнал в минусе {jr['total_r']:+.1f}R")
    # Новости — через знак по инструменту, не через подстроку: один и тот же
    # заголовок помогает лонгу золота и мешает лонгу DAX. Направленный скор:
    # знак за направление входа — плюс, против — минус.
    sign = news_bias_d.get("asset_sign") or 0
    sig = a.get("signal")
    if sign and sig in ("buy", "sell"):
        if (sig == "buy") == (sign > 0):
            score += 10
            reasons.append(f"новости за вход: {news_bias_d['bias']}, знак {sign:+d} по {sig}")
        else:
            score -= 10
            reasons.append(f"новости против входа: {news_bias_d['bias']}, знак {sign:+d} по {sig}")
    tl_break = a.get("tline_break")
    if tl_break:
        if (a.get("signal") == "buy" and tl_break == "buy") or (a.get("signal") == "sell" and tl_break == "sell"):
            score += 15
            reasons.append(f"пробой трендовой линии подтверждает вход ({tl_break})")
        elif tl_break in ("buy", "sell"):
            score += 8
            reasons.append(f"пробой трендовой линии {tl_break.upper()} — контекст")
    score = max(0, min(100, score))
    if a.get("signal") not in ("buy", "sell"):
        label = "ЖДАТЬ"
    else:
        label = "СИЛЬНЫЙ ВХОД" if score >= 70 else "УМЕРЕННЫЙ ВХОД" if score >= 40 else "ЖДАТЬ"
    return score, label, reasons


def lot_size(balance: float, risk_pct: float, sl_dist: float, point_value_per_lot: float) -> float:
    risk_money = balance * risk_pct / 100
    if sl_dist <= 0 or point_value_per_lot <= 0:
        return 0.0
    return round(risk_money / (sl_dist * point_value_per_lot), 2)


# ── пирамида: правила зафиксированы 24.11.2026, ДО первой закрытой выборки ────
# Порядок здесь важнее содержимого: если уровни аддонов сочинить после того, как
# увидел исходы, любое сравнение «с аддонами / без» превращается в подгонку.
# Тот же принцип, что холдаут-скобка в events.py.
ADDON_MAX = 2          # два аддона: третий блок — это уже не пирамида, а сетка
ADDON_TRIGGER_R = 1.0  # тело добавляется при +1R, затем при +2R от первого входа
ADDON_HEADROOM_R = 0.5 # аддон ближе 0.5R к цели не ставится: толкать тело в TP незачем
ADDON_TAIL_MULT = 6.0  # максимальный gap-хвост при двух аддонах; для плана считается динамически


def addon_plan(entry: float, sl: float, tp: float, side: str,
               risk_pct: float, event_lock: bool = False) -> dict:
    """План пирамиды: цены аддонов и стоп каждого блока. Чистое вычисление.

    Каждый блок несёт то же расстояние R, что и первый вход, поэтому лот у всех
    блоков одинаковый и риск каждого блока = risk_pct. Пока новый блок не
    добавлен, старый закрыт стопом в безубыток — пиковый риск счёта остаётся
    risk_pct, а не 2x/3x. Цена этого спокойствия — хвост: гэп ниже исходного
    стопа забирает все блоки разом (1R+2R+3R = 6 исходных рисков), поэтому рядом
    с high-impact событием аддоны запрещены.

    Возвращает {} когда геометрии нет: не хватает уровня, расстояние до цели
    короче одного шага, сторона не совпадает с геометрией.
    """
    if (not all(isinstance(v, (int, float)) and math.isfinite(v) and v > 0
                 for v in (entry, sl, tp, risk_pct))):
        return {}
    if side not in ("long", "short"):
        return {}
    r = abs(entry - sl)
    if r <= 0:
        return {}
    if side == "long" and not (sl < entry < tp):
        return {}
    if side == "short" and not (tp < entry < sl):
        return {}
    sign = 1 if side == "long" else -1

    units = [{"n": 1, "price": round(entry, 6), "sl": round(sl, 6),
              "risk_pct": round(risk_pct, 2), "note": "первый вход"}]
    for k in range(1, ADDON_MAX + 1):
        trig = entry + sign * k * ADDON_TRIGGER_R * r
        # аддон имеет смысл, только до цели остаётся запас и следующий шаг влезет
        if abs(tp - trig) < ADDON_HEADROOM_R * r:
            break
        prev = entry + sign * (k - 1) * ADDON_TRIGGER_R * r if k > 1 else entry
        units.append({"n": k + 1, "price": round(trig, 6), "sl": round(prev, 6),
                      "risk_pct": round(risk_pct, 2),
                      "note": f"аддон {k}: стоп предыдущего блока уже в безубыток"})

    # Показываем исходный стоп отдельно от активного стопа на конце плана.
    # Без этого UI одновременно писал «стоп предыдущего блока в БЕ» и показывал
    # у него прежний стоп, т.е. визуально отменял собственное правило.
    units[0]["sl_initial"] = units[0]["sl"]
    units[0]["sl_active"] = round(entry, 6) if len(units) >= 2 else units[0]["sl"]
    if len(units) >= 2:
        units[1]["sl_initial"] = units[1]["sl"]
        units[1]["sl_active"] = (round(units[1]["price"], 6)
                                  if len(units) >= 3 else units[1]["sl"])
    if len(units) >= 3:
        units[2]["sl_initial"] = units[2]["sl"]
        units[2]["sl_active"] = units[2]["sl"]

    # Событие блокирует любые добавления: план должен описывать только первый
    # блок, поэтому tail тоже пересчитывается ниже именно по активным блокам.
    if event_lock:
        units = units[:1]

    # Худший gap-сценарий явно ограничен: цена одним скачком проходит все
    # trailing stops и исполняет каждый блок по исходному стопу. Потери блоков
    # составляют 1R, 2R, …, NR. Без add-on это 1R, с одним — 3R, с двумя — 6R.
    tail_r = len(units) * (len(units) + 1) / 2

    out = {
        "side": side, "r": round(r, 6), "units": units,
        "n_addons": len(units) - 1,
        "peak_risk_pct": round(risk_pct, 2),
        "tail_risk_r": round(tail_r, 2),
        "tail_risk_pct": round(risk_pct * tail_r, 2),
        "size_rule": "лот всех блоков одинаковый: расстояние до стопа = R у каждого",
        "blocked": (f"событие рядом: аддон запрещён (gap-хвост до исходного стопа {tail_r:g}R)"
                    if event_lock else None),
        "preregistered": "правила зафиксированы 24.11.2026 до первой выборки",
    }
    return out


def atr_risk_factor(sym: str, atr_now: float, *, update: bool = True) -> tuple:
    """Риск обратно-пропорционален волатильности против базлайна (EWMA).

    Возвращает (factor, base), где factor — множитель риска x0.5..x2.0, а
    base — базлайн ДО обновления. Обновление EWMA вынесено в update=False,
    чтобы один расчёт совета не двигал базлайн дважды.
    """
    path = HERE / "config" / "atr_baseline.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except Exception:
        data = {}
    base = data.get(sym)
    if not isinstance(base, (int, float)) or base <= 0:
        if update and isinstance(atr_now, (int, float)) and atr_now > 0:
            data[sym] = round(float(atr_now), 6)
            _atomic_write_json(path, data)
        return 1.0, None
    if not isinstance(atr_now, (int, float)) or atr_now <= 0:
        return 1.0, base
    factor = min(2.0, max(0.5, base / max(float(atr_now), 1e-9)))
    if update:
        data[sym] = round(base * 0.9 + float(atr_now) * 0.1, 6)
        _atomic_write_json(path, data)
    return factor, base


def _atomic_write_json(path: Path, data: dict) -> None:
    import tempfile
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".atr-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except Exception:
        pass


def session_label(now_utc=None, symbol: str = None) -> str:
    from liquidity_desk.core import sessions
    return sessions.session_label(now_utc, symbol)


def load_risk_guard() -> dict:
    path = HERE / "config" / "risk_guard.json"
    defaults = {"max_week_dd_r": -5.0, "corr_block": 0.7,
                "max_risk_pct": 2.0, "min_risk_pct": 0.5, "entry_score_min": 60,
                "max_concurrent": 2, "atr_pause_limit": 2.5}
    try:
        if path.exists():
            defaults.update(json.loads(path.read_text(encoding="utf-8")))
    except Exception:
        pass
    return defaults


def risk_guard(a: dict, journal: list, corr_pairs: dict,
               cfg: dict = None, atr_eval: dict = None) -> str:
    """Жёсткие правила вето. Возвращает причину блокировки или None.
    Вето сильнее любого скора: вход запрещён. Лимиты — risk_guard.json."""
    cfg = cfg or load_risk_guard()
    sym = a["symbol"]
    now = datetime.now(timezone.utc)
    week_ago = now - timedelta(days=7)
    closed_week = [e for e in journal if e.get("status") in ("win", "loss")
                   and e.get("closed", "") >= week_ago.isoformat()]
    week_r = sum(e.get("r", 0.0) for e in closed_week)
    if week_r <= cfg["max_week_dd_r"]:
        return (f"СТОП-ТОРГОВЛЯ: недельный DD {week_r:.1f}R за 7 дней "
                f"(лимит {cfg['max_week_dd_r']}R). Не открывать до понедельника.")
    if a.get("atr_h1"):
        if atr_eval is not None:
            base = atr_eval.get("base")
        else:
            _, base = atr_risk_factor(sym, a["atr_h1"])
        # factor — множитель риска (base/atr), поэтому спайк проверяем по
        # отношению atr/base, а не по factor: иначе вето не срабатывало.
        if base and float(a["atr_h1"]) / base >= cfg["atr_pause_limit"]:
            ratio = float(a["atr_h1"]) / base
            return (f"ВЕТО: волатильность x{ratio:.2f} базлайна "
                    f"(лимит x{cfg['atr_pause_limit']}) — рынок в разгоне, "
                    f"вход запрещён, ждать нормализации.")
    open_pos = [e for e in journal if e.get("status") == "open"]
    if len(open_pos) >= cfg["max_concurrent"]:
        return (f"ВЕТО: уже {len(open_pos)} открытых позиций "
                f"(лимит {cfg['max_concurrent']}) — не открывать новые, "
                f"пока не закроется хотя бы одна.")
    for p in open_pos:
        p_sym = p.get("symbol")
        if p_sym == sym:
            continue
        c = corr_pairs.get(f"{p_sym}/{sym}") or corr_pairs.get(f"{sym}/{p_sym}")
        if c is not None and abs(c) > cfg["corr_block"]:
            return (f"ВЕТО: открыта позиция {p_sym} (корр {c:.2f} > "
                    f"{cfg['corr_block']}) — не открывать {sym} одновременно "
                    f"(одна ставка на доллар).")
    return None


def _symbol_is_tradable(symbol: str) -> bool:
    """Holdout-gate: только проверенные символы получают торговый вердикт."""
    try:
        import liquidity_desk.core.trading_gates as trading_gates
        return bool(trading_gates.is_enabled(symbol))
    except Exception:
        return True  # без гейта — обратная совместимость


def build_advice(a: dict, bt_map: dict, jr_map: dict, news: list, use_mem: bool, balance: float = 1000.0,
                 journal: list = None, corr_pairs: dict = None) -> str:
    sym = a["symbol"]
    bt = next((s for s in bt_map.get("symbols", []) if s.get("symbol") == sym), None)
    jr = jr_map.get(sym, {})
    score, reasons = confidence(bt, jr)
    conf = ("ВЫСОКАЯ" if score >= 65 else "СРЕДНЯЯ" if score >= 45 else "НИЗКАЯ")
    nb = news_bias(news, sym)
    zones = []
    for key, side in (("liquidity_pool_below", "buy"), ("liquidity_pool_above", "sell"),
                      ("h4_support", "buy"), ("h4_resistance", "sell")):
        lvl = a.get(key)
        if lvl:
            zones.append((key, side, abs(a["last_price"] - lvl) / a["last_price"] * 100))
    zones.sort(key=lambda z: z[2])
    zone_dist = zones[0][2] if zones else None
    escore, elabel, ereasons = entry_score(a, bt, jr, nb, zone_dist)

    rg_cfg = load_risk_guard()
    atr_eval = None
    if a.get("atr_h1"):
        factor, base = atr_risk_factor(sym, a["atr_h1"])
        atr_eval = {"factor": factor, "base": base, "atr_now": a["atr_h1"]}
    veto = risk_guard(a, journal or [], corr_pairs or {}, rg_cfg, atr_eval=atr_eval)

    # ── Kill Zone: вне окон — штраф, в окне — бонус (единая таблица sessions.py) ──
    from liquidity_desk.core import sessions
    now_utc = datetime.now(timezone.utc)
    is_crypto = bool((a.get("params") or {}).get("crypto"))
    in_kz, kz_name = sessions.kill_zone(now_utc, sym)
    if is_crypto:
        ereasons.insert(0, "Крипта 24/7 — kill zone не применима (сессий нет)")
    elif not in_kz:
        escore = max(0, escore - 20)
        ereasons.insert(0, f"ВНЕ KILL ZONE (час UTC: {now_utc.hour}ч) — вероятность фейка выше")
    else:
        ereasons.insert(0, f"KILL ZONE активна: {sessions.kill_zone_label(kz_name)} — оптимальное время")

    # ── Экономический календарь: вето за 30 мин до high-impact (улучшение 3) ──
    calendar_veto = None
    if check_news_veto is not None:
        try:
            nv = check_news_veto(sym)
            if nv["veto"]:
                calendar_veto = nv["reason"]
        except Exception:
            pass
    if calendar_veto and not veto:
        veto = f"НОВОСТНОЕ ВЕТО: {calendar_veto}"

    signal = a["signal"]

    # ── Asian Range Bias: совпадение/противоречие (улучшение 4) ──
    ar = asian_range(YAHOO_SYMBOLS[sym])
    if is_crypto:
        ar = {"bias": "neutral"}
    if ar.get("bias") != "neutral":
        if ar["bias"] == signal:
            escore = min(100, escore + 10)
            ereasons.append(f"Asian Range байас совпадает: пробит {'HIGH' if ar['bias'] == 'sell' else 'LOW'} "
                            f"({ar['broken_level']:.3f}) → байас {ar['bias'].upper()}")
        elif signal not in ("neutral", "disabled"):
            escore = max(0, escore - 10)
            ereasons.append(f"Asian Range байас ПРОТИВ сигнала: пробит уровень {ar['broken_level']:.3f} "
                            f"указывает на {ar['bias'].upper()}, осторожно")

    # ── M5 Break of Structure: подтверждение входа (улучшение 2) ──
    bos = None
    if signal in ("buy", "sell") and not veto:
        zone_price = a.get("liquidity_pool_below") if signal == "buy" else a.get("liquidity_pool_above")
        bos = m5_break_of_structure(YAHOO_SYMBOLS[sym], signal, zone_price=zone_price)
        if bos.get("confirmed"):
            escore = min(100, escore + 15)
            ereasons.insert(0, f"M5 BOS подтверждён ({bos['detail']}): вход {bos['entry_price']}, "
                               f"SL {bos['sl_price']}, R/R ~{bos['r_ratio']}")
            a["m5_entry"] = bos["entry_price"]
            a["m5_sl"] = bos["sl_price"]
        else:
            ereasons.append(f"M5 BOS: нет подтверждения ({bos.get('detail', 'ждать пробоя структуры')})")

    signal = a["signal"]
    if signal == "disabled":
        import liquidity_desk.core.trading_gates as trading_gates
        reason = trading_gates.gate_reason(a["symbol"]) or "нет в SYMBOL_PARAMS"
        escore, elabel, ereasons = 0, "ИНСТРУМЕНТ ОТКЛЮЧЁН", [reason]
        verdict = f"НЕ ТОРГОВАТЬ: инструмент отключён гейтом ({reason}). Сигналы игнорировать."
    elif signal in ("buy", "sell") and not _symbol_is_tradable(a["symbol"]):
        import liquidity_desk.core.trading_gates as trading_gates
        reason = trading_gates.gate_reason(a["symbol"]) or "holdout не пройден"
        verdict = (f"НАБЛЮДЕНИЕ (не торговать): сигнал {signal.upper()} записан в архив "
                   f"для замера, но инструмент не прошёл holdout ({reason}).")
    elif signal == "buy":
        verdict = f"ДЕЙСТВИЕ: лонг от {a['liquidity_pool_below']} (зона buy-стопов), "
        verdict += f"SL {a['liquidity_pool_below']*0.995:.3f}, TP {a['nearest_resistance']}"
        if bos and bos.get("confirmed"):
            verdict += f" | M5 BOS подтверждён: вход {a['m5_entry']}, SL {a['m5_sl']}"
    elif signal == "sell":
        verdict = f"ДЕЙСТВИЕ: шорт от {a['liquidity_pool_above']} (зона sell-стопов), "
        verdict += f"SL {a['liquidity_pool_above']*1.005:.3f}, TP {a['nearest_support']}"
        if bos and bos.get("confirmed"):
            verdict += f" | M5 BOS подтверждён: вход {a['m5_entry']}, SL {a['m5_sl']}"
    elif signal == "wait":
        verdict = f"ОЖИДАНИЕ: цена у {a['liquidity_pool_below'] or a['liquidity_pool_above']} "
        verdict += "без подтверждения тренда H4 — не входить, следить за зоной"
    elif zones and zones[0][2] <= 0.5:
        zkey, zside, zdist = zones[0]
        verdict = (f"ЦЕНА В ЗОНЕ {zkey.upper()} = {a[zkey]} (дист {zdist:.2f}%, "
                   f"{'покупка' if zside == 'buy' else 'продажа'}). Не открывать без подтверждения — "
                   f"ждать разворот/пробой по структуре, sentinel даст алерт")
    else:
        verdict = "НЕТ ВХОДА: цена в середине диапазона, далеко от зон ликвидности. "
        verdict += f"Ждать подход к {a['liquidity_pool_below']} (лонг) или {a['liquidity_pool_above']} (шорт)"
    if veto:
        verdict = f"ВЕТО: {veto}"
        if signal not in ("neutral", "disabled"):
            signal_orig = signal
            signal = "neutral"
    elif signal in ("buy", "sell") and escore < rg_cfg["entry_score_min"]:
        verdict = f"НЕ ВХОДИТЬ: сигнал {signal.upper()}, но скор {escore} < {rg_cfg['entry_score_min']}. "
        verdict += "Снайпер ждёт идеальный выстрел — пропуск сделки лучше убытка."

    if signal == "disabled":
        elabel = "ИНСТРУМЕНТ ОТКЛЮЧЁН"
    elif veto:
        elabel = "НЕ ВХОДИТЬ"
    elif signal in ("buy", "sell") and not _symbol_is_tradable(sym):
        elabel = "НАБЛЮДЕНИЕ"
    elif signal not in ("buy", "sell"):
        elabel = "ЖДАТЬ"
    elif escore < rg_cfg["entry_score_min"]:
        elabel = "НЕ ВХОДИТЬ"
    elif escore >= 70 and score >= 45:
        elabel = "СИЛЬНЫЙ ВХОД"
    elif escore >= 40:
        elabel = "УМЕРЕННЫЙ ВХОД"
    else:
        elabel = "ЖДАТЬ"

    lines = [f"# ADVICE {sym} — {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}", ""]
    lines += [
        f"- Цена: {a['last_price']} | Тренды D1 {a['trend_d1']} / H4 {a['trend_h4']} / H1 {a['trend_h1']} / W1 {a.get('trend_w1', 'n/a')}, confluence={a['confluence']}",
        f"- Сигнал: {signal.upper()}",
        f"- **ВХОД-СКОР: {escore}/100 — {elabel}**",
        f"- Уверенность: {conf} ({score}/100)",
        f"- {verdict}",
    ]
    kz_text = ("n/a (крипта 24/7)" if is_crypto else
               f"{kz_name.upper()} — {sessions.kill_zone_label(kz_name)}" if in_kz
               else "ВНЕ KILL ZONE")
    lines.append(f"- Kill Zone: {kz_text}")
    try:
        from liquidity_desk.research.m5_sniper import check as m5_check
        m5 = m5_check(YAHOO_SYMBOLS[sym], sym, a.get("params") or {}, cfg={"dedup_h": 0},
                      d1_trend=a["trend_d1"], h4_trend=a.get("trend_h4"))
        if m5:
            m5_tag = f"[KZ: {m5['kz_name']}]" if m5["kz_name"] else ("[24/7]" if m5["is_crypto"] else "[вне KZ]")
            m5_h4 = ("[H4 OK]" if m5["h4_ok"] else
                     "[H4 ПРОТИВ]" if m5["h4_ok"] is False else "[H4 n/a]")
            lines.append(f"- **M5 СНАЙПЕР {m5_tag} {m5_h4}: {m5['dir'].upper()} @ {m5['entry']} "
                         f"SL {m5['sl']} TP {m5['tp']} RR {m5['rr']}**")
        else:
            lines.append("- M5 снайпер: НЕТ активного входа (жду свежий BOS в направлении D1-тренда)")
    except Exception:
        pass
    if ar.get("high") and ar.get("low"):
        lines.append(f"- Asian Range: {ar['low']:.3f}–{ar['high']:.3f} ({ar['range_pct']}%) | байас: {ar['bias'].upper()}")
    if calendar_veto:
        lines.append(f"- Календарь: ВЕТО — {calendar_veto}")
    if zones:
        lines.append("- Ближайшие зоны:")
        for key, side, dist in zones[:3]:
            lines.append(f"  - {key} = {a[key]} ({'покупка' if side == 'buy' else 'продажа'}-зона, дист {dist:.2f}%)")
    if a.get("atr_h1"):
        lines.append(f"- Волатильность H1 ATR: {a['atr_h1']} (для расчёта SL под разгон)")
    if a.get("rsi_h1") is not None:
        rsi_val = a["rsi_h1"]
        mr = "перекупленность (контекст шорта/фиксации)" if rsi_val >= 70 else \
             "перепроданность (контекст лонга/отскока)" if rsi_val <= 30 else \
             "нейтрально"
        eq_dist = abs(a["last_price"] - a["equilibrium"]) / a["last_price"] * 100 if a.get("equilibrium") else None
        mr_line = f"- Mean-reversion: RSI H1 = {rsi_val} ({mr})"
        if eq_dist is not None:
            mr_line += f" | равновесие D1 {a['equilibrium']} (дист {eq_dist:.2f}%)"
        lines.append(mr_line)
    if a.get("fib"):
        fib_line = ", ".join(f"{k}: {v}" for k, v in a["fib"].items())
        swing = a.get("fib_swing", {})
        lines.append(f"- Фибо (свинг {swing.get('high')}/{swing.get('low')}): {fib_line}")
    tl_parts = []
    if a.get("tline_support"):
        tl_parts.append(f"поддержка {a['tline_support']}")
    if a.get("tline_resistance"):
        tl_parts.append(f"сопротивление {a['tline_resistance']}")
    if a.get("tline_break"):
        tl_parts.append(f"ПРОБОЙ {a['tline_break'].upper()} на {a['tline_break_value']}")
    if tl_parts:
        lines.append(f"- Трендовые линии (H4): {', '.join(tl_parts)}")
    if a.get("mtf_levels"):
        lines.append("- Уровни по таймфреймам (ближайшие к цене):")
        label = {"intraday": "интрадей (M5+H1)", "m15": "M15", "h1": "H1",
                 "h4": "H4", "d1": "D1", "global": "глобально (W1)"}
        for group, lvls in a["mtf_levels"].items():
            if not lvls:
                continue
            dists = [f"{lvl} ({abs(lvl - a['last_price']) / a['last_price'] * 100:.2f}%)" for lvl in lvls[:3]]
            lines.append(f"  - {label.get(group, group)}: {', '.join(dists)}")
    lines.append(f"- Сессия: {session_label(now_utc, sym)}")
    if a.get("params"):
        p = a["params"]
        lines.append(f"- Параметры стратегии (множители, не проценты): зона ×{p['zone']:.3f} "
                     f"| SL ×{p['sl_buf']:.3f} | TP ×{p['tp_buf']:.3f} | удержание {p['hold']} дней "
                     f"| фильтр тренда {p['filter'].upper()}")
    lines.append("- Факторы скора:")
    for r in ereasons:
        lines.append(f"  - {r}")
    risk_pct, risk_note = 1.0, None
    if atr_eval and atr_eval.get("base"):
        factor, base = atr_eval["factor"], atr_eval["base"]
        risk_pct = min(rg_cfg["max_risk_pct"], max(rg_cfg["min_risk_pct"], risk_pct * factor))
        risk_note = f"волатильность {'выше' if factor < 1 else 'ниже'} базлайна (x{factor:.2f})"
    # E5: quarter-Kelly from measured journal once there is a real sample.
    import liquidity_desk.core.sizing as sizing
    if jr.get("closed", 0) >= 10 and jr.get("rr"):
        kelly = sizing.kelly_risk_pct(jr.get("winrate"), jr["rr"])
        if kelly <= 0:
            risk_pct = 0.0
            risk_note = "Kelly 1/4 = 0%: измеренный журнал без положительного эджа"
        else:
            risk_pct = min(risk_pct, kelly) if risk_pct > 0 else kelly
            note = f"Kelly 1/4 {kelly:.2f}% (cap {rg_cfg['max_risk_pct']}%)"
            risk_note = note + (f" | {risk_note}" if risk_note else "")
    sl_dist = 0.0
    if signal == "buy" and a.get("liquidity_pool_below"):
        sl_dist = abs(a["last_price"] - a["liquidity_pool_below"])
    elif signal == "sell" and a.get("liquidity_pool_above"):
        sl_dist = abs(a["liquidity_pool_above"] - a["last_price"])
    if sl_dist > 0 and risk_pct <= 0:
        lines.append(f"- Лот при балансе {balance:.0f}$: 0 (риск 0% — {risk_note})")
    elif sl_dist > 0:
        lines.append(f"- Лот при балансе {balance:.0f}$ и риске {risk_pct:.1f}%: "
                     f"~{lot_size(balance, risk_pct, sl_dist, 10.0)} "
                     f"(оценка, проверь спецификацию у брокера)"
                     + (f" | риск {risk_note}" if risk_note else ""))
    lines.append("- Структура:")
    lines.append(f"  - Ликвидность: выше {a['liquidity_pool_above']} (sell-стопы), ниже {a['liquidity_pool_below']} (buy-стопы)")
    lines.append(f"  - Равновесие D1: {a['equilibrium']} | H4: поддержка {a['h4_support']}, сопротивление {a['h4_resistance']}")
    lines.append(f"  - H1 EMA200: {a['h1_ema200']} | H4 EMA50: {a['h4_ema50']}")
    if reasons:
        lines.append("- База уверенности:")
        for r in reasons:
            lines.append(f"  - {r}")
    if jr.get("closed"):
        lines.append(f"- Журнал {sym}: {jr['closed']} сделок, winrate {jr['winrate']}%, {jr['total_r']:+.1f}R")
    else:
        lines.append(f"- Журнал {sym}: пуст — записывай сделки (journal.py add)")
    sym_news = news_for_symbol(news, sym)
    lines.append(f"- Новости: {nb['bias']} · знак {nb['asset_sign']:+d} · заголовков {nb['n_items']}")
    if sym_news:
        lines.append("- Новости:")
        for n in sym_news:
            lines.append(f"  - [{n['feed']}] {n['title']}")
    lines.append("- Дисциплина:")
    lines.append("  - СЕЙФ: при +15-20 пунктов закрыть 50%, SL в безубыток для остатка")
    lines.append("  - Правило дня: не открывать новые сделки после +40 пунктов прибыли")
    if use_mem:
        past = mem_search(f"{sym} advice", 3)
        if past:
            lines.append("- Память (прошлые советы/сделки):")
            for item in past:
                doc = getattr(item, "document", None) or item.get("document", "")
                lines.append(f"  - {str(doc)[:200]}")
    lines += ["", DISCLAIMER, ""]
    return "\n".join(lines)


def dump_state(analysis: list) -> bool:
    """Full state snapshot -> palace wing 'trading' (hall_events)."""
    try:
        if not PALACE.exists():
            return False
        sys.path.insert(0, str(MEM_REPO))
        import mempalace.palace as mp
        from mempalace.miner import add_drawer
        collection = mp.get_collection(str(PALACE))
        now = datetime.now(timezone.utc).isoformat()
        data = {
            "generated": now,
            "analysis": analysis,
            "backtest": json.loads((HERE / "reports" / "backtest_stats.json").read_text(encoding="utf-8")) if (HERE / "reports" / "backtest_stats.json").exists() else {},
            "journal": _load_journal_safe(),
        }
        text = json.dumps(data, ensure_ascii=False, indent=2)
        drawer_id = f"drawer_trading_state_{hashlib.sha256(now.encode()).hexdigest()[:16]}"
        collection.upsert(
            documents=[text],
            ids=[drawer_id],
            metadatas=[{
                "wing": "trading",
                "room": "hall_events",
                "source_file": "full_state_dump",
                "chunk_index": 0,
                "added_by": "trade_monster",
                "filed_at": now,
            }],
        )
        return True
    except Exception:
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Trading monster: analysis + stats + memory + advice")
    parser.add_argument("--symbol", default="ALL")
    parser.add_argument("--no-mem", action="store_true")
    parser.add_argument("--balance", type=float, default=1000.0, help="account balance for lot sizing")
    args = parser.parse_args()

    import liquidity_desk.core.analysis_context as ac
    ctx = ac.AnalysisContext.build(force=True)
    import liquidity_desk.llm.assistant_forecast as assistant_forecast
    assistant_forecast.record_for_context(ctx, entrypoint="advice")
    analysis, errors = [], []
    for sym in ([args.symbol] if args.symbol != "ALL" else list(ctx.symbols)):
        rows = ctx.analysis_for(sym)
        if rows:
            analysis.extend(rows)
        else:
            errors.append(f"{sym}: нет анализа в общем контексте")
    if not analysis:
        print("No analysis produced:", "; ".join(errors) or "unknown")
        return 1

    bt_map = load_backtest()
    journal = json.loads((HERE / "var" / "journal.json").read_text(encoding="utf-8")) if (HERE / "var" / "journal.json").exists() else []
    jr_map = {}
    for e in journal:
        if isinstance(e, dict) and e.get("status") in ("win", "loss"):
            jr_map.setdefault(e["symbol"], []).append(e)
    jr_stats = {
        sym: {
            "closed": len(lst),
            "wins": sum(1 for x in lst if x["status"] == "win"),
            "winrate": round(sum(1 for x in lst if x["status"] == "win") / len(lst) * 100, 1),
            "total_r": round(sum(x.get("r", 0.0) for x in lst), 2),
        }
        for sym, lst in jr_map.items()
    }

    news = fetch_news()
    corr = correlation_matrix()
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M")
    ADVICE_DIR.mkdir(exist_ok=True)
    for a in analysis:
        if a["signal"] == "disabled":
            print(f"SKIP {a['symbol']}: инструмент отключён — совет не пишем")
            continue
        use_mem = not args.no_mem
        report = build_advice(a, bt_map, jr_stats, news, use_mem, args.balance,
                              journal=journal, corr_pairs=corr)
        linked = [pair for pair, c in corr.items() if a["symbol"] in pair.split("/") and abs(c) >= 0.6]
        if linked:
            report = report.replace(
                "- Дисциплина:",
                f"- Корреляция: {', '.join(f'{p} {c:.2f}' for p, c in corr.items() if a['symbol'] in p.split('/'))} "
                f"— не открывай связанные инструменты одновременно\n- Дисциплина:",
            )
        print(report)
        path = ADVICE_DIR / f"advice_{a['symbol']}_{ts}.md"
        try:
            from liquidity_desk.research.chart import render as chart_render
            chart_path = chart_render(a["symbol"])
            if chart_path:
                report = report.replace(
                    DISCLAIMER,
                    f"[Скрин с уровнями: {chart_path}]\n\n{DISCLAIMER}",
                )
        except Exception:
            pass
        path.write_text(report, encoding="utf-8")
        if use_mem:
            ok = mem_write(report, ROOM, f"advice_{a['symbol']}_{ts}")
            print(f"[mem] saved to palace: {'yes' if ok else 'no'}")
        print("Saved:", path)

    snapshots_dir = HERE / "var" / "snapshots"
    snapshots_dir.mkdir(exist_ok=True)
    snapshot = {
        "generated": ts,
        "data_as_of": datetime.now(timezone.utc).isoformat(),
        "analysis": [
            {
                "symbol": a["symbol"],
                "last_price": a["last_price"],
                "signal": a["signal"],
                "trend_h1": a["trend_h1"],
                "trend_h4": a["trend_h4"],
                "confluence": a["confluence"],
                "liquidity_pool_below": a["liquidity_pool_below"],
                "liquidity_pool_above": a["liquidity_pool_above"],
                "nearest_support": a["nearest_support"],
                "nearest_resistance": a["nearest_resistance"],
                "equilibrium": a["equilibrium"],
                "h4_support": a["h4_support"],
                "h4_resistance": a["h4_resistance"],
            }
            for a in analysis
        ],
    }
    (snapshots_dir / f"market_{ts}.json").write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    write_market_now(analysis, snapshot)
    if not args.no_mem:
        ok = dump_state(analysis)
        print(f"[mem] full state dump to palace: {'yes' if ok else 'no'}")
    if errors:
        print("ERRORS:", "; ".join(errors))
    return 0


def write_market_now(analysis: list, snapshot: dict) -> None:
    lines = [
        "# MARKET NOW — единый сводный отчёт",
        "",
        f"Сгенерирован: {snapshot['generated']} UTC | данные: {snapshot['data_as_of']}",
        "",
        "## ВЕРДИКТ: куда открываться прямо сейчас",
        "",
    ]
    for a in analysis:
        sym = a["symbol"]
        if a["signal"] == "buy":
            verdict = f"ЛОНГ от {a['liquidity_pool_below']} (SL под ним, TP {a['nearest_resistance']})"
        elif a["signal"] == "sell":
            verdict = f"ШОРТ от {a['liquidity_pool_above']} (SL над ним, TP {a['nearest_support']})"
        elif a["signal"] == "wait":
            verdict = f"ЖДАТЬ: цена у зоны {a['liquidity_pool_below'] or a['liquidity_pool_above']}, но тренд H4 не подтверждает"
        else:
            verdict = "НЕТ ВХОДА: цена в середине диапазона. Лонг-зона {0}, шорт-зона {1}".format(
                a["liquidity_pool_below"], a["liquidity_pool_above"])
        lines.append(f"- **{sym}** ({a['last_price']}): {verdict}")
    lines.append("")
    lines.append("## Детали")
    lines.append("")
    for a in analysis:
        lines += [
            f"### {a['symbol']} — {a['last_price']}",
            f"- Сигнал: {str(a.get('signal', 'neutral')).upper()} | H1 {a.get('trend_h1')}, H4 {a.get('trend_h4')}, confluence={a.get('confluence', False)}",
            f"- Пул ниже (лонг-зона): {a['liquidity_pool_below']} | Пул выше (шорт-зона): {a['liquidity_pool_above']}",
            f"- Поддержка: {a['nearest_support']} | Сопротивление: {a['nearest_resistance']} | Равновесие: {a['equilibrium']}",
            f"- H4: поддержка {a['h4_support']}, сопротивление {a['h4_resistance']}",
            f"- Фибо: {a['fib']}" if a.get("fib") else "-",
            "",
        ]
    lines.append(DISCLAIMER)
    (HERE / "var" / "market_now.md").write_text("\n".join(lines), encoding="utf-8")
    print("Saved:", HERE / "var" / "market_now.md")


if __name__ == "__main__":
    sys.exit(main())
