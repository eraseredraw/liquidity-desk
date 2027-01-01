"""rulebook.py — библиотека правил движения цены как проверяемых гипотез.

Правила соответствуют реальным стратегиям репозитория:
- d1_breakout — Donchian-20 пробой D1 (trading/d1_breakout.py);
- orb_m15 — M15 Opening Range Breakout 07:00 UTC (trading/mtf_signals.py);
- signals_log_a/b/c — тиражи журнала сигналов (core/signals_log.py);
- pyramid_v1 — разгон/цепочка E5b (trading/chain.py, HOME-9 §4).

Статус считается из accuracy: active -> active, no_edge -> retired,
insufficient/probation -> probation. Нет статистики -> probation.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from liquidity_desk.desk.accuracy import aggregate_by_rule, group_verdicts
from liquidity_desk.desk.models import Rule, iso_utc

RULE_SEEDS = [
    {
        "id": "d1_breakout", "version": "1", "name": "D1 Donchian-20",
        "hypothesis": "Закрытие дневного бара выше 20-дневного максимума (ниже минимума) продолжает движение в сторону пробоя.",
        "mechanism": "Пробой экстремума диапазона выбивает стопы и привлекает momentum-поток; цель 4R покрывает издержки.",
        "conditions": "Последний закрытый D1 бар: close > max(high[-21:-1]) -> long; close < min(low[-21:-1]) -> short; ATR(14) > 0.",
        "target_rule": "Цель = entry + 4R (R = |entry - stop|).",
        "invalidation_rule": "Стоп = entry - 2*ATR(14) (зеркально для short); окно 20 торговых дней.",
        "window_bars": 20, "tf": "1d",
    },
    {
        "id": "orb_m15", "version": "1", "name": "ORB M15",
        "hypothesis": "Пробой диапазона первых 15 минут после 07:00 UTC (лондонское открытие) продолжается в течение сессии.",
        "mechanism": "Ордера на открытии Лондона снимают ликвидность по краям диапазона; за пробоем стоят стопы и momentum-поток.",
        "conditions": "Закрытый M15 бар после 07:00 UTC пробивает high/low opening range 07:00-07:15 UTC; стоп за противоположной стороной диапазона.",
        "target_rule": "Цель = rr * R по геометрии сетапа.",
        "invalidation_rule": "Стоп = противоположная граница диапазона/буфера; окно 32 бара M15.",
        "window_bars": 32, "tf": "15m",
    },
    {
        "id": "liquidity_sweep_m15", "version": "1", "name": "Liquidity Sweep M15",
        "hypothesis": "Снятие локального экстремума и возврат цены в диапазон дают отскок в противоположную сторону.",
        "mechanism": "Стопы за экстремумом выбиваются, ликвидность собирается, затем цена возвращается к равновесию.",
        "conditions": "Закрытый M15 бар снимает свип-экстремум и закрывается обратно в диапазоне; стоп за экстремумом свипа.",
        "target_rule": "Цель = tp_r * R по геометрии сетапа (по умолчанию 2R).",
        "invalidation_rule": "Стоп за экстремумом свипа; окно 32 бара M15.",
        "window_bars": 32, "tf": "15m",
    },
    {
        "id": "bos_fvg_retest_m15", "version": "1", "name": "BOS + FVG Retest M15",
        "hypothesis": "Пробой структуры (BOS) с последующим ретестом имбаланса FVG продолжает импульс.",
        "mechanism": "BOS подтверждает слом структуры; FVG выступает зоной поддержки/сопротивления для входа на ретесте.",
        "conditions": "Закрытый M15 бар пробивает swing-уровень (BOS), затем ретест FVG-зоны; стоп за swing-уровнем.",
        "target_rule": "Цель = tp_r * R по геометрии сетапа (по умолчанию 2R).",
        "invalidation_rule": "Стоп за swing-уровнем/FVG; окно 32 бара M15.",
        "window_bars": 32, "tf": "15m",
    },
    {
        "id": "ema_pullback_m15", "version": "1", "name": "EMA Pullback M15",
        "hypothesis": "Откат к быстрой/медленной EMA в тренде продолжается в сторону тренда.",
        "mechanism": "Тренд задаёт направление, откат к EMA даёт вход с коротким стопом за локальным экстремумом.",
        "conditions": "Закрытый M15 бар: EMA fast выше/ниже EMA slow, откат к EMA и разворотный бар; стоп за low/high бара.",
        "target_rule": "Цель = tp_r * R по геометрии сетапа (по умолчанию 2R).",
        "invalidation_rule": "Стоп за low/high бара (буфер 0.1 ATR); окно 32 бара M15.",
        "window_bars": 32, "tf": "15m",
    },
    {
        "id": "session_extreme_raid", "version": "1",
        "name": "Рейд азиатского экстремума M15",
        "hypothesis": "Снятие хая или лоя азиатского диапазона в окне открытия Лондона с возвратом закрытия внутрь диапазона разворачивает цену обратно.",
        "mechanism": "На открытии Лондона снимают стопы за экстремумом азиатского диапазона; возврат закрытия внутрь диапазона показывает, что пробой был ложным, и запускает движение к противоположной стороне.",
        "conditions": "Азиатский диапазон 00:00–07:00 UTC (high/low, минимум 8 баров); в окне 07:00–10:00 UTC закрытый M15 бар пробивает high/low диапазона и закрывается обратно внутрь; стоп за экстремумом бара рейда + 0.1×ATR(14).",
        "target_rule": "Цель = 1.5R от входа по open следующего бара.",
        "invalidation_rule": "Стоп за экстремумом бара рейда (буфер 0.1×ATR(14)); окно 20 баров M15, одна сделка в сутки.",
        "window_bars": 20, "tf": "15m",
    },
    {
        "id": "equal_highs_lows_sweep", "version": "1",
        "name": "Свип равных хаёв/лоёв M15",
        "hypothesis": "Снятие равных хаёв или лоёв, подтверждённых двумя свингами, с возвратом закрытия за уровень разворачивает цену.",
        "mechanism": "Равные экстремумы — скопление стопов; снятие уровня выбивает поздних покупателей/продавцов, а возврат закрытия показывает, что ликвидность собрана.",
        "conditions": "Строгие свинги с подтверждением через 2 бара (swing_k=2); ≥2 подтверждённых свинга в пределах 0.1×ATR(14) и не старше 48 баров; закрытый M15 бар снимает уровень и закрывается обратно; стоп за экстремумом + 0.1×ATR(14).",
        "target_rule": "Цель = 1.5R от входа по open следующего бара.",
        "invalidation_rule": "Стоп за экстремумом свипа (буфер 0.1×ATR(14)); окно 24 бара M15, пауза 8 баров между сигналами.",
        "window_bars": 24, "tf": "15m",
    },
    {
        "id": "vwap_reclaim", "version": "1",
        "name": "Возврат к VWAP M15",
        "hypothesis": "Прокол сессионного VWAP и возврат закрытием за него разворачивает цену к средневзвешенному уровню.",
        "mechanism": "Отклонение от сессионного VWAP выкупается: закрытие обратно за VWAP показывает перевес покупателей/продавцов и тянет цену к среднему.",
        "conditions": "Сессионный VWAP (typical price × volume, сброс в 07:00 UTC); закрытый M15 бар прокалывает VWAP и закрывается обратно за него (зеркально для шорта); только инструменты с надёжным объёмом (≥80% баров с volume>0).",
        "target_rule": "Цель = 1.5R от входа по open следующего бара.",
        "invalidation_rule": "Стоп за экстремумом бара (буфер 0.1×ATR(14)); окно 24 бара M15, пауза 4 бара.",
        "window_bars": 24, "tf": "15m",
    },
    {
        "id": "signals_log_a", "version": "1", "name": "Журнал сигналов · тираж A",
        "hypothesis": "Сигналы движка с пройденным холдаутом и без вето дают положительное ожидание на горизонте 20 дней.",
        "mechanism": "Согласованные старшие ТФ + вход движка у зоны ликвидности; тираж A — вход, а не наблюдение.",
        "conditions": "Тираж A из signals_log: движок дал buy/sell, holdout_ok=true, вето нет, зона в пределах порога.",
        "target_rule": "Цель = геометрия движка или зоны (TP из записи).",
        "invalidation_rule": "SL из геометрии записи; окно 20 дневных баров.",
        "window_bars": 20, "tf": "1d",
    },
    {
        "id": "signals_log_b", "version": "1", "name": "Журнал сигналов · тираж B",
        "hypothesis": "Точка рядом: направление есть и зона в 1 ATR, но движок ещё молчит — раннее наблюдение может отрабатывать.",
        "mechanism": "Цена подходит к зоне ликвидности; вероятен отскок/реакция без подтверждения движка.",
        "conditions": "Тираж B из signals_log: направление есть, зона в пределах 1 ATR, движок молчит.",
        "target_rule": "Цель = TP геометрии зоны.",
        "invalidation_rule": "SL геометрии зоны; окно 20 дневных баров.",
        "window_bars": 20, "tf": "1d",
    },
    {
        "id": "signals_log_c", "version": "1", "name": "Журнал сигналов · тираж C",
        "hypothesis": "Наблюдение: направление есть, но зона далеко или холдаут не пройден — статистика отдельно от A/B.",
        "mechanism": "Без подтверждения движка и близкой зоны — только наблюдение; измеряется, чтобы не смешивать с A/B.",
        "conditions": "Тираж C из signals_log: направление есть, зона далеко или holdout не пройден.",
        "target_rule": "TP геометрии записи (если есть).",
        "invalidation_rule": "SL геометрии записи (если есть); окно 20 дневных баров.",
        "window_bars": 20, "tf": "1d",
    },
    {
        "id": "pyramid_v1", "version": "1", "name": "Разгон pyramid-v1 / E5b chain",
        "hypothesis": "Пирамидинг по тренду (аддоны на +1R/+2R, BE/ratchet) улучшает ожидание корзины при риске на стопах <= 1R.",
        "mechanism": "Позиционный менеджмент поверх сигнала: перенос стопа в БУ после +1R, положительный лок и убывающие аддоны 0.5/0.25 лота в сторону движения.",
        "conditions": "Только по закрытым барам, исполнение на следующем открытии; BE/аддоны при measured=false fail-closed (расчёт/показ без исполнения).",
        "target_rule": "Цель базового сигнала; трейл по структуре/ATR после +2R (ratchet-only).",
        "invalidation_rule": "Общий стоп корзины; gap stress до исходного SL; лимит риска на стопах 1R; event lock.",
        "window_bars": 32, "tf": "15m",
    },
    {
        "id": "positive_risk_pyramid", "version": "1",
        "name": "Positive-risk pyramid-v1 (replay)",
        "hypothesis": "Перенос стопа в БЕ после +1R и убывающие аддоны 0.5/0.25 на +1R/+2R дают положительный лок и улучшают ожидание корзины при риске на стопах <= 1R.",
        "mechanism": "Позиционный менеджмент поверх исторических сигналов: BE, ratchet лока +0.25R, трейл после +2R; исполнение только по закрытым барам, next-open fill.",
        "conditions": "Исторические сигналы (source=backtest) всех правил; replay pyramid-v1; BE/аддоны в paper fail-closed при measured=false.",
        "target_rule": "Цель базового сигнала; basket R считается по всем ногам корзины.",
        "invalidation_rule": "Общий стоп корзины; gap stress до исходного SL; риск на плановых стопах <= 1R; таймаут окна сигнала.",
        "window_bars": 32, "tf": "15m",
    },
]

_RULE_BY_ID = {r["id"]: r for r in RULE_SEEDS}


def _status_from_verdict(verdict: str | None, has_stats: bool) -> str:
    if not has_stats:
        return "probation"
    if verdict == "active":
        return "active"
    if verdict == "no_edge":
        return "retired"
    return "probation"


def _status_from_groups(groups: list[dict], stats: dict | None) -> str:
    """Статус правила агрегируется из групп rule × symbol × tf (backtest)."""
    if not stats or not stats.get("n"):
        return "probation"
    verdicts = [g.get("verdict") for g in groups]
    if any(v == "active" for v in verdicts):
        return "active"
    if verdicts and all(v == "no_edge" for v in verdicts):
        return "retired"
    return "probation"


def get_rulebook(signals: list[dict] | None = None, *, now: Any = None,
                 ramp_stats: dict | None = None) -> dict:
    sigs = signals or []
    agg = aggregate_by_rule(sigs, source="backtest")
    now_iso = iso_utc(now or datetime.now(timezone.utc))
    rules = []
    for seed in RULE_SEEDS:
        groups = []
        if seed["id"] == "positive_risk_pyramid":
            rs = ramp_stats if isinstance(ramp_stats, dict) else {}
            n = int(rs.get("closed") or 0)
            if n:
                stats = {
                    "n": n,
                    "hit_rate": rs.get("hit_rate"),
                    "oos_n": int(rs.get("oos_n") or 0),
                    "oos_hit_rate": rs.get("oos_hit_rate"),
                    "avg_r": rs.get("avg_r"),
                    "verdict": rs.get("verdict") or "insufficient",
                    "caveat": rs.get("caveat"),
                }
                has_stats = True
            else:
                stats = None
                has_stats = False
        else:
            stats = agg.get(seed["id"])
            has_stats = bool(stats and stats.get("n"))
            groups = group_verdicts(sigs, seed["id"], source="backtest")
        if seed["id"] == "positive_risk_pyramid":
            status = _status_from_verdict(stats.get("verdict") if stats else None,
                                          has_stats)
        else:
            status = _status_from_groups(groups, stats)
        rule = Rule(
            id=seed["id"], version=seed["version"], name=seed["name"],
            hypothesis=seed["hypothesis"], mechanism=seed["mechanism"],
            conditions=seed["conditions"], target_rule=seed["target_rule"],
            invalidation_rule=seed["invalidation_rule"],
            window_bars=seed["window_bars"], tf=seed["tf"],
            status=status,
            stats={
                "n": stats["n"] if stats else 0,
                "hit_rate": stats["hit_rate"] if stats else None,
                "oos_hit_rate": stats["oos_hit_rate"] if stats else None,
                "avg_r": stats["avg_r"] if stats else None,
                "oos_n": stats["oos_n"] if stats else 0,
                "verdict": stats["verdict"] if stats else "insufficient",
                "caveat": stats["caveat"] if stats else (
                    "нет данных replay pyramid-v1 — статистики нет"
                    if seed["id"] == "positive_risk_pyramid"
                    else "нет закрытых сигналов — статистики нет"),
            },
            updated_at_utc=now_iso,
        )
        rules.append(rule.to_dict())
    return {"generated_at_utc": now_iso, "rules": rules}


def rule_status(rule_id: str, signals: list[dict]) -> str:
    book = get_rulebook(signals)
    for r in book["rules"]:
        if r["id"] == rule_id:
            return r["status"]
    return "probation"
