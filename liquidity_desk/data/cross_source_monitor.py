"""Read-only cross-source discrepancy monitoring over cached candle snapshots.

Compares candle payloads from distinct providers for the same cached
(symbol, interval, range) key using ``providers.cross_source_check``. Never
fetches from the network, never mutates candles, and never affects signals,
data-quality gates, risk limits or order logic. When only one provider snapshot
is available (the common case), the report honestly says
``status="insufficient_sources"`` instead of claiming agreement.
"""

from __future__ import annotations

import time

from liquidity_desk.data import providers

DEFAULT_CLOSE_TOLERANCE_PCT = 0.5
MAX_GROUPS = 200
MAX_DISAGREEMENTS_PER_GROUP = 20
DISCLAIMER = (
    "Read-only diagnostic over cached snapshots from distinct providers; "
    "no network calls, no candle mutation, no effect on signals or orders. "
    "Insufficient sources means no independent comparison was possible."
)


def distinct_sources(payloads) -> dict:
    """Keep the first valid-looking cached payload per distinct provider."""
    out = {}
    for payload in payloads or []:
        if not isinstance(payload, dict):
            continue
        provider = payload.get("provider")
        if not provider or not isinstance(payload.get("candles"), list):
            continue
        if provider not in out:
            out[provider] = payload
    return out


def compare_groups(groups: dict, *, close_tolerance_pct: float =
                   DEFAULT_CLOSE_TOLERANCE_PCT, now: float | None = None) -> dict:
    """Compare cached provider groups with ``providers.cross_source_check``.

    ``groups`` maps a JSON-safe group label (e.g. ``"EURUSD 1h 2mo"``) to an
    iterable of cached chart payloads. Only groups with >= 2 distinct providers
    are compared; everything else is reported as skipped, never stretched into
    a false "agree" verdict.
    """
    checked = []
    skipped = []
    for label in sorted(groups):
        sources = distinct_sources(groups[label])
        if len(sources) < 2:
            skipped.append({
                "group": label,
                "status": "insufficient_sources",
                "sources": sorted(sources),
            })
            continue
        rep = providers.cross_source_check(
            sources, close_tolerance_pct=close_tolerance_pct, policy="flag")
        checked.append({
            "group": label,
            "status": rep["status"],
            "ok": rep["ok"],
            "sources": rep["sources"],
            "malformed_sources": rep["malformed_sources"],
            "bars_by_source": rep["bars_by_source"],
            "overlap_bars": rep["overlap_bars"],
            "missing_by_source": rep["missing_by_source"],
            "disagreement_count": rep["disagreement_count"],
            "metadata_mismatch_count": rep["metadata_mismatch_count"],
            "disagreements": rep["disagreements"][:MAX_DISAGREEMENTS_PER_GROUP],
            "metadata_mismatches": rep["metadata_mismatches"][:MAX_DISAGREEMENTS_PER_GROUP],
        })
        if len(checked) >= MAX_GROUPS:
            break

    total_disagreements = sum(g["disagreement_count"] for g in checked)
    total_metadata = sum(g["metadata_mismatch_count"] for g in checked)
    malformed = [g["group"] for g in checked if g["malformed_sources"]]
    if malformed:
        status = "malformed_sources"
    elif total_disagreements or total_metadata:
        status = "disagreement"
    elif checked:
        status = "ok"
    else:
        status = "insufficient_sources"

    return {
        "status": status,
        "read_only": True,
        "production_change_allowed": False,
        "affects_signal_logic": False,
        "affects_order_logic": False,
        "tolerance_pct": float(close_tolerance_pct),
        "checked_at": time.time() if now is None else float(now),
        "groups_checked": len(checked),
        "groups_skipped": len(skipped),
        "total_disagreements": total_disagreements,
        "total_metadata_mismatches": total_metadata,
        "groups": checked,
        "skipped": skipped[:MAX_GROUPS],
        "disclaimer": DISCLAIMER,
    }
