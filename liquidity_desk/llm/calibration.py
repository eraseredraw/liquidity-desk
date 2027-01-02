"""Confidence calibration report over the verdict archive and forward journal.

Reads archived AI verdicts (ai_verdict) and deterministic assistant forecasts
(assistant_forecast), measures directional outcomes net of the configured cost
model beside a random-direction baseline (expected gross 0, hit rate 50%), and
buckets them by conviction and by the number of confirmations in prompt v2.
Honest n<30 flags are part of the output: no conclusion is drawn from small
samples. This module never changes strategies or trades.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parents[2]
MIN_N = 30
HORIZONS = (1, 3, 5)
CONFIRMATION_BUCKETS = ("0", "1", "2", "3", "4+")
CONVICTION_BUCKETS = ("1", "2", "3", "4", "5")


def _finite(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and value == value and abs(float(value)) != float("inf"))


def _cost_pct(symbol: str, days: float, cache: dict) -> dict:
    key = (symbol.upper(), round(float(days), 4))
    if key in cache:
        return cache[key]
    try:
        from liquidity_desk.core.costs import symbol_costs
        c = symbol_costs(symbol)
        total = (float(c.get("spread_pct", 0.0) or 0.0)
                 + float(c.get("commission_pct", 0.0) or 0.0)
                 + float(c.get("swap_pct_per_day", 0.0) or 0.0) * float(days)
                 + float(c.get("slippage_pct", 0.0) or 0.0))
        row = {"cost_pct": total * 100.0, "measured": bool(c.get("measured")),
               "source": str(c.get("source") or "assumption")}
    except Exception:
        row = {"cost_pct": None, "measured": False, "source": "unavailable"}
    cache[key] = row
    return row


def _load_records(path: Path) -> list:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if isinstance(data, dict):
        recs = data.get("records")
        return recs if isinstance(recs, list) else []
    return data if isinstance(data, list) else []


def _confirmation_count(item: dict, schema_version: int):
    if schema_version == 2 or "confirmations" in item:
        if _finite(item.get("confirmation_count")):
            return int(item["confirmation_count"])
        confs = item.get("confirmations")
        if isinstance(confs, list):
            return len(confs)
    return None


def collect_journal_rows(paths: list[str | Path], progress=None) -> dict:
    """Read journals one by one, keeping only compact outcome rows.

    Dedupes records by (record_id, symbol, horizon) so rotated copies of the
    same archive do not double count.
    """
    ai_directional, ai_abstentions, assistant = [], [], []
    seen_ai, seen_assistant = set(), set()
    files, skipped = [], []
    records_seen = 0
    started = time.monotonic()
    for index, raw_path in enumerate(paths, start=1):
        path = Path(raw_path)
        if not path.is_file():
            skipped.append({"path": str(path), "reason": "missing"})
            continue
        if progress:
            progress(f"[{index}/{len(paths)}] {path.name} ({path.stat().st_size} bytes)")
        records = _load_records(path)
        counts = {"path": str(path), "records": len(records),
                  "ai_verdict": 0, "assistant_forecast": 0}
        for ridx, rec in enumerate(records):
            if not isinstance(rec, dict):
                continue
            records_seen += 1
            rtype = rec.get("record_type")
            record_id = rec.get("id") or f"{path.name}:{ridx}"
            if rtype == "ai_verdict":
                counts["ai_verdict"] += 1
                for sym, item in (rec.get("symbols") or {}).items():
                    if not isinstance(item, dict):
                        continue
                    schema_version = (rec.get("schema_version")
                                      or item.get("schema_version") or 1)
                    conviction = item.get("ai_conviction")
                    if not (_finite(conviction) and int(conviction) == float(conviction)
                            and 1 <= int(conviction) <= 5):
                        conviction = None
                    else:
                        conviction = int(conviction)
                    conf_count = _confirmation_count(item, int(schema_version))
                    conf_sources = item.get("confirmation_sources")
                    if not isinstance(conf_sources, list):
                        confs = item.get("confirmations")
                        conf_sources = sorted({
                            str(c.get("source")) for c in (confs or [])
                            if isinstance(c, dict) and c.get("source")}) \
                            if isinstance(confs, list) else []
                    combined = item.get("combined_verdict")
                    for horizon in HORIZONS:
                        outcome = (item.get("horizons") or {}).get(str(horizon)) or {}
                        if outcome.get("status") != "graded":
                            continue
                        key = (record_id, sym, horizon)
                        if outcome.get("direction_correct") is None:
                            if key in seen_ai:
                                continue
                            seen_ai.add(key)
                            ai_abstentions.append({
                                "record_id": record_id, "symbol": sym,
                                "horizon": horizon, "conviction": conviction,
                                "confirmation_count": conf_count,
                                "combined_verdict": combined,
                                "absolute_return_pct": outcome.get("absolute_return_pct"),
                            })
                            continue
                        if key in seen_ai:
                            continue
                        seen_ai.add(key)
                        gross = outcome.get("bias_return_pct")
                        if not _finite(gross):
                            continue
                        ai_directional.append({
                            "record_id": record_id, "symbol": sym,
                            "horizon": horizon, "conviction": conviction,
                            "confirmation_count": conf_count,
                            "confirmation_sources": conf_sources,
                            "combined_verdict": combined,
                            "gross_pct": float(gross),
                            "direction_correct": bool(outcome.get("direction_correct")),
                            "schema_version": int(schema_version),
                            "created_at": rec.get("created_at"),
                        })
            elif rtype == "assistant_forecast":
                counts["assistant_forecast"] += 1
                hours = rec.get("forecast_horizon_hours") or 36
                for sym, item in (rec.get("symbols") or {}).items():
                    if not isinstance(item, dict):
                        continue
                    hourly = item.get("hourly_outcome") or {}
                    if hourly.get("status") != "graded":
                        continue
                    key = (record_id, sym)
                    if key in seen_assistant:
                        continue
                    seen_assistant.add(key)
                    conviction = item.get("ai_conviction") or item.get("conviction")
                    if not (_finite(conviction) and 1 <= int(conviction) <= 5):
                        conviction = None
                    else:
                        conviction = int(conviction)
                    gross = hourly.get("bias_return_pct")
                    hit = hourly.get("direction_hit")
                    assistant.append({
                        "record_id": record_id, "symbol": sym,
                        "hours": float(hours), "conviction": conviction,
                        "gross_pct": float(gross) if _finite(gross) else None,
                        "direction_correct": (hit == 1) if hit is not None
                        else (float(gross) > 0 if _finite(gross) else None),
                        "created_at": rec.get("created_at"),
                    })
        files.append(counts)
    return {
        "ai_directional": ai_directional,
        "ai_abstentions": ai_abstentions,
        "assistant": assistant,
        "files": files,
        "skipped": skipped,
        "records_seen": records_seen,
        "elapsed_s": round(time.monotonic() - started, 2),
    }


def _with_costs(rows: list[dict], cost_cache: dict) -> list[dict]:
    out = []
    for row in rows:
        if row.get("gross_pct") is None:
            continue
        cost = _cost_pct(row["symbol"], float(row["horizon"]), cost_cache)
        if cost["cost_pct"] is None:
            continue
        net = float(row["gross_pct"]) - cost["cost_pct"]
        out.append({
            **row,
            "cost_pct": round(cost["cost_pct"], 5),
            "net_pct": round(net, 5),
            "random_net_pct": round(-cost["cost_pct"], 5),
            "cost_measured": cost["measured"],
            "cost_source": cost["source"],
        })
    return out


def _bucket_stats(rows: list[dict]) -> dict:
    n = len(rows)
    if n == 0:
        return {"n": 0, "accuracy_pct": None, "mean_gross_pct": None,
                "mean_cost_pct": None, "mean_net_pct": None,
                "random_net_pct": None, "excess_vs_random_pct": None,
                "preliminary": True, "sufficient": False}
    acc = sum(1 for r in rows if r["direction_correct"]) / n * 100.0
    mean_gross = sum(r["gross_pct"] for r in rows) / n
    mean_cost = sum(r["cost_pct"] for r in rows) / n
    mean_net = sum(r["net_pct"] for r in rows) / n
    random_net = sum(r["random_net_pct"] for r in rows) / n
    return {
        "n": n,
        "accuracy_pct": round(acc, 2),
        "mean_gross_pct": round(mean_gross, 5),
        "mean_cost_pct": round(mean_cost, 5),
        "mean_net_pct": round(mean_net, 5),
        "random_net_pct": round(random_net, 5),
        "excess_vs_random_pct": round(mean_net - random_net, 5),
        "preliminary": n < MIN_N,
        "sufficient": n >= MIN_N,
    }


def _group(rows: list[dict], key_fn, order: tuple) -> dict:
    buckets = {k: [] for k in order}
    for row in rows:
        key = key_fn(row)
        if key not in buckets:
            buckets[key] = []
        buckets[key].append(row)
    return {k: _bucket_stats(buckets[k]) for k in buckets}


def _confirmation_bucket(row: dict) -> str:
    count = row.get("confirmation_count")
    if count is None:
        return "legacy"
    count = int(count)
    if count >= 4:
        return "4+"
    return str(max(0, count))


def _monotonic(buckets: dict, order: tuple) -> bool | None:
    means = [buckets[k]["mean_net_pct"] for k in order
             if buckets.get(k, {}).get("n", 0) > 0]
    if len(means) < 2:
        return None
    return all(means[i] <= means[i + 1] for i in range(len(means) - 1))


def summarize(rows: dict, signals_log: dict | None = None) -> dict:
    cost_cache: dict = {}
    directional = _with_costs(rows.get("ai_directional") or [], cost_cache)
    assistant_rows = _with_costs(
        [{"symbol": r["symbol"], "horizon": float(r.get("hours") or 36) / 24.0,
          **{k: v for k, v in r.items() if k not in ("symbol", "hours")}}
         for r in (rows.get("assistant") or []) if r.get("gross_pct") is not None],
        cost_cache)
    by_horizon = {}
    for h in HORIZONS:
        subset = [r for r in directional if r["horizon"] == h]
        by_horizon[str(h)] = {
            "total": _bucket_stats(subset),
            "by_conviction": _group(
                subset, lambda r: str(r["conviction"]) if r.get("conviction") else "unknown",
                CONVICTION_BUCKETS + ("unknown",)),
            "by_confirmations": _group(
                subset, _confirmation_bucket, CONFIRMATION_BUCKETS + ("legacy",)),
        }
    by_conviction = _group(
        directional, lambda r: str(r["conviction"]) if r.get("conviction") else "unknown",
        CONVICTION_BUCKETS + ("unknown",))
    by_confirmations = _group(
        directional, _confirmation_bucket, CONFIRMATION_BUCKETS + ("legacy",))
    v2_directional = [r for r in directional if r.get("confirmation_count") is not None]
    abstentions = rows.get("ai_abstentions") or []
    abst_by_horizon = {}
    for h in HORIZONS:
        subset = [r for r in abstentions if r.get("horizon") == h]
        moves = [float(r["absolute_return_pct"]) for r in subset
                 if _finite(r.get("absolute_return_pct"))]
        abst_by_horizon[str(h)] = {
            "n": len(subset),
            "mean_absolute_move_pct": round(sum(moves) / len(moves), 4) if moves else None,
            "preliminary": len(subset) < MIN_N,
        }
    assistant_by_conviction = _group(
        assistant_rows, lambda r: str(r["conviction"]) if r.get("conviction") else "unknown",
        CONVICTION_BUCKETS + ("unknown",))
    ai_ids = ({r["record_id"] for r in directional}
              | {r["record_id"] for r in abstentions})
    assistant_ids = {r["record_id"] for r in (rows.get("assistant") or [])}
    n_dir = len(directional)
    n_v2 = len(v2_directional)
    flags = []
    if n_dir < MIN_N:
        flags.append(f"направленных graded-вердиктов AI: n={n_dir} < {MIN_N} — недостаточно")
    if n_v2 < MIN_N:
        flags.append(f"v2-вердиктов с confirmations: n={n_v2} < {MIN_N} — недостаточно")
    conviction_monotonic = None
    confirmation_monotonic = None
    if n_dir >= MIN_N:
        conviction_monotonic = _monotonic(by_conviction, CONVICTION_BUCKETS)
    if n_v2 >= MIN_N:
        confirmation_monotonic = _monotonic(by_confirmations, CONFIRMATION_BUCKETS)
    return {
        "min_n": MIN_N,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "sources": {
            "files": rows.get("files") or [],
            "skipped": rows.get("skipped") or [],
            "records_seen": rows.get("records_seen", 0),
            "elapsed_s": rows.get("elapsed_s"),
        },
        "totals": {
            "ai_records_unique": len(ai_ids),
            "assistant_records_unique": len(assistant_ids),
            "ai_directional_graded": n_dir,
            "ai_v2_with_confirmations": n_v2,
            "ai_abstentions_graded": len(abstentions),
            "assistant_graded": len(assistant_rows),
        },
        "by_conviction": by_conviction,
        "by_confirmations": by_confirmations,
        "by_horizon": by_horizon,
        "abstentions_by_horizon": abst_by_horizon,
        "assistant_by_conviction": assistant_by_conviction,
        "signals_log": signals_log,
        "monotonic": {
            "conviction_net_increases": conviction_monotonic,
            "confirmations_net_increases": confirmation_monotonic,
        },
        "flags": flags,
        "sufficient": n_dir >= MIN_N and n_v2 >= MIN_N,
    }


def summarize_signals_log(path: str | Path) -> dict | None:
    p = Path(path)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    signals = data.get("signals") if isinstance(data, dict) else data
    if not isinstance(signals, list):
        return None
    graded = [s for s in signals if isinstance(s, dict) and _finite(s.get("r"))]
    return {
        "path": str(p),
        "n_signals": len(signals),
        "n_graded": len(graded),
        "preliminary": len(graded) < MIN_N,
        "note": ("engine signals, not AI verdicts; no confirmation list; "
                 "r semantics not re-verified here"),
    }


def _fmt(value, digits=3):
    if value is None:
        return "—"
    return f"{value:.{digits}f}"


def _table(buckets: dict, order: tuple, label: str) -> list[str]:
    lines = [
        f"| {label} | n | accuracy % | mean gross % | mean cost % | mean net % | random net % | excess vs random % | статус |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for key in order:
        b = buckets.get(key) or {"n": 0}
        status = "—" if b.get("n", 0) == 0 else (
            "предварительно (n<30)" if b.get("preliminary") else "n≥30")
        lines.append(
            f"| {key} | {b.get('n', 0)} | {_fmt(b.get('accuracy_pct'), 1)} | "
            f"{_fmt(b.get('mean_gross_pct'))} | {_fmt(b.get('mean_cost_pct'))} | "
            f"{_fmt(b.get('mean_net_pct'))} | {_fmt(b.get('random_net_pct'))} | "
            f"{_fmt(b.get('excess_vs_random_pct'))} | {status} |")
    return lines


def render_markdown(summary: dict) -> str:
    lines = [
        "# AI confidence calibration — отчёт",
        "",
        f"Сгенерировано: {summary.get('generated_at')}",
        f"Минимальная выборка для вывода: n ≥ {summary.get('min_n')}; меньшие ячейки помечены "
        "«предварительно (n<30)».",
        "",
        "Методика: gross = `bias_return_pct` направленного вердикта на горизонте 1/3/5 "
        "завершённых provider daily бара; cost = round-trip из `core/costs.py` "
        "(spread+commission+swap×дни+slippage; assumption/measured по символу); "
        "net = gross − cost. Random baseline: случайное направление (accuracy 50%, "
        "ожидаемый gross 0) → net = −cost. Это описательная калибровка архива, "
        "стратегии и правила не менялись.",
        "",
        "## Вывод",
        "",
    ]
    if summary.get("flags"):
        for flag in summary["flags"]:
            lines.append(f"- **{flag}**")
    if summary.get("sufficient"):
        mono = summary.get("monotonic") or {}
        lines.append(
            "- Достаточно данных для оценки: conviction растёт монотонно: "
            f"{mono.get('conviction_net_increases')}; confirmations растут монотонно: "
            f"{mono.get('confirmations_net_increases')}.")
    else:
        lines.append(
            "- **Честный вывод: данных мало (n<30) — по архиву нельзя утверждать, что "
            "результат растёт с conviction или числом подтверждений.**")
    lines += [
        "",
        "## Источники",
        "",
    ]
    for f in summary["sources"].get("files") or []:
        lines.append(f"- `{Path(f['path']).name}`: записей {f['records']}, ai_verdict "
                     f"{f['ai_verdict']}, assistant_forecast {f['assistant_forecast']}")
    for s in summary["sources"].get("skipped") or []:
        lines.append(f"- пропущен `{Path(s['path']).name}`: {s['reason']}")
    lines.append("- дубликаты записей между архивами дедуплицированы по "
                 "(record_id, symbol, horizon); счётчики файлов — до дедупликации.")
    lines += [
        "",
        "## Итоги",
        "",
        f"- уникальных записей ai_verdict: **{summary['totals'].get('ai_records_unique', 0)}**",
        f"- направленных graded-вердиктов AI: **{summary['totals']['ai_directional_graded']}**",
        f"- v2-вердиктов с confirmations: **{summary['totals']['ai_v2_with_confirmations']}**",
        f"- abstention-слотов (wait/skip) graded: {summary['totals']['ai_abstentions_graded']}",
        f"- assistant_forecast graded: {summary['totals']['assistant_graded']} "
        f"(уникальных записей: {summary['totals'].get('assistant_records_unique', 0)})",
        "",
        "## По уровням conviction (все горизонты)",
        "",
    ]
    lines += _table(summary["by_conviction"], CONVICTION_BUCKETS + ("unknown",), "conviction")
    lines += ["", "## По числу подтверждений (prompt v2, все горизонты)", ""]
    lines += _table(summary["by_confirmations"],
                    CONFIRMATION_BUCKETS + ("legacy",), "confirmations")
    lines += [
        "",
        "`legacy` — записи v1 без списка подтверждений; они не участвуют в оценке роста "
        "результата по confirmations.",
        "",
        "## По горизонтам",
        "",
    ]
    for h in HORIZONS:
        block = (summary.get("by_horizon") or {}).get(str(h)) or {}
        total = block.get("total") or {}
        lines.append(f"### Горизонт {h} daily бар(ов)")
        lines.append("")
        if not total.get("n"):
            lines.append("Направленных graded-слотов нет (n=0).")
            lines.append("")
            continue
        lines.append(
            f"n={total['n']}, accuracy={_fmt(total.get('accuracy_pct'), 1)}%, "
            f"mean gross={_fmt(total.get('mean_gross_pct'))}%, "
            f"mean cost={_fmt(total.get('mean_cost_pct'))}%, "
            f"mean net={_fmt(total.get('mean_net_pct'))}%, "
            f"random net={_fmt(total.get('random_net_pct'))}%.")
        lines.append("")
        lines += _table(block.get("by_conviction") or {},
                        CONVICTION_BUCKETS + ("unknown",), "conviction")
        lines.append("")
    lines += ["## Abstention-слоты (wait/skip/manual_review)", ""]
    for h in HORIZONS:
        b = (summary.get("abstentions_by_horizon") or {}).get(str(h)) or {}
        lines.append(f"- горизонт {h}: n={b.get('n', 0)}, "
                     f"mean |move|={_fmt(b.get('mean_absolute_move_pct'))}%"
                     + (" (предварительно)" if b.get("preliminary") else ""))
    lines += ["", "## Assistant forecasts (детерминированный прогноз, не промт v2)", ""]
    lines += _table(summary.get("assistant_by_conviction") or {},
                    CONVICTION_BUCKETS + ("unknown",), "conviction")
    lines += ["", "У assistant_forecast нет списка confirmations и v2-схемы; conviction "
                  "выводится из детерминированного снимка. Строка приведена для контекста.", ""]
    signals = summary.get("signals_log")
    if signals:
        lines += [
            "## Форвард-журнал signals_log.json",
            "",
            f"- `{Path(signals.get('path')).name}`: сигналов {signals.get('n_signals')}, "
            f"с рассчитанным r {signals.get('n_graded')} "
            f"({'предварительно, n<30' if signals.get('preliminary') else 'n≥30'})",
            f"- {signals.get('note')}",
            "",
        ]
    lines += [
        "## Ограничения",
        "",
        "- Издержки по умолчанию — assumption (`config/costs.json`), не измерения; "
        "measured-флаг берётся из `core/costs.py`.",
        "- Исходы — provider daily bars по UTC-датам; финальность и границы сессий "
        "источником не подтверждены.",
        "- Выборка архива мала: выводы о росте результата с conviction/confirmations "
        "делаются только при n≥30 в каждой ячейке; иначе это гипотеза для накопления.",
        "- Отчёт не является доказательством края и не меняет торговые правила.",
        "",
    ]
    return "\n".join(lines)


def calibrate(paths: list[str | Path], signals_log: str | Path | None = None,
              progress=None) -> dict:
    rows = collect_journal_rows(paths, progress=progress)
    signals = summarize_signals_log(signals_log) if signals_log else None
    return summarize(rows, signals_log=signals)


def default_journals() -> list[Path]:
    patterns = [
        str(HERE / "var" / "verdict_journal*.json"),
        str(HERE / "var" / "backups" / "*verdict_journal*.json"),
    ]
    paths = []
    for pattern in patterns:
        paths.extend(Path(p) for p in sorted(glob.glob(pattern)))
    env = os.environ.get("LD_VERDICT_LOG")
    if env and Path(env).is_file():
        paths.insert(0, Path(env))
    return list(dict.fromkeys(paths))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="AI verdict confidence calibration report")
    parser.add_argument("--journal", action="append", default=[],
                        help="verdict journal JSON (repeatable)")
    parser.add_argument("--signals-log", default=None,
                        help="optional forward signals_log.json")
    parser.add_argument("--out", default=None, help="write markdown report to file")
    parser.add_argument("--json", action="store_true", help="print JSON summary")
    args = parser.parse_args(argv)
    paths = [Path(p) for p in args.journal] if args.journal else default_journals()
    if not paths:
        print("No verdict journal files found; report will state n=0 < 30.", file=sys.stderr)
    progress = (lambda line: print("[calibration] " + line, file=sys.stderr, flush=True))
    summary = calibrate(paths, signals_log=args.signals_log, progress=progress)
    report = render_markdown(summary)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(report, encoding="utf-8")
        print(f"wrote {args.out}", file=sys.stderr)
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
