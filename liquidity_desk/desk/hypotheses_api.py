"""hypotheses_api.py — API реестра гипотез «Конвейер гипотез» (/api/desk/hypotheses/*).

Читает хранилище var/desk_hypotheses.json (пишет его движок hypotheses.py) и
отдаёт список/детали/промоушен кандидата в форвардный paper-трекинг.

Эндпоинты:
  GET  /api/desk/hypotheses            — список + counts + multiple_testing (equity <= 60 точек)
  GET  /api/desk/hypotheses/{id}       — детали: definition, metrics, gates, per_symbol,
                                         per_year, equity <= 200, trades <= 50, forward_paper
  POST /api/desk/hypotheses/{id}/promote — только для candidate (вызывает hypotheses.promote(id))

Безопасное чтение: файла нет → 200 с пустым списком и note; битый JSON → 503 с {error}.
Модуль не падает 500-трейсом: любые проблемы движка/данных отдают JSON с {error}.
"""
from __future__ import annotations

import importlib
import json
import math
import numbers
import os
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/desk/hypotheses", tags=["hypotheses"])

HERE = Path(__file__).resolve().parents[2]
DEFAULT_STORE = HERE / "var" / "desk_hypotheses.json"
DEFAULT_FORWARD_STATE = HERE / "var" / "desk_hyp_forward.json"
DEFAULT_FORWARD_LOG = HERE / "var" / "desk_hyp_forward.jsonl"

ENV_STORE = "LD_DESK_HYPOTHESES"
ENV_FORWARD_STATE = "LD_DESK_HYP_FORWARD"
ENV_FORWARD_LOG = "LD_DESK_HYP_FORWARD_LOG"

SCHEMA_VERSION = "hypotheses_v1"
LIST_EQUITY_LIMIT = 60
DETAIL_EQUITY_LIMIT = 200
DETAIL_TRADES_LIMIT = 50
DEFAULT_FDR_Q = 0.05
ID_RE = re.compile(r"^[a-z0-9_]{3,48}$")
EMPTY_NOTE = (
    "Реестр гипотез ещё не считался — запусти "
    "python -m liquidity_desk.desk.hypotheses run"
)
DEFAULT_MT_NOTE = (
    "Кандидат — только гипотеза, прошедшая все гейты; q — поправка "
    "Benjamini–Hochberg по всему реестру."
)
DEFINITION_KEYS = (
    "id", "title", "family", "horizon", "tf", "symbols", "direction",
    "entry", "stop", "target", "hold_bars", "execution", "filters", "notes",
    "registered_at",
)
CLOSED_TRADE_STATUSES = {
    "closed", "closed_tp", "closed_sl", "closed_timeout", "closed_invalidated",
    "closed_be", "closed_manual", "done",
}
OPEN_TRADE_STATUSES = {"open", "pending", "active", "triggered"}


class StorageError(RuntimeError):
    """Хранилище гипотез отсутствует в пригодном виде (→ 503)."""


class EngineUnavailable(RuntimeError):
    """Модуль-движок hypotheses.py недоступен (→ 503)."""


class PromoteConflict(RuntimeError):
    """Промоушен невозможен для текущего статуса (→ 409)."""


class PromoteBadRequest(RuntimeError):
    """Некорректный запрос промоушена (→ 400)."""


def hypotheses_path() -> Path:
    env = os.environ.get(ENV_STORE, "").strip()
    return Path(env) if env else DEFAULT_STORE


def forward_state_path() -> Path:
    env = os.environ.get(ENV_FORWARD_STATE, "").strip()
    return Path(env) if env else DEFAULT_FORWARD_STATE


def forward_log_path() -> Path:
    env = os.environ.get(ENV_FORWARD_LOG, "").strip()
    return Path(env) if env else DEFAULT_FORWARD_LOG


def _err(message: str, status_code: int, code: str) -> JSONResponse:
    return JSONResponse(
        {"error": message, "code": code},
        status_code=status_code,
    )


def _sanitize(value: Any) -> Any:
    """Рекурсивно привести к JSON-safe виду: NaN/Inf → None, ключи → str."""
    if isinstance(value, dict):
        return {str(k): _sanitize(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize(v) for v in value]
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, numbers.Integral):
        return int(value)
    if isinstance(value, numbers.Real):
        f = float(value)
        return f if math.isfinite(f) else None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def _is_num(value: Any) -> bool:
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, numbers.Real):
        return math.isfinite(float(value))
    return False


def _downsample(points: Any, limit: int) -> list:
    if not isinstance(points, list):
        return []
    if limit <= 0:
        return []
    if len(points) <= limit:
        return list(points)
    if limit == 1:
        return [points[-1]]
    step = (len(points) - 1) / (limit - 1)
    idx = sorted({int(round(i * step)) for i in range(limit)})
    return [points[i] for i in idx if 0 <= i < len(points)]


def _read_store() -> dict | None:
    path = hypotheses_path()
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise StorageError(f"Не удалось прочитать хранилище гипотез: {exc}") from exc
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, ValueError) as exc:
        raise StorageError(
            f"Хранилище гипотез повреждено: невалидный JSON ({exc})"
        ) from exc
    if not isinstance(data, dict):
        raise StorageError("Хранилище гипотез повреждено: ожидается JSON-объект")
    hyps = data.get("hypotheses")
    if hyps is not None and not isinstance(hyps, list):
        raise StorageError(
            "Хранилище гипотез повреждено: поле hypotheses должно быть списком"
        )
    return data


def _hypotheses(data: dict | None) -> list[dict]:
    if not isinstance(data, dict):
        return []
    raw = data.get("hypotheses")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def _compute_counts(items: list[dict]) -> dict:
    counts = {"total": len(items), "candidate": 0, "rejected": 0,
              "insufficient": 0, "promoted": 0}
    for item in items:
        status = str(item.get("status") or "").strip().lower()
        if item.get("promoted_to_forward") is True or status == "promoted":
            counts["promoted"] += 1
        elif status in ("candidate", "rejected", "insufficient"):
            counts[status] += 1
    return counts


def _multiple_testing(data: dict | None, total: int) -> dict:
    raw = data.get("multiple_testing") if isinstance(data, dict) else None
    mt = raw if isinstance(raw, dict) else {}
    n_tested = mt.get("n_tested")
    n_tested = int(n_tested) if _is_num(n_tested) and float(n_tested) >= 0 else total
    fdr_q = mt.get("fdr_q")
    fdr_q = float(fdr_q) if _is_num(fdr_q) else DEFAULT_FDR_Q
    note = mt.get("note")
    if not isinstance(note, str) or not note.strip():
        note = DEFAULT_MT_NOTE
    out = dict(mt)
    out.update({"n_tested": n_tested, "fdr_q": fdr_q, "note": note})
    return out


def _summary(item: dict) -> dict:
    metrics = item.get("metrics") if isinstance(item.get("metrics"), dict) else {}
    gates = item.get("gates") if isinstance(item.get("gates"), dict) else {}
    equity = _downsample(item.get("equity"), LIST_EQUITY_LIMIT)
    summary = dict(item)
    summary["metrics"] = metrics
    summary["gates"] = gates
    summary["equity"] = equity
    summary["status"] = str(item.get("status") or "insufficient")
    summary["promoted_to_forward"] = bool(item.get("promoted_to_forward"))
    return summary


def _find_item(items: list[dict], hyp_id: str) -> dict | None:
    for item in items:
        if str(item.get("id") or "") == hyp_id:
            return item
    return None


def _definition_of(item: dict) -> dict:
    raw = item.get("definition")
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        return {"notes": raw}
    out = {}
    for key in DEFINITION_KEYS:
        if key in item and item[key] is not None:
            out[key] = item[key]
    return out


def _iter_records(obj: Any, depth: int = 0):
    if depth > 6:
        return
    if isinstance(obj, dict):
        yield obj
        for value in obj.values():
            yield from _iter_records(value, depth + 1)
    elif isinstance(obj, list):
        for value in obj:
            yield from _iter_records(value, depth + 1)


def _read_forward_state() -> Any:
    path = forward_state_path()
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _forward_record(state: Any, hyp_id: str) -> dict | None:
    if state is None:
        return None
    if isinstance(state, dict):
        direct = state.get(hyp_id)
        if isinstance(direct, dict):
            return direct
        for key in ("hypotheses", "items", "forward", "promoted", "positions",
                    "records", "entries"):
            sub = state.get(key)
            if isinstance(sub, dict) and isinstance(sub.get(hyp_id), dict):
                return sub[hyp_id]
            if isinstance(sub, list):
                for rec in sub:
                    if isinstance(rec, dict) and _record_hyp_id(rec) == hyp_id:
                        return rec
    for rec in _iter_records(state):
        if rec is not state and _record_hyp_id(rec) == hyp_id:
            return rec
    return None


def _record_hyp_id(rec: dict) -> str:
    for key in ("hypothesis_id", "hyp_id", "id"):
        val = rec.get(key)
        if isinstance(val, str) and val:
            return val
    return ""


def _read_forward_journal(hyp_id: str) -> list[dict]:
    path = forward_log_path()
    if not path.is_file():
        return []
    out = []
    try:
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if not isinstance(rec, dict):
                    continue
                if _record_hyp_id(rec) == hyp_id:
                    out.append(rec)
    except OSError:
        return []
    return out


def _trade_net_r(rec: dict) -> float | None:
    for key in ("net_r", "r_net", "r", "result_r"):
        val = rec.get(key)
        if _is_num(val):
            return float(val)
    outcome = rec.get("outcome")
    if isinstance(outcome, dict):
        for key in ("net_r", "r_net", "r"):
            val = outcome.get(key)
            if _is_num(val):
                return float(val)
    return None


def _trade_closed(rec: dict) -> bool:
    status = str(rec.get("status") or "").strip().lower()
    if status in CLOSED_TRADE_STATUSES:
        return True
    if status in OPEN_TRADE_STATUSES:
        return False
    if rec.get("closed_at_utc") or rec.get("exit_at_utc") or rec.get("exit_price") is not None:
        return True
    return _trade_net_r(rec) is not None


def _forward_paper(item: dict, state: Any = None) -> dict | None:
    hyp_id = str(item.get("id") or "")
    if state is None:
        state = _read_forward_state()
    rec = _forward_record(state, hyp_id)
    promoted = bool(
        item.get("promoted_to_forward") is True
        or str(item.get("status") or "").strip().lower() == "promoted"
        or rec is not None
    )
    if not promoted:
        return None
    journal = _read_forward_journal(hyp_id)
    closed = [r for r in journal if _trade_closed(r)]
    open_trades = [r for r in journal if not _trade_closed(r)]
    if journal:
        n_open = len(open_trades)
        n_closed = len(closed)
        vals = [v for v in (_trade_net_r(r) for r in closed) if v is not None]
        avg_r_net = round(sum(vals) / len(vals), 6) if vals else None
    else:
        rec_dict = rec if isinstance(rec, dict) else {}
        stats = rec_dict.get("stats") if isinstance(rec_dict.get("stats"), dict) else {}
        src = stats if stats else rec_dict

        def _pick(*keys):
            for key in keys:
                if _is_num(src.get(key)):
                    return src.get(key)
            return None

        n_open_v = _pick("n_open", "open", "open_count")
        n_closed_v = _pick("n_closed", "closed", "closed_count", "n")
        avg_v = _pick("avg_r_net", "avg_r")
        n_open = int(n_open_v) if n_open_v is not None else 0
        n_closed = int(n_closed_v) if n_closed_v is not None else 0
        avg_r_net = round(float(avg_v), 6) if avg_v is not None else None
    out = {
        "promoted": True,
        "n_open": n_open,
        "n_closed": n_closed,
        "avg_r_net": avg_r_net,
    }
    if isinstance(rec, dict):
        for key in ("promoted_at_utc", "since_utc", "started_at_utc", "status"):
            if rec.get(key) is not None:
                out[key] = rec[key]
    return out


def _detail(item: dict) -> dict:
    metrics = item.get("metrics") if isinstance(item.get("metrics"), dict) else {}
    gates = item.get("gates") if isinstance(item.get("gates"), dict) else {}
    per_symbol = item.get("per_symbol")
    if per_symbol is None:
        per_symbol = metrics.get("per_symbol")
    if per_symbol is None:
        per_symbol = {}
    per_year = item.get("per_year")
    if per_year is None:
        per_year = metrics.get("per_year")
    if per_year is None:
        per_year = {}
    raw_trades = item.get("trades")
    if not isinstance(raw_trades, list):
        raw_trades = item.get("recent_trades")
    if not isinstance(raw_trades, list):
        raw_trades = []
    trades = raw_trades[-DETAIL_TRADES_LIMIT:] if len(raw_trades) > DETAIL_TRADES_LIMIT else raw_trades
    equity_src = item.get("equity")
    if not isinstance(equity_src, list):
        equity_src = metrics.get("equity")
    detail = dict(item)
    detail.update({
        "definition": _definition_of(item),
        "metrics": metrics,
        "gates": gates,
        "per_symbol": per_symbol,
        "per_year": per_year,
        "equity": _downsample(equity_src, DETAIL_EQUITY_LIMIT),
        "trades": list(trades),
        "forward_paper": _forward_paper(item),
        "status": str(item.get("status") or "insufficient"),
        "promoted_to_forward": bool(item.get("promoted_to_forward")),
    })
    return detail


def _load_engine():
    try:
        mod = importlib.import_module("liquidity_desk.desk.hypotheses")
    except Exception as exc:
        raise EngineUnavailable(
            "Движок гипотез недоступен: модуль liquidity_desk.desk.hypotheses "
            f"не найден или не импортируется ({type(exc).__name__}: {exc})"
        ) from exc
    if mod is None or not callable(getattr(mod, "promote", None)):
        raise EngineUnavailable(
            "Движок гипотез недоступен: в liquidity_desk.desk.hypotheses "
            "нет функции promote(id)"
        )
    return mod


@router.get("")
def list_hypotheses():
    try:
        data = _read_store()
    except StorageError as exc:
        return _err(str(exc), 503, "storage_unavailable")
    items = _hypotheses(data)
    counts = _compute_counts(items)
    payload: dict[str, Any] = {
        "schema_version": (data or {}).get("schema_version") or SCHEMA_VERSION,
        "updated_at_utc": (data or {}).get("updated_at_utc"),
        "registry_hash": (data or {}).get("registry_hash"),
        "counts": counts,
        "multiple_testing": _multiple_testing(data, counts["total"]),
        "hypotheses": [_summary(item) for item in items],
    }
    if data is None:
        payload["note"] = EMPTY_NOTE
    elif isinstance(data.get("note"), str) and data["note"].strip():
        payload["note"] = data["note"]
    return JSONResponse(_sanitize(payload))


@router.get("/{hyp_id}")
def get_hypothesis(hyp_id: str):
    if not ID_RE.match(str(hyp_id or "")):
        return _err("Некорректный id гипотезы", 400, "bad_id")
    try:
        data = _read_store()
    except StorageError as exc:
        return _err(str(exc), 503, "storage_unavailable")
    item = _find_item(_hypotheses(data), hyp_id)
    if item is None:
        return _err(f"Гипотеза не найдена: {hyp_id}", 404, "not_found")
    return JSONResponse(_sanitize(_detail(item)))


@router.post("/{hyp_id}/promote")
def promote_hypothesis(hyp_id: str):
    if not ID_RE.match(str(hyp_id or "")):
        return _err("Некорректный id гипотезы", 400, "bad_id")
    try:
        data = _read_store()
    except StorageError as exc:
        return _err(str(exc), 503, "storage_unavailable")
    if data is None:
        return _err(
            "Реестр гипотез ещё не рассчитан — продвигать нечего. "
            "Запусти python -m liquidity_desk.desk.hypotheses run",
            503,
            "storage_unavailable",
        )
    item = _find_item(_hypotheses(data), hyp_id)
    if item is None:
        return _err(f"Гипотеза не найдена: {hyp_id}", 404, "not_found")
    status = str(item.get("status") or "insufficient").strip().lower()
    if item.get("promoted_to_forward") is True or status == "promoted":
        return _err(
            f"Гипотеза {hyp_id} уже продвинута в форвард (paper)",
            409,
            "already_promoted",
        )
    if status != "candidate":
        return _err(
            f"Продвинуть в форвард (paper) можно только кандидата; "
            f"статус гипотезы {hyp_id}: {status}",
            409,
            "not_candidate",
        )
    try:
        engine = _load_engine()
    except EngineUnavailable as exc:
        return _err(str(exc), 503, "engine_unavailable")
    try:
        result = engine.promote(hyp_id)
    except PromoteConflict as exc:
        return _err(str(exc), 409, "not_candidate")
    except PromoteBadRequest as exc:
        return _err(str(exc), 400, "bad_request")
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        return _err(
            f"Данные для промоушена недоступны: {exc}",
            503,
            "storage_unavailable",
        )
    except ValueError as exc:
        return _err(str(exc) or "Промоушен отклонён движком гипотез", 409,
                    "not_candidate")
    except Exception as exc:
        return _err(
            f"Движок гипотез не смог продвинуть гипотезу: "
            f"{type(exc).__name__}: {exc}",
            503,
            "engine_error",
        )
    if isinstance(result, dict) and result.get("ok") is False:
        msg = result.get("error") or "Промоушен отклонён движком гипотез"
        return _err(str(msg), 409, "not_candidate")
    forward = None
    if isinstance(result, dict):
        if isinstance(result.get("forward"), dict):
            forward = dict(result["forward"])
        elif any(k in result for k in ("n_open", "n_closed", "avg_r_net", "promoted")):
            forward = dict(result)
    computed = _forward_paper(item, state=_read_forward_state()) or {}
    merged = {"promoted": True, "n_open": 0, "n_closed": 0, "avg_r_net": None}
    merged.update(computed)
    if forward:
        merged.update(forward)
    merged["promoted"] = True
    payload = {
        "ok": True,
        "promoted_to_forward": True,
        "forward": merged,
    }
    return JSONResponse(_sanitize(payload))
