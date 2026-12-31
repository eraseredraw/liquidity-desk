"""trading_gates.py — единый источник правды о том, какие инструменты торгуемы.

Holdout-вердикты из backtest_grid.json обязаны исполняться в рантайме, а не
жить строкой в advice.py. Этот модуль читает `symbol_gates` из
sentinel_config.json и отвечает на один вопрос: включён ли символ для живой
торговли, и если нет — почему.

Правила:
  - отсутствие конфига `symbol_gates` = все символы включены (обратная
    совместимость, свежий клон ничего не ломает);
  - gate живёт только здесь: advice/sentinel/alerts спрашивают этот модуль,
    а не парсят конфиг сами;
  - причина отключения — текст для человека, он же показывается в UI.
"""

from __future__ import annotations

import json
import math
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parents[2]
CONFIG_PATH = HERE / "config" / "sentinel_config.json"
BACKTEST_GRID_PATH = HERE / "reports" / "backtest_grid.json"

# Validation snapshot older than this is stale: gates that rely on it must be
# visibly marked, never silently trusted (Master Audit P0-1).
SNAPSHOT_STALE_DAYS = 45.0

# Вердикт протокола holdout (backtest_grid.json) на 2026-12: прошёл только
# GBPJPY; остальные — переобучение на решётке параметров. Источник: docs/PLAN.md
# (P2.2), thesis.validation_table(). При повторном grid-прогоне с новыми
# holdout-результатами эти записи обновляет владелец — вместе с таблицей.
DEFAULT_GATES: dict[str, dict] = {
    "XAUUSD": {"enabled": False,
               "reason": "holdout failed: grid overfit (docs/PLAN.md P2.2)"},
    "GBPUSD": {"enabled": False,
               "reason": "holdout failed: grid overfit (docs/PLAN.md P2.2)"},
    "EURUSD": {"enabled": False,
               "reason": "holdout failed: grid overfit (docs/PLAN.md P2.2)"},
    "GBPJPY": {"enabled": True, "reason": "holdout passed: WR 64.4% / +1.07R"},
    "DAX":    {"enabled": False,
               "reason": "holdout failed: grid overfit (docs/PLAN.md P2.2)"},
}

_CACHE: dict | None = None
_CACHE_MTIME: float | None = None
_EXTRA: dict = {}
# Per-symbol gate provenance: "default" | "symbol_gates". Cleared/refreshed
# together with _CACHE so status() can show where each gate came from.
_SOURCES: dict[str, str] = {}


def holdout_override(symbol: str) -> tuple[bool, str] | None:
    """Явное решение владельца считать символ пригодным к входу, несмотря
    на `holdout_ok=false` в backtest_grid.json. Читается из sentinel_config.json
    как `holdout_override: {SYM: {"enabled": true, "reason": "..."}}`.

    Возвращает (True, причина) только для symbols с явным enabled=true.
    Никаких данных бэктеста не подменяет: в UI/архиве остаётся исходный
    holdout_ok=false, а override виден отдельной пометкой.
    """
    extra = _cfg_extra()
    ov = extra.get("holdout_override") or {}
    item = ov.get(symbol.upper()) if isinstance(ov, dict) else None
    if isinstance(item, dict) and item.get("enabled") is True:
        return True, str(item.get("reason") or "владелец разрешил вход")
    return None


def _cfg_extra() -> dict:
    """Не-гейтовые флаги конфига, прочитанные вместе с gates."""
    load_gates()
    return _EXTRA


def validation_snapshot_status(now: float | None = None) -> dict:
    """Age/staleness of the validation snapshot behind the gates.

    Gates that rely on `reports/backtest_grid.json` must never be silently
    trusted when the snapshot is stale or unreadable: the status carries an
    explicit `stale` flag and the snapshot age instead (Master Audit P0-1).
    """
    if now is None:
        now = time.time()
    if not BACKTEST_GRID_PATH.is_file():
        return {"available": False, "stale": True, "age_days": None,
                "reason": "reports/backtest_grid.json отсутствует"}
    try:
        grid = json.loads(BACKTEST_GRID_PATH.read_text(encoding="utf-8"))
        generated = grid.get("generated")
        ts = datetime.fromisoformat(str(generated).replace("Z", "+00:00")).timestamp()
    except (OSError, json.JSONDecodeError, ValueError, TypeError, OverflowError):
        return {"available": False, "stale": True, "age_days": None,
                "reason": "backtest_grid.json не разбирается или generated некорректен"}
    if not math.isfinite(ts):
        return {"available": False, "stale": True, "age_days": None,
                "reason": "generated timestamp некорректен"}
    age_days = max(0.0, (float(now) - ts) / 86400.0)
    return {
        "available": True,
        "generated": str(generated),
        "age_days": round(age_days, 1),
        "stale_threshold_days": SNAPSHOT_STALE_DAYS,
        "stale": bool(age_days > SNAPSHOT_STALE_DAYS),
    }


def load_gates(force: bool = False) -> dict[str, dict]:
    """Gates по символам: {SYMBOL: {"enabled": bool, "reason": str}}.

    Читает `symbol_gates` из sentinel_config.json; без секции — DEFAULT_GATES.
    Конфиг перечитывается при изменении mtime файла (живой sentinel видит
    правки без перезапуска), с кэшем на время процесса.
    """
    global _CACHE, _CACHE_MTIME, _EXTRA, _SOURCES
    try:
        mtime = CONFIG_PATH.stat().st_mtime if CONFIG_PATH.is_file() else None
    except OSError:
        mtime = None
    if not force and _CACHE is not None and mtime == _CACHE_MTIME:
        return _CACHE
    gates = dict(DEFAULT_GATES)
    sources = {sym: "default" for sym in gates}
    extra: dict = {}
    if mtime is not None:
        try:
            cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if not isinstance(cfg, dict):
                raise ValueError("sentinel_config.json: top level must be an object")
            extra["observe_all"] = bool(cfg.get("observe_all", False))
            extra["holdout_override"] = cfg.get("holdout_override") or {}
            override = cfg.get("symbol_gates")
            if isinstance(override, dict):
                for sym, g in override.items():
                    if isinstance(g, dict):
                        sym = sym.upper()
                        gates[sym] = {
                            "enabled": bool(g.get("enabled", True)),
                            "reason": str(g.get("reason", "")),
                        }
                        sources[sym] = "symbol_gates"
        except (json.JSONDecodeError, OSError, ValueError):
            pass  # битый конфиг не должен ронять торговый путь
    _CACHE, _CACHE_MTIME, _EXTRA, _SOURCES = gates, mtime, extra, sources
    return gates


def is_enabled(symbol: str) -> bool:
    """True, если символ допущен к живой торговле. Неизвестный символ = True
    (гейт управляет известным списком, а не чёрным списком всего мира)."""
    g = load_gates().get(symbol.upper())
    return True if g is None else bool(g.get("enabled"))


def is_observable(symbol: str) -> bool:
    """Сymbol participates in analysis/signal logging.

    With `observe_all` the whole configured universe is analysed and recorded,
    so unvalidated instruments still accumulate measured outcomes. Without it,
    observation == tradability (legacy P2.2 behaviour)."""
    if _cfg_extra().get("observe_all"):
        return True
    return is_enabled(symbol)


def gate_mode(symbol: str) -> str:
    """'trade' | 'observe' | 'off' — один ярлык для UI и архива."""
    if is_enabled(symbol):
        return "trade"
    return "observe" if is_observable(symbol) else "off"


def gate_reason(symbol: str) -> str | None:
    """Текст причины отключения или None, если символ включён/неизвестен."""
    g = load_gates().get(symbol.upper())
    if g is None or g.get("enabled", True):
        return None
    return g.get("reason") or "disabled by symbol_gates"


def status() -> dict:
    """Снимок гейтов для UI/статуса: символы без гейта тоже показываем.

    Каждая запись дополнительно фиксирует: `source` (default | symbol_gates),
    `owner_override` (явное решение владельца при holdout_override) и
    возраст/свежесть validation snapshot (`snapshot_age_days`,
    `snapshot_stale`) — stale-снимок не молчит, а помечает гейт
    (Master Audit P0-1).
    """
    gates = load_gates(force=True)
    snap = validation_snapshot_status()
    out = {}
    for sym, g in sorted(gates.items()):
        entry = {
            "enabled": bool(g.get("enabled", True)),
            "reason": g.get("reason", ""),
            "source": _SOURCES.get(sym, "default"),
            "owner_override": holdout_override(sym) is not None,
            "snapshot_generated": snap.get("generated"),
            "snapshot_age_days": snap.get("age_days"),
            "snapshot_stale": bool(snap.get("stale")),
        }
        out[sym] = entry
    return out
