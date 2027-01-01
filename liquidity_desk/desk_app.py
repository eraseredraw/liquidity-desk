"""desk_app.py — FastAPI-приложение продукта liquidity-desk (контракт v1).

Запуск: python -m liquidity_desk.desk_app [--sync]
Env: LD_DESK_HOST (127.0.0.1), LD_DESK_PORT (8000), LD_DESK_BG (1/0),
LD_DESK_REFRESH_SEC (300), LD_DESK_NETWORK (1/0).
"""
from __future__ import annotations

import argparse
import json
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
from liquidity_desk.desk import context as context_mod
from liquidity_desk.desk import honesty as honesty_mod
from liquidity_desk.desk import journal as journal_mod
from liquidity_desk.desk import ramp as ramp_mod
from liquidity_desk.desk import rulebook as rulebook_mod
from liquidity_desk.desk import settings as settings_mod
from liquidity_desk.desk import sync as sync_mod
from liquidity_desk.desk.models import (
    ACTIVE_STATUSES, CLOSED_STATUSES, all_symbols, finite, iso_utc,
    is_known_symbol, parse_iso, utc_now,
)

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


def _today_stats(signals: list[dict], now_dt) -> dict:
    start, end = journal_mod.today_bounds_utc(now_dt)
    closed_today = []
    for sig in signals:
        if sig.get("status") not in CLOSED_STATUSES:
            continue
        outcome = sig.get("outcome") if isinstance(sig.get("outcome"), dict) else {}
        exit_ts = parse_iso(outcome.get("exit_at_utc"))
        if exit_ts is not None and start <= exit_ts.timestamp() <= end:
            closed_today.append(sig)
    realized = sum(float((s.get("outcome") or {}).get("r") or 0.0)
                   for s in closed_today if finite((s.get("outcome") or {}).get("r")))
    active = sum(1 for s in signals if s.get("status") == "active")
    return {
        "closed_today": len(closed_today),
        "today_realized_r": round(realized, 4),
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
    try:
        yield
    finally:
        stop.set()


app = FastAPI(title="Liquidity Desk", lifespan=lifespan)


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
            data = context_mod.load_bars(sym, "15m", allow_network=False, now=now_dt)
            bars = data.get("bars") or []
            last_bar = bars[-1]["time"] if bars else None
            sources.append({
                "symbol": sym,
                "provider": data.get("provider"),
                "last_bar_utc": iso_utc(last_bar) if last_bar else None,
                "age_sec": data.get("age_sec"),
                "stale": bool(data.get("stale") or not bars),
            })
        except Exception:
            sources.append({"symbol": sym, "provider": None, "last_bar_utc": None,
                            "age_sec": None, "stale": True})
    stale = any(s["stale"] for s in sources) if sources else True
    return {
        "ok": True,
        "server_time_utc": iso_utc(now_dt),
        "sentinel": {"alive": sentinel_alive, "last_beat_utc": last_beat,
                     "age_sec": age_sec},
        "data": {"stale": stale, "sources": sources},
        "services": [
            {"name": "desk_app", "alive": True},
            {"name": "sentinel", "alive": sentinel_alive},
        ],
        "refresh": dict(_REFRESH_STATE),
    }


@app.get("/api/desk/now")
def api_now():
    now_dt = utc_now()
    settings = settings_mod.load_settings()
    signals = _enrich(_journal_signals())
    today = _today_stats(signals, now_dt)
    by_symbol: dict[str, list[dict]] = {}
    for sig in signals:
        by_symbol.setdefault(str(sig.get("symbol") or "").upper(), []).append(sig)
    instruments = []
    for item in settings.get("watchlist") or []:
        sym = item.get("symbol") if isinstance(item, dict) else str(item)
        sym = str(sym or "").upper()
        try:
            summary = context_mod.instrument_summary(sym, allow_network=False, now=now_dt)
        except Exception:
            summary = {
                "symbol": sym, "name": sym, "precision": 2, "price": None,
                "change_24h_pct": None, "session": context_mod.session_label(now_dt),
                "kill_zone": None, "nearest_level_up": None,
                "nearest_level_down": None, "data_age_sec": None, "stale": True,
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
        instruments.append({
            "symbol": summary["symbol"],
            "name": summary["name"],
            "precision": summary["precision"],
            "price": summary["price"],
            "change_24h_pct": summary["change_24h_pct"],
            "session": summary["session"],
            "kill_zone": summary["kill_zone"],
            "state": state,
            "active_signal_id": active_id,
            "last_signal": sym_sigs[0] if sym_sigs else None,
            "nearest_level_up": summary["nearest_level_up"],
            "nearest_level_down": summary["nearest_level_down"],
            "data_age_sec": summary["data_age_sec"],
            "stale": summary["stale"],
        })
    active_signals = [s for s in signals if s.get("status") in ACTIVE_STATUSES]
    return {
        "server_time_utc": iso_utc(now_dt),
        "summary": {
            "armed": sum(1 for s in signals if s.get("status") == "armed"),
            "triggered": sum(1 for s in signals if s.get("status") == "triggered"),
            "active": today["active_count"],
            "closed_today": today["closed_today"],
            "today_realized_r": today["today_realized_r"],
            "open_risk_r": today["open_risk_r"],
            "next_event": _next_event(settings, now_dt),
        },
        "instruments": instruments,
        "active_signals": active_signals,
    }


@app.get("/api/desk/signals")
def api_signals(status: str | None = None, symbol: str | None = None,
                rule_id: str | None = None, limit: int = 50, offset: int = 0):
    signals = _enrich(_journal_signals())
    statuses = [s.strip() for s in (status or "").split(",") if s.strip()]
    if statuses:
        signals = [s for s in signals if s.get("status") in statuses]
    if symbol:
        sym = symbol.strip().upper()
        signals = [s for s in signals if str(s.get("symbol") or "").upper() == sym]
    if rule_id:
        signals = [s for s in signals if str(s.get("rule_id") or "") == rule_id]
    total = len(signals)
    limit = max(1, min(int(limit or 50), 500))
    offset = max(0, int(offset or 0))
    return {
        "items": signals[offset:offset + limit],
        "total": total,
        "server_time_utc": _server_now(),
    }


@app.get("/api/desk/signals/{signal_id}")
def api_signal_detail(signal_id: str):
    all_sigs = _journal_signals()
    target = next((s for s in all_sigs if str(s.get("id")) == str(signal_id)), None)
    if target is None:
        return _error("not_found", f"signal not found: {signal_id}", 404)
    enriched = _enrich(all_sigs)
    item = next((s for s in enriched if str(s.get("id")) == str(signal_id)), None)
    payload = dict(item or target)
    payload["server_time_utc"] = _server_now()
    return payload


@app.get("/api/desk/instruments/{symbol}")
def api_instrument(symbol: str):
    sym = str(symbol or "").upper()
    if not is_known_symbol(sym):
        return _error("not_found", f"unknown symbol: {symbol}", 404)
    now_dt = utc_now()
    signals = [s for s in _enrich(_journal_signals())
               if str(s.get("symbol") or "").upper() == sym][:20]
    try:
        card = context_mod.build_instrument(sym, signals=signals,
                                            allow_network=False, now=now_dt)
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
    return card


@app.get("/api/desk/accuracy")
def api_accuracy(rule_id: str | None = None, symbol: str | None = None,
                 tf: str | None = None):
    now_dt = utc_now()
    signals = _journal_signals()
    payload = accuracy_mod.build_accuracy(
        signals, rule_id=rule_id, symbol=symbol, tf=tf, now=now_dt)
    payload["server_time_utc"] = iso_utc(now_dt)
    return payload


@app.get("/api/desk/rulebook")
def api_rulebook():
    now_dt = utc_now()
    signals = _journal_signals()
    try:
        ramp_stats = ramp_mod.ramp_stats_cached(allow_network=False, now=now_dt)
    except Exception:
        ramp_stats = None
    payload = rulebook_mod.get_rulebook(signals, now=now_dt, ramp_stats=ramp_stats)
    payload["server_time_utc"] = iso_utc(now_dt)
    return payload


@app.get("/api/desk/honesty")
@app.get("/api/desk/validation")
def api_honesty():
    now_dt = utc_now()
    payload = honesty_mod.build_honesty(_journal_signals(), now=now_dt)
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
    used = max(0.0, -float(today["today_realized_r"]))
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
    parser.add_argument("--host", default=os.environ.get("LD_DESK_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("LD_DESK_PORT", "8000")))
    args = parser.parse_args(argv)
    if args.backfill:
        from liquidity_desk.desk import backfill as backfill_mod
        allow_net = os.environ.get("LD_DESK_NETWORK", "1").strip() != "0"
        print(json.dumps(backfill_mod.run_backfill(allow_network=allow_net),
                         ensure_ascii=False, indent=2))
        return 0
    if args.sync:
        print(json.dumps(run_sync(), ensure_ascii=False, indent=2))
        return 0
    import uvicorn
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
