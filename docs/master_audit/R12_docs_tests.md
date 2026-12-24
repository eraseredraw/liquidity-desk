# REPORT 12 — DOCUMENTATION AND TEST AUDIT

## Тесты (текущие, верифицированы в этой сессии)

| Проверка | Результат |
|---|---|
| `pytest --collect-only -q` | **611 collected** |
| Полный `pytest -q` (последний полный прогон, HEAD `c5525c7`) | **608 passed, 2 skipped, 1 failed** |
| Единственный fail | `test_ui_shell.py::test_asset_routes_serve_f11_files` — известный Windows CRLF/LF байт-compare UI-asset (несвязанный с торговым ядром; baseline задокументирован в `NEXT_STAGE_IMPLEMENTATION_PLAN.md` P3-4) |
| `ruff check .` | **All checks passed** |
| Node render tests | 11/11 OK (последний прогон) |
| CI | активен `ci.yml` (push/PR main; offline-safe: `-m "not slow"`, ignore market_quotes; config stub); `tests.yml` DEPRECATED (dispatch-only) |

**Расхождение счётчиков разрешено:** README ранее говорил 338 (устарело),
исторические отчёты F9/F9b — 356/426 (снимки своего времени; исторические
отчёты не переписываются). Текущее каноничное значение: **611 collected /
608 passed** — уже отражено в README строка 182. Правило закреплено: «никогда
не сообщать старые результаты тестов как текущие».

**Offline mocks vs network:** все provider-тесты — offline fixtures
(`_FETCH_OVERRIDE`); сетевая работоспособность Yahoo/Kraken/TD в этой сессии
UNVERIFIED (статусы из зафиксированных проверок 24.11 в коде/README).
`test_market_quotes_api.py` в CI исключён именно как network-dependent.

## Документация: противоречия и устаревшее

| Документ | Проблема | Статус |
|---|---|---|
| `docs/SYSTEM_BRIEF.md` | описывает **другую систему** (ES/NQ futures, stdlib webui, папка `trading/core/`) — наследие исходного проекта | УСТАРЕВШЕЕ; не использовать как спецификацию. Замена: `docs/CURRENT_ARCHITECTURE_AUDIT.md` + `docs/TARGET_SYSTEM_ARCHITECTURE.md` |
| `docs/UI.md`, `docs/LAYOUT.md` | частично устарели (не знают `/strategy`, `/research`; `/tv` уже редирект) | PARTIALLY OUTDATED |
| `docs/PLAN.md`, `docs/CHECKLIST.md`, `SESSION_REPORT_*` | исторические снимки; местами противоречат текущей очереди | HISTORICAL — не переписывать, ссылаться с оглядкой на дату |
| README.md | обновлён 2026-12-24 (611 тестов, stale-snapshot статус, ссылки на отчёты) | CURRENT |
| `PRIORITY_TRADING_INTELLIGENCE.md` | действующее направление — подтверждено актуальным | CURRENT (authoritative) |
| Duplicate docs | 3 аудита за 24 ч перекрываются по scope; 16+9+2 отчётов | признано; консолидация ниже |

## Рекомендации консолидации (не выполнены в read-only режиме)

1. **Authoritative current architecture:** `CURRENT_ARCHITECTURE_AUDIT.md`
   (+ `TARGET_SYSTEM_ARCHITECTURE.md` для целевой). SYSTEM_BRIEF пометить
   «HISTORICAL — superseded» banner'ом (не удалять).
2. **Authoritative priority:** `PRIORITY_TRADING_INTELLIGENCE.md` остаётся
   главным; `NEXT_STAGE_IMPLEMENTATION_PLAN.md` — конкретная очередь.
3. **Phase status tracker:** единый `docs/PHASE_STATUS.md` (Phase 1/2/3/Audit
   статусы) вместо разброса по отчётам.
4. **Historical index:** `docs/HISTORY_INDEX.md` со списком session reports и
   датами валидности.
5. `/tv` route vs `web/tradingview.html`: файл-сирота — пометить в UI-доках
   как удалённый route (удаление файла — после вашего одобрения).
