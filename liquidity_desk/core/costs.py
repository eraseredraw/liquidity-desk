"""costs.py — модель издержек сделки: спред + комиссия + своп.

Почему отдельный модуль: бэктест/сетапы обязаны считать net, а gross
показывать отдельно. Пока нет MT5 demo-экспорта M1/тиков, значения по
умолчанию — консервативные ОЦЕНКИ (assumption), не измерения. Модуль несёт
флаг ``measured: false`` в каждом отчёте, чтобы UI и выводы не выдавали
оценку за факт.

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

# Opt-in measured-cost path (Master Audit P0-2). When this env var points to a
# validated measured-costs JSON, its values override the assumption config;
# a broken/incomplete file fails loudly instead of silently degrading back to
# assumptions. Unset env = documented assumption behaviour (measured=false).
MEASURED_COSTS_ENV = "LD_MEASURED_COSTS"
_measured_cache: tuple[str, float, dict] | None = None

# Консервативные оценки (assumption). НЕ измерения: заменяются данными из
# MT5 demo, когда появится экспорт спредов/комиссий/свопов.
DEFAULT_DEFAULTS = {
    "spread_pct": 0.00010,
    "commission_pct": 0.00005,
    "swap_pct_per_day": 0.00002,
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


def _load_measured(path_str: str) -> dict:
    """Read and validate a measured-costs file; fail loudly on any problem.

    The file must pass `data.validate_costs` (measured=true, real source,
    every field present/numeric/finite). Missing universe coverage is allowed
    but must stay visible: covered symbols are measured, the rest keep
    assumption values with honest per-symbol flags.
    """
    path = Path(path_str).expanduser()
    if not path.is_file():
        raise ValueError(f"{MEASURED_COSTS_ENV}: файл не найден: {path}")
    try:
        stat = path.stat().st_mtime
    except OSError as exc:
        raise ValueError(f"{MEASURED_COSTS_ENV}: файл недоступен: {exc}") from exc
    global _measured_cache
    if _measured_cache is not None and _measured_cache[0] == str(path) \
            and _measured_cache[1] == stat:
        return _measured_cache[2]
    from liquidity_desk.data.validate_costs import validate_costs
    ok, errors = validate_costs(path)
    if not ok:
        raise ValueError(f"{MEASURED_COSTS_ENV}: measured costs отклонены: "
                         + "; ".join(errors))
    data = json.loads(path.read_text(encoding="utf-8"))
    _measured_cache = (str(path), stat, data)
    return data


def load_costs(force: bool = False) -> dict:
    """Прочитать costs.json; без файла/битого JSON — встроенные оценки.

    Когда ``LD_MEASURED_COSTS`` указывает на валидированный файл измеренных
    издержек, его значения перекрывают оценки, а каждый символ честно
    помечен: покрыт измерением (measured=true) или остался на оценке
    (measured=false с source=assumption). Невалидный измеренный файл —
    громкий отказ, не тихий откат к оценкам.
    """
    env_path = os.environ.get(MEASURED_COSTS_ENV, "").strip()
    if not env_path and not force and COSTS_PATH.is_file():
        try:
            data = json.loads(COSTS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                merged = {
                    "_meta": {**_META, **(data.get("_meta") or {})},
                    "defaults": {**DEFAULT_DEFAULTS, **(data.get("defaults") or {})},
                    "symbols": {**DEFAULT_SYMBOLS, **(data.get("symbols") or {})},
                }
                return merged
        except (json.JSONDecodeError, OSError):
            pass
    merged = {"_meta": dict(_META), "defaults": dict(DEFAULT_DEFAULTS),
              "symbols": {k: dict(v) for k, v in DEFAULT_SYMBOLS.items()}}
    if not env_path:
        return merged
    measured = _load_measured(env_path)
    m_meta = measured.get("_meta") or {}
    m_defaults = measured.get("defaults") or {}
    m_symbols = measured.get("symbols") or {}
    covered = set(m_symbols)
    missing = sorted(set(DEFAULT_SYMBOLS) - covered)
    merged["defaults"] = {**merged["defaults"], **m_defaults}
    merged["symbols"] = {**merged["symbols"], **m_symbols}
    merged["_meta"] = {
        "source": str(m_meta.get("source") or "measured"),
        "measured": not missing,
        "date": m_meta.get("date"),
        "measured_file": env_path,
        "coverage": {
            "measured_symbols": sorted(covered),
            "assumption_symbols": missing,
        },
        "note": ("Измеренные издержки по покрытым символам; символы вне "
                 "покрытия остаются на консервативных оценках с "
                 "measured=false."),
    }
    merged["_measured_symbols"] = sorted(covered)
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
    base["source"] = (meta.get("source", "assumption") if is_measured
                      else "assumption")
    base["measured"] = bool(is_measured)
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
    total_pct = (c["spread_pct"] + c["commission_pct"]
                 + c["swap_pct_per_day"] * days)
    cost_price = abs(float(entry_price)) * total_pct
    return {
        "spread_pct": c["spread_pct"],
        "commission_pct": c["commission_pct"],
        "swap_pct": c["swap_pct_per_day"] * days,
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
