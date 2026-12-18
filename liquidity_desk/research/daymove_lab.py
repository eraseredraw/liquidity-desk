# -*- coding: utf-8 -*-
"""daymove_lab.py — можно ли предсказать ГЛАВНОЕ движение дня до его начала?

Протокол без подглядывания:
- Решение принимается в T = 06:45 UTC (перед London kill zone 07:00–10:00).
- Признаки считаются ТОЛЬКО по барам, закрывшимся <= T:
  цена T, ATR(H1), вчерашнее закрытие, M15-свинги до T, пробой ближайшего
  M15-уровня, компрессия последних 6 часов.
- Метка — ПОСЛЕ T:最大的 excursion вверх/вниз от цены T до 21:00 UTC того же
  дня, в единицах ATR(H1). Направление главного хода = знак большего
  excursion. «Трендовый день» = ход >= 1.5 ATR.
- Ни один признак не знает метку. Train/test split по времени.

Правила зафиксированы ДО оценки (не подгонялись под результат):
  R1 continuation: если цена до T ушла >= 0.5 ATR от вчерашнего закрытия —
     ждём продолжения этого направления.
  R2 break: если цена закрылась за ближайшим M15-свингом +/- 0.5 ATR —
     ждём продолжения в сторону пробоя.
  R3 no-call: если ни одно условие не выполнено — сделки нет.

Usage:
    python daymove_lab.py --out /tmp/opencode/daymove.json
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

import pandas as pd

from liquidity_desk.trading.strategy import SYMBOL_PARAMS, YAHOO_SYMBOLS, atr, fetch_candles_yahoo, find_swings

T_UTC = time(6, 45)
END_UTC = time(21, 0)
BIG_ATR = 1.5
PRE_ATR = 0.5
BREAK_BAND_ATR = 0.5
SPLIT = 0.7


def _utc_index(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    idx = df.index
    df.index = idx.tz_localize("UTC") if getattr(idx, "tz", None) is None else idx.tz_convert("UTC")
    return df


def _rows_for_day(sym: str, h1: pd.DataFrame, m15: pd.DataFrame) -> list[dict]:
    days = sorted({ts.date() for ts in h1.index})
    out = []
    for d in days:
        t = datetime.combine(d, T_UTC, tzinfo=timezone.utc)
        end = datetime.combine(d, END_UTC, tzinfo=timezone.utc)
        pre = m15[m15.index <= t]
        post = m15[(m15.index > t) & (m15.index < end)]
        if len(pre) < 20 or len(post) < 8:
            continue
        hpre = h1[h1.index <= t]
        if len(hpre) < 30:
            continue
        atr_v = atr(hpre).iloc[-1]
        if not atr_v or atr_v <= 0:
            continue
        price = float(pre["close"].iloc[-1])
        prev_close_candidates = h1[h1.index < datetime.combine(d, time(0), tzinfo=timezone.utc)]
        if prev_close_candidates.empty:
            continue
        prev_close = float(prev_close_candidates["close"].iloc[-1])
        swings = find_swings(pre, k=2, max_points=20)
        # Пробой = цена за ближайшим swing-уровнем, который ahora может быть
        # выше цены (иначе новый минимум никогда не даст сигнала).
        lows = [p for _ts, p in swings["swing_lows"]]
        highs = [p for _ts, p in swings["swing_highs"]]
        near_below = max(lows) if lows else None
        near_above = min(highs) if highs else None
        last6 = pre.tail(24)
        compress = (float(last6["high"].max()) - float(last6["low"].min())) / atr_v
        max_up = (float(post["high"].max()) - price) / atr_v
        max_dn = (price - float(post["low"].min())) / atr_v
        main_size = max(max_up, max_dn)
        main_side = "up" if max_up > max_dn else "down"
        band = BREAK_BAND_ATR * atr_v
        broke = None
        if near_below is not None and price < near_below - band:
            broke = "down"
        elif near_above is not None and price > near_above + band:
            broke = "up"
        pre_move = (price - prev_close) / atr_v
        r1 = "up" if pre_move >= PRE_ATR else "down" if pre_move <= -PRE_ATR else None
        out.append({
            "sym": sym, "day": d.isoformat(), "t": t.isoformat(),
            "price": round(price, 5), "atr": round(atr_v, 5),
            "pre_move_atr": round(pre_move, 3),
            "near_below": round(near_below, 5) if near_below else None,
            "near_above": round(near_above, 5) if near_above else None,
            "compress_atr": round(compress, 3),
            "broke": broke, "r1": r1,
            "main_side": main_side, "main_size_atr": round(main_size, 3),
            "big": main_size >= BIG_ATR,
        })
    return out


def summarize(rows: list[dict]) -> dict:
    big = [r for r in rows if r["big"]]
    def rule(name: str, key: str) -> dict:
        calls = [r for r in rows if r.get(key)]
        hits = [r for r in calls if r[key] == r["main_side"]]
        big_calls = [r for r in big if r.get(key)]
        big_hits = [r for r in big_calls if r[key] == r["main_side"]]
        return {
            "rule": name, "coverage": len(calls),
            "hit_rate": round(len(hits) / len(calls), 3) if calls else None,
            "big_calls": len(big_calls),
            "big_hit_rate": round(len(big_hits) / len(big_calls), 3) if big_calls else None,
        }
    return {
        "n_days": len(rows), "n_big": len(big),
        "baseline_always_down": round(sum(r["main_side"] == "down" for r in rows) / len(rows), 3)
        if rows else None,
        "rules": [rule("R1 continuation >=0.5ATR", "r1"),
                  rule("R2 M15 break +/-0.5ATR", "broke")],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/tmp/opencode/daymove.json")
    args = ap.parse_args()
    all_rows = []
    for sym in SYMBOL_PARAMS:
        yahoo = YAHOO_SYMBOLS[sym]
        h1 = _utc_index(fetch_candles_yahoo(yahoo, "1h", "2mo"))
        m15 = _utc_index(fetch_candles_yahoo(yahoo, "15m", "60d"))
        rows = _rows_for_day(sym, h1, m15)
        all_rows.extend(rows)
        print(f"  {sym}: {len(rows)} дней", flush=True)
    all_rows.sort(key=lambda r: (r["t"], r["sym"]))
    cut = int(len(all_rows) * SPLIT)
    train, test = all_rows[:cut], all_rows[cut:]
    out = {"generated": datetime.now(timezone.utc).isoformat(),
           "protocol": {"decision_utc": "06:45", "end_utc": "21:00",
                        "big_move_atr": BIG_ATR, "pre_move_atr": PRE_ATR,
                        "break_band_atr": BREAK_BAND_ATR, "split": SPLIT},
           "train": summarize(train), "test": summarize(test), "all": summarize(all_rows)}
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("train", "test", "all")}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
