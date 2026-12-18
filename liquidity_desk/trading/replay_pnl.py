# -*- coding: utf-8 -*-
"""replay_pnl.py — PnL-проверка зон реплея на исторических H1/M15-барах.

Стратегии входа (задаются ДО просмотра исхода, все параметры печатаются):
  touch    — лимит на уровне зоны при первом касании
  confirm  — после закрытия H1 на нужной стороне входа по open следующего бара
  break    — ПРОБОЙ ЗОНЫ: если зона support пробита закрытием H1 ниже уровня
             (или resistance пробито закрытием выше), входим на open следующего
             бара в сторону пробоя (failed-support continuation).
             Это ловит движения вроде GBPJPY 16.12: касание 207.696 →
             закрытие ниже → падение к 206.47.

Пессимистичная внутрибаровая модель: если бар задел и стоп, и цель — стоп.
Издержки: round-trip спред + комиссия из lock_grid.SPECS.
Один открытый слот на инструмент. Train/test split по времени.

Запуск:
    python replay_pnl.py --journal replay_journal.json --out report.json \
        --sl 0.75,1.0,1.5 --tp 0.5,1.0,1.5,2.0,3.0 --entry break
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parents[2]
HORIZON_H = 36


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(timezone.utc)


def _range_for(now: datetime, oldest: datetime) -> str:
    need = (now - oldest).total_seconds() / 86400.0 + 3
    for label, days in (("1mo", 31), ("2mo", 62), ("3mo", 93),
                        ("6mo", 186), ("1y", 366), ("2y", 730)):
        if need <= days:
            return label
    return "2y"


def load_bars(records: list[dict], interval: str = "1h",
              refresh: bool = False) -> dict[str, pd.DataFrame]:
    import liquidity_desk.trading.strategy as strategy
    symbols = sorted({sym for r in records for sym in (r.get("symbols") or {})})
    if not symbols:
        return {}
    oldest = min(_parse(r["snapshot_at"]) for r in records)
    rng = "60d" if interval == "15m" else _range_for(datetime.now(timezone.utc), oldest)
    cache = HERE / "var" / "cache" / f"pnl_{interval}"
    cache.mkdir(parents=True, exist_ok=True)
    out = {}
    for sym in symbols:
        path = cache / f"{sym}_{rng}.pkl"
        if path.exists() and not refresh:
            out[sym] = pd.read_pickle(path)
            continue
        yahoo = strategy.YAHOO_SYMBOLS.get(sym)
        if not yahoo:
            continue
        try:
            df = strategy.fetch_candles_yahoo(yahoo, interval, rng)
        except Exception as exc:
            print(f"  {sym}: {interval}/{rng} FAIL {type(exc).__name__}: {str(exc)[:80]}",
                  flush=True)
            continue
        df = df.sort_index()
        df.to_pickle(path)
        out[sym] = df
        print(f"  {sym}: {len(df)} {interval} ({rng})", flush=True)
    return out


def _cost_price(sym: str, spec, bars: dict[str, pd.DataFrame], at) -> float:
    """Round-trip spread + комиссия в единицах цены инструмента."""
    spread = spec.spread_pips * spec.pip
    comm_usd = spec.commission_per_lot
    if spec.quote == "USD":
        comm_quote = comm_usd
    elif spec.quote == "JPY":
        ref = bars.get("USDJPY")
        rate = 150.0
        if ref is not None and len(ref):
            sub = ref[ref.index <= at]
            if len(sub):
                rate = float(sub["close"].iloc[-1])
        comm_quote = comm_usd * rate
    elif spec.quote == "CHF":
        ref = bars.get("USDCHF")
        rate = 0.9
        if ref is not None and len(ref):
            sub = ref[ref.index <= at]
            if len(sub):
                rate = float(sub["close"].iloc[-1])
        comm_quote = comm_usd * rate
    elif spec.quote == "EUR":
        ref = bars.get("EURUSD")
        rate = 1.08
        if ref is not None and len(ref):
            sub = ref[ref.index <= at]
            if len(sub):
                rate = float(sub["close"].iloc[-1])
        comm_quote = comm_usd / rate
    else:
        comm_quote = comm_usd
    return spread + comm_quote / spec.contract


def extract_zones(journal_path: Path, bars: dict[str, pd.DataFrame],
                  step: timedelta | None = None) -> list[dict]:
    from liquidity_desk.research.lock_grid import SPECS
    data = json.load(open(journal_path, encoding="utf-8"))
    records = data.get("records") or []
    step = step or timedelta(hours=1)
    zones = []
    for rec in records:
        if rec.get("record_type") != "assistant_forecast":
            continue
        try:
            t0 = _parse(rec["snapshot_at"])
        except Exception:
            continue
        horizon = int(rec.get("forecast_horizon_hours") or HORIZON_H)
        t1 = t0 + timedelta(hours=horizon)
        market = rec.get("market_snapshot") or {}
        ms_syms = market.get("symbols") or {}
        for sym, item in (rec.get("symbols") or {}).items():
            frame = bars.get(sym)
            if frame is None or frame.empty:
                continue
            frame = frame.copy()
            idx = frame.index
            if getattr(idx, "tz", None) is None:
                frame.index = idx.tz_localize("UTC")
            else:
                frame.index = idx.tz_convert("UTC")
            ends = frame.index + step
            window = frame[(frame.index >= t0) & (ends <= t1)]
            if len(window) < 2:
                continue
            atr = (ms_syms.get(sym) or {}).get("atr_h1")
            if not isinstance(atr, (int, float)) or atr <= 0:
                for z in item.get("reversal_zones") or []:
                    atr = ((z.get("outcome") or {}).get("atr_h1"))
                    if isinstance(atr, (int, float)) and atr > 0:
                        break
            if not isinstance(atr, (int, float)) or atr <= 0:
                continue
            spec = SPECS.get(sym)
            if spec is None:
                continue
            lows = window["low"].to_numpy()
            highs = window["high"].to_numpy()
            closes = window["close"].to_numpy()
            opens = window["open"].to_numpy()
            times = window.index.to_list()
            for zi, z in enumerate(item.get("reversal_zones") or []):
                level = z.get("level")
                direction = z.get("direction_after_touch")
                if direction not in ("up", "down") or not isinstance(level, (int, float)) or level <= 0:
                    continue
                hits = [i for i in range(len(window)) if lows[i] <= level <= highs[i]]
                if not hits:
                    continue
                i0 = hits[0]
                entry_time = times[i0]
                cost = _cost_price(sym, spec, bars, entry_time)
                zones.append({
                    "record_id": rec.get("id"), "snapshot_at": rec.get("snapshot_at"),
                    "sym": sym, "basis": z.get("basis", ""),
                    "source_tf": z.get("_source_tf") or (
                        "m15" if str(z.get("basis", "")).startswith("mtf.m15") else "h1"),
                    "level": float(level), "direction": direction,
                    "kind": "long" if direction == "up" else "short",
                    "atr": float(atr), "entry_i": i0, "entry_time": entry_time,
                    "times": times, "highs": highs, "lows": lows,
                    "opens": opens, "closes": closes, "cost": float(cost),
                    "zone_index": zi,
                })
    return zones


def simulate_trade(z: dict, sl_atr: float, tp_atr: float,
                   entry_mode: str = "touch", confirm_bars: int = 3,
                   break_band_atr: float = 0.5, break_bars: int = 6) -> dict | None:
    """Одна зона при заданных SL/TP. Возвращает None если сетап не состоялся."""
    level, atr, cost = z["level"], z["atr"], z["cost"]
    long = z["kind"] == "long"
    times, highs, lows = z["times"], z["highs"], z["lows"]
    opens, closes = z["opens"], z["closes"]
    touch_i = z["entry_i"]
    entry_i = None
    if entry_mode == "touch":
        entry_i = touch_i
        entry_price = level
        stop = level - sl_atr * atr if long else level + sl_atr * atr
        risk = sl_atr * atr
        target = level + tp_atr * atr if long else level - tp_atr * atr
    elif entry_mode == "confirm":
        last_j = min(touch_i + confirm_bars - 1, len(times) - 2)
        j = None
        for k in range(touch_i, last_j + 1):
            if (long and float(closes[k]) > level) or (
                    not long and float(closes[k]) < level):
                j = k
                break
        if j is None:
            return None
        entry_i = j + 1
        entry_price = float(opens[entry_i])
        stop = level - sl_atr * atr if long else level + sl_atr * atr
        risk = (entry_price - stop) if long else (stop - entry_price)
        target = level + tp_atr * atr if long else level - tp_atr * atr
    elif entry_mode == "break":
        # Пробой: зона «снизу» (long-реакция) пробита закрытием НИЖЕ level-band
        # -> шорт; зона «сверху» пробита закрытием ВЫШЕ level+band -> лонг.
        band = break_band_atr * atr
        last_j = min(touch_i + break_bars - 1, len(times) - 2)
        j = None
        for k in range(touch_i, last_j + 1):
            if long and float(closes[k]) < level - band:
                j = k
                break
            if not long and float(closes[k]) > level + band:
                j = k
                break
        if j is None:
            return None
        entry_i = j + 1
        if entry_i >= len(times):
            return None
        entry_price = float(opens[entry_i])
        # после пробоя торгуем в сторону пробоя
        br_long = not long
        stop = entry_price + sl_atr * atr if not br_long else entry_price - sl_atr * atr
        risk = sl_atr * atr
        target = entry_price - tp_atr * atr if not br_long else entry_price + tp_atr * atr
        long = br_long
    else:
        raise ValueError(entry_mode)
    exit_price = None
    exit_time = times[-1] + timedelta(hours=1)
    reason = "timeout"
    for j in range(entry_i, len(times)):
        hi, lo = float(highs[j]), float(lows[j])
        if long:
            stop_hit = lo <= stop
            tp_hit = hi >= target
        else:
            stop_hit = hi >= stop
            tp_hit = lo <= target
        if stop_hit:
            exit_price, exit_time, reason = stop, times[j] + timedelta(hours=1), "stop"
            break
        if tp_hit:
            exit_price, exit_time, reason = target, times[j] + timedelta(hours=1), "target"
            break
    if exit_price is None:
        exit_price = float(closes[-1])
    gross = (exit_price - entry_price) if long else (entry_price - exit_price)
    r = (gross - cost) / risk
    return {
        "sym": z["sym"], "basis": z["basis"], "source_tf": z["source_tf"],
        "kind": "long" if long else "short",
        "entry_time": times[entry_i], "exit_time": exit_time,
        "reason": reason, "r": round(r, 4),
        "gross_r": round(gross / risk, 4), "cost_r": round(cost / risk, 4),
        "level": level, "entry_price": entry_price, "atr": atr,
        "record_id": z["record_id"],
    }


def select_portfolio(trades: list[dict | None]) -> list[dict]:
    """Один открытый слот на инструмент."""
    by_sym: dict[str, list[dict]] = {}
    for tr in trades:
        if tr is None:
            continue
        by_sym.setdefault(tr["sym"], []).append(tr)
    out = []
    for sym, rows in by_sym.items():
        rows.sort(key=lambda x: (x["entry_time"], x["record_id"] or "", x["level"]))
        busy_until = None
        for tr in rows:
            if busy_until is not None and tr["entry_time"] < busy_until:
                continue
            out.append(tr)
            busy_until = tr["exit_time"]
    return out


def metrics(trades: list[dict]) -> dict:
    if not trades:
        return {"n": 0, "expectancy_r": None, "total_r": 0.0,
                "winrate": None, "profit_factor": None, "max_dd_r": None,
                "t_stat": None}
    rs = [t["r"] for t in trades]
    n = len(rs)
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]
    total = sum(rs)
    mean = total / n
    eq = peak = dd = 0.0
    for r in rs:
        eq += r
        peak = max(peak, eq)
        dd = min(dd, eq - peak)
    var = sum((r - mean) ** 2 for r in rs) / n
    std = var ** 0.5
    gross_win = sum(wins)
    gross_loss = -sum(losses)
    by_tf = {}
    for tf in ("h1", "m15"):
        subset = [t for t in trades if t.get("source_tf") == tf]
        if subset:
            by_tf[tf] = {"n": len(subset), "expectancy_r": round(sum(t["r"] for t in subset) / len(subset), 4)}
    return {
        "n": n, "expectancy_r": round(mean, 4), "total_r": round(total, 2),
        "winrate": round(len(wins) / n, 3),
        "profit_factor": round(gross_win / gross_loss, 3) if gross_loss > 0 else None,
        "max_dd_r": round(dd, 2),
        "t_stat": round(mean / (std / n ** 0.5), 2) if std > 0 else None,
        "by_source_tf": by_tf,
    }


def run_grid(zones: list[dict], sl_list: list[float], tp_list: list[float],
             split_frac: float = 0.6, portfolio: bool = True,
             entry_mode: str = "touch", confirm_bars: int = 3,
             break_band_atr: float = 0.5, break_bars: int = 6) -> dict:
    times = sorted(z["entry_time"] for z in zones)
    if times:
        lo, hi = times[0], times[-1]
        split_time = lo + (hi - lo) * split_frac
    else:
        split_time = datetime.now(timezone.utc)
    grid = []
    for sl in sl_list:
        for tp in tp_list:
            trades = [simulate_trade(z, sl, tp, entry_mode, confirm_bars,
                                     break_band_atr, break_bars) for z in zones]
            if portfolio:
                trades = select_portfolio(trades)
            else:
                trades = [t for t in trades if t is not None]
            train = [t for t in trades if t["entry_time"] < split_time]
            test = [t for t in trades if t["entry_time"] >= split_time]
            grid.append({"sl_atr": sl, "tp_atr": tp, "all": metrics(trades),
                         "train": metrics(train), "test": metrics(test)})
    return {"split_time": split_time.isoformat(), "entry_mode": entry_mode,
            "confirm_bars": confirm_bars, "break_band_atr": break_band_atr,
            "break_bars": break_bars, "grid": grid}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--journal", default=str(HERE / "var" / "replay_journal.json"))
    ap.add_argument("--out", default=str(HERE / "var" / "replay_pnl_report.json"))
    ap.add_argument("--sl", default="0.75,1.0,1.5")
    ap.add_argument("--tp", default="0.5,1.0,1.5,2.0,3.0")
    ap.add_argument("--split", type=float, default=0.6)
    ap.add_argument("--interval", choices=("1h", "15m"), default="1h")
    ap.add_argument("--entry", choices=("touch", "confirm", "break"), default="touch")
    ap.add_argument("--confirm-bars", type=int, default=3)
    ap.add_argument("--break-band", type=float, default=0.5)
    ap.add_argument("--break-bars", type=int, default=6)
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()
    journal = Path(args.journal)
    records = json.load(open(journal, encoding="utf-8")).get("records") or []
    step = timedelta(minutes=15) if args.interval == "15m" else timedelta(hours=1)
    bars = load_bars(records, args.interval, refresh=args.refresh)
    zones = extract_zones(journal, bars, step=step)
    print(f"зон с касанием: {len(zones)} из {len(records)} записей "
          f"(entry={args.entry}, interval={args.interval})", flush=True)
    sl_list = [float(x) for x in args.sl.split(",")]
    tp_list = [float(x) for x in args.tp.split(",")]
    result = run_grid(zones, sl_list, tp_list, split_frac=args.split,
                      entry_mode=args.entry, confirm_bars=args.confirm_bars,
                      break_band_atr=args.break_band, break_bars=args.break_bars)
    result["journal"] = str(journal)
    result["zones_total"] = len(zones)
    out_path = Path(args.out)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{'sl':>5} {'tp':>5} | {'n':>4} {'expR':>7} {'WR':>5} {'PF':>5} {'t':>5} | "
          f"{'nTr':>4} {'expTr':>7} | {'nTe':>4} {'expTe':>7} | H1 / M15")
    for row in result["grid"]:
        a, tr, te = row["all"], row["train"], row["test"]
        tf = a.get("by_source_tf", {})
        h1 = tf.get("h1", {}).get("expectancy_r")
        m15 = tf.get("m15", {}).get("expectancy_r")
        print(f"{row['sl_atr']:>5.2f} {row['tp_atr']:>5.2f} | "
              f"{a['n']:>4} {str(a['expectancy_r']):>7} {str(a['winrate']):>5} "
              f"{str(a['profit_factor']):>5} {str(a['t_stat']):>5} | "
              f"{tr['n']:>4} {str(tr['expectancy_r']):>7} | "
              f"{te['n']:>4} {str(te['expectancy_r']):>7} | {h1} / {m15}")
    print(f"отчёт: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
