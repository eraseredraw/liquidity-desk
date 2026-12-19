"""setups_backtest.py — event-driven бэктест сетапов (F4, E2).

Принципы:
  - те же функции, что в лайве: ``setups.reversal_setup`` / ``setups.breakout_setup``;
  - только закрытые бары: окно ``df.iloc[:i+1]``, swing подтверждается через k
    баров; вход — open следующего бара (без lookahead);
  - gross и net раздельно: ``costs.net_r`` вычитает спред/комиссию/своп, а
    ``gross_r`` остаётся исходным. Основание для GO — только net;
  - консервативный выход: если SL и TP попали в один бар, первым считается SL;
  - валидация: 70/30 split, walk-forward 12м train / 3м test (шаг 3м),
    Wilson CI, bootstrap CI, kill-критерии, Buy & Hold, Holm-поправка на
    множественное тестирование.

Модуль не делает сетевых вызовов, кроме CLI ``main()``.
"""
from __future__ import annotations

import json
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

import liquidity_desk.core.costs as costs
import liquidity_desk.trading.setups as setups
from liquidity_desk.core.signals_log import wilson

HERE = Path(__file__).resolve().parents[2]
REPORT_PATH = HERE / "reports" / "setups_backtest_report.json"

DEFAULTS = {
    "min_bars": 30,
    "hold_bars": 24,
    "bars_per_day": 24,
    "train_months": 12,
    "test_months": 3,
    "min_closed_for_go": 10,
    "bootstrap_n": 1000,
    "bootstrap_seed": 42,
}


# ── симуляция выхода ────────────────────────────────────────────────────────
def simulate_exit(side: str, entry: float, sl: float, tp: float,
                  bars: list[dict], hold_bars: int) -> dict:
    """Пройти бары после входа; SL проверяется раньше TP (консервативно)."""
    n = min(int(hold_bars), len(bars)) if hold_bars else len(bars)
    for j in range(n):
        hi, lo = float(bars[j]["high"]), float(bars[j]["low"])
        if side == "long":
            if lo <= sl:
                return {"result": "loss", "exit_price": sl, "bars_held": j + 1}
            if hi >= tp:
                return {"result": "win", "exit_price": tp, "bars_held": j + 1}
        else:
            if hi >= sl:
                return {"result": "loss", "exit_price": sl, "bars_held": j + 1}
            if lo <= tp:
                return {"result": "win", "exit_price": tp, "bars_held": j + 1}
    if n == 0:
        return {"result": "flat", "exit_price": entry, "bars_held": 0}
    return {"result": "flat", "exit_price": float(bars[n - 1]["close"]),
            "bars_held": n}


def trade_record(symbol: str, setup: dict, entry: float, exit_info: dict,
                 entry_ts, bars_per_day: float = 24.0) -> dict:
    """Собрать сделку с раздельными gross_r / net_r."""
    side = setup["side"]
    sl, tp = float(setup["sl"]), float(setup["tp"])
    risk = abs(entry - sl)
    if risk <= 0:
        raise ValueError("нулевой риск сделки")
    exit_price = float(exit_info["exit_price"])
    gross_r = ((exit_price - entry) / risk if side == "long"
               else (entry - exit_price) / risk)
    days = float(exit_info.get("bars_held") or 0) / float(bars_per_day or 24.0)
    net = costs.net_r(gross_r, symbol, entry, sl, days=days)
    return {
        "symbol": symbol,
        "setup": setup.get("setup"),
        "side": side,
        "entry": entry,
        "sl": sl,
        "tp": tp,
        "entry_ts": pd.Timestamp(entry_ts).isoformat() if entry_ts is not None else None,
        "result": exit_info["result"],
        "bars_held": int(exit_info.get("bars_held") or 0),
        "days": round(days, 4),
        "gross_r": round(gross_r, 4),
        "cost_r": round(net["cost_r"], 4),
        "net_r": round(net["net_r"], 4),
        "measured": bool(net["measured"]),
        "cost_source": net["source"],
        "win": bool(net["net_r"] > 0),
    }


def _validate_geometry(side: str, entry: float, sl: float, tp: float) -> bool:
    if side == "long":
        return sl < entry < tp
    return tp < entry < sl


def _atr_period(kind: str, cfg: dict | None) -> int:
    c = cfg or {}
    nested = c.get(kind) or {}
    return int(nested.get("period_atr",
                          c.get("period_atr", setups.DEFAULTS[kind]["period_atr"])))


def run_event_backtest(df: pd.DataFrame, kind: str, symbol: str,
                       zone_provider, cfg: dict | None = None,
                       hold_bars: int | None = None,
                       bars_per_day: float | None = None,
                       exit_shape: dict | None = None) -> list[dict]:
    """Event-driven прогон одного сетапа на исторических барах.

    ``kind``: ``"reversal"`` (M5 df) или ``"breakout"`` (H1 df).
    ``zone_provider(ts) -> list[dict]`` — зоны, известные на момент ts.
    ``exit_shape`` (аддитивно, для F9b): ``{"stop_atr": 1.0,
    "target_atr": 3.0}`` переопределяет SL/TP от фактического входа
    следующим открытием; детектор входа и его формулы не меняются.
    """
    if kind not in ("reversal", "breakout"):
        raise ValueError("kind должен быть 'reversal' или 'breakout'")
    if df is None or len(df) < DEFAULTS["min_bars"] + 2:
        return []
    hold = int(hold_bars if hold_bars is not None else DEFAULTS["hold_bars"])
    bpd = float(bars_per_day if bars_per_day is not None
                else (24.0 if kind == "breakout" else 24.0 * 12))
    period = _atr_period(kind, cfg)
    atr_s = setups.atr_series(df, period)
    min_bars = int(DEFAULTS["min_bars"])
    trades: list[dict] = []
    busy_until = -1

    for i in range(min_bars, len(df) - 1):
        if i < busy_until:
            continue
        atr_i = atr_s.iloc[i]
        if pd.isna(atr_i) or float(atr_i) <= 0:
            continue
        ts = df.index[i]
        zones = zone_provider(ts) if callable(zone_provider) else (zone_provider or [])
        if not zones:
            continue
        window = df.iloc[: i + 1]
        setup = None
        for zone in zones:
            if kind == "reversal":
                setup = setups.reversal_setup(window, zone, cfg=cfg,
                                              atr_value=float(atr_i))
            else:
                row = df.iloc[i]
                bar = {"o": float(row["open"]), "h": float(row["high"]),
                       "l": float(row["low"]), "c": float(row["close"])}
                prev_close = float(df["close"].iloc[i - 1]) if i > 0 else None
                setup = setups.breakout_setup(bar, zone, float(atr_i), cfg=cfg,
                                              prev_close=prev_close)
            if setup:
                break
        if not setup:
            continue
        entry = float(df["open"].iloc[i + 1])
        if exit_shape is not None:
            stop_atr = float(exit_shape["stop_atr"])
            target_atr = float(exit_shape["target_atr"])
            if stop_atr <= 0 or target_atr <= 0:
                raise ValueError("exit_shape ATR multipliers must be positive")
            stop_dist = stop_atr * float(atr_i)
            target_dist = target_atr * float(atr_i)
            if setup["side"] == "long":
                sl = entry - stop_dist
                tp = entry + target_dist
            else:
                sl = entry + stop_dist
                tp = entry - target_dist
            setup = {**setup, "sl": sl, "tp": tp,
                     "rr": round(target_atr / stop_atr, 2)}
        if not _validate_geometry(setup["side"], entry, setup["sl"], setup["tp"]):
            continue
        future = df.iloc[i + 1: i + 1 + hold]
        bars = [{"high": float(r["high"]), "low": float(r["low"]),
                 "close": float(r["close"])} for _, r in future.iterrows()]
        exit_info = simulate_exit(setup["side"], entry, setup["sl"], setup["tp"],
                                  bars, hold)
        trades.append(trade_record(symbol, setup, entry, exit_info,
                                   entry_ts=df.index[i + 1], bars_per_day=bpd))
        busy_until = i + 1 + max(1, int(exit_info.get("bars_held") or 0))
    return trades


# ── метрики ─────────────────────────────────────────────────────────────────
def _net_values(items) -> list[float]:
    """Extract finite net-R values from trade dicts or plain numbers."""
    out: list[float] = []
    for item in items or []:
        value = item.get("net_r") if isinstance(item, dict) else item
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            out.append(float(value))
    return out


def profit_factor(trades_or_values) -> float | None:
    """Gross net-R profit / gross net-R loss (None when no losses)."""
    vals = _net_values(trades_or_values)
    if not vals:
        return None
    gross_profit = sum(v for v in vals if v > 0)
    gross_loss = abs(sum(v for v in vals if v < 0))
    if gross_loss <= 0:
        return None
    return round(gross_profit / gross_loss, 3)


def required_win_rate(trades_or_values) -> float | None:
    """Break-even WR (%) from realised avg win / avg loss in net R."""
    vals = _net_values(trades_or_values)
    if not vals:
        return None
    wins = [v for v in vals if v > 0]
    losses = [-v for v in vals if v < 0]
    if not wins and not losses:
        return None
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = sum(losses) / len(losses) if losses else 0.0
    denom = avg_win + avg_loss
    if denom <= 0:
        return None
    return round(avg_loss / denom * 100, 1)


def summarize(trades: list[dict]) -> dict:
    closed = [t for t in trades if t.get("result") in ("win", "loss")]
    n = len(closed)
    wins = sum(1 for t in closed if t.get("net_r", 0) > 0)
    lo, hi = wilson(wins, n)
    gross = [float(t["gross_r"]) for t in closed if "gross_r" in t]
    net = [float(t["net_r"]) for t in closed if "net_r" in t]
    win_rs = [v for v in net if v > 0]
    loss_rs = [v for v in net if v < 0]
    equity = peak = max_dd = 0.0
    for t in sorted(closed, key=lambda x: str(x.get("entry_ts") or "")):
        equity += float(t["net_r"])
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)
    measured = all(bool(t.get("measured")) for t in closed) if closed else False
    cost_source = closed[0].get("cost_source") if closed else None
    return {
        "trades_total": len(trades),
        "n_closed": n,
        "wins_net": wins,
        "winrate_net": round(wins / n * 100, 1) if n else None,
        "ci_low": round(lo * 100, 1),
        "ci_high": round(hi * 100, 1),
        "gross_exp": round(sum(gross) / len(gross), 4) if gross else None,
        "net_exp": round(sum(net) / len(net), 4) if net else None,
        "gross_total": round(sum(gross), 3) if gross else None,
        "net_total": round(sum(net), 3) if net else None,
        "avg_win_r": round(sum(win_rs) / len(win_rs), 4) if win_rs else None,
        "avg_loss_r": round(-sum(loss_rs) / len(loss_rs), 4) if loss_rs else None,
        "profit_factor": profit_factor(closed),
        "required_win_rate": required_win_rate(closed),
        "max_drawdown_r": round(max_dd, 3),
        "measured": measured,
        "cost_source": cost_source,
        "costs_source": cost_source,
        "costs_measured": measured,
    }


def bootstrap_ci(values: list[float], n_boot: int | None = None,
                 seed: int | None = None, alpha: float = 0.05) -> dict:
    vals = [float(v) for v in values]
    if not vals:
        return {"mean": None, "low": None, "high": None, "n_boot": 0}
    nb = int(n_boot if n_boot is not None else DEFAULTS["bootstrap_n"])
    rng = random.Random(DEFAULTS["bootstrap_seed"] if seed is None else seed)
    m = len(vals)
    means = sorted(sum(vals[rng.randrange(m)] for _ in range(m)) / m
                   for _ in range(nb))
    lo_i = int(alpha / 2 * (nb - 1))
    hi_i = int((1 - alpha / 2) * (nb - 1))
    return {"mean": round(sum(vals) / m, 4),
            "low": round(means[lo_i], 4), "high": round(means[hi_i], 4),
            "n_boot": nb}


def bootstrap_p_value(values: list[float], n_boot: int | None = None,
                      seed: int | None = None) -> float | None:
    """H0: среднее <= 0. Доля бутстрэп-средних <= 0 c +1 сглаживанием."""
    vals = [float(v) for v in values]
    if not vals:
        return None
    nb = int(n_boot if n_boot is not None else DEFAULTS["bootstrap_n"])
    rng = random.Random(DEFAULTS["bootstrap_seed"] if seed is None else seed)
    m = len(vals)
    hits = 0
    for _ in range(nb):
        mean = sum(vals[rng.randrange(m)] for _ in range(m)) / m
        if mean <= 0:
            hits += 1
    return round((hits + 1) / (nb + 1), 5)


def bootstrap_stats(trades: list[dict], n_boot: int | None = None,
                    seed: int | None = None) -> dict:
    """Bootstrap CI (default 1000) for net expectancy and win rate."""
    closed = [t for t in trades if t.get("result") in ("win", "loss")]
    nb = int(n_boot if n_boot is not None else DEFAULTS["bootstrap_n"])
    sd = int(DEFAULTS["bootstrap_seed"] if seed is None else seed)
    net = [float(t.get("net_r") or 0.0) for t in closed]
    win = [1.0 if v > 0 else 0.0 for v in net]
    exp = bootstrap_ci(net, n_boot=nb, seed=sd)
    wr = bootstrap_ci(win, n_boot=nb, seed=sd)
    return {
        "n_boot": nb,
        "seed": sd,
        "exp_r": exp,
        "winrate_pct": {
            "mean": round(wr["mean"] * 100, 2) if wr["mean"] is not None else None,
            "low": round(wr["low"] * 100, 2) if wr["low"] is not None else None,
            "high": round(wr["high"] * 100, 2) if wr["high"] is not None else None,
        },
    }


def split_70_30(trades: list[dict]) -> tuple[list[dict], list[dict]]:
    rows = sorted(trades, key=lambda t: str(t.get("entry_ts") or ""))
    if len(rows) < 2:
        return rows, []
    k = int(len(rows) * 0.7)
    k = max(1, min(len(rows) - 1, k))
    return rows[:k], rows[k:]


def walk_forward(trades: list[dict], train_months: int | None = None,
                 test_months: int | None = None) -> dict:
    """Rolling walk-forward: train 12м → test 3м, шаг 3м; тесты не пересекаются."""
    tm = int(train_months or DEFAULTS["train_months"])
    vm = int(test_months or DEFAULTS["test_months"])
    rows = sorted(trades, key=lambda t: str(t.get("entry_ts") or ""))
    if not rows:
        return {"windows": [], "oos_trades": [], "oos_summary": summarize([])}
    stamps = [pd.Timestamp(t["entry_ts"]) for t in rows]
    first, last = min(stamps), max(stamps)
    start = pd.Timestamp(year=first.year, month=first.month, day=1,
                         tz=first.tzinfo)
    end = last
    windows = []
    oos: list[dict] = []
    while start <= end:
        train_end = start + pd.DateOffset(months=tm)
        test_end = train_end + pd.DateOffset(months=vm)
        train = [t for t, ts in zip(rows, stamps) if start <= ts < train_end]
        test = [t for t, ts in zip(rows, stamps) if train_end <= ts < test_end]
        if train_end > end:
            break
        windows.append({
            "train_start": start.isoformat(),
            "train_end": train_end.isoformat(),
            "test_start": train_end.isoformat(),
            "test_end": test_end.isoformat(),
            "train_n": len(train),
            "test_n": len(test),
            "train_summary": summarize(train),
            "test_summary": summarize(test),
        })
        oos.extend(test)
        start = start + pd.DateOffset(months=vm)
    return {"windows": windows, "oos_trades": oos,
            "oos_summary": summarize(oos)}


def kill_criteria(summary: dict, min_trades: int | None = None,
                  min_net_exp: float = 0.0) -> dict:
    min_n = int(min_trades if min_trades is not None
                else DEFAULTS["min_closed_for_go"])
    reasons: list[str] = []
    warnings: list[str] = []
    n = int(summary.get("n_closed") or 0)
    exp = summary.get("net_exp")
    if n < min_n:
        reasons.append(f"мало закрытых сделок: {n} < {min_n}")
    if exp is None or float(exp) <= min_net_exp:
        reasons.append(f"net-ожидание не положительно: {exp}")
    ci_high = summary.get("ci_high")
    req_wr = summary.get("required_win_rate")
    wilson_kill = False
    if (isinstance(ci_high, (int, float)) and isinstance(req_wr, (int, float))
            and not isinstance(ci_high, bool) and not isinstance(req_wr, bool)):
        wilson_kill = float(ci_high) < float(req_wr)
        if wilson_kill:
            reasons.append(
                f"Wilson-верх WR {float(ci_high):.1f}% < required {float(req_wr):.1f}%")
    if summary.get("measured") is False:
        warnings.append("издержки — оценка (measured=false), не измерение")
    return {"killed": bool(reasons), "reasons": reasons, "warnings": warnings,
            "wilson_upper": ci_high, "required_win_rate": req_wr,
            "wilson_kill": wilson_kill}


def go_criteria(summary: dict, claim_wr70: bool = False,
                min_n: int = 20, min_net_exp: float = 0.3) -> dict:
    """F9 GO gate on HOLDOUT: exp>=+0.3R & n>=20; WR70 claim additionally
    needs n>=50 and Wilson-low>=60%."""
    n = int(summary.get("n_closed") or 0)
    exp = summary.get("net_exp")
    checks = {
        "n_ge_20": n >= min_n,
        "exp_ge_0_3": exp is not None and float(exp) >= min_net_exp,
    }
    reasons: list[str] = []
    if not checks["n_ge_20"]:
        reasons.append(f"n={n} < {min_n}")
    if not checks["exp_ge_0_3"]:
        reasons.append(f"net_exp={exp} < {min_net_exp}")
    if claim_wr70:
        wr = summary.get("winrate_net")
        low = summary.get("ci_low")
        checks["n_ge_50"] = n >= 50
        checks["wr_ge_70"] = wr is not None and float(wr) >= 70.0
        checks["wilson_low_ge_60"] = low is not None and float(low) >= 60.0
        if not checks["n_ge_50"]:
            reasons.append(f"n={n} < 50 for WR>=70% claim")
        if not checks["wr_ge_70"]:
            reasons.append(f"WR={wr}% < 70%")
        if not checks["wilson_low_ge_60"]:
            reasons.append(f"Wilson-низ={low}% < 60%")
    return {"go": all(checks.values()), "checks": checks, "reasons": reasons}


def buy_and_hold(df: pd.DataFrame) -> dict:
    if df is None or len(df) < 2:
        return {"return_pct": None, "max_drawdown_pct": None}
    closes = [float(x) for x in df["close"].tolist()]
    start, end = closes[0], closes[-1]
    peak = closes[0]
    max_dd = 0.0
    for c in closes:
        peak = max(peak, c)
        if peak > 0:
            max_dd = max(max_dd, (peak - c) / peak)
    return {
        "start_ts": pd.Timestamp(df.index[0]).isoformat(),
        "end_ts": pd.Timestamp(df.index[-1]).isoformat(),
        "start_close": round(start, 5),
        "end_close": round(end, 5),
        "return_pct": round((end / start - 1) * 100, 2) if start else None,
        "max_drawdown_pct": round(max_dd * 100, 2),
    }


# ── multiple testing ─────────────────────────────────────────────────────────
def holm_adjust(p_values: list[float], alpha: float = 0.05) -> dict:
    """Holm-Bonferroni: adjusted p и отклонение H0 с контролем FWER."""
    m = len(p_values)
    order = sorted(range(m), key=lambda i: p_values[i])
    adjusted = [0.0] * m
    rejected = [False] * m
    running = 0.0
    for rank, idx in enumerate(order):
        val = min(1.0, (m - rank) * float(p_values[idx]))
        running = max(running, val)
        adjusted[idx] = round(running, 5)
    for idx in range(m):
        rejected[idx] = adjusted[idx] <= alpha
    return {"alpha": alpha,
            "adjusted": adjusted,
            "rejected": rejected,
            "k_tests": m}


def bonferroni_adjust(p_values: list[float], alpha: float = 0.05) -> dict:
    """Bonferroni correction: p * m capped at 1."""
    m = len(p_values)
    if not m:
        return {"alpha": alpha, "adjusted": [], "rejected": [], "k_tests": 0}
    adjusted = [round(min(1.0, float(p) * m), 5) for p in p_values]
    return {"alpha": alpha, "adjusted": adjusted,
            "rejected": [a <= alpha for a in adjusted], "k_tests": m}


def bh_adjust(p_values: list[float], alpha: float = 0.05) -> dict:
    """Benjamini-Hochberg step-up FDR correction."""
    m = len(p_values)
    if not m:
        return {"alpha": alpha, "adjusted": [], "rejected": [], "k_tests": 0}
    order = sorted(range(m), key=lambda i: p_values[i])
    adjusted = [1.0] * m
    running = 1.0
    for rank in range(m - 1, -1, -1):
        idx = order[rank]
        val = min(1.0, float(p_values[idx]) * m / (rank + 1))
        running = min(running, val)
        adjusted[idx] = round(running, 5)
    return {"alpha": alpha, "adjusted": adjusted,
            "rejected": [a <= alpha for a in adjusted], "k_tests": m}


def multiple_testing(tests: dict[str, list[float]],
                     n_boot: int | None = None,
                     seed: int | None = None, alpha: float = 0.05) -> dict:
    names = list(tests)
    raw = [bootstrap_p_value(tests[n], n_boot=n_boot, seed=seed) for n in names]
    # пустой тест -> p=1.0 (не значим)
    raw_p = [1.0 if p is None else float(p) for p in raw]
    holm = holm_adjust(raw_p, alpha=alpha)
    rows = []
    for i, name in enumerate(names):
        rows.append({"name": name, "n": len(tests[name]),
                     "raw_p": round(raw_p[i], 5),
                     "adj_p": holm["adjusted"][i],
                     "rejected": holm["rejected"][i]})
    return {"k_tests": len(names), "alpha": alpha, "tests": rows}


# ── зоны из подтверждённых swing-уровней (без lookahead) ─────────────────────
def build_swing_zones(df: pd.DataFrame, k: int = 2,
                      warmup: int | None = None) -> dict:
    """ts -> зоны поддержки/сопротивления по подтверждённым swing.

    Swing в i становится известен только на баре i+k; до этого не попадает
    в карту. Возвращает dict: Timestamp -> [{"level", "side"}, ...].
    """
    if df is None or len(df) < 2 * k + 3:
        return {}
    highs = [float(x) for x in df["high"].tolist()]
    lows = [float(x) for x in df["low"].tolist()]
    sh, sl = setups._swings(highs, lows, k, len(df) - 1)
    events: dict[int, list[tuple[str, float]]] = {}
    for idx, val in sh:
        events.setdefault(idx + k, []).append(("short", val))
    for idx, val in sl:
        events.setdefault(idx + k, []).append(("long", val))
    start = int(warmup if warmup is not None else max(2 * k + 2, 14))
    last_high = last_low = None
    out: dict = {}
    for i in range(len(df)):
        for side, val in events.get(i, []):
            if side == "short":
                last_high = val
            else:
                last_low = val
        if i < start:
            continue
        zones = []
        if last_low is not None:
            zones.append({"level": last_low, "side": "long"})
        if last_high is not None:
            zones.append({"level": last_high, "side": "short"})
        if zones:
            out[df.index[i]] = zones
    return out


# ── отчёт по символу ─────────────────────────────────────────────────────────
def analyze_trades(trades: list[dict], df: pd.DataFrame | None = None) -> dict:
    """Полный набор метрик валидации для списка сделок."""
    summary = summarize(trades)
    closed = [t for t in trades if t.get("result") in ("win", "loss")]
    net_r = [float(t["net_r"]) for t in closed]
    train, test = split_70_30(trades)
    wf = walk_forward(trades)
    boot = bootstrap_ci(net_r)
    pval = bootstrap_p_value(net_r)
    kill = kill_criteria(summary)
    out = {
        "summary": summary,
        "ci_wilson": {"low": summary["ci_low"], "high": summary["ci_high"]},
        "bootstrap": boot,
        "p_value": pval,
        "kill": kill,
        "split_70_30": {"train": summarize(train), "test": summarize(test)},
        "walk_forward": {
            "windows": wf["windows"],
            "oos_summary": wf["oos_summary"],
        },
    }
    if df is not None:
        out["buy_and_hold"] = buy_and_hold(df)
    return out


def _fetch_for_backtest(yahoo: str, interval: str, range_: str) -> pd.DataFrame:
    """Сначала дешёвый прямой Yahoo, затем полный каскад провайдеров.

    Полный каскад на пустых ключах уходит в Kraken (пауза 1.2с/страница) и на
    10 символах × (H1 2y + M5 1mo) не укладывается в 300с. Данные те же —
    Yahoo, как и в UI-кэше (webui._candle_fetch).
    """
    import liquidity_desk.data.providers as providers
    try:
        df = providers.fetch(yahoo, interval, range_, prefer="yahoo")
        if df is not None and len(df) >= 2:
            return df
    except Exception:
        pass
    from liquidity_desk.trading.strategy import fetch_candles
    return fetch_candles(yahoo, interval, range_)


def main() -> int:
    """Прогон на живых данных (нужна сеть). Отчёт -> setups_backtest_report.json."""
    from liquidity_desk.trading.strategy import YAHOO_SYMBOLS

    symbols = list(YAHOO_SYMBOLS.items())
    if len(sys.argv) > 1:
        wanted = {s.upper() for s in sys.argv[1:]}
        symbols = [(n, y) for n, y in symbols if n in wanted]
    out = {"generated": datetime.now(timezone.utc).isoformat(),
           "costs": costs.load_costs().get("_meta"),
           "symbols": {}}
    for name, yahoo in symbols:
        entry: dict = {}
        try:
            h1 = _fetch_for_backtest(yahoo, "1h", "2y")
            if h1 is not None and len(h1) >= DEFAULTS["min_bars"] + 2:
                zones = build_swing_zones(h1, k=2)
                trades = run_event_backtest(
                    h1, "breakout", name,
                    zone_provider=lambda ts, z=zones: z.get(ts, []),
                    hold_bars=24, bars_per_day=24)
                entry["breakout_h1"] = analyze_trades(trades, h1)
                entry["breakout_h1"]["zone_count"] = len(zones)
            else:
                entry["breakout_h1"] = {"error": "недостаточно H1 баров"}
        except Exception as exc:
            entry["breakout_h1"] = {"error": str(exc)}
        try:
            m5 = _fetch_for_backtest(yahoo, "5m", "1mo")
            if m5 is not None and len(m5) >= DEFAULTS["min_bars"] + 2:
                zones5 = build_swing_zones(m5, k=2)
                trades5 = run_event_backtest(
                    m5, "reversal", name,
                    zone_provider=lambda ts, z=zones5: z.get(ts, []),
                    hold_bars=24, bars_per_day=24 * 12)
                entry["reversal_m5"] = analyze_trades(trades5, m5)
                entry["reversal_m5"]["zone_count"] = len(zones5)
            else:
                entry["reversal_m5"] = {"error": "недостаточно M5 баров"}
        except Exception as exc:
            entry["reversal_m5"] = {"error": str(exc)}
        out["symbols"][name] = entry

    # Holm по уже посчитанным p-value (повторный bootstrap не нужен)
    pvals = []
    labels = []
    for name, entry in out["symbols"].items():
        for kind in ("breakout_h1", "reversal_m5"):
            block = entry.get(kind) or {}
            if block.get("p_value") is not None:
                pvals.append(float(block["p_value"]))
                labels.append(f"{name}:{kind}")
    holm = holm_adjust(pvals) if pvals else {"alpha": 0.05, "adjusted": [],
                                             "rejected": [], "k_tests": 0}
    out["multiple_testing"] = {
        "holm": holm,
        "tests": [{"name": lbl, "raw_p": round(p, 5),
                   "adj_p": holm["adjusted"][i],
                   "rejected": holm["rejected"][i]}
                  for i, (lbl, p) in enumerate(zip(labels, pvals))],
    }
    REPORT_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=2),
                           encoding="utf-8")
    for name, entry in out["symbols"].items():
        for kind in ("breakout_h1", "reversal_m5"):
            block = entry.get(kind) or {}
            s = block.get("summary")
            if s:
                print(f"{name:8s} {kind:12s} n={s['n_closed']:3d} "
                      f"net_exp={s['net_exp']} net_total={s['net_total']} "
                      f"gross_exp={s['gross_exp']} killed={block['kill']['killed']}")
            else:
                print(f"{name:8s} {kind:12s} {block.get('error', 'n/a')}")
    print("Saved:", REPORT_PATH)
    return 0


if __name__ == "__main__":
    sys.exit(main())
