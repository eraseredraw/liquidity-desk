"""ui_journal.py — server-side sync for the DECISION page trade journal.

The browser keeps its ``ld_journal_v2`` localStorage contract (C2) and mirrors
the list to ``var/ui_journal.json`` through ``/api/ui-journal``. Planned entry,
exit, R, money, setup, comment and the source forecast id are plain JSON fields
so export/import and phone/browser reloads keep the same list.

Server summaries are additive: ``summarize`` aggregates stored/derived R and
PnL by symbol and setup. Trade R geometry matches the UI helper; PnL falls back
to stored ``pnl`` (the UI computes it with current cross-rates) and only derives
it locally for USD-quoted symbols to avoid inventing FX rates.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path

from liquidity_desk.core.symbols import SYMBOL_SPECS

HERE = Path(__file__).resolve().parents[2]
FILE = Path(os.environ.get("LD_UI_JOURNAL", str(HERE / "var" / "ui_journal.json")))
MAX_ENTRIES = 2000
_LOCK = threading.RLock()


def _num(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _load_raw() -> dict:
    path = FILE
    if not path.exists():
        return {"updated_at": None, "entries": []}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"updated_at": None, "entries": []}
    if isinstance(raw, list):
        return {"updated_at": None, "entries": raw}
    if not isinstance(raw, dict):
        return {"updated_at": None, "entries": []}
    entries = raw.get("entries")
    return {
        "updated_at": raw.get("updated_at"),
        "entries": entries if isinstance(entries, list) else [],
    }


def load_entries() -> list[dict]:
    with _LOCK:
        return _load_raw()["entries"]


def _normalize_entries(entries) -> list[dict]:
    if not isinstance(entries, list):
        raise ValueError("entries must be a list")
    if len(entries) > MAX_ENTRIES:
        raise ValueError(f"too many entries (max {MAX_ENTRIES})")
    out = []
    seen = set()
    for item in entries:
        if not isinstance(item, dict):
            raise ValueError("each journal entry must be an object")
        entry = dict(item)
        eid = entry.get("id")
        eid = str(eid) if eid not in (None, "") else uuid.uuid4().hex
        if eid in seen:
            eid = uuid.uuid4().hex
        seen.add(eid)
        entry["id"] = eid
        out.append(entry)
    return out


def _save(entries: list[dict]) -> dict:
    with _LOCK:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        payload = {"updated_at": time.time(), "entries": entries}
        tmp = FILE.with_suffix(FILE.suffix + f".tmp.{os.getpid()}")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, FILE)
        return payload


def save_entries(entries, mode: str = "replace") -> dict:
    clean = _normalize_entries(entries)
    with _LOCK:
        if mode == "merge":
            current = _load_raw()["entries"]
            by_id = {str(e.get("id")): dict(e) for e in current if isinstance(e, dict)}
            order = [str(e.get("id")) for e in current if isinstance(e, dict)]
            for entry in clean:
                eid = entry["id"]
                if eid not in by_id:
                    order.append(eid)
                by_id[eid] = entry
            clean = [by_id[eid] for eid in order if eid in by_id]
        elif mode != "replace":
            raise ValueError("mode must be replace or merge")
        if len(clean) > MAX_ENTRIES:
            raise ValueError(f"too many entries (max {MAX_ENTRIES})")
        return _save(clean)


def trade_r(entry: dict) -> float | None:
    if not (_num(entry.get("entry")) and _num(entry.get("stop")) and _num(entry.get("exit"))):
        return None
    risk = abs(float(entry["entry"]) - float(entry["stop"]))
    if risk <= 0:
        return None
    direction = -1 if entry.get("side") == "short" else 1
    return (float(entry["exit"]) - float(entry["entry"])) * direction / risk


def trade_pnl_usd(entry: dict, quote_rate: float = 1.0) -> float | None:
    if not (_num(entry.get("entry")) and _num(entry.get("exit")) and _num(entry.get("lots"))):
        return None
    spec = SYMBOL_SPECS.get(str(entry.get("symbol") or ""))
    if not spec or spec.get("quote") != "USD" and quote_rate == 1.0:
        return None
    direction = -1 if entry.get("side") == "short" else 1
    contract = float(spec.get("contract") or 0)
    usd = ((float(entry["exit"]) - float(entry["entry"])) * direction
           * contract * float(quote_rate) * float(entry["lots"]))
    return usd if usd == usd and abs(usd) != float("inf") else None


def _agg(rows: list[dict]) -> dict:
    closed = [r for r in rows
              if r.get("status") == "closed" and _num(r.get("exit"))]
    pnls = []
    for row in closed:
        pnl = float(row["pnl"]) if _num(row.get("pnl")) else trade_pnl_usd(row)
        if pnl is not None:
            pnls.append(pnl)
    rs = []
    for row in closed:
        r = float(row["r"]) if _num(row.get("r")) else trade_r(row)
        if r is not None:
            rs.append(r)
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    gross = sum(wins)
    bad = abs(sum(losses))
    planned_rows = [r for r in rows if _num(r.get("addons_planned"))]
    actual_rows = [r for r in rows if _num(r.get("addons_actual"))]
    planned_total = (int(round(sum(float(r["addons_planned"]) for r in planned_rows)))
                     if planned_rows else None)
    actual_total = (int(round(sum(float(r["addons_actual"]) for r in actual_rows)))
                    if actual_rows else None)
    return {
        "n": len(rows),
        "open": sum(1 for r in rows if r.get("status") != "closed"),
        "closed": len(closed),
        "wins": len(wins),
        "losses": len(losses),
        "winrate_pct": round(len(wins) / len(closed) * 100, 1) if closed else None,
        "pnl": round(sum(pnls), 2) if pnls else 0.0,
        "avg_r": round(sum(rs) / len(rs), 3) if rs else None,
        "profit_factor": (round(gross / bad, 2) if bad > 0
                          else None if gross <= 0 else None),
        "addons_planned_total": planned_total,
        "addons_actual_total": actual_total,
    }


def summarize(entries: list[dict]) -> dict:
    rows = [e for e in entries if isinstance(e, dict)]
    base = _agg(rows)
    by_symbol: dict[str, dict] = {}
    by_setup: dict[str, dict] = {}
    for row in rows:
        sym = str(row.get("symbol") or "—")
        setup = str(row.get("setup") or "—")
        by_symbol.setdefault(sym, []).append(row)
        by_setup.setdefault(setup, []).append(row)
    base["by_symbol"] = {k: _agg(v) for k, v in sorted(by_symbol.items())}
    base["by_setup"] = {k: _agg(v) for k, v in sorted(by_setup.items())}
    return base


def payload() -> dict:
    raw = _load_raw()
    entries = raw["entries"]
    return {"ok": True, "updated_at": raw.get("updated_at"),
            "entries": entries, "stats": summarize(entries)}
