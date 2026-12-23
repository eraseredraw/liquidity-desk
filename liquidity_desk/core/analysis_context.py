"""Один рыночный снимок на обращение.

ΘΑΝ: каждый entrypoint (webui, sentinel, advice, telegram) создаёт ровно один
AnalysisContext, который однажды вызывает thesis.collect() и один раз
verdict.market_snapshot(). Все потребители внутри обращения читают только из
него. Никаких повторных analyze_all/analyze_symbol/сборов снимка.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass, field


def _sha(payload: dict) -> str:
    return hashlib.sha256(json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        allow_nan=False).encode("utf-8")).hexdigest()


@dataclass
class AnalysisContext:
    """Снимок вселенной, собранный один раз и переиспользуемый внутри хода."""

    thesis: dict
    snapshot: dict
    snapshot_sha256: str
    created_at: float = field(default_factory=time.time)
    calls: dict = field(default_factory=dict)  # диагностика: collect/snapshot счётчики

    @classmethod
    def build(cls, *, force: bool = False, thesis: dict | None = None,
              snapshot: dict | None = None) -> "AnalysisContext":
        """Собрать контекст. thesis/snapshot передаются только тестам и вызовам,
        у которых они уже есть — тогда повторного сбора не происходит вообще."""
        calls = {"collect": 0, "market_snapshot": 0}
        if thesis is None:
            import liquidity_desk.data.thesis as thesis_mod
            thesis = thesis_mod.collect(force=force)
            calls["collect"] = 1
        if snapshot is None:
            import liquidity_desk.llm.verdict as verdict
            snapshot = verdict.market_snapshot(thesis)
            calls["market_snapshot"] = 1
        return cls(thesis=thesis, snapshot=snapshot,
                   snapshot_sha256=_sha(snapshot), calls=calls)

    @property
    def generated(self) -> str:
        return str(self.thesis.get("generated") or "")

    @property
    def symbols(self) -> dict:
        return self.snapshot.get("symbols") or {}

    def thesis_symbol(self, sym: str) -> dict:
        return (self.thesis.get("symbols") or {}).get(sym) or {}

    def snapshot_symbol(self, sym: str) -> dict:
        return self.symbols.get(sym) or {}

    def analysis_for(self, sym: str) -> list | None:
        """Готовый analysis-массив для Agent Loop: из уже собранного тезиса,
        без второго analyze_all по символу.

        Словарь обязан совпадать с контрактом ``strategy.analyze_symbol``:
        его читают advice.build_advice, webui /api/analysis и strategies.
        Старые thesis-кэши без новых полей остаются читаемыми (None/fallback).
        """
        t = self.thesis_symbol(sym)
        if not t.get("ok"):
            return None
        lv, d = t.get("levels") or {}, t.get("direction") or {}
        trends = d.get("trends") or {}
        # fallback для кэшей, собранных до того, как _levels начал хранить поля
        support = lv.get("support")
        resistance = lv.get("resistance")
        trend_h1, trend_h4 = trends.get("trend_h1"), trends.get("trend_h4")
        confluence = lv.get("confluence")
        if confluence is None:
            confluence = (trend_h4 is not None and trend_h4 == trend_h1
                          and resistance is not None and support is not None)
        return [{
            "symbol": sym, "last_price": lv.get("price"),
            "signal": (t.get("engine_signal") or lv.get("engine_signal") or "neutral"),
            "trend_h1": trend_h1,
            "trend_h4": trend_h4,
            "trend_d1": trends.get("trend_d1"),
            "trend_w1": trends.get("trend_w1"),
            "rsi_h1": lv.get("rsi_h1"), "atr_h1": lv.get("atr_h1"),
            "equilibrium": lv.get("equilibrium"),
            "liquidity_pool_above": lv.get("zone_above"),
            "liquidity_pool_below": lv.get("zone_below"),
            "nearest_resistance": resistance,
            "nearest_support": support,
            "h4_resistance": lv.get("h4_resistance", resistance),
            "h4_support": lv.get("h4_support", support),
            "h1_ema200": lv.get("h1_ema200"), "h4_ema50": lv.get("h4_ema50"),
            "fib": lv.get("fib"),
            "fib_swing": lv.get("fib_swing") or {},
            "mtf_levels": lv.get("mtf"),
            "tline_support": lv.get("tline_support"),
            "tline_resistance": lv.get("tline_resistance"),
            "tline_break": lv.get("tline_break"),
            "tline_break_value": lv.get("tline_break_value"),
            "volume_z_d1": lv.get("volume_z_d1"),
            "d1_range": lv.get("range"),
            "confluence": bool(confluence),
            "params": t.get("params"),
        }]


# ── один контекст на обращение в webui ─────────────────────────────────────
# Ключ — (force, generated snapshots). refresh=True всегда считает заново;
# без refresh переиспользуем уже собранный в этом процессе контекст до тех пор,
# пока не пройдёт TTL кэша тезиса. Это убирает 2–3 прогона analyze_all на цикл.
_request_context: AnalysisContext | None = None
_context_lock = threading.Lock()
CONTEXT_TTL = 300.0  # 5 минут: за один цикл UI не делаем повторный collect


def request_context(force: bool = False, *, record: bool = True) -> AnalysisContext:
    """Контекст для одного веб-обращения/цикла. Один collect, один snapshot.

    Каждое обращение подтверждает обязательный предикт в архиве; дедуп по
    (sha, symbol, horizon) не даёт дублей на том же снимке.
    """
    global _request_context
    with _context_lock:
        fresh = (_request_context is not None
                 and not force
                 and time.time() - _request_context.created_at < CONTEXT_TTL)
        if not fresh:
            _request_context = AnalysisContext.build(force=force)
            if record:
                import liquidity_desk.llm.assistant_forecast as assistant_forecast
                assistant_forecast.record_for_context(
                    _request_context, entrypoint="webui")
        return _request_context


def reset_request_context() -> None:
    """Только для тестов и явного ручного refresh."""
    global _request_context
    with _context_lock:
        _request_context = None
