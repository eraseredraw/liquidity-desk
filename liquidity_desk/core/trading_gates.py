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
from pathlib import Path

HERE = Path(__file__).resolve().parents[2]
CONFIG_PATH = HERE / "config" / "sentinel_config.json"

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


def load_gates(force: bool = False) -> dict[str, dict]:
    """Gates по символам: {SYMBOL: {"enabled": bool, "reason": str}}.

    Читает `symbol_gates` из sentinel_config.json; без секции — DEFAULT_GATES.
    Конфиг перечитывается при изменении mtime файла (живой sentinel видит
    правки без перезапуска), с кэшем на время процесса.
    """
    global _CACHE, _CACHE_MTIME, _EXTRA
    try:
        mtime = CONFIG_PATH.stat().st_mtime if CONFIG_PATH.is_file() else None
    except OSError:
        mtime = None
    if not force and _CACHE is not None and mtime == _CACHE_MTIME:
        return _CACHE
    gates = dict(DEFAULT_GATES)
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
                        gates[sym.upper()] = {
                            "enabled": bool(g.get("enabled", True)),
                            "reason": str(g.get("reason", "")),
                        }
        except (json.JSONDecodeError, OSError, ValueError):
            pass  # битый конфиг не должен ронять торговый путь
    _CACHE, _CACHE_MTIME, _EXTRA = gates, mtime, extra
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
    """Снимок гейтов для UI/статуса: символы без гейта тоже показываем."""
    gates = load_gates(force=True)
    return {sym: {"enabled": bool(g.get("enabled", True)),
                  "reason": g.get("reason", "")}
            for sym, g in sorted(gates.items())}
