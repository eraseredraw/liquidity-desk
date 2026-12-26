"""scenario_diagnostics.py — explicit bull/bear/neutral diagnostic scenarios.

Pure, deterministic adapter over the existing ``AnalysisContext`` (thesis +
``verdict.market_snapshot``) and optional regime diagnostics. It answers
"what the market structure says for each scenario and WHY" without creating a
second signal engine, calibrated probability, trade target or order.

Every output is ``diagnostic_only``: no capital reservation, no risk-state
mutation, no ``signal_from_features`` call, no production change.
"""
from __future__ import annotations

import math

SCENARIOS = ("bull", "bear", "neutral")
MATURITY_POSSIBLE = "possible"
MATURITY_EVIDENCE = "evidence_supported"
TIMEFRAMES = ("w1", "d1", "h4", "h1")

CAVEATS = (
    "diagnostic_only_not_a_trading_signal",
    "heuristic_confidence_not_calibrated_probability",
    "no_confirmed_sweep_or_volume_profile_inference",
    "candle_finality_from_provider_unverified",
    "costs_measured_false",
    "production_change_allowed_false",
)

MATURITY_DEFINITIONS = {
    MATURITY_POSSIBLE: "Hypothesis consistent with some evidence; insufficient agreement or data quality.",
    MATURITY_EVIDENCE: "Directional evidence aligns across multiple timeframes; still not a confirmed setup or risk-approved trade.",
    "confirmed_setup": "Never emitted by this diagnostic module.",
    "risk_approved_trade": "Never emitted by this diagnostic module; only Risk Engine + explicit owner decision.",
}


def _num(value) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _ev(source: str, value, text: str) -> dict:
    return {"source": source, "value": value, "text": text}


def _as_list(value) -> list:
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    return []


def _trends(thesis_row: dict, snapshot_row: dict, analysis: dict | None) -> dict:
    out = {}
    direction = thesis_row.get("direction") if isinstance(thesis_row.get("direction"), dict) else {}
    trends = direction.get("trends") if isinstance(direction.get("trends"), dict) else {}
    snap_trends = snapshot_row.get("trends") if isinstance(snapshot_row.get("trends"), dict) else {}
    for tf in TIMEFRAMES:
        val = trends.get(f"trend_{tf}") or trends.get(tf)
        if val is None:
            val = (analysis or {}).get(f"trend_{tf}")
        if val is None:
            val = snap_trends.get(f"trend_{tf}") or snap_trends.get(tf)
        out[tf] = val if val in ("bullish", "bearish") else None
    return out


def _levels(thesis_row: dict, snapshot_row: dict) -> dict:
    lv = thesis_row.get("levels") if isinstance(thesis_row.get("levels"), dict) else {}
    return {
        "price": _num(lv.get("price")) or _num(snapshot_row.get("price")),
        "support": _num(lv.get("support")) or _num(snapshot_row.get("support")),
        "resistance": _num(lv.get("resistance")) or _num(snapshot_row.get("resistance")),
        "zone_below": _num(lv.get("zone_below")) or _num(snapshot_row.get("zone_below")),
        "zone_above": _num(lv.get("zone_above")) or _num(snapshot_row.get("zone_above")),
        "equilibrium": _num(lv.get("equilibrium")) or _num(snapshot_row.get("equilibrium")),
        "dist_atr": _num(thesis_row.get("dist_atr")),
    }


def _invalidation(scenario: str, levels: dict) -> dict | None:
    """Observable H1 close condition derived only from existing levels."""
    if scenario == "bull":
        level = levels["support"] if levels["support"] is not None else levels["zone_below"]
        basis = "support" if levels["support"] is not None else "zone_below"
        if level is None:
            return None
        return {"timeframe": "H1", "trigger": "close_below", "basis": basis,
                "level": level, "observable": True}
    if scenario == "bear":
        level = levels["resistance"] if levels["resistance"] is not None else levels["zone_above"]
        basis = "resistance" if levels["resistance"] is not None else "zone_above"
        if level is None:
            return None
        return {"timeframe": "H1", "trigger": "close_above", "basis": basis,
                "level": level, "observable": True}
    lower = levels["support"] if levels["support"] is not None else levels["zone_below"]
    upper = levels["resistance"] if levels["resistance"] is not None else levels["zone_above"]
    if lower is None or upper is None:
        return None
    return {"timeframe": "H1", "trigger": "close_outside_range",
            "lower": lower, "upper": upper, "observable": True}


def _confidence_label(support: int, contra: int, agree: int, quality_ok: bool) -> str:
    if not quality_ok:
        return "heuristic_low"
    if (support - contra) >= 3 and agree >= 3:
        return "heuristic_high"
    if (support - contra) >= 1:
        return "heuristic_moderate"
    return "heuristic_low"


def diagnose_symbol(symbol: str, thesis_row: dict | None = None,
                    snapshot_row: dict | None = None, *,
                    analysis: dict | None = None, regime: dict | None = None) -> dict:
    """Build the three explicit scenarios for one symbol from existing facts."""
    thesis_row = thesis_row if isinstance(thesis_row, dict) else {}
    snapshot_row = snapshot_row if isinstance(snapshot_row, dict) else {}
    analysis = analysis if isinstance(analysis, dict) else {}
    direction = (thesis_row.get("direction")
                 if isinstance(thesis_row.get("direction"), dict) else {})
    bias = direction.get("direction") or snapshot_row.get("direction")
    trends = _trends(thesis_row, snapshot_row, analysis)
    levels = _levels(thesis_row, snapshot_row)
    quality = thesis_row.get("quality") if isinstance(thesis_row.get("quality"), dict) else {}
    timing = thesis_row.get("timing") if isinstance(thesis_row.get("timing"), dict) else {}
    quality_issues = _as_list(quality.get("issues")) or _as_list(snapshot_row.get("data_quality"))
    quality_ok = bool(thesis_row.get("ok")) and not thesis_row.get("stale") \
        and not thesis_row.get("blocking") and not quality_issues
    veto = bool(timing.get("veto") or timing.get("kill_zone"))
    reasons = _as_list(direction.get("reasons"))
    risks = _as_list(direction.get("risks"))
    confluence = _num(analysis.get("confluence"))
    regime_label = (regime or {}).get("regime")
    regime_is_prob = bool((regime or {}).get("confidence_is_probability"))
    data_missing = not thesis_row or not snapshot_row or not trends

    scenarios = {}
    for name in SCENARIOS:
        supporting, contradicting, context = [], [], []
        for tf in TIMEFRAMES:
            value = trends.get(tf)
            if value is None:
                continue
            if name == "bull":
                supporting.append(_ev(f"mtf.{tf}", value, f"{tf} бычий")) \
                    if value == "bullish" else contradicting.append(_ev(f"mtf.{tf}", value, f"{tf} медвежий"))
            elif name == "bear":
                supporting.append(_ev(f"mtf.{tf}", value, f"{tf} медвежий")) \
                    if value == "bearish" else contradicting.append(_ev(f"mtf.{tf}", value, f"{tf} бычий"))
            else:
                context.append(_ev(f"mtf.{tf}", value, f"{tf} {value}"))

        for text in reasons:
            if isinstance(text, str) and text:
                (supporting if bias == ("long" if name == "bull" else "short")
                 and name != "neutral" else contradicting).append(
                    _ev("thesis.direction.reasons", text, text))
        for text in risks:
            if not isinstance(text, str) or not text:
                continue
            if bias == ("long" if name == "bull" else "short") and name != "neutral":
                contradicting.append(_ev("thesis.direction.risks", text, text))
            else:
                context.append(_ev("thesis.direction.risks", text,
                                   f"риск для {bias}: {text}"))

        if confluence is not None:
            if name == "neutral":
                (supporting if confluence <= 1 else contradicting).append(
                    _ev("analysis.confluence", confluence, f"confluence={confluence:g}"))
            else:
                (supporting if confluence >= 3 else contradicting).append(
                    _ev("analysis.confluence", confluence, f"confluence={confluence:g}"))

        if regime_label:
            regime_conf = (regime or {}).get("confidence_label") or (
                "heuristic" if not regime_is_prob else "calibrated_claim_rejected")
            if regime_label == "trend_up" or "bull" in regime_label:
                (supporting if name == "bull" else contradicting if name == "bear" else context).append(
                    _ev("regime.classification", regime_label, f"режим {regime_label} ({regime_conf})"))
            elif regime_label == "trend_down" or "bear" in regime_label:
                (supporting if name == "bear" else contradicting if name == "bull" else context).append(
                    _ev("regime.classification", regime_label, f"режим {regime_label} ({regime_conf})"))
            else:
                (supporting if name == "neutral" else contradicting).append(
                    _ev("regime.classification", regime_label, f"режим {regime_label} ({regime_conf})"))

        # Liquidity context: existing pools/levels, NOT confirmed sweeps.
        if levels["zone_below"] is not None:
            context.append(_ev("levels.zone_below", levels["zone_below"],
                               "существующая зона ликвидности ниже цены (сweep не подтверждён)"))
        if levels["zone_above"] is not None:
            context.append(_ev("levels.zone_above", levels["zone_above"],
                               "существующая зона ликвидности выше цены (сweep не подтверждён)"))
        if levels["dist_atr"] is not None and levels["dist_atr"] > 2.0:
            (supporting if name == "neutral" else contradicting).append(
                _ev("thesis.dist_atr", levels["dist_atr"],
                    f"расстояние до ключевых уровней {levels['dist_atr']:.2f} ATR"))

        if veto:
            veto_detail = timing.get("veto_reason") or timing.get("kill_zone_name")
            veto_text = ("календарное/kill-zone ограничение: "
                         f"{veto_detail}" if veto_detail else
                         "календарное/kill-zone ограничение")
            (supporting if name == "neutral" else contradicting).append(
                _ev("thesis.timing", veto_detail or True,
                    f"{veto_text} — снижает применимость направленного сценария"))
        for issue in quality_issues:
            if isinstance(issue, str) and issue:
                (supporting if name == "neutral" else contradicting).append(
                    _ev("thesis.quality.issues", issue, issue))
        if not quality_ok:
            contradicting.append(_ev("data_quality", False,
                                     "данные неполны/устарели/заблокированы — сценарий только гипотеза"))

        sentiment = thesis_row.get("sentiment") or snapshot_row.get("retail_sentiment")
        if sentiment is not None:
            context.append(_ev("sentiment", sentiment,
                               "контрарианский контекст, не доказательство направления"))

        agree = sum(1 for v in trends.values() if v == ("bullish" if name == "bull" else "bearish")) \
            if name != "neutral" else sum(1 for v in trends.values()
                                          if v == "bullish") + sum(1 for v in trends.values()
                                                                   if v == "bearish")
        n_sup, n_con = len(supporting), len(contradicting)
        confidence = _confidence_label(n_sup, n_con, agree, quality_ok)
        maturity = MATURITY_EVIDENCE if (quality_ok and name != "neutral"
                                         and agree >= 3 and n_sup > n_con and not veto) \
            else MATURITY_POSSIBLE
        inv = _invalidation(name, levels)
        scenarios[name] = {
            "scenario": name,
            "supporting": supporting,
            "contradicting": contradicting,
            "context": context,
            "market_regime": regime_label,
            "market_structure": {"trends": trends, "agree_tf": agree},
            "liquidity_context": {"zone_below": levels["zone_below"],
                                  "zone_above": levels["zone_above"],
                                  "dist_atr": levels["dist_atr"],
                                  "confirmed_sweep": False},
            "reference_levels": {"support": levels["support"],
                                 "resistance": levels["resistance"],
                                 "equilibrium": levels["equilibrium"],
                                 "note": "context levels only, not trade targets"},
            "invalidation": inv,
            "invalidation_status": "observable" if inv else "insufficient_levels",
            "required_confirmations": [
                "provider-confirmed closed H1 bar beyond the invalidation level",
                "no unresolved data-quality issues or calendar veto",
                "explicit Risk Engine decision (never performed here)",
            ],
            "confidence_label": confidence,
            "confidence_is_probability": False,
            "calibrated": False,
            "maturity": maturity,
            "selected": False,
        }

    # Explicit selection + rejection rationale. WAIT is the safe default.
    directional = bias == "long" or bias == "short"
    selected = ("bull" if bias == "long" else "bear" if bias == "short" else None)
    if not quality_ok or veto or data_missing or not directional:
        selected = None
    rejected = {}
    for name in SCENARIOS:
        reasons_no = []
        if selected is None:
            reasons_no.append("WAIT: нет согласованного направления или качество данных/тайминг не проходит")
        elif name != selected:
            reasons_no.append(f"выбран {selected}: альтернатива не имеет более сильного подтверждения")
        if name != "neutral":
            agree = sum(1 for v in trends.values()
                        if v == ("bullish" if name == "bull" else "bearish"))
            if agree < 3:
                reasons_no.append(f"согласие ТФ {agree}/4 ниже порога доказательности")
        if veto:
            reasons_no.append("календарное/kill-zone ограничение")
        if not quality_ok:
            reasons_no.append("проблемы качества данных")
        rejected[name] = reasons_no

    wait_reason = None
    if selected is None:
        wait_reason = ["нет подтверждённого направления — WAIT"]
    if selected is not None:
        scenarios[selected]["selected"] = True

    return {
        "symbol": symbol,
        "selected_scenario": selected or "wait",
        "selected": selected,
        "wait_reason": wait_reason,
        "directional_bias": bias,
        "conviction": direction.get("conviction"),
        "mtf_confluence": {
            "trends": trends,
            "hierarchy": "higher: W1/D1; medium: H4; local/setup: H1; execution levels: M15 from snapshot",
            "agree_bullish": sum(1 for v in trends.values() if v == "bullish"),
            "agree_bearish": sum(1 for v in trends.values() if v == "bearish"),
            "conflicting": (any(v == "bullish" for v in trends.values())
                            and any(v == "bearish" for v in trends.values())),
            "missing_timeframes": [tf for tf in TIMEFRAMES if trends.get(tf) is None],
        },
        "scenarios": scenarios,
        "rejected_reasons": rejected,
        "selection_rationale": (
            f"Выбран сценарий {selected}: направление={bias}, согласие ТФ "
            f"{scenarios[selected]['market_structure']['agree_tf'] if selected else 0}/4, "
            f"качество={'ok' if quality_ok else 'insufficient'}, тайминг="
            f"{'ограничен' if veto else 'без вето'}. "
            "Альтернативы отклонены по отсутствию более сильного доказательства."
            if selected else
            "WAIT / NO TRADE: направленный выбор не подтверждён; сценарии ниже "
            "остаются диагностическими гипотезами, а не заявками."
        ),
        "data_quality": {
            "ok": quality_ok,
            "issues": quality_issues,
            "veto": veto,
            "stale": bool(thesis_row.get("stale")),
            "blocking": bool(thesis_row.get("blocking")),
            "candle_finality": (snapshot_row.get("candle_finality")
                                or "unknown_from_provider"),
        },
        "confidence_limitations": list(CAVEATS) + (
            ["quality_issues_present"] if quality_issues else []
        ),
        "insufficient_data": data_missing or (
            levels["support"] is None and levels["zone_below"] is None
        ),
        "diagnostic_only": True,
        "production_change_allowed": False,
    }


def build_scenario_diagnostics(ctx=None, *, snapshot: dict | None = None,
                               regime_by_symbol: dict | None = None,
                               now=None) -> dict:
    """Derive diagnostics from an AnalysisContext or explicit thesis/snapshot pair.

    ``now`` is accepted for API symmetry but never used: output depends only on
    the supplied market facts, so repeated calls are bit-for-bit deterministic.
    """
    del now
    if ctx is not None and hasattr(ctx, "thesis"):
        thesis = ctx.thesis or {}
        if snapshot is None:
            snapshot = ctx.snapshot or {}
        sha = getattr(ctx, "snapshot_sha256", None)
    elif isinstance(ctx, dict):
        thesis = ctx
        sha = None
    else:
        thesis = {}
        sha = None
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    thesis_symbols = thesis.get("symbols") if isinstance(thesis.get("symbols"), dict) else {}
    snap_symbols = snapshot.get("symbols") if isinstance(snapshot.get("symbols"), dict) else {}
    regimes = regime_by_symbol if isinstance(regime_by_symbol, dict) else {}
    symbols = {}
    for sym in sorted(set(thesis_symbols) | set(snap_symbols)):
        analysis = None
        if ctx is not None and hasattr(ctx, "analysis_for"):
            rows = ctx.analysis_for(sym)
            if isinstance(rows, list) and rows and isinstance(rows[0], dict):
                analysis = rows[0]
        symbols[sym] = diagnose_symbol(
            sym, thesis_symbols.get(sym), snap_symbols.get(sym),
            analysis=analysis, regime=regimes.get(sym))
    by_selection: dict[str, int] = {}
    for row in symbols.values():
        sel = row["selected_scenario"]
        by_selection[sel] = by_selection.get(sel, 0) + 1
    return {
        "generated": thesis.get("generated"),
        "snapshot_sha256": sha,
        "candle_finality": (snapshot.get("market_meta") or {}).get("candle_finality"),
        "diagnostic_only": True,
        "no_order_execution": True,
        "no_capital_reservation": True,
        "not_calibrated_probability": True,
        "signal_from_features_used": False,
        "production_change_allowed": False,
        "maturity_definitions": MATURITY_DEFINITIONS,
        "caveats": list(CAVEATS),
        "symbols": symbols,
        "summary": {
            "n_symbols": len(symbols),
            "by_selection": by_selection,
            "insufficient_data": [s for s, r in symbols.items() if r["insufficient_data"]],
        },
    }
