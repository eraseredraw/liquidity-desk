"""Strategy intelligence for the paper-only trading core (Phase 2).

Этот модуль не вводит второй сигнальный движок. Он использует существующий
`strategy.analyze_symbol` / `strategy_signal.signal_from_features`, упаковывает
результат в неизменяемый paper-сигнал с версией/фингерпринтом параметров и даёт
честную диагностику/сравнение двух независимых paper-счетов.

Правила:
  - никаких заявлений о прибыльности; малая выборка => INSUFFICIENT_SAMPLE;
  - никакой автоматической правки лимитов риска и production-параметров;
  - режим рынка — только диагностический контекст, не вето и не сигнал;
  - реестр экспериментов append-only и не предназначен для настройки на HOLDOUT.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from liquidity_desk.core import costs
from liquidity_desk.core.signals_log import wilson
from liquidity_desk.core.symbols import SYMBOL_PARAMS
from liquidity_desk.trading.setups_backtest import bootstrap_ci
from liquidity_desk.trading.strategy_signal import signal_from_features

HERE = Path(__file__).resolve().parents[2]
EXPERIMENTS_FILE = Path(
    os.environ.get("LD_STRATEGY_EXPERIMENTS", str(HERE / "var" / "strategy_experiments.json"))
)
MIN_SAMPLE_TRADES = 30
MIN_REGIME_BARS = 60
SUPPORTED_STRATEGIES = ("single_entry", "lot_acceleration")
NOTE = ("Paper/diagnostics only. Оценочные издержки measured=false; это не независимая "
        "валидация и не заявление о прибыльности. F9/F9b остаются NO-GO.")


def params_fingerprint(params: dict | None) -> str:
    """Стабильный короткий отпечаток параметров стратегии (для воспроизводимости)."""
    if not isinstance(params, dict):
        return ""
    payload = json.dumps(params, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def strategy_version(strategy: str) -> str:
    from liquidity_desk.trading.paper_engine import STRATEGY_VERSIONS
    return STRATEGY_VERSIONS.get(str(strategy).strip().lower(), "unknown")


# ── Market regime (diagnostic only; never a trading signal) ─────────────────

def _valid_bars(bars) -> list[dict] | None:
    if not isinstance(bars, list) or len(bars) < MIN_REGIME_BARS:
        return None
    clean = []
    prev_time = None
    for bar in bars:
        if not isinstance(bar, dict):
            return None
        try:
            t = float(bar["time"])
            values = [float(bar[key]) for key in ("open", "high", "low", "close")]
        except (KeyError, TypeError, ValueError, OverflowError):
            return None
        if not all(math.isfinite(v) for v in [t] + values) or any(v <= 0 for v in values):
            return None
        open_, high, low, close = values
        if low > high or low > min(open_, close) or high < max(open_, close):
            return None
        if prev_time is not None and t <= prev_time:
            return None
        prev_time = t
        clean.append({"time": t, "open": open_, "high": high, "low": low, "close": close})
    return clean


def _ema_series(values: list[float], period: int) -> list[float]:
    if period <= 0 or len(values) < period:
        return []
    alpha = 2.0 / (period + 1.0)
    seed = sum(values[:period]) / period
    out = [seed]
    for value in values[period:]:
        out.append(out[-1] + alpha * (value - out[-1]))
    return out


def _atr_series(bars: list[dict], period: int) -> list[float]:
    if period <= 0 or len(bars) <= period:
        return []
    true_ranges = []
    for i in range(1, len(bars)):
        prev_close = bars[i - 1]["close"]
        bar = bars[i]
        true_ranges.append(max(bar["high"] - bar["low"],
                               abs(bar["high"] - prev_close),
                               abs(bar["low"] - prev_close)))
    if len(true_ranges) < period:
        return []
    seed = sum(true_ranges[:period]) / period
    out = [seed]
    for tr in true_ranges[period:]:
        out.append((out[-1] * (period - 1) + tr) / period)
    return out


def classify_regime(bars: list[dict], *, fast: int = 20, slow: int = 50,
                    atr_period: int = 14, volatile_mult: float = 2.0,
                    trend_margin: float = 0.0005) -> dict:
    """Classify closed H1 bars as trend_up/trend_down/range/volatile/unknown.

    This is context for diagnostics only: it does not approve, veto or size any
    order and does not replace `signal_from_features`.
    """
    clean = _valid_bars(bars)
    if clean is None:
        return {"regime": "unknown", "reason": "insufficient_or_invalid_bars",
                "bars": len(bars) if isinstance(bars, list) else 0,
                "diagnostic_only": True}
    closes = [b["close"] for b in clean]
    ema_fast = _ema_series(closes, fast)
    ema_slow = _ema_series(closes, slow)
    atrs = _atr_series(clean, atr_period)
    if not ema_fast or not ema_slow or not atrs:
        return {"regime": "unknown", "reason": "indicators_unavailable",
                "bars": len(clean), "diagnostic_only": True}
    fast_v = ema_fast[-1]
    slow_v = ema_slow[-1]
    atr_v = atrs[-1]
    last = closes[-1]
    median_atr = sorted(atrs)[len(atrs) // 2]
    atr_pct = atr_v / last
    volatility = "high" if median_atr > 0 and atr_v >= volatile_mult * median_atr else "normal"
    if volatility == "high":
        regime = "volatile"
    elif fast_v > slow_v and last > slow_v * (1.0 + trend_margin):
        regime = "trend_up"
    elif fast_v < slow_v and last < slow_v * (1.0 - trend_margin):
        regime = "trend_down"
    else:
        regime = "range"
    return {
        "regime": regime, "volatility": volatility,
        "ema_fast": round(fast_v, 6), "ema_slow": round(slow_v, 6),
        "atr": round(atr_v, 6), "atr_pct": round(atr_pct, 6),
        "last_close": round(last, 6), "bars": len(clean),
        "as_of": clean[-1]["time"], "diagnostic_only": True,
    }


# ── Existing signal engine → immutable paper signal ─────────────────────────

def build_signal(analysis: dict, *, symbol: str, strategy: str = "single_entry",
                 signal_id: str, bar_time: int, expires_at: int | None = None,
                 risk_pct: float | None = None,
                 setup_id: str | None = None,
                 regime: dict | None = None) -> dict | None:
    """Convert an existing `analyze_symbol` result into a paper signal snapshot.

    Returns None for WAIT/NO TRADE (neutral/disabled, non-tradable, invalid or
    inconsistent geometry). Does not invent prices: entry is `last_price`, while
    SL/TP are recomputed with the same canonical `signal_from_features` call and
    must match the analysis signal. The caller must still pass the signal
    through `paper_engine.process_signal` (quality gate + Risk Engine).
    """
    strategy = str(strategy).strip().lower()
    if strategy not in SUPPORTED_STRATEGIES:
        return None
    if not isinstance(analysis, dict) or not isinstance(signal_id, str) or not signal_id:
        return None
    sym = str(symbol).strip().upper()
    if str(analysis.get("symbol") or "").upper() != sym:
        return None
    if analysis.get("tradable") is not True:
        return None
    direction = analysis.get("signal")
    if direction not in ("buy", "sell"):
        return None
    params = analysis.get("params")
    if not isinstance(params, dict) or not params:
        return None
    try:
        last = float(analysis["last_price"])
        ema200 = float(analysis["h1_ema200"])
        liq_buy = analysis.get("liquidity_pool_below")
        liq_sell = analysis.get("liquidity_pool_above")
        nearest_below = analysis.get("nearest_support")
        nearest_above = analysis.get("nearest_resistance")
        bar_ts = float(bar_time)
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if not (math.isfinite(last) and last > 0 and math.isfinite(ema200)
            and math.isfinite(bar_ts) and bar_ts > 0):
        return None
    computed = signal_from_features(
        last, ema200, analysis.get("trend_h4"), analysis.get("trend_d1"),
        liq_buy, liq_sell, nearest_below, nearest_above, params,
        w1_trend=analysis.get("trend_w1"),
    )
    if computed.get("signal") != direction:
        return None
    stop, target = computed.get("sl"), computed.get("tp")
    try:
        stop, target = float(stop), float(target)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) and v > 0 for v in (stop, target)):
        return None
    if direction == "buy" and not (stop < last < target):
        return None
    if direction == "sell" and not (target < last < stop):
        return None
    expires = float(bar_ts + 7200 if expires_at is None else expires_at)
    if not math.isfinite(expires) or expires <= bar_ts:
        return None
    setup = str(setup_id or "").strip() or str(signal_id)
    if not setup:
        return None
    risk = 0.5 if risk_pct is None else float(risk_pct)
    if not math.isfinite(risk) or risk <= 0:
        return None

    features = {
        key: analysis.get(key) for key in (
            "last_price", "signal", "tradable", "gate_mode",
            "trend_h1", "trend_h4", "trend_d1", "trend_w1",
            "h1_ema200", "h4_ema50", "liquidity_pool_below",
            "liquidity_pool_above", "nearest_support", "nearest_resistance",
            "atr_h1", "rsi_h1", "volume_z_d1", "confluence",
        )
    }
    snapshot = {
        "signal_id": signal_id,
        "setup_id": setup,
        "strategy": strategy,
        "strategy_version": strategy_version(strategy),
        "symbol": sym,
        "side": direction,
        "entry": round(last, 8),
        "stop": round(stop, 8),
        "tp": round(target, 8),
        "risk_pct": risk,
        "bar_time": int(bar_ts),
        "expires_at": int(expires),
        "source": "strategy.analyze_symbol+strategy_signal",
        "params_fingerprint": params_fingerprint(params),
        "params": copy.deepcopy(params),
        "features": copy.deepcopy(features),
        "regime": copy.deepcopy(regime) if isinstance(regime, dict) else None,
        "hypothesis": (f"{strategy}: {direction} {sym} по закрытому сигналу "
                       f"({params_fingerprint(params)})"),
    }
    return json.loads(json.dumps(snapshot, ensure_ascii=False, sort_keys=True))


# ── Paper diagnostics & comparison ──────────────────────────────────────────

def _epoch(value) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(float(value)) else None
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def _profit_factor(values: list[float]) -> float | None:
    wins = sum(v for v in values if v > 0)
    losses = -sum(v for v in values if v < 0)
    if losses <= 0:
        return None
    return round(wins / losses, 3)


def account_diagnostics(snapshot: dict, *, min_trades: int = MIN_SAMPLE_TRADES,
                        n_boot: int = 1000,
                        window: tuple[float, float] | None = None) -> dict:
    """Honest paper-only statistics for one account snapshot.

    `window` (closed_at epoch bounds, inclusive) restricts closed trades to an
    identical time window for comparison; open orders/signals remain reported.
    """
    if not isinstance(snapshot, dict):
        raise ValueError("snapshot must be a dict")
    orders = snapshot.get("orders") or []
    closed_all = [o for o in orders if isinstance(o, dict) and o.get("status") == "closed"]
    closed = closed_all
    if window is not None:
        start, end = float(window[0]), float(window[1])
        closed = []
        for order in closed_all:
            ts = _epoch(order.get("closed_at"))
            if ts is not None and start <= ts <= end:
                closed.append(order)
    closed_r = [float(o["closed_r"]) for o in closed if isinstance(o.get("closed_r"), (int, float))]
    gross_r = [float(o["gross_r"]) for o in closed if isinstance(o.get("gross_r"), (int, float))]
    n = len(closed_r)
    wins = sum(1 for v in closed_r if v > 0)
    losses = n - wins
    win_values = [v for v in closed_r if v > 0]
    loss_values = [v for v in closed_r if v <= 0]
    gross_usd = sum(float(o["gross_pnl_usd"]) for o in closed
                    if isinstance(o.get("gross_pnl_usd"), (int, float)))
    cost_usd = sum(float(o["cost_money"]) for o in closed
                   if isinstance(o.get("cost_money"), (int, float)))
    net_usd = sum(float(o["pnl_usd"]) for o in closed
                  if isinstance(o.get("pnl_usd"), (int, float)))
    signals = (snapshot.get("stats") or {}).get("signals") or {}
    boot = bootstrap_ci(closed_r, n_boot=n_boot) if closed_r else {
        "mean": None, "low": None, "high": None, "n_boot": 0}
    wilson_ci = wilson(wins, n) if n else None
    if n == 0:
        verdict = "NO_TRADES"
    elif n < min_trades:
        verdict = "INSUFFICIENT_SAMPLE"
    elif boot["low"] is not None and boot["low"] > 0:
        verdict = "CANDIDATE_EDGE_PAPER_ONLY_NOT_INDEPENDENTLY_VALIDATED"
    else:
        verdict = "NO_EDGE_PROVEN_PAPER_ONLY"
    cost_r_values = [float(o["cost_r"]) for o in closed
                     if isinstance(o.get("cost_r"), (int, float))]
    avg_gross_r = sum(gross_r) / len(gross_r) if gross_r else None
    avg_cost_r = sum(cost_r_values) / len(cost_r_values) if cost_r_values else None
    breakeven_cost = (round(avg_gross_r, 4) if avg_gross_r is not None
                      else None)
    scenario_report = costs.expectancy_under_scenarios(closed)
    stress_2x = (scenario_report["pessimistic"]["expectancy_r"] if n
                 else None)
    sources = sorted({str(o.get("costs_source")) for o in closed if o.get("costs_source")})
    return {
        "account": snapshot.get("account"),
        "strategy": snapshot.get("strategy"),
        "strategy_version": snapshot.get("strategy_version"),
        "n": n,
        "n_all_closed": len(closed_all),
        "open": sum(1 for o in orders if isinstance(o, dict) and o.get("status") == "open"),
        "wins": wins, "losses": losses,
        "winrate_pct": round(100.0 * wins / n, 2) if n else None,
        "winrate_wilson_95_pct": ([round(wilson_ci[0] * 100, 2), round(wilson_ci[1] * 100, 2)]
                                  if wilson_ci else None),
        "avg_r": round(sum(closed_r) / n, 4) if n else None,
        "avg_gross_r": round(avg_gross_r, 4) if avg_gross_r is not None else None,
        "avg_cost_r": round(avg_cost_r, 4) if avg_cost_r is not None else None,
        "breakeven_cost_r": breakeven_cost,
        "stress_2x_cost_net_r": stress_2x,
        "cost_scenarios": scenario_report,
        "avg_r_bootstrap_95": ([boot["low"], boot["high"]] if closed_r else None),
        "net_r_sum": round(sum(closed_r), 4) if n else 0.0,
        "gross_r_sum": round(sum(gross_r), 4) if gross_r else 0.0,
        "avg_win_r": round(sum(win_values) / len(win_values), 4) if win_values else None,
        "avg_loss_r": round(sum(loss_values) / len(loss_values), 4) if loss_values else None,
        "profit_factor": _profit_factor(closed_r) if n else None,
        "gross_pnl_usd": round(gross_usd, 2),
        "cost_money_usd": round(cost_usd, 2),
        "net_pnl_usd": round(net_usd, 2),
        "costs_measured": any(bool(o.get("costs_measured")) for o in closed),
        "costs_sources": sources,
        "signals": dict(signals),
        "equity": snapshot.get("equity"),
        "cash": snapshot.get("cash"),
        "realized_r": snapshot.get("realized_r"),
        "sample_sufficient": n >= min_trades,
        "verdict": verdict,
        "note": NOTE,
    }


def compare_accounts(single_snapshot: dict | None = None,
                     lot_snapshot: dict | None = None, *,
                     min_trades: int = MIN_SAMPLE_TRADES,
                     n_boot: int = 1000) -> dict:
    """Side-by-side paper comparison on the identical overlapping time window."""
    import liquidity_desk.trading.paper_engine as paper_engine

    single_snapshot = single_snapshot if isinstance(single_snapshot, dict) \
        else paper_engine.snapshot("single_entry")
    lot_snapshot = lot_snapshot if isinstance(lot_snapshot, dict) \
        else paper_engine.snapshot("lot_acceleration")

    def _closed_times(snap):
        out = []
        for o in snap.get("orders") or []:
            if isinstance(o, dict) and o.get("status") == "closed":
                ts = _epoch(o.get("closed_at"))
                if ts is not None:
                    out.append(ts)
        return out

    single_times = _closed_times(single_snapshot)
    lot_times = _closed_times(lot_snapshot)
    window = None
    if single_times and lot_times:
        start = max(min(single_times), min(lot_times))
        end = min(max(single_times), max(lot_times))
        if start <= end:
            window = (start, end)
    single_diag = account_diagnostics(single_snapshot, min_trades=min_trades,
                                      n_boot=n_boot, window=window)
    lot_diag = account_diagnostics(lot_snapshot, min_trades=min_trades,
                                   n_boot=n_boot, window=window)

    def _symbols(snapshot, diag_window):
        out = set()
        for o in snapshot.get("orders") or []:
            if not isinstance(o, dict) or o.get("status") != "closed":
                continue
            if diag_window is not None:
                ts = _epoch(o.get("closed_at"))
                if ts is None or not (diag_window[0] <= ts <= diag_window[1]):
                    continue
            out.add(str(o.get("symbol") or ""))
        return sorted(out)

    symbols_single = _symbols(single_snapshot, window)
    symbols_lot = _symbols(lot_snapshot, window)
    same_symbols = bool(window) and symbols_single == symbols_lot
    enough = (window is not None and single_diag["sample_sufficient"]
              and lot_diag["sample_sufficient"])
    verdict = ("PAPER_ONLY_COMPARISON_NO_PROFITABILITY_CLAIM" if enough
               else "INSUFFICIENT_DATA")
    leader = None
    if enough and single_diag["avg_r"] is not None and lot_diag["avg_r"] is not None:
        if single_diag["avg_r"] != lot_diag["avg_r"]:
            leader = ("single_entry" if single_diag["avg_r"] > lot_diag["avg_r"]
                      else "lot_acceleration")
    return {
        "strategies": {"single_entry": single_diag, "lot_acceleration": lot_diag},
        "common_window": ({"start": window[0], "end": window[1]} if window else None),
        "same_symbols": same_symbols,
        "symbols": {"single_entry": symbols_single, "lot_acceleration": symbols_lot},
        "verdict": verdict,
        "leader_by_avg_r": leader,
        "note": ("Сравнение только по paper-счетам на общем пересекающемся окне закрытых "
                 "сделок; identical costs model=cost_r assumptions; не независимая "
                 "валидация и не заявление о прибыльности."),
    }


# ── Append-only experiment registry ─────────────────────────────────────────

def load_experiments(path: Path | None = None) -> list[dict]:
    path = Path(path) if path is not None else EXPERIMENTS_FILE
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"experiment registry is unreadable: {exc}") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("experiments"), list):
        raise ValueError("experiment registry has invalid schema")
    return copy.deepcopy(raw["experiments"])


def register_experiment(experiment_id: str, *, strategy: str, hypothesis: str,
                        params_fp: str = "", split: str = "paper",
                        path: Path | None = None) -> dict:
    """Append an immutable experiment record; same id+payload is idempotent."""
    eid = str(experiment_id or "").strip()
    strat = str(strategy or "").strip().lower()
    hyp = str(hypothesis or "").strip()
    split_name = str(split or "").strip()
    if not eid or not hyp:
        return {"ok": False, "reason": "experiment_id и hypothesis обязательны"}
    if strat not in SUPPORTED_STRATEGIES:
        return {"ok": False, "reason": f"неизвестная стратегия: {strategies_hint()}"}
    if not split_name:
        return {"ok": False, "reason": "split обязателен"}
    if split_name.upper() == "HOLDOUT":
        return {"ok": False, "reason": "HOLDOUT sealed: настройка/регистрация тюнинга запрещена"}
    record = {
        "experiment_id": eid, "strategy": strat,
        "strategy_version": strategy_version(strat),
        "params_fingerprint": str(params_fp or ""), "hypothesis": hyp,
        "split": split_name, "status": "registered",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    path = Path(path) if path is not None else EXPERIMENTS_FILE
    try:
        rows = load_experiments(path)
    except ValueError as exc:
        return {"ok": False, "reason": str(exc)}
    for existing in rows:
        if existing.get("experiment_id") != eid:
            continue
        comparable = ("strategy", "strategy_version", "params_fingerprint",
                      "hypothesis", "split", "status")
        if all(existing.get(k) == record.get(k) for k in comparable):
            return {"ok": True, "duplicate": True, "experiment": existing}
        return {"ok": False, "reason": "experiment_id уже существует с другим содержимым"}
    rows.append(record)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".exp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"experiments": rows}, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError as exc:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return {"ok": False, "reason": f"registry write failed: {exc}"}
    return {"ok": True, "duplicate": False, "experiment": record}


def strategies_hint() -> str:
    return ", ".join(SUPPORTED_STRATEGIES)


def default_params_fingerprint(symbol: str, strategy: str = "single_entry") -> str:
    params = SYMBOL_PARAMS.get(str(symbol).upper())
    if strategy == "lot_acceleration":
        return params_fingerprint({"symbol": symbol.upper(), "params": params,
                                   "mode": "lot_acceleration_manual"})
    return params_fingerprint(params) if params else ""
