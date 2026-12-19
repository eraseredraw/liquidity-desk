"""validation_f9b.py — F9b fallback-shape validation for event-driven setups.

Tests the pre-registered H70 fallback payoff shape on the same 10-symbol
universe and the same two event detectors as F9:

* stop = 1.0 ATR from the actual next-bar-open entry;
* target = 3.0 ATR and 4.0 ATR (two separate cells per setup/symbol).

Entry detection stays untouched (``setups.reversal_setup`` /
``setups.breakout_setup``); only exit geometry is overridden after entry.
Protocol mirrors F9: chronological DEV/OOS/HOLDOUT 50/25/25, per-tier tables,
1000-draw deterministic bootstrap (seed 42), 12m x 3m walk-forward, B&H,
Wilson kill gate, GO gate (holdout net exp >= +0.3R and n >= 20), lookahead
and survivorship audits. Multiple-testing covers both waves: the 20 F9 cells
plus all F9b cells (combined Bonferroni / Holm / BH).

All metrics carry ``costs_measured=false`` / ``costs_source="assumption"``
until F1 provides measured costs. CLI writes
``reports/f9b_validation_report.json``. No live config is touched.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

import liquidity_desk.core.costs as costs
import liquidity_desk.trading.setups_backtest as sb
import liquidity_desk.trading.validation_f9 as v9

HERE = Path(__file__).resolve().parents[2]
REPORT_PATH = HERE / "reports" / "f9b_validation_report.json"
F9_REPORT_PATH = HERE / "reports" / "f9_validation_report.json"
AGENT_EVENTS = HERE / "var" / "agent_events.jsonl"
SCHEMA_VERSION = "f9b.validation.v1"
PHASE = "F9b"
TARGETS = (3.0, 4.0)
STOP_ATR = 1.0
EXPECTED_WR_PCT = [30, 45]
TIERS = ("A", "B", "C", "D")

DEFAULTS = {
    **v9.DEFAULTS,
    "stop_atr": STOP_ATR,
    "target_atr": list(TARGETS),
    "expected_wr_pct": list(EXPECTED_WR_PCT),
}

FALLBACK_SHAPE = {
    "stop_atr": STOP_ATR,
    "target_atr": list(TARGETS),
    "expected_wr_pct": list(EXPECTED_WR_PCT),
    "entry": "same detectors as F9; fill is next bar open",
    "stop_target_basis": "actual entry price +/- ATR at signal bar",
    "condition": ("positive net expectancy must be measured on holdout "
                  "after F1 unblock"),
}


def _cost_flags() -> dict:
    return v9._cost_flags()


def _target_key(target_atr: float) -> str:
    return f"t{float(target_atr):g}"


def cell_label(symbol: str, setup: str, target_atr: float) -> str:
    return f"{symbol}:{setup}:{_target_key(target_atr)}"


def fallback_exit_shape(target_atr: float) -> dict:
    return {"stop_atr": STOP_ATR, "target_atr": float(target_atr)}


def load_f9_tests(path: Path | None = None) -> tuple[list[dict], dict]:
    """Load F9 holdout p-values so F9b multiple-testing includes both waves."""
    p = path or F9_REPORT_PATH
    data = json.loads(p.read_text(encoding="utf-8"))
    tests: list[dict] = []
    for sym, kinds in (data.get("symbols") or {}).items():
        if not isinstance(kinds, dict):
            continue
        for setup, cell in kinds.items():
            if not isinstance(cell, dict) or "splits" not in cell:
                continue
            hold = (cell.get("splits") or {}).get("holdout") or {}
            raw = hold.get("p_value")
            tests.append({
                "source": "F9",
                "cell": f"F9:{sym}:{setup}",
                "symbol": sym,
                "setup": setup,
                "target_atr": None,
                "n": (hold.get("summary") or {}).get("n_closed"),
                "raw_p": 1.0 if raw is None else float(raw),
            })
    return tests, data


def evaluate_cell(kind: str, symbol: str, target_atr: float,
                  trades: list[dict], df: pd.DataFrame | None = None,
                  lookahead: bool = True, hold_bars: int = 24,
                  bars_per_day: float = 24.0) -> dict:
    """Metrics + bootstrap + kill + GO gates for one F9b fallback cell."""
    split = v9.split_dev_oos_holdout(trades)
    splits = {}
    for name in ("dev", "oos", "holdout"):
        block = v9.evaluate_split(split[name])
        block["range"] = split["ranges"][name]
        splits[name] = block

    wf = sb.walk_forward(
        trades,
        train_months=v9.DEFAULTS["walk_forward_train_months"],
        test_months=v9.DEFAULTS["walk_forward_test_months"],
    )
    wf_block = {
        "params": {
            "train_months": v9.DEFAULTS["walk_forward_train_months"],
            "test_months": v9.DEFAULTS["walk_forward_test_months"],
        },
        "windows": wf.get("windows") or [],
        "oos_summary": wf.get("oos_summary") or sb.summarize([]),
        "stability": v9.walk_forward_stability(wf),
    }

    sell = split["holdout"] or []
    bh_start = sell[0].get("entry_ts") if sell else None
    bh_end = df.index[-1].isoformat() if df is not None and len(df) else None
    bh = v9.buy_and_hold_benchmark(sell, df, start=bh_start, end=bh_end)

    kind_live = "breakout" if kind == "breakout_h1" else "reversal"
    exit_shape = fallback_exit_shape(target_atr)
    if lookahead and df is not None and len(df) >= 60:
        if len(df) > 1000:
            mid = len(df) // 2
            lo = max(0, mid - 500)
            hi = min(len(df), lo + 1000)
            audit_df = df.iloc[lo:hi]
        else:
            audit_df = df
        la = v9.lookahead_audit(
            audit_df, kind_live, symbol, hold_bars=hold_bars,
            bars_per_day=bars_per_day, exit_shape=exit_shape)
    else:
        la = {"passed": False, "reason": "no_data"}

    flags = _cost_flags()
    return {
        "setup": kind,
        "symbol": symbol,
        "target_atr": float(target_atr),
        "exit_shape": exit_shape,
        "tier": "B",
        "tier_note": ("event-backtest has no live news veto/confluence context; "
                      "B = setup exists, A conditions not evaluated"),
        "summary": sb.summarize(trades),
        "splits": splits,
        "walk_forward": wf_block,
        "buy_and_hold": bh,
        "lookahead": la,
        **flags,
    }


def _multiple_testing_output(f9_tests: list[dict], f9b_tests: list[dict],
                             f9_data: dict, alpha: float) -> dict:
    entries = list(f9_tests) + list(f9b_tests)
    labels = [entry["cell"] for entry in entries]
    raw_p = [1.0 if entry.get("raw_p") is None else float(entry["raw_p"])
             for entry in entries]
    bonf = sb.bonferroni_adjust(raw_p, alpha=alpha) if raw_p else {
        "alpha": alpha, "adjusted": [], "rejected": [], "k_tests": 0}
    holm = sb.holm_adjust(raw_p, alpha=alpha) if raw_p else {
        "alpha": alpha, "adjusted": [], "rejected": [], "k_tests": 0}
    bh = sb.bh_adjust(raw_p, alpha=alpha) if raw_p else {
        "alpha": alpha, "adjusted": [], "rejected": [], "k_tests": 0}
    tests_out = []
    for idx, entry in enumerate(entries):
        tests_out.append({
            "source": entry["source"],
            "cell": labels[idx],
            "symbol": entry.get("symbol"),
            "setup": entry.get("setup"),
            "target_atr": entry.get("target_atr"),
            "n": entry.get("n"),
            "raw_p": round(raw_p[idx], 5),
            "bonferroni_adj_p": bonf["adjusted"][idx],
            "bonferroni_rejected": bool(bonf["rejected"][idx]),
            "holm_adj_p": holm["adjusted"][idx],
            "holm_rejected": bool(holm["rejected"][idx]),
            "bh_adj_p": bh["adjusted"][idx],
            "bh_rejected": bool(bh["rejected"][idx]),
        })
    return {
        "method": ("combined F9 + F9b holdout bootstrap p-values; "
                   "Bonferroni / Holm / BH"),
        "alpha": alpha,
        "cells_count": len(entries),
        "f9_cells_count": len(f9_tests),
        "f9b_cells_count": len(f9b_tests),
        "f9_schema_version": f9_data.get("schema_version"),
        "bonferroni": bonf,
        "holm": holm,
        "bh": bh,
        "tests": tests_out,
    }


def run_validation(symbols: dict[str, str] | None = None,
                   kinds: tuple[str, ...] = ("breakout_h1", "reversal_m5"),
                   targets: tuple[float, ...] = TARGETS,
                   f9_report_path: Path | None = None) -> dict:
    from liquidity_desk.trading.strategy import YAHOO_SYMBOLS

    universe = dict(symbols or YAHOO_SYMBOLS)
    f9_tests, f9_data = load_f9_tests(f9_report_path)
    cells: list[dict] = []
    f9b_tests: list[dict] = []
    symbols_out: dict[str, dict] = {}
    data_ranges: list[str] = []
    flags = _cost_flags()

    for sym, yahoo in universe.items():
        symbols_out[sym] = {}
        for kind in kinds:
            blocks: dict[str, dict] = {}
            symbols_out[sym][kind] = blocks
            try:
                df, source = v9.load_market_data(sym, yahoo, kind)
                hold_bars = (DEFAULTS["h1_hold_bars"] if kind == "breakout_h1"
                             else DEFAULTS["m5_hold_bars"])
                bpd = (DEFAULTS["h1_bars_per_day"] if kind == "breakout_h1"
                       else DEFAULTS["m5_bars_per_day"])
                zones = sb.build_swing_zones(df, k=2)
                for target_atr in targets:
                    tkey = _target_key(target_atr)
                    try:
                        trades = sb.run_event_backtest(
                            df, "breakout" if kind == "breakout_h1" else "reversal",
                            sym, lambda ts, z=zones: z.get(ts, []),
                            hold_bars=hold_bars, bars_per_day=bpd,
                            exit_shape=fallback_exit_shape(target_atr))
                        for trade in trades:
                            trade.setdefault("tier", "B")
                        cell = evaluate_cell(
                            kind, sym, target_atr, trades, df,
                            hold_bars=hold_bars, bars_per_day=bpd)
                        cell["data"] = {
                            "source": source, "bars": len(df),
                            "start": df.index[0].isoformat(),
                            "end": df.index[-1].isoformat(),
                            "zone_count": len(zones),
                            "trades_total": len(trades),
                        }
                        blocks[tkey] = cell
                        cells.append(cell)
                        hold = cell["splits"]["holdout"]
                        f9b_tests.append({
                            "source": "F9b",
                            "cell": f"F9b:{cell_label(sym, kind, target_atr)}",
                            "symbol": sym,
                            "setup": kind,
                            "target_atr": float(target_atr),
                            "n": (hold.get("summary") or {}).get("n_closed"),
                            "raw_p": (1.0 if hold.get("p_value") is None
                                      else float(hold["p_value"])),
                        })
                        data_ranges.append(
                            f"{sym}:{kind}:{tkey} "
                            f"{df.index[0].date()}..{df.index[-1].date()} "
                            f"({len(df)} bars, {source})")
                    except Exception as exc:
                        blocks[tkey] = {
                            "setup": kind, "symbol": sym,
                            "target_atr": float(target_atr),
                            "error": str(exc), **flags,
                        }
            except Exception as exc:
                for target_atr in targets:
                    blocks[_target_key(target_atr)] = {
                        "setup": kind, "symbol": sym,
                        "target_atr": float(target_atr),
                        "error": str(exc), **flags,
                    }

    mt = _multiple_testing_output(
        f9_tests, f9b_tests, f9_data, alpha=DEFAULTS["alpha"])

    table_rows = []
    for cell in cells:
        for split_name in ("dev", "oos", "holdout"):
            block = cell["splits"][split_name]
            for tier in TIERS:
                row = block.get("tiers", {}).get(tier) or {}
                table_rows.append({
                    "source": "F9b",
                    "cell": cell_label(cell["symbol"], cell["setup"],
                                       cell["target_atr"]),
                    "symbol": cell["symbol"],
                    "setup": cell["setup"],
                    "target_atr": cell["target_atr"],
                    "tier": tier,
                    "split": split_name,
                    "n": row.get("n", 0),
                    "winrate": row.get("winrate"),
                    "wilson_95": row.get("wilson_95"),
                    "wilson_low": row.get("wilson_low"),
                    "wilson_high": row.get("wilson_high"),
                    "expR_net": row.get("expR_net"),
                    "PF": row.get("PF"),
                    "maxDD": row.get("maxDD"),
                    "required_win_rate": row.get("required_win_rate"),
                    "costs_measured": row.get("costs_measured",
                                              flags["costs_measured"]),
                    "costs_source": row.get("costs_source",
                                            flags["costs_source"]),
                })

    kill_hold_cells = []
    alive_hold_cells = []
    go_cells = []
    for cell in cells:
        hold = cell["splits"]["holdout"]
        key = cell_label(cell["symbol"], cell["setup"], cell["target_atr"])
        label = f"F9b:{key}"
        if hold["kill"]["killed"]:
            kill_hold_cells.append({
                "cell": label, "kind": "holdout_kill",
                "target_atr": cell["target_atr"],
                "reasons": hold["kill"]["reasons"],
            })
        else:
            alive_hold_cells.append({
                "cell": label, "kind": "holdout_alive",
                "target_atr": cell["target_atr"],
            })
        if hold["go"]["go"]:
            go_cells.append({
                "cell": label,
                "target_atr": cell["target_atr"],
                "holdout_exp": hold["summary"].get("net_exp"),
                "winrate": hold["summary"].get("winrate_net"),
                "n": hold["summary"].get("n_closed"),
            })

    la_all = {f"F9b:{cell_label(c['symbol'], c['setup'], c['target_atr'])}":
              c["lookahead"] for c in cells}
    la_passed = bool(cells) and all((v or {}).get("passed")
                                    for v in la_all.values())
    surv = v9.survivorship_audit(list(universe.keys()), list(symbols_out.keys()))

    if go_cells:
        verdict_status = "GO (conditional on measured costs)"
        conditional = True
        reasons = [f"{len(go_cells)} fallback holdout cell(s) pass "
                   "exp>=+0.3R & n>=20 under assumption costs"]
    else:
        verdict_status = "NO-GO"
        conditional = False
        reasons = ["no fallback holdout cell passes exp>=+0.3R and n>=20 "
                   "under assumption costs"]

    f9_h70 = f9_data.get("h70") or {}
    h70 = {
        "source": "F9",
        "hypothesis": "H70: WR>=70% on selective setups with honest holdout",
        "confirmed": False,
        "status": f9_h70.get("status", "N"),
        "verdict": f9_h70.get("verdict", "rejected"),
        "note": ("H70 remains rejected from F9; F9b validates the fallback "
                 "payoff shape, not a 70% WR claim"),
        "fallback_form": dict(FALLBACK_SHAPE),
    }

    report = {
        "schema_version": SCHEMA_VERSION,
        "generated": datetime.now(timezone.utc).isoformat(),
        "phase": PHASE,
        "universe": list(universe.keys()),
        "setup_kinds": list(kinds),
        "targets": [float(t) for t in targets],
        "params": dict(DEFAULTS),
        "costs": {**(costs.load_costs().get("_meta") or {}), **flags},
        "split": {
            "method": "chronological trade-index split",
            "dev_frac": DEFAULTS["dev_frac"],
            "oos_frac": DEFAULTS["oos_frac"],
            "holdout_frac": DEFAULTS["holdout_frac"],
        },
        "fallback_shape": dict(FALLBACK_SHAPE),
        "cells_count": len(cells),
        "data_ranges": data_ranges,
        "symbols": symbols_out,
        "tables": table_rows,
        "tables_note": ("tier B = setup exists, live A-conditions not evaluated "
                        "by historical engine; absent tiers have n=0"),
        "multiple_testing": mt,
        "kill_summary": {
            "criterion": ("n<10 or net_exp<=0 or Wilson-upper WR < required WR "
                          "-> reject"),
            "killed_cells": kill_hold_cells,
            "alive_cells": alive_hold_cells,
            "killed_count": len(kill_hold_cells),
            "alive_count": len(alive_hold_cells),
        },
        "go_summary": {
            "criterion": ("holdout net_exp>=+0.3R & n>=20; fallback expected "
                          "WR band 30-45%"),
            "go_cells": go_cells,
            "go_count": len(go_cells),
        },
        "h70": h70,
        "lookahead": {
            "all_passed": la_passed,
            "cells": la_all,
        },
        "survivorship": surv,
        "oracle_comparison": v9.oracle_comparison(),
        "verdict": {
            "f9b": verdict_status,
            "conditional_on_measured_costs": conditional,
            "h70": h70["verdict"],
            "h70_status": h70["status"],
            "reasons": reasons,
            "costs_measured": flags["costs_measured"],
            "costs_source": flags["costs_source"],
            "measured": flags["measured"],
        },
    }
    return report


def validate_report_schema(report: dict) -> list[str]:
    """Return schema errors (empty list when valid)."""
    errors: list[str] = []
    required = (
        "schema_version", "generated", "phase", "universe", "setup_kinds",
        "targets", "params", "costs", "split", "fallback_shape",
        "cells_count", "symbols", "tables", "multiple_testing",
        "kill_summary", "go_summary", "h70", "lookahead", "survivorship",
        "oracle_comparison", "verdict",
    )
    for key in required:
        if key not in report:
            errors.append(f"missing {key}")
    if report.get("schema_version") != SCHEMA_VERSION:
        errors.append("bad schema_version")
    if report.get("phase") != PHASE:
        errors.append("bad phase")
    costs_block = report.get("costs") or {}
    for key in ("costs_measured", "costs_source", "measured"):
        if key not in costs_block:
            errors.append(f"missing costs.{key}")
    shape = report.get("fallback_shape") or {}
    try:
        stop_ok = float(shape.get("stop_atr")) == STOP_ATR
    except (TypeError, ValueError):
        stop_ok = False
    if not stop_ok:
        errors.append("bad fallback_shape.stop_atr")
    if shape.get("target_atr") != list(TARGETS):
        errors.append("bad fallback_shape.target_atr")
    if shape.get("expected_wr_pct") != list(EXPECTED_WR_PCT):
        errors.append("bad fallback_shape.expected_wr_pct")
    verdict = report.get("verdict") or {}
    allowed = ("GO (conditional on measured costs)", "NO-GO")
    if verdict.get("f9b") not in allowed:
        errors.append("bad verdict.f9b")
    if verdict.get("f9b") != "GO (conditional on measured costs)":
        if verdict.get("conditional_on_measured_costs") is not False:
            errors.append("NO-GO must not be conditional")
    h70 = report.get("h70") or {}
    if h70.get("verdict") not in ("confirmed", "rejected"):
        errors.append("bad h70.verdict")
    mt = report.get("multiple_testing") or {}
    for key in ("bonferroni", "holm", "bh", "tests", "f9_cells_count",
                "f9b_cells_count", "cells_count"):
        if key not in mt:
            errors.append(f"missing multiple_testing.{key}")
    if (mt.get("cells_count") != mt.get("f9_cells_count", 0)
            + mt.get("f9b_cells_count", 0)):
        errors.append("multiple_testing combined cells_count mismatch")
    if mt.get("f9b_cells_count") != report.get("cells_count"):
        errors.append("multiple_testing f9b cells_count mismatch")
    expected_mt_tests = mt.get("cells_count")
    if isinstance(expected_mt_tests, int) and len(mt.get("tests") or []) != expected_mt_tests:
        errors.append("multiple_testing tests length mismatch")
    for row in report.get("tables") or []:
        for key in ("source", "cell", "symbol", "setup", "target_atr",
                    "tier", "split", "n", "winrate", "wilson_95",
                    "expR_net", "PF", "maxDD", "required_win_rate",
                    "costs_measured", "costs_source"):
            if key not in row:
                errors.append(f"table row missing {key}")
                break
    return errors


def _events_path() -> Path:
    env = os.environ.get("LD_AGENT_EVENTS")
    return Path(env) if env else AGENT_EVENTS


def emit_validation_event(report: dict, path: Path | None = None) -> dict:
    """Write one validation_f9b event line to var/agent_events.jsonl."""
    target = path or _events_path()
    verdict = report.get("verdict") or {}
    kill = report.get("kill_summary") or {}
    go = report.get("go_summary") or {}
    mt = report.get("multiple_testing") or {}
    event = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "seat": "CHIEF",
        "kind": "validation_f9b",
        "text": (f"F9b fallback validation: {verdict.get('f9b')} | "
                 f"cells {report.get('cells_count', 0)} | killed "
                 f"{kill.get('killed_count', 0)} | go {go.get('go_count', 0)} | "
                 f"MT {mt.get('cells_count', 0)}"),
        "artifact": {
            "verdict": verdict.get("f9b"),
            "fallback_shape": report.get("fallback_shape"),
            "cells_count": report.get("cells_count"),
            "killed_count": kill.get("killed_count"),
            "go_count": go.get("go_count"),
            "mt_cells_count": mt.get("cells_count"),
            "f9_cells_count": mt.get("f9_cells_count"),
            "f9b_cells_count": mt.get("f9b_cells_count"),
            "costs_measured": verdict.get("costs_measured"),
            "costs_source": verdict.get("costs_source"),
        },
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, ensure_ascii=False) + "\n")
    return event


def main() -> int:
    report = run_validation()
    errors = validate_report_schema(report)
    if errors:
        print("SCHEMA ERRORS:", errors)
        return 1
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                           encoding="utf-8")
    emit_validation_event(report)
    print(f"F9b cells={report['cells_count']} "
          f"killed={report['kill_summary']['killed_count']} "
          f"go={report['go_summary']['go_count']} "
          f"mt={report['multiple_testing']['cells_count']} "
          f"(F9={report['multiple_testing']['f9_cells_count']}+"
          f"F9b={report['multiple_testing']['f9b_cells_count']}) "
          f"lookahead={report['lookahead']['all_passed']} "
          f"verdict={report['verdict']['f9b']}")
    print("Saved:", REPORT_PATH)
    return 0


if __name__ == "__main__":
    sys.exit(main())
