"""pattern_robust.py — выживает ли найденная фигура при смене параметров.

Свип (pattern_sweep.py) нашёл ячейки с t>2. Это ещё не результат: сетка
параметров сама по себе генерирует ложные попадания. Здесь каждая находка
пересчитывается при сдвиге параметров детектора и при удвоенных костах.

Если эффект живёт при seg=4..8 и expand=1.1..1.5 — это свойство рынка.
Если рассыпается при seg=6 — это свойство сетки.

Запуск:
    python pattern_robust.py
"""

from __future__ import annotations

import math
from statistics import mean, stdev

from liquidity_desk.research.flip_lock import _atr
from liquidity_desk.research.lock_grid import LOCK_DIR, load_rows
from liquidity_desk.research.pattern_lab import diamonds, measure, triangles, wedges


def stat(res):
    if len(res) < 20:
        return None
    mu = mean(res)
    sd = stdev(res) if len(res) > 1 else 0.0
    return {"n": len(res), "mean": mu,
            "t": mu / (sd / math.sqrt(len(res))) if sd else 0.0}


def half(res):
    a, b = stat(res[:len(res) // 2]), stat(res[len(res) // 2:])
    return (a["mean"] if a else float("nan"), b["mean"] if b else float("nan"))


def scan(sym: str, h: int, label: str, make, values: list):
    rows = load_rows(LOCK_DIR / f"{sym}_1h_2y.json")
    atr = _atr(rows, 14)
    print(f"\n{label}  (symbol={sym}, horizon={h})")
    print(f"{'param':>16} {'n':>5} {'net':>7} {'t':>6} {'1st':>7} {'2nd':>7} {'cost x2':>8}")
    base = None
    for v in values:
        sigs = make(rows, atr, v)
        if len(sigs) < 20:
            continue
        net = measure(rows, sigs, sym, h, 1.0)
        cost2 = measure(rows, sigs, sym, h, 2.0)
        s, c2 = stat(net), stat(cost2)
        if not s:
            continue
        a, b = half(net)
        if base is None:
            base = s["mean"]
        print(f"{v:>16} {s['n']:5d} {s['mean']:+7.3f} {s['t']:6.2f} "
              f"{a:+7.3f} {b:+7.3f} {c2['mean']:+8.3f}")
    return base


def main() -> int:
    # алмаз: сегмент и порог расширения
    scan("XAUUSD", 24, "diamond / XAUUSD / seg",
         lambda r, a, v: diamonds(r, a, seg=int(v)),
         [4, 5, 6, 7, 8])
    scan("XAUUSD", 24, "diamond / XAUUSD / expand",
         lambda r, a, v: diamonds(r, a, expand=float(v)),
         [1.10, 1.20, 1.25, 1.35, 1.50])

    # треугольник: ширина свинга и допуск на равенство
    scan("XAUUSD", 24, "triangle / XAUUSD / k",
         lambda r, a, v: triangles(r, a, k=int(v)),
         [2, 3, 4, 5])
    scan("XAUUSD", 24, "triangle / XAUUSD / min_conv",
         lambda r, a, v: triangles(r, a, min_conv=float(v)),
         [0.15, 0.30, 0.45, 0.60])

    scan("USDJPY", 12, "triangle / USDJPY / k",
         lambda r, a, v: triangles(r, a, k=int(v)),
         [2, 3, 4, 5])
    scan("USDJPY", 12, "triangle / USDJPY / min_conv",
         lambda r, a, v: triangles(r, a, min_conv=float(v)),
         [0.15, 0.30, 0.45, 0.60])

    # клин на USDJPY: слишком мало событий, проверяем, что это не случайность
    scan("USDJPY", 24, "wedge / USDJPY / k",
         lambda r, a, v: wedges(r, a, k=int(v)),
         [2, 3, 4])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
