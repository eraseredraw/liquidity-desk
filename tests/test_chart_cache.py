"""Кэш /api/chart должен отдавать ровно тот же формат, что и холодный ответ."""

import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.webui as webui  # noqa: E402


class _DummyDF:
    """Подмена providers.fetch: два бара, чтобы пройти проверку len>=2."""
    def __init__(self, ts, attrs=None):
        self._ts = ts
        self.attrs = attrs or {}

    def __len__(self):
        return len(self._ts)

    def iterrows(self):
        for i, t in enumerate(self._ts):
            yield t, {
                "open": 1.0 + i, "high": 1.0 + i, "low": 1.0 + i, "close": 1.0 + i}


def test_chart_cache_hit_keeps_candles_shape(monkeypatch, tmp_path):
    webui._chart_cache.clear()
    monkeypatch.setattr(webui, "CANDLE_DIR", tmp_path / "candles")
    import datetime
    t0 = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
    ts = [t0, t0 + datetime.timedelta(hours=1)]
    monkeypatch.setattr(webui.providers, "fetch", lambda y, i, r: _DummyDF(ts))

    first = webui.chart("GBPJPY", "1h", "2mo")
    # P1-1: ответ аддитивно расширен provenance+integrity; candles неизменны.
    assert set(first) == {"symbol", "interval", "candles",
                          "provenance", "integrity"}
    assert len(first["candles"]) == 2
    assert set(first["provenance"]) == {
        "provider", "source_symbol", "instrument_fidelity", "fetched_at",
        "normalized_symbol", "asset_class", "timeframe", "interval_seconds",
        "last_bar_final", "bar_open_semantics", "validation_status"}

    # Второй вызов — по кэшу. Баг: раньше он возвращал голый список свечей.
    second = webui.chart("GBPJPY", "1h", "2mo")
    assert isinstance(second, dict)
    assert isinstance(second.get("candles"), list) and second["candles"]


def test_candle_fetch_preserves_provider_attribution(monkeypatch, tmp_path):
    import datetime
    t0 = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
    frame = _DummyDF(
        [t0, t0 + datetime.timedelta(hours=1)],
        {"provider": "yahoo", "source_symbol": "GBPJPY=X",
         "instrument_fidelity": "exact"},
    )
    monkeypatch.setattr(webui, "CANDLE_DIR", tmp_path / "candles")
    monkeypatch.setattr(webui.providers, "fetch", lambda *args, **kwargs: frame)

    payload = webui._candle_fetch("GBPJPY", "1h", "2mo")

    assert payload["provider"] == "yahoo"
    assert payload["source_symbol"] == "GBPJPY=X"
    assert payload["instrument_fidelity"] == "exact"


def test_chart_rejects_unknown_interval(monkeypatch):
    from fastapi import HTTPException
    try:
        webui.chart("GBPJPY", "1y", "2mo")
    except HTTPException as exc:
        assert exc.status_code == 400
    else:
        raise AssertionError("интервал вне белого списка должен отклоняться")


def test_cache_is_bounded():
    webui._chart_cache.clear()
    old_max = webui.CACHE_MAX_ENTRIES
    webui.CACHE_MAX_ENTRIES = 4
    try:
        for i in range(8):
            webui._cache_put(webui._chart_cache, f"k{i}", i)
        assert len(webui._chart_cache) <= 4
    finally:
        webui.CACHE_MAX_ENTRIES = old_max
        webui._chart_cache.clear()
