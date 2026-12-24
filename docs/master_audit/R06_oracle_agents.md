# REPORT 6 — ORACLE AND AGENT AUDIT

**Полная версия:** [`docs/AI_AND_ORACLE_REPORT.md`](../AI_AND_ORACLE_REPORT.md).

## Инвентарь (фактический)

| Агент | Реализация | Статус | Проверка |
|---|---|---|---|
| Oracle (`llm/oracle.py`) | grades old advice vs fact (zone reach, action winrate, expectancy) | **WORKING** | `oracle_report.json` кэш, disclaimer |
| E3/Bull/Bear/Judge (`llm/llm_review.py`) | bull/bear/judge artifact → agent_events.jsonl | **WORKING** при настроенном router; честный skip `no_llm_router` | `emit_llm_review_skipped` |
| Market verdict (`llm/verdict.py`) | advisory verdict over thesis snapshot, cascade NeuroAPI/OpenRouter, cache 900s | **WORKING advisory** | latency/503 поведение задокументировано в коде |
| Assistant forecast (`assistant_forecast.py`) | deterministic (без LLM): bias/conviction/scenario probs/zones | **WORKING**; probs помечены «не калиброваны» | skip при no coverage/stale |
| Verdict review (`verdict_review.py`) | post-mortem прогнозов | WORKING | — |
| Planner/Evaluator/Sentinel (`agent_loop.py`, `sentinel.py`) | deterministic routing→plan→steps→trace | WORKING | trace-тесты |
| Calibration (`calibration.py`) | Brier/reliability/conviction bins, low_data flags | WORKING | MIN_SAMPLE=10 gate |

## Замеры вклада

**Существует:** Brier calibration (исторический replay: 0.2273 — зафиксировано
как наблюдение), zone reach/action winrate по Oracle, conviction bins с Wilson.

**Не существует (ключевой пробел):** preregistered **with/without-agent A/B**.
Incremental value агентов не измерен — нельзя утверждать, что AI улучшает
решения. Это осознанный gap, рекомендация P2-5 в очереди (исследование через
Research Lab kind), не скрыт.

## Границы (проверены)

- AI **не имеет order authority**: paper ордер — только владелец или opt-in
  Risk-Engine путь; `ai_order_authority=False` во всех Phase 2/3 API.
- Цены не изобретаются: `_measurable()` guard; stale snapshot → прогноз не пишется.
- LLM review не меняет сигналы (downstream reviewer only).
- Платные сервисы: NeuroAPI optional, не requirement; OpenRouter-free/local —
  опция.

## Placeholder-агенты

Ни один агент не является «бумажным» — все имеют реализацию и события в
логах. Дублирование: `mem_*` в 5 модулях (P3), пересечение verdict vs
assistant_forecast (сознательное: разные источники, но расхождения не
сверяются автоматически).
