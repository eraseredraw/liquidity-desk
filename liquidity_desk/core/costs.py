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
from pathlib import Path

HERE = Path(__file__).resolve().parents[2]
COSTS_PATH = HERE / "config" / "costs.json"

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


def load_costs(force: bool = False) -> dict:
    """Прочитать costs.json; без файла/битого JSON — встроенные оценки.

    Кэш не обязателен: файл маленький, читается редко. ``force`` оставлен
    для симметрии с конфигами и тестов.
    """
    if not force and COSTS_PATH.is_file():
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
    return {"_meta": dict(_META), "defaults": dict(DEFAULT_DEFAULTS),
            "symbols": {k: dict(v) for k, v in DEFAULT_SYMBOLS.items()}}


def symbol_costs(symbol: str) -> dict:
    """Фракции издержек для символа + метаданные источника."""
    data = load_costs()
    base = dict(data["defaults"])
    base.update(data["symbols"].get(symbol.upper()) or {})
    meta = data.get("_meta") or _META
    base["source"] = meta.get("source", "assumption")
    base["measured"] = bool(meta.get("measured", False))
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
