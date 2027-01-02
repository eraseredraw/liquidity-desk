"""Реестр заранее объявленных гипотез: схема, диапазоны, покрытие, README.

Тесты не требуют движка HOME-29: они проверяют только файлы hypotheses/*.json
и hypotheses/README.md. Любая правка реестра после прогона должна добавлять
новый id, а не менять существующий.
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

import pytest

from liquidity_desk.core.sessions import KILL_ZONES_UTC
from liquidity_desk.core.symbols import SYMBOLS

ROOT = Path(__file__).resolve().parents[1]
HYP_DIR = ROOT / "hypotheses"
README = HYP_DIR / "README.md"

FAMILIES = {
    "breakout", "pullback", "momentum", "compression", "vwap",
    "mean_reversion", "funding", "other",
}
HORIZONS = {"intraday", "swing"}
TFS = {"15m", "1h", "4h", "1d"}
DIRECTIONS = {"long", "short", "both"}
EXECUTIONS = {"market", "maker_both"}

ENTRY_FAMILY = {
    "donchian_breakout": "breakout",
    "ema_pullback": "pullback",
    "momentum_continuation": "momentum",
    "compression_breakout": "compression",
    "rsi_mean_reversion": "mean_reversion",
    "vwap_reclaim": "vwap",
    "funding_extreme": "funding",
    "no_wick_retest": "pullback",
    "poc_retest": "pullback",
    "breakout_retest": "breakout",
    "orb_breakout": "breakout",
    "choch_fvg_fade": "pullback",
    "sweep_continuation": "breakout",
    "tsmom": "momentum",
}

REQUIRED_KEYS = {
    "id", "title", "family", "horizon", "tf", "symbols", "direction",
    "entry", "stop", "target", "hold_bars", "execution", "filters",
    "notes", "registered_at",
}
FILTER_KEYS = {"session", "vol_bucket", "trend", "hour_utc", "dow"}
ID_RE = re.compile(r"^[a-z0-9_]{3,48}$")
SESSION_NAMES = set(KILL_ZONES_UTC)


def _load_files() -> list[tuple[Path, dict]]:
    files = sorted(HYP_DIR.glob("*.json"))
    out = []
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            pytest.fail(f"{path.name}: битый JSON: {exc}")
        assert isinstance(data, dict), f"{path.name}: ожидался объект"
        out.append((path, data))
    return out


def _all_hypotheses() -> list[dict]:
    return [data for _, data in _load_files()]


def _int(value, name: str, lo: int, hi: int) -> int:
    assert isinstance(value, int) and not isinstance(value, bool), (
        f"{name}: ожидалось целое, получено {value!r}"
    )
    assert lo <= value <= hi, f"{name}={value} вне диапазона [{lo}, {hi}]"
    return value


def _num(value, name: str, lo: float, hi: float) -> float:
    assert isinstance(value, (int, float)) and not isinstance(value, bool), (
        f"{name}: ожидалось число, получено {value!r}"
    )
    assert lo <= float(value) <= hi, f"{name}={value} вне диапазона [{lo}, {hi}]"
    return float(value)


def _check_entry(entry: dict, tf: str) -> None:
    assert isinstance(entry, dict), "entry: ожидался объект"
    etype = entry.get("type")
    assert etype in ENTRY_FAMILY, f"entry.type={etype!r} недопустим"
    if etype == "donchian_breakout":
        assert set(entry) == {"type", "lookback"}
        _int(entry["lookback"], "entry.lookback", 3, 120)
    elif etype == "ema_pullback":
        assert set(entry) == {
            "type", "fast", "slow", "rsi_period", "rsi_max", "touch_ema",
        }
        fast = _int(entry["fast"], "entry.fast", 2, 200)
        slow = _int(entry["slow"], "entry.slow", 5, 400)
        assert fast < slow, "entry.fast должен быть меньше entry.slow"
        _int(entry["rsi_period"], "entry.rsi_period", 1, 14)
        _int(entry["rsi_max"], "entry.rsi_max", 1, 50)
        _int(entry["touch_ema"], "entry.touch_ema", 5, 200)
    elif etype == "momentum_continuation":
        assert set(entry) == {"type", "lookback"}
        _int(entry["lookback"], "entry.lookback", 1, 60)
    elif etype == "compression_breakout":
        assert set(entry) == {
            "type", "range_bars", "atr_pctile_max", "lookback",
        }
        _int(entry["range_bars"], "entry.range_bars", 3, 20)
        _num(entry["atr_pctile_max"], "entry.atr_pctile_max", 5, 100)
        _int(entry["lookback"], "entry.lookback", 50, 500)
    elif etype == "rsi_mean_reversion":
        assert set(entry) == {"type", "period", "low", "high"}
        _int(entry["period"], "entry.period", 2, 14)
        low = _num(entry["low"], "entry.low", 1, 40)
        high = _num(entry["high"], "entry.high", 60, 99)
        assert low < high, "entry.low должен быть меньше entry.high"
    elif etype == "vwap_reclaim":
        assert set(entry) == {"type", "anchor_utc", "min_volume_ratio"}
        assert tf in {"15m", "1h"}, "vwap_reclaim допустим только на 15m/1h"
        anchor = entry["anchor_utc"]
        assert isinstance(anchor, str) and re.fullmatch(r"\d{2}:\d{2}", anchor), (
            f"entry.anchor_utc={anchor!r} не HH:MM"
        )
        hh, mm = (int(x) for x in anchor.split(":"))
        assert 0 <= hh < 24 and 0 <= mm < 60
        _num(entry["min_volume_ratio"], "entry.min_volume_ratio", 0.0, 2.0)
    elif etype == "funding_extreme":
        assert set(entry) == {"type", "window_days", "threshold_pct"}
        _int(entry["window_days"], "entry.window_days", 1, 30)
        _num(entry["threshold_pct"], "entry.threshold_pct", 0.001, 1.0)
    elif etype == "no_wick_retest":
        assert set(entry) == {
            "type", "window_hours", "max_wick_frac", "min_body_atr",
        }
        _int(entry["window_hours"], "entry.window_hours", 1, 72)
        _num(entry["max_wick_frac"], "entry.max_wick_frac", 0.0, 0.5)
        _num(entry["min_body_atr"], "entry.min_body_atr", 0.0, 5.0)
    elif etype == "poc_retest":
        assert set(entry) == {"type", "method", "lookback", "bins"}
        assert entry["method"] in {"volume", "tpo"}, entry["method"]
        _int(entry["lookback"], "entry.lookback", 5, 200)
        _int(entry["bins"], "entry.bins", 10, 200)
    elif etype == "breakout_retest":
        assert set(entry) == {"type", "lookback", "window_hours"}
        _int(entry["lookback"], "entry.lookback", 2, 120)
        _int(entry["window_hours"], "entry.window_hours", 1, 72)
    elif etype == "orb_breakout":
        assert set(entry) == {"type", "session_open_utc", "or_bars", "nr_days"}
        assert tf == "15m", "orb_breakout допустим только на 15m"
        anchor = entry["session_open_utc"]
        assert isinstance(anchor, str) and re.fullmatch(r"\d{2}:\d{2}", anchor)
        _int(entry["or_bars"], "entry.or_bars", 2, 12)
        nr = _int(entry["nr_days"], "entry.nr_days", 0, 30)
        assert nr == 0 or nr >= 2, "entry.nr_days: 0 или >= 2"
    elif etype == "choch_fvg_fade":
        assert set(entry) == {
            "type", "pivot_left", "pivot_right", "max_wait_bars", "window_hours",
        }
        assert tf in {"15m", "1h"}, "choch_fvg_fade только 15m/1h"
        _int(entry["pivot_left"], "entry.pivot_left", 1, 10)
        _int(entry["pivot_right"], "entry.pivot_right", 1, 10)
        _int(entry["max_wait_bars"], "entry.max_wait_bars", 1, 50)
        _int(entry["window_hours"], "entry.window_hours", 1, 72)
    elif etype == "sweep_continuation":
        assert set(entry) == {"type", "ref", "asia_start", "asia_end"}
        assert tf in {"15m", "1h"}, "sweep_continuation только 15m/1h"
        assert entry["ref"] in {"asia_range", "prior_day"}, entry["ref"]
        for key in ("asia_start", "asia_end"):
            assert re.fullmatch(r"\d{2}:\d{2}", str(entry[key])), entry[key]
    elif etype == "tsmom":
        assert set(entry) == {"type", "lookback"}
        assert tf == "1h", "tsmom в этом реестре только 1h"
        _int(entry["lookback"], "entry.lookback", 2, 500)
    else:  # pragma: no cover - защита от нового типа без теста
        pytest.fail(f"entry.type={etype!r} не описан в тесте")


def _check_stop(stop: dict) -> None:
    assert isinstance(stop, dict), "stop: ожидался объект"
    stype = stop.get("type")
    assert stype in {"atr_multiple", "swing_extreme", "fixed_pct", "candle_extreme"}, stype
    if stype == "atr_multiple":
        assert set(stop) == {"type", "k", "atr_period"}
        _num(stop["k"], "stop.k", 0.25, 5.0)
        _int(stop["atr_period"], "stop.atr_period", 5, 50)
    elif stype == "swing_extreme":
        assert set(stop) == {"type", "lookback", "buffer_atr"}
        _int(stop["lookback"], "stop.lookback", 2, 100)
        _num(stop["buffer_atr"], "stop.buffer_atr", 0.0, 1.0)
    elif stype == "fixed_pct":
        assert set(stop) == {"type", "pct"}
        _num(stop["pct"], "stop.pct", 0.0005, 0.2)
    elif stype == "candle_extreme":
        assert set(stop) == {"type", "buffer_atr"}
        _num(stop["buffer_atr"], "stop.buffer_atr", 0.05, 5.0)


def _check_target(target: dict) -> None:
    assert isinstance(target, dict), "target: ожидался объект"
    ttype = target.get("type")
    assert ttype in {"r_multiple", "band_opposite", "liquidity_extreme", "none"}, ttype
    if ttype == "r_multiple":
        assert set(target) == {"type", "r"}
        _num(target["r"], "target.r", 0.25, 10.0)
    elif ttype == "band_opposite":
        assert set(target) == {"type", "lookback"}
        _int(target["lookback"], "target.lookback", 3, 200)
    elif ttype == "liquidity_extreme":
        assert set(target) == {"type", "lookback"}
        _int(target["lookback"], "target.lookback", 2, 200)
    elif ttype == "none":
        assert set(target) == {"type"}


def _check_filters(filters: dict) -> None:
    assert isinstance(filters, dict), "filters: ожидался объект"
    assert set(filters) == FILTER_KEYS, f"filters: ключи {sorted(filters)}"
    session = filters["session"]
    if session is not None:
        assert isinstance(session, list) and session, "session: непустой список"
        for name in session:
            assert name in SESSION_NAMES, f"session={name!r} не из core/sessions"
    vol = filters["vol_bucket"]
    assert vol is None or vol in {"low", "mid", "high"}, vol
    trend = filters["trend"]
    assert trend is None or trend in {"with", "against"}, trend
    hour = filters["hour_utc"]
    if hour is not None:
        assert isinstance(hour, list) and hour, "hour_utc: непустой список"
        for h in hour:
            _int(h, "filters.hour_utc", 0, 23)
        assert len(set(hour)) == len(hour), "hour_utc: дубли"
    dow = filters["dow"]
    if dow is not None:
        assert isinstance(dow, list) and dow, "dow: непустой список"
        for d in dow:
            _int(d, "filters.dow", 1, 7)
        assert len(set(dow)) == len(dow), "dow: дубли"


def _check_symbols(symbols, entry_type: str) -> None:
    assert isinstance(symbols, list) and symbols, "symbols: непустой список"
    if symbols == ["ALL"]:
        pass
    else:
        assert "ALL" not in symbols, "ALL нельзя смешивать с конкретными символами"
        for sym in symbols:
            assert isinstance(sym, str) and sym in SYMBOLS, (
                f"symbol={sym!r} не из core/symbols.py"
            )
    if entry_type == "funding_extreme":
        assert symbols != ["ALL"], "funding_extreme — только крипто-символы"
        assert all(SYMBOLS[sym].get("crypto") for sym in symbols), (
            "funding_extreme допустим только для крипто-символов"
        )


# ── общие проверки реестра ──────────────────────────────────────────────────
def test_registry_size_and_unique_ids():
    files = _load_files()
    assert 24 <= len(files) <= 100, f"гипотез {len(files)}, нужно 24–100"
    ids = [data.get("id") for _, data in files]
    assert all(isinstance(x, str) and ID_RE.match(x) for x in ids), ids
    assert len(ids) == len(set(ids)), "дубли id в реестре"
    for path, data in files:
        assert data["id"] == path.stem, f"{path.name}: id не совпадает с именем файла"


@pytest.mark.parametrize(
    "path,data", _load_files(), ids=[p.name for p, _ in _load_files()]
)
def test_each_hypothesis_matches_contract(path: Path, data: dict):
    assert REQUIRED_KEYS <= set(data), f"{path.name}: нет ключей {REQUIRED_KEYS - set(data)}"
    assert isinstance(data["title"], str) and len(data["title"].strip()) >= 5
    assert isinstance(data["notes"], str) and len(data["notes"].strip()) >= 20

    assert data["family"] in FAMILIES, data["family"]
    assert data["horizon"] in HORIZONS, data["horizon"]
    assert data["tf"] in TFS, data["tf"]
    assert data["direction"] in DIRECTIONS, data["direction"]
    assert data["execution"] in EXECUTIONS, data["execution"]

    # семейство и горизонт согласованы с примитивом и ТФ
    entry = data["entry"]
    _check_entry(entry, data["tf"])
    assert data["family"] == ENTRY_FAMILY[entry["type"]], (
        f"{path.name}: family={data['family']} не соответствует "
        f"entry.type={entry['type']}"
    )
    if data["tf"] in {"15m", "1h"}:
        assert data["horizon"] == "intraday", f"{path.name}: {data['tf']} → intraday"
    else:
        assert data["horizon"] == "swing", f"{path.name}: {data['tf']} → swing"

    # стоп, цель, удержание, символы, фильтры
    _check_stop(data["stop"])
    _check_target(data["target"])
    hold = _int(data["hold_bars"], "hold_bars", 1, 240)
    if data["tf"] == "15m":
        assert hold <= 96, f"{path.name}: hold_bars={hold} больше суток на 15m"
    elif data["tf"] == "1h":
        limit = 240 if entry["type"] == "tsmom" else 48
        assert hold <= limit, (
            f"{path.name}: hold_bars={hold} больше {limit} на 1h"
        )
    elif data["tf"] == "4h":
        assert hold <= 60, f"{path.name}: hold_bars={hold} больше 10 суток на 4h"
    else:
        assert hold <= 10, f"{path.name}: hold_bars={hold} больше 10 дней на 1d"
    _check_symbols(data["symbols"], entry["type"])
    _check_filters(data["filters"])

    be = data.get("breakeven")
    if be is not None:
        assert set(be) == {"at_r", "offset_r"}, f"{path.name}: breakeven={be!r}"
        _num(be["at_r"], "breakeven.at_r", 0.05, 10.0)
        _num(be["offset_r"], "breakeven.offset_r", 0.0, 5.0)
        assert be["offset_r"] < be["at_r"], "breakeven.offset_r < at_r"

    assert isinstance(data["registered_at"], str)
    date.fromisoformat(data["registered_at"])  # валидная ISO-дата


def test_coverage_families_horizons_tfs_and_execution():
    hyps = _all_hypotheses()
    assert {h["family"] for h in hyps} >= {
        "breakout", "pullback", "momentum", "compression",
        "vwap", "mean_reversion", "funding",
    }
    assert {h["horizon"] for h in hyps} == {"intraday", "swing"}
    assert {h["tf"] for h in hyps} == {"15m", "1h", "4h", "1d"}

    makers = [h for h in hyps if h["execution"] == "maker_both"]
    assert 2 <= len(makers) <= 4, f"maker_both гипотез: {len(makers)}"
    assert any(
        h["stop"]["type"] == "atr_multiple" and h["stop"]["k"] >= 2.5
        for h in makers
    ), "нужен хотя бы один maker_both с широким стопом"

    # vwap_reclaim только 15m/1h; funding_extreme только крипта
    vwap = [h for h in hyps if h["entry"]["type"] == "vwap_reclaim"]
    assert vwap and all(h["tf"] in {"15m", "1h"} for h in vwap)
    funding = [h for h in hyps if h["entry"]["type"] == "funding_extreme"]
    assert funding and all(h["symbols"] == ["BTCUSD"] for h in funding)
    nowick = [h for h in hyps if h["entry"]["type"] == "no_wick_retest"]
    assert len(nowick) == 10 and all(h["stop"]["type"] == "candle_extreme" for h in nowick)
    assert all(h["entry"]["window_hours"] == 24 for h in nowick)
    be = [h for h in nowick if h.get("breakeven")]
    assert len(be) == 5 and all(h["breakeven"] == {"at_r": 0.5, "offset_r": 0.0} for h in be)
    poc = [h for h in hyps if h["entry"]["type"] == "poc_retest"]
    assert len(poc) == 4
    assert {h["entry"]["method"] for h in poc} == {"volume", "tpo"}
    assert all(h["target"]["type"] == "liquidity_extreme" for h in poc)
    specific = [h for h in hyps if h["symbols"] != ["ALL"]]
    assert all(all(s in SYMBOLS for s in h["symbols"]) for h in specific)
    crypto = [h for h in specific
              if all(SYMBOLS[s].get("crypto") for s in h["symbols"])]
    assert 2 <= len(crypto) <= 4, f"крипто-специфичных гипотез: {len(crypto)}"


def test_tsmom_preregistered_12_variants():
    hyps = _all_hypotheses()
    tsmom = [h for h in hyps if h["entry"]["type"] == "tsmom"]
    assert len(tsmom) == 12, f"TSMOM гипотез: {len(tsmom)}"
    assert {h["entry"]["lookback"] for h in tsmom} == {24, 72, 168, 240}
    assert {h["hold_bars"] for h in tsmom} == {24, 72, 168}
    combos = {(h["entry"]["lookback"], h["hold_bars"]) for h in tsmom}
    assert len(combos) == 12, "12 вариантов должны быть полной сеткой 4x3"
    for h in tsmom:
        assert h["id"] == f"h1_tsmom_lb{h['entry']['lookback']}_h{h['hold_bars']}"
        assert h["tf"] == "1h"
        assert h["symbols"] == ["ALL"]
        assert h["direction"] == "both"
        assert h["family"] == "momentum"
        assert h["horizon"] == "intraday"
        assert h["execution"] == "market"
        assert h["stop"] == {"type": "atr_multiple", "k": 1.5, "atr_period": 14}
        assert h["target"] == {"type": "none"}
        assert h["vol_scaling"] == {"vol_target": 0.10, "ewma_com": 60, "cap": 2.0}
        assert h["registered_at"] == "2027-01-02"
        assert "Pre-registered" in h["notes"]
    assert len(hyps) == 70


def test_filter_variants_cover_session_vol_and_trend():
    hyps = _all_hypotheses()
    filtered = [
        h for h in hyps
        if any(v is not None for v in h["filters"].values())
    ]
    assert len(filtered) >= 8, f"фильтров-вариантов: {len(filtered)}"

    sessions = {s for h in hyps for s in (h["filters"]["session"] or [])}
    assert {"london", "ny"} <= sessions, f"сессии в фильтрах: {sessions}"
    vols = {h["filters"]["vol_bucket"] for h in hyps if h["filters"]["vol_bucket"]}
    assert {"low", "mid", "high"} <= vols, f"vol_bucket: {vols}"
    trends = {h["filters"]["trend"] for h in hyps if h["filters"]["trend"]}
    assert {"with", "against"} <= trends, f"trend: {trends}"

    # фильтры-варианты относятся минимум к 4 разным базовым идеям
    bases = {
        (h["family"], h["tf"], h["entry"]["type"])
        for h in filtered
    }
    assert len(bases) >= 4, f"базовых идей с фильтрами: {bases}"


def test_readme_mentions_every_id_and_run_command():
    assert README.is_file(), "нет hypotheses/README.md"
    text = README.read_text(encoding="utf-8")
    hyps = _all_hypotheses()
    ids = {h["id"] for h in hyps}
    for hid in sorted(ids):
        assert f"`{hid}`" in text, f"README не упоминает {hid}"
    assert "python -m liquidity_desk.desk.hypotheses run" in text

    table_ids = set(re.findall(r"^\|\s*`([a-z0-9_]+)`\s*\|", text, flags=re.M))
    assert table_ids == ids, (
        f"таблица README не совпадает с файлами: "
        f"лишние={sorted(table_ids - ids)}, пропущены={sorted(ids - table_ids)}"
    )
