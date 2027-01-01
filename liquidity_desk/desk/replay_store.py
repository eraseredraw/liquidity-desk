"""replay_store.py — хранилище тренажёра: var/desk_replay.json + журнал закрытых сделок."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parents[2]
DEFAULT_PATH = HERE / "var" / "desk_replay.json"
DEFAULT_JOURNAL = HERE / "var" / "desk_replay_journal.jsonl"
ENV_PATH = "LD_DESK_REPLAY"
ENV_JOURNAL = "LD_DESK_REPLAY_JOURNAL"
MAX_SESSIONS = 50
_LOCK = threading.RLock()


def store_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    env = os.environ.get(ENV_PATH, "").strip()
    return Path(env) if env else DEFAULT_PATH


def journal_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    env = os.environ.get(ENV_JOURNAL, "").strip()
    return Path(env) if env else DEFAULT_JOURNAL


def _empty_store() -> dict:
    return {"version": 1, "updated_at_utc": None, "active_session_id": None, "sessions": []}


def load_store(path: str | Path | None = None) -> dict:
    p = store_path(path)
    with _LOCK:
        if not p.is_file():
            return _empty_store()
        try:
            blob = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            try:
                p.replace(p.with_suffix(".corrupt"))
            except OSError:
                pass
            return _empty_store()
        if not isinstance(blob, dict) or not isinstance(blob.get("sessions"), list):
            return _empty_store()
        blob.setdefault("version", 1)
        blob.setdefault("active_session_id", None)
        blob.setdefault("updated_at_utc", None)
        return blob


def save_store(store: dict, path: str | Path | None = None) -> dict:
    p = store_path(path)
    sessions = store.get("sessions") if isinstance(store.get("sessions"), list) else []
    active_id = store.get("active_session_id")
    if len(sessions) > MAX_SESSIONS:
        keep = [s for s in sessions if s.get("id") == active_id][:1]
        others = [s for s in sessions if s.get("id") != active_id]
        others.sort(key=lambda s: str(s.get("updated_at_utc") or ""), reverse=True)
        store["sessions"] = keep + others[:MAX_SESSIONS - len(keep)]
    store["version"] = 1
    store["updated_at_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with _LOCK:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(f".tmp-{os.getpid()}-{time.time_ns()}")
        try:
            tmp.write_text(json.dumps(store, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, p)
        except OSError:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
    return store


def get_session(session_id: str, path: str | Path | None = None) -> dict | None:
    store = load_store(path)
    for sess in store.get("sessions", []):
        if sess.get("id") == session_id:
            return sess
    return None


def upsert_session(session: dict, path: str | Path | None = None) -> dict:
    store = load_store(path)
    sessions = store.setdefault("sessions", [])
    for i, existing in enumerate(sessions):
        if existing.get("id") == session.get("id"):
            sessions[i] = session
            break
    else:
        sessions.append(session)
    if session.get("status") == "active":
        store["active_session_id"] = session.get("id")
    elif store.get("active_session_id") == session.get("id"):
        store["active_session_id"] = None
    save_store(store, path)
    return session


def delete_session(session_id: str, path: str | Path | None = None) -> bool:
    store = load_store(path)
    sessions = store.get("sessions", [])
    kept = [s for s in sessions if s.get("id") != session_id]
    if len(kept) == len(sessions):
        return False
    store["sessions"] = kept
    if store.get("active_session_id") == session_id:
        store["active_session_id"] = None
    save_store(store, path)
    return True


def _journal_index(path: str | Path | None = None) -> dict[str, dict]:
    p = journal_path(path)
    idx: dict[str, dict] = {}
    if not p.is_file():
        return idx
    try:
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                idx[f"{obj.get('session_id')}:{obj.get('trade_id')}"] = obj
    except OSError:
        pass
    return idx


def journal_keys(path: str | Path | None = None) -> set[str]:
    return set(_journal_index(path))


def append_closed_trades(session: dict, path: str | Path | None = None,
                         journal: str | Path | None = None) -> int:
    """Дописать закрытые сделки сессии в append-only журнал (дедуп по id)."""
    p = journal_path(journal)
    index = _journal_index(journal)
    lines = []
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    for t in session.get("trades") or []:
        if t.get("status") != "closed":
            continue
        key = f"{session.get('id')}:{t.get('id')}"
        peeked = bool(t.get("peeked") or session.get("peeked"))
        prev = index.get(key)
        if prev is not None:
            if not peeked or prev.get("peeked"):
                continue
        ex = t.get("exit") if isinstance(t.get("exit"), dict) else {}
        rec = {
            "session_id": session.get("id"),
            "trade_id": t.get("id"),
            "symbol": session.get("symbol"),
            "tf": session.get("tf"),
            "side": t.get("side"),
            "type": t.get("type"),
            "source": t.get("source"),
            "rule_id": t.get("rule_id"),
            "entry": t.get("entry_fill", t.get("entry")),
            "exit": ex.get("price"),
            "reason": t.get("close_reason"),
            "r": t.get("r"),
            "r_gross": t.get("r_gross"),
            "cost_r": t.get("cost_r"),
            "mfe_r": t.get("mfe_r"),
            "mae_r": t.get("mae_r"),
            "bars_held": ex.get("bars_held"),
            "closed_at_utc": t.get("closed_at_utc"),
            "peeked": peeked,
            "recorded_at_utc": now,
        }
        index[key] = rec
        lines.append(json.dumps(rec, ensure_ascii=False))
    if lines:
        with _LOCK:
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
    return len(lines)


def load_journal(path: str | Path | None = None) -> list[dict]:
    out = list(_journal_index(path).values())
    out.sort(key=lambda x: str(x.get("closed_at_utc") or ""), reverse=True)
    return out


def bars_cache_path(symbol: str, tf: str) -> Path:
    from liquidity_desk.desk import context as ctx
    return ctx.cache_dir() / f"replay_bars_{str(symbol).upper()}_{tf}.json"


def save_bars(symbol: str, tf: str, bars: list[dict], data_hash: str) -> None:
    p = bars_cache_path(symbol, tf)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(f".tmp-{os.getpid()}-{time.time_ns()}")
    try:
        tmp.write_text(json.dumps({"data_hash": data_hash, "bars": bars},
                                  ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass


def load_bars(symbol: str, tf: str, data_hash: str | None = None) -> list[dict]:
    p = bars_cache_path(symbol, tf)
    if not p.is_file():
        return []
    try:
        blob = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(blob, dict):
        return []
    if data_hash and blob.get("data_hash") != data_hash:
        return []
    bars = blob.get("bars")
    return bars if isinstance(bars, list) else []
