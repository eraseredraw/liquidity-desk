"""lab.py — бэкенд отдельной тестовой страницы «Лаборатория» (/api/desk/lab/*).

Изолированный модуль: APIRouter подключается одной строкой в desk_app.py;
удаление lab.py + этой строки + файлов фронта не задевает продукт.

Эндпоинты:
  GET  /api/desk/lab/calc           — калькулятор сделки (R, издержки, лот, безубыток)
  GET  /api/desk/lab/whatif         — «что если»: фильтры журнала + вердикт по гейтам accuracy
  GET  /api/desk/lab/heatmap        — часы/дни недели входов (UTC)
  GET  /api/desk/lab/regime         — режим рынка: макро, ATR-перцентили, корреляции, risk-gauge
  POST /api/desk/lab/montecarlo     — Монте-Карло риска (stdlib, детерминировано по seed)
  GET  /api/desk/lab/forward-curve  — форвардная кривая + открытые позиции
  GET  /api/desk/lab/diag           — диагностика: форвард, источники, издержки, алерты, журнал

Все числа считаются по реальным данным журнала/кэша; чего нет — null с пояснением.
"""
from __future__ import annotations

import json
import math
import os
import random
import threading
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from liquidity_desk.core import costs as costs_mod
from liquidity_desk.core import symbols as symbols_mod
from liquidity_desk.desk import accuracy as accuracy_mod
from liquidity_desk.desk import context as context_mod
from liquidity_desk.desk import forward as forward_mod
from liquidity_desk.desk import journal as journal_mod
from liquidity_desk.desk import settings as settings_mod
from liquidity_desk.desk.models import (
    CLOSED_STATUSES, finite, is_known_symbol, iso_utc, parse_iso, utc_now,
)

router = APIRouter(prefix="/api/desk/lab", tags=["lab"])

SESSION_VALUES = tuple(accuracy_mod.SESSION_KEYS)
VOL_VALUES = tuple(accuracy_mod.VOLATILITY_KEYS)
REGIME_VALUES = tuple(accuracy_mod.REGIME_KEYS)
SOURCE_VALUES = ("all", "backtest", "forward")
MULTIPLE_TESTING_NOTE = (
    "Это гипотеза, а не доказательство: перебор фильтров увеличивает шанс "
    "случайно найти «красивый» срез. Вывод — только по OOS, нижней границе "
    "95% CI и независимой выборке (форвард)."
)
REGIME_TTL_DEFAULT = 300.0
CACHE_TTL_DEFAULT = 300.0
MC_HISTOGRAM_BINS = 20


class LabError(ValueError):
    def __init__(self, message: str, status_code: int = 400,
                 code: str = "bad_request"):
        super().__init__(message)
        self.status_code = status_code
        self.code = code


def _err(exc: LabError) -> JSONResponse:
    return JSONResponse({"error": str(exc), "code": exc.code},
                        status_code=exc.status_code)


# ── маленький TTL-кэш в памяти ─────────────────────────────────────────────

_CACHE: dict[str, tuple[float, float, Any]] = {}
_CACHE_LOCK = threading.RLock()


def _cache_get(key: str) -> Any:
    now = time.time()
    with _CACHE_LOCK:
        entry = _CACHE.get(key)
        if entry is not None and now - entry[0] <= entry[1]:
            return entry[2]
    return None


def _cache_put(key: str, value: Any, ttl: float) -> None:
    with _CACHE_LOCK:
        _CACHE[key] = (time.time(), max(0.0, float(ttl)), value)
        if len(_CACHE) > 64:
            oldest = sorted(_CACHE, key=lambda k: _CACHE[k][0])[:16]
            for k in oldest:
                _CACHE.pop(k, None)


def clear_caches() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def _env_float(name: str, default: float) -> float:
    try:
        val = float(os.environ.get(name, "") or default)
        return val if val > 0 else default
    except ValueError:
        return default


# ── общие хелперы ──────────────────────────────────────────────────────────

def _parse_num(raw: Any, name: str, *, required: bool = True) -> float | None:
    if raw is None or str(raw).strip() == "":
        if required:
            raise LabError(f"{name}: обязательный числовой параметр")
        return None
    try:
        val = float(str(raw).strip())
    except (TypeError, ValueError):
        raise LabError(f"{name}: не число ({raw!r})")
    if not math.isfinite(val):
        raise LabError(f"{name}: не конечное число")
    return val


def _parse_int(raw: Any, name: str, *, default: int | None = None) -> int:
    if raw is None or str(raw).strip() == "":
        if default is not None:
            return default
        raise LabError(f"{name}: обязательный целочисленный параметр")
    try:
        val = float(str(raw).strip())
    except (TypeError, ValueError):
        raise LabError(f"{name}: не число ({raw!r})")
    if not math.isfinite(val) or val != int(val):
        raise LabError(f"{name}: должно быть целым числом")
    return int(val)


def _journal_signals() -> list[dict]:
    try:
        return journal_mod.load_signals()
    except Exception:
        return []


def _vol_map(records: list[dict]) -> dict[int, str]:
    """id(signal) -> low/mid/high по тертилям ATR/цена внутри (rule, symbol, tf).

    Определения совпадают с accuracy.build_slices: ATR/price в %, границы —
    тертили значений группы; при <3 значениях группа целиком в mid.
    """
    groups: dict[tuple[str, str, str], list[tuple[int, float]]] = {}
    for sig in records:
        val = accuracy_mod._atr_pct(sig)
        if val is None:
            continue
        key = (str(sig.get("rule_id") or ""),
               str(sig.get("symbol") or "").upper(),
               str(sig.get("tf") or "").lower())
        groups.setdefault(key, []).append((id(sig), val))
    out: dict[int, str] = {}
    for items in groups.values():
        ordered = sorted(v for _, v in items)
        cut_low = cut_high = None
        if len(ordered) >= 3:
            third = len(ordered) // 3
            cut_low = ordered[third - 1]
            cut_high = ordered[len(ordered) - third - 1]
        for sid, val in items:
            out[sid] = accuracy_mod._vol_bucket(val, cut_low, cut_high)
    return out


def _regime_of(sig: dict) -> str | None:
    return accuracy_mod._regime_of(sig)


def _closed_pool(signals: list[dict], source: str) -> list[dict]:
    closed = accuracy_mod._closed(signals)
    if source == "all":
        return closed
    return [s for s in closed if accuracy_mod._source_match(s, source)]


def _normalize_source(raw: Any) -> str:
    src = str(raw or "all").strip().lower()
    if src not in SOURCE_VALUES:
        raise LabError(f"source должен быть одним из: {', '.join(SOURCE_VALUES)}")
    return src


# ── 1. Калькулятор сделки ──────────────────────────────────────────────────

def calc_trade(*, symbol: str, entry: float, stop: float,
               target: float | None = None, deposit: float = 1000.0,
               risk_pct: float = 1.0, side: str | None = None) -> dict:
    sym = str(symbol or "").strip().upper()
    if not sym:
        raise LabError("symbol: обязательный параметр")
    if not is_known_symbol(sym):
        raise LabError(f"неизвестный символ: {sym}", status_code=404,
                       code="not_found")
    entry = float(entry)
    stop = float(stop)
    if entry <= 0 or stop <= 0:
        raise LabError("entry и stop должны быть > 0")
    risk_distance = abs(entry - stop)
    if risk_distance <= 0:
        raise LabError("entry и stop не могут совпадать")
    if target is not None:
        target = float(target)
        if target <= 0:
            raise LabError("target должен быть > 0")
        if target == entry:
            raise LabError("target не может совпадать с entry")
    if deposit <= 0:
        raise LabError("deposit должен быть > 0")
    if not (0 < risk_pct <= 100):
        raise LabError("risk_pct должен быть в (0, 100]")

    raw_side = str(side or "").strip().lower()
    if raw_side in ("buy", "лонг"):
        raw_side = "long"
    if raw_side in ("sell", "шорт"):
        raw_side = "short"
    if raw_side and raw_side not in ("long", "short"):
        raise LabError("side должен быть long или short")
    if not raw_side:
        if target is not None:
            raw_side = "long" if target > entry else "short"
        else:
            raw_side = "long" if stop < entry else "short"
    if raw_side == "long":
        if stop >= entry:
            raise LabError("для long стоп должен быть ниже входа")
        if target is not None and target <= entry:
            raise LabError("для long цель должна быть выше входа")
    else:
        if stop <= entry:
            raise LabError("для short стоп должен быть выше входа")
        if target is not None and target >= entry:
            raise LabError("для short цель должна быть ниже входа")

    reward_distance = abs(target - entry) if target is not None else None
    r_multiple = reward_distance / risk_distance if reward_distance is not None else None

    try:
        cost = costs_mod.cost_r(sym, entry, stop, days=0.0)
    except Exception as exc:
        raise LabError(f"не удалось посчитать издержки: {exc}")
    total_pct = float(cost.get("total_pct") or 0.0)
    cost_price = float(cost.get("cost_price") or 0.0)
    c_r = float(cost.get("cost_r") or 0.0)
    measured = bool(cost.get("measured"))
    costs_source = str(cost.get("source") or "assumption")

    breakeven_winrate = None
    net_r_at_target = None
    if r_multiple is not None:
        breakeven_winrate = (1.0 + c_r) / (1.0 + r_multiple)
        net_r_at_target = r_multiple - c_r

    risk_amount = deposit * risk_pct / 100.0
    units = risk_amount / risk_distance
    spec = symbols_mod.SYMBOLS.get(sym) or {}
    contract = float(spec.get("contract") or 1.0)
    quote = str(spec.get("quote") or "USD")
    lots = units / contract if contract > 0 else None
    notional = units * entry

    risk_pct_of_price = risk_distance / entry * 100.0
    warnings: list[str] = []
    if not measured:
        warnings.append("издержки — оценка (assumption), не измерение")
    if quote != "USD":
        warnings.append(
            f"нотионал и PnL в {quote}: конвертация в USD не применена")
    if r_multiple is not None and r_multiple < 1.0:
        warnings.append("R:R < 1 — цель ближе, чем стоп")
    if breakeven_winrate is not None and breakeven_winrate > 1.0:
        warnings.append("цель не покрывает издержки: безубыточный winrate > 100%")
    if risk_pct_of_price < 0.05:
        warnings.append("стоп ближе 0.05% цены — издержки могут съесть R")
    if c_r > 0.5:
        warnings.append(f"издержки {c_r:.2f}R > 0.5R — сделка структурно дорогая")

    return {
        "symbol": sym,
        "entry": round(entry, 8),
        "stop": round(stop, 8),
        "target": round(target, 8) if target is not None else None,
        "side": raw_side,
        "risk_distance": round(risk_distance, 8),
        "risk_pct_of_price": round(risk_pct_of_price, 4),
        "reward_distance": (round(reward_distance, 8)
                            if reward_distance is not None else None),
        "r_multiple": round(r_multiple, 4) if r_multiple is not None else None,
        "cost_bps": round(total_pct * 10000.0, 2),
        "cost_price": round(cost_price, 8),
        "cost_r": round(c_r, 4),
        "costs_measured": measured,
        "costs_source": costs_source,
        "breakeven_winrate": (round(breakeven_winrate, 4)
                              if breakeven_winrate is not None else None),
        "net_r_at_target": (round(net_r_at_target, 4)
                            if net_r_at_target is not None else None),
        "deposit": round(deposit, 2),
        "risk_pct": round(risk_pct, 4),
        "risk_amount": round(risk_amount, 2),
        "position_units": round(units, 6),
        "position_lots": round(lots, 6) if lots is not None else None,
        "position_notional": round(notional, 2),
        "contract": contract,
        "quote": quote,
        "warnings": warnings,
        "notes": (
            "1R = |entry − stop|. Издержки round-trip (спред + комиссия + "
            "своп за 0 дней) из core/costs.py: cost_bps = total_pct×10000, "
            "cost_r = cost_price / 1R. net_r_at_target = R:R − cost_r. "
            "Безубыточный winrate = (1 + cost_r) / (1 + R:R) — доля побед, "
            "при которой матожидание net R равно нулю. Размер позиции: "
            "risk_amount / 1R; лоты = units / contract из core/symbols.py."
        ),
    }


@router.get("/calc")
def api_lab_calc(symbol: str | None = None, entry: str | None = None,
                 stop: str | None = None, target: str | None = None,
                 deposit: str | None = None, risk_pct: str | None = None,
                 side: str | None = None):
    try:
        if not symbol or not str(symbol).strip():
            raise LabError("symbol: обязательный параметр")
        entry_v = _parse_num(entry, "entry")
        stop_v = _parse_num(stop, "stop")
        target_v = _parse_num(target, "target", required=False)
        deposit_v = _parse_num(deposit, "deposit", required=False)
        risk_v = _parse_num(risk_pct, "risk_pct", required=False)
        return calc_trade(
            symbol=symbol, entry=entry_v, stop=stop_v, target=target_v,
            deposit=1000.0 if deposit_v is None else deposit_v,
            risk_pct=1.0 if risk_v is None else risk_v, side=side)
    except LabError as exc:
        return _err(exc)


# ── 2. «Что если» по журналу ───────────────────────────────────────────────

def _gross_r(sig: dict) -> float | None:
    outcome = sig.get("outcome") if isinstance(sig.get("outcome"), dict) else {}
    gross = outcome.get("gross_r")
    if finite(gross):
        return float(gross)
    r_val = outcome.get("r")
    cost = outcome.get("cost_r")
    if finite(r_val) and finite(cost):
        return float(r_val) + float(cost)
    return None


def _equity_curve(records: list[dict]) -> list[dict]:
    ordered = sorted(records, key=accuracy_mod._chrono_key)
    cum = 0.0
    out = []
    for sig in ordered:
        outcome = sig.get("outcome") if isinstance(sig.get("outcome"), dict) else {}
        r_val = outcome.get("r")
        if not finite(r_val):
            continue
        cum += float(r_val)
        out.append({
            "t": (outcome.get("exit_at_utc") or sig.get("known_at_utc")
                  or sig.get("created_at_utc")),
            "r": round(cum, 4),
        })
    return out


def _matched_payload(records: list[dict], *, source: str) -> dict:
    st = accuracy_mod.group_stats(records, source=source)
    gross_vals = [g for g in (_gross_r(s) for s in records) if g is not None]
    rs = [float((s.get("outcome") or {}).get("r")) for s in records
          if finite((s.get("outcome") or {}).get("r"))]
    avg_gross = accuracy_mod._mean(gross_vals)
    return {
        "n": st["n"],
        "hit": st["hit_rate"],
        "avg_r_gross": round(avg_gross, 4) if avg_gross is not None else None,
        "avg_r_net": st["avg_r"],
        "total_r_net": round(sum(rs), 4) if rs else 0.0,
        "max_dd_r": st["max_dd_r"],
        "oos_n": st["oos_n"],
        "oos_avg_r_net": st["oos_avg_r"],
        "verdict": st["verdict"],
        "ci_low": st["avg_r_ci95"][0],
        "ci95": st["avg_r_ci95"],
        "hit_rate_ci": st["hit_rate_ci"],
        "oos_hit_rate": st["oos_hit_rate"],
        "costs_measured": st["costs_measured"],
        "caveat": st["caveat"],
    }


def build_whatif(signals: list[dict], *, rule: str | None = None,
                 symbol: str | None = None, session: str | None = None,
                 vol: str | None = None, regime: str | None = None,
                 tf: str | None = None, source: str = "all") -> dict:
    src = _normalize_source(source)
    pool = _closed_pool(signals, src)
    vol_of = _vol_map(pool)

    def _session_of(sig: dict) -> str | None:
        return accuracy_mod._session_of(sig)

    def _uniq(values) -> list[str]:
        return sorted({v for v in values if v})

    available = {
        "rules": _uniq(str(s.get("rule_id") or "") for s in pool),
        "symbols": _uniq(str(s.get("symbol") or "").upper() for s in pool),
        "sessions": _uniq(_session_of(s) for s in pool),
        "vol": _uniq(vol_of.get(id(s)) for s in pool),
        "regimes": _uniq(_regime_of(s) for s in pool),
        "tfs": _uniq(str(s.get("tf") or "").lower() for s in pool),
    }
    omitted = []
    if not available["regimes"]:
        omitted.append("regime")
    if not available["vol"]:
        omitted.append("vol")
    if omitted:
        available["omitted"] = omitted

    rule_f = str(rule).strip() if rule and str(rule).strip() else None
    symbol_f = str(symbol).strip().upper() if symbol and str(symbol).strip() else None
    tf_f = str(tf).strip().lower() if tf and str(tf).strip() else None
    session_f = str(session).strip().lower() if session and str(session).strip() else None
    vol_f = str(vol).strip().lower() if vol and str(vol).strip() else None
    regime_f = str(regime).strip().lower() if regime and str(regime).strip() else None
    if session_f and session_f not in SESSION_VALUES:
        raise LabError(f"session должен быть одним из: {', '.join(SESSION_VALUES)}")
    if vol_f and vol_f not in VOL_VALUES:
        raise LabError(f"vol должен быть одним из: {', '.join(VOL_VALUES)}")
    if regime_f and regime_f not in REGIME_VALUES:
        raise LabError(f"regime должен быть одним из: {', '.join(REGIME_VALUES)}")
    if regime_f and not available["regimes"]:
        raise LabError(
            "срез по режиму недоступен: в журнале нет поля режима "
            "(context.regime/trend/htf_bias) — режим не записан при создании "
            "сигналов; доступны срезы: rule, symbol, session, vol, tf, source",
            status_code=400, code="regime_unavailable")
    if vol_f and not available["vol"]:
        raise LabError(
            "срез по волатильности недоступен: в журнале нет context.atr и "
            "entry.price для расчёта ATR/цены",
            status_code=400, code="vol_unavailable")

    filters = {
        "rule": rule_f, "symbol": symbol_f, "session": session_f,
        "vol": vol_f, "regime": regime_f, "tf": tf_f, "source": src,
    }

    combos = 1
    for dim in (available["rules"], available["symbols"], available["sessions"],
                available["vol"], available["regimes"], available["tfs"]):
        combos *= max(1, len(dim))

    matched_records: list[dict] = []
    for sig in pool:
        if rule_f and str(sig.get("rule_id") or "") != rule_f:
            continue
        if symbol_f and str(sig.get("symbol") or "").upper() != symbol_f:
            continue
        if tf_f and str(sig.get("tf") or "").lower() != tf_f:
            continue
        if session_f and _session_of(sig) != session_f:
            continue
        if vol_f and vol_of.get(id(sig)) != vol_f:
            continue
        if regime_f and _regime_of(sig) != regime_f:
            continue
        matched_records.append(sig)

    matched = _matched_payload(matched_records, source=src)
    equity = _equity_curve(matched_records)

    note_parts = [
        "Срез по закрытым сигналам журнала (status closed_*, outcome.r).",
        "Вердикт и 95% CI — по тем же гейтам, что desk/accuracy.py "
        "(active: n≥30, oos_n≥10, avg_r_net>0, oos_avg_r_net>0, hit>0, "
        "нижняя граница bootstrap CI>0; probation при avg_r>0; no_edge "
        "при avg_r≤0; insufficient при малой выборке).",
        "Сессии UTC — как в core/sessions.py (asia 0–7, london 7–13, "
        "ny 13–21, off 21–24).",
        "vol — тертили ATR/цена в % внутри (rule, symbol, tf), как в "
        "accuracy.build_slices: low ≤ cut_low, high > cut_high, иначе mid "
        "(<3 значений в группе → mid).",
        "regime — context.regime/trend/htf_bias; если в журнале его нет, "
        "срез не считается и regime-фильтр отклоняется (400).",
        "hit — доля целей (reason=tp), 0..1; max_dd_r — максимальная "
        "просадка накопленного net R (≤0).",
    ]
    if omitted:
        note_parts.append("Недоступные срезы: " + ", ".join(omitted) + ".")
    return {
        "filters": filters,
        "available": available,
        "total_in_journal": len(signals),
        "closed_in_journal": len(pool),
        "matched": matched,
        "combos_tested": combos,
        "multiple_testing_note": MULTIPLE_TESTING_NOTE,
        "equity": equity,
        "note": " ".join(note_parts),
    }


@router.get("/whatif")
def api_lab_whatif(rule: str | None = None, symbol: str | None = None,
                   session: str | None = None, vol: str | None = None,
                   regime: str | None = None, tf: str | None = None,
                   source: str | None = None):
    try:
        src = _normalize_source(source)
        signals = _journal_signals()
        filters_key = json.dumps(
            [rule, symbol, session, vol, regime, tf, src], ensure_ascii=False)
        key = f"whatif|{journal_mod.journal_version()}|{filters_key}"
        cached = _cache_get(key)
        if cached is not None:
            return cached
        payload = build_whatif(
            signals, rule=rule, symbol=symbol, session=session, vol=vol,
            regime=regime, tf=tf, source=src)
        _cache_put(key, payload, _env_float("LD_LAB_CACHE_TTL", CACHE_TTL_DEFAULT))
        return payload
    except LabError as exc:
        return _err(exc)


# ── 3. Карта часов / дней недели ───────────────────────────────────────────

def build_heatmap(signals: list[dict], *, rule: str | None = None,
                  symbol: str | None = None, source: str = "backtest") -> dict:
    src = _normalize_source(source)
    if src == "all":
        src = "backtest"
    pool = _closed_pool(signals, src)
    rule_f = str(rule).strip() if rule and str(rule).strip() else None
    symbol_f = str(symbol).strip().upper() if symbol and str(symbol).strip() else None
    if rule_f:
        pool = [s for s in pool if str(s.get("rule_id") or "") == rule_f]
    if symbol_f:
        pool = [s for s in pool
                if str(s.get("symbol") or "").upper() == symbol_f]

    hours: dict[int, list[float]] = {h: [] for h in range(24)}
    dows: dict[int, list[float]] = {d: [] for d in range(1, 8)}
    for sig in pool:
        dt = accuracy_mod._entry_dt(sig)
        outcome = sig.get("outcome") if isinstance(sig.get("outcome"), dict) else {}
        r_val = outcome.get("r")
        if dt is None or not finite(r_val):
            continue
        hours[dt.hour].append((float(r_val), outcome.get("reason") == "tp"))
        dows[dt.isoweekday()].append((float(r_val), outcome.get("reason") == "tp"))

    def _row(items: list[tuple[float, bool]]) -> dict:
        n = len(items)
        if not n:
            return {"n": 0, "hit": None, "avg_r_net": None}
        hits = sum(1 for _, hit in items if hit)
        return {
            "n": n,
            "hit": round(hits / n, 4),
            "avg_r_net": round(sum(r for r, _ in items) / n, 4),
        }

    rows = [{"hour": h, **_row(hours[h])} for h in range(24)]
    dow = [{"dow": d, **_row(dows[d])} for d in range(1, 8)]
    return {
        "rows": rows,
        "dow": dow,
        "note": (
            "Час и день недели — время входа UTC (known_at_utc, иначе "
            "created_at_utc/bar_time); день недели 1=Пн … 7=Вс. "
            f"Источник: {src}. Ячейки с малой n — шум; перебор часов/дней "
            "сам по себе создаёт ложные «закономерности» (multiple testing)."
        ),
    }


@router.get("/heatmap")
def api_lab_heatmap(rule: str | None = None, symbol: str | None = None,
                    source: str | None = None):
    try:
        src = _normalize_source(source or "backtest")
        signals = _journal_signals()
        key = (f"heatmap|{journal_mod.journal_version()}|"
               f"{rule or ''}|{str(symbol or '').upper()}|{src}")
        cached = _cache_get(key)
        if cached is not None:
            return cached
        payload = build_heatmap(signals, rule=rule, symbol=symbol, source=src)
        _cache_put(key, payload, _env_float("LD_LAB_CACHE_TTL", CACHE_TTL_DEFAULT))
        return payload
    except LabError as exc:
        return _err(exc)


# ── 4. Режим рынка ─────────────────────────────────────────────────────────

MACRO_TICKERS = (
    {"key": "VIX", "label": "VIX", "ticker": "^VIX"},
    {"key": "DXY", "label": "DXY", "ticker": "DX-Y.NYB"},
    {"key": "US10Y", "label": "US10Y", "ticker": "^TNX"},
    {"key": "XAU", "label": "Золото", "ticker": "GC=F"},
    {"key": "BTC", "label": "BTC", "ticker": "BTC-USD"},
)


def _df_closes(df: Any) -> list[float]:
    closes: list[float] = []
    if df is None:
        return closes
    try:
        for _, row in df.iterrows():
            val = row.get("close")
            if val is None:
                val = row.get("Close")
            if finite(val) and float(val) > 0:
                closes.append(float(val))
    except Exception:
        return []
    return closes


def _default_macro_fetcher(ticker: str) -> dict:
    from liquidity_desk.data.providers import fetch
    df = fetch(ticker, "1d", "3mo", prefer="yahoo")
    attrs = getattr(df, "attrs", {}) or {}
    return {
        "closes": _df_closes(df),
        "provider": attrs.get("provider"),
        "stale": bool(attrs.get("stale")),
    }


_macro_fetcher = _default_macro_fetcher


def _chg_pct(closes: list[float], back: int) -> float | None:
    if len(closes) <= back:
        return None
    ref = closes[-1 - back]
    if ref <= 0:
        return None
    return round((closes[-1] / ref - 1.0) * 100.0, 2)


def _fetch_macro_rows(fetcher) -> tuple[list[dict], list[str]]:
    warnings: list[str] = []
    rows: list[dict] = []
    for spec in MACRO_TICKERS:
        ticker = spec["ticker"]
        row = {
            "key": spec["key"], "label": spec["label"], "ticker": ticker,
            "value": None, "chg_1d_pct": None, "chg_1w_pct": None,
            "note": None, "provider": None, "stale": None,
        }
        try:
            data = fetcher(ticker)
        except Exception as exc:
            row["note"] = f"нет данных: {type(exc).__name__}: {str(exc)[:120]}"
            warnings.append(f"макро {ticker}: {row['note']}")
            rows.append(row)
            continue
        if not isinstance(data, dict):
            row["note"] = "нет данных: провайдер вернул пустой ответ"
            warnings.append(f"макро {ticker}: {row['note']}")
            rows.append(row)
            continue
        closes = [float(c) for c in (data.get("closes") or []) if finite(c)]
        provider = data.get("provider")
        stale = data.get("stale")
        row["provider"] = provider
        row["stale"] = bool(stale) if stale is not None else None
        if not closes:
            row["note"] = "нет данных: пустой ряд закрытий"
            warnings.append(f"макро {ticker}: {row['note']}")
            rows.append(row)
            continue
        row["value"] = round(closes[-1], 4)
        row["chg_1d_pct"] = _chg_pct(closes, 1)
        row["chg_1w_pct"] = _chg_pct(closes, 5)
        parts = [f"источник: {provider or '—'}"]
        if row["stale"]:
            parts.append("кэш провайдера устарел (stale)")
        row["note"] = "; ".join(parts)
        rows.append(row)
    return rows, warnings


def _watchlist_symbols() -> list[str]:
    out: list[str] = []
    try:
        settings = settings_mod.load_settings()
        for item in settings.get("watchlist") or []:
            sym = item.get("symbol") if isinstance(item, dict) else str(item)
            sym = str(sym or "").upper()
            if sym and sym not in out:
                out.append(sym)
    except Exception:
        pass
    return out


def _symbol_regime_row(sym: str, now_dt: datetime) -> tuple[dict, dict]:
    m15 = context_mod.load_bars(sym, "15m", allow_network=False, now=now_dt)
    d1 = context_mod.load_bars(sym, "1d", allow_network=False, now=now_dt)
    bars = m15.get("bars") or []
    daily = d1.get("bars") or []
    price = float(bars[-1]["close"]) if bars else (
        float(daily[-1]["close"]) if daily else None)
    chg_1d = None
    if bars and len(bars) >= 2 and price is not None:
        target_ts = bars[-1]["time"] - 86400
        ref = None
        for b in bars:
            if b["time"] <= target_ts:
                ref = b
        if ref is not None and ref["close"] > 0:
            chg_1d = round((price / ref["close"] - 1.0) * 100.0, 2)
    if chg_1d is None and len(daily) >= 2 and daily[-2]["close"] > 0 and price:
        chg_1d = round((price / daily[-2]["close"] - 1.0) * 100.0, 2)
    chg_1w = None
    if len(daily) >= 6 and daily[-6]["close"] > 0:
        chg_1w = round((daily[-1]["close"] / daily[-6]["close"] - 1.0) * 100.0, 2)
    elif bars and len(bars) >= 2 and price is not None:
        target_ts = bars[-1]["time"] - 7 * 86400
        ref = None
        for b in bars:
            if b["time"] <= target_ts:
                ref = b
        if ref is not None and ref["close"] > 0:
            chg_1w = round((price / ref["close"] - 1.0) * 100.0, 2)

    atr_vals = context_mod._atr_series(bars, 14) if bars else []
    atr_val = atr_vals[-1] if atr_vals else None
    atr_pct = None
    atr_pctile = None
    if atr_val is not None and price:
        atr_pct = round(atr_val / price * 100.0, 3)
    if len(atr_vals) >= 20:
        atr_pctile = context_mod._percentile_rank(atr_vals[-100:], atr_val)

    regime = None
    if bars and len(bars) >= 50 and price is not None:
        closes = [b["close"] for b in bars]
        ema_fast = context_mod._ema(closes, 50)[-1]
        ema_slow = context_mod._ema(closes, 200)[-1] if len(closes) >= 200 else None
        if ema_slow is not None:
            if price > ema_fast > ema_slow:
                regime = "trend_up"
            elif price < ema_fast < ema_slow:
                regime = "trend_down"
            else:
                regime = "range"
        elif price > ema_fast:
            regime = "trend_up"
        elif price < ema_fast:
            regime = "trend_down"
        else:
            regime = "range"

    row = {
        "symbol": sym,
        "price": round(price, 6) if price is not None else None,
        "chg_1d_pct": chg_1d,
        "chg_1w_pct": chg_1w,
        "atr_pct": atr_pct,
        "atr_percentile": atr_pctile,
        "regime": regime,
    }
    try:
        fresh = context_mod.instrument_freshness(sym, allow_network=False, now=now_dt)
    except Exception:
        fresh = {"provider": None, "stale": True, "age_sec": None}
    source = {
        "symbol": sym,
        "provider": fresh.get("provider"),
        "stale": bool(fresh.get("stale")),
        "age_sec": fresh.get("age_sec"),
    }
    return row, source


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 3 or len(ys) != n:
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if dx <= 0 or dy <= 0:
        return None
    return round(num / (dx * dy), 3)


def _correlations(symbols: list[str], now_dt: datetime) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    cutoff = now_dt.timestamp() - 30 * 86400
    hourly: dict[str, dict[int, float]] = {}
    for sym in symbols:
        data = context_mod.load_bars(sym, "15m", allow_network=False, now=now_dt)
        bars = [b for b in (data.get("bars") or [])
                if b["time"] >= cutoff and finite(b.get("close")) and b["close"] > 0]
        series: dict[int, float] = {}
        for b in bars:
            t = int(b["time"])
            series[t - (t % 3600)] = float(b["close"])
        if len(series) >= 30:
            hourly[sym] = series
    used = [s for s in symbols if s in hourly]
    result = {"window": "30d", "tf": "H1", "symbols": used, "matrix": []}
    if len(used) < 2:
        warnings.append("корреляции: в кэше 15m недостаточно данных "
                        "(нужно ≥2 символа и ≥30 часовых баров за 30 дней)")
        return result, warnings
    common = sorted(set.intersection(*(set(hourly[s]) for s in used)))
    if len(common) < 21:
        warnings.append("корреляции: мало общих часовых баров за 30 дней")
        result["symbols"] = []
        return result, warnings
    returns: dict[str, list[float]] = {}
    for sym in used:
        closes = [hourly[sym][h] for h in common]
        returns[sym] = [closes[i] / closes[i - 1] - 1.0
                        for i in range(1, len(closes))]
    matrix = []
    for a in used:
        row = []
        for b in used:
            if a == b:
                row.append(1.0)
            else:
                row.append(_pearson(returns[a], returns[b]))
        matrix.append(row)
    result["matrix"] = matrix
    return result, warnings


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _risk_gauge(macro_by_key: dict[str, dict]) -> dict:
    vix = macro_by_key.get("VIX") or {}
    dxy = macro_by_key.get("DXY") or {}
    xau = macro_by_key.get("XAU") or {}
    btc = macro_by_key.get("BTC") or {}

    vix_val = vix.get("value")
    vix_chg = vix.get("chg_1d_pct")
    dxy_chg = dxy.get("chg_1d_pct")
    xau_chg = xau.get("chg_1d_pct")
    btc_chg = btc.get("chg_1d_pct")

    c_vix_level = (_clamp((20.0 - float(vix_val)) * 1.5, -25.0, 15.0)
                   if finite(vix_val) else 0.0)
    c_vix_chg = (_clamp(-float(vix_chg) * 0.8, -10.0, 10.0)
                 if finite(vix_chg) else 0.0)
    c_dxy = (_clamp(-float(dxy_chg) * 2.0, -10.0, 10.0)
             if finite(dxy_chg) else 0.0)
    c_btc = (_clamp(float(btc_chg) * 0.5, -10.0, 10.0)
             if finite(btc_chg) else 0.0)
    c_gold = (_clamp(-float(xau_chg) * 1.5, -8.0, 8.0)
              if finite(xau_chg) else 0.0)

    components = [
        {"name": "VIX: уровень", "key": "vix_level", "value": vix_val,
         "contribution": round(c_vix_level, 2),
         "formula": "(20 − VIX)×1.5, в пределах [−25, +15]; низкий VIX — risk-on"},
        {"name": "VIX: изменение за день", "key": "vix_change",
         "value": vix_chg, "contribution": round(c_vix_chg, 2),
         "formula": "−(ΔVIX за день)×0.8, в пределах [−10, +10]"},
        {"name": "DXY: изменение за день", "key": "dxy_change",
         "value": dxy_chg, "contribution": round(c_dxy, 2),
         "formula": "−(ΔDXY за день)×2.0, в пределах [−10, +10]; рост доллара — risk-off"},
        {"name": "BTC: изменение за день", "key": "btc_change",
         "value": btc_chg, "contribution": round(c_btc, 2),
         "formula": "(ΔBTC за день)×0.5, в пределах [−10, +10]"},
        {"name": "Золото: изменение за день", "key": "gold_change",
         "value": xau_chg, "contribution": round(c_gold, 2),
         "formula": "−(Δзолота за день)×1.5, в пределах [−8, +8]; рост золота — risk-off"},
    ]
    for comp in components:
        if comp["value"] is None:
            comp["contribution"] = 0.0
            comp["formula"] += "; нет данных — вклад 0"
    total = sum(float(c["contribution"]) for c in components)
    score = round(_clamp(50.0 + total, 0.0, 100.0), 1)
    if score >= 65.0:
        label = "risk_on"
    elif score <= 35.0:
        label = "risk_off"
    else:
        label = "neutral"
    return {
        "score": score,
        "label": label,
        "components": components,
        "note": (
            "Оценка аппетита к риску 0..100: 50 — нейтрально, ≥65 risk-on, "
            "≤35 risk-off. score = 50 + сумма вкладов (VIX уровень и "
            "дневное изменение, DXY, BTC, золото), ограничено [0, 100]. "
            "Это прозрачная эвристика по дневным изменениям, не прогноз."
        ),
    }


def build_regime(*, now: Any = None, symbols: list[str] | None = None,
                 macro_fetcher=None) -> dict:
    now_dt = utc_now(now)
    fetcher = macro_fetcher or _macro_fetcher
    syms = list(symbols) if symbols is not None else _watchlist_symbols()
    macro, warnings = _fetch_macro_rows(fetcher)
    macro_by_key = {row["key"]: row for row in macro}

    symbol_rows: list[dict] = []
    sources: list[dict] = []
    for sym in syms:
        try:
            row, src = _symbol_regime_row(sym, now_dt)
        except Exception as exc:
            warnings.append(f"{sym}: {type(exc).__name__}: {exc}")
            row = {"symbol": sym, "price": None, "chg_1d_pct": None,
                   "chg_1w_pct": None, "atr_pct": None, "atr_percentile": None,
                   "regime": None}
            src = {"symbol": sym, "provider": None, "stale": True, "age_sec": None}
        if row["price"] is None:
            warnings.append(f"{sym}: нет свечей в кэше (price=null)")
        symbol_rows.append(row)
        sources.append(src)

    correlations, corr_warnings = _correlations(syms, now_dt)
    warnings.extend(corr_warnings)

    return {
        "as_of": iso_utc(now_dt),
        "symbols": symbol_rows,
        "macro": macro,
        "risk_gauge": _risk_gauge(macro_by_key),
        "correlations": correlations,
        "sources": sources,
        "warnings": warnings,
    }


@router.get("/regime")
def api_lab_regime():
    try:
        now_dt = utc_now()
        syms = _watchlist_symbols()
        key = "regime|" + ",".join(syms)
        cached = _cache_get(key)
        if cached is not None:
            return cached
        payload = build_regime(now=now_dt, symbols=syms)
        ttl = _env_float("LD_LAB_REGIME_TTL", REGIME_TTL_DEFAULT)
        _cache_put(key, payload, ttl)
        return payload
    except Exception as exc:
        return JSONResponse({"error": f"{type(exc).__name__}: {exc}",
                             "code": "internal_error"}, status_code=500)


# ── 5. Монте-Карло ─────────────────────────────────────────────────────────

def _percentile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = (q / 100.0) * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(sorted_vals[lo])
    frac = pos - lo
    return float(sorted_vals[lo]) * (1.0 - frac) + float(sorted_vals[hi]) * frac


def simulate_montecarlo(*, winrate: float, avg_win_r: float, avg_loss_r: float,
                        n_trades: int, deposit: float = 1000.0,
                        risk_pct: float = 1.0, runs: int = 2000,
                        seed: int = 42, ruin_pct: float = 100.0) -> dict:
    if not finite(winrate) or not (0.0 <= float(winrate) <= 1.0):
        raise LabError("winrate должен быть в [0, 1]")
    if not finite(avg_win_r) or float(avg_win_r) <= 0:
        raise LabError("avg_win_r должен быть > 0")
    if not finite(avg_loss_r) or float(avg_loss_r) == 0:
        raise LabError("avg_loss_r должен быть ненулевым (обычно отрицательный)")
    if not finite(n_trades) or int(n_trades) < 1 or int(n_trades) > 10000:
        raise LabError("n_trades должен быть целым в [1, 10000]")
    if not finite(deposit) or float(deposit) <= 0:
        raise LabError("deposit должен быть > 0")
    if not finite(risk_pct) or not (0.0 < float(risk_pct) <= 100.0):
        raise LabError("risk_pct должен быть в (0, 100]")
    if not finite(runs) or int(runs) < 1 or int(runs) > 50000:
        raise LabError("runs должен быть целым в [1, 50000]")
    if not finite(ruin_pct) or not (0.0 < float(ruin_pct) <= 100.0):
        raise LabError("ruin_pct должен быть в (0, 100]")

    winrate_f = float(winrate)
    win_r = float(avg_win_r)
    loss_note = None
    if float(avg_loss_r) > 0:
        loss_r = -float(avg_loss_r)
        loss_note = ("avg_loss_r передан положительным — интерпретирован "
                     "как −|avg_loss_r|")
    else:
        loss_r = float(avg_loss_r)
    n_trades_i = int(n_trades)
    deposit_f = float(deposit)
    risk_f = float(risk_pct)
    runs_i = int(runs)
    seed_i = int(seed)
    ruin_f = float(ruin_pct)

    rng = random.Random(seed_i)
    totals: list[float] = []
    max_dds: list[float] = []
    ruins = 0
    for _ in range(runs_i):
        equity = deposit_f
        peak = deposit_f
        max_dd = 0.0
        ruined = False
        total_r = 0.0
        for _ in range(n_trades_i):
            r_mult = win_r if rng.random() < winrate_f else loss_r
            risk_amount = equity * risk_f / 100.0
            equity += risk_amount * r_mult
            total_r += r_mult
            if equity > peak:
                peak = equity
            dd = (peak - equity) / peak * 100.0 if peak > 0 else 100.0
            if dd > max_dd:
                max_dd = dd
            if equity <= 0 or dd >= ruin_f:
                ruined = True
                if equity <= 0:
                    max_dd = 100.0
                break
        totals.append(total_r)
        max_dds.append(max_dd)
        if ruined:
            ruins += 1

    sorted_totals = sorted(totals)
    sorted_dds = sorted(max_dds)
    mean_r = sum(totals) / runs_i
    median_r = _percentile(sorted_totals, 50.0)
    p5_r = _percentile(sorted_totals, 5.0)
    p95_r = _percentile(sorted_totals, 95.0)
    p_profit = sum(1 for t in totals if t > 0) / runs_i
    p_dd_gt_10 = sum(1 for d in max_dds if d > 10.0) / runs_i
    median_max_dd = _percentile(sorted_dds, 50.0)

    lo_t, hi_t = sorted_totals[0], sorted_totals[-1]
    if hi_t - lo_t < 1e-9:
        histogram = [{"bin": round(lo_t, 2), "lo": round(lo_t, 2),
                      "hi": round(hi_t, 2), "count": runs_i}]
    else:
        width = (hi_t - lo_t) / MC_HISTOGRAM_BINS
        counts = [0] * MC_HISTOGRAM_BINS
        for val in totals:
            idx = int((val - lo_t) / width)
            if idx >= MC_HISTOGRAM_BINS:
                idx = MC_HISTOGRAM_BINS - 1
            if idx < 0:
                idx = 0
            counts[idx] += 1
        histogram = []
        for i in range(MC_HISTOGRAM_BINS):
            b_lo = lo_t + i * width
            b_hi = lo_t + (i + 1) * width
            histogram.append({
                "bin": round((b_lo + b_hi) / 2.0, 2),
                "lo": round(b_lo, 2),
                "hi": round(b_hi, 2),
                "count": counts[i],
            })

    note = (
        "Модель: независимые сделки; выигрыш с вероятностью winrate даёт "
        "avg_win_r, проигрыш — avg_loss_r (net R); риск — risk_pct% от "
        "текущего капитала (компаундинг). Руина: просадка от пика ≥ "
        "ruin_pct% или капитал ≤ 0; симуляция останавливается на руине. "
        "Детерминировано при фиксированном seed (stdlib random, без numpy). "
        "Допущение независимости сделок — упрощение: серии убытков и "
        "корреляции модель не учитывает."
    )
    if loss_note:
        note = f"{loss_note}. {note}"
    return {
        "params": {
            "winrate": winrate_f,
            "avg_win_r": win_r,
            "avg_loss_r": loss_r,
            "n_trades": n_trades_i,
            "deposit": deposit_f,
            "risk_pct": risk_f,
            "runs": runs_i,
            "seed": seed_i,
            "ruin_pct": ruin_f,
        },
        "stats": {
            "mean_r": round(mean_r, 4),
            "median_r": round(median_r, 4),
            "p5_r": round(p5_r, 4),
            "p95_r": round(p95_r, 4),
            "p_profit": round(p_profit, 4),
            "p_dd_gt_10pct": round(p_dd_gt_10, 4),
            "p_ruin": round(ruins / runs_i, 4),
            "median_max_dd_pct": round(median_max_dd, 2),
        },
        "histogram": histogram,
        "note": note,
    }


def _stats_from_journal(rule: str, symbol: str | None,
                        signals: list[dict]) -> dict:
    closed = [s for s in _closed_pool(signals, "backtest")
              if str(s.get("rule_id") or "") == rule
              and (not symbol
                   or str(s.get("symbol") or "").upper() == symbol.upper())]
    if not closed:
        raise LabError(
            f"нет закрытых backtest-сигналов для rule={rule}"
            + (f", symbol={symbol}" if symbol else ""),
            status_code=404, code="not_found")
    st = accuracy_mod.group_stats(closed, source="backtest")
    rs = [float((s.get("outcome") or {}).get("r")) for s in closed
          if finite((s.get("outcome") or {}).get("r"))]
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]
    if not wins:
        raise LabError(f"в выборке rule={rule} нет прибыльных сделок — "
                       "Монте-Карло не построить", status_code=400)
    if not losses:
        raise LabError(f"в выборке rule={rule} нет убыточных сделок — "
                       "Монте-Карло не построить", status_code=400)
    return {
        "n": st["n"],
        "winrate": round(len(wins) / len(rs), 4),
        "avg_win_r": round(sum(wins) / len(wins), 4),
        "avg_loss_r": round(sum(losses) / len(losses), 4),
        "hit_rate": st["hit_rate"],
        "avg_r_net": st["avg_r"],
        "verdict": st["verdict"],
        "caveat": st["caveat"],
    }


@router.post("/montecarlo")
async def api_lab_montecarlo(request: Request):
    try:
        raw = await request.body()
        if not raw:
            raise LabError("пустое тело запроса: нужен JSON-объект")
        try:
            body = json.loads(raw)
        except Exception:
            raise LabError("невалидный JSON в теле запроса")
        if not isinstance(body, dict):
            raise LabError("тело запроса должно быть JSON-объектом")

        runs = _parse_int(body.get("runs"), "runs", default=2000)
        seed = _parse_int(body.get("seed"), "seed", default=42)
        ruin_pct = _parse_num(body.get("ruin_pct"), "ruin_pct",
                              required=False)
        deposit = _parse_num(body.get("deposit"), "deposit", required=False)
        risk_pct = _parse_num(body.get("risk_pct"), "risk_pct", required=False)
        ruin_v = 100.0 if ruin_pct is None else ruin_pct
        deposit_v = 1000.0 if deposit is None else deposit
        risk_v = 1.0 if risk_pct is None else risk_pct

        rule = str(body.get("rule") or "").strip()
        symbol = str(body.get("symbol") or "").strip().upper() or None
        journal_stats = None
        if rule:
            signals = _journal_signals()
            journal_stats = _stats_from_journal(rule, symbol, signals)
            winrate = journal_stats["winrate"]
            avg_win_r = journal_stats["avg_win_r"]
            avg_loss_r = journal_stats["avg_loss_r"]
            n_trades = _parse_int(body.get("n_trades"), "n_trades",
                                  default=journal_stats["n"])
        else:
            if body.get("winrate") is None:
                raise LabError("нужен winrate или rule")
            winrate = _parse_num(body.get("winrate"), "winrate")
            avg_win_r = _parse_num(body.get("avg_win_r"), "avg_win_r")
            avg_loss_r = _parse_num(body.get("avg_loss_r"), "avg_loss_r")
            n_trades = _parse_int(body.get("n_trades"), "n_trades")

        payload = simulate_montecarlo(
            winrate=winrate, avg_win_r=avg_win_r, avg_loss_r=avg_loss_r,
            n_trades=n_trades, deposit=deposit_v, risk_pct=risk_v,
            runs=runs, seed=seed, ruin_pct=ruin_v)
        if journal_stats is not None:
            payload["params"]["rule"] = rule
            payload["params"]["symbol"] = symbol
            payload["params"]["journal_stats"] = journal_stats
            payload["note"] = (
                f"Статистика взята из журнала (закрытые backtest-сигналы "
                f"rule={rule}"
                + (f", symbol={symbol}" if symbol else "")
                + f", n={journal_stats['n']}): winrate={journal_stats['winrate']}, "
                f"avg_win_r={journal_stats['avg_win_r']}, "
                f"avg_loss_r={journal_stats['avg_loss_r']} (net R). "
                + payload["note"])
        return payload
    except LabError as exc:
        return _err(exc)


# ── 6. Форвард-кривая ──────────────────────────────────────────────────────

def build_forward_curve(signals: list[dict], *, now: Any = None) -> dict:
    now_dt = utc_now(now)
    forward = [s for s in signals if not accuracy_mod._source_match(s, "backtest")]
    closed_sigs = []
    open_sigs = []
    for sig in forward:
        status = str(sig.get("status") or "")
        outcome = sig.get("outcome") if isinstance(sig.get("outcome"), dict) else None
        if status in CLOSED_STATUSES and outcome and finite(outcome.get("r")):
            closed_sigs.append(sig)
        elif status not in CLOSED_STATUSES:
            open_sigs.append(sig)

    def _exit_ts(sig: dict) -> str:
        outcome = sig.get("outcome") if isinstance(sig.get("outcome"), dict) else {}
        return str(outcome.get("exit_at_utc") or sig.get("known_at_utc")
                   or sig.get("created_at_utc") or "")

    closed_sigs.sort(key=lambda s: (_exit_ts(s), str(s.get("id") or "")))
    closed = []
    equity = []
    cum = 0.0
    peak = 0.0
    max_dd = 0.0
    for sig in closed_sigs:
        outcome = sig.get("outcome") or {}
        r_val = float(outcome["r"])
        cum += r_val
        peak = max(peak, cum)
        max_dd = min(max_dd, cum - peak)
        t = _exit_ts(sig) or None
        closed.append({
            "t": t,
            "rule": sig.get("rule_id"),
            "symbol": sig.get("symbol"),
            "r": round(r_val, 4),
        })
        equity.append({"t": t, "r": round(cum, 4)})

    open_rows = []
    for sig in sorted(open_sigs, key=lambda s: (
            str(s.get("known_at_utc") or s.get("created_at_utc") or ""),
            str(s.get("id") or ""))):
        entry_raw = sig.get("entry") if isinstance(sig.get("entry"), dict) else {}
        inv_raw = (sig.get("invalidation")
                   if isinstance(sig.get("invalidation"), dict) else {})
        targets = sig.get("targets") if isinstance(sig.get("targets"), list) else []
        entry = entry_raw.get("price")
        stop = inv_raw.get("price")
        target = None
        for tgt in targets:
            if isinstance(tgt, dict) and finite(tgt.get("price")):
                target = tgt.get("price")
                break
        side = str(sig.get("direction") or "").lower() or None
        entry_f = float(entry) if finite(entry) else None
        stop_f = float(stop) if finite(stop) else None
        target_f = float(target) if finite(target) else None
        sym = str(sig.get("symbol") or "").upper()
        price = None
        price_source = None
        if sym:
            try:
                data = context_mod.load_bars(sym, "15m", allow_network=False,
                                             now=now_dt)
                bars = data.get("bars") or []
                if bars and finite(bars[-1].get("close")):
                    price = float(bars[-1]["close"])
                    price_source = "cache"
            except Exception:
                price = None
        ref_price = price if price is not None else entry_f
        if price is None:
            price_source = "entry" if entry_f is not None else None
        dist_stop = None
        dist_target = None
        if (entry_f is not None and stop_f is not None and side in ("long", "short")
                and ref_price is not None):
            risk = abs(entry_f - stop_f)
            if risk > 0:
                sign = 1.0 if side == "long" else -1.0
                dist_stop = round((ref_price - stop_f) * sign / risk, 3)
                if target_f is not None:
                    dist_target = round((target_f - ref_price) * sign / risk, 3)
        open_rows.append({
            "rule": sig.get("rule_id"),
            "symbol": sym or None,
            "entry": entry_f,
            "stop": stop_f,
            "target": target_f,
            "side": side,
            "dist_to_stop_r": dist_stop,
            "dist_to_target_r": dist_target,
            "opened_utc": (sig.get("known_at_utc") or sig.get("detected_at_utc")
                           or sig.get("created_at_utc")),
            "price": round(ref_price, 6) if ref_price is not None else None,
            "price_source": price_source,
        })

    backtest_rs = [float((s.get("outcome") or {}).get("r"))
                   for s in _closed_pool(signals, "backtest")
                   if finite((s.get("outcome") or {}).get("r"))]
    backtest_avg = (round(sum(backtest_rs) / len(backtest_rs), 4)
                    if backtest_rs else None)
    return {
        "closed": closed,
        "equity": equity,
        "open": open_rows,
        "summary": {
            "n_closed": len(closed),
            "total_r": round(cum, 4),
            "max_dd_r": round(max_dd, 4),
            "n_open": len(open_rows),
        },
        "backtest_avg_r_net": backtest_avg,
        "note": (
            "Только форвардные сигналы (source≠backtest) из журнала; "
            "backtest_avg_r_net — средний net R закрытых backtest-сигналов "
            "для сравнения. dist_to_stop_r / dist_to_target_r считаются от "
            "последней цены в кэше 15m (price_source=cache), а если кэша нет — "
            "от цены входа (price_source=entry). max_dd_r ≤ 0 — просадка "
            "накопленного net R."
        ),
    }


@router.get("/forward-curve")
def api_lab_forward_curve():
    try:
        signals = _journal_signals()
        key = f"fwdcurve|{journal_mod.journal_version()}"
        cached = _cache_get(key)
        if cached is not None:
            return cached
        payload = build_forward_curve(signals)
        _cache_put(key, payload, 60.0)
        return payload
    except Exception as exc:
        return JSONResponse({"error": f"{type(exc).__name__}: {exc}",
                             "code": "internal_error"}, status_code=500)


# ── 7. Диагностика ─────────────────────────────────────────────────────────

def _diag_costs() -> dict:
    """Сводка издержек: measured=all_measured, плюс честное покрытие по символам."""
    try:
        data = costs_mod.load_costs()
    except Exception as exc:
        return {
            "measured": False,
            "measured_any": False,
            "symbols_measured": [],
            "symbols_assumption": [],
            "source": "assumption",
            "note": f"load_costs недоступен: {type(exc).__name__}: {exc}",
            "coverage_note": "данные об издержках недоступны",
            "symbol_sources": {},
        }
    meta = data.get("_meta") or {}
    coverage = meta.get("coverage") or {}
    symbols = sorted(data.get("symbols") or {})
    measured_symbols = list(
        coverage.get("measured_symbols") or data.get("_measured_symbols") or [])
    assumption_symbols = list(coverage.get("assumption_symbols") or [])
    if not assumption_symbols:
        assumption_symbols = sorted(set(symbols) - set(measured_symbols))
    all_measured = bool(meta.get("measured"))
    measured_any = bool(measured_symbols)
    sources_map = dict(data.get("_measured_sources") or {})
    symbol_sources = {
        sym: str(sources_map.get(sym) or "assumption") for sym in symbols
    }
    source = str(meta.get("source") or "assumption")
    if measured_any and not all_measured:
        coverage_note = (
            "измерено для: " + ", ".join(measured_symbols)
            + "; остальные — допущение (assumption): "
            + ", ".join(assumption_symbols))
    elif all_measured:
        coverage_note = "измерено для всех инструментов: " + ", ".join(measured_symbols)
    else:
        coverage_note = ("измеренных символов нет — все издержки оценка "
                         "(assumption)")
    return {
        "measured": all_measured,
        "measured_any": measured_any,
        "symbols_measured": measured_symbols,
        "symbols_assumption": assumption_symbols,
        "source": source,
        "note": str(meta.get("note") or ""),
        "coverage_note": coverage_note,
        "symbol_sources": symbol_sources,
    }


def build_diag(*, now: Any = None) -> dict:
    now_dt = utc_now(now)
    forward_info = {"alive": False, "last_tick_utc": None, "interval_sec": None}
    try:
        st = forward_mod.load_state()
        last = parse_iso(st.get("last_tick_utc"))
        interval = float(st.get("interval_sec") or 300.0)
        age = (round(max(0.0, now_dt.timestamp() - last.timestamp()), 1)
               if last else None)
        alive = bool(last and age is not None
                     and age <= max(180.0, 3.0 * interval))
        forward_info = {
            "alive": alive,
            "last_tick_utc": st.get("last_tick_utc"),
            "interval_sec": interval,
        }
    except Exception:
        pass

    sources = []
    for sym in _watchlist_symbols():
        try:
            fresh = context_mod.instrument_freshness(sym, allow_network=False,
                                                     now=now_dt)
            sources.append({
                "symbol": sym,
                "provider": fresh.get("provider"),
                "stale": bool(fresh.get("stale")),
                "age_sec": fresh.get("age_sec"),
            })
        except Exception:
            sources.append({"symbol": sym, "provider": None, "stale": True,
                            "age_sec": None})

    costs_info = _diag_costs()

    notify_configured = False
    try:
        from liquidity_desk.trading import telegram_alert
        notify_configured = bool(telegram_alert.configured())
    except Exception:
        notify_configured = False

    signals = _journal_signals()
    n_backtest = sum(1 for s in signals if accuracy_mod._source_match(s, "backtest"))
    journal_info = {
        "n": len(signals),
        "backtest": n_backtest,
        "forward": len(signals) - n_backtest,
        "file": str(journal_mod.journal_path()),
    }
    return {
        "server_time_utc": iso_utc(now_dt),
        "forward": forward_info,
        "sources": sources,
        "costs": costs_info,
        "notify": {"configured": notify_configured},
        "journal": journal_info,
    }


@router.get("/diag")
def api_lab_diag():
    try:
        return build_diag()
    except Exception as exc:
        return JSONResponse({"error": f"{type(exc).__name__}: {exc}",
                             "code": "internal_error"}, status_code=500)


@router.get("/experiments")
def api_lab_experiments(include_late: str = "false"):
    """Форвардные paper-эксперименты (отдельный журнал, не прод-сигналы)."""
    try:
        from liquidity_desk.desk import experiments as experiments_mod
        inc = str(include_late).strip().lower() in ("1", "true", "yes", "on")
        return experiments_mod.report(include_late=inc)
    except Exception as exc:
        return JSONResponse({"error": f"{type(exc).__name__}: {exc}",
                             "code": "internal_error"}, status_code=500)
