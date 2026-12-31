# Карта документации Liquidity Desk

Дата ревизии: 2026-12-31. Здесь только навигация; исторические отчёты не переписаны и не удалены.

## Single source of truth

Текущий статус, принятые решения и ближайшие шаги живут только в:
[README проекта](../README.md), [PRODUCT_SPEC.md](PRODUCT_SPEC.md),
[PROGRESS.md](PROGRESS.md), [TASKS.md](TASKS.md),
[STRICT_TODO.md](STRICT_TODO.md), [PRIORITY_TRADING_INTELLIGENCE.md](PRIORITY_TRADING_INTELLIGENCE.md),
[CLEANUP_REPORT.md](CLEANUP_REPORT.md) и [CHANGELOG](../CHANGELOG.md).
Остальные документы — технические контракты или исторические отчёты; если
они расходятся с перечисленными выше, верны перечисленные выше.
[POSITION_MANAGEMENT_SPEC.md](POSITION_MANAGEMENT_SPEC.md) — design-only, не в
активном backlog.

## Начать здесь

1. [README проекта](../README.md) — что это, быстрый запуск, честный статус.
2. [PRODUCT_SPEC.md](PRODUCT_SPEC.md) — цель продукта, capability map, критерии готовности и вопросы владельцу.
3. [PROGRESS.md](PROGRESS.md) — короткий журнал: что сделано, чем проверено, что дальше.
4. [TASKS.md](TASKS.md) — журнал выполненных работ и текущий фокус.
5. [PRIORITY_TRADING_INTELLIGENCE.md](PRIORITY_TRADING_INTELLIGENCE.md) — действующий приоритет исследований.
6. [ROADMAP.md](ROADMAP.md) — направление развития (частично историческое; сверяться с PRODUCT_SPEC/TASKS).
7. [CLEANUP_REPORT.md](CLEANUP_REPORT.md) — итог чистки 31.12.2026: F1 measured costs, удалённое/помеченное, проверки.
8. [CHANGELOG.md](../CHANGELOG.md) — краткая история изменений по датам.
9. `python3 scripts/doctor.py` — read-only проверка: что работает, что блокирует real-money live.

## Актуальные технические документы

- [SYSTEM_BRIEF.md](SYSTEM_BRIEF.md) — **legacy-бриф**, помечен как superseded; фактический стек — в README/PRODUCT_SPEC.
- [ENGINE.md](ENGINE.md) — сигнальный движок и уровни.
- [MARKET_DATA_ARCHITECTURE.md](MARKET_DATA_ARCHITECTURE.md) — провайдеры и данные.
- [DATA_INTEGRITY_REPORT.md](DATA_INTEGRITY_REPORT.md) — integrity/provenance слой.
- [RISK_ENGINE_REPORT.md](RISK_ENGINE_REPORT.md) — риск-контроли и гейты.
- [PAPER_TRADING_AND_BACKTEST_REPORT.md](PAPER_TRADING_AND_BACKTEST_REPORT.md) — paper/backtest допущения.
- [PHASE1_AUDIT.md](PHASE1_AUDIT.md), [PHASE2_STRATEGY_INTELLIGENCE.md](PHASE2_STRATEGY_INTELLIGENCE.md), [PHASE3_AUTONOMOUS_RESEARCH_LAB.md](PHASE3_AUTONOMOUS_RESEARCH_LAB.md) — Phase 1–3.
- [M15_STRATEGIES.md](M15_STRATEGIES.md) — внутридневные M15-стратегии (ORB, liquidity sweep, BOS+FVG, EMA pullback) и описательный ATR-импульс; research-only.
- [VEMBIT_LAYER.md](VEMBIT_LAYER.md) — разбор Vembit, отдельный research-слой 15 стратегий, статистика train/OOS, bootstrap-аудит (все CI включают 0), walk-forward из 3 фолдов, проверка на виртуальной paper-системе и 0.01-лот/депозиты; вторая волна ресёрча (H1 2y + M15 60d, 0 strict survivors, watchlist v_ichimoku_cloud_breakout) — NO-GO для промоушена.
- [M5_SNIPER_RESEARCH.md](M5_SNIPER_RESEARCH.md) — offline-проверка M5 BOS sniper на 10 символах, bootstrap-аудит, paper replay OOS и NO-GO для активных алертов.
- [D1_BREAKOUT_STRATEGY.md](D1_BREAKOUT_STRATEGY.md) — дневной Donchian-20 breakout: статистика train/OOS, ограничения, график и Telegram-алерты.
- [MTF_SIGNALS.md](MTF_SIGNALS.md) — M15 ORB research/paper-сигналы, счёт `intraday`, ограничения.
- [MTF_VALIDATION.md](MTF_VALIDATION.md) — честная OOS-проверка H4/H1/M15 моделей и гейтинг live-сканера.
- [LEGACY_PAGES.md](LEGACY_PAGES.md) — активные маршруты и помеченные legacy-страницы.
- [DESIGN_PASS.md](DESIGN_PASS.md) — современный визуальный слой, установленные design-скиллы и проверка UI.
- [TRADING_SKILLS_RESEARCH.md](TRADING_SKILLS_RESEARCH.md) — обзор публичных трейдерских Agent Skills; quant-foundations и design-скиллы установлены в проектный scope.
- [UI.md](UI.md), [UI_UX_REDESIGN_PLAN.md](UI_UX_REDESIGN_PLAN.md) — UI-контракты и планы.
- [CONFIG.md](CONFIG.md), [COSTS.md](COSTS.md), [ALERTS.md](ALERTS.md), [MT5_EXPORT_GUIDE.md](MT5_EXPORT_GUIDE.md).
- [POSITION_MANAGEMENT_SPEC.md](POSITION_MANAGEMENT_SPEC.md) — design-only спецификация (partial TP/trailing), не в активном backlog.
- [SIGNALS_UPDATE.md](SIGNALS_UPDATE.md), [SESSION_REPORT_F9.md](SESSION_REPORT_F9.md), [SESSION_REPORT_F9b.md](SESSION_REPORT_F9b.md) — валидация; **F9/F9b NO-GO immutable**.

## Реестры и аудиты

- [REPOSITORY_STATE_REPORT.md](REPOSITORY_STATE_REPORT.md) — сверка docs vs code на 24.12.2026 (часть пунктов уже закрыта).
- [master_audit/R13_priority_matrix.md](master_audit/R13_priority_matrix.md) — матрица приоритетов; статусы устарели, сверяться с TASKS/R15.
- [master_audit/R14_next_task.md](master_audit/R14_next_task.md), [master_audit/R15_changes_for_handoff.md](master_audit/R15_changes_for_handoff.md) — handoff после integrity/paper loop.
- [OVERNIGHT_MASTER_REPORT.md](OVERNIGHT_MASTER_REPORT.md), [OVERNIGHT_ARCHITECTURE_MAP.md](OVERNIGHT_ARCHITECTURE_MAP.md) — ночной этап.

## Исторические отчёты (не source of truth)

Файлы `SESSION_REPORT_*.md`, `master_audit/R01..R12`, `*_REPORT.md`, `*_AUDIT.md`,
`TODO_UNCENSORED.md`, `PLAN.md`, `CHECKLIST.md` — хронология решений и доказательства.
Они полезны для контекста, но текущий статус/план — только в README, PRODUCT_SPEC, TASKS и
PRIORITY_TRADING_INTELLIGENCE. Не переписывать исторические отчёты; новые решения — отдельными записями.

## Тесты

- [tests/CATALOG.md](../tests/CATALOG.md) — краткое описание всех тестов.
- `python3 scripts/doctor.py --json` — машинная сводка готовности продукта и блокеров.
- `python3 scripts/test_catalog.py run <module>` — запуск только связанных тестов.
- `python3 scripts/test_catalog.py check` — проверка свежести каталога.
