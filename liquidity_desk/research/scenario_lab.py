# -*- coding: utf-8 -*-
"""scenario_lab.py — имитация движения для анализа ветвей сценария.

Идея: в момент T мы знаем ВСЕ внутридневные моменты (сессии, ATR, M15-уровни,
зоны из архива), но НЕ знаем исхода. Вместо одного «правого» прогноза
генерируем много возможных путей и смотрим, как по каждому из них
разыгрываются зарегистрированные ветки:

  up / down / sideways — класс сценария по той же полосе, что в grade_assistant;
  zone touch / react / break — что случится с каждой зоной;
  main_move — распределение главного хода дня/горизонта.

Модель пути — бутстреп реальных почасовых изменений из истории с сохранением
внутридневной структуры: для каждого часа T+1..T+N берём стандартизованное
изменение из того же часа суток (и соседних), умножаем на ATR(H1) снимка.
Никакого подглядывания в будущее: история берётся только до момента T.

Usage:
    python scenario_lab.py --journal replay_journal.json --snapshot-index -1 \
        --paths 2000 --out /tmp/opencode/scenario.json
"""
from __future__ import annotations

import argparse
import json
import math
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from liquidity_desk.trading.strategy import YAHOO_SYMBOLS, fetch_candles_yahoo, in_kill_zone

HORIZON = 36
ZONE_BAND_ATR = 0.5
POST_BARS = 6
SIDEBAND_SIGMA = 0.5


def _utc(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    idx = df.index
    df.index = idx.tz_localize("UTC") if getattr(idx, "tz", None) is None else idx.tz_convert("UTC")
    return df


def hourly_template(sym: str, at: datetime) -> dict[int, list[float]]:
    """Standardized hourly moves by hour-of-day, estimated from bars BEFORE at."""
    yahoo = YAHOO_SYMBOLS[sym]
    h1 = _utc(fetch_candles_yahoo(yahoo, "1h", "2mo"))
    h1 = h1[h1.index <= at]
    if len(h1) < 60:
        return {}
    tr = pd.concat([
        h1["high"] - h1["low"],
        (h1["high"] - h1["close"].shift(1)).abs(),
        (h1["low"] - h1["close"].shift(1)).abs(),
    ], axis=1).max(axis=1)
    atr = tr.rolling(14).mean()
    delta = h1["close"].diff()
    out: dict[int, list[float]] = {}
    for ts, a in atr.items():
        if not a or not math.isfinite(a) or a <= 0:
            continue
        d = delta.get(ts)
        if d is None or not math.isfinite(d):
            continue
        out.setdefault(ts.hour, []).append(float(d) / float(a))
    return {h: v for h, v in out.items() if len(v) >= 3}


def simulate_paths(price: float, atr: float, at: datetime, template: dict[int, list[float]],
                   n_paths: int, seed: int = 42) -> list[list[tuple[float, float, float, float]]]:
    """Paths of (open, high, low, close) for HORIZON hourly bars."""
    rng = random.Random(seed)
    all_hours = [v for vals in template.values() for v in vals]
    if not all_hours:
        all_hours = [0.0]
    paths = []
    for _ in range(n_paths):
        px = price
        path = []
        for i in range(1, HORIZON + 1):
            hour = (at.hour + i) % 24
            pool = template.get(hour) or all_hours
            step = rng.choice(pool) * atr
            nxt = max(1e-9, px + step)
            wick = abs(step) * rng.uniform(0.15, 0.9) + 0.1 * atr
            high = max(px, nxt) + wick
            low = min(px, nxt) - wick
            path.append((px, high, low, nxt))
            px = nxt
        paths.append(path)
    return paths


def evaluate_paths(paths, price: float, atr: float, zones: list[dict]) -> dict:
    up = down = side = 0
    band = SIDEBAND_SIGMA * atr * math.sqrt(HORIZON) / 2.0
    end = price
    excursions = []
    zone_stats = [{"touch": 0, "react": 0, "break": 0, "no_touch": 0} for _ in zones]
    for path in paths:
        end = path[-1][3]
        delta = end - price
        if delta > band:
            up += 1
        elif delta < -band:
            down += 1
        else:
            side += 1
        highs = [b[1] for b in path]
        lows = [b[2] for b in path]
        closes = [b[3] for b in path]
        excursions.append(max((max(highs) - price) / atr, (price - min(lows)) / atr))
        for zi, z in enumerate(zones):
            level = z.get("level")
            want = z.get("direction_after_touch")
            if not isinstance(level, (int, float)) or want not in ("up", "down"):
                continue
            hits = [i for i in range(len(path)) if lows[i] <= level <= highs[i]]
            st = zone_stats[zi]
            if not hits:
                st["no_touch"] += 1
                continue
            st["touch"] += 1
            i = hits[0]
            after = closes[i + 1: i + 1 + POST_BARS]
            thr = ZONE_BAND_ATR * atr
            reacted = any((h - level >= thr if want == "up" else level - lw >= thr)
                          for h, lw in zip(highs[i + 1:i + 1 + POST_BARS],
                                           lows[i + 1:i + 1 + POST_BARS]))
            broke = any((c < level - thr if want == "up" else c > level + thr)
                        for c in after)
            if reacted:
                st["react"] += 1
            if broke:
                st["break"] += 1
    n = len(paths)
    excursions.sort()
    return {
        "paths": n,
        "scenario": {"up": round(up / n, 3), "down": round(down / n, 3),
                     "sideways": round(side / n, 3)},
        "main_move_atr": {
            "median": round(excursions[n // 2], 3),
            "p90": round(excursions[int(n * 0.9)], 3),
            "p99": round(excursions[int(n * 0.99)], 3),
        },
        "zones": [
            {**{k: round(v / n, 3) for k, v in st.items()},
             "level": z.get("level"), "basis": z.get("basis"),
             "direction": z.get("direction_after_touch")}
            for z, st in zip(zones, zone_stats)
        ],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--journal", default="replay_journal.json")
    ap.add_argument("--index", type=int, default=-1, help="индекс записи в журнале")
    ap.add_argument("--symbols", default="", help="пусто = все из записи")
    ap.add_argument("--paths", type=int, default=2000)
    ap.add_argument("--out", default="/tmp/opencode/scenario.json")
    args = ap.parse_args()
    data = json.load(open(args.journal, encoding="utf-8"))
    rec = data["records"][args.index]
    at = datetime.fromisoformat(rec["snapshot_at"].replace("Z", "+00:00")).astimezone(timezone.utc)
    syms = ([s.strip() for s in args.symbols.split(",") if s.strip()]
            or list((rec.get("symbols") or {}).keys()))
    out = {"generated": datetime.now(timezone.utc).isoformat(),
           "source_record": rec.get("id"), "snapshot_at": rec.get("snapshot_at"),
           "model": "scenario-simulation-v1 (bootstrap hourly moves, no LLM)",
           "protocol": {"horizon_hours": HORIZON, "zone_band_atr": ZONE_BAND_ATR,
                        "post_bars": POST_BARS, "paths": args.paths,
                        "history": "H1 bars only up to snapshot, hour-of-day bootstrap"},
           "per_symbol": {}}
    for sym in syms:
        item = (rec.get("symbols") or {}).get(sym) or {}
        price = item.get("price")
        market = ((rec.get("market_snapshot") or {}).get("symbols") or {}).get(sym) or {}
        atr = market.get("atr_h1")
        if not isinstance(price, (int, float)) or not isinstance(atr, (int, float)) or atr <= 0:
            continue
        zones = item.get("reversal_zones") or []
        template = hourly_template(sym, at)
        paths = simulate_paths(float(price), float(atr), at, template, args.paths)
        out["per_symbol"][sym] = evaluate_paths(paths, float(price), float(atr), zones)
        r = out["per_symbol"][sym]
        print(f"{sym:8} price={price:.5g} atr={atr:.5g} "
              f"up/down/side={r['scenario']} main_p90={r['main_move_atr']['p90']}A",
              flush=True)
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("отчёт:", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
