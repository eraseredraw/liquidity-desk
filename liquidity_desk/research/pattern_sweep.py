"""pattern_sweep.py — какие фигуры реально работают, а какие только выглядят.

Отличие от pattern_lab: здесь нет одной ячейки на фигуру. Перебираются
горизонты, считаются гросс и нетто, t-статистика, и главное — устойчивость:
результат должен быть положительным в обеих половинах выборки, иначе это
один удачный месяц.

Правило отбора (жёсткое, чтобы не обманывать себя):
    n >= min_n, net > 0 в первой половине И во второй, t_net >= 2.
Всё, что не проходит, попадает в отчёт как «не работает» — это тоже результат.

Запуск:
    python pattern_sweep.py --symbols all --horizons 6,12,24
"""

from __future__ import annotations

import argparse
import math
from statistics import mean, stdev

from liquidity_desk.research.flip_lock import _atr
from liquidity_desk.research.lock_grid import LOCK_DIR, SPECS, load_rows
from liquidity_desk.research.pattern_lab import PATTERNS, measure


def stats(res: list[float]) -> dict | None:
    if len(res) < 10:
        return None
    mu = mean(res)
    sd = stdev(res) if len(res) > 1 else 0.0
    return {"n": len(res), "mean": mu,
            "t": mu / (sd / math.sqrt(len(res))) if sd else 0.0}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="all")
    ap.add_argument("--horizons", default="6,12,24")
    ap.add_argument("--min-n", type=int, default=60)
    ap.add_argument("--min-t", type=float, default=2.0)
    args = ap.parse_args()

    syms = list(SPECS) if args.symbols == "all" else args.symbols.split(",")
    hs = [int(x) for x in args.horizons.split(",")]
    rows_by = {s: load_rows(LOCK_DIR / f"{s}_1h_2y.json") for s in syms}
    atr_by = {s: _atr(rows_by[s], 14) for s in syms}
    sigs_by = {(p, s): fn(rows_by[s], atr_by[s]) for p, fn in PATTERNS.items() for s in syms}

    rows_all = []
    for pat in PATTERNS:
        for s in syms:
            rows = rows_by[s]
            sigs = sigs_by[(pat, s)]
            if not sigs:
                continue
            cut = len(rows) // 2
            for h in hs:
                net = measure(rows, sigs, s, h, 1.0)
                gross = measure(rows, sigs, s, h, 0.0)
                if len(net) < args.min_n:
                    continue
                a = stats(net[:len(net) // 2])
                b = stats(net[len(net) // 2:])
                g = stats(gross)
                if not (a and b and g):
                    continue
                rows_all.append({
                    "pattern": pat, "symbol": s, "h": h, "n": len(net),
                    "net": mean(net), "gross": g["mean"], "t": g["t"],
                    "h1": a["mean"], "h2": b["mean"],
                    "ok": a["mean"] > 0 and b["mean"] > 0 and g["t"] >= args.min_t,
                })

    print(f"{'pattern':13} {'sym':7} {'h':>3} {'n':>5} {'gross':>7} {'net':>7} "
          f"{'t':>6} {'1st half':>9} {'2nd half':>9} {'pass':>5}")
    rows_all.sort(key=lambda r: -r["t"])
    for r in rows_all[:40]:
        print(f"{r['pattern']:13} {r['symbol']:7} {r['h']:3d} {r['n']:5d} "
              f"{r['gross']:+7.3f} {r['net']:+7.3f} {r['t']:6.2f} "
              f"{r['h1']:+9.3f} {r['h2']:+9.3f} {'ДА' if r['ok'] else '—':>5}")

    passed = [r for r in rows_all if r["ok"]]
    print(f"\nвсего ячеек: {len(rows_all)}, прошли правило: {len(passed)}")
    for r in passed:
        print(f"  {r['pattern']} {r['symbol']} h={r['h']} n={r['n']} "
              f"net={r['net']:+.3f} t={r['t']:.2f}")

    # сколько ложных срабатываний ожидать при таком числе проверок
    cells = len(rows_all)
    print(f"\nпоправка на множественные проверки: при {cells} ячейках и пороге "
          f"t>={args.min_t:g} ожидается ~{cells * 0.023:.0f} ложных попаданий")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
