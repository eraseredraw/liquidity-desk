# -*- coding: utf-8 -*-
"""alerts.py — двухстадийные уведомления: сначала «будь готов», потом точный вход.

Логика такая, потому что правила входа в этом проекте привязаны к закрытию
часового бара: момент входа известен заранее (верх часа), неизвестно только,
закроется ли цена нужной стороной уровня. Значит:

  1. PRE  — за ``pre_lead_min`` до закрытия H1, если цена уже у уровня и
     условие зоны вот-вот выполнится. Действий не требует.
  2. GO   — бар закрылся, условие выполнено: цена входа, стоп, цель, лот.
  3. CANCEL — бар закрылся, условие НЕ выполнено: снимаем «будь готов»,
     зона остаётся в плане до конца горизонта.

Критерии не выдумываются на ходу: уровни и условия берутся дословно из
архивного предикта (``reversal_zones``). Риск-рамка 1×ATR / 3×ATR — это
шаблон из ресёрча фигур, и в сообщении она помечена как рамка, а не как
часть архивного прогноза.

Источник цены — Yahoo 1m: одна задача на инструмент даёт и живую цену, и
закрытый час, и ATR. Это ~1 минута задержки: уведомление приходит вовремя
по часам, но не по тикам.

Usage:
  python alerts.py --once --dry      # что ушло бы в Telegram, без отправки
  python alerts.py --loop            # рабочий цикл
  python alerts.py --test            # проверить канал Telegram
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(HERE))

CONFIG_PATH = HERE / "config" / "alerts_config.json"
STATE_PATH = HERE / "var" / "alerts_state.json"
LOG_PATH = HERE / "var" / "alerts_log.jsonl"
DEFAULT_CONFIG = {
    "enabled": True,
    "live_send": False,          # по умолчанию только журнал: сначала послушаем, что выходит
    "force": False,              # True — оценивать вне окна (для проверки логики)
    "break_enabled": True,       # пробой зоны = отдельное событие (failed support → продолжение)
    "break_band_atr": 0.5,       # порог пробоя в долях ATR(H1) — как в grade_zone
    "break_tp_atr": 2.0,         # цель пробоя: 2 ATR от входа (лучшая ячейка реплея)
    "break_sl_atr": 1.5,         # стоп пробоя: 1.5 ATR от входа
    "symbols": ["XAUUSD", "EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "DAX", "BTCUSD"],
    "pre_lead_min": 3,           # сколько минут до закрытия H1 предупреждать
    "settle_min": 2,             # сколько минут ждать закрытый бар после верха часа
    "data_wait_min": 25,         # сколько ещё минут терпеть отсутствие бара в ленте
    "tolerance_atr": 0.35,       # «у уровня» в долях ATR(H1)
    "poll_s": 30,
    "plan_refresh_min": 10,      # как часто перечитывать архивный предикт
    "cooldown_min": 45,          # пауза после GO/CANCEL по инструменту
    "max_pre_per_bar": 3,        # не больше N предупреждений на один час
    "min_prob_pct": 55,          # зона с меньшей вероятностью реакции не тревожит телефон
    "equity": 1000,
    "risk_pct": 0.5,
}

# Contract size and quote currency: how much one 1.00 price move is worth per lot.
SPECS = {
    "EURUSD": {"contract": 100000, "quote": "USD", "decimals": 5},
    "GBPUSD": {"contract": 100000, "quote": "USD", "decimals": 5},
    "AUDUSD": {"contract": 100000, "quote": "USD", "decimals": 5},
    "USDCHF": {"contract": 100000, "quote": "CHF", "decimals": 5},
    "USDJPY": {"contract": 100000, "quote": "JPY", "decimals": 3},
    "EURJPY": {"contract": 100000, "quote": "JPY", "decimals": 3},
    "GBPJPY": {"contract": 100000, "quote": "JPY", "decimals": 3},
    "XAUUSD": {"contract": 100, "quote": "USD", "decimals": 2},
    "DAX": {"contract": 1, "quote": "EUR", "decimals": 1},
    "BTCUSD": {"contract": 1, "quote": "USD", "decimals": 0},
}

_PRICE_CACHE: dict[str, tuple[float, dict]] = {}


# --------------------------------------------------------------------------- io

def load_config() -> dict:
    cfg = DEFAULT_CONFIG.copy()
    if CONFIG_PATH.exists():
        try:
            cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def load_state() -> dict:
    if STATE_PATH.exists():
        try:
            return json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_state(state: dict) -> None:
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def log_event(event: dict) -> None:
    event = dict(event)
    event.setdefault("ts", dt.datetime.now(dt.timezone.utc).isoformat())
    with LOG_PATH.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------------- market

def _yahoo_symbol(sym: str) -> str:
    try:
        from liquidity_desk.trading.strategy import YAHOO_SYMBOLS
        return YAHOO_SYMBOLS.get(sym, sym)
    except Exception:
        return sym


def fetch_1m(sym: str, max_age_s: float = 25.0) -> dict:
    """1-minute bars for a day: live price, closed hours, ATR — in one request."""
    now = time.time()
    hit = _PRICE_CACHE.get(sym)
    if hit and now - hit[0] < max_age_s:
        return hit[1]
    ticker = _yahoo_symbol(sym)
    # range=2d, не 1d: на границе UTC-суток Yahoo отдаёт «1d» только от
    # полуночи, и только что закрытый час исчезает из ответа ровно тогда,
    # когда он нужен для решения.
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
           "?interval=1m&range=2d")
    out = {"ok": False, "price": None, "ts": None, "minutes": [], "error": None}
    try:
        resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
        res = (resp.json().get("chart", {}).get("result") or [{}])[0]
        stamps = res.get("timestamp") or []
        q = (res.get("indicators", {}).get("quote") or [{}])[0]
        rows = []
        for i, ts in enumerate(stamps):
            o, h, l, c = (q.get("open", [None] * len(stamps))[i],
                          q.get("high", [None] * len(stamps))[i],
                          q.get("low", [None] * len(stamps))[i],
                          q.get("close", [None] * len(stamps))[i])
            if None in (o, h, l, c):
                continue
            rows.append({"t": int(ts), "o": float(o), "h": float(h), "l": float(l), "c": float(c)})
        if rows:
            out.update(ok=True, price=rows[-1]["c"], ts=rows[-1]["t"], minutes=rows)
        else:
            out["error"] = "no bars"
    except Exception as exc:  # network is a normal failure mode here
        out["error"] = str(exc)[:160]
    _PRICE_CACHE[sym] = (now, out)
    return out


def hourly_bars(minutes: list[dict]) -> list[dict]:
    """Aggregate 1m rows into closed+forming hourly bars."""
    buckets: dict[int, dict] = {}
    for row in sorted(minutes, key=lambda r: r["t"]):
        start = row["t"] - row["t"] % 3600
        b = buckets.get(start)
        if not b:
            b = buckets[start] = {"t": start, "o": row["o"], "h": row["h"], "l": row["l"], "c": row["c"]}
        b["h"] = max(b["h"], row["h"])
        b["l"] = min(b["l"], row["l"])
        b["c"] = row["c"]
    return [buckets[k] for k in sorted(buckets)]


def closed_bar(minutes: list[dict], bar_start: int) -> dict | None:
    for bar in hourly_bars(minutes):
        if bar["t"] == bar_start:
            return bar
    return None


def atr14(minutes: list[dict], period: int = 14) -> float | None:
    bars = hourly_bars(minutes)
    if len(bars) < 3:
        return None
    trs = []
    for prev, cur in zip(bars, bars[1:]):
        trs.append(max(cur["h"] - cur["l"], abs(cur["h"] - prev["c"]), abs(cur["l"] - prev["c"])))
    tail = trs[-period:]
    return sum(tail) / len(tail) if tail else None


def fmt(sym: str, value) -> str:
    if value is None:
        return "—"
    return f"{value:.{SPECS.get(sym, {}).get('decimals', 4)}f}"


def quote_to_usd(sym: str, prices: dict[str, float]) -> float:
    quote = SPECS.get(sym, {}).get("quote", "USD")
    if quote == "USD":
        return 1.0
    if quote == "JPY":
        rate = prices.get("USDJPY")
        return 1.0 / rate if isinstance(rate, (int, float)) and rate > 0 else 0.0
    if quote == "CHF":
        rate = prices.get("USDCHF")
        return 1.0 / rate if isinstance(rate, (int, float)) and rate > 0 else 0.0
    if quote == "EUR":
        rate = prices.get("EURUSD")
        return rate if isinstance(rate, (int, float)) and rate > 0 else 0.0
    return 1.0


def lot_for(sym: str, entry: float, stop: float, equity: float, risk_pct: float,
            prices: dict[str, float]) -> float | None:
    """Лот из риска. Если даже 0.01 лота превышает риск — None, а не тихое
    «возьмём минимум»: минимальный лот на XAU при стопе в несколько пунктов
    стоит дороже всего депозитного риска."""
    spec = SPECS.get(sym)
    if not spec or not entry or not stop:
        return None
    dist = abs(entry - stop)
    per_lot = dist * spec["contract"] * quote_to_usd(sym, prices)
    if per_lot <= 0:
        return None
    lot = int((equity * risk_pct / 100.0) / per_lot * 100) / 100.0
    return lot if lot >= 0.01 else None


# ------------------------------------------------------------------------ plan

def hour_start(now: dt.datetime) -> int:
    return int(now.timestamp()) - int(now.timestamp()) % 3600


def active_zones(record: dict, sym: str) -> list[dict]:
    """Preregistered triggers only: the zone condition is copied verbatim."""
    item = (record.get("symbols") or {}).get(sym) or {}
    out = []
    rule = item.get("entry_rule") or {}
    if rule.get("level") and rule.get("direction") in ("long", "short"):
        out.append({"basis": "entry_rule", "level": float(rule["level"]),
                    "side": rule["direction"],
                    "condition": (f"закрытие H1 {'выше' if rule['direction'] == 'long' else 'ниже'} "
                                  f"{fmt(sym, float(rule['level']))}")})
    for zone in item.get("reversal_zones") or []:
        level, direction = zone.get("level"), zone.get("direction_after_touch")
        if not level or direction not in ("up", "down"):
            continue
        out.append({"basis": zone.get("basis") or "zone", "level": float(level),
                    "side": "long" if direction == "up" else "short",
                    "probability": zone.get("reaction_probability_pct"),
                    "condition": zone.get("condition") or ""})
    return out


def plan_from(record: dict, cfg: dict) -> dict:
    """{sym: zones[]} plus the window during which the plan is alive."""
    snap = record.get("snapshot_at") or record.get("created_at")
    horizon = int(record.get("horizon_hours") or 36)
    try:
        start = dt.datetime.fromisoformat(str(snap).replace("Z", "+00:00"))
    except Exception:
        start = dt.datetime.now(dt.timezone.utc)
    if start.tzinfo is None:
        start = start.replace(tzinfo=dt.timezone.utc)
    plan = {"record": record.get("id"), "start": start.isoformat(),
            "until": (start + dt.timedelta(hours=horizon)).isoformat(), "zones": {}}
    import liquidity_desk.core.trading_gates as trading_gates
    for sym in cfg.get("symbols", DEFAULT_CONFIG["symbols"]):
        if not trading_gates.is_enabled(sym):
            continue
        zones = active_zones(record, sym)
        if zones:
            plan["zones"][sym] = zones
    return plan


def side_of(zone: dict) -> str:
    return zone["side"]


def needs_touch(zone: dict) -> bool:
    """Зона разворота требует касания; правило входа из entry_rule — только закрытия."""
    return zone.get("basis") != "entry_rule"


def bar_confirms(zone: dict, bar: dict) -> bool:
    """Both halves of the preregistered condition, on the closed bar."""
    level = zone["level"]
    if zone["side"] == "short":
        ok = bar["c"] <= level
        touched = bar["h"] >= level if needs_touch(zone) else True
    else:
        ok = bar["c"] >= level
        touched = bar["l"] <= level if needs_touch(zone) else True
    return ok and touched


def bar_breaks(zone: dict, bar: dict, atr: float, band_atr: float) -> tuple[bool, str]:
    """Пробой зоны закрытием H1 за порог — в сторону ПРОДОЛЖЕНИЯ, не разворота.

    Зона side=long (ожидался отскок вверх от поддержки) пробита, если close
    ниже level − band·ATR → continuation short. Зона side=short пробита,
    если close выше level + band·ATR → continuation long.
    """
    level = zone["level"]
    band = band_atr * (atr or 0)
    if not band:
        return False, ""
    if zone["side"] == "long" and bar["c"] < level - band:
        return True, "short"
    if zone["side"] == "short" and bar["c"] > level + band:
        return True, "long"
    return False, ""


def near_now(zone: dict, price: float, forming: dict, atr: float, cfg: dict) -> bool:
    """Честно ли сказать «будь готов»? Должно быть выполнено оба условия
    уже по текущему (формирующемуся) бару: касание и цена с нужной стороны."""
    tol = float(cfg.get("tolerance_atr", 0.35)) * (atr or 0)
    level = zone["level"]
    if zone["side"] == "short":
        touched = forming["h"] >= level - tol if needs_touch(zone) else True
        return touched and price <= level + tol
    touched = forming["l"] <= level + tol if needs_touch(zone) else True
    return touched and price >= level - tol


def zone_weight(zone: dict) -> float:
    """Неизвестная вероятность не должна глушить предупреждение."""
    try:
        value = zone.get("probability")
        return 100.0 if value is None else float(value)
    except (TypeError, ValueError):
        return 100.0


def pick_zone(zones: list[dict], price: float, forming: dict, atr: float, cfg: dict) -> dict | None:
    """Ближайшая зона, которая действительно вот-вот сработает."""
    floor = float(cfg.get("min_prob_pct", 0) or 0)
    near = [z for z in zones if zone_weight(z) >= floor and near_now(z, price, forming, atr, cfg)]
    if not near:
        return None
    return min(near, key=lambda z: abs(price - z["level"]))


# ---------------------------------------------------------------------- engine

def _cooldown_left(entry: dict, now: dt.datetime, cfg: dict) -> float:
    last = entry.get("cooldown_at")
    if not last:
        return 0.0
    try:
        at = dt.datetime.fromisoformat(last)
    except Exception:
        return 0.0
    if at.tzinfo is None:
        at = at.replace(tzinfo=dt.timezone.utc)
    left = float(cfg["cooldown_min"]) * 60 - (now - at).total_seconds()
    return max(0.0, left)


def evaluate(record: dict, prices: dict[str, dict], state: dict, cfg: dict,
             now: dt.datetime) -> list[dict]:
    """Pure step: given the plan, prices and state — which events to emit."""
    plan = plan_from(record, cfg)
    until = dt.datetime.fromisoformat(plan["until"])
    events: list[dict] = []
    hs = hour_start(now)                       # the bar that closes at hs+3600
    minutes_to_close = (hs + 3600 - now.timestamp()) / 60.0
    candidates: list[dict] = []

    for sym, zones in plan["zones"].items():
        if now >= until:
            continue
        quote = prices.get(sym) or {}
        if not quote.get("ok"):
            continue
        st = state.setdefault(sym, {})
        if st.get("record") != plan["record"]:      # a new forecast supersedes everything
            state[sym] = st = {"record": plan["record"], "bar": None, "stage": None}
        if st.get("stage") in ("go", "break"):
            continue                                 # правило уже сработало дляこの прогноза
        if _cooldown_left(st, now, cfg) > 0:
            continue

        atr = atr14(quote.get("minutes") or [])
        price = float(quote["price"])
        bars = hourly_bars(quote.get("minutes") or [])
        forming = bars[-1] if bars and bars[-1]["t"] == hs else {"h": price, "l": price, "c": price}
        target_bar = hs                                    # closes at hs+3600
        watch_bar = st.get("bar")

        # ── stage 2/3: a bar we warned about has closed ──
        if watch_bar and now.timestamp() >= watch_bar + 3600 + float(cfg["settle_min"]) * 60:
            bar = closed_bar(quote.get("minutes") or [], watch_bar)
            zone = next((z for z in zones if z["basis"] == st.get("basis")), None)
            if not zone:                     # зона исчезла из плана — снимаем молча
                st.update(bar=None, stage=None)
                continue
            if bar:
                broke, break_side = bar_breaks(
                    zone, bar, atr or 0, float(cfg.get("break_band_atr", 0.5)))
                if broke and cfg.get("break_enabled", True):
                    a = atr or 0
                    entry = bar["c"]  # реально вход на open следующего бара; здесь приближение
                    sl_atr = float(cfg.get("break_sl_atr", 1.5))
                    stop = entry + sl_atr * a if break_side == "short" else entry - sl_atr * a
                    tp = (entry - float(cfg.get("break_tp_atr", 2.0)) * a
                          if break_side == "short"
                          else entry + float(cfg.get("break_tp_atr", 2.0)) * a) if a else None
                    lot = lot_for(sym, entry, stop, float(cfg["equity"]), float(cfg["risk_pct"]),
                                  {s: float((prices.get(s) or {}).get("price") or 0) for s in prices}) if a else None
                    drift = abs(price - entry) / atr if atr else 0.0
                    st.update(stage="break", cooldown_at=now.isoformat(), tries=0)
                    events.append({"kind": "break", "sym": sym, "zone": zone,
                                   "break_side": break_side, "close": entry,
                                   "bar": watch_bar, "atr": atr, "stop": stop, "tp": tp,
                                   "lot": lot, "drift_atr": drift, "price": price})
                elif bar_confirms(zone, bar):
                    a = atr or 0
                    stop = (bar["c"] - a if zone["side"] == "long" else bar["c"] + a) if a else None
                    tp = (bar["c"] + 3 * a if zone["side"] == "long" else bar["c"] - 3 * a) if a else None
                    lot = lot_for(sym, bar["c"], stop, float(cfg["equity"]), float(cfg["risk_pct"]),
                                  {s: float((prices.get(s) or {}).get("price") or 0) for s in prices}) if stop else None
                    drift = abs(price - bar["c"]) / atr if atr else 0.0
                    st.update(stage="go", cooldown_at=now.isoformat(), tries=0)
                    events.append({"kind": "go", "sym": sym, "zone": zone, "close": bar["c"],
                                   "bar": watch_bar, "atr": atr, "stop": stop, "tp": tp,
                                   "lot": lot, "drift_atr": drift, "price": price})
                else:
                    st.update(stage="cancel", cooldown_at=now.isoformat(), bar=None, tries=0)
                    events.append({"kind": "cancel", "sym": sym, "zone": zone, "close": bar["c"],
                                   "bar": watch_bar, "price": price})
            else:
                # Бар ещё не приехал из провайдера: решение не выбрасываем,
                # ждём до data_wait_min, а потом честно говорим «данных нет».
                deadline = watch_bar + 3600 + float(cfg.get("data_wait_min", 25)) * 60
                if now.timestamp() < deadline:
                    st["tries"] = int(st.get("tries", 0)) + 1
                    continue
                st.update(stage=None, bar=None, cooldown_at=now.isoformat())
                events.append({"kind": "nodata", "sym": sym, "zone": zone,
                               "bar": watch_bar, "price": price})
            continue

        # ── stage 1: the bar that is about to close ──
        if minutes_to_close > float(cfg["pre_lead_min"]) or (watch_bar == target_bar):
            continue
        zone = pick_zone(zones, price, forming, atr or 0, cfg)
        if not zone:
            continue
        candidates.append({"sym": sym, "st": st, "zone": zone, "price": price, "atr": atr,
                           "bar": target_bar, "minutes_left": minutes_to_close,
                           "dist": abs(price - zone["level"]) / (atr or 1e-9)})

    # Один час — не больше N предупреждений, иначе в Telegram льётся поток.
    for cand in sorted(candidates, key=lambda c: c["dist"])[: int(cfg.get("max_pre_per_bar", 3))]:
        cand["st"].update(stage="pre", bar=cand["bar"], basis=cand["zone"]["basis"],
                          pre_at=now.isoformat(), price_at_pre=cand["price"])
        cand.pop("st", None)
        cand.pop("dist", None)
        cand["kind"] = "pre"
        events.append(cand)
    return events


# --------------------------------------------------------------------- sending

def render(event: dict, cfg: dict) -> str:
    sym, zone = event["sym"], event["zone"]
    side = "ЛОНГ (BUY)" if zone["side"] == "long" else "ШОРТ (SELL)"
    bar_utc = dt.datetime.fromtimestamp(event["bar"], dt.timezone.utc).strftime("%H:%M")
    if event["kind"] == "pre":
        prob = (f"Вероятность реакции: {event['zone']['probability']}%.\n"
                if event["zone"].get("probability") else "")
        return (f"⏳ <b>{sym} — {side}</b> · близко, жди подтверждения\n"
                f"Закрытие H1 через {max(1, round(event['minutes_left']))} мин ({bar_utc} UTC).\n"
                f"Условие: {zone['condition'] or ('закрытие H1 ' + ('выше' if zone['side'] == 'long' else 'ниже') + ' ' + fmt(sym, zone['level']))}\n"
                f"Сейчас: {fmt(sym, event['price'])}\n"
                f"{prob}Ничего не делай до сообщения «ВХОД {side}».")
    if event["kind"] == "go":
        stop, tp = event.get("stop"), event.get("tp")
        risk = abs(event["close"] - stop) if stop else 0.0
        rew = abs(tp - event["close"]) if tp else 0.0
        rr = f"1:{rew / risk:.1f}" if risk else "ATR недоступен"
        stale = ("\n⚠️ Цена уже ушла от закрытия — проверь актуальность входа."
                 if event["drift_atr"] > 0.5 else "")
        lot_line = (f"Лот: {event['lot']} (депозит ${cfg['equity']:.0f}, риск {cfg['risk_pct']}%)"
                    if event.get("lot") is not None and stop
                    else "Лот: — даже 0.01 лота превышает этот риск: уменьши стоп или откажись"
                    if stop else "Рамка риска 1×ATR / 3×ATR недоступна: ATR не посчитан")
        return (f"🚀 <b>{sym} — ВХОД {side}</b> (подтверждено H1 {bar_utc} UTC)\n"
                f"Закрытие бара: {fmt(sym, event['close'])} · зона {fmt(sym, zone['level'])}\n"
                f"Условие: {zone['condition'] or '—'}\n"
                f"Рамка риска 1×ATR / 3×ATR: стоп {fmt(sym, stop)} · цель {fmt(sym, tp)} · R:R {rr}\n"
                f"{lot_line}\n"
                f"Это план, не ордер: ставь руками.{stale}")
    if event["kind"] == "cancel":
        return (f"↩️ <b>{sym} — {side}</b> — отбой\n"
                f"H1 {bar_utc} UTC закрылся {fmt(sym, event['close'])} — условие «{zone['condition'] or fmt(sym, zone['level'])}» не выполнено, направление {side} не подтвердилось.\n"
                f"Зона остаётся в плане, ждём следующий бар.")
    if event["kind"] == "break":
        stop, tp = event.get("stop"), event.get("tp")
        side = "ШОРТ (SELL)" if event["break_side"] == "short" else "ЛОНГ (BUY)"
        rr = (f"1:{abs(tp - event['close']) / abs(event['close'] - stop):.1f}"
              if stop and tp and abs(event["close"] - stop) else "—")
        lot_line = (f"Лот: {event['lot']} (депозит ${cfg['equity']:.0f}, риск {cfg['risk_pct']}%)"
                    if event.get("lot") is not None else "Лот: —")
        stale = ("\n⚠️ Цена уже ушла от закрытия — проверь актуальность входа."
                 if event["drift_atr"] > 0.5 else "")
        return (f"💥 <b>{sym} — ПРОБОЙ ЗОНЫ, {side} по продолжению</b>\n"
                f"H1 {bar_utc} UTC закрылся {fmt(sym, event['close'])} за зоной "
                f"{fmt(sym, zone['level'])} (порог 0.5 ATR).\n"
                f"Вместо отскока — продолжение. Вход по open следующего бара: "
                f"стоп {fmt(sym, stop)} · цель {fmt(sym, tp)} · R:R {rr}\n"
                f"{lot_line}\n"
                f"План по probes: стоп 1.5 ATR, цель 2 ATR от входа. Это план, не ордер.{stale}")
    if event["kind"] == "nodata":
        return (f"⚠️ <b>{sym} — {side}</b> · данных нет\n"
                f"Час {bar_utc} UTC так и не пришёл из провайдера, решение по зоне "
                f"{fmt(sym, zone['level'])} не принято. Не входи по памяти.")
    return json.dumps(event, ensure_ascii=False)


def dispatch(events: list[dict], cfg: dict) -> list[dict]:
    import liquidity_desk.core.trading_gates as trading_gates
    import liquidity_desk.trading.telegram_alert as telegram_alert
    for ev in events:
        # Observe/disabled symbols never reach Telegram, even if a stale plan
        # produced an event for them: gate is checked again at the send line.
        if not trading_gates.is_enabled(str(ev.get("sym") or "")):
            ev["sent"] = False
            ev["blocked"] = trading_gates.gate_mode(str(ev.get("sym") or "")) or "gate"
            log_event({"kind": ev["kind"], "sym": ev["sym"], "sent": False,
                       "blocked": ev["blocked"], "text": "blocked by trading gate"})
            print(f"[blocked] {ev.get('sym', ''):8} gate={ev['blocked']}")
            continue
        text = render(ev, cfg)
        ev["text"] = text
        if cfg.get("live_send"):
            ev["sent"] = telegram_alert.send(text)
        else:
            ev["sent"] = False
            telegram_alert.dry_run(text)
        log_event({"kind": ev["kind"], "sym": ev["sym"], "sent": ev["sent"], "text": text})
        print(f"[{ev['kind']:6}] {ev['sym']:8} sent={ev['sent']}")
    return events


# -------------------------------------------------------------------------- ui

def load_record() -> dict:
    import liquidity_desk.core.verdict_log as verdict_log
    return verdict_log.latest_assistant_forecast() or {"symbols": {}}


def in_active_window(now: dt.datetime, cfg: dict) -> bool:
    """Только вокруг верха часа есть что сообщать; вне окна не дергаем Yahoo."""
    ts = now.timestamp()
    hs = hour_start(now)
    lead = max(float(cfg["pre_lead_min"]), float(cfg["settle_min"])) + 3.0
    return min((hs + 3600 - ts) / 60.0, (ts - hs) / 60.0) <= lead


def tick(cfg: dict, state: dict, now: dt.datetime | None = None,
         record: dict | None = None) -> list[dict]:
    now = now or dt.datetime.now(dt.timezone.utc)
    if not cfg.get("force") and not in_active_window(now, cfg):
        return []
    record = record or load_record()
    plan = plan_from(record, cfg)
    prices: dict[str, dict] = {}
    if plan["zones"]:
        for sym in list(plan["zones"]) + ["USDJPY", "USDCHF", "EURUSD"]:
            prices[sym] = fetch_1m(sym)
    events = evaluate(record, prices, state, cfg, now)
    return dispatch(events, cfg)


def main() -> int:
    ap = argparse.ArgumentParser(description="two-stage telegram alerts")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--loop", action="store_true")
    ap.add_argument("--dry", action="store_true", help="не отправлять в Telegram")
    ap.add_argument("--force", action="store_true", help="игнорировать окно вокруг верха часа")
    ap.add_argument("--test", action="store_true", help="проверить канал")
    args = ap.parse_args()

    cfg = load_config()
    if args.dry:
        cfg["live_send"] = False
    if args.force:
        cfg["force"] = True
    save_config(cfg)

    if args.test:
        import liquidity_desk.trading.telegram_alert as telegram_alert
        ok = telegram_alert.send("✅ Liquidity Desk: канал проверен, alerts работают.")
        print("telegram:", "ok" if ok else "не отправлено (нет токена или ошибся chat_id)")
        return 0 if ok else 1

    state = load_state()
    if args.loop:
        import liquidity_desk.core.heartbeat as heartbeat
        interval_s = float(cfg.get("poll_s") or 30)
        print(f"alerts loop: poll={cfg['poll_s']}s, lead={cfg['pre_lead_min']}min, "
              f"live_send={cfg['live_send']}")
        last_plan = {"at": None, "record": None}
        while True:
            err = None
            try:
                # Beat до сети: тик может ждать Yahoo, процесс всё равно жив.
                heartbeat.beat("alerts", interval_s=interval_s,
                               meta={"phase": "polling",
                                     "live_send": bool(cfg.get("live_send"))})
            except Exception:
                pass
            try:
                now = dt.datetime.now(dt.timezone.utc)
                if in_active_window(now, cfg):
                    if (not last_plan["record"] or
                            (now - dt.datetime.fromtimestamp(last_plan["at"], dt.timezone.utc)).total_seconds()
                            > cfg["plan_refresh_min"] * 60):
                        last_plan = {"at": now.timestamp(), "record": load_record()}
                    tick(cfg, state, now, record=last_plan["record"])
                    save_state(state)
            except Exception as exc:
                err = f"{type(exc).__name__}: {exc}"
                print(f"[ERROR] {err}")
            try:
                heartbeat.beat("alerts", interval_s=interval_s,
                               meta={"last_error": err, "phase": "sleeping",
                                     "live_send": bool(cfg.get("live_send"))})
            except Exception:
                pass
            time.sleep(interval_s)
    else:
        tick(cfg, state)
        save_state(state)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
