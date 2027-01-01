"""measure_costs.py — сборка измеренных издержек из публичных данных без ключей.

Что измеряется:
- крипта из core/symbols.py (BTCUSD, ETHUSD и др., у кого есть публичная пара):
  * спред — медиана относительного спреда по публичному стакану/котировкам
    Kraken /0/public/Spread (фолбэк — Binance bookTicker, один снимок);
  * комиссия тейкера — публичный тариф Binance Spot VIP 0 (0.10% за сторону,
    roundtrip = вход+выход = 0.20%); тариф Kraken Spot указан альтернативой;
  * funding — только для перпа; инструмент спот, поэтому funding не применяется
    и swap_pct_per_day = 0 (зафиксировано в provenance);
  * slippage — не измеряется, явно 0 с пометкой (не выдумываем оценку).
- FX / XAU / DAX — публичного bid/ask без ключей нет: остаются допущением из
  config/costs.json с measured=false, source='assumption' и fetched_at.

CLI:
    python -m liquidity_desk.data.measure_costs [--out config/costs_measured.json]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parents[2]
DEFAULT_OUT = HERE / "config" / "costs_measured.json"
ASSUMPTION_PATH = HERE / "config" / "costs.json"

KRAKEN_SPREAD_URL = "https://api.kraken.com/0/public/Spread"
BINANCE_BOOK_URL = "https://api.binance.com/api/v3/ticker/bookTicker"
BINANCE_FUNDING_URL = "https://fapi.binance.com/fapi/v1/fundingRate"
HEADERS = {"User-Agent": "Mozilla/5.0"}

# Публичные тарифы тейкера (доли цены за сторону). Ключи не нужны: это
# опубликованные стандартные тарифы; дата сверки фиксируется в provenance.
TARIFF_CHECKED_AT = "2027-01-01"
PUBLIC_TAKER_TARIFFS = {
    "binance_spot": {
        "venue": "Binance Spot",
        "tier": "VIP 0, без BNB-скидки",
        "taker_fraction_per_side": 0.0010,
        "source": "https://www.binance.com/en/fee/schedule",
    },
    "kraken_spot": {
        "venue": "Kraken Spot",
        "tier": "объём < $10k за 30 дней",
        "taker_fraction_per_side": 0.0040,
        "source": "https://www.kraken.com/features/fee-schedule",
    },
}
PRIMARY_TAKER_VENUE = "binance_spot"

CRYPTO_VENUES = {
    "BTCUSD": {"kraken_pair": "XBTUSD", "binance_symbol": "BTCUSDT"},
    "ETHUSD": {"kraken_pair": "ETHUSD", "binance_symbol": "ETHUSDT"},
    "SOLUSD": {"kraken_pair": "SOLUSD", "binance_symbol": "SOLUSDT"},
    "XRPUSD": {"kraken_pair": "XRPUSD", "binance_symbol": "XRPUSDT"},
}


def _iso_utc(now=None) -> str:
    if isinstance(now, str) and now.strip():
        return now.strip()
    if isinstance(now, datetime):
        dt = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    elif isinstance(now, (int, float)) and math.isfinite(float(now)):
        dt = datetime.fromtimestamp(float(now), tz=timezone.utc)
    else:
        dt = datetime.now(timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def http_get_json(url: str, params: dict | None = None, *,
                  timeout: float = 10.0):
    resp = requests.get(url, params=params or None, headers=HEADERS,
                        timeout=timeout)
    if resp.status_code != 200:
        raise ValueError(f"HTTP {resp.status_code} для {url}")
    try:
        return resp.json()
    except ValueError as exc:
        raise ValueError(f"не JSON от {url}: {exc}") from exc


def _finite_positive(value) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value)) and float(value) > 0


def _kraken_rows(payload: dict, pair: str) -> list:
    if payload.get("error"):
        errors = payload["error"]
        text = "; ".join(str(e) for e in errors) if isinstance(errors, list) else str(errors)
        raise ValueError(f"Kraken: {text}")
    res = payload.get("result") or {}
    rows = res.get(pair)
    if rows is None:
        keys = [k for k in res if k != "last"]
        rows = res[keys[0]] if len(keys) == 1 else None
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"Kraken Spread: пустой ответ для {pair}")
    return rows


def fetch_spread_median(pair: str, *, http_get=http_get_json,
                        samples: int = 200, timeout: float = 10.0,
                        now=None) -> dict:
    """Медиана относительного спреда Kraken Spread по последним N сэмплам."""
    count = max(1, min(int(samples), 500))
    payload = http_get(KRAKEN_SPREAD_URL, params={"pair": pair, "count": count},
                       timeout=timeout)
    rows = _kraken_rows(payload, pair)
    spreads = []
    last_bid = last_ask = None
    for row in rows[-count:]:
        try:
            bid, ask = float(row[1]), float(row[2])
        except (TypeError, ValueError, IndexError):
            continue
        if not (math.isfinite(bid) and math.isfinite(ask)):
            continue
        if bid <= 0 or ask <= bid:
            continue
        mid = (bid + ask) / 2.0
        spreads.append((ask - bid) / mid)
        last_bid, last_ask = bid, ask
    if not spreads:
        raise ValueError(f"Kraken Spread: нет валидных котировок для {pair}")
    return {
        "value_fraction": round(statistics.median(spreads), 12),
        "samples": len(spreads),
        "method": "median",
        "source": "kraken-spread",
        "url": KRAKEN_SPREAD_URL,
        "pair": pair,
        "last_bid": last_bid,
        "last_ask": last_ask,
        "fetched_at": _iso_utc(now),
    }


def fetch_binance_book_spread(symbol: str, *, http_get=http_get_json,
                              timeout: float = 10.0, now=None) -> dict:
    """Фолбэк: относительный спред по одному снимку Binance bookTicker."""
    payload = http_get(BINANCE_BOOK_URL, params={"symbol": symbol}, timeout=timeout)
    try:
        bid = float(payload["bidPrice"])
        ask = float(payload["askPrice"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Binance bookTicker: неожиданный ответ ({payload})") from exc
    if not (math.isfinite(bid) and math.isfinite(ask)) or bid <= 0 or ask <= bid:
        raise ValueError(f"Binance bookTicker: невалидные bid/ask ({bid}, {ask})")
    mid = (bid + ask) / 2.0
    return {
        "value_fraction": round((ask - bid) / mid, 12),
        "samples": 1,
        "method": "single-snapshot",
        "source": "binance-bookTicker",
        "url": BINANCE_BOOK_URL,
        "symbol": symbol,
        "last_bid": bid,
        "last_ask": ask,
        "fetched_at": _iso_utc(now),
    }


def commission_roundtrip(primary: str = PRIMARY_TAKER_VENUE) -> dict:
    """Комиссия тейкера roundtrip = 2 * тариф за сторону (доля цены)."""
    if primary not in PUBLIC_TAKER_TARIFFS:
        raise ValueError(f"неизвестный тариф: {primary}")
    tariff = PUBLIC_TAKER_TARIFFS[primary]
    per_side = float(tariff["taker_fraction_per_side"])
    alternatives = {
        name: round(2.0 * float(row["taker_fraction_per_side"]), 12)
        for name, row in PUBLIC_TAKER_TARIFFS.items() if name != primary
    }
    return {
        "value_fraction": round(2.0 * per_side, 12),
        "per_side_fraction": per_side,
        "venue": tariff["venue"],
        "tier": tariff["tier"],
        "source": tariff["source"],
        "checked_at": TARIFF_CHECKED_AT,
        "roundtrip_rule": "2 * taker_fraction_per_side",
        "alternatives_roundtrip": alternatives,
    }


def _spot_funding_provenance() -> dict:
    return {
        "value_fraction_per_day": 0.0,
        "applied": False,
        "instrument": "spot",
        "funding_source": BINANCE_FUNDING_URL,
        "note": ("funding не применяется: инструмент спот, не перп; "
                 "swap_pct_per_day = 0"),
    }


def _slippage_provenance() -> dict:
    return {
        "value_fraction": 0.0,
        "applied": False,
        "measured": False,
        "note": "slippage не измеряется; явно 0, не оценка",
    }


def _assumption_source() -> dict:
    if ASSUMPTION_PATH.is_file():
        try:
            data = json.loads(ASSUMPTION_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
    from liquidity_desk.core import costs as costs_mod
    return {"defaults": dict(costs_mod.DEFAULT_DEFAULTS),
            "symbols": {k: dict(v) for k, v in costs_mod.DEFAULT_SYMBOLS.items()}}


def _assumption_row(symbol: str, source: dict) -> dict:
    defaults = source.get("defaults") or {}
    base = (source.get("symbols") or {}).get(symbol) or {}
    def pick(key: str, fallback: float = 0.0) -> float:
        value = base.get(key, defaults.get(key, fallback))
        return float(value) if _finite_positive(value) or value == 0 else fallback
    return {
        "spread_pct": pick("spread_pct"),
        "commission_pct": pick("commission_pct"),
        "swap_pct_per_day": pick("swap_pct_per_day"),
        "slippage_pct": pick("slippage_pct", 0.0),
    }


def build_measured_costs(*, samples: int = 200, timeout: float = 10.0,
                         http_get=http_get_json, now=None) -> dict:
    """Собрать документ измеренных издержек по вселенной core/symbols.py."""
    from liquidity_desk.core.symbols import SYMBOLS

    now_iso = _iso_utc(now)
    date = now_iso[:10]
    assumption = _assumption_source()
    rows: dict[str, dict] = {}
    prov_symbols: dict[str, dict] = {}
    errors: list[dict] = []
    measured_symbols: list[str] = []
    assumption_symbols: list[str] = []

    for symbol in sorted(SYMBOLS):
        meta = SYMBOLS.get(symbol) or {}
        venue = CRYPTO_VENUES.get(symbol)
        if meta.get("crypto") and venue:
            try:
                spread = None
                spread_error = None
                try:
                    spread = fetch_spread_median(
                        venue["kraken_pair"], http_get=http_get,
                        samples=samples, timeout=timeout, now=now_iso)
                except Exception as exc:
                    spread_error = str(exc)
                    spread = fetch_binance_book_spread(
                        venue["binance_symbol"], http_get=http_get,
                        timeout=timeout, now=now_iso)
                    spread["fallback_reason"] = spread_error
                commission = commission_roundtrip()
                row = {
                    "spread_pct": spread["value_fraction"],
                    "commission_pct": commission["value_fraction"],
                    "swap_pct_per_day": 0.0,
                    "slippage_pct": 0.0,
                    "measured": True,
                    "source": f"{spread['source']}+{PRIMARY_TAKER_VENUE}",
                    "fetched_at": now_iso,
                }
                rows[symbol] = row
                prov_symbols[symbol] = {
                    "measured": True,
                    "source": row["source"],
                    "fetched_at": now_iso,
                    "instrument": "spot",
                    "spread": spread,
                    "commission": commission,
                    "swap": _spot_funding_provenance(),
                    "slippage": _slippage_provenance(),
                }
                measured_symbols.append(symbol)
            except Exception as exc:
                errors.append({"symbol": symbol, "error": str(exc)})
                row = _assumption_row(symbol, assumption)
                row.update({"measured": False, "source": "assumption",
                            "fetched_at": now_iso,
                            "note": f"измерение не удалось ({exc}); допущение"})
                rows[symbol] = row
                prov_symbols[symbol] = {
                    "measured": False,
                    "source": "assumption",
                    "fetched_at": now_iso,
                    "note": f"измерение не удалось ({exc}); оставлено допущение",
                    "spread": {"value_fraction": row["spread_pct"],
                               "measured": False, "source": "assumption"},
                    "commission": {"value_fraction": row["commission_pct"],
                                   "measured": False, "source": "assumption"},
                    "swap": {"value_fraction_per_day": row["swap_pct_per_day"],
                             "applied": False, "source": "assumption"},
                    "slippage": {"value_fraction": row["slippage_pct"],
                                 "applied": False, "measured": False,
                                 "source": "assumption"},
                }
                assumption_symbols.append(symbol)
        else:
            row = _assumption_row(symbol, assumption)
            row.update({
                "measured": False,
                "source": "assumption",
                "fetched_at": now_iso,
                "note": "публичного bid/ask нет — оставлено допущение из config/costs.json",
            })
            rows[symbol] = row
            prov_symbols[symbol] = {
                "measured": False,
                "source": "assumption",
                "fetched_at": now_iso,
                "note": "публичного bid/ask нет — оставлено допущение",
                "spread": {"value_fraction": row["spread_pct"],
                           "measured": False, "source": "assumption"},
                "commission": {"value_fraction": row["commission_pct"],
                               "measured": False, "source": "assumption"},
                "swap": {"value_fraction_per_day": row["swap_pct_per_day"],
                         "applied": False, "source": "assumption"},
                "slippage": {"value_fraction": row["slippage_pct"],
                             "applied": False, "measured": False,
                             "source": "assumption"},
            }
            assumption_symbols.append(symbol)

    if not measured_symbols:
        raise ValueError("не удалось измерить ни одного символа: "
                         + "; ".join(f"{e['symbol']}: {e['error']}" for e in errors))

    defaults = dict(assumption.get("defaults") or {})
    defaults.setdefault("spread_pct", 0.00010)
    defaults.setdefault("commission_pct", 0.00005)
    defaults.setdefault("swap_pct_per_day", 0.00002)
    defaults.setdefault("slippage_pct", 0.0)

    meta = {
        "source": "public-venues-kraken-binance",
        "measured": True,
        "date": date,
        "generated_at": now_iso,
        "schema_version": 2,
        "coverage": {
            "measured_symbols": sorted(measured_symbols),
            "assumption_symbols": sorted(assumption_symbols),
        },
        "note": ("Измерено по публичным данным без ключей: спред — медиана "
                 "Kraken Spread, комиссия — публичный тариф тейкера Binance "
                 "Spot (roundtrip = вход+выход). Крипта торгуется спотом — "
                 "funding не применяется; slippage не измеряется (явно 0). "
                 "FX/XAU/DAX без публичного bid/ask остаются допущением."),
        "provenance": {
            "spread": {
                "source": "Kraken /0/public/Spread (медиана сэмплов)",
                "url": KRAKEN_SPREAD_URL,
                "samples_requested": int(samples),
                "fallback": "Binance /api/v3/ticker/bookTicker (один снимок)",
                "note": "относительный спред (ask-bid)/mid, доля цены",
            },
            "commission": {
                "source": "публичные тарифы Kraken Spot / Binance Spot",
                "roundtrip_rule": "2 * taker_fraction_per_side",
                "selected": PRIMARY_TAKER_VENUE,
                "tariffs": PUBLIC_TAKER_TARIFFS,
                "checked_at": TARIFF_CHECKED_AT,
            },
            "swap": {
                "applied": False,
                "source": BINANCE_FUNDING_URL,
                "note": ("funding не применяется: торгуем спот, не перп; "
                         "swap_pct_per_day = 0"),
            },
            "slippage": {
                "applied": False,
                "measured": False,
                "value_fraction": 0.0,
                "note": "slippage не измеряется; явно 0, не оценка",
            },
            "symbols": prov_symbols,
        },
    }
    if errors:
        meta["measurement_errors"] = errors

    return {
        "_meta": meta,
        "defaults": defaults,
        "symbols": rows,
    }


def write_measured_costs(data: dict, out: str | Path | None = None) -> Path:
    """Записать и провалидировать файл измеренных издержек (атомарно)."""
    from liquidity_desk.data.validate_costs import validate_costs

    target = Path(out).expanduser() if out is not None else DEFAULT_OUT
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + f".tmp-{os.getpid()}-{time.time_ns()}")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")
        ok, errors = validate_costs(tmp)
        if not ok:
            raise ValueError("measured costs не прошли валидацию: "
                             + "; ".join(errors))
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Measure public-venue costs into config/costs_measured.json")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT,
                        help="output path (default: config/costs_measured.json)")
    parser.add_argument("--samples", type=int, default=200,
                        help="spread samples to take median over (default 200)")
    parser.add_argument("--timeout", type=float, default=10.0)
    args = parser.parse_args(argv)
    data = build_measured_costs(samples=args.samples, timeout=args.timeout)
    path = write_measured_costs(data, args.out)
    meta = data["_meta"]
    summary = {
        "out": str(path),
        "measured_symbols": meta["coverage"]["measured_symbols"],
        "assumption_symbols": meta["coverage"]["assumption_symbols"],
        "measured": {sym: {
            "spread_pct": data["symbols"][sym]["spread_pct"],
            "commission_pct": data["symbols"][sym]["commission_pct"],
            "swap_pct_per_day": data["symbols"][sym]["swap_pct_per_day"],
            "slippage_pct": data["symbols"][sym]["slippage_pct"],
            "source": data["symbols"][sym]["source"],
        } for sym in meta["coverage"]["measured_symbols"]},
        "errors": meta.get("measurement_errors") or [],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 1 if summary["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
