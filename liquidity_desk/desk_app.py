"""desk_app.py — FastAPI-приложение продукта liquidity-desk (контракт v1).

Запуск: python -m liquidity_desk.desk_app [--sync]
Env: LD_DESK_HOST (127.0.0.1), LD_DESK_PORT (8000), LD_DESK_BG (1/0),
LD_DESK_REFRESH_SEC (300), LD_DESK_NETWORK (1/0).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from liquidity_desk.desk import accuracy as accuracy_mod
from liquidity_desk.desk import analytics_cache as analytics_mod
from liquidity_desk.desk import context as context_mod
from liquidity_desk.desk import diary as diary_mod
from liquidity_desk.desk import forward as forward_mod
from liquidity_desk.desk import honesty as honesty_mod
from liquidity_desk.desk import hypotheses_api as hypotheses_api_mod
from liquidity_desk.desk import journal as journal_mod
from liquidity_desk.desk import lab as lab_mod
from liquidity_desk.desk import money as money_mod
from liquidity_desk.desk import ramp as ramp_mod
from liquidity_desk.desk import replay_engine as replay_mod
from liquidity_desk.desk import replay_store as replay_store_mod
from liquidity_desk.desk import rulebook as rulebook_mod
from liquidity_desk.desk import scenarios as scenarios_mod
from liquidity_desk.desk import settings as settings_mod
from liquidity_desk.desk import sync as sync_mod
from liquidity_desk.desk.models import (
    ACTIVE_STATUSES, CLOSED_STATUSES, all_symbols, finite, iso_utc,
    is_known_symbol, parse_iso, tf_seconds, utc_now,
)
from liquidity_desk.core import costs as costs_mod
from liquidity_desk.core import sizing as sizing_mod
from liquidity_desk.core import symbols as symbols_mod

HERE = Path(__file__).resolve().parents[1]
WEB_DIR = HERE / "web"
DESK_WEB_DIR = WEB_DIR / "desk"
VENDOR_LWC = WEB_DIR / "vendor_lwc.js"

_STOP = threading.Event()
_REFRESH_STATE: dict = {"last_run": None, "last_error": None, "runs": 0}


def _error(code: str, message: str, status_code: int) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": code, "message": message}}, status_code=status_code)


def _origin_allowed(origin: str, host: str = "") -> bool:
    origin_host = (urlparse(origin).hostname or "").lower()
    request_host = (urlparse("//" + host).hostname or "").lower() if host else ""
    if not origin_host:
        return False
    if request_host and origin_host == request_host:
        return True
    loopback = {"127.0.0.1", "localhost", "::1"}
    if origin_host in loopback and request_host in loopback:
        return True
    extra = os.environ.get("LD_ALLOWED_ORIGINS", "")
    allowed = {h.strip().lower() for h in extra.split(",") if h.strip()}
    return origin_host in allowed


def _enrich(signals: list[dict]) -> list[dict]:
    """Добавить актуальные stats/rulebook_status из accuracy и rulebook."""
    acc = accuracy_mod.build_accuracy(signals)
    acc_map = {(g["rule_id"], g["symbol"], g["tf"]): g for g in acc["groups"]}
    book = rulebook_mod.get_rulebook(signals)
    rb_map = {r["id"]: r["status"] for r in book["rules"]}
    out = []
    for sig in signals:
        item = dict(sig)
        key = (str(sig.get("rule_id") or ""), str(sig.get("symbol") or "").upper(),
               str(sig.get("tf") or "").lower())
        group = acc_map.get(key)
        if group:
            item["stats"] = {
                "n": group["n"],
                "hit_rate": group["hit_rate"],
                "hit_rate_ci": group["hit_rate_ci"],
                "oos_hit_rate": group["oos_hit_rate"],
                "avg_r": group["avg_r"],
                "caveat": group["caveat"],
            }
        elif not isinstance(item.get("stats"), dict):
            item["stats"] = {
                "n": 0, "hit_rate": None, "hit_rate_ci": [0.0, 1.0],
                "oos_hit_rate": None, "avg_r": None,
                "caveat": "нет закрытых сигналов по этому правилу/инструменту",
            }
        item["rulebook_status"] = rb_map.get(str(sig.get("rule_id") or ""), "probation")
        out.append(item)
    return out


def _journal_signals() -> list[dict]:
    try:
        return journal_mod.load_signals()
    except Exception:
        return []


def _enriched() -> list[dict]:
    try:
        return analytics_mod.enriched_signals()
    except Exception:
        return _enrich(_journal_signals())


def _signal_money(sig: dict, prices: dict | None = None) -> dict:
    """Копия сигнала с долларовым риском/профитом для лота 0.01 и 0.03."""
    if not isinstance(sig, dict):
        return sig
    item = dict(sig)
    try:
        dm = money_mod.signal_money(item, prices)
    except Exception:
        dm = None
    if dm is not None:
        item["dollar_lots"] = dm
    return item


def _signals_money(signals: list[dict], prices: dict | None = None) -> list[dict]:
    return [_signal_money(sig, prices) for sig in (signals or [])]


def _is_backtest(sig: dict) -> bool:
    return str(sig.get("source") or "backtest") == "backtest"


def _active_training() -> dict[str, dict]:
    """Активные replay-сессии: symbol -> {session_id, cursor_bar_utc, cursor_ts}."""
    out: dict[str, dict] = {}
    try:
        store = replay_store_mod.load_store()
    except Exception:
        return out
    for sess in store.get("sessions") or []:
        if not isinstance(sess, dict) or sess.get("status") != "active":
            continue
        data = sess.get("data") if isinstance(sess.get("data"), dict) else {}
        sym = str(sess.get("symbol") or data.get("symbol") or "").upper()
        cursor_bar = data.get("cursor_bar_utc") or sess.get("cursor_bar_utc")
        dt = parse_iso(cursor_bar)
        if not sym or dt is None:
            continue
        out[sym] = {
            "active": True,
            "session_id": sess.get("id"),
            "cursor_bar_utc": iso_utc(dt),
            "cursor_ts": dt.timestamp(),
        }
    return out


def _training_public(info: dict | None) -> dict | None:
    if not info:
        return None
    return {"active": True, "session_id": info.get("session_id"),
            "cursor_bar_utc": info.get("cursor_bar_utc")}


def _signal_ts(sig: dict) -> float | None:
    for key in ("known_at_utc", "created_at_utc"):
        dt = parse_iso(sig.get(key))
        if dt is not None:
            return dt.timestamp()
    bar = sig.get("bar_time")
    try:
        return float(bar) if bar is not None else None
    except (TypeError, ValueError):
        return None


def _visible_for_training(sig: dict, training: dict[str, dict]) -> bool:
    info = training.get(str(sig.get("symbol") or "").upper())
    if not info:
        return True
    ts = _signal_ts(sig)
    return ts is None or ts <= float(info["cursor_ts"])


def _today_stats(signals: list[dict], now_dt, prices: dict | None = None) -> dict:
    start, end = journal_mod.today_bounds_utc(now_dt)
    closed_today = []
    signals = [s for s in signals if not _is_backtest(s)]
    for sig in signals:
        if sig.get("status") not in CLOSED_STATUSES:
            continue
        outcome = sig.get("outcome") if isinstance(sig.get("outcome"), dict) else {}
        exit_ts = parse_iso(outcome.get("exit_at_utc"))
        if exit_ts is not None and start <= exit_ts.timestamp() <= end:
            closed_today.append(sig)
    realized = sum(float((s.get("outcome") or {}).get("r") or 0.0)
                   for s in closed_today if finite((s.get("outcome") or {}).get("r")))
    realized_usd: dict[str, float] = {}
    for sig in closed_today:
        try:
            dm = money_mod.signal_money(sig, prices)
        except Exception:
            dm = None
        ru = dm.get("realized_usd") if isinstance(dm, dict) else None
        if isinstance(ru, dict):
            for lot, value in ru.items():
                if finite(value):
                    realized_usd[lot] = realized_usd.get(lot, 0.0) + float(value)
    active = sum(1 for s in signals if s.get("status") == "active")
    return {
        "closed_today": len(closed_today),
        "today_realized_r": round(realized, 4),
        "today_realized_usd": ({k: round(v, 2) for k, v in realized_usd.items()}
                               if realized_usd else None),
        "open_risk_r": round(float(active), 2),
        "active_count": active,
    }


def _next_event(settings: dict, now_dt) -> dict | None:
    best = None
    for item in settings.get("watchlist") or []:
        sym = item.get("symbol") if isinstance(item, dict) else str(item)
        ev = context_mod._next_event(str(sym or "").upper(), now_dt, allow_network=False)
        if not ev:
            continue
        dt = parse_iso(ev.get("time_utc"))
        if dt is not None and (best is None or dt < best[0]):
            best = (dt, ev)
    return best[1] if best else None


@asynccontextmanager
async def lifespan(app: FastAPI):
    stop = threading.Event()
    bg_env = os.environ.get("LD_DESK_BG", "1").strip().lower()
    try:
        interval = float(os.environ.get("LD_DESK_REFRESH_SEC", "300") or 0)
    except ValueError:
        interval = 300.0
    if bg_env not in ("0", "false", "off", "no") and interval > 0:
        def loop():
            while not stop.is_set():
                try:
                    allow_net = os.environ.get("LD_DESK_NETWORK", "1").strip() != "0"
                    sync_mod.sync_all()
                    sync_mod.grade_open(allow_network=allow_net)
                    if allow_net:
                        watch = settings_mod.load_settings().get("watchlist") or []
                        for item in watch:
                            sym = item.get("symbol") if isinstance(item, dict) else item
                            if sym:
                                try:
                                    context_mod.refresh_symbol(str(sym), timeframes=("15m", "1d"))
                                except Exception:
                                    pass
                    _REFRESH_STATE["last_run"] = iso_utc(time.time())
                    _REFRESH_STATE["last_error"] = None
                    _REFRESH_STATE["runs"] = int(_REFRESH_STATE.get("runs") or 0) + 1
                except Exception as exc:
                    _REFRESH_STATE["last_error"] = f"{type(exc).__name__}: {exc}"
                if stop.wait(interval):
                    break

        threading.Thread(target=loop, daemon=True, name="desk-refresh").start()
    fwd_env = os.environ.get("LD_DESK_FORWARD", "1").strip().lower()
    if bg_env not in ("0", "false", "off", "no") and fwd_env not in ("0", "false", "off", "no"):
        def fwd_loop():
            while not stop.is_set():
                try:
                    allow_net = os.environ.get("LD_DESK_NETWORK", "1").strip() != "0"
                    forward_mod.tick(allow_network=allow_net)
                except Exception:
                    pass
                try:
                    interval_f = float(
                        os.environ.get("LD_DESK_FORWARD_INTERVAL_SEC", "300") or 300)
                except ValueError:
                    interval_f = 300.0
                if stop.wait(max(1.0, interval_f)):
                    break

        threading.Thread(target=fwd_loop, daemon=True, name="desk-forward").start()
    scen_env = os.environ.get("LD_DESK_SCENARIOS", "1").strip().lower()
    if bg_env not in ("0", "false", "off", "no") and scen_env not in ("0", "false", "off", "no"):
        def scen_loop():
            while not stop.is_set():
                try:
                    allow_net = os.environ.get("LD_DESK_NETWORK", "1").strip() != "0"
                    scenarios_mod.tick(allow_network=allow_net)
                except Exception:
                    pass
                try:
                    interval_s = float(
                        os.environ.get("LD_DESK_SCENARIOS_INTERVAL_SEC", "120") or 120)
                except ValueError:
                    interval_s = 120.0
                if stop.wait(max(5.0, interval_s)):
                    break

        threading.Thread(target=scen_loop, daemon=True, name="desk-scenarios").start()
    digest_env = os.environ.get("LD_DESK_DIGEST", "1").strip().lower()
    if bg_env not in ("0", "false", "off", "no") and digest_env not in ("0", "false", "off", "no"):
        def digest_loop():
            from liquidity_desk.desk import digest as digest_mod
            while not stop.is_set():
                try:
                    allow_net = os.environ.get("LD_DESK_NETWORK", "1").strip() != "0"
                    digest_mod.tick(allow_network=allow_net)
                except Exception:
                    pass
                if stop.wait(60.0):
                    break

        threading.Thread(target=digest_loop, daemon=True, name="desk-digest").start()
    if bg_env not in ("0", "false", "off", "no"):
        def warmup():
            try:
                ramp_mod.warm_ramp_stats(allow_network=False)
            except Exception:
                pass
            try:
                analytics_mod.accuracy_base()
            except Exception:
                pass
            try:
                rs = ramp_mod.ramp_stats_cached(allow_network=False)
                analytics_mod.rulebook_payload(ramp_stats=rs)
            except Exception:
                pass
            try:
                analytics_mod.honesty_payload()
            except Exception:
                pass
            try:
                analytics_mod.enriched_signals()
            except Exception:
                pass
            try:
                analytics_mod.cached_payload(
                    "replay_options", lambda: _build_replay_options(utc_now()),
                    key_extra=_replay_options_sig())
            except Exception:
                pass
            try:
                scenarios_mod.get_snapshot()
            except Exception:
                pass

        threading.Thread(target=warmup, daemon=True, name="desk-warmup").start()
    try:
        yield
    finally:
        stop.set()


app = FastAPI(title="Liquidity Desk", lifespan=lifespan)
app.include_router(lab_mod.router)
app.include_router(hypotheses_api_mod.router)
app.include_router(scenarios_mod.router)


@app.middleware("http")
async def guard_writes(request: Request, call_next):
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        token = os.environ.get("LD_API_TOKEN", "")
        origin = (request.headers.get("origin") or "").strip()
        if origin and not _origin_allowed(origin, request.headers.get("host", "")):
            return _error("forbidden", "origin not allowed", 403)
        if token:
            import hmac
            given = request.headers.get("x-ld-token") or ""
            if not hmac.compare_digest(given.encode("utf-8"), token.encode("utf-8")):
                return _error("unauthorized", "invalid token", 401)
        elif request.client and request.client.host not in ("127.0.0.1", "::1", "localhost"):
            return _error("forbidden", "write disabled beyond localhost", 403)
    return await call_next(request)


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    code = {404: "not_found", 405: "method_not_allowed",
            403: "forbidden", 401: "unauthorized"}.get(exc.status_code, "http_error")
    return _error(code, str(exc.detail), exc.status_code)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return _error("validation_error", str(exc), 400)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    return _error("internal_error", f"{type(exc).__name__}: {exc}", 500)


def _server_now() -> str:
    return iso_utc(utc_now())


@app.get("/api/desk/health")
def api_health():
    now_dt = utc_now()
    sentinel_alive = False
    last_beat = None
    age_sec = None
    try:
        from liquidity_desk.core import heartbeat
        hb = heartbeat.status("sentinel")
        sentinel_alive = bool(hb.get("alive"))
        last_beat = iso_utc(hb.get("last_heartbeat_at"))
        age_sec = hb.get("age_s")
    except Exception:
        pass
    sources = []
    settings = settings_mod.load_settings()
    for item in settings.get("watchlist") or []:
        sym = item.get("symbol") if isinstance(item, dict) else str(item)
        sym = str(sym or "").upper()
        try:
            fresh = context_mod.instrument_freshness(sym, now=now_dt)
            sources.append({
                "symbol": sym,
                "provider": fresh.get("provider"),
                "last_bar_utc": fresh.get("last_bar_utc"),
                "age_sec": fresh.get("age_sec"),
                "stale": bool(fresh.get("stale")),
                "market_closed": bool(fresh.get("market_closed")),
                "market_closed_reason": fresh.get("market_closed_reason"),
            })
        except Exception:
            sources.append({"symbol": sym, "provider": None, "last_bar_utc": None,
                            "age_sec": None, "stale": True,
                            "market_closed": bool(context_mod.market_closed(sym, now_dt)),
                            "market_closed_reason": None})
    stale = any(s["stale"] for s in sources) if sources else True
    market_closed = bool(sources) and all(s.get("market_closed") for s in sources)
    return {
        "ok": True,
        "server_time_utc": iso_utc(now_dt),
        "sentinel": {"alive": sentinel_alive, "last_beat_utc": last_beat,
                     "age_sec": age_sec},
        "data": {"stale": stale, "market_closed": market_closed,
                 "sources": sources},
        "services": [
            {"name": "desk_app", "alive": True},
            {"name": "sentinel", "alive": sentinel_alive},
            _forward_service(now_dt),
        ],
        "refresh": dict(_REFRESH_STATE),
    }


@app.get("/api/desk/now")
def api_now():
    now_dt = utc_now()
    settings = settings_mod.load_settings()
    signals = _enriched()
    training = _active_training()
    prices = money_mod.conversion_prices(now=now_dt)
    today = _today_stats(signals, now_dt, prices)
    live_signals = [s for s in signals if not _is_backtest(s)
                    and _visible_for_training(s, training)]
    by_symbol: dict[str, list[dict]] = {}
    for sig in live_signals:
        by_symbol.setdefault(str(sig.get("symbol") or "").upper(), []).append(sig)
    instruments = []
    for item in settings.get("watchlist") or []:
        sym = item.get("symbol") if isinstance(item, dict) else str(item)
        sym = str(sym or "").upper()
        train_info = training.get(sym)
        cutoff_ts = train_info["cursor_ts"] if train_info else None
        try:
            summary = context_mod.instrument_summary(
                sym, allow_network=False, now=now_dt, cutoff_ts=cutoff_ts)
        except Exception:
            summary = {
                "symbol": sym, "name": sym, "precision": 2, "price": None,
                "change_24h_pct": None,
                "session": context_mod.session_short(
                    context_mod.session_label(now_dt, sym), sym),
                "session_label": context_mod.session_label(now_dt, sym),
                "kill_zone": None, "nearest_level_up": None,
                "nearest_level_down": None, "data_age_sec": None, "stale": True,
                "market_closed": bool(context_mod.market_closed(sym, now_dt)),
            }
        sym_sigs = by_symbol.get(sym, [])
        state = "quiet"
        active_id = None
        for st, label in (("active", "active"), ("triggered", "triggered"),
                          ("armed", "armed")):
            found = next((s for s in sym_sigs if s.get("status") == st), None)
            if found is not None:
                state = label
                active_id = found.get("id")
                break
        card = {
            "symbol": summary["symbol"],
            "name": summary["name"],
            "precision": summary["precision"],
            "price": summary["price"],
            "change_24h_pct": summary["change_24h_pct"],
            "session": summary["session"],
            "session_label": summary.get("session_label"),
            "kill_zone": summary["kill_zone"],
            "state": state,
            "active_signal_id": active_id,
            "last_signal": (_signal_money(sym_sigs[0], prices)
                            if sym_sigs else None),
            "nearest_level_up": summary["nearest_level_up"],
            "nearest_level_down": summary["nearest_level_down"],
            "data_age_sec": summary["data_age_sec"],
            "stale": summary["stale"],
            "market_closed": bool(summary.get("market_closed")),
        }
        if train_info:
            card["training"] = _training_public(train_info)
        instruments.append(card)
    active_signals = _signals_money(
        [s for s in live_signals if s.get("status") in ACTIVE_STATUSES], prices)
    return {
        "server_time_utc": iso_utc(now_dt),
        "summary": {
            "armed": sum(1 for s in live_signals if s.get("status") == "armed"),
            "triggered": sum(1 for s in live_signals if s.get("status") == "triggered"),
            "active": today["active_count"],
            "closed_today": today["closed_today"],
            "today_realized_r": today["today_realized_r"],
            "today_realized_usd": today["today_realized_usd"],
            "open_risk_r": today["open_risk_r"],
            "next_event": _next_event(settings, now_dt),
        },
        "instruments": instruments,
        "active_signals": active_signals,
    }


@app.get("/api/desk/signals")
def api_signals(status: str | None = None, symbol: str | None = None,
                rule_id: str | None = None, limit: int = 50, offset: int = 0):
    signals = _enriched()
    training = _active_training()
    statuses = [s.strip() for s in (status or "").split(",") if s.strip()]
    if statuses:
        signals = [s for s in signals if s.get("status") in statuses]
    if symbol:
        sym = symbol.strip().upper()
        signals = [s for s in signals if str(s.get("symbol") or "").upper() == sym]
    if rule_id:
        signals = [s for s in signals if str(s.get("rule_id") or "") == rule_id]
    signals = [s for s in signals if _visible_for_training(s, training)]
    total = len(signals)
    limit = max(1, min(int(limit or 50), 500))
    offset = max(0, int(offset or 0))
    prices = money_mod.conversion_prices()
    payload = {
        "items": _signals_money(signals[offset:offset + limit], prices),
        "total": total,
        "server_time_utc": _server_now(),
    }
    if symbol and symbol.strip().upper() in training:
        payload["training"] = _training_public(training[symbol.strip().upper()])
    elif training:
        payload["training"] = {
            "active": True,
            "sessions": [_training_public(v) for v in training.values()],
        }
    return payload


@app.get("/api/desk/signals/{signal_id}")
def api_signal_detail(signal_id: str):
    enriched = _enriched()
    item = next((s for s in enriched if str(s.get("id")) == str(signal_id)), None)
    if item is None:
        return _error("not_found", f"signal not found: {signal_id}", 404)
    training = _active_training()
    if not _visible_for_training(item, training):
        return _error("not_found", f"signal not found: {signal_id}", 404)
    payload = _signal_money(item, money_mod.conversion_prices())
    payload["server_time_utc"] = _server_now()
    try:
        payload["scenario"] = scenarios_mod.signal_context(item)
    except Exception:
        payload["scenario"] = None
    info = training.get(str(item.get("symbol") or "").upper())
    if info:
        payload["training"] = _training_public(info)
    return payload


PLAN_DEFAULT_DEPOSIT = 1000.0
PLAN_DEFAULT_RISK_PCT = 0.5
PLAN_MIN_LOT = 0.01


def _plan_num(raw: Any, *, default: float | None, minimum: float,
              maximum: float | None = None) -> tuple[float | None, str | None]:
    if raw is None or str(raw).strip() == "":
        return default, None
    try:
        value = float(str(raw).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None, "должен быть числом"
    if (not math.isfinite(value) or value <= minimum
            or (maximum is not None and value > maximum)):
        if maximum is not None:
            return None, f"должен быть > {minimum:g} и ≤ {maximum:g}"
        return None, f"должен быть > {minimum:g}"
    return value, None


def _plan_price(raw: Any) -> float | None:
    if isinstance(raw, dict):
        raw = raw.get("price")
    return float(raw) if finite(raw) and float(raw) > 0 else None


def _plan_rulebook(now_dt) -> dict[str, dict]:
    try:
        ramp_stats = ramp_mod.ramp_stats_cached(allow_network=False, now=now_dt)
    except Exception:
        ramp_stats = None
    try:
        book = analytics_mod.rulebook_payload(ramp_stats=ramp_stats, now=now_dt)
    except Exception:
        return {}
    return {str(r.get("id")): r for r in (book.get("rules") or [])
            if isinstance(r, dict) and r.get("id")}


def _plan_closed_records(signals: list[dict], *, rule_id: str,
                         symbol: str | None = None, tf: str | None = None,
                         backtest: bool = True) -> list[dict]:
    out = []
    for sig in signals or []:
        if not isinstance(sig, dict):
            continue
        if str(sig.get("rule_id") or "") != rule_id:
            continue
        if (str(sig.get("source") or "backtest") == "backtest") != backtest:
            continue
        if symbol is not None and str(sig.get("symbol") or "").upper() != symbol:
            continue
        if tf is not None and str(sig.get("tf") or "").lower() != tf:
            continue
        if sig.get("status") not in CLOSED_STATUSES:
            continue
        outcome = sig.get("outcome")
        if not isinstance(outcome, dict):
            continue
        if not finite(outcome.get("r")) or not outcome.get("reason"):
            continue
        out.append(sig)
    return out


def _plan_sample(signals: list[dict], *, rule_id: str, symbol: str,
                 tf: str) -> dict:
    bt_rule = _plan_closed_records(signals, rule_id=rule_id, backtest=True)
    fwd_rule = _plan_closed_records(signals, rule_id=rule_id, backtest=False)
    bt_group = _plan_closed_records(signals, rule_id=rule_id, symbol=symbol,
                                    tf=tf, backtest=True)
    bt = accuracy_mod.group_stats(bt_rule, source="backtest") if bt_rule else None
    fwd = accuracy_mod.group_stats(fwd_rule, source="forward") if fwd_rule else None
    grp = accuracy_mod.group_stats(bt_group, source="backtest") if bt_group else None
    measured = bool(bt.get("costs_measured")) if bt else False
    return {
        "n": int(bt["n"]) if bt else 0,
        "hit": bt.get("hit_rate") if bt else None,
        "avg_r_net": bt.get("avg_r") if bt else None,
        "oos_n": int(bt.get("oos_n") or 0) if bt else 0,
        "oos_avg_r_net": bt.get("oos_avg_r") if bt else None,
        "forward_n_closed": int(fwd["n"]) if fwd else 0,
        "forward_avg_r_net": fwd.get("avg_r") if fwd else None,
        "costs_measured": measured,
        "costs_source": "measured" if measured else "assumption",
        "group": {
            "symbol": symbol, "tf": tf,
            "n": int(grp["n"]) if grp else 0,
            "hit": grp.get("hit_rate") if grp else None,
            "avg_r_net": grp.get("avg_r") if grp else None,
            "oos_n": int(grp.get("oos_n") or 0) if grp else 0,
            "oos_avg_r_net": grp.get("oos_avg_r") if grp else None,
            "verdict": grp.get("verdict") if grp else None,
        },
    }


def _plan_cost(sig: dict, *, symbol: str, entry: float | None,
               stop: float | None) -> dict:
    outcome = sig.get("outcome") if isinstance(sig.get("outcome"), dict) else {}
    if finite(outcome.get("cost_r")):
        measured = bool(outcome.get("costs_measured"))
        return {
            "cost_r": round(float(outcome["cost_r"]), 4),
            "costs_measured": measured,
            "costs_source": str(outcome.get("costs_source")
                                or ("measured" if measured else "assumption")),
            "cost_r_basis": "outcome",
            "cost_r_days": None,
        }
    if entry is None or stop is None or entry == stop:
        return {"cost_r": None, "costs_measured": False,
                "costs_source": "assumption", "cost_r_basis": "unavailable",
                "cost_r_days": None}
    try:
        window = float(sig.get("window_bars") or 0)
        step = tf_seconds(sig.get("tf"), default=900)
        days = max(0.0, window * step / 86400.0) if window > 0 else 0.0
        c = costs_mod.cost_r(symbol, entry, stop, days=days)
        return {
            "cost_r": round(float(c.get("cost_r") or 0.0), 4),
            "costs_measured": bool(c.get("measured")),
            "costs_source": str(c.get("source") or "assumption"),
            "cost_r_basis": "estimate_window",
            "cost_r_days": round(days, 4),
        }
    except Exception as exc:
        return {"cost_r": None, "costs_measured": False,
                "costs_source": "assumption", "cost_r_basis": "unavailable",
                "cost_r_days": None,
                "cost_r_error": f"{type(exc).__name__}: {exc}"}


def _plan_conversion_prices(symbol: str, now_dt) -> dict[str, float]:
    spec = symbols_mod.SYMBOL_SPECS.get(str(symbol or "").upper()) or {}
    quote = spec.get("quote", "USD")
    needed = {"JPY": ["USDJPY"], "CHF": ["USDCHF"],
              "EUR": ["EURUSD"]}.get(quote, [])
    prices: dict[str, float] = {}
    for conv in needed:
        try:
            summary = context_mod.instrument_summary(
                conv, allow_network=False, now=now_dt)
            price = summary.get("price")
        except Exception:
            price = None
        if finite(price) and float(price) > 0:
            prices[conv] = float(price)
    return prices


def _plan_position_size(symbol: str, entry: float | None, stop: float | None,
                        deposit: float, risk_pct: float,
                        prices: dict[str, float], limits: dict) -> dict:
    base = {
        "lots": None, "min_lot": PLAN_MIN_LOT, "lot_step": 0.01,
        "units": None, "contract": None, "notional_usd": None,
        "required_margin_usd": None,
        "leverage": float(limits.get("margin_leverage")
                          or sizing_mod.DEFAULTS["margin_leverage"]),
        "margin_source": "assumption", "quote_to_usd": None,
        "risk_actual_usd": None, "risk_at_min_lot_usd": None,
        "min_lot_required_deposit_usd": None, "veto": True, "reason": "",
    }
    if entry is None or stop is None or entry == stop:
        return {**base, "reason": "invalid geometry"}
    spec = symbols_mod.SYMBOL_SPECS.get(symbol) or {}
    contract = spec.get("contract")
    contract_f = float(contract) if finite(contract) and float(contract) > 0 else None
    res = sizing_mod.size_trade(
        symbol, entry, stop, deposit, risk_pct, prices=prices,
        check_holdout=False, limits=limits)
    lots = res.get("lots") if not res.get("veto") else None
    out = {**base, "contract": contract_f,
           "veto": bool(res.get("veto") or lots is None),
           "reason": str(res.get("reason") or "")}
    quote_to_usd = None
    if contract_f is not None:
        margin = sizing_mod.margin_required(
            symbol, lots if lots is not None else PLAN_MIN_LOT, entry,
            prices=prices, limits=limits)
        if margin.get("ok"):
            quote_to_usd = margin.get("quote_to_usd")
            if lots is not None:
                out["notional_usd"] = margin.get("notional_usd")
                out["required_margin_usd"] = margin.get("required_usd")
    if contract_f is not None and quote_to_usd is not None:
        risk_per_lot = abs(entry - stop) * contract_f * quote_to_usd
        out["quote_to_usd"] = quote_to_usd
        out["risk_at_min_lot_usd"] = round(PLAN_MIN_LOT * risk_per_lot, 2)
        if lots is not None:
            out["lots"] = lots
            out["units"] = round(lots * contract_f, 4)
            out["risk_actual_usd"] = round(lots * risk_per_lot, 2)
    if out["veto"]:
        try:
            info = sizing_mod.min_lot_required_deposit(
                symbol, entry, stop, risk_pct=risk_pct, prices=prices)
            out["min_lot_required_deposit_usd"] = info.get("required_deposit_usd")
        except Exception:
            pass
    return out


def _plan_target(sig: dict, *, direction: str, entry: float | None,
                 stop: float | None) -> tuple[float | None, float | None, str | None]:
    targets = sig.get("targets") if isinstance(sig.get("targets"), list) else []
    valid = []
    for t in targets:
        if not isinstance(t, dict):
            continue
        price = _plan_price(t.get("price"))
        if price is None or entry is None:
            continue
        if direction == "long" and price <= entry:
            continue
        if direction == "short" and price >= entry:
            continue
        r_val = t.get("r")
        valid.append({"price": price, "label": t.get("label"),
                      "r": float(r_val) if finite(r_val) else None})
    if not valid:
        return None, None, None
    valid.sort(key=lambda x: x["price"], reverse=(direction != "long"))
    first = valid[0]
    target_r = first["r"]
    if target_r is None and stop is not None and entry is not None and entry != stop:
        target_r = abs(first["price"] - entry) / abs(entry - stop)
    return first["price"], target_r, (str(first["label"]) if first["label"] else None)


def _build_plan(sig: dict, *, signals: list[dict], rulebook: dict[str, dict],
                deposit: float, risk_pct_requested: float, now_dt) -> dict:
    symbol = str(sig.get("symbol") or "").upper()
    direction = str(sig.get("direction") or "").lower()
    rule_id = str(sig.get("rule_id") or "")
    entry = _plan_price(sig.get("entry"))
    stop = _plan_price(sig.get("invalidation"))
    risk_distance = abs(entry - stop) if entry is not None and stop is not None \
        and entry != stop else None
    target, target_r, target_label = _plan_target(
        sig, direction=direction, entry=entry, stop=stop)
    rr = float(sig["rr"]) if finite(sig.get("rr")) else target_r
    if rr is not None:
        rr = round(float(rr), 4)
    limits = sizing_mod.load_limits()
    max_risk_pct = float(limits.get("max_risk_pct") or 2.0)
    risk_pct = min(float(risk_pct_requested), max_risk_pct)
    risk_pct_clamped = risk_pct < float(risk_pct_requested) - 1e-9
    risk_amount = round(deposit * risk_pct / 100.0, 2)
    rule = rulebook.get(rule_id) if isinstance(rulebook, dict) else None
    rule_status = str(rule.get("status") or "") if isinstance(rule, dict) else ""
    rule_name = (rule.get("name") if isinstance(rule, dict) else None) or rule_id or None
    sample = _plan_sample(signals, rule_id=rule_id, symbol=symbol,
                          tf=str(sig.get("tf") or "").lower())
    cost = _plan_cost(sig, symbol=symbol, entry=entry, stop=stop)
    cost_r = cost.get("cost_r")
    net_r_at_target = (round(float(rr) - float(cost_r), 4)
                       if rr is not None and cost_r is not None else None)
    breakeven_winrate = None
    breakeven_gross = None
    if rr is not None and float(rr) > 0:
        breakeven_gross = round(1.0 / (1.0 + float(rr)), 4)
        if cost_r is not None:
            breakeven_winrate = round((1.0 + float(cost_r)) / (1.0 + float(rr)), 4)
    prices = _plan_conversion_prices(symbol, now_dt)
    position_size = _plan_position_size(
        symbol, entry, stop, deposit, risk_pct, prices, limits)
    dollar_lots = sizing_mod.lots_money(
        symbol, entry=entry, stop=stop, target=target, prices=prices,
        cost_r=cost_r)
    lots = position_size.get("lots")
    warnings: list[str] = []
    if not rule_status or rule_status == "unknown":
        warnings.append("статус правила неизвестен — не торговать, только наблюдение")
    elif rule_status == "probation":
        warnings.append("probation — не торговать, только наблюдение")
    elif rule_status == "retired":
        warnings.append("retired — не торговать, только наблюдение")
    elif rule_status != "active":
        warnings.append(
            f"статус правила «{rule_status}» — не торговать, только наблюдение")
    elif sample["avg_r_net"] is not None and float(sample["avg_r_net"]) <= 0:
        warnings.append(
            "правило active, но средний R по всем группам ≤ 0 — активна "
            "отдельная группа; проверь сетап инструмента")
    grp = sample.get("group") or {}
    if (rule_status == "active" and grp.get("n")
            and grp.get("verdict") and grp.get("verdict") != "active"):
        warnings.append(
            f"сетап {symbol} {sample.get('group', {}).get('tf') or sig.get('tf')}: "
            f"вердикт {grp.get('verdict')} — правило активно по другой группе")
    if cost_r is None:
        warnings.append("издержки не рассчитаны — cost_r, net R и безубыточный winrate недоступны")
    else:
        if not cost.get("costs_measured"):
            warnings.append("издержки assumption (не измерены): cost_r учтён как оценка")
        if float(cost_r) > 0.5:
            warnings.append("издержки > 0.5R — сигнал вырожден по издержкам")
    n = int(sample.get("n") or 0)
    oos_n = int(sample.get("oos_n") or 0)
    if n == 0:
        warnings.append("нет закрытых сигналов бэктеста по правилу — мало данных")
    elif n < 30:
        warnings.append(f"выборка бэктеста мала: n={n} (<30) — мало данных")
    elif oos_n < 10:
        warnings.append(f"OOS-выборка мала: n={oos_n} (<10) — мало данных")
    fwd_n = int(sample.get("forward_n_closed") or 0)
    if fwd_n == 0:
        warnings.append("форвард-выборка пуста: 0 закрытых сигналов — реальный трек не подтверждён")
    elif fwd_n < 10:
        warnings.append(f"форвард-выборка мала: n={fwd_n} (<10) — мало данных")
    if risk_pct_clamped:
        warnings.append(
            f"риск {risk_pct_requested:g}% выше лимита risk_guard "
            f"{max_risk_pct:g}% — расчёт по {risk_pct:g}%")
    if entry is None or stop is None:
        warnings.append("нет корректной геометрии входа/стопа — размер позиции и R не рассчитаны")
    elif risk_distance is None:
        warnings.append("стоп совпадает со входом — размер позиции не рассчитан")
    elif rr is None:
        warnings.append("нет цели/R:R — безубыточный winrate и net R не посчитаны")
    if position_size.get("veto"):
        reason = str(position_size.get("reason") or "")
        min_dep = position_size.get("min_lot_required_deposit_usd")
        min_risk = position_size.get("risk_at_min_lot_usd")
        if "минимальный лот" in reason:
            if finite(min_dep):
                tail = f" (риск 0.01 лота ${min_risk:.2f})" if finite(min_risk) else ""
                warnings.append(
                    f"минимальный лот 0.01 превышает риск: нужен депозит ≥ ${min_dep:.2f}{tail}")
            else:
                warnings.append("минимальный лот 0.01 превышает допустимый риск")
        elif "conversion" in reason:
            warnings.append(f"размер не посчитан: нет курса конвертации ({reason})")
        elif reason and reason != "invalid geometry":
            warnings.append(f"размер не посчитан: {reason}")
    checklist = [
        {"id": "rule_active", "label": "Правило active по rulebook",
         "ok": rule_status == "active",
         "text": f"статус: {rule_status or 'unknown'}"},
        {"id": "costs_measured", "label": "Издержки измерены",
         "ok": bool(cost.get("costs_measured")),
         "text": f"источник: {cost.get('costs_source') or 'assumption'}"},
        {"id": "sample_size", "label": "Выборка бэктеста n≥30 и OOS≥10",
         "ok": bool(n >= 30 and oos_n >= 10),
         "text": f"n={n}, OOS={oos_n}"},
        {"id": "forward_sample", "label": "Форвард-выборка есть",
         "ok": fwd_n >= 1,
         "text": f"закрыто: {fwd_n}"},
        {"id": "target_edge", "label": "Net R у цели > 0",
         "ok": (net_r_at_target > 0) if net_r_at_target is not None else None,
         "text": (f"R:R {rr:.2f} − издержки {cost_r:.2f}R = {net_r_at_target:+.2f}R"
                  if net_r_at_target is not None else "нет цели/R:R")},
        {"id": "position_size", "label": "Размер позиции ≥ 0.01 лота",
         "ok": (lots is not None and lots >= PLAN_MIN_LOT),
         "text": (f"{lots:g} лот" if lots is not None
                  else (position_size.get("reason") or "не рассчитан"))},
        {"id": "risk_limit", "label": "Риск в пределах risk_guard",
         "ok": not risk_pct_clamped,
         "text": f"{risk_pct:g}% из {max_risk_pct:g}%"},
    ]
    try:
        diary_entry = (diary_mod.load_diary().get("entries") or {}).get(
            str(sig.get("id") or ""))
    except Exception:
        diary_entry = None
    return {
        "server_time_utc": iso_utc(now_dt),
        "signal_id": str(sig.get("id") or ""),
        "signal_status": str(sig.get("status") or ""),
        "symbol": symbol,
        "direction": direction,
        "rule_id": rule_id,
        "rule_name": rule_name,
        "rule_status": rule_status or "unknown",
        "rule_known": bool(rule_status),
        "entry": entry,
        "stop": stop,
        "target": target,
        "target_label": target_label,
        "rr": rr,
        "risk_distance": round(risk_distance, 8) if risk_distance is not None else None,
        "risk_pct_of_price": (round(risk_distance / entry * 100.0, 4)
                              if risk_distance is not None and entry else None),
        "cost_r": cost_r,
        "costs_measured": bool(cost.get("costs_measured")),
        "costs_source": cost.get("costs_source"),
        "cost_r_basis": cost.get("cost_r_basis"),
        "cost_r_days": cost.get("cost_r_days"),
        "breakeven_winrate": breakeven_winrate,
        "breakeven_winrate_gross": breakeven_gross,
        "net_r_at_target": net_r_at_target,
        "deposit": round(deposit, 2),
        "currency": "USD",
        "risk_pct": risk_pct,
        "risk_pct_requested": float(risk_pct_requested),
        "risk_pct_clamped": risk_pct_clamped,
        "risk_amount": risk_amount,
        "position_size": position_size,
        "dollar_lots": dollar_lots,
        "sample": sample,
        "checklist": checklist,
        "warnings": warnings,
        "diary": diary_entry,
    }


@app.get("/api/desk/plan/{signal_id}")
@app.get("/api/desk/signals/{signal_id}/plan")
def api_plan(signal_id: str, deposit: str | None = None,
             risk_pct: str | None = None):
    now_dt = utc_now()
    settings = settings_mod.load_settings()
    risk_default = settings.get("risk") or {}
    default_risk = float(risk_default.get("risk_per_trade_pct") or PLAN_DEFAULT_RISK_PCT)
    dep_val, dep_err = _plan_num(deposit, default=PLAN_DEFAULT_DEPOSIT,
                                 minimum=0.0)
    if dep_err:
        return _error("bad_request", f"deposit: {dep_err}", 400)
    risk_val, risk_err = _plan_num(risk_pct, default=default_risk,
                                   minimum=0.0, maximum=100.0)
    if risk_err:
        return _error("bad_request", f"risk_pct: {risk_err}", 400)
    enriched = _enriched()
    sig = next((s for s in enriched if str(s.get("id")) == str(signal_id)), None)
    if sig is None:
        return _error("not_found", f"signal not found: {signal_id}", 404)
    training = _active_training()
    if not _visible_for_training(sig, training):
        return _error("not_found", f"signal not found: {signal_id}", 404)
    plan = _build_plan(
        sig, signals=_journal_signals(), rulebook=_plan_rulebook(now_dt),
        deposit=float(dep_val), risk_pct_requested=float(risk_val),
        now_dt=now_dt)
    info = training.get(str(sig.get("symbol") or "").upper())
    if info:
        plan["training"] = _training_public(info)
    return plan


@app.get("/api/desk/instruments/{symbol}")
def api_instrument(symbol: str):
    sym = str(symbol or "").upper()
    if not is_known_symbol(sym):
        return _error("not_found", f"unknown symbol: {symbol}", 404)
    now_dt = utc_now()
    training = _active_training()
    info = training.get(sym)
    cutoff_ts = info["cursor_ts"] if info else None
    signals = [s for s in _enriched()
               if str(s.get("symbol") or "").upper() == sym
               and _visible_for_training(s, training)][:20]
    prices = money_mod.conversion_prices()
    signals = _signals_money(signals, prices)
    try:
        card = context_mod.build_instrument(
            sym, signals=signals, allow_network=False, now=now_dt,
            cutoff_ts=cutoff_ts)
    except KeyError:
        return _error("not_found", f"unknown symbol: {symbol}", 404)
    except Exception as exc:
        meta = context_mod.symbol_meta(sym)
        card = {
            "symbol": sym, "name": meta["name"], "precision": meta["precision"],
            "price": None, "change_24h_pct": None,
            "server_time_utc": iso_utc(now_dt),
            "freshness": {"last_bar_utc": None, "age_sec": None,
                          "stale": True, "provider": None},
            "session": context_mod.session_label(now_dt), "kill_zone": None,
            "regime": {"trend": "range", "atr_pctile": None, "volatility": None},
            "htf_bias": "neutral",
            "microstructure": {"spread_bps": None, "volume_vs_avg": None,
                               "funding_pct": None, "oi_change_pct": None},
            "levels": {"up": [], "down": []}, "zones": [],
            "candles": {"tf": "15m", "bars": []}, "signals": signals,
            "context_notes": [f"данные недоступны: {type(exc).__name__}: {exc}"],
        }
    if info:
        card["training"] = _training_public(info)
    return card


@app.get("/api/desk/accuracy")
def api_accuracy(rule_id: str | None = None, symbol: str | None = None,
                 tf: str | None = None, source: str = "backtest"):
    src = str(source or "backtest").strip().lower()
    if src not in ("backtest", "forward"):
        return _error("bad_request", "source должен быть backtest или forward", 400)
    now_dt = utc_now()
    payload = analytics_mod.accuracy_payload(
        rule_id=rule_id, symbol=symbol, tf=tf, now=now_dt, source=src)
    payload["server_time_utc"] = iso_utc(now_dt)
    return payload


@app.get("/api/desk/rulebook")
def api_rulebook():
    now_dt = utc_now()
    try:
        ramp_stats = ramp_mod.ramp_stats_cached(allow_network=False, now=now_dt)
    except Exception:
        ramp_stats = None
    payload = analytics_mod.rulebook_payload(ramp_stats=ramp_stats, now=now_dt)
    payload["server_time_utc"] = iso_utc(now_dt)
    return payload


@app.get("/api/desk/honesty")
@app.get("/api/desk/validation")
def api_honesty():
    now_dt = utc_now()
    payload = analytics_mod.honesty_payload(now=now_dt)
    payload["server_time_utc"] = iso_utc(now_dt)
    return payload


@app.get("/api/desk/ramp")
def api_ramp():
    return ramp_mod.build_ramp_payload(now=utc_now())


@app.get("/api/desk/risk")
def api_risk():
    now_dt = utc_now()
    settings = settings_mod.load_settings()
    risk = settings.get("risk") or {}
    signals = _journal_signals()
    today = _today_stats(signals, now_dt)
    risk_pct = float(risk.get("risk_per_trade_pct") or 0.5)
    limit_pct = float(risk.get("daily_loss_limit_pct") or 2.0)
    equity = 1000.0
    daily_limit_r = limit_pct / risk_pct if risk_pct > 0 else 0.0
    used = (max(0.0, float(today["open_risk_r"]))
            + max(0.0, -float(today["today_realized_r"])))
    remaining = max(0.0, daily_limit_r - used)
    return {
        "server_time_utc": iso_utc(now_dt),
        "account": {
            "equity": equity,
            "currency": "USD",
            "risk_per_trade_pct": risk_pct,
            "daily_loss_limit_pct": limit_pct,
            "max_open_positions": int(risk.get("max_open_positions") or 3),
        },
        "today": {
            "realized_r": today["today_realized_r"],
            "open_risk_r": today["open_risk_r"],
            "daily_limit_r": round(daily_limit_r, 2),
            "used_r": round(used, 2),
            "remaining_daily_r": round(remaining, 2),
            "trades_closed": today["closed_today"],
        },
    }


@app.get("/api/desk/settings")
def api_settings_get():
    data = settings_mod.public_settings()
    data["server_time_utc"] = _server_now()
    return data


@app.post("/api/desk/settings")
async def api_settings_post(request: Request):
    try:
        partial = await request.json()
    except Exception:
        return _error("validation_error", "invalid JSON body", 400)
    saved, errors = settings_mod.save_settings(partial)
    if errors:
        return _error("validation_error", "; ".join(errors), 400)
    saved["server_time_utc"] = _server_now()
    return saved


def _forward_service(now_dt) -> dict:
    try:
        st = forward_mod.load_state()
        last = parse_iso(st.get("last_tick_utc"))
        interval = float(st.get("interval_sec") or 300.0)
        age = round(max(0.0, now_dt.timestamp() - last.timestamp()), 1) if last else None
        alive = bool(last and age is not None and age <= max(180.0, 3.0 * interval))
        return {"name": "forward", "alive": alive,
                "last_beat_utc": st.get("last_tick_utc"), "age_sec": age}
    except Exception:
        return {"name": "forward", "alive": False,
                "last_beat_utc": None, "age_sec": None}


def _replay_error(exc: "replay_mod.ReplayError") -> JSONResponse:
    return _error(exc.code, str(exc), exc.status_code)


async def _json_obj(request: Request) -> dict:
    raw = await request.body()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except Exception:
        raise replay_mod.ReplayError(400, "bad_request", "invalid JSON body")
    if not isinstance(data, dict):
        raise replay_mod.ReplayError(400, "bad_request", "body must be object")
    return data


def _replay_allow_network() -> bool:
    return os.environ.get("LD_DESK_NETWORK", "1").strip() != "0"


def _replay_bars_for(session: dict) -> list[dict]:
    sym = str(session.get("symbol") or "").upper()
    tf = str(session.get("tf") or "15m").lower()
    dh = (session.get("data") or {}).get("data_hash")
    bars = replay_store_mod.load_bars(sym, tf, dh)
    if not bars:
        data = context_mod.load_bars(sym, tf, allow_network=False)
        bars = data.get("bars") or []
    return bars


def _replay_session_payload(session: dict, bars: list[dict],
                            *, include_bars: bool) -> dict:
    cursor = int((session.get("data") or {}).get("cursor") or 0)
    visible = bars[:cursor + 1] if bars else []
    lz = (replay_mod.levels_zones(visible) if visible
          else {"levels": {"up": [], "down": []}, "zones": []})
    total = len(bars) or int((session.get("data") or {}).get("bars_total") or 0)
    return {
        "session": replay_mod.public_session(session),
        "cursor": cursor,
        "cursor_bar_utc": (session.get("data") or {}).get("cursor_bar_utc"),
        "can_step": bool(session.get("status") == "active" and cursor < total - 1),
        "bars": [replay_mod.fmt_bar(b) for b in visible] if include_bars else None,
        "levels": lz.get("levels") or {"up": [], "down": []},
        "zones": lz.get("zones") or [],
        "bot": session.get("bot") or {},
        "warnings": [],
    }


def _parse_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value if value is not None else "").strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off", ""):
        return default if text == "" else False
    return default


def _replay_options_sig() -> list:
    base = context_mod.cache_dir()
    out = []
    for meta in all_symbols():
        sym = meta["symbol"]
        for tf in replay_mod.SUPPORTED_TFS:
            path = base / f"{sym}_{tf}.json"
            try:
                st = path.stat()
                out.append([str(path), int(st.st_mtime_ns), int(st.st_size)])
            except OSError:
                out.append([str(path), 0, 0])
    return out


def _build_replay_options(now_dt) -> dict:
    availability = []
    for meta in all_symbols():
        sym = meta["symbol"]
        for tf in replay_mod.SUPPORTED_TFS:
            bars = []
            source = None
            try:
                data = context_mod.load_bars(sym, tf, allow_network=False, now=now_dt)
                bars = data.get("bars") or []
                if bars:
                    source = "cache"
            except Exception:
                bars = []
            if not bars:
                try:
                    from liquidity_desk.data import bar_archive
                    arc = bar_archive.load_archive(sym, tf)
                    rows = arc.get("rows") or []
                    if rows:
                        bars = rows
                        source = "archive"
                except Exception:
                    bars = []
            if bars:
                availability.append({
                    "symbol": sym, "tf": tf, "bars": len(bars),
                    "from_utc": iso_utc(int(bars[0]["time"])),
                    "to_utc": iso_utc(int(bars[-1]["time"])),
                    "source": source,
                })
    try:
        rs = ramp_mod.ramp_stats_cached(allow_network=False, now=now_dt)
        book = analytics_mod.rulebook_payload(ramp_stats=rs, now=now_dt)
        rb = {r["id"]: r for r in book.get("rules") or []}
    except Exception:
        rb = {}
    rules = []
    for rid in replay_mod.BOT_RULES:
        entry = rb.get(rid) or {}
        st = entry.get("stats") or {}
        rules.append({
            "id": rid,
            "name": replay_mod.BOT_RULE_NAMES.get(rid, rid),
            "tf": list(replay_mod.RULE_TFS.get(rid, ())),
            "status": entry.get("status") or "probation",
            "stats": {"n": int(st.get("n") or 0),
                      "hit_rate": st.get("hit_rate"),
                      "avg_r": st.get("avg_r"),
                      "verdict": st.get("verdict") or "insufficient"},
        })
    return {
        "server_time_utc": iso_utc(now_dt),
        "symbols": all_symbols(),
        "timeframes": list(replay_mod.SUPPORTED_TFS),
        "availability": availability,
        "rules": rules,
        "defaults": {
            "warmup_bars": replay_mod.DEFAULT_WARMUP,
            "min_warmup_bars": replay_mod.MIN_WARMUP,
            "risk_pct": 0.5,
            "start_equity": 1000.0,
            "cost_r_assumption": replay_mod.DEFAULT_COST_R,
            "bot_rule_id": None,
        },
    }


@app.get("/api/desk/replay/options")
def api_replay_options():
    now_dt = utc_now()
    payload = analytics_mod.cached_payload(
        "replay_options", lambda: _build_replay_options(now_dt),
        key_extra=_replay_options_sig(), now=now_dt)
    out = dict(payload)
    out["server_time_utc"] = iso_utc(now_dt)
    return out


@app.post("/api/desk/replay/sessions")
async def api_replay_session_create(request: Request):
    now_dt = utc_now()
    try:
        body = await _json_obj(request)
        sym = str(body.get("symbol") or "").upper()
        tf = str(body.get("tf") or "15m").lower()
        if not is_known_symbol(sym):
            raise replay_mod.ReplayError(400, "bad_request", f"неизвестный символ: {sym}")
        if tf not in replay_mod.SUPPORTED_TFS:
            raise replay_mod.ReplayError(400, "bad_request",
                                         f"неподдерживаемый ТФ: {tf}")
        data = context_mod.load_bars(sym, tf, allow_network=False, now=now_dt)
        bars = data.get("bars") or []
        source = "cache"
        provider = data.get("provider")
        if not bars and _replay_allow_network():
            try:
                data = context_mod.load_bars(sym, tf, allow_network=True, now=now_dt)
                bars = data.get("bars") or []
                source = data.get("source") or "network"
                provider = data.get("provider") or provider
            except Exception:
                bars = []
        if not bars:
            raise replay_mod.ReplayError(
                503, "data_unavailable",
                f"Нет данных по {sym} {tf}: кэш пуст, источник недоступен")
        session = replay_mod.create_session(
            sym, tf, bars,
            start_at_utc=body.get("start_at_utc"),
            random_start=bool(body.get("random_start")),
            warmup_bars=body.get("warmup_bars", replay_mod.DEFAULT_WARMUP),
            start_equity=body.get("start_equity", 1000.0),
            risk_pct=body.get("risk_pct", 0.5),
            bot_rule_id=body.get("bot_rule_id"),
            seed=body.get("seed"),
            provider=provider, source=source, now=now_dt)
        replay_store_mod.save_bars(sym, tf, bars, session["data"]["data_hash"])
        replay_store_mod.upsert_session(session)
        payload = _replay_session_payload(session, bars, include_bars=True)
        payload["server_time_utc"] = iso_utc(now_dt)
        payload["seed"] = (session.get("settings") or {}).get("bot_seed")
        payload["session"] = replay_mod.session_header(session)
        return JSONResponse(payload, status_code=201)
    except replay_mod.ReplayError as exc:
        return _replay_error(exc)


@app.get("/api/desk/replay/sessions")
def api_replay_sessions(status: str | None = None, limit: str = "50",
                        offset: str = "0"):
    try:
        lim = int(limit)
        off = int(offset)
    except (TypeError, ValueError):
        return _error("bad_request", "limit/offset должны быть числами", 400)
    if lim < 1 or lim > 100 or off < 0:
        return _error("bad_request", "limit 1..100, offset >= 0", 400)
    store = replay_store_mod.load_store()
    sessions = list(store.get("sessions") or [])
    if status:
        sessions = [x for x in sessions if x.get("status") == status]
    sessions.sort(key=lambda x: str(x.get("updated_at_utc") or ""), reverse=True)
    total = len(sessions)
    items = []
    for sess in sessions[off:off + lim]:
        hdr = replay_mod.session_header(sess)
        items.append({
            "id": hdr["id"], "created_at_utc": hdr["created_at_utc"],
            "updated_at_utc": hdr["updated_at_utc"], "status": hdr["status"],
            "symbol": hdr["symbol"], "tf": hdr["tf"], "cursor": hdr["cursor"],
            "bars_total": hdr["bars_total"], "stats": hdr["stats"],
            "revealed": hdr["revealed"], "preliminary": hdr["preliminary"],
            "peeked": hdr["peeked"], "cursor_bar_utc": hdr["cursor_bar_utc"],
        })
    return {"server_time_utc": _server_now(), "items": items, "total": total,
            "active_session_id": store.get("active_session_id")}


@app.get("/api/desk/replay/sessions/{session_id}")
def api_replay_session_get(session_id: str, bars: str = "0"):
    session = replay_store_mod.get_session(session_id)
    if session is None:
        return _error("not_found", f"сессия не найдена: {session_id}", 404)
    include_bars = _parse_bool(bars, default=False)
    session_bars = _replay_bars_for(session)
    payload = _replay_session_payload(session, session_bars, include_bars=include_bars)
    payload["server_time_utc"] = _server_now()
    if not session_bars:
        payload["warnings"] = ["Данные сессии недоступны (кэш баров пуст)"]
    return payload


@app.post("/api/desk/replay/sessions/{session_id}/step")
async def api_replay_step(session_id: str, request: Request):
    now_dt = utc_now()
    try:
        session = replay_store_mod.get_session(session_id)
        if session is None:
            return _error("not_found", f"сессия не найдена: {session_id}", 404)
        body = await _json_obj(request)
        bars = _replay_bars_for(session)
        if not bars:
            raise replay_mod.ReplayError(503, "data_unavailable",
                                         "Данные сессии недоступны")
        res = replay_mod.step_session(
            session, bars, count=body.get("count", 1), now=now_dt,
            expected_cursor=body.get("expected_cursor"))
        replay_store_mod.upsert_session(session)
        replay_store_mod.append_closed_trades(session)
        payload = {"server_time_utc": iso_utc(now_dt), **res,
                   "session_status": session.get("status")}
        return payload
    except replay_mod.ReplayError as exc:
        return _replay_error(exc)


@app.post("/api/desk/replay/sessions/{session_id}/orders")
async def api_replay_order(session_id: str, request: Request):
    now_dt = utc_now()
    try:
        session = replay_store_mod.get_session(session_id)
        if session is None:
            return _error("not_found", f"сессия не найдена: {session_id}", 404)
        body = await _json_obj(request)
        bars = _replay_bars_for(session)
        if not bars:
            raise replay_mod.ReplayError(503, "data_unavailable",
                                         "Данные сессии недоступны")
        cursor = int((session.get("data") or {}).get("cursor") or 0)
        visible = bars[:cursor + 1]
        res = replay_mod.place_order(session, body, visible, now=now_dt)
        replay_store_mod.upsert_session(session)
        replay_store_mod.append_closed_trades(session)
        return {"server_time_utc": iso_utc(now_dt), **res}
    except replay_mod.ReplayError as exc:
        return _replay_error(exc)


@app.post("/api/desk/replay/sessions/{session_id}/trades/{trade_id}/modify")
async def api_replay_modify(session_id: str, trade_id: str, request: Request):
    now_dt = utc_now()
    try:
        session = replay_store_mod.get_session(session_id)
        if session is None:
            return _error("not_found", f"сессия не найдена: {session_id}", 404)
        body = await _json_obj(request)
        bars = _replay_bars_for(session)
        if not bars:
            raise replay_mod.ReplayError(503, "data_unavailable",
                                         "Данные сессии недоступны")
        cursor = int((session.get("data") or {}).get("cursor") or 0)
        visible = bars[:cursor + 1]
        res = replay_mod.modify_trade(
            session, trade_id, body.get("action"), visible,
            stop=body.get("stop"), target=body.get("target"), now=now_dt)
        replay_store_mod.upsert_session(session)
        replay_store_mod.append_closed_trades(session)
        return {"server_time_utc": iso_utc(now_dt), **res}
    except replay_mod.ReplayError as exc:
        return _replay_error(exc)


@app.post("/api/desk/replay/sessions/{session_id}/reveal")
async def api_replay_reveal(session_id: str, request: Request):
    now_dt = utc_now()
    try:
        session = replay_store_mod.get_session(session_id)
        if session is None:
            return _error("not_found", f"сессия не найдена: {session_id}", 404)
        body = await _json_obj(request)
        bars = _replay_bars_for(session)
        if not bars:
            raise replay_mod.ReplayError(503, "data_unavailable",
                                         "Данные сессии недоступны")
        res = replay_mod.reveal_session(
            session, bars, count=body.get("bars", "all"),
            confirm=bool(body.get("confirm")), now=now_dt)
        replay_store_mod.upsert_session(session)
        replay_store_mod.append_closed_trades(session)
        return {"server_time_utc": iso_utc(now_dt), **res,
                "session": replay_mod.session_header(session)}
    except replay_mod.ReplayError as exc:
        return _replay_error(exc)


@app.post("/api/desk/replay/sessions/{session_id}/finish")
async def api_replay_finish(session_id: str, request: Request):
    now_dt = utc_now()
    try:
        session = replay_store_mod.get_session(session_id)
        if session is None:
            return _error("not_found", f"сессия не найдена: {session_id}", 404)
        await _json_obj(request)
        bars = _replay_bars_for(session)
        res = replay_mod.finish_session(session, bars, now=now_dt)
        replay_store_mod.upsert_session(session)
        replay_store_mod.append_closed_trades(session)
        return {"server_time_utc": iso_utc(now_dt), **res,
                "session": replay_mod.session_header(session)}
    except replay_mod.ReplayError as exc:
        return _replay_error(exc)


@app.delete("/api/desk/replay/sessions/{session_id}")
def api_replay_delete(session_id: str):
    ok = replay_store_mod.delete_session(session_id)
    if not ok:
        return _error("not_found", f"сессия не найдена: {session_id}", 404)
    return {"server_time_utc": _server_now(), "deleted": True,
            "id": session_id}


@app.get("/api/desk/replay/stats")
def api_replay_stats(period: str = "30d", include_peeked: str = "false",
                     symbol: str | None = None, tf: str | None = None,
                     rule_id: str | None = None):
    p = str(period or "30d").lower()
    if p not in ("7d", "30d", "all"):
        return _error("bad_request", "period должен быть 7d|30d|all", 400)
    days = {"7d": 7, "30d": 30, "all": None}[p]
    entries = replay_store_mod.load_journal()
    agg = replay_mod.aggregate_journal(
        entries, include_peeked=_parse_bool(include_peeked, default=False),
        symbol=symbol, tf=tf, rule_id=rule_id, period_days=days)
    store = replay_store_mod.load_store()
    sessions = list(store.get("sessions") or [])
    total = len(sessions)
    peeked = sum(1 for x in sessions
                 if x.get("revealed") or x.get("peeked"))
    return {
        "server_time_utc": _server_now(),
        "period": p,
        **agg,
        "sessions": {"total": total, "clean": total - peeked, "peeked": peeked},
    }


@app.get("/api/desk/replay/journal")
def api_replay_journal(limit: str = "50", offset: str = "0",
                       source: str | None = None, clean: str = "false"):
    try:
        lim = int(limit)
        off = int(offset)
    except (TypeError, ValueError):
        return _error("bad_request", "limit/offset должны быть числами", 400)
    if lim < 1 or lim > 500 or off < 0:
        return _error("bad_request", "limit 1..500, offset >= 0", 400)
    entries = replay_store_mod.load_journal()
    if source:
        src = str(source).lower()
        if src not in ("user", "bot"):
            return _error("bad_request", "source должен быть user|bot", 400)
        entries = [e for e in entries if str(e.get("source") or "") == src]
    if _parse_bool(clean, default=False):
        entries = [e for e in entries if not e.get("peeked")]
    total = len(entries)
    return {"server_time_utc": _server_now(),
            "items": entries[off:off + lim], "total": total}


@app.get("/api/desk/forward")
def api_forward(period: str = "30d", symbol: str | None = None,
                rule_id: str | None = None, include_late: str = "false"):
    p = str(period or "30d").lower()
    if p not in ("7d", "30d", "all"):
        return _error("bad_request", "period должен быть 7d|30d|all", 400)
    return forward_mod.forward_status(
        period=p, symbol=symbol, rule_id=rule_id,
        include_late=_parse_bool(include_late, default=False))


@app.post("/api/desk/forward/tick")
async def api_forward_tick(request: Request):
    try:
        await _json_obj(request)
    except replay_mod.ReplayError as exc:
        return _replay_error(exc)
    res = forward_mod.tick(allow_network=_replay_allow_network())
    return {"server_time_utc": _server_now(), **res}


@app.get("/api/desk/forward/reports")
def api_forward_report(date: str | None = None):
    if not date:
        return _error("bad_request", "date обязателен (YYYY-MM-DD)", 400)
    report = forward_mod.get_report(date)
    if report is None:
        return _error("not_found", f"отчёт за {date} не найден", 404)
    return {"server_time_utc": _server_now(), "report": report}


@app.get("/api/desk/diary")
def api_diary(limit: str = "100", period: str = "30d"):
    p = str(period or "30d").strip().lower()
    if p not in diary_mod.PERIOD_DAYS:
        return _error("bad_request", "period должен быть 7d|30d|90d|all", 400)
    try:
        lim = int(str(limit).strip() or "100")
    except ValueError:
        return _error("bad_request", "limit должен быть целым числом", 400)
    if lim < 1 or lim > 500:
        return _error("bad_request", "limit должен быть от 1 до 500", 400)
    now_dt = utc_now()
    try:
        payload = diary_mod.list_entries(period=p, limit=lim, now=now_dt)
    except ValueError as exc:
        return _error("bad_request", str(exc), 400)
    payload["server_time_utc"] = iso_utc(now_dt)
    return payload


@app.post("/api/desk/diary/entry")
async def api_diary_entry(request: Request):
    try:
        body = await _json_obj(request)
    except replay_mod.ReplayError as exc:
        return _replay_error(exc)
    signal_id = body.get("signal_id")
    if not isinstance(signal_id, str) or not signal_id.strip():
        return _error("bad_request", "signal_id обязателен", 400)
    signal_id = signal_id.strip()
    try:
        action = diary_mod.validate_action(body.get("action"))
        note = diary_mod.validate_note(body.get("note"))
        outcome_r = diary_mod.validate_outcome_r(body.get("outcome_r"))
    except ValueError as exc:
        return _error("bad_request", str(exc), 400)
    if journal_mod.get_signal(signal_id) is None:
        return _error("not_found", f"signal not found: {signal_id}", 404)
    now_dt = utc_now()
    entry = diary_mod.upsert(signal_id, action, note=note,
                             outcome_r=outcome_r, now=now_dt)
    return {"server_time_utc": iso_utc(now_dt), "entry": entry}


@app.delete("/api/desk/diary/entry/{signal_id}")
def api_diary_delete(signal_id: str):
    diary_mod.delete(signal_id)
    return {"server_time_utc": _server_now(), "ok": True}


@app.get("/api/desk/diary/weekly")
def api_diary_weekly(weeks: str = "8"):
    try:
        w = int(str(weeks).strip() or "8")
    except ValueError:
        return _error("bad_request", "weeks должен быть целым числом", 400)
    if w < 1 or w > 52:
        return _error("bad_request", "weeks должен быть от 1 до 52", 400)
    now_dt = utc_now()
    try:
        payload = diary_mod.weekly(weeks=w, now=now_dt)
    except ValueError as exc:
        return _error("bad_request", str(exc), 400)
    payload["server_time_utc"] = iso_utc(now_dt)
    return payload


@app.get("/vendor_lwc.js")
def vendor_lwc():
    if not VENDOR_LWC.is_file():
        return _error("not_found", "vendor_lwc.js not found", 404)
    return FileResponse(VENDOR_LWC, media_type="application/javascript",
                        headers={"Cache-Control": "public, max-age=86400"})


_FALLBACK_HTML = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<title>Liquidity Desk</title></head><body>
<h1>Liquidity Desk</h1>
<p>Фронтенд <code>web/desk/</code> ещё не установлен. API доступен на <code>/api/desk/*</code>.</p>
</body></html>"""


def _serve_desk_file(rel_path: str):
    if not DESK_WEB_DIR.is_dir():
        return HTMLResponse(_FALLBACK_HTML, status_code=200,
                            headers={"Cache-Control": "no-store"})
    candidate = (DESK_WEB_DIR / rel_path).resolve()
    try:
        candidate.relative_to(DESK_WEB_DIR.resolve())
    except ValueError:
        return _error("not_found", "not found", 404)
    if candidate.is_file():
        media = None
        suffix = candidate.suffix.lower()
        if suffix in (".html", ".htm"):
            media = "text/html; charset=utf-8"
        elif suffix == ".js":
            media = "application/javascript"
        elif suffix == ".css":
            media = "text/css"
        elif suffix == ".json":
            media = "application/json"
        elif suffix == ".svg":
            media = "image/svg+xml"
        return FileResponse(candidate, media_type=media,
                            headers={"Cache-Control": "no-store"})
    index = DESK_WEB_DIR / "index.html"
    if rel_path in ("", "index.html") and index.is_file():
        return FileResponse(index, media_type="text/html; charset=utf-8",
                            headers={"Cache-Control": "no-store"})
    if rel_path == "":
        return HTMLResponse(_FALLBACK_HTML, status_code=200,
                            headers={"Cache-Control": "no-store"})
    return _error("not_found", f"not found: {rel_path}", 404)


@app.get("/")
def index_page():
    return _serve_desk_file("")


@app.get("/lab")
def lab_page():
    return _serve_desk_file("lab.html")


@app.get("/{full_path:path}")
def static_or_spa(full_path: str):
    if full_path.startswith("api/"):
        return _error("not_found", f"unknown endpoint: /{full_path}", 404)
    return _serve_desk_file(full_path)


def run_sync(*, allow_network: bool | None = None) -> dict:
    if allow_network is None:
        allow_network = os.environ.get("LD_DESK_NETWORK", "1").strip() != "0"
    now_dt = utc_now()
    result = sync_mod.sync_all(now=now_dt)
    grading = sync_mod.grade_open(allow_network=allow_network, now=now_dt)
    refreshed = {}
    if allow_network:
        settings = settings_mod.load_settings()
        for item in settings.get("watchlist") or []:
            sym = item.get("symbol") if isinstance(item, dict) else str(item)
            sym = str(sym or "").upper()
            if not sym:
                continue
            try:
                refreshed[sym] = context_mod.refresh_symbol(sym, timeframes=("15m", "1d"))
            except Exception as exc:
                refreshed[sym] = {"error": f"{type(exc).__name__}: {exc}"}
    result["grading"] = grading
    result["refreshed"] = refreshed
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Liquidity Desk app")
    parser.add_argument("--sync", action="store_true",
                        help="бэкфилл журнала, грейдинг и обновление кэша, затем выход")
    parser.add_argument("--backfill", action="store_true",
                        help="прогон правил по историческим свечам и запись в журнал")
    parser.add_argument("--notify-test", action="store_true",
                        help="отправить тестовое Telegram-сообщение (или dry-run) и выйти")
    parser.add_argument("--host", default=os.environ.get("LD_DESK_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("LD_DESK_PORT", "8000")))
    args = parser.parse_args(argv)
    if args.backfill:
        from liquidity_desk.desk import backfill as backfill_mod
        allow_net = os.environ.get("LD_DESK_NETWORK", "1").strip() != "0"
        print(json.dumps(backfill_mod.run_backfill(allow_network=allow_net),
                         ensure_ascii=False, indent=2))
        return 0
    if args.notify_test:
        from liquidity_desk.desk import notify as notify_mod
        res = notify_mod.notify_test()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1
    if args.sync:
        print(json.dumps(run_sync(), ensure_ascii=False, indent=2))
        return 0
    import uvicorn
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
