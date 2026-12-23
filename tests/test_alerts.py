"""Двухстадийная логика уведомлений: «будь готов» → точный вход → отбой.

Здесь нет сети и Telegram: evaluate() получает готовый снимок цен и состояние,
поэтому переходы прогоняются на фиксированных часах. Это ровно то, что легко
сломать: повторный GO, спам после отбоя, зависший PRE, предупреждение по зоне,
которую бар даже не тронул.
"""

import datetime as dt
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.trading.alerts as alerts  # noqa: E402

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _gates_allow_all(monkeypatch):
    """Механика pre/go/cancel не зависит от торговой политики: гейты
    (trading_gates, PLAN P2.2) здесь всегда открыты, их поведение покрыто
    отдельным tests/test_trading_gates.py."""
    import liquidity_desk.core.trading_gates as trading_gates
    monkeypatch.setattr(trading_gates, "is_enabled", lambda sym: True)
    monkeypatch.setattr(trading_gates, "gate_reason", lambda sym: None)


UTC = dt.timezone.utc
BAR = int(dt.datetime(2026, 12, 16, 10, 0, tzinfo=UTC).timestamp())
PRE_AT = dt.datetime(2026, 12, 16, 10, 58, tzinfo=UTC)
GO_AT = dt.datetime(2026, 12, 16, 11, 3, tzinfo=UTC)


def rows(path: list[float], start: int, amp: float = 0.3) -> list[dict]:
    return [{"t": start + i * 60, "o": p, "h": p + amp, "l": p - amp, "c": p}
            for i, p in enumerate(path)]


def hour_rows(close: float, start: int = BAR, earlier_hours: int = 3,
              base: float = 3690.0, step: float = 0.2, amp: float = 0.3,
              earlier: float = 3670.0) -> list[dict]:
    """Watched hour ends at `close`; earlier hours exist so ATR is computable."""
    pre = [earlier + i * (step / 3.0) for i in range(earlier_hours * 60)]
    path = [base + i * step for i in range(59)] + [close]
    return rows(pre, start - earlier_hours * 3600, amp) + rows(path, start, amp)


def quote(minute_rows: list[dict], price: float) -> dict:
    return {"ok": True, "price": price, "ts": minute_rows[-1]["t"], "minutes": minute_rows}


def zone(basis: str, level: float, side: str, prob: int = 62) -> dict:
    word = "ниже" if side == "down" else "выше"
    return {"basis": basis, "level": level, "direction_after_touch": side,
            "reaction_probability_pct": prob,
            "condition": f"касание {level} и закрытие H1 {word} уровня"}


def record(xau=3700.0, prob: int = 62, second: bool = False) -> dict:
    symbols = {"XAUUSD": {"price": 3699.0,
                          "reversal_zones": [zone("zone_above", xau, "down", prob)]}}
    if second:
        symbols["EURUSD"] = {"price": 1.0760,
                             "reversal_zones": [zone("zone_below", 1.0750, "up", prob)]}
    return {"id": "rec-1",
            "snapshot_at": dt.datetime(2026, 12, 16, 8, 0, tzinfo=UTC).isoformat(),
            "horizon_hours": 36, "symbols": symbols}


def cfg(symbols=("XAUUSD",), **over) -> dict:
    base = alerts.DEFAULT_CONFIG.copy()
    base.update({"symbols": list(symbols), "live_send": False, "pre_lead_min": 3,
                 "settle_min": 2, "tolerance_atr": 0.5, "cooldown_min": 45,
                 "min_prob_pct": 55, "max_pre_per_bar": 3,
                 "break_enabled": False,  # старые тесты проверяют пре/brake-логику отдельно
                 "equity": 1000, "risk_pct": 0.5})
    base.update(over)
    return base


def prices(**quotes) -> dict[str, dict]:
    return dict(quotes)


def test_pre_fires_only_inside_lead_window():
    q = quote(hour_rows(3698.0), 3699.0)
    state = {}
    c = cfg()
    assert alerts.evaluate(record(), prices(XAUUSD=q), state, c,
                          dt.datetime(2026, 12, 16, 10, 50, tzinfo=UTC)) == []
    late = alerts.evaluate(record(), prices(XAUUSD=q), state, c, PRE_AT)
    assert [e["kind"] for e in late] == ["pre"], "PRE не пришёл за 2 минуты до закрытия"
    assert state["XAUUSD"]["stage"] == "pre"
    assert alerts.evaluate(record(), prices(XAUUSD=q), state, c,
                          dt.datetime(2026, 12, 16, 10, 59, tzinfo=UTC)) == [], \
        "повторный PRE по тому же бару"


def test_no_pre_for_a_zone_the_bar_never_touched():
    """Бар болтается далеко над зоной шорта: «будь готов» было бы враньём."""
    q = quote(hour_rows(3605.0, base=3600.0), 3605.0)
    state = {}
    assert alerts.evaluate(record(), prices(XAUUSD=q), state, cfg(), PRE_AT) == []
    assert state["XAUUSD"]["stage"] is None


def test_low_probability_zone_does_not_disturb_the_phone():
    q = quote(hour_rows(3698.0), 3699.0)
    assert alerts.evaluate(record(prob=40), prices(XAUUSD=q), {}, cfg(), PRE_AT) == []


def test_pre_is_capped_per_bar():
    xau = quote(hour_rows(3698.0), 3699.0)
    eurusd = quote(hour_rows(1.0760, base=1.0700, step=0.0001, amp=0.0002, earlier=1.0600), 1.0760)
    events = alerts.evaluate(record(second=True), prices(XAUUSD=xau, EURUSD=eurusd), {},
                            cfg(symbols=("XAUUSD", "EURUSD"), max_pre_per_bar=1), PRE_AT)
    assert [e["kind"] for e in events] == ["pre"], "кап обязан оставить ровно одно предупреждение"


def test_go_after_confirmed_close_and_no_second_go():
    q = quote(hour_rows(3698.0), 3699.0)
    state = {}
    c = cfg()
    assert [e["kind"] for e in alerts.evaluate(record(), prices(XAUUSD=q), state, c, PRE_AT)] == ["pre"]
    go = alerts.evaluate(record(), prices(XAUUSD=quote(hour_rows(3698.0), 3698.0)), state, c, GO_AT)
    assert [e["kind"] for e in go] == ["go"], f"ожидали GO, получили {[e['kind'] for e in go]}"
    ev = go[0]
    assert ev["close"] == 3698.0 and ev["zone"]["side"] == "short"
    assert ev["atr"] > 0, "ATR не посчитан — рамка риска пустая"
    assert ev["stop"] > ev["close"] and ev["tp"] < ev["close"], "шорт: стоп выше, цель ниже"
    # На $1000 с риском 0.5% минимальные 0.01 лота золота стоят дороже риска:
    # лот обязан быть None, а сообщение — честно об этом говорить.
    assert ev["lot"] is None, "мелкий депозит не должен получать фиктивный лот"
    assert "0.01 лота" in alerts.render(ev, c)
    roomy = {"XAUUSD": {"record": "rec-1", "stage": "pre", "bar": BAR, "basis": "zone_above"}}
    big = alerts.evaluate(record(), prices(XAUUSD=quote(hour_rows(3698.0), 3698.0)), roomy,
                         cfg(equity=20000), GO_AT)
    assert [e["kind"] for e in big] == ["go"] and big[0]["lot"] >= 0.01, \
        "на депозите побольше лот обязан считаться"
    assert alerts.evaluate(record(), prices(XAUUSD=q), state, c,
                          dt.datetime(2026, 12, 16, 11, 57, tzinfo=UTC)) == [], \
        "правило уже сработало — повторных входов быть не должно"


def test_break_fires_on_zone_break_and_not_on_small_pullback():
    """Пробой зоны (failed support/resistance) → отдельное событиеbreak."""
    # Зона сверху (short): цена закрылась ВЫШЕ уровня + 0.5 ATR => пробой вверх => long
    state = {}
    c = cfg(break_enabled=True)
    # Сначала PRE у зоны (3699), затем بار закрылся far above (3720)
    alerts.evaluate(record(), prices(XAUUSD=quote(hour_rows(3698.0), 3699.0)), state, c, PRE_AT)
    assert state["XAUUSD"].get("bar") == BAR
    ev = alerts.evaluate(record(), prices(XAUUSD=quote(hour_rows(3720.0), 3720.0)),
                         state, c, GO_AT)
    assert [e["kind"] for e in ev] == ["break"], f"получили {[e['kind'] for e in ev]}"
    br = ev[0]
    assert br["break_side"] == "long" and br["stop"] < br["close"] < br["tp"]
    assert "ПРОБОЙ ЗОНЫ" in alerts.render(br, c)
    assert state["XAUUSD"]["stage"] == "break"
    # Повторного пробоя по тому же прогнозу не должно быть
    assert alerts.evaluate(record(), prices(XAUUSD=quote(hour_rows(3720.0), 3720.0)),
                           state, c, GO_AT) == []


def test_cancel_then_next_bar_can_warn_again_after_cooldown():
    q = quote(hour_rows(3711.0), 3711.0)
    state = {}
    c = cfg()
    alerts.evaluate(record(), prices(XAUUSD=quote(hour_rows(3698.0), 3699.0)), state, c, PRE_AT)
    cancel = alerts.evaluate(record(), prices(XAUUSD=q), state, c, GO_AT)
    assert [e["kind"] for e in cancel] == ["cancel"], "отбоя нет, хотя бар закрылся выше уровня"
    assert state["XAUUSD"]["stage"] == "cancel" and state["XAUUSD"]["bar"] is None

    next_bar = quote(hour_rows(3699.5, start=BAR + 3600), 3699.5)
    at = dt.datetime(2026, 12, 16, 11, 58, tzinfo=UTC)
    assert alerts.evaluate(record(), prices(XAUUSD=next_bar), state, cfg(cooldown_min=60), at) == [], \
        "после отбоя должна быть пауза, а не новый PRE"
    fresh = alerts.evaluate(record(), prices(XAUUSD=next_bar), state, cfg(cooldown_min=45), at)
    assert [e["kind"] for e in fresh] == ["pre"], "следующий бар обязан снова предупредить"


def test_new_forecast_supersedes_old_state():
    q = quote(hour_rows(3698.0), 3699.0)
    state = {"XAUUSD": {"record": "other", "stage": "go", "bar": BAR, "basis": "zone_above"}}
    events = alerts.evaluate(record(), prices(XAUUSD=q), state, cfg(), PRE_AT)
    assert [e["kind"] for e in events] == ["pre"], "новый предикт обязан сбросить старый статус"


def test_missing_closed_bar_is_retried_then_reported():
    """Грань UTC-суток: провайдер может ещё не отдать закрытый час.
    Решение обязано подождать, а не исчезнуть молча."""
    q = quote(rows([3700.0 + i * 0.05 for i in range(180)], BAR + 3600), 3709.0)
    state = {"XAUUSD": {"record": "rec-1", "stage": "pre", "bar": BAR, "basis": "zone_above"}}
    c = cfg()
    assert alerts.evaluate(record(), prices(XAUUSD=q), state, c, GO_AT) == [], \
        "рано: надо ждать данные, а не списывать бар"
    assert state["XAUUSD"]["bar"] == BAR, "наблюдение за баром сброшено раньше времени"
    late = alerts.evaluate(record(), prices(XAUUSD=q), state, c,
                          dt.datetime(2026, 12, 16, 11, 30, tzinfo=UTC))
    assert [e["kind"] for e in late] == ["nodata"], "после ожидания обязан быть nodata"
    assert state["XAUUSD"]["bar"] is None
    assert "данных нет" in alerts.render(late[0], c)


def test_market_is_not_polled_outside_the_window():
    c = cfg()
    assert not alerts.in_active_window(dt.datetime(2026, 12, 16, 10, 30, tzinfo=UTC), c)
    assert alerts.in_active_window(dt.datetime(2026, 12, 16, 10, 58, tzinfo=UTC), c)
    assert alerts.in_active_window(dt.datetime(2026, 12, 16, 11, 3, tzinfo=UTC), c)


def test_messages_read_as_two_steps():
    c = cfg()
    pre = alerts.render({"kind": "pre", "sym": "XAUUSD", "price": 3699.0, "atr": 6.0,
                        "bar": BAR, "minutes_left": 2.0,
                        "zone": {"basis": "zone_above", "level": 3700.0, "side": "short",
                                 "probability": 62,
                                 "condition": "касание 3700.0 и закрытие H1 ниже уровня"}}, c)
    assert "Ничего не делай" in pre and "Закрытие H1 через" in pre and "62%" in pre
    assert "ШОРТ (SELL)" in pre and "ВХОД ШОРТ (SELL)" in pre
    go = alerts.render({"kind": "go", "sym": "XAUUSD", "close": 3698.0, "bar": BAR,
                       "atr": 6.0, "stop": 3692.0, "tp": 3680.0, "lot": 0.09,
                       "drift_atr": 0.1, "price": 3698.0,
                       "zone": {"basis": "zone_above", "level": 3700.0, "side": "short",
                                "condition": "закрытие H1 ниже 3700.0"}}, c)
    assert "ВХОД ШОРТ" in go and "Лот: 0.09" in go and "не ордер" in go
    assert "ВХОД ШОРТ (SELL)" in go
    cancel = alerts.render({"kind": "cancel", "sym": "XAUUSD", "close": 3711.0, "bar": BAR,
                           "price": 3711.0,
                           "zone": {"basis": "zone_above", "level": 3700.0, "side": "short",
                                    "condition": "закрытие H1 ниже 3700.0"}}, c)
    assert "отбой" in cancel and "ШОРТ (SELL)" in cancel
    long_pre = alerts.render({"kind": "pre", "sym": "GBPJPY", "price": 206.7, "atr": 0.6,
                             "bar": BAR, "minutes_left": 2.0,
                             "zone": {"basis": "zone_below", "level": 206.6, "side": "long",
                                      "condition": "касание 206.6 и закрытие H1 выше уровня"}}, c)
    assert "ЛОНГ (BUY)" in long_pre and "ВХОД ЛОНГ (BUY)" in long_pre


def test_lot_matches_the_risk_setting():
    """Лот обязан держать риск в пределах процента, а минимальные 0.01 лота
    не должны тихо превышать риск."""
    lot = alerts.lot_for("EURUSD", 1.0760, 1.0720, 1000.0, 0.5, {})
    assert lot == 0.01
    assert 0.0040 * 100000 * lot <= 5.0 + 1e-6, "риск больше заданного"
    # 6 пунктов на золоте = $600 на лот: при риске $5 минимальный лот уже не влезает
    assert alerts.lot_for("XAUUSD", 3700.0, 3694.0, 1000.0, 0.5, {}) is None
