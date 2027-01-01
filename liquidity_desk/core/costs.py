"""costs.py — модель издержек сделки: спред + комиссия + своп.

Почему отдельный модуль: бэктест/сетапы обязаны считать net, а gross
показывать отдельно. Значения из config/costs.json — консервативные ОЦЕНКИ
(assumption), не измерения. Если рядом лежит config/costs_measured.json
(сборщик: data/measure_costs.py) или задан LD_MEASURED_COSTS, измеренные
издержки перекрывают оценки по покрытым символам, а остальные честно остаются
assumption с measured=false. Модуль несёт флаг ``measured`` на уровне символа.

Формула (в долях от цены входа, round-trip):
    total_pct = spread_pct + commission_pct + swap_pct_per_day * days
    cost_price = entry * total_pct
    cost_r = cost_price / abs(entry - stop)     # 1R = расстояние до стопа
    net_r = gross_r - cost_r

Конфиг: costs.json (правится без кода; отсутствие файла = встроенные оценки).
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

HERE = Path(__file__).resolve().parents[2]
COSTS_PATH = HERE / "config" / "costs.json"
MEASURED_COSTS_PATH = HERE / "config" / "costs_measured.json"

# Opt-in measured-cost path (Master Audit P0-2). When this env var points to a
# validated measured-costs JSON, its values override the assumption config;
# otherwise config/costs_measured.json is picked up automatically when present.
# A broken/incomplete file fails loudly instead of silently degrading back to
# assumptions. No measured file = documented assumption behaviour (measured=false).
MEASURED_COSTS_ENV = "LD_MEASURED_COSTS"
_measured_cache: tuple[str, float, dict] | None = None

# Консервативные оценки (assumption). НЕ измерения: заменяются данными из
# MT5 demo, когда появится экспорт спредов/комиссий/свопов.
DEFAULT_DEFAULTS = {
    "spread_pct": 0.00010,
    "commission_pct": 0.00005,
    "swap_pct_per_day": 0.00002,
    "slippage_pct": 0.0,
}
DEFAULT_SYMBOLS = {
    "EURUSD": {"spread_pct": 0.00007, "commission_pct": 0.00005, "swap_pct_per_day": 0.00002},
    "GBPUSD": {"spread_pct": 0.00009, "commission_pct": 0.00005, "swap_pct_per_day": 0.00002},
    "AUDUSD": {"spread_pct": 0.00010, "commission_pct": 0.00005, "swap_pct_per_day": 0.00002},
    "USDCHF": {"spread_pct": 0.00010, "commission_pct": 0.00005, "swap_pct_per_day": 0.00002},
    "USDJPY": {"spread_pct": 0.00007, "commission_pct": 0.00005, "swap_pct_per_day": 0.00002},
    "EURJPY": {"spread_pct": 0.00010, "commission_pct": 0.00005, "swap_pct_per_day": 0.00002},
    "GBPJPY": {"spread_pct": 0.00015, "commission_pct": 0.00005, "swap_pct_per_day": 0.00002},
    "XAUUSD": {"spread_pct": 0.00008, "commission_pct": 0.0, "swap_pct_per_day": 0.00003},
    "DAX": {"spread_pct": 0.00008, "commission_pct": 0.0, "swap_pct_per_day": 0.00002},
    "BTCUSD": {"spread_pct": 0.00020, "commission_pct": 0.0, "swap_pct_per_day": 0.0},
}
_META = {
    "source": "assumption",
    "measured": False,
    "date": "2026-12-17",
    "note": "MT5 demo export недоступен: значения — оценки, не измерения.",
}


def _load_measured(path_str: str, label: str | None = None) -> dict:
    """Read and validate a measured-costs file; fail loudly on any problem.

    The file must pass `data.validate_costs` (measured=true, real source,
    every field present/numeric/finite). Missing universe coverage is allowed
    but must stay visible: covered symbols are measured, the rest keep
    assumption values with honest per-symbol flags.
    """
    label = label or MEASURED_COSTS_ENV
    path = Path(path_str).expanduser()
    if not path.is_file():
        raise ValueError(f"{label}: файл не найден: {path}")
    try:
        stat = path.stat().st_mtime
    except OSError as exc:
        raise ValueError(f"{label}: файл недоступен: {exc}") from exc
    global _measured_cache
    if _measured_cache is not None and _measured_cache[0] == str(path) \
            and _measured_cache[1] == stat:
        return _measured_cache[2]
    from liquidity_desk.data.validate_costs import validate_costs
    ok, errors = validate_costs(path)
    if not ok:
        raise ValueError(f"{label}: measured costs отклонены: "
                         + "; ".join(errors))
    data = json.loads(path.read_text(encoding="utf-8"))
    _measured_cache = (str(path), stat, data)
    return data


def _assumption_base(force: bool = False) -> dict:
    if not force and COSTS_PATH.is_file():
        try:
            data = json.loads(COSTS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {
                    "_meta": {**_META, **(data.get("_meta") or {})},
                    "defaults": {**DEFAULT_DEFAULTS, **(data.get("defaults") or {})},
                    "symbols": {**DEFAULT_SYMBOLS, **(data.get("symbols") or {})},
                }
        except (json.JSONDecodeError, OSError):
            pass
    return {"_meta": dict(_META), "defaults": dict(DEFAULT_DEFAULTS),
            "symbols": {k: dict(v) for k, v in DEFAULT_SYMBOLS.items()}}


_COST_FIELDS = ("spread_pct", "commission_pct", "swap_pct_per_day", "slippage_pct")


def _cost_only(row: dict) -> dict:
    return {k: row[k] for k in _COST_FIELDS if k in row}


def load_costs(force: bool = False) -> dict:
    """Прочитать costs.json; без файла/битого JSON — встроенные оценки.

    Когда ``LD_MEASURED_COSTS`` указывает на валидированный файл измеренных
    издержек (приоритет) или в репозитории есть config/costs_measured.json,
    его значения перекрывают оценки, а каждый символ честно помечен: покрыт
    измерением (measured=true) или остался на оценке (measured=false с
    source=assumption). Невалидный измеренный файл — громкий отказ, не тихий
    откат к оценкам.
    """
    merged = _assumption_base(force=force)
    env_path = os.environ.get(MEASURED_COSTS_ENV, "").strip()
    auto_path = Path(MEASURED_COSTS_PATH).expanduser()
    if env_path:
        measured_path, label = env_path, MEASURED_COSTS_ENV
    elif auto_path.is_file():
        measured_path, label = str(auto_path), "config/costs_measured.json"
    else:
        return merged
    measured = _load_measured(measured_path, label)
    m_meta = measured.get("_meta") or {}
    m_defaults = measured.get("defaults") or {}
    m_symbols = measured.get("symbols") or {}
    measured_rows = {}
    assumption_rows = {}
    for sym, row in m_symbols.items():
        if isinstance(row, dict) and row.get("measured") is False:
            assumption_rows[sym] = row
        else:
            measured_rows[sym] = row
    covered = set(measured_rows)
    missing = sorted(set(DEFAULT_SYMBOLS) - covered)
    # Measured defaults apply ONLY inside measured coverage: uncovered symbols
    # must keep their assumption values (including assumption slippage), never
    # inherit a measured slippage/commission they were not measured for.
    merged["defaults"] = dict(merged["defaults"])
    for sym, row in assumption_rows.items():
        base = merged["symbols"].get(sym, {})
        merged["symbols"][sym] = {**base, **_cost_only(row)}
    for sym in covered:
        base = merged["symbols"].get(sym, {})
        merged["symbols"][sym] = {**base, **m_defaults,
                                  **_cost_only(m_symbols[sym])}
    merged["_meta"] = {
        "source": str(m_meta.get("source") or "measured"),
        "measured": not missing,
        "date": m_meta.get("date"),
        "measured_file": measured_path,
        "coverage": {
            "measured_symbols": sorted(covered),
            "assumption_symbols": missing,
        },
        "note": ("Измеренные издержки по покрытым символам; символы вне "
                 "покрытия остаются на консервативных оценках с "
                 "measured=false."),
    }
    if m_meta.get("provenance") is not None:
        merged["_meta"]["provenance"] = m_meta.get("provenance")
    if m_meta.get("schema_version") is not None:
        merged["_meta"]["schema_version"] = m_meta.get("schema_version")
    merged["_measured_symbols"] = sorted(covered)
    merged["_measured_sources"] = {
        sym: str(m_symbols[sym].get("source"))
        for sym in covered
        if isinstance(m_symbols[sym], dict) and m_symbols[sym].get("source")
    }
    return merged


def symbol_costs(symbol: str) -> dict:
    """Фракции издержек для символа + метаданные источника.

    Флаг `measured` честен на уровне символа: символ из измеренного файла —
    measured=true, символ вне покрытия измерения — оценка (false), даже если
    глобальное покрытие частичное.
    """
    data = load_costs()
    base = dict(data["defaults"])
    measured_symbols = set(data.get("_measured_symbols") or [])
    is_measured = symbol.upper() in measured_symbols
    base.update(data["symbols"].get(symbol.upper()) or {})
    meta = data.get("_meta") or _META
    prov = ((meta.get("provenance") or {}).get("symbols") or {}).get(
        symbol.upper()) if is_measured else None
    row_source = (data.get("_measured_sources") or {}).get(symbol.upper())
    base["source"] = (str((prov or {}).get("source") or row_source
                          or meta.get("source") or "measured")
                      if is_measured else "assumption")
    base["measured"] = bool(is_measured)
    if prov:
        base["provenance"] = prov
    return base


def cost_r(symbol: str, entry_price: float, stop_price: float,
           days: float = 0.0) -> dict:
    """Издержки сделки в R (1R = |entry - stop|)."""
    if not entry_price or not stop_price:
        raise ValueError("entry_price и stop_price обязательны")
    risk = abs(float(entry_price) - float(stop_price))
    if risk <= 0:
        raise ValueError("entry_price и stop_price не могут совпадать")
    c = symbol_costs(symbol)
    days = max(0.0, float(days or 0.0))
    slippage_pct = float(c.get("slippage_pct", 0.0) or 0.0)
    total_pct = (c["spread_pct"] + c["commission_pct"]
                 + c["swap_pct_per_day"] * days + slippage_pct)
    cost_price = abs(float(entry_price)) * total_pct
    return {
        "spread_pct": c["spread_pct"],
        "commission_pct": c["commission_pct"],
        "swap_pct": c["swap_pct_per_day"] * days,
        "slippage_pct": slippage_pct,
        "total_pct": total_pct,
        "cost_price": cost_price,
        "cost_r": cost_price / risk,
        "measured": c["measured"],
        "source": c["source"],
    }


def net_r(gross_r: float, symbol: str, entry_price: float, stop_price: float,
          days: float = 0.0) -> dict:
    """gross и net раздельно: gross_r не подменяется net-числом."""
    c = cost_r(symbol, entry_price, stop_price, days)
    return {
        "gross_r": float(gross_r),
        "cost_r": c["cost_r"],
        "net_r": float(gross_r) - c["cost_r"],
        "measured": c["measured"],
        "source": c["source"],
    }


# ── Phase D (S6): cost scenarios + expectancy sensitivity ───────────────────
# Scenario multipliers are applied to the configured cost values above. A
# scaled scenario is ALWAYS an assumption, even when the base values came from
# a validated measured-costs file: multiplying a measurement by a stress
# factor is a scenario, not a measurement. Existing `measured` flags in
# symbol_costs()/cost_r()/net_r() are left untouched.
COST_SCENARIO_MULTIPLIERS = {
    "base": 1.0,
    "pessimistic": 2.0,
    "optimistic": 0.5,
}


def _finite(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)))


def cost_scenarios() -> dict:
    """Configured-cost scenarios: base / pessimistic / optimistic multipliers.

    Top-level keys are exactly ``base``, ``pessimistic`` and ``optimistic``
    (plus ``_meta``). Each scenario maps every configured symbol to
    spread/commission/swap fractions and explicit provenance flags. Non-base
    scenarios are never marked measured; base keeps the per-symbol measured
    flag of the configured values so the source stays honest.
    """
    data = load_costs()
    symbols = sorted(data.get("symbols") or {})
    base_by_symbol = {}
    base_measured = []
    for symbol in symbols:
        c = symbol_costs(symbol)
        entry = {
            "spread_pct": c["spread_pct"],
            "commission_pct": c["commission_pct"],
            "swap_pct_per_day": c["swap_pct_per_day"],
            "slippage_pct": float(c.get("slippage_pct", 0.0) or 0.0),
            "measured": bool(c["measured"]),
            "source": c["source"],
            "base_measured": bool(c["measured"]),
        }
        base_by_symbol[symbol] = entry
        if entry["measured"]:
            base_measured.append(symbol)

    out = {
        "_meta": {
            "source": "assumption_scenario",
            "measured": False,
            "base_costs_measured": bool(base_measured),
            "measured_base_symbols": base_measured,
            "multipliers": dict(COST_SCENARIO_MULTIPLIERS),
            "rate_unit": "cost_fraction_of_price_round_trip",
            "note": ("Сценарии — множители на configured costs; это оценки/"
                     "допущения, не измеренные издержки. Базовый сценарий "
                     "сохраняет measured-флаг исходных значений, остальные "
                     "всегда assumption_scenario/measured=false."),
        }
    }
    for name, mult in COST_SCENARIO_MULTIPLIERS.items():
        table = {}
        for symbol in symbols:
            c = base_by_symbol[symbol]
            if name == "base":
                scaled = {
                    "spread_pct": c["spread_pct"],
                    "commission_pct": c["commission_pct"],
                    "swap_pct_per_day": c["swap_pct_per_day"],
                    "slippage_pct": c["slippage_pct"],
                }
                measured = c["measured"]
                source = c["source"]
            else:
                scaled = {
                    "spread_pct": round(c["spread_pct"] * mult, 12),
                    "commission_pct": round(c["commission_pct"] * mult, 12),
                    "swap_pct_per_day": round(c["swap_pct_per_day"] * mult, 12),
                    "slippage_pct": round(c["slippage_pct"] * mult, 12),
                }
                measured = False
                source = "assumption_scenario"
            table[symbol] = {
                **scaled,
                "scenario": name,
                "multiplier": mult,
                "measured": measured,
                "source": source,
                "base_measured": c["base_measured"],
            }
        out[name] = table
    return out


def _trade_cost_rows(trades) -> tuple[list[dict], int]:
    """Extract finite gross_r/cost_r pairs; unknown rows are skipped, not invented."""
    if isinstance(trades, dict):
        trades = trades.get("orders")
    if not isinstance(trades, (list, tuple)):
        return [], 0
    rows = []
    skipped = 0
    for trade in trades:
        if not isinstance(trade, dict):
            skipped += 1
            continue
        gross = trade.get("gross_r")
        cost = trade.get("cost_r")
        closed = trade.get("closed_r")
        if not _finite(gross) and _finite(closed) and _finite(cost):
            gross = float(closed) + float(cost)
        if not _finite(cost) and _finite(gross) and _finite(closed):
            cost = float(gross) - float(closed)
        if not _finite(gross) or not _finite(cost):
            skipped += 1
            continue
        gross_f, cost_f = float(gross), float(cost)
        if cost_f < 0:
            skipped += 1
            continue
        rows.append({
            "gross_r": gross_f,
            "cost_r": cost_f,
            "costs_measured": bool(trade.get("costs_measured")),
        })
    return rows, skipped


def expectancy_under_scenarios(trades) -> dict:
    """Average net R (expectancy) of closed trades under cost scenarios.

    Accepts a list of trade/order dicts (or a snapshot dict with ``orders``).
    Each trade needs ``gross_r`` plus either ``cost_r`` or a ``closed_r``
    consistent with gross-cost. Missing/non-finite rows are skipped and
    reported, never fabricated. Every scenario result is explicitly
    ``measured=False``; the base-source flag is reported separately.
    """
    rows, skipped = _trade_cost_rows(trades)
    n = len(rows)
    out = {
        "_meta": {
            "source": "assumption_scenario",
            "measured": False,
            "multipliers": dict(COST_SCENARIO_MULTIPLIERS),
            "note": ("Ожидание под сценарными издержками — sensitivity к "
                     "допущениям, не измерение и не заявление о прибыльности."),
        },
        "status": "ok" if n else "no_data",
        "n_trades": n,
        "skipped_trades": skipped,
        "base_costs_measured": any(r["costs_measured"] for r in rows) if n else False,
    }
    for name, mult in COST_SCENARIO_MULTIPLIERS.items():
        if not n:
            out[name] = {
                "scenario": name,
                "multiplier": mult,
                "n_trades": 0,
                "avg_gross_r": None,
                "avg_cost_r": None,
                "expectancy_r": None,
                "total_r": None,
                "winrate_pct": None,
                "profit_factor": None,
                "n_wins": 0,
                "n_losses": 0,
                "measured": False,
                "base_costs_measured": False,
            }
            continue
        gross_values = [r["gross_r"] for r in rows]
        nets = [r["gross_r"] - r["cost_r"] * mult for r in rows]
        wins = sum(1 for v in nets if v > 0)
        losses = n - wins
        gross_wins = sum(v for v in nets if v > 0)
        gross_losses = -sum(v for v in nets if v < 0)
        out[name] = {
            "scenario": name,
            "multiplier": mult,
            "n_trades": n,
            "avg_gross_r": round(sum(gross_values) / n, 4),
            "avg_cost_r": round(sum(r["cost_r"] for r in rows) / n * mult, 4),
            "expectancy_r": round(sum(nets) / n, 4),
            "total_r": round(sum(nets), 4),
            "winrate_pct": round(100.0 * wins / n, 2),
            "profit_factor": (round(gross_wins / gross_losses, 3)
                              if gross_losses > 0 else None),
            "n_wins": wins,
            "n_losses": losses,
            "measured": False,
            "base_costs_measured": any(r["costs_measured"] for r in rows),
        }
    return out
