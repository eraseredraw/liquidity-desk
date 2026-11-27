"""Пирамида: план аддонов, зафиксированный до выборки.

Проверяется не «выгодность» (её мерит журнал на закрытых сделках), а арифметика
правил: каждый блок несёт то же расстояние до своего стопа, что и первый вход,
поэтому пиковый риск счёта не растёт, а хвост гэпа — растёт, и он обязан быть
показан. Скобка правил (шаг, потолок аддонов, запас до цели) зафиксирована
24.11.2026; менять её после того, как увидишь исходы, нельзя — это и есть
подгонка, против которой вся петля измерения.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import advice  # noqa: E402


def test_long_three_r_gets_two_addons():
    p = advice.addon_plan(entry=1.10, sl=1.095, tp=1.115, side="long", risk_pct=1.0)
    assert p["n_addons"] == 2 and len(p["units"]) == 3
    assert [u["price"] for u in p["units"]] == [1.10, 1.105, 1.11]
    # стоп каждого нового блока — цена предыдущего входа: к моменту аддона тот
    # блок уже закрыт стопом в безубыток, поэтому риск счёта не удваивается
    assert [u["sl"] for u in p["units"]] == [1.095, 1.10, 1.105]
    assert all(u["risk_pct"] == 1.0 for u in p["units"])
    assert p["peak_risk_pct"] == 1.0
    assert p["tail_risk_pct"] == round(1.0 * advice.ADDON_TAIL_MULT, 2)


def test_short_is_mirrored_exactly():
    p = advice.addon_plan(entry=1.10, sl=1.105, tp=1.085, side="short", risk_pct=1.0)
    assert [u["price"] for u in p["units"]] == [1.10, 1.095, 1.09]
    assert [u["sl"] for u in p["units"]] == [1.105, 1.10, 1.095]


def test_headroom_rule_stops_addons_near_target():
    """RR 2R: второй аддон лёг бы в 0R от цели — правило запаса 0.5R его режет."""
    p = advice.addon_plan(entry=1.10, sl=1.095, tp=1.11, side="long", risk_pct=1.0)
    assert p["n_addons"] == 1 and len(p["units"]) == 2


def test_no_addons_when_target_is_one_r():
    p = advice.addon_plan(entry=1.10, sl=1.095, tp=1.105, side="long", risk_pct=1.0)
    assert p["n_addons"] == 0 and len(p["units"]) == 1


def test_event_lock_forbids_addons_but_keeps_entry():
    """Гэп через все стопы бьёт 1R+2R+3R = 6 рисков: рядом с high-impact событием
    аддоны запрещены, первый вход остаётся."""
    p = advice.addon_plan(entry=1.10, sl=1.095, tp=1.115, side="long",
                           risk_pct=1.0, event_lock=True)
    assert len(p["units"]) == 1 and p["n_addons"] == 0
    assert p["blocked"] and "6" in p["blocked"]


def test_geometry_on_wrong_side_returns_empty():
    assert advice.addon_plan(1.10, 1.095, 1.09, "long", 1.0) == {}
    assert advice.addon_plan(1.10, 1.105, 1.115, "short", 1.0) == {}


def test_missing_levels_return_empty_not_zero():
    """None остаётся None: ноль в уровне входа означает «цена 0», а не «нет данных»."""
    assert advice.addon_plan(None, 1.095, 1.115, "long", 1.0) == {}
    assert advice.addon_plan(1.10, None, 1.115, "long", 1.0) == {}
    assert advice.addon_plan(1.10, 1.10, 1.115, "long", 1.0) == {}   # R = 0
    assert advice.addon_plan(1.10, 1.095, 1.115, "long", 0) == {}


def test_rules_are_preregistered_and_visible():
    p = advice.addon_plan(1.10, 1.095, 1.115, "long", 1.0)
    assert "24.11.2026" in p["preregistered"]
    assert p["size_rule"]
    assert p["side"] == "long" and p["r"] == 0.005


def test_addon_cap_is_two():
    """Дальше двух блоков пирамида превращается в сетку: потолок жёсткий."""
    p = advice.addon_plan(1.00, 0.99, 1.20, "long", 1.0)
    assert len(p["units"]) == advice.ADDON_MAX + 1
