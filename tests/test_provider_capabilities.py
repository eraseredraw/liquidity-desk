"""Deterministic tests for the read-only provider capability matrix."""

import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

import liquidity_desk.data.provider_capabilities as pc  # noqa: E402
from liquidity_desk.data import providers  # noqa: E402


def test_matrix_matches_configured_provider_constants():
    matrix = pc.capability_matrix()
    assert matrix["read_only"] is True
    assert matrix["no_network_calls"] is True
    assert matrix["production_change_allowed"] is False
    assert matrix["no_threshold_relaxation"] is True
    assert matrix["provider_order"] == ["twelvedata", "finnhub", "yahoo", "kraken"]
    assert len(matrix["symbols"]) == len(pc.YAHOO_SYMBOLS)
    for sym, info in matrix["symbols"].items():
        yahoo = pc.YAHOO_SYMBOLS[sym]
        for name, cap in info["providers"].items():
            src, fidelity = providers.source_attribution(yahoo, name)
            assert cap["source_symbol"] == src
            assert cap["instrument_fidelity"] == fidelity
            assert cap["native_intervals"] == list(pc.NATIVE_INTERVALS[name])
            assert cap["key_required"] is pc.KEY_REQUIRED[name]
            assert cap["key_configured"] is (True if not pc.KEY_REQUIRED[name]
                                             else bool(providers._real_key(name)))
            assert cap["usable"] == (not cap["blocked_reasons"])
        assert info["exact_usable_providers"] == [
            n for n in pc.PROVIDERS if info["providers"][n]["usable"]]


def test_exact_and_proxy_and_missing_instrument_classification():
    gold = pc.provider_capability("XAUUSD", "yahoo")
    assert gold["instrument_fidelity"] == "proxy"
    assert "instrument_fidelity=proxy" in gold["blocked_reasons"]
    assert gold["usable"] is False

    kraken_gbpjpy = pc.provider_capability("GBPJPY", "kraken")
    assert kraken_gbpjpy["source_symbol"] is None
    assert kraken_gbpjpy["instrument_fidelity"] == "none"
    assert kraken_gbpjpy["usable"] is False

    kraken_eurusd = pc.provider_capability("EURUSD", "kraken")
    assert kraken_eurusd["source_symbol"] == "ZEURZUSD"
    assert kraken_eurusd["instrument_fidelity"] == "exact"
    assert kraken_eurusd["key_required"] is False
    assert kraken_eurusd["usable"] is True

    finnhub_crypto = pc.provider_capability("BTCUSD", "finnhub")
    assert "forex_endpoint_does_not_serve_crypto" in finnhub_crypto["blocked_reasons"]
    assert finnhub_crypto["usable"] is False


def test_kraken_history_cap_is_exposed_without_network():
    cap = pc.provider_capability("EURUSD", "kraken")
    assert cap["max_history_bars"] == providers.KRACKEN_MAX_BARS == 720
    assert pc.provider_capability("EURUSD", "yahoo")["max_history_bars"] is None
    assert pc.provider_capability("EURUSD", "kraken", intervals=("1h",))["usable"] is True


def test_native_interval_limitations_are_explicit():
    assert "4h" not in pc.NATIVE_INTERVALS["yahoo"]
    yahoo_h4 = pc.provider_capability("EURUSD", "yahoo", intervals=("4h",))
    assert "native_intervals_unavailable=4h" in yahoo_h4["blocked_reasons"]
    assert yahoo_h4["usable"] is False

    kraken_h4 = pc.provider_capability("EURUSD", "kraken", intervals=("5m", "15m", "1h", "4h"))
    assert kraken_h4["usable"] is True
    with pytest.raises(ValueError, match="unsupported interval"):
        pc.capability_matrix(intervals=("2h",))
    with pytest.raises(ValueError, match="unknown universe symbol"):
        pc.capability_matrix(symbols=("NOTASYMBOL",))
    with pytest.raises(ValueError, match="unknown provider"):
        pc.provider_capability("EURUSD", "unknown")


def test_missing_keys_never_leak_material_and_readiness_is_honest(monkeypatch):
    monkeypatch.setattr(providers, "_real_key", lambda name: name in ("yahoo", "kraken"))
    out = pc.readiness()
    assert out["read_only"] is True
    assert out["no_network_calls"] is True
    assert out["production_change_allowed"] is False
    assert out["no_independent_oos_validation"] is True
    assert out["missing_api_keys"] == ["finnhub", "twelvedata"]
    assert out["verdict"] == "PARTIAL_EXACT_CAPABILITY_NOT_LIVE_DATA"
    assert out["exact_usable_pairs"] > 0
    assert all("yahoo" in v for v in out["exact_capable_providers"].values())
    assert "kraken" in out["exact_capable_providers"]["EURUSD"]
    assert "kraken" not in out["exact_capable_providers"]["DAX"]
    assert out["blocked_symbols"] == {"XAUUSD": []}
    assert "kraken" not in out["exact_capable_providers"]["GBPJPY"]
    assert "BTCUSD" in out["exact_capable_providers"]
    assert "finnhub" not in out["exact_capable_providers"]["BTCUSD"]

    monkeypatch.setattr(providers, "_real_key", lambda name: False)
    none = pc.readiness()
    assert none["exact_usable_pairs"] > 0  # keyless providers do not need keys
    assert none["missing_api_keys"] == ["finnhub", "twelvedata"]

    monkeypatch.setattr(pc.providers, "source_attribution",
                        lambda symbol, provider: (None, "none"))
    blocked = pc.readiness()
    assert blocked["exact_usable_pairs"] == 0
    assert blocked["verdict"] == "NO_EXACT_CAPABLE_PAIRS"


def test_readonly_api_route_reports_matrix_without_network(monkeypatch):
    from liquidity_desk.data import providers
    monkeypatch.setattr(providers, "_real_key", lambda name: False)
    import liquidity_desk.webui as webui
    readiness = webui.provider_capabilities_route()
    assert readiness["read_only"] is True
    assert readiness["no_network_calls"] is True
    assert readiness["production_change_allowed"] is False
    assert readiness["missing_api_keys"] == ["finnhub", "twelvedata"]
    matrix = webui.provider_capabilities_route(intervals="1h,4h",
                                               symbols="EURUSD,XAUUSD",
                                               mode="matrix")
    assert matrix["intervals"] == ["1h", "4h"]
    assert matrix["symbols"]["EURUSD"]["providers"]["yahoo"]["usable"] is False
    assert matrix["symbols"]["EURUSD"]["providers"]["kraken"]["usable"] is True
    assert matrix["symbols"]["XAUUSD"]["exact_usable_providers"] == []

