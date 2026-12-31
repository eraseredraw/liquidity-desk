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

HERE = Path(__file__).resolve().parents[2]
LOG_FILE = HERE / "var" / "signals_log.json"

# ── конвенция отображения тиражей (не влияет на вход/SL/TP) ─────────────────
TIER_PROX_ATR = 1.0   # зона в пределах 1 ATR от цены => вход «рядом»
TIER_MIN_CONV = 2     # минимум согласных старших ТФ для тиража A
_FETCH_OVERRIDE = None  # тесты подменяют источник свечей; в бою всегда None
CONTEXT_MIN_N = 10        # меньше закрытых в ячейке — срез не измерим, только копим
CONTEXT_VOLUME_HIGH = 1.5  # «объёмный» бар: z против средних 20 D1 (конвенция отчёта, не вход)
EVENT_BEFORE_MIN = 240     # сигнал в пределах 4 ч до события — событийный сетап
EVENT_AFTER_MIN = 180      # сигнал в пределах 3 ч после события — «цифра вышла»
SETUP_EVENT = "event"      # P2.3: отдельный тираж для сигналов в окне события
SETUP_BASE = "base"        # обычный сигнал вне окна события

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


def _finite_number(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)))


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
    override = None
    try:
        import liquidity_desk.core.trading_gates as trading_gates
        override = trading_gates.holdout_override(sym)
    except Exception:
        pass
    if override is not None and not ok:
        # Решение владельца не подделывает backtest_grid.json: источник данных
        # остаётся holdout_ok=false, но блокировка тиража снимается честно.
        ok = True
    veto = bool(tm.get("veto"))
    kz = bool(tm.get("kill_zone"))

    # Дистанция до ЗОНЫ ПО НАПРАВЛЕНИЮ, в ATR. Раньше брался минимум до любой
    # из двух зон: при bearish-сценарии цена могла стоять прямо на нижнем
    # liquidity_buy, получить dist=0 и тираж B, хотя короткая зона сверху была
    # за 12 ATR. Это превращало встречный пул в ложный кандидат на вход.
    dist_atr = None
    planned_side = ("long" if sig == "buy" else "short" if sig == "sell"
                    else d.get("direction"))
    target_zone = "zone_below" if planned_side == "long" else \
                  "zone_above" if planned_side == "short" else None
    lvl = lv.get(target_zone) if target_zone else None
    if isinstance(lvl, (int, float)) and isinstance(lv.get("price"), (int, float)) \
            and isinstance(atr, (int, float)) and atr > 0:
        dist_atr = abs(lvl - lv["price"]) / atr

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
def geometry_from_zone(sym: str, side: str, lv: dict,
                       dist_atr: float | None = None) -> dict:
    """Вход, стоп и цель для сетапа, в котором движок молчит.

    Строится только когда зона близка (dist_atr <= TIER_PROX_ATR). Это не новый
    порог: тираж B определяется ровно как dist_atr <= 1.0, так что правило
    совпадает с определением тиража. Для C точки входа нет по построению — зона
    лежит в 3-4 ATR, и геометрия из неё даёт RR 20-60, что выглядит сигналом,
    а является арифметическим артефактом. Измерять WR у такого нечего, и честный
    ответ — «не измеримо», а не «ошибка разбора».

    Проверено на живом срезе 24.11.2026: XAUUSD (dist_atr 3.75) дал бы
    entry 4072.1 / sl 4100.8 / tp 3465.3 при цене 3557 — RR 21.1; BTCUSD
    (зона 81179 против цены 60001) дал бы RR 64.6. Оба отброшены как близкие
    к нулю по смыслу, а не как неполные по формату.

    Тиражи B и C по определению не имеют движковых SL/TP: движок ждёт, пока цена
    войдёт в зону, а запись делается, пока она к ней только подошла. Без геометрии
    такие записи не разбирать никогда — и статистика по B/C не появилась бы ни разу,
    что обнуляло весь смысл журнала.

    Формулы берутся дословно из strategy_signal.signal_from_features (строки 52-57):
    buy  -> sl = zone_lvl * sl_buf, tp = nearest_above * tp_buf
    sell -> sl = zone_lvl / sl_buf, tp = nearest_below / tp_buf
    Никаких новых коэффициентов здесь нет; меняется только то, что zone_lvl берётся
    из границы зоны, а не из подтверждения триггера. Происхождение помечается,
    чтобы наблюдение не выдавалось за сигнал: geometry_source = "zone".
    """
    if dist_atr is None or dist_atr > TIER_PROX_ATR:
        return {}
    from liquidity_desk.trading.strategy import SYMBOL_PARAMS
    prm = SYMBOL_PARAMS.get(sym) or {}
    sl_buf, tp_buf = prm.get("sl_buf"), prm.get("tp_buf")
    if not (sl_buf and tp_buf):
        return {}
    zb, za = lv.get("zone_below"), lv.get("zone_above")
    sup, res = lv.get("support"), lv.get("resistance")
    out = {}
    if side == "long":
        lvl = zb if zb is not None else sup
        if lvl is None:
            return {}
        out["entry"] = lvl
        out["sl"] = lvl * sl_buf
        near = res if (res is not None and res > lvl) else za
        out["tp"] = near * tp_buf if near is not None else lvl * (2 - sl_buf)
    else:
        lvl = za if za is not None else res
        if lvl is None:
            return {}
        out["entry"] = lvl
        out["sl"] = lvl / sl_buf
        near = sup if (sup is not None and sup < lvl) else zb
        out["tp"] = near / tp_buf if near is not None else lvl * (2 - sl_buf)
    # геометрия обязана быть возможной, иначе она мусор: для long sl<entry<tp,
    # для short tp<entry<sl. Порог защиты тот же, что в grade().
    if side == "long" and not (out["sl"] < out["entry"] < out["tp"]):
        return {}
    if side == "short" and not (out["tp"] < out["entry"] < out["sl"]):
        return {}
    return {k: round(v, 6) for k, v in out.items()}


def record(thesis: dict) -> tuple[int, int, list]:
    """Добавить новые сигналы. -> (добавлено, уже было, список добавленных id).

    Список возвращается наружу, потому что кнопка «записать» на карточке GBPJPY
    записывает весь срез: без фактического перечня сообщение «GBPJPY: добавлено
    1» врало — добавлялся, например, GBPUSD. Измерено 24.11.2026 по скриншоту.
    """
    rows = load()
    seen = {r.get("id") for r in rows}
    added, added_ids = 0, []
    now = datetime.now(timezone.utc).isoformat()
    for sym, th in (thesis.get("symbols") or {}).items():
        if not th.get("ok"):
            continue
        cls = classify(sym, th)
        if cls["tier"] == "D" or cls["side"] == "none":
            continue
        lv = th.get("levels") or {}
        eng = {"entry": lv.get("entry"), "sl": lv.get("sl"), "tp": lv.get("tp")}
        if eng["entry"] and eng["sl"] and eng["tp"]:
            geo, geo_src = eng, "engine"
        else:
            geo, geo_src = geometry_from_zone(sym, cls["side"], lv,
                                              cls.get("dist_atr")), "zone"
        # сколько блоков позволяла геометрия в момент записи: ось пирамиды.
        # Число берётся из addon_plan и больше не пересчитывается. Сколько
        # блоков человек добавил НА САМОМ ДЕЛЕ — отдельный факт, его надо
        # вводить руками (см. TASKS): планировать и исполнять — разные вещи,
        # и смешивать их в одной оси нельзя.
        try:
            from liquidity_desk.trading.advice import addon_plan as _addon_plan
            _p = _addon_plan(geo.get("entry"), geo.get("sl"), geo.get("tp"),
                             cls["side"], risk_pct=1.0,
                             event_lock=bool((th.get("timing") or {}).get("veto")))
            addons_allowed = _p.get("n_addons") if _p else None
        except Exception:
            addons_allowed = None   # None, а не 0: «не посчиталось» не равно «нельзя»

        event_ctx = th.get("event") or {}
        upcoming = event_ctx.get("event") or {}
        past = event_ctx.get("past") or {}
        before_mins = (upcoming.get("mins_until")
                       if isinstance(upcoming.get("mins_until"), (int, float)) else None)
        after_mins = (-past["mins_since"]
                      if isinstance(past.get("mins_since"), (int, float)) else None)
        # Совместимость для старых consumers: при наличии будущего сохраняем
        # его в legacy-поле, отдельные signed поля больше не теряют второй край.
        event_title = upcoming.get("title") or past.get("title") or None
        event_mins = before_mins if before_mins is not None else after_mins
        # P2.3: setups — отдельный слой маркировки. Сигнал в окне события
        # (до EVENT_BEFORE_MIN / после -EVENT_AFTER_MIN) получает setup=event;
        # остальные — base. Фиксируется ДО исхода и не пересчитывается.
        in_event_window = ((before_mins is not None and before_mins <= EVENT_BEFORE_MIN)
                           or (after_mins is not None and after_mins >= -EVENT_AFTER_MIN))
        setup = SETUP_EVENT if in_event_window else SETUP_BASE

        rec = {
            "id": _slug({"symbol": sym, "side": cls["side"],
                         "bar_date": str(datetime.now(timezone.utc).date())}),
            "ts": now,
            "symbol": sym,
            "side": cls["side"],
            "tier": cls["tier"],
            "setup": setup,  # P2.3: event | base — замеряется отдельно в stats()
            "tradable": bool(th.get("tradable", True)),  # observe-mode label
            "blocking": cls["blocking"],
            "dist_atr": cls["dist_atr"],
            "conviction": cls["conviction"],
            "holdout_ok": cls["holdout_ok"],
            "entry": geo.get("entry") or lv.get("price"),
            "price_at_signal": lv.get("price"),
            "sl": geo.get("sl"),
            "tp": geo.get("tp"),
            # происхождение геометрии обязательно наружу: наблюдение по зоне и
            # подтверждённый движком вход — разные вещи, и смешивать их в одной
            # статистике значит мерить несуществующий тираж
            "geometry_source": geo_src,
            "rr": None if not (geo.get("sl") and geo.get("tp") and geo.get("entry"))
                  else round(abs(geo["tp"] - geo["entry"]) /
                             max(abs(geo["entry"] - geo["sl"]), 1e-9), 2),
            "engine_signal": lv.get("engine_signal"),
            "ai_verdict": ((th.get("ai") or {}).get("verdict")),
            # ── снимок контекста на момент сигнала ──
            # Задним числом не пересчитывается: сравнивать потом «выигравшие A»
            # с «проигравшими A» можно только по тому, что зафиксировано ДО
            # исхода, иначе оттачивание системы превращается в подгонку.
            "ctx": {
                "trends": {k: (th.get("direction") or {}).get("trends", {}).get(k)
                           for k in ("trend_w1", "trend_d1", "trend_h4", "trend_h1")},
                "rsi_h1": lv.get("rsi_h1"),
                "volume_z_d1": lv.get("volume_z_d1"),
                "tline_break": lv.get("tline_break"),
                # событие: предстоящее в момент сигнала (сигнал перед CPI и
                # сигнал в тихий день — разные сущности для статистики)
                "event": event_title,
                # положительное = минут ДО ближайшего события; отрицательное =
                # минут ПОСЛЕ ближайшего прошедшего. Так event_after достижим,
                # а запись остаётся замороженным снимком момента сигнала.
                "event_mins": event_mins,
                "event_before_mins": before_mins,
                "event_after_mins": after_mins,
                "event_before_title": upcoming.get("title"),
                "event_after_title": past.get("title"),
                "event_mult": event_ctx.get("mult"),
                "event_mult_source": event_ctx.get("mult_source"),
                "calendar_status": event_ctx.get("calendar_status"),
                "calendar_stale": bool(event_ctx.get("calendar_stale")),
                "addons_allowed": addons_allowed,
            },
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
        added_ids.append(f"{sym} {cls['tier']} {cls['side']}")
    save(rows)
    # len(rows) - added = сколько было до записи (дедуп + чужие символы);
    # added_ids наружу — веб-хендлер распаковывает ровно эти три значения
    return added, len(rows) - added, added_ids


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
    opens = [r for r in rows if isinstance(r, dict) and r.get("status") == "open"]
    if not opens:
        return {"total": len(rows), "open": 0, "graded_now": 0, "still_open": 0,
                "errors": []}

    from liquidity_desk.trading.strategy import YAHOO_SYMBOLS
    # Источник свечей выбирается там же, где у тезиса: жёсткий вызов
    # fetch_candles_yahoo делал разбор исходов невозможным, пока Yahoo под баном,
    # и выглядело это как «сигналы не закрываются», хотя закрыться они могли.
    # _FETCH_OVERRIDE — точка для тестов: журнал обязан разбираться без сети.
    if _FETCH_OVERRIDE is not None:
        fetcher = _FETCH_OVERRIDE
    else:
        try:
            import liquidity_desk.data.thesis as th_mod
            fetcher, _label, _w, _fid = th_mod.pick_source()
        except Exception:
            from liquidity_desk.trading.strategy import fetch_candles_yahoo as fetcher
    cache, errors = {}, []
    stats = {"graded_now": 0, "still_open": 0}

    for r in opens:
        sym = r.get("symbol")
        y = YAHOO_SYMBOLS.get(sym)
        if not y:
            errors.append(f"{sym}: нет маппинга в YAHOO_SYMBOLS")
            continue
        rid = r.get("id") or f"{sym}:{r.get('ts', '?')}"
        entry = r.get("entry")
        sl, tp = r.get("sl"), r.get("tp")
        if not all(_finite_number(v) and v > 0 for v in (entry, sl, tp)):
            # тираж C без движкового входа зоны в нескольких ATR геометрии не
            # имеет по построению; помечаем как не измеримое, а не как битое,
            # иначе журнал выглядит сломанным там, где он честно пуст
            if r.get("tier") == "C" and r.get("geometry_source") != "engine":
                r["status"] = "not_measurable"
                r["note"] = "тираж C: зона далеко, точки входа нет"
                continue
            errors.append(f"{rid}: неполная геометрия (entry/sl/tp)")
            r["status"] = "invalid"
            continue
        if r.get("side") not in ("long", "short"):
            r["status"] = "invalid"
            errors.append(f"{rid}: неизвестная сторона {r.get('side')!r}")
            continue
        if r.get("side") == "long" and not (sl < entry < tp):
            r["status"] = "invalid"
            errors.append(f"{rid}: невозможная геометрия long (sl<entry<tp)")
            continue
        if r.get("side") == "short" and not (tp < entry < sl):
            r["status"] = "invalid"
            errors.append(f"{rid}: невозможная геометрия short")
            continue

        try:
            if y not in cache:
                cache[y] = fetcher(y, "1d", "6mo")
            df = cache[y]
        except Exception as exc:
            errors.append(f"{sym}: свечи не получены ({str(exc)[:80]})")
            continue

        ts_sig = r.get("ts", "")
        try:
            day = datetime.fromisoformat(ts_sig.replace("Z", "+00:00")).date()
        except Exception:
            errors.append(f"{rid}: неразбираемая дата {ts_sig!r}")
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


def edge_verdict(wins: int, n: int, ci_low: float | None = None,
                 ci_high: float | None = None) -> str:
    """Honest WR verdict: no 'advantage' while CI overlaps 50% or n < 100."""
    if not n:
        return ""
    if ci_low is None or ci_high is None:
        lo, hi = wilson(wins, n)
        lo, hi = lo * 100, hi * 100
    else:
        lo, hi = ci_low, ci_high
    if lo > 50 and n >= 100:
        return "измеримое преимущество"
    if hi < 50:
        return "анти-эдж"
    tail = " · n<100 — копим" if n < 100 else ""
    return f"нет преимущества (CI накрывает 50%){tail}"


def stats() -> dict:
    raw_rows = load()
    rows = [r for r in raw_rows if isinstance(r, dict)]
    closed = [r for r in rows if r.get("status") in ("win", "loss")]
    out = {}
    for tier in sorted(TIERS):
        t = [r for r in closed if r.get("tier") == tier]
        wins = sum(1 for r in t if r["status"] == "win")
        n = len(t)
        lo, hi = wilson(wins, n)
        rs = [r.get("r") for r in t if _finite_number(r.get("r"))]
        eq = sum(rs) / len(rs) if rs else None
        # максимальная просадка по накопленному R в порядке записи
        equity = peak = dd = 0.0
        for r in sorted(t, key=lambda x: x.get("ts", "")):
            if _finite_number(r.get("r")):
                equity += float(r["r"])
                peak = max(peak, equity)
                dd = max(dd, peak - equity)
        out[tier] = {
            "n_closed": n, "n_open": sum(1 for r in rows
                                         if r.get("tier") == tier and r.get("status") == "open"),
            # не измеримые записи показываются отдельным числом: без них «0
            # закрытых» неотличимо от «журнал сломан», а причина — в том, что
            # у тиража C точки входа нет по построению
            "n_not_measurable": sum(1 for r in rows
                                    if r.get("tier") == tier
                                    and r.get("status") == "not_measurable"),
            "wins": wins, "losses": n - wins,
            "winrate": round(wins / n * 100, 1) if n else None,
            "ci_low": round(lo * 100, 1) if n else None,
            "ci_high": round(hi * 100, 1) if n else None,
            # RR каждой закрытой сделки: тираж мерится не только WR, но и тем,
            # какую геометрию он даёт. RR 5.76 у тиража B (измерено 24.11.2026)
            # — это следствие узкого sl_buf против ширины зоны, и его видно
            # только по накопленной выборке, а не по одному прогону.
            "rr_median": (lambda xs: round(sorted(xs)[len(xs) // 2], 2) if xs else None)(
                [r["rr"] for r in t if _finite_number(r.get("rr"))]),
            "expectancy_r": round(eq, 3) if eq is not None else None,
            "maxdd_r": round(dd, 2),
            "edge": edge_verdict(wins, n,
                                 round(lo * 100, 1) if n else None,
                                 round(hi * 100, 1) if n else None),
            "text": TIERS[tier],
        }
    per_sym = {}
    for r in closed:
        per_sym.setdefault(str(r.get("symbol") or "?"), []).append(r)
    out["_by_symbol"] = {
        s: {"n": len(v), "wins": sum(1 for x in v if x["status"] == "win"),
            "winrate": round(sum(1 for x in v if x["status"] == "win") / len(v) * 100, 1),
            "expectancy_r": (lambda vals: round(sum(vals) / len(vals), 3) if vals else None)(
                [float(x["r"]) for x in v if _finite_number(x.get("r"))])}
        for s, v in per_sym.items()
    }

    # ── срезы по контексту, зафиксированному в момент сигнала ────────────────
    # Каждая ось = гипотеза, и их уже много (грид + новости + события): поэтому
    # срезы только показываются, решения по ним — не раньше n>=10 на ячейку,
    # и нижняя граница Wilson выводится рядом, как у тиражей.
    def _bucket(sub: list) -> dict:
        wins = sum(1 for r in sub if r["status"] == "win")
        n = len(sub)
        lo, hi = wilson(wins, n)
        rs = [r.get("r") for r in sub if _finite_number(r.get("r"))]
        return {"n_closed": n, "wins": wins,
                "winrate": round(wins / n * 100, 1) if n else None,
                "ci_low": round(lo * 100, 1) if n else None,
                "ci_high": round(hi * 100, 1) if n else None,
                "expectancy_r": round(sum(rs) / len(rs), 3) if rs else None,
                "measurable": n >= CONTEXT_MIN_N,
                "edge": edge_verdict(wins, n,
                                     round(lo * 100, 1) if n else None,
                                     round(hi * 100, 1) if n else None)}

    def _ctx(r):
        value = r.get("ctx") or {}
        return value if isinstance(value, dict) else {}

    def _calendar_known(r):
        c = _ctx(r)
        # Старые записи с конкретным событием остаются пригодны для event-среза.
        # Запись без события должна иметь явный успешный calendar status,
        # иначе «данные неизвестны» ошибочно станут «события не было».
        return (c.get("calendar_status") == "ok" and not c.get("calendar_stale")) \
            or (not c.get("calendar_status") and bool(c.get("event")))

    def _event_minutes(r, phase):
        c = _ctx(r)
        key = "event_before_mins" if phase == "before" else "event_after_mins"
        legacy = c.get("event_mins")
        value = c.get(key, legacy)
        if not _finite_number(value):
            return None
        if phase == "before" and value > 0:
            return value
        if phase == "after" and value < 0:
            return value
        return None

    def _within_event_window(r):
        before = _event_minutes(r, "before")
        after = _event_minutes(r, "after")
        return ((before is not None and before <= EVENT_BEFORE_MIN)
                or (after is not None and after >= -EVENT_AFTER_MIN))

    out["_context"] = {
        "event_before": _bucket([r for r in closed
                                 if _calendar_known(r)
                                 and _event_minutes(r, "before") is not None
                                 and _event_minutes(r, "before") <= EVENT_BEFORE_MIN]),
        "event_after": _bucket([r for r in closed
                                if _calendar_known(r)
                                and _event_minutes(r, "after") is not None
                                and _event_minutes(r, "after") >= -EVENT_AFTER_MIN]),
        "no_event": _bucket([r for r in closed
                             if _calendar_known(r) and not _within_event_window(r)]),
        "event_calendar_unknown": _bucket([r for r in closed if not _calendar_known(r)]),
        "tline_break": _bucket([r for r in closed if _ctx(r).get("tline_break")]),
        "volume_high": _bucket([r for r in closed
                                if _finite_number(_ctx(r).get("volume_z_d1"))
                                and _ctx(r)["volume_z_d1"] >= CONTEXT_VOLUME_HIGH]),
        # ось пирамиды: позволяла ли геометрия добавить блоки в момент записи.
        # Отдельно считается «не посчиталось» — иначе неизвестное попадёт в
        # одну из двух групп и срез начнёт врать
        "pyramid_allowed": _bucket([r for r in closed
                                    if _finite_number(_ctx(r).get("addons_allowed"))
                                    and _ctx(r)["addons_allowed"] >= 1]),
        "pyramid_none": _bucket([r for r in closed
                                 if _finite_number(_ctx(r).get("addons_allowed"))
                                 and _ctx(r)["addons_allowed"] == 0]),
        "note": (f"оси фиксируются в момент записи; решение по срезу — не раньше "
                 f"n>={CONTEXT_MIN_N} закрытых в ячейке (шаг 4 ROADMAP: Wilson CI, "
                 "multiple comparisons)"),
    }
    # P2.3: отдельный тираж setups (event | base). WR событийных сетапов
    # считается отдельно от базовых, с Wilson и порогом измеримости.
    def _setup_bucket(name: str) -> dict:
        sub = [r for r in closed if (r.get("setup") or SETUP_BASE) == name]
        wins = sum(1 for r in sub if r["status"] == "win")
        n = len(sub)
        lo, hi = wilson(wins, n)
        rs = [r.get("r") for r in sub if _finite_number(r.get("r"))]
        return {"n_closed": n, "wins": wins, "losses": n - wins,
                "winrate": round(wins / n * 100, 1) if n else None,
                "ci_low": round(lo * 100, 1) if n else None,
                "ci_high": round(hi * 100, 1) if n else None,
                "expectancy_r": round(sum(rs) / len(rs), 3) if rs else None,
                "measurable": n >= CONTEXT_MIN_N,
                "edge": edge_verdict(wins, n,
                                     round(lo * 100, 1) if n else None,
                                     round(hi * 100, 1) if n else None)}
    out["_event_tier"] = {
        "event": _setup_bucket(SETUP_EVENT),
        "base": _setup_bucket(SETUP_BASE),
        "note": (f"setup=event фиксируется при записи; WR считается отдельно, "
                 f"решение — не раньше n>={CONTEXT_MIN_N} с нижней Wilson-границей"),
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
        edge = f" · {s['edge']}" if s.get("edge") else ""
        lines.append(f"тираж {tier}: закрыто {s.get('n_closed', 0)} | WR {wr} {ci} | "
                     f"ожидание {ex} | просадка {s.get('maxdd_r', 0)}R{edge}")
        lines.append(f"   {TIERS[tier]}")
        lines.append("")
    # P2.3: отдельный тираж setups — WR событийных сетапов vs базовых
    et = st.get("_event_tier") or {}
    if any((et.get(k) or {}).get("n_closed") for k in ("event", "base")):
        lines.append("СЕТАПЫ (событие vs база):")
        for key, label in (("event", "событие"), ("base", "база")):
            s = et.get(key) or {}
            wr = f"{s['winrate']}%" if s.get("winrate") is not None else "нет данных"
            ci = (f"[{s['ci_low']}–{s['ci_high']}%]"
                  if s.get("ci_low") is not None and s.get("n_closed") else "")
            ex = f"{s['expectancy_r']:+.2f}R" if s.get("expectancy_r") is not None else "—"
            edge = f" · {s['edge']}" if s.get("edge") else ""
            lines.append(f"  {label}: закрыто {s.get('n_closed', 0)} | WR {wr} {ci} | {ex}{edge}")
        lines.append("")
    # срезы контекста: что сопутствует выигрышам. Пока n<10 на ячейку — это
    # копилка фактов, а не выводы (шаг 4 ROADMAP: multiple comparisons)
    ctx = st.get("_context") or {}
    if any((ctx.get(k) or {}).get("n_closed") for k in
           ("event_before", "event_after", "no_event", "tline_break", "volume_high",
            "event_calendar_unknown", "pyramid_allowed", "pyramid_none")):
        lines.append("КОНТЕКСТ (решение не раньше n=10):")
        for key, label in (("event_before", "перед событием"),
                           ("event_after", "после события"),
                           ("no_event", "без события в окне"),
                           ("event_calendar_unknown", "календарь неизвестен"),
                           ("tline_break", "пробой трендовой"),
                           ("volume_high", "объёмный бар"),
                           ("pyramid_allowed", "пирамида разрешена (геометрия)"),
                           ("pyramid_none", "пирамида не влезает")):
            b = ctx.get(key) or {}
            if not b.get("n_closed"):
                continue
            bwr = f"{b['winrate']}%" if b.get("winrate") is not None else "—"
            bci = (f"[{b['ci_low']}–{b['ci_high']}%]" if b.get("n_closed") else "")
            ok = "" if b.get("measurable") else " (мало, копим)"
            lines.append(f"   {label}: n={b['n_closed']} | WR {bwr} {bci}{ok}")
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
        import liquidity_desk.data.thesis as th_mod
        t = th_mod.collect()
        a, kept, _ids = record(t)
        print(f"новых сигналов: {a} | уже в журнале: {kept} | всего записей: {len(load())}")
    elif cmd == "grade":
        r = grade()
        print(json.dumps(r, ensure_ascii=False, indent=1))
    elif cmd == "tg":
        import liquidity_desk.data.thesis as th_mod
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
