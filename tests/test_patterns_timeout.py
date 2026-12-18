# -*- coding: utf-8 -*-
"""Слой фигур обязан иметь бюджет: холодная сеть не вешает снимок.

Инцидент: `patterns.attach_patterns` на холодном кэше ходил в сеть по каждому
инструменту (TD→Finnhub→Yahoo), и `/api/thesis` висел минутами. Теперь у
вложения фигур жёсткий таймаут, а при таймауте снимок возвращается без слоя.
"""

import time

import liquidity_desk.research.patterns as patterns
import liquidity_desk.llm.verdict as verdict


def _thesis(sym="XAUUSD", yahoo="GC=F"):
    return {
        "generated": "2026-12-18T00:00:00+00:00",
        "symbols": {sym: {"ok": True, "yahoo": yahoo,
                          "levels": {"price": 2000.0},
                          "direction": {}, "quality": {}, "validation": {}}},
    }


def test_slow_patterns_do_not_block_snapshot(monkeypatch):
    monkeypatch.delenv("LD_PATTERNS", raising=False)
    monkeypatch.setenv("LD_PATTERNS_TIMEOUT_S", "0.05")

    def slow(snapshot, thesis, fetcher=None, ttl=None, deadline=None):
        time.sleep(0.4)
        for packed in snapshot["symbols"].values():
            packed["patterns"] = [{"name": "fake"}]
        return snapshot

    monkeypatch.setattr(patterns, "attach_patterns", slow)
    started = time.time()
    snap = verdict.market_snapshot(_thesis())
    elapsed = time.time() - started
    assert elapsed < 0.35, f"снимок ждал фигуры {elapsed:.2f}s"
    assert "patterns" not in snap["symbols"]["XAUUSD"], \
        "по таймауту слой не должен появляться частично"


def test_fast_patterns_are_kept(monkeypatch):
    monkeypatch.delenv("LD_PATTERNS", raising=False)
    monkeypatch.setenv("LD_PATTERNS_TIMEOUT_S", "2")

    def fast(snapshot, thesis, fetcher=None, ttl=None, deadline=None):
        snapshot["symbols"]["XAUUSD"]["patterns"] = [{"name": "triangle"}]
        return snapshot

    monkeypatch.setattr(patterns, "attach_patterns", fast)
    snap = verdict.market_snapshot(_thesis())
    assert snap["symbols"]["XAUUSD"]["patterns"] == [{"name": "triangle"}]


def test_attach_patterns_deadline_skips_remaining_symbols():
    calls = []

    def fetcher(*args):
        calls.append(args)
        raise AssertionError("дедлайн прошёл — сеть трогать нельзя")

    snapshot = {"symbols": {"XAUUSD": {"ok": True}}}
    thesis = {"symbols": {"XAUUSD": {"yahoo": "GC=F"}}}
    out = patterns.attach_patterns(snapshot, thesis, fetcher=fetcher,
                                   deadline=time.time() - 1)
    assert calls == []
    assert out is snapshot


def test_invalid_timeout_env_falls_back(monkeypatch):
    monkeypatch.setenv("LD_PATTERNS_TIMEOUT_S", "not-a-number")
    assert verdict._patterns_timeout() == verdict.PATTERNS_TIMEOUT_S
