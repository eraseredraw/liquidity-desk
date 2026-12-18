"""pattern_portfolio.py — выжившие фигуры как счёт.

Берём только ячейки, которые прошли свип и проверку на параметрах:
    diamond   XAUUSD  h=24
    triangle  XAUUSD  h=24
    triangle  USDJPY  h=12
и торгуем их с обычной геометрией: стоп 1 ATR, цель 2 ATR, риск 0.5%,
одна позиция на инструмент. Отчёт: PF, просадка, вклад по инструментам,
и отдельно — как ведёт себя комбинация из трёх правил.

Запуск:
    python pattern_portfolio.py
"""

from __future__ import annotations

from dataclasses import dataclass

from liquidity_desk.research.flip_lock import _atr
from liquidity_desk.research.lock_grid import LOCK_DIR, load_rates, load_rows
from liquidity_desk.research.pattern_lab import diamonds, triangles
from liquidity_desk.research.trend_lab import simulate, stats

RULES = [
    ("diamond", "XAUUSD", 24, lambda r, a: diamonds(r, a)),
    ("triangle", "XAUUSD", 24, lambda r, a: triangles(r, a)),
    ("triangle", "USDJPY", 12, lambda r, a: triangles(r, a)),
]


def main() -> int:
    rates = load_rates()
    for sl, tp in ((1.0, 2.0), (1.0, 3.0), (1.5, 2.0)):
        print(f"\n=== стоп {sl} ATR, цель {tp} ATR, риск 0.5% ===")
        print(f"{'rule':10} {'sym':7} {'n':>4} {'win%':>5} {'PF':>5} "
              f"{'PnL':>9} {'ret%':>7} {'DD%':>6}")
        joined = []
        for name, sym, h, make in RULES:
            rows = load_rows(LOCK_DIR / f"{sym}_1h_2y.json")
            sigs = make(rows, _atr(rows, 14))
            tr, _ = simulate(sym, rows, sigs, rule=name, sl_atr=sl, tp_atr=tp,
                             trail_atr=0.0, horizon=h, risk_pct=0.5,
                             rates=rates, balance=10_000)
            st = stats(tr, 10_000)
            if not st["n"]:
                continue
            print(f"{name:10} {sym:7} {st['n']:4d} {st['win']:5.1f} {st['pf']:5.2f} "
                  f"{st['pnl']:+9.0f} {st['ret_pct']:+7.1f} {st['dd']:6.1f}")
            joined.extend(tr)
        if joined:
            joined.sort(key=lambda t: t["entry_t"])
            st = stats(joined, 10_000)
            print(f"{'ИТОГО':10} {'':7} {st['n']:4d} {st['win']:5.1f} {st['pf']:5.2f} "
                  f"{st['pnl']:+9.0f} {st['ret_pct']:+7.1f} {st['dd']:6.1f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
