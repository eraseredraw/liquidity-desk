"""Offline L2 order-book and trade-flow analytics foundation.

No network, no exchange connector, no synthetic order book derived from candles.
The only inputs are user-supplied L2 snapshots / incremental updates / executed
trade prints (JSONL or in-memory event dicts). Every event carries its own
``exchange``, ``symbol``, ``asset_class`` and ``source`` attribution; streams
from different venues or instruments are never mixed.

Quality statuses follow the project specification:
VALID / STALE / DESYNCED / INCOMPLETE / UNAVAILABLE. Metrics are suppressed
(``None``) whenever status is not VALID. Nothing here creates signals, changes
risk limits or assumes mid price is an executable fill price.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ORDERBOOK_DIR = ROOT / "var" / "orderbook"
ENV_DATA = "LD_ORDERBOOK_DATA"
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_EVENTS = 200_000
MAX_LEVELS_PER_SNAPSHOT = 200
QUALITY_STATUSES = ("VALID", "STALE", "DESYNCED", "INCOMPLETE", "UNAVAILABLE")
EVENT_KINDS = ("snapshot", "delta", "trade")
DEFAULT_DEPTH_LEVELS = 5
DEFAULT_STALE_AFTER_S = 5.0
DISCLAIMER = (
    "Офлайн-анализ пользовательских L2-снимков и исполненных сделок. "
    "Не стакан в реальном времени, не симуляция из свечей, не прогноз и не сигнал."
)

DATA_REQUIREMENTS = {
    "depth_imbalance": "L2 snapshots with bid/ask price levels and quantities at each venue",
    "ofi": "Sequenced L2 snapshots or incremental updates with contiguous sequence numbers",
    "microprice": "Best bid/ask with quoted sizes from the same venue and timestamp",
    "liquidity_persistence": "Timestamped L2 snapshots long enough to observe level lifetimes",
    "cancellation_replenishment": "Sequenced L2 snapshots; exchange reason codes required to separate cancels from fills",
    "liquidity_migration": "Timestamped L2 snapshots with >= 2 depth levels per side",
    "liquidity_vacuum": "Timestamped L2 snapshots with sparse or concentrated price levels",
    "trade_flow": "Executed trade prints with price, size and aggressor side; book depth changes alone never prove execution",
    "venue_specific": {
        "crypto": "Per-exchange L2, optional OI, funding rate and spot/perpetual basis; never mix venues",
        "forex": "Single-broker OTC quotes only; tick volume is not centralized exchange volume",
        "indices_futures": "Contract specification, venue session calendar and roll dates",
    },
}

LIMITATIONS = (
    "No live feed and no order-book reconstruction from OHLCV candles.",
    "Mid price is a reference price, not a guaranteed execution price.",
    "Depth disappearance cannot be classified as cancel or fill without exchange reason codes.",
    "Persistence, vacuum and absorption fields are descriptive heuristics, not validated predictive signals.",
    "One venue and one instrument per dataset; cross-exchange aggregation is prohibited.",
)


def _quantile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    idx = (len(ordered) - 1) * q
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return ordered[lo]
    return ordered[lo] * (hi - idx) + ordered[hi] * (idx - lo)


def _num(value, *, positive: bool = False, non_negative: bool = False) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    v = float(value)
    if not math.isfinite(v):
        return None
    if positive and v <= 0:
        return None
    if non_negative and v < 0:
        return None
    return v


def _seq(value) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _meta(event: dict) -> dict:
    return {
        "exchange": str(event["exchange"]).strip(),
        "symbol": str(event["symbol"]).strip(),
        "asset_class": str(event["asset_class"]).strip(),
        "source": str(event.get("source") or "").strip(),
    }


def validate_event(event) -> tuple[dict | None, list[str]]:
    """Validate and normalize one event; never mutates the input."""
    if not isinstance(event, dict):
        return None, ["event_not_object"]
    errors: list[str] = []
    kind = event.get("kind")
    if kind not in EVENT_KINDS:
        return None, [f"unknown_kind:{kind!r}"]
    ts = _num(event.get("ts"), positive=True)
    if ts is None:
        errors.append("missing_or_invalid_ts")
    for key in ("exchange", "symbol", "asset_class"):
        val = event.get(key)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"missing_{key}")
    source = event.get("source")
    if source is not None and not isinstance(source, str):
        errors.append("invalid_source")
    out: dict = {"kind": kind, "ts": ts}
    if not errors:
        out.update(_meta(event))
    if errors:
        return None, errors

    if kind == "snapshot":
        seq = _seq(event.get("sequence"))
        if seq is None:
            errors.append("missing_or_invalid_sequence")
        out["sequence"] = seq
        sides = {}
        for side in ("bids", "asks"):
            raw = event.get(side)
            if not isinstance(raw, list) or not raw:
                errors.append(f"missing_or_empty_{side}")
                continue
            levels: dict[float, float] = {}
            for pair in raw[:MAX_LEVELS_PER_SNAPSHOT]:
                if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                    errors.append(f"bad_{side}_level")
                    continue
                price = _num(pair[0], positive=True)
                qty = _num(pair[1], positive=True)
                if price is None or qty is None:
                    errors.append(f"bad_{side}_level")
                    continue
                if price in levels:
                    errors.append(f"duplicate_{side}_price")
                    continue
                levels[price] = qty
            if len(raw) > MAX_LEVELS_PER_SNAPSHOT:
                errors.append("too_many_levels")
            sides[side] = levels
        if not errors:
            best_bid = max(sides["bids"])
            best_ask = min(sides["asks"])
            if best_bid >= best_ask:
                errors.append("crossed_or_locked_book")
        out.update(sides)
    elif kind == "delta":
        seq = _seq(event.get("sequence"))
        if seq is None:
            errors.append("missing_or_invalid_sequence")
        side = event.get("side")
        if side not in ("bid", "ask"):
            errors.append("invalid_delta_side")
        price = _num(event.get("price"), positive=True)
        qty = _num(event.get("size"), non_negative=True)
        if price is None or qty is None:
            errors.append("invalid_delta_price_or_size")
        out.update({"sequence": seq, "side": side, "price": price, "size": qty})
    else:  # trade
        price = _num(event.get("price"), positive=True)
        qty = _num(event.get("size"), positive=True)
        side = event.get("side")
        if price is None or qty is None:
            errors.append("invalid_trade_price_or_size")
        if side not in ("buy", "sell"):
            errors.append("invalid_trade_side")
        out.update({"price": price, "size": qty, "side": side})
    if errors:
        return None, sorted(set(errors))
    return out, []


def unavailable_result(reason: str) -> dict:
    """Honest empty result used when no local L2 dataset exists."""
    return {
        "status": "UNAVAILABLE",
        "usable": False,
        "metrics_suppressed": True,
        "reasons": [reason],
        "source": None,
        "event_counts": {},
        "metrics": None,
        "data_requirements": DATA_REQUIREMENTS,
        "limitations": list(LIMITATIONS),
        "disclaimer": DISCLAIMER,
        "read_only": True,
        "production_change_allowed": False,
    }


def safe_data_path(path: str | Path, *, must_exist: bool = False) -> Path:
    """Resolve a local dataset path restricted to var/orderbook."""
    candidate = Path(path).expanduser()
    base = ORDERBOOK_DIR.resolve()
    resolved = (candidate if candidate.is_absolute() else base / candidate).resolve()
    try:
        resolved.relative_to(base)
    except ValueError as exc:
        raise ValueError("orderbook path must stay inside var/orderbook") from exc
    if must_exist and not resolved.is_file():
        raise FileNotFoundError("orderbook dataset not found")
    return resolved


def configured_path() -> Path | None:
    """Path from LD_ORDERBOOK_DATA, restricted to var/orderbook."""
    raw = os.environ.get(ENV_DATA, "").strip()
    if not raw:
        return None
    return safe_data_path(raw)


def load_events(path: str | Path) -> list[dict]:
    """Load user-supplied JSONL / JSON events from a local file (no network)."""
    file_path = safe_data_path(path, must_exist=True)
    if file_path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("orderbook file exceeds size limit")
    text = file_path.read_text(encoding="utf-8")
    if file_path.suffix.lower() == ".json":
        data = json.loads(text)
        if isinstance(data, dict):
            return [data]
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
        raise ValueError("JSON dataset must be an object or array of objects")
    events = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        obj = json.loads(line)
        if isinstance(obj, dict):
            events.append(obj)
    return events


def append_event(event: dict, *, path: str | Path) -> dict:
    """Append one validated event to a local JSONL dataset (opt-in collector)."""
    norm, errors = validate_event(event)
    if errors:
        raise ValueError("invalid orderbook event: " + ", ".join(errors))
    file_path = safe_data_path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    with file_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, sort_keys=True, separators=(",", ":")) + "\n")
    return {"ok": True, "path": str(file_path), "kind": norm["kind"], "ts": norm["ts"]}


def _book_metrics(book: dict, depth: int) -> dict:
    bids = sorted(book["bids"].items(), reverse=True)
    asks = sorted(book["asks"].items())
    b = bids[:depth]
    a = asks[:depth]
    bid_qty = sum(qty for _, qty in b)
    ask_qty = sum(qty for _, qty in a)
    total = bid_qty + ask_qty
    best_bid = bids[0][0]
    best_ask = asks[0][0]
    mid = (best_bid + best_ask) / 2.0
    top_bid_qty = bids[0][1]
    top_ask_qty = asks[0][1]
    micro = (best_bid * top_ask_qty + best_ask * top_bid_qty) / (top_bid_qty + top_ask_qty)
    return {
        "best_bid": best_bid,
        "best_ask": best_ask,
        "spread": best_ask - best_bid,
        "spread_bps": (best_ask - best_bid) / mid * 1e4,
        "mid": mid,
        "microprice": micro,
        "microprice_minus_mid": micro - mid,
        "microprice_bias_bps": (micro - mid) / mid * 1e4,
        "bid_qty": bid_qty,
        "ask_qty": ask_qty,
        "imbalance": (bid_qty - ask_qty) / total if total > 0 else None,
        "levels_available": {"bid": len(b), "ask": len(a)},
    }


def _ofi_snapshot(old: dict, new: dict, depth: int) -> tuple[float, float]:
    """Best-level Cont-Kukanov-Stoikov OFI and signed top-N depth change."""
    ob, oa = old["bids"], old["asks"]
    nb, na = new["bids"], new["asks"]
    old_bid, old_bid_q = max(ob.items())
    new_bid, new_bid_q = max(nb.items())
    old_ask, old_ask_q = min(oa.items())
    new_ask, new_ask_q = min(na.items())
    bid_delta = (new_bid_q if new_bid >= old_bid else 0.0) - (old_bid_q if new_bid <= old_bid else 0.0)
    ask_delta = (new_ask_q if new_ask <= old_ask else 0.0) - (old_ask_q if new_ask >= old_ask else 0.0)
    ofi_l1 = bid_delta - ask_delta

    old_mid = (old_bid + old_ask) / 2.0
    new_mid = (new_bid + new_ask) / 2.0
    old_top_b = dict(sorted(ob.items(), reverse=True)[:depth])
    new_top_b = dict(sorted(nb.items(), reverse=True)[:depth])
    old_top_a = dict(sorted(oa.items())[:depth])
    new_top_a = dict(sorted(na.items())[:depth])
    bid_levels = sorted(set(old_top_b) | set(new_top_b),
                        key=lambda p: abs(p - new_mid))[:depth]
    ask_levels = sorted(set(old_top_a) | set(new_top_a),
                        key=lambda p: abs(p - new_mid))[:depth]
    ofi_multi = (sum(new_top_b.get(p, 0.0) - old_top_b.get(p, 0.0) for p in bid_levels)
                 - sum(new_top_a.get(p, 0.0) - old_top_a.get(p, 0.0) for p in ask_levels))
    return ofi_l1, ofi_multi


def _ofi_delta(old: dict, side: str, price: float, qty: float, depth: int) -> tuple[float, float]:
    """Signed best-level and top-N OFI for one incremental level update."""
    if qty == 0:
        return 0.0, 0.0
    signed = qty if side == "bid" else -qty
    top_bid = max(old["bids"])
    top_ask = min(old["asks"])
    top_b_prices = sorted(old["bids"], reverse=True)[:depth]
    top_a_prices = sorted(old["asks"])[:depth]
    on_level1 = price == (top_bid if side == "bid" else top_ask)
    in_topN = price in (top_b_prices if side == "bid" else top_a_prices)
    return (signed if on_level1 else 0.0), (signed if in_topN else 0.0)


def _centroid_bps(book: dict, side: str, depth: int) -> float | None:
    levels = sorted(book[side + "s"].items(), reverse=(side == "bid"))[:depth]
    mid = _book_metrics(book, 1)["mid"]
    qty = sum(q for _, q in levels)
    if qty <= 0:
        return None
    return sum(q * abs(p - mid) / mid * 1e4 for p, q in levels) / qty


def analyze_orderbook(events, *, depth_levels: int = DEFAULT_DEPTH_LEVELS,
                      stale_after_s: float = DEFAULT_STALE_AFTER_S,
                      now: float | None = None,
                      max_events: int = MAX_EVENTS,
                      large_level_quantile: float = 0.8,
                      vacuum_gap_bps: float = 10.0,
                      absorption_min_qty: float | None = None) -> dict:
    """Validate an event stream and compute descriptive L2 / trade-flow metrics."""
    if isinstance(depth_levels, bool) or not isinstance(depth_levels, int) or not 1 <= depth_levels <= 20:
        raise ValueError("depth_levels must be an int between 1 and 20")
    if _num(stale_after_s, positive=True) is None:
        raise ValueError("stale_after_s must be positive")
    if now is not None and _num(now, positive=True) is None:
        raise ValueError("now must be a positive epoch timestamp")
    if not 0.5 <= large_level_quantile <= 0.99:
        raise ValueError("large_level_quantile must be in [0.5, 0.99]")
    if _num(vacuum_gap_bps, positive=True) is None:
        raise ValueError("vacuum_gap_bps must be positive")

    if events is None:
        return unavailable_result("no_events")
    raw = list(events) if not isinstance(events, (list, tuple)) else events
    if not raw:
        return unavailable_result("no_events")
    if len(raw) > max_events:
        return {
            **unavailable_result("event_limit_exceeded"),
            "reasons": [f"event_limit_exceeded:{len(raw)}>{max_events}"],
        }

    normalized = []
    schema_errors: list[str] = []
    for item in raw:
        ev, errs = validate_event(item)
        if errs:
            schema_errors.extend(errs)
        else:
            normalized.append(ev)
    counts = {k: sum(1 for e in normalized if e["kind"] == k) for k in EVENT_KINDS}
    meta_keys = {tuple(e[k] for k in ("exchange", "symbol", "asset_class", "source"))
                 for e in normalized}
    if len(meta_keys) > 1:
        schema_errors.append("mixed_streams")
    reasons = sorted(set(schema_errors))
    if schema_errors:
        return {
            **unavailable_result("invalid_schema"),
            "status": "INCOMPLETE",
            "usable": False,
            "reasons": reasons[:20],
            "source": (dict(zip(("exchange", "symbol", "asset_class", "source"), next(iter(meta_keys))))
                       if len(meta_keys) == 1 else None),
            "event_counts": counts,
        }

    integrity_errors: list[str] = []
    stream = next(iter(meta_keys))
    book: dict | None = None
    prev_ts = -1.0
    prev_seq: int | None = None
    states: list[dict] = []
    trades: list[tuple[dict, int]] = []
    ofi_l1_values: list[float] = []
    ofi_multi_values: list[float] = []
    depth_added = [0.0, 0.0]
    depth_removed = [0.0, 0.0]
    for ev in normalized:
        ts = ev["ts"]
        if ts < prev_ts:
            integrity_errors.append("out_of_order_timestamp")
        prev_ts = ts
        if ev["kind"] == "trade":
            trades.append((ev, len(states)))
            continue
        seq = ev["sequence"]
        if ev["kind"] == "delta" and book is None:
            integrity_errors.append("delta_before_snapshot")
            continue
        if prev_seq is not None:
            if seq == prev_seq:
                integrity_errors.append("duplicate_sequence")
            elif seq < prev_seq:
                integrity_errors.append("out_of_order_sequence")
            elif seq > prev_seq + 1:
                integrity_errors.append("sequence_gap")
        prev_seq = seq

        if ev["kind"] == "snapshot":
            new_book = {"bids": dict(ev["bids"]), "asks": dict(ev["asks"]), "ts": ts, "sequence": seq}
            if book is not None:
                l1, multi = _ofi_snapshot(book, new_book, depth_levels)
                ofi_l1_values.append(l1)
                ofi_multi_values.append(multi)
            book = new_book
        else:
            side_key = ev["side"] + "s"
            new_qty = ev["size"]
            old_qty = book[side_key].get(ev["price"], 0.0)
            delta_qty = new_qty - old_qty
            l1, multi = _ofi_delta(book, ev["side"], ev["price"], delta_qty, depth_levels)
            ofi_l1_values.append(l1)
            ofi_multi_values.append(multi)
            if new_qty == 0:
                book[side_key].pop(ev["price"], None)
            else:
                book[side_key][ev["price"]] = new_qty

        if book is not None:
            if not book["bids"] or not book["asks"]:
                integrity_errors.append("empty_book")
            elif max(book["bids"]) >= min(book["asks"]):
                integrity_errors.append("crossed_or_locked_book")
            states.append({"bids": dict(book["bids"]), "asks": dict(book["asks"]),
                           "ts": ts, "sequence": seq})

    last_ts = normalized[-1]["ts"]
    if not states:
        integrity_errors.append("no_book_state")
    if now is not None and last_ts > now + 1.0:
        integrity_errors.append("future_timestamp")
    reasons = sorted(set(integrity_errors))
    status = "VALID"
    if reasons:
        status = "DESYNCED"
    if now is not None and last_ts < now - stale_after_s and status == "VALID":
        status = "STALE"
        reasons = ["stale_data"]
    if any(code in reasons for code in (
            "delta_before_snapshot", "crossed_or_locked_book", "empty_book",
            "no_book_state")):
        status = "INCOMPLETE"

    result = {
        "status": status,
        "usable": status == "VALID",
        "metrics_suppressed": status != "VALID",
        "reasons": reasons,
        "source": dict(zip(("exchange", "symbol", "asset_class", "source"), stream)),
        "event_counts": counts,
        "first_ts": normalized[0]["ts"],
        "last_ts": last_ts,
        "stale_after_s": stale_after_s,
        "staleness_evaluated": now is not None,
        "depth_levels": depth_levels,
        "metrics": None,
        "data_requirements": DATA_REQUIREMENTS,
        "limitations": list(LIMITATIONS),
        "disclaimer": DISCLAIMER,
        "read_only": True,
        "production_change_allowed": False,
    }
    if status != "VALID":
        return result

    # Depth imbalance at multiple depths + change over the observed window.
    imbalance_by_depth = {}
    for depth in sorted(set((1, 3, 5, 10, depth_levels))):
        m = _book_metrics(states[-1], depth)
        imbalance_by_depth[str(depth)] = {
            "bid_qty": m["bid_qty"],
            "ask_qty": m["ask_qty"],
            "imbalance": m["imbalance"],
            "levels_available": m["levels_available"],
        }
    series = [_book_metrics(st, depth_levels)["imbalance"] for st in states[-20:]]
    imbalance_change = series[-1] - series[0] if len(series) >= 2 else None

    # Cancellation / replenishment over consecutive reconstructed states.
    for previous, current in zip(states, states[1:]):
        for side in ("bids", "asks"):
            old_side, new_side = previous[side], current[side]
            for price, qty in new_side.items():
                delta = qty - old_side.get(price, 0.0)
                if delta > 0:
                    depth_added[0] += delta
                else:
                    depth_removed[0] += -delta
            for price, qty in old_side.items():
                if price not in new_side:
                    depth_removed[0] += qty
        elapsed = current["ts"] - previous["ts"]
        if elapsed > 0 and (depth_added[0] or depth_removed[0]):
            depth_added[1] += elapsed
            depth_removed[1] += elapsed
    add_rate = depth_added[0] / depth_added[1] if depth_added[1] > 0 else None
    remove_rate = depth_removed[0] / depth_removed[1] if depth_removed[1] > 0 else None

    # Liquidity persistence of large levels across snapshots.
    all_qtys = [q for st in states for side in ("bids", "asks") for q in st[side].values()]
    threshold = _quantile(all_qtys, large_level_quantile) if len(all_qtys) >= 5 else None
    tracked: dict[tuple[str, float], dict] = {}
    for idx, st in enumerate(states):
        mid = _book_metrics(st, 1)["mid"]
        for side in ("bid", "ask"):
            for price, qty in st[side + "s"].items():
                if threshold is None or qty < threshold:
                    continue
                key = (side, price)
                rec = tracked.setdefault(key, {"first_ts": st["ts"], "last_ts": st["ts"],
                                               "count": 0, "last_idx": idx, "mid_at_last": mid})
                rec["last_ts"] = st["ts"]
                rec["count"] += 1
                rec["last_idx"] = idx
                rec["mid_at_last"] = mid
    vanished_near_price = 0
    for (side, price), rec in tracked.items():
        next_idx = rec["last_idx"] + 1
        if next_idx >= len(states):
            continue
        if price not in states[next_idx][side + "s"]:
            mid = rec["mid_at_last"]
            if abs(price - mid) / mid * 100 <= 0.1:
                vanished_near_price += 1
    lifetimes = [rec["last_ts"] - rec["first_ts"] for rec in tracked.values()]
    persistence = {
        "threshold_qty": threshold,
        "large_level_count": len(tracked),
        "median_lifetime_s": statistics.median(lifetimes) if lifetimes else None,
        "persistent_levels_ge3_observations": sum(1 for r in tracked.values() if r["count"] >= 3),
        "vanished_near_price": vanished_near_price,
        "heuristic": True,
    }

    # Liquidity migration relative to mid.
    first_c = {"bid": _centroid_bps(states[0], "bid", depth_levels),
               "ask": _centroid_bps(states[0], "ask", depth_levels)}
    last_c = {"bid": _centroid_bps(states[-1], "bid", depth_levels),
              "ask": _centroid_bps(states[-1], "ask", depth_levels)}
    migration = {
        "first_bid_centroid_bps": first_c["bid"],
        "last_bid_centroid_bps": last_c["bid"],
        "bid_centroid_shift_bps": (last_c["bid"] - first_c["bid"]
                                   if first_c["bid"] is not None and last_c["bid"] is not None else None),
        "first_ask_centroid_bps": first_c["ask"],
        "last_ask_centroid_bps": last_c["ask"],
        "ask_centroid_shift_bps": (last_c["ask"] - first_c["ask"]
                                   if first_c["ask"] is not None and last_c["ask"] is not None else None),
    }

    # Liquidity vacuum in the last reconstructed book.
    last_mid = _book_metrics(states[-1], 1)["mid"]
    bid_levels = sorted(states[-1]["bids"], reverse=True)[:depth_levels]
    ask_levels = sorted(states[-1]["asks"])[:depth_levels]
    gaps = [abs(b - a) / last_mid * 1e4 for b, a in zip(bid_levels, ask_levels)]
    side_gaps = []
    for levels in (bid_levels, ask_levels):
        side_gaps.extend(abs(levels[i + 1] - levels[i]) / last_mid * 1e4
                         for i in range(len(levels) - 1))
    all_gaps = gaps + side_gaps
    qty_values = ([q for _, q in sorted(states[-1]["bids"].items(), reverse=True)[:depth_levels]]
                  + [q for _, q in sorted(states[-1]["asks"].items())[:depth_levels]])
    med_qty = statistics.median(qty_values) if qty_values else None
    thin_levels = sum(1 for q in qty_values if med_qty is not None and q < 0.25 * med_qty)
    vacuum = {
        "spread_gap_bps": gaps[0] if gaps else None,
        "max_level_gap_bps": max(all_gaps) if all_gaps else None,
        "median_top_level_qty": med_qty,
        "thin_level_count": thin_levels,
        "vacuum_flag": bool(all_gaps and max(all_gaps) >= vacuum_gap_bps),
        "heuristic": True,
    }

    trade_flow = None
    if trades:
        buy_qty = sum(t["size"] for t, _ in trades if t["side"] == "buy")
        sell_qty = sum(t["size"] for t, _ in trades if t["side"] == "sell")
        total_qty = buy_qty + sell_qty
        min_absorved = absorption_min_qty if absorption_min_qty is not None else (
            _quantile([t["size"] for t, _ in trades], 0.75) if len(trades) >= 4 else None)
        absorption = 0
        for idx, (t, next_state_idx) in enumerate(trades):
            if min_absorved is None or t["size"] < min_absorved:
                continue
            if next_state_idx >= len(states):
                continue
            # A buy market order consumes asks; a sell consumes bids. Absorption
            # is judged on the aggressed side's best level after the trade.
            side = "asks" if t["side"] == "buy" else "bids"
            st = states[next_state_idx]
            mid = _book_metrics(st, 1)["mid"]
            if abs(t["price"] - mid) / mid * 100 <= 0.1 and st[side]:
                best = min(st["asks"]) if side == "asks" else max(st["bids"])
                if st[side].get(best, 0.0) >= t["size"]:
                    absorption += 1
        trade_flow = {
            "buy_volume": buy_qty,
            "sell_volume": sell_qty,
            "delta": buy_qty - sell_qty,
            "aggressive_buy_ratio": buy_qty / total_qty if total_qty > 0 else None,
            "trade_count": len(trades),
            "absorption_candidates": absorption,
            "absorption_min_qty": min_absorved,
            "heuristic": True,
            "caveat": "Absorption is a heuristic; execution is never inferred from book deletion alone.",
        }

    result["metrics"] = {
        "top_of_book": _book_metrics(states[-1], 1),
        "depth_imbalance": {
            "by_depth": imbalance_by_depth,
            "series_latest": series,
            "imbalance_change_latest": imbalance_change,
        },
        "ofi": {
            "level1_latest": ofi_l1_values[-1] if ofi_l1_values else None,
            "level1_cumulative": sum(ofi_l1_values) if ofi_l1_values else None,
            "level1_mean": statistics.mean(ofi_l1_values) if ofi_l1_values else None,
            "multi_level_latest": ofi_multi_values[-1] if ofi_multi_values else None,
            "multi_level_cumulative": sum(ofi_multi_values) if ofi_multi_values else None,
            "observations": len(ofi_l1_values),
            "caveat": "multi_level is signed top-N depth change, not exchange-grade order attribution.",
        },
        "liquidity_persistence": persistence,
        "cancellation_replenishment": {
            "depth_added": depth_added[0],
            "depth_removed": depth_removed[0],
            "net_depth_change": depth_added[0] - depth_removed[0],
            "depth_added_per_s": add_rate,
            "depth_removed_per_s": remove_rate,
            "caveat": "Without exchange reason codes, cancels and fills cannot be separated.",
        },
        "liquidity_migration": migration,
        "liquidity_vacuum": vacuum,
        "trade_flow": trade_flow,
    }
    return result


def main(argv: list[str] | None = None) -> int:
    """Offline CLI: analyze a local JSONL L2 dataset and print JSON summary."""
    parser = argparse.ArgumentParser(description="Offline L2 order-book analytics (no network)")
    parser.add_argument("--file", required=True, help="JSONL file inside var/orderbook")
    parser.add_argument("--depth-levels", type=int, default=DEFAULT_DEPTH_LEVELS)
    parser.add_argument("--stale-after-s", type=float, default=DEFAULT_STALE_AFTER_S)
    parser.add_argument("--now", type=float, default=None, help="epoch seconds; default: wall clock")
    args = parser.parse_args(argv)
    events = load_events(args.file)
    result = analyze_orderbook(events, depth_levels=args.depth_levels,
                               stale_after_s=args.stale_after_s,
                               now=time.time() if args.now is None else args.now)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0
