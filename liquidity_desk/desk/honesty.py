"""honesty.py — сводка проверки: paper vs backtest, data health, cost sensitivity."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from liquidity_desk.desk.models import (
    CLOSED_STATUSES, finite, iso_utc, parse_iso, utc_now,
)

HERE = Path(__file__).resolve().parents[2]
ENV_PAPER_STATE = "LD_PAPER_STATE"


def _paper_state_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    env = os.environ.get(ENV_PAPER_STATE, "").strip()
    return Path(env) if env else HERE / "var" / "paper_state.json"


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _closed_signals(signals: list[dict]) -> list[dict]:
    out = []
    for sig in signals or []:
        if not isinstance(sig, dict):
            continue
        outcome = sig.get("outcome")
        if sig.get("status") not in CLOSED_STATUSES or not isinstance(outcome, dict):
            continue
        if finite(outcome.get("r")):
            out.append(sig)
    return out


def _report_backtest(reports_dir: Path, strategy: str) -> dict | None:
    """Реальные цифры бэктеста из reports/*.json; None если отчёта нет."""
    if strategy == "d1_breakout":
        blob = _load_json(reports_dir / "d1_validation.json")
        if not isinstance(blob, dict):
            return None
        part = blob.get("oos") if isinstance(blob.get("oos"), dict) else blob.get("full")
        if not isinstance(part, dict):
            return None
        return {
            "trades": int(part.get("n") or 0),
            "hit_rate": part.get("wr"),
            "avg_r": part.get("avg"),
            "period": f"OOS (report {blob.get('generated')})",
            "costs": blob.get("costs"),
        }
    if strategy in ("orb_m15", "intraday"):
        blob = _load_json(reports_dir / "mtf_validation.json")
        if not isinstance(blob, dict):
            return None
        models = blob.get("models") if isinstance(blob.get("models"), dict) else {}
        chosen = None
        for key in ("orb_m15", "m15_orb", "orb"):
            if isinstance(models.get(key), dict):
                chosen = models[key]
                break
        if chosen is None:
            for key, val in models.items():
                if "orb" in str(key).lower() and isinstance(val, dict):
                    chosen = val
                    break
        if chosen is None:
            return None
        part = chosen.get("oos") if isinstance(chosen.get("oos"), dict) else chosen.get("full")
        if not isinstance(part, dict):
            return None
        return {
            "trades": int(part.get("n") or 0),
            "hit_rate": part.get("wr"),
            "avg_r": part.get("avg"),
            "period": f"OOS (report {blob.get('generated')})",
            "costs": chosen.get("costs"),
        }
    return None


def _paper_stats(paper: dict | None, account: str, *, rule_hint: str | None = None) -> dict:
    if not isinstance(paper, dict):
        return {"trades": 0, "hit_rate": None, "avg_r": None, "note": "paper_state отсутствует"}
    accounts = paper.get("accounts") if isinstance(paper.get("accounts"), dict) else {}
    acct = paper if account == "single_entry" else accounts.get(account)
    if not isinstance(acct, dict):
        return {"trades": 0, "hit_rate": None, "avg_r": None,
                "note": f"счёт {account} отсутствует"}
    orders = acct.get("orders") if isinstance(acct.get("orders"), list) else []
    closed = [o for o in orders if isinstance(o, dict) and o.get("status") == "closed"
              and finite(o.get("closed_r"))]
    if rule_hint:
        filtered = []
        for o in closed:
            sig = o.get("signal") if isinstance(o.get("signal"), dict) else {}
            model = str(sig.get("model") or o.get("strategy") or "").lower()
            if rule_hint == "orb_m15" and model and "orb" not in model and "intraday" not in model:
                continue
            filtered.append(o)
        if filtered or not closed:
            closed = filtered
    n = len(closed)
    if not n:
        return {"trades": 0, "hit_rate": None, "avg_r": None,
                "note": "закрытых paper-сделок нет — сверка невозможна"}
    rs = [float(o["closed_r"]) for o in closed]
    hits = sum(1 for r in rs if r > 0)
    return {
        "trades": n,
        "hit_rate": round(hits / n, 4),
        "avg_r": round(sum(rs) / n, 4),
        "note": None,
    }


def _data_health(signals: list[dict], now_dt: datetime) -> dict:
    warnings = []
    journal_sigs = signals or []
    if not journal_sigs:
        warnings.append({"symbol": "ALL", "issue": "журнал сигналов пуст — статистики нет",
                         "severity": "warn"})
    for name in ("d1_signals.json", "mtf_signals.json", "signals_log.json", "paper_state.json"):
        path = HERE / "var" / name
        if not path.is_file():
            continue
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            warnings.append({"symbol": "ALL", "issue": f"{name}: битый JSON ({exc})",
                             "severity": "fail"})
    try:
        from liquidity_desk.desk import context as ctx
        base = ctx.cache_dir()
        if base.is_dir():
            for path in sorted(base.glob("*_15m.json")):
                sym = path.stem.replace("_15m", "")
                blob = _load_json(path)
                if not isinstance(blob, dict):
                    warnings.append({"symbol": sym, "issue": "кэш свечей не читается",
                                     "severity": "warn"})
                    continue
                bars = blob.get("bars") if isinstance(blob.get("bars"), list) else []
                if not bars:
                    warnings.append({"symbol": sym, "issue": "кэш свечей пуст",
                                     "severity": "warn"})
                    continue
                last = bars[-1].get("time") if isinstance(bars[-1], dict) else None
                last_dt = parse_iso(last)
                if last_dt is not None:
                    age = (now_dt - last_dt).total_seconds() - 900
                    if age > 3 * 900:
                        warnings.append({
                            "symbol": sym,
                            "issue": f"свечи устарели: возраст {int(age)} c",
                            "severity": "warn",
                        })
    except Exception:
        pass
    ok = not any(w.get("severity") == "fail" for w in warnings)
    return {"ok": ok, "warnings": warnings}


def _cost_sensitivity(closed: list[dict]) -> dict:
    gross_vals = []
    net_vals = []
    breakeven_bps = []
    for sig in closed:
        outcome = sig.get("outcome") or {}
        net = outcome.get("r")
        gross = outcome.get("gross_r")
        if not finite(net):
            continue
        net_vals.append(float(net))
        if finite(gross):
            gross_vals.append(float(gross))
            entry_raw = sig.get("entry")
            entry = entry_raw.get("price") if isinstance(entry_raw, dict) else entry_raw
            inv_raw = sig.get("invalidation")
            stop = inv_raw.get("price") if isinstance(inv_raw, dict) else inv_raw
            if finite(entry) and finite(stop) and float(entry) > 0:
                risk = abs(float(entry) - float(stop))
                breakeven_bps.append(float(gross) * risk / float(entry) * 10000.0)
    gross_avg = round(sum(gross_vals) / len(gross_vals), 4) if gross_vals else None
    net_avg = round(sum(net_vals) / len(net_vals), 4) if net_vals else None
    be_bps = round(sum(breakeven_bps) / len(breakeven_bps), 2) if breakeven_bps else None
    measured_flags = [(s.get("outcome") or {}).get("costs_measured") for s in closed]
    return {
        "gross_avg_r": gross_avg,
        "net_avg_r": net_avg,
        "breakeven_cost_bps": be_bps,
        "n": len(net_vals),
        "costs_measured": bool(measured_flags) and all(f is True for f in measured_flags),
    }


def build_honesty(signals: list[dict] | None = None, *,
                  paper_state_path: str | Path | None = None,
                  reports_dir: str | Path | None = None,
                  now: Any = None) -> dict:
    now_dt = utc_now(now)
    signals = signals if signals is not None else []
    closed = _closed_signals(signals)
    reports = Path(reports_dir) if reports_dir else HERE / "reports"
    paper = _load_json(_paper_state_path(paper_state_path))
    comparisons = []
    pairs = [
        ("d1_breakout", "d1_breakout", None),
        ("orb_m15", "intraday", "orb_m15"),
        ("pyramid_v1", "lot_acceleration", None),
    ]
    for strategy, account, hint in pairs:
        bt = _report_backtest(reports, strategy) if strategy != "pyramid_v1" else None
        pp = _paper_stats(paper, account, rule_hint=hint)
        if strategy == "pyramid_v1":
            bt_block = {"trades": 0, "hit_rate": None, "avg_r": None}
            period = "нет бэктеста разгона (research-only)"
        elif bt is not None:
            bt_block = {"trades": bt["trades"], "hit_rate": bt["hit_rate"],
                        "avg_r": bt["avg_r"]}
            period = bt.get("period") or "отчёт бэктеста"
        else:
            bt_block = {"trades": 0, "hit_rate": None, "avg_r": None}
            period = "нет отчёта бэктеста"
        notes = []
        if pp.get("note"):
            notes.append(pp["note"])
        if bt is None and strategy != "pyramid_v1":
            notes.append("нет отчёта бэктеста — сверка невозможна")
        if bt is not None and pp.get("trades") and finite(bt.get("avg_r")) \
                and finite(pp.get("avg_r")):
            diff = round(float(pp["avg_r"]) - float(bt["avg_r"]), 4)
            notes.append(f"avg_r paper - backtest = {diff:+.4f}R")
            if abs(diff) > 0.5:
                notes.append("расхождение > 0.5R — проверить тайминг/косты/данные")
        comparisons.append({
            "strategy": strategy,
            "period": period,
            "backtest": bt_block,
            "paper": {"trades": pp["trades"], "hit_rate": pp["hit_rate"],
                      "avg_r": pp["avg_r"]},
            "diff_note": "; ".join(notes) if notes else None,
        })
    data_health = _data_health(signals, now_dt)
    cost_sens = _cost_sensitivity(closed)
    try:
        from liquidity_desk.desk import accuracy as accuracy_mod
        calibration = accuracy_mod.calibration_rows(signals)
    except Exception:
        calibration = []
    notes = []
    if not closed:
        notes.append("Закрытых сигналов в журнале нет: точность и cost sensitivity не измеримы")
    if closed and not cost_sens.get("costs_measured"):
        notes.append("Издержки — assumption (measured=false): net R оценочный")
    if not data_health["ok"]:
        notes.append("data_health содержит fail — данные требуют исправления")
    if data_health["warnings"]:
        notes.append(f"data_health предупреждений: {len(data_health['warnings'])}")
    if any(c["paper"]["trades"] == 0 for c in comparisons):
        notes.append("Paper-счета пусты или отсутствуют: paper vs backtest не подтверждён")
    if not data_health["ok"]:
        verdict = "invalid"
    elif not closed or data_health["warnings"] or not cost_sens.get("costs_measured"):
        verdict = "caveats"
    else:
        verdict = "valid"
    return {
        "server_time_utc": iso_utc(now_dt),
        "verdict": verdict,
        "backtest_vs_paper": comparisons,
        "data_health": data_health,
        "cost_sensitivity": cost_sens,
        "calibration": calibration,
        "notes": notes,
    }
