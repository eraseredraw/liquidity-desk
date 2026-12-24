# AI AND ORACLE REPORT

**Дата:** 2026-12-24  
**Задача:** STEP 7 — аудит AI агентов и Oracle, измерение вклада.

## 1. Инвентарь агентов (без увеличения количества)

| Агент | Роль | Inputs→Outputs | Оценка |
|---|---|---|---|
| `llm/verdict.py` | market-wide advisory verdict | thesis snapshot → structured verdict JSON, cache 15m, cascade NeuroAPI/OpenRouter | WORKING advisory; latency documented (503-cascade поведение) |
| `llm/assistant_forecast.py` | deterministic forecast | AnalysisContext → bias/conviction/scenario probs/zones | WORKING; probs явно помечены «не калиброваны» |
| `llm/verdict_review.py` | post-mortem | verdict_log → review summaries | WORKING |
| `llm/llm_review.py` | bull/bear/judge review | signal → artifact в agent_events | WORKING при настроенном router; честный skip `no_llm_router` |
| `trading/agent_loop.py` | deterministic orchestration | symbol/config → routing/plan/signals/trace | WORKING |
| `llm/oracle.py` | grades old advice vs fact | advice markdown + candles → winrate/zone reach/expectancy | WORKING |
| `trading/calibration.py` | prediction calibration | verdict_log → Brier/reliability/conviction bins | WORKING, low_data flags |

## 2. Границы полномочий (проверены)

- AI **не имеет order authority**: paper ордер открывает только владелец или
  opt-in Risk-Engine путь; `paper_engine.py:3-10`, `strategy_research.oracle_feedback`
  (`ai_order_authority=False`).
- LLM review не меняет сигналы: `agent_loop._run_llm_reviews` — downstream
  reviewer only, ошибки не ломают цикл.
- Skip события честные: router не настроен → `llm_review_skipped/no_llm_router`,
  не исключение (`llm_review.py:122-133`).
- Prices не изобретаются: forecast без coverage → skip с reason
  (`assistant_forecast._measurable`); stale snapshot → прогноз не записывается.

## 3. Evidence quality / измерение

**Существует:**
- `calibration.py`: Brier по 3 классам, Wilson-интервалы по conviction bins,
  reliability rows, `low_data` при n<10; replay-журнал читается отдельно от
  live — механика не смешивается с живыми прогнозами.
- `oracle.py`: zone reach / action winrate / expectancy по прошлым советам,
  cache в `oracle.json`, отчёт с disclaimer.
- `verdict_log`: snapshot SHA-256, outcomes 1/3/5d, assistant forecasts
  graded по elapsed hourly bars.
- Исторический replay (доки): Brier 0.2273, hit-rate по символам — зафиксировано
  как прошлое наблюдение, не claim.

**Отсутствует (зафиксировано как gap):**
- Preregistered with/without-agent A/B — нет изолированного вклада каждого
  агента; recommendation P2-5 в плане.
- False positive/negative contribution и useful rejection rate per stage.
- Automated agent-quality regression gate в CI.

## 4. Дублирование

- `mem_*` helper продублирован в 5 модулях (`journal`, `llm_review`, `oracle`,
  `advice`, `signals_watch`) — guarded optional `mempalace`; консолидация
  в `core/mem.py` — P3.
- `verdict.py` vs `assistant_forecast.py` — пересекающиеся bias/scenario
  выводы из одного snapshot; не слиты сознательно (разные источники: LLM vs
  deterministic), но расхождения не автоматически сверяются.
- Agent count **не увеличивался**; упрощение/отключение возможно только после
  A/B (не выполнялось — нет данных).

## 5. Безопасность

- Нет обязательных платных LLM: OpenRouter-free/local — опция; NeuroAPI —
  optional paid, не requirement.
- Промпт-инъекции: внешние заголовки/сентимент передаются как data в
  помеченном блоке с инструкцией не считать указаниями (`verdict.py:16-19`).

## 6. Тесты

`test_assistant_forecast.py` (9), `test_llm_review_pipeline.py` (5),
`test_verdict_archive.py` (28), `test_verdict_review.py` (3),
`test_calibration.py` (5), `test_agents_api.py` (4) — зелёные в полном
прогоне (608 passed).
