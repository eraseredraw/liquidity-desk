"""Assistant identity must come from runtime config/env, not a stale hardcode."""
from __future__ import annotations

import importlib

import liquidity_desk.llm.assistant_forecast as af


def test_configured_identity_matches_active_model():
    assert af._configured_model() == "Hy4 Flash (OpenCode assistant)"
    assert af.ASSISTANT_MODEL == "Hy4 Flash (OpenCode assistant)"
    assert af.PROVIDER == "OpenCode assistant (not verdict cascade)"


def test_env_override_wins(monkeypatch):
    monkeypatch.setenv("LD_ASSISTANT_MODEL", "Custom Model (OpenCode assistant)")
    reloaded = importlib.reload(af)
    assert reloaded.ASSISTANT_MODEL == "Custom Model (OpenCode assistant)"
    monkeypatch.delenv("LD_ASSISTANT_MODEL")
    importlib.reload(af)
    assert af.ASSISTANT_MODEL == "Hy4 Flash (OpenCode assistant)"


def test_missing_config_falls_back_without_crashing(monkeypatch, tmp_path):
    monkeypatch.setattr(af, "_IDENTITY_FILE", tmp_path / "missing.json")
    assert af._configured_model() == af._HISTORICAL_MODEL

    bad = tmp_path / "bad.json"
    bad.write_text("not json", encoding="utf-8")
    monkeypatch.setattr(af, "_IDENTITY_FILE", bad)
    assert af._configured_model() == af._HISTORICAL_MODEL

    empty = tmp_path / "empty.json"
    empty.write_text('{"model": "  "}', encoding="utf-8")
    monkeypatch.setattr(af, "_IDENTITY_FILE", empty)
    assert af._configured_model() == af._HISTORICAL_MODEL
