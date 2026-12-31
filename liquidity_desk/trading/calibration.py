"""calibration.py — калибровка предикторов по закрытым H1-барам.

Считает только по уже зафиксированным до исхода полям архива:
  * Brier по трём классам сценария (up/down/sideways) против факта;
  * hit-rate направлений по корзинам conviction 1–5 с Wilson CI;
  * reliability-таблицу (заявленная вероятность → фактическая частота);
  * реакцию зон разворота против заявленной reaction_probability_pct;
  * событийный драйвер (ATR-расширение вокруг high-impact) отдельно от base.

Никаких новых порогов входа здесь нет: бакеты и MIN_SAMPLE — конвенция
отображения. Выборка меньше MIN_SAMPLE помечается low_data / «мало данных»,
а не выдаётся за вывод. Живой архив и walk-forward реплей читаются раздельно,
чтобы механический прогон не смешивался с живыми прогнозами.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path

from liquidity_desk.core.signals_log import wilson

MIN_SAMPLE = 10
SCENARIO_CLASSES = ("up", "down", "sideways")
UNIFORM_THREE_CLASS_BRIER = 2.0 / 9.0  # (1/3)^2*2 + (2/3)^2, делённое на 3 класса
_CONVICTION_BINS = ("1", "2", "3", "4", "5")

# Кэш разобранного реплея: файл 10–30 МБ, читать его на каждый запрос дорого.
_REPLAY_CACHE: dict = {}


def _num(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)))


def _pct(value: float | None, digits: int = 1) -> float | None:
    if value is None or not _num(value):
        return None
    return round(float(value) * 100.0, digits)


def _bucket(rows: list[dict]) -> dict:
    """Сводка бинарного исхода (hit/miss) с Wilson CI и флагом малой выборки."""
    n = len(rows)
    hits = sum(1 for r in rows if r.get("hit"))
    lo, hi = wilson(hits, n)
    return {
        "n": n,
        "hits": hits,
        "hit_rate_pct": round(hits / n * 100.0, 1) if n else None,
        "ci_low": round(lo * 100.0, 1) if n else None,
        "ci_high": round(hi * 100.0, 1) if n else None,
        "low_data": n < MIN_SAMPLE,
    }


def _brier(probabilities: dict, realized: str) -> float | None:
    keys = {"up": "up_pct", "down": "down_pct", "sideways": "sideways_pct"}
    if not isinstance(probabilities, dict) or realized not in keys:
        return None
    if not all(_num(probabilities.get(v)) for v in keys.values()):
        return None
    return sum((float(probabilities[keys[k]]) / 100.0 - (1.0 if k == realized else 0.0)) ** 2
               for k in SCENARIO_CLASSES) / 3.0


def _reliability_rows(pairs: list[tuple[float, int]]) -> list[dict]:
    """10%-корзины заявленной вероятности против фактической частоты.

    pairs: (declared probability 0..1, observed 0/1). Пустые корзины не
    выдумываются; n<MIN_SAMPLE помечается, чтобы таблица не читалась как вывод.
    """
    bins: dict[int, list[tuple[float, int]]] = {}
    for probability, observed in pairs:
        if not _num(probability):
            continue
        b = max(0, min(9, int(float(probability) * 10)))
        bins.setdefault(b, []).append((float(probability), int(observed)))
    out = []
    for b in sorted(bins):
        rows = bins[b]
        n = len(rows)
        hits = sum(y for _p, y in rows)
        lo, hi = wilson(hits, n)
        out.append({
            "bin": f"{b * 10}-{(b + 1) * 10}",
            "declared_mean_pct": round(sum(p for p, _y in rows) / n * 100.0, 1),
            "observed_pct": round(hits / n * 100.0, 1),
            "n": n,
            "ci_low": round(lo * 100.0, 1),
            "ci_high": round(hi * 100.0, 1),
            "low_data": n < MIN_SAMPLE,
        })
    return out


def _forecast_records(records) -> list[dict]:
    if isinstance(records, dict):
        records = records.get("records") or []
    if not isinstance(records, list):
        return []
    return [r for r in records
            if isinstance(r, dict)
            and r.get("record_type") == "assistant_forecast"
            and r.get("timestamp_order_valid") is True]


def calibration_from_records(records, source: str = "live") -> dict:
    """Посчитать калибровку по списку записей verdict_log (или файлу-словарю)."""
    forecast_records = _forecast_records(records)
    direction_rows: list[dict] = []
    scenario_rows: list[dict] = []
    zone_rows: list[dict] = []
    pending_direction = 0
    pending_scenario = 0
    pending_zones = 0
    symbol_forecasts = 0

    for rec in forecast_records:
        symbols = rec.get("symbols")
        if not isinstance(symbols, dict):
            continue
        for sym, item in symbols.items():
            if not isinstance(item, dict):
                continue
            symbol_forecasts += 1
            hourly = item.get("hourly_outcome") or {}
            if not isinstance(hourly, dict):
                hourly = {}
            status = hourly.get("status")
            if status == "pending":
                pending_direction += 1
            elif status == "graded":
                bias = item.get("bias")
                if bias in ("long", "short"):
                    hit_value = hourly.get("direction_hit")
                    if hit_value in (1, 0, -1):
                        conviction = item.get("ai_conviction")
                        if conviction is None:
                            conviction = item.get("conviction")
                        if isinstance(conviction, bool) or not isinstance(conviction, (int, float)) \
                                or not float(conviction).is_integer() \
                                or not 1 <= int(conviction) <= 5:
                            conviction_key = "unknown"
                        else:
                            conviction_key = str(int(conviction))
                        direction_rows.append({
                            "symbol": sym,
                            "bias": bias,
                            "conviction": conviction_key,
                            "hit": hit_value == 1,
                            "bias_return_pct": hourly.get("bias_return_pct"),
                        })

            scenario = item.get("scenario_outcome") or {}
            if not isinstance(scenario, dict):
                scenario = {}
            scenario_status = scenario.get("status")
            if not scenario_status:
                pending_scenario += 1
            elif scenario_status == "pending":
                pending_scenario += 1
            elif scenario_status == "graded":
                realized = scenario.get("realized_class")
                probs = item.get("scenario_probabilities") or {}
                if not isinstance(probs, dict):
                    probs = {}
                brier = _brier(probs, realized)
                if brier is not None:
                    scenario_rows.append({
                        "symbol": sym,
                        "realized_class": realized,
                        "probabilities": probs,
                        "brier": brier,
                        "conviction": item.get("ai_conviction"),
                    })

            for zone in item.get("reversal_zones") or []:
                if not isinstance(zone, dict):
                    continue
                outcome = zone.get("outcome") or {}
                if not isinstance(outcome, dict):
                    outcome = {}
                zstatus = outcome.get("status")
                if zstatus in ("pending", "pending_post_touch"):
                    pending_zones += 1
                elif zstatus in ("touched_reacted", "touched_failed"):
                    hit = zstatus == "touched_reacted"
                    declared = zone.get("reaction_probability_pct")
                    zone_rows.append({
                        "symbol": sym,
                        "hit": hit,
                        "declared_pct": float(declared) if _num(declared) else None,
                    })

    # ── Brier по сценариям ────────────────────────────────────────────────
    briers = [r["brier"] for r in scenario_rows]
    mean_brier = round(sum(briers) / len(briers), 5) if briers else None
    brier_section = {
        "n": len(briers),
        "mean": mean_brier,
        "uniform_reference": round(UNIFORM_THREE_CLASS_BRIER, 5),
        "skill_vs_uniform": (round(1.0 - mean_brier / UNIFORM_THREE_CLASS_BRIER, 3)
                             if mean_brier is not None else None),
        "low_data": len(briers) < MIN_SAMPLE,
    }

    # ── сценарии: распределение факта и заявленных вероятностей ───────────
    classes = {}
    confusion = {k: {j: 0 for j in SCENARIO_CLASSES} for k in SCENARIO_CLASSES}
    for c in SCENARIO_CLASSES:
        subset = [r for r in scenario_rows if r["realized_class"] == c]
        key = {"up": "up_pct", "down": "down_pct", "sideways": "sideways_pct"}[c]
        declared = [float(r["probabilities"][key]) for r in subset
                    if _num((r.get("probabilities") or {}).get(key))]
        n_obs = len(scenario_rows)
        classes[c] = {
            "observed_n": len(subset),
            "observed_pct": round(len(subset) / n_obs * 100.0, 1) if n_obs else None,
            "declared_mean_pct": round(sum(declared) / len(declared), 1) if declared else None,
        }
    for row in scenario_rows:
        probs = row.get("probabilities") or {}
        realized = row.get("realized_class")
        keys = {"up": "up_pct", "down": "down_pct", "sideways": "sideways_pct"}
        if all(_num(probs.get(v)) for v in keys.values()):
            predicted = max(SCENARIO_CLASSES, key=lambda c: float(probs[keys[c]]))
            confusion[predicted][realized] = confusion[predicted].get(realized, 0) + 1
    scenario_section = {
        "n": len(scenario_rows),
        "classes": classes,
        "confusion_declared_class_to_realized": confusion,
        "low_data": len(scenario_rows) < MIN_SAMPLE,
    }

    # ── направления и корзины conviction ──────────────────────────────────
    by_conviction = {key: _bucket([r for r in direction_rows if r["conviction"] == key])
                     for key in _CONVICTION_BINS}
    unknown = [r for r in direction_rows if r["conviction"] == "unknown"]
    if unknown:
        by_conviction["unknown"] = _bucket(unknown)
    by_bias = {bias: _bucket([r for r in direction_rows if r["bias"] == bias])
               for bias in ("long", "short")}
    direction_section = {
        **_bucket(direction_rows),
        "by_conviction": by_conviction,
        "by_bias": by_bias,
    }

    # ── зоны разворота ────────────────────────────────────────────────────
    zone_bucket = _bucket(zone_rows)
    declared_zones = [r["declared_pct"] for r in zone_rows if r["declared_pct"] is not None]
    zone_briers = []
    for r in zone_rows:
        if r["declared_pct"] is not None:
            p = r["declared_pct"] / 100.0
            zone_briers.append((p - (1.0 if r["hit"] else 0.0)) ** 2)
    zone_section = {
        **zone_bucket,
        "reaction_rate_pct": zone_bucket["hit_rate_pct"],
        "declared_mean_pct": (round(sum(declared_zones) / len(declared_zones), 1)
                              if declared_zones else None),
        "brier": round(sum(zone_briers) / len(zone_briers), 5) if zone_briers else None,
        "pending": pending_zones,
    }

    # ── reliability: сценарии (все 3 класса) и зоны отдельно ──────────────
    scenario_pairs: list[tuple[float, int]] = []
    for row in scenario_rows:
        probs = row.get("probabilities") or {}
        realized = row.get("realized_class")
        for c in SCENARIO_CLASSES:
            declared = probs.get({"up": "up_pct", "down": "down_pct",
                                  "sideways": "sideways_pct"}[c])
            if _num(declared):
                scenario_pairs.append((float(declared) / 100.0,
                                       1 if c == realized else 0))
    zone_pairs = [(r["declared_pct"] / 100.0, 1 if r["hit"] else 0)
                  for r in zone_rows if r["declared_pct"] is not None]
    reliability = {
        "scenario": _reliability_rows(scenario_pairs),
        "zones": _reliability_rows(zone_pairs),
        "note": f"корзины по 10%; n<{MIN_SAMPLE} — мало данных, не вывод",
    }

    return {
        "source": source,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "min_sample": MIN_SAMPLE,
        "meta": {
            "records": len(forecast_records),
            "symbol_forecasts": symbol_forecasts,
            "graded_direction": direction_section["n"],
            "pending_direction": pending_direction,
            "graded_scenario": len(scenario_rows),
            "pending_scenario": pending_scenario,
            "graded_zones": len(zone_rows),
            "pending_zones": pending_zones,
        },
        "brier": brier_section,
        "scenario": scenario_section,
        "direction": direction_section,
        "zones": zone_section,
        "reliability": reliability,
        "method": ("Brier = среднее по трём классам (p_declared - y)^2; "
                   "исходы берутся только из закрытых H1-баров после снимка; "
                   "пороги и классы зафиксированы до факта"),
    }


def event_analysis() -> dict:
    """Событийный слой: отдельно WR сетапов event/base и ATR-расширение.

    Сигналы читаются из signals_log.stats(); расширение — из event_history.json
    (events.py). Пустые выборки отдаются как n=0 / low_data, без выдуманных цифр.
    """
    out = {
        "event_tier": {"event": {"n_closed": 0, "low_data": True},
                       "base": {"n_closed": 0, "low_data": True}},
        "event_driver": {"n": 0, "low_data": True, "by_symbol": {}},
    }
    try:
        import liquidity_desk.core.signals_log as signals_log
        stats = signals_log.stats()
        tier = stats.get("_event_tier") or {}
        out["event_tier"] = {
            "event": tier.get("event") or {"n_closed": 0, "low_data": True},
            "base": tier.get("base") or {"n_closed": 0, "low_data": True},
            "note": tier.get("note") or "",
        }
        for key in ("event", "base"):
            row = out["event_tier"][key]
            row["low_data"] = int(row.get("n_closed") or 0) < MIN_SAMPLE
    except Exception as exc:  # noqa: BLE001 — калибровка не должна падать из-за пустого лога
        out["event_tier"]["error"] = str(exc)[:200]

    try:
        import liquidity_desk.data.events as events
        history = events._load_history()
        raw = history.get("records") or []
        groups: dict[str, list[float]] = {}
        for rec in raw:
            if not isinstance(rec, dict) or not _num(rec.get("mult")):
                continue
            groups.setdefault(str(rec.get("symbol") or "?"), []).append(float(rec["mult"]))
        by_symbol = {}
        all_mults = []
        for sym in sorted(groups):
            mults = sorted(groups[sym])
            all_mults.extend(mults)
            n = len(mults)
            median = mults[n // 2] if n % 2 else (mults[n // 2 - 1] + mults[n // 2]) / 2
            by_symbol[sym] = {
                "n": n,
                "median_mult": round(median, 2),
                "mean_mult": round(sum(mults) / n, 2),
                "expanded_share_pct": round(sum(1 for m in mults if m > 1.0) / n * 100.0, 1),
                "holdout": events.expansion_holdout(sym),
                "low_data": n < MIN_SAMPLE,
            }
        n_all = len(all_mults)
        all_mults.sort()
        median_all = (all_mults[n_all // 2] if n_all % 2 else
                      (all_mults[n_all // 2 - 1] + all_mults[n_all // 2]) / 2) if n_all else None
        out["event_driver"] = {
            "n": n_all,
            "median_mult": round(median_all, 2) if median_all is not None else None,
            "expanded_share_pct": (round(sum(1 for m in all_mults if m > 1.0) / n_all * 100.0, 1)
                                   if n_all else None),
            "default_mult": getattr(events, "DEFAULT_MULT", None),
            "min_measured": getattr(events, "MIN_MEASURED", None),
            "by_symbol": by_symbol,
            "low_data": n_all < MIN_SAMPLE,
            "note": "mult = TR дня события / медиана TR за 14 дней до него; base = 1.0",
        }
    except Exception as exc:  # noqa: BLE001
        out["event_driver"]["error"] = str(exc)[:200]
    return out


def _load_replay_journal(path: Path) -> dict:
    try:
        st = path.stat()
    except OSError:
        return {"status": "missing", "path": str(path), "calibration": None}
    key = (str(path), st.st_mtime_ns, st.st_size)
    cached = _REPLAY_CACHE.get(key)
    if cached is None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            cached = calibration_from_records(data, source="replay")
            cached["meta"]["file"] = path.name
            cached["meta"]["mtime"] = datetime.fromtimestamp(
                st.st_mtime, timezone.utc).isoformat()
        except (OSError, ValueError) as exc:
            return {"status": "error", "path": str(path), "error": str(exc)[:200],
                    "calibration": None}
        # Держим только последний разобранный файл на путь, чтобы не копить память.
        for old in [k for k in _REPLAY_CACHE if k[0] == str(path)]:
            _REPLAY_CACHE.pop(old, None)
        _REPLAY_CACHE[key] = cached
    return {"status": "ok", "path": str(path), "calibration": cached}


def report(*, include_replay: bool = True, replay_path: Path | None = None) -> dict:
    """Полный отчёт для /api/calibration: живой архив, реплей, события."""
    import liquidity_desk.core.verdict_log as verdict_log

    live_records = verdict_log._load().get("records") or []
    live = calibration_from_records(live_records, source="live")

    replay = {"status": "disabled", "calibration": None}
    if include_replay:
        if replay_path is not None:
            candidates = [Path(replay_path)]
        else:
            # Runtime journals live in var/; legacy locations kept as fallback.
            root = Path(__file__).resolve().parents[2]
            dirs = (root / "var", Path(__file__).parent, root)
            candidates = sorted(
                (p for d in dirs for p in d.glob("replay_journal*.json")),
                key=lambda p: p.stat().st_mtime if p.exists() else 0,
                reverse=True,
            )
        if candidates:
            replay = _load_replay_journal(candidates[0])
        else:
            replay = {"status": "missing", "path": None, "calibration": None}

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "min_sample": MIN_SAMPLE,
        "live": live,
        "replay": replay,
        "event": event_analysis(),
        "note": ("живой архив и walk-forward реплей считаются раздельно; "
                 "малые выборки n<10 помечены «мало данных»; "
                 "ничего в порогах задним числом не меняется"),
    }
