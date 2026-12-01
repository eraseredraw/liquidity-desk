"""Append-only log of manual system/assistant verdict snapshots.

Captures bias separately from an executable action, then grades bias against
the next 1/3/5 daily closes strictly after the snapshot's UTC date. This is
not the trade ledger: forecast direction can be evaluated even when action is
WAIT and no entry geometry exists.
"""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).parent
LOG_FILE = HERE / "verdict_journal.json"
HORIZONS = (1, 3, 5)
_FETCH_OVERRIDE = None  # tests only


def _load() -> dict:
    try:
        data = json.loads(LOG_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("records"), list):
            return data
    except (OSError, ValueError):
        pass
    return {"schema": 1, "records": []}


def _save(data: dict) -> None:
    fd, tmp = tempfile.mkstemp(dir=LOG_FILE.parent, prefix=".verdict-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, LOG_FILE)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def list_records(limit: int = 100) -> dict:
    records = _load()["records"]
    records = sorted(records, key=lambda r: r.get("created_at", ""), reverse=True)
    summary = {}
    for horizon in HORIZONS:
        graded = [((x.get("horizons") or {}).get(str(horizon)) or {})
                  for r in records for x in (r.get("symbols") or {}).values()]
        graded = [g for g in graded if g.get("status") == "graded"]
        summary[str(horizon)] = {
            "n": len(graded),
            "correct": sum(bool(g.get("direction_correct")) for g in graded),
            "accuracy_pct": round(sum(bool(g.get("direction_correct")) for g in graded)
                                   / len(graded) * 100, 1) if graded else None,
            "mean_bias_return_pct": round(sum(float(g.get("bias_return_pct", 0)) for g in graded)
                                           / len(graded), 3) if graded else None,
        }
    return {"count": len(records), "records": records[:max(0, min(limit, 500))],
            "horizons": list(HORIZONS), "summary": summary}


def capture(thesis: dict, note: str = "") -> dict:
    """Store explicit snapshot; action stays WAIT except validated A engine signal."""
    from signals_log import classify

    created = datetime.now(timezone.utc)
    symbols = {}
    for sym, th in (thesis.get("symbols") or {}).items():
        if not th or not th.get("ok"):
            continue
        lv = th.get("levels") or {}
        direction = th.get("direction") or {}
        timing = th.get("timing") or {}
        validation = th.get("validation") or {}
        cls = classify(sym, th)
        signal = lv.get("engine_signal")
        # Prediction bias is informational. Trade action is stricter and never
        # inferred from direction alone or from stale/missing market data.
        bias = direction.get("direction") if direction.get("direction") in ("long", "short") else "none"
        fresh = not th.get("stale") and not thesis.get("degraded")
        action = "wait"
        if (fresh and cls["tier"] == "A" and signal in ("buy", "sell")
                and validation.get("holdout_ok") is True and not timing.get("veto")
                and timing.get("kill_zone") is True):
            action = "buy" if signal == "buy" else "sell"
        symbols[sym] = {
            "price": lv.get("price"), "bias": bias, "action": action,
            "engine_signal": signal, "tier": cls["tier"],
            "holdout_ok": validation.get("holdout_ok"),
            "veto": bool(timing.get("veto")), "fresh": fresh,
            "entry": lv.get("entry"), "sl": lv.get("sl"), "tp": lv.get("tp"),
            "dist_atr": cls.get("dist_atr"),
            "trends": (direction.get("trends") or {}),
            "zones": {"below": lv.get("zone_below"), "above": lv.get("zone_above")},
            "event": ((th.get("event") or {}).get("event") or {}).get("title")
                     or ((th.get("event") or {}).get("past") or {}).get("title"),
            "blocking": cls.get("blocking", []),
            "reasons": (direction.get("reasons") or []) + (direction.get("risks") or []),
            "horizons": {str(h): {"status": "pending"} for h in HORIZONS},
        }

    record = {
        "id": uuid.uuid4().hex,
        "created_at": created.isoformat(),
        "thesis_generated": thesis.get("generated"),
        "source": thesis.get("source"),
        "note": str(note or "").strip()[:1000],
        "symbols": symbols,
    }
    data = _load()
    data["records"].append(record)
    _save(data)
    return record


def grade(today: datetime | None = None) -> dict:
    """Grade recorded directional bias on the next 1/3/5 daily bar closes."""
    data = _load()
    pending = {}
    for rec in data["records"]:
        try:
            asof = datetime.fromisoformat(rec["created_at"].replace("Z", "+00:00"))
            asof_date = asof.astimezone(timezone.utc).date()
        except (KeyError, ValueError):
            continue
        for sym, item in (rec.get("symbols") or {}).items():
            if item.get("bias") not in ("long", "short") or not isinstance(item.get("price"), (int, float)):
                continue
            if any((item.get("horizons") or {}).get(str(h), {}).get("status") == "pending"
                   for h in HORIZONS):
                pending.setdefault(sym, asof_date)

    if _FETCH_OVERRIDE is not None:
        fetcher = _FETCH_OVERRIDE
    else:
        import thesis
        fetcher, _label, _workers, _fidelity = thesis.pick_source()

    today_utc = (today or datetime.now(timezone.utc)).astimezone(timezone.utc).date()
    frames, errors = {}, []
    for sym in pending:
        try:
            from strategy import YAHOO_SYMBOLS
            ticker = YAHOO_SYMBOLS.get(sym)
            if not ticker:
                continue
            frames[sym] = fetcher(ticker, "1d", "1y")
        except Exception as exc:
            errors.append(f"{sym}: {str(exc)[:120]}")

    graded = 0
    for rec in data["records"]:
        try:
            asof_date = datetime.fromisoformat(rec["created_at"].replace("Z", "+00:00")).astimezone(timezone.utc).date()
        except (KeyError, ValueError):
            continue
        for sym, item in (rec.get("symbols") or {}).items():
            frame = frames.get(sym)
            if frame is None or frame.empty:
                continue
            # Не засчитываем текущую дневную свечу: она ещё формируется и её
            # close меняется. Нужны завершённые UTC-даты строго после снимка.
            future = frame[frame.index.map(lambda x: asof_date < x.date() < today_utc)]
            closes = future["close"].dropna().tolist()
            for horizon in HORIZONS:
                slot = (item.setdefault("horizons", {}).get(str(horizon)) or {"status": "pending"})
                if slot.get("status") != "pending" or len(closes) < horizon:
                    continue
                close = float(closes[horizon - 1])
                ret = (close / float(item["price"]) - 1) * 100
                signed = ret if item["bias"] == "long" else -ret
                item["horizons"][str(horizon)] = {
                    "status": "graded", "sessions": horizon,
                    "close": round(close, 8), "return_pct": round(ret, 4),
                    "bias_return_pct": round(signed, 4),
                    "direction_correct": signed > 0,
                }
                graded += 1

    if graded:
        _save(data)
    return {"graded": graded, "pending_symbols": len(pending), "errors": errors,
            "log": list_records()}
