# TASKS — где мы находимся

Обновляется в каждой рабочей сессии. Формат: СДЕЛАНО / В РАБОТЕ / ЖДЁТ / ДАЛЕЕ.
Дата последней ревизии: 26.12.2026.

## АКТИВНЫЙ ПРИОРИТЕТ (2026-12-24)

См. [`PRIORITY_TRADING_INTELLIGENCE.md`](PRIORITY_TRADING_INTELLIGENCE.md) — он
задаёт текущий порядок работ и supersedes прежние backlog-приоритеты:

1. Качество данных и контроль stale/missing/inconsistent candles.
2. Аудит и проверка существующего signal engine; без дублирующего движка и подгонки HOLDOUT.
3. Полный paper lifecycle SINGLE ENTRY.
4. Безопасный paper lifecycle LOT ACCELERATION / E5b/E5c и сравнение с SINGLE ENTRY.
5. Измерение добавочной ценности Oracle/AI на независимых данных.
6. Воспроизводимый Paper Trading; автоматическая симуляция обеих стратегий пока не готова:
   `paper_engine.py` принимает явные ручные заявки, `paper_trading.py` не подключён.
7. Независимая статистическая проверка после реалистичных издержек; F9/F9b остаются NO-GO.

MQL5 Signals — сервис копирования чужих сделок, не источник котировок и не способ
повысить точность сам по себе. Его подписки и копирование сделок отложены. Возможный
MT5 data export остаётся необязательным исследовательским источником, без исполнения.

## СДЕЛАНО

- **Phase 1: Paper Core stabilization (24.12.2026).** `paper_engine.py` v2 хранит
  независимые счета `single_entry` и `lot_acceleration` (свой cash/equity/ордера/
  события/сигналы/статистика); v1 state мигрирует в памяти без перезаписи файла и
  потери открытой позиции. Ордер фиксирует неизменяемые `strategy`,
  `strategy_version`, `signal_id`, `signal`, `data_quality`. Добавлен opt-in
  paper-only `process_signal()` (по умолчанию выключен, `LD_PAPER_AUTO=1`) с
  обработкой opened/duplicate/conflict/expired/missed/rejected и
  восстановлением после рестарта. WebUI paper-маршруты поддерживают `account`,
  mark обслуживает оба счёта. `tests/test_paper_lifecycle.py` (8 регрессий);
  профильный набор → **108 passed**; полный `pytest -q` → **562 passed,
  2 skipped, 1 failed** (известный независимый Windows CRLF/LF тест UI assets).
  См. `docs/PHASE1_AUDIT.md`. Коммитов/push не было; `var/paper_state.json` не
  изменялся; F9/F9b остаются NO-GO; live/broker execution отсутствует.

- **Phase 2: Strategy Intelligence & Profitability Optimization (24.12.2026).**
  `strategy_intelligence.py`: `build_signal` поверх `strategy.analyze_symbol`/
  `signal_from_features`, `account_diagnostics` (Wilson/bootstrap/cost stress),
  `compare_accounts` на общем окне, append-only реестр экспериментов с запретом
  HOLDOUT. `strategy_research.py`: 10-классовая диагностика режима с heuristic
  confidence и transitions (без future leak), degradation states
  HEALTHY/WARNING/DEGRADED/SUSPENDED/RESEARCH_REQUIRED, portfolio exposure,
  entry quality/calibration (Brier/ECE только при объявленной вероятности),
  5-политическая capital-growth симуляция с пометкой approximate без specs,
  сравнение 3 exit-политик через `reversal_lab.payoff`, append-only governance
  без активации, Oracle feedback с evidence ids и категориями. WebUI:
  `/api/strategy/*` и `/strategy`. `tests/test_strategy_intelligence.py` (8) +
  `tests/test_strategy_research.py` (9). См. `docs/PHASE2_STRATEGY_INTELLIGENCE.md`.
  Ограничения: сессии не разбиты; partial TP/intrabar не доказаны; прибыльность
  не заявлена; F9/F9b NO-GO.

- **Phase 3: Autonomous Research Lab (24.12.2026).** `research_lab.py` v2:
  воспроизводимый `run_id`, chronological dev/oos split, HOLDOUT запрещён,
  control/experimental design, расширенные метрики (PF, max DD, recovery factor,
  consecutive losses, cost 2x, stability halves, regime/instrument/timeframe
  breakdown), Holm-Bonferroni, append-only JSONL. `research_orchestrator.py`:
  evidence/weaknesses → tasks → hypotheses → controlled pairs → runs →
  compare/challenge → advisory proposals → recommendations, audit, pause/resume,
  resource limits, event triggers, roles/reports, opt-in/resumable cycle.
  CLI `scripts/research_lab.py` (`--orchestrate`, `--overview` и прежний режим),
  WebUI `/research` + `/api/research/*`, `tests/test_research_lab.py` +
  `tests/test_research_orchestrator.py`. Профильный набор → **70 passed**;
  полный pytest → **597 passed, 2 skipped, 1 failed** (известный Windows CRLF/LF
  UI assets). См. `docs/PHASE3_AUTONOMOUS_RESEARCH_LAB.md`. Коммитов/push не
  было; `var/paper_state.json` не изменялся; live/broker execution и платные
  сервисы отсутствуют.

- **Master Execution Task: Phase 3 closure + P0 market/risk improvements
  (24.12.2026).** Сверка документации с реализацией (source-of-truth таблица в
  `docs/REPOSITORY_STATE_REPORT.md`): README-счётчик тестов, holdout-статус,
  SYSTEM_BRIEF — устаревшие; F9/F9b NO-GO и `measured=false` подтверждены.
  Реализован P0-блок: `trading_gates.validation_snapshot_status()` + per-gate
  `source`/`owner_override`/`snapshot_age_days`/`snapshot_stale` (stale
  backtest_grid больше не молчит); opt-in `LD_MEASURED_COSTS` — fail-closed
  приём измеренных издержек с per-symbol measured/assumption честностью;
  provider provenance envelope (`fetched_at`, `normalized_symbol`,
  `asset_class`, `interval_seconds`, `last_bar_final` via
  `provenance_envelope`). `tests/test_p0_market_risk.py` (11). Полный pytest →
  **608 passed, 2 skipped, 1 known CRLF fail**. Отчёты A–I выпущены
  (`REPOSITORY_STATE_REPORT.md`, `PHASE3_FINAL_REPORT.md`,
  `MARKET_DATA_AND_F1_REPORT.md`, `SIGNAL_AND_STRATEGY_VALIDATION_REPORT.md`,
  `RISK_ENGINE_REPORT.md`, `AI_AND_ORACLE_REPORT.md`,
  `PAPER_TRADING_AND_BACKTEST_REPORT.md`, `RESEARCH_LAB_REPORT.md`,
  `NEXT_STAGE_IMPLEMENTATION_PLAN.md`). Phase 3 вердикт: COMPLETE.

- **Master System Audit: Phase A/B/C/D completed (24.12.2026).** Полная
  инвентаризация кода/тестов/UI/конфигов/артефактов, 16 отчётов в `docs/`
  (`CURRENT_ARCHITECTURE_AUDIT.md` … `RISK_AND_DEPENDENCY_REGISTER.md`).
  Замеры: 600 pytest collected, 597 passed/2 skipped/1 known CRLF UI fail,
  ruff clean, 11/11 Node OK; core-бенчмарки задокументированы. Ключевые выводы:
  F9/F9b NO-GO и costs measured=false; издержки/исполнение не реалистичны;
  gates/backtest snapshot/config расхождение; нет venue specs/margin/swap;
  `/strategy` и `/research` отсутствуют в shell NAV; README/SYSTEM_BRIEF устарели.
  Phase E (реализация) **не начата** — требуется отдельный ревью и авторизация.

- **Запуск UI на Windows: файловая блокировка verdict journal (24.12.2026).**
  При запуске webui `/api/health` падал, а autograde выдавал
  `ModuleNotFoundError: fcntl`, потому что `verdict_log.py` импортировал Unix-only
  модуль безусловно. Добавлен платформенный backend: `fcntl.flock` на Unix,
  `msvcrt.locking` byte-range на Windows; запись журнала и схема не менялись.
  `pytest tests/test_verdict_log.py tests/test_verdict_log_api.py
  tests/test_provider_validation.py -q` → 25 passed; межпроцессные проверки
  `test_verdict_log.py + test_fault_injection.py` → 16 passed; UI вернулся
  к `GET /api/health → 200`, `/api/healthz → 200`.

- **Проверка свечей на границе провайдера (24.12.2026).** `providers.fetch`
  больше не принимает любой DataFrame из двух строк за корректные данные:
  проверяются OHLC-схема, положительные конечные цены, геометрия high/low,
  UTC-aware уникальная хронологическая временная ось и volume, если он есть.
  Некорректный ответ переводится на следующий provider для текущего запроса,
  но не включает глобальный circuit breaker провайдера для других символов.
  Стратегические формулы не менялись. `tests/test_provider_validation.py`;
  `pytest tests/test_provider_validation.py tests/test_symbols.py
  tests/test_thesis_bank.py -q` → 24 passed; `ruff check .`, `py_compile`,
  Node render-тесты зелёные. Полный pytest в Windows не чистый: `fcntl`
  отсутствует, ещё есть независимые от изменения ошибки live quote и CRLF UI.

- **Advice/Telegram `/advice`: восстановлен контракт analysis (23.12.2026).**
  `thesis._levels()` терял `fib_swing`, `tline_support/resistance/break_value`,
  `confluence`, `h1_ema200`, `h4_ema50`, `h4_support/h4_resistance`, а
  `AnalysisContext.analysis_for()` не отдавал `confluence`, `fib`, `fib_swing`,
  `mtf_levels`, `tline_*` и подменял `h4_support/h4_resistance` ближайшими
  уровнями — `advice.build_advice` падал с `KeyError: 'confluence'` на каждом
  CLI/Telegram `/advice`, `/api/analysis` показывал `confluence=null` и
  `h1_ema200/h4_ema50=null`. Теперь снимок тезиса хранит эти поля,
  `analysis_for()` возвращает полный контракт `strategy.analyze_symbol`
  (+ fallback для старых thesis-кэшей), 3 регрессионных теста в
  `tests/test_analysis_context.py` (включая smoke `build_advice`). Живой
  `advice --symbol GBPJPY --no-mem` завершился exit 0 с полным отчётом
  (confluence, Фибо, трендовые линии, уровни по ТФ). Метрики: **492 pytest**,
  ruff clean, 11/11 node render; webui перезапущен, `/api/analysis?symbol=GBPJPY`
  отдаёт `confluence=true`, EMA-уровни.

- **Конфиг-шаблон и кэш гейтов (23.12.2026).** `config/data_source.json.example`
  содержал `"chat_id": 000000000` — невалидный JSON (ведущие нули), поэтому
  `cp` из README ломал `providers.load_config()` (`_config_error`) и ронял
  `test_api_hardening`; исправлено на `"chat_id": 0` (как в `docs/CONFIG.md`),
  тест `test_all_tracked_config_json_parses` проверяет все `config/*.json*`.
  В `trading_gates.load_gates` починен mtime-кэш: `status()`/`/api/gates` звали
  `load_gates(force=True)`, при тёплом кэше mtime совпадал, конфиг не
  перечитывался и возвращались `DEFAULT_GATES` — это навсегда сбрасывало
  включённые владельцем символы в процессе (после `/api/gates` `is_enabled`
  отдавал False). Теперь force/изменение mtime реально перечитывают файл;
  регрессии в `test_trading_gates.py` (тёплый кэш + `status()`, правка конфига
  без рестарта, `holdout_override` после `status()`). Метрики: **489 pytest**,
  ruff clean, 11/11 node render; сервер перезапущен, `/api/gates` отдаёт все 5
  включёнными.

- **Telegram: полный канал + наблюдаемость (22.12.2026).** `chat_id=6072629581`,
  long-polling `ld-bot`, `/market [SYM ...]` выборочно и без обрезки деталей,
  `/status` честно видит все 3 процесса. Heartbeat `bot` добавлен в
  `/api/health` (теперь `sentinel`/`alerts`/`bot`), `scripts/watchdog_services.sh`
  поднимает любую из 4 tmux-сессий; watchdog-автоматизация каждые 15 мин
  (`aut_29dd8f0ee001A6bVr6ntJ9xES2`). `live_send=true` включён после проверки
  гейтов (`GBPJPY` tradable, `go` был; observe-символы блокируются на отправке).
  Тестовое сообщение доставлено. Коммиты `0a413b0`, `4afe85f`, `16fc0ac`,
  `f930d50`, `...`.
- **Журнал устойчив к битому JSON (22.12.2026).** `journal.load_journal`,
  `advice.load_journal_stats`, `advice._load_journal_safe` не падают на
  невалидном `journal.json` или записях без `status`. Регрессия
  `test_corrupt_journal_does_not_crash_advice_or_palace`. **484 pytest**,
  ruff clean.
- **Разблокировка валюток по решению владельца (22.12.2026).** XAUUSD, GBPUSD,
  EURUSD, DAX переведены в `enabled: true` в `config/sentinel_config.json`;
  добавлен `holdout_override` с явной причиной. Механизм снимает холдаут-блок
  в `signals_log.classify` и `indicator.score_symbol`, **не подменяя данные**
  `backtest_grid.json` — исходный `holdout_ok=false` остаётся видимым в UI и
  архиве. Сняты все три слоя: гейты, тиражи, early-entry индикатор. Тесты
  (`test_holdout_override_unblocks_owner_enabled_symbol`, обновлённые
  `test_indicator`) и `test_trading_gates`/`test_observe_mode` зелёные.
- **Разбор holdout-гейтов (22.12.2026).** В рабочем наборе 5 символов;
  `holdout_ok=true` только у GBPJPY (dev +1.07R/45, holdout +1.63R/21),
  остальные 4 — переобучение (`holdout exp` −0.65…−0.87R). EURJPY/USDCHF
  имеют `holdout_ok=true` в `backtest_grid.json`, но не в рабочем наборе
  и намеренно не включены в гейты (EURJPY OOS −0.11R, USDCHF dev == holdout
  при n=11, 0 OOS). Гейты корректны, код не меняли.

- **Telegram-бот: связка chat_id, long-polling и честные команды (22.12.2026).**
  `chat_id=6072629581` прописан в `config/data_source.json` (был `0`,
  из-за чего бот игнорировал автора); поднята tmux-сессия `ld-bot`
  через `scripts/restart_bot.sh` (лог `/tmp/opencode/telegram_bot.log`).
  `/status` определяет процессы по `-m liquidity_desk...` (было `pgrep
  sentinel.py` → врало «stopped»), `/market` перегенерирует `market_now.md`
  из свежего `AnalysisContext`, а не читает файл от 04.09. `write_market_now`
  перестал падать с `KeyError: confluence` при telegram-строках
  (`a.get`). Коммит `0a413b0`; бот отвечает `/start`, `/status`, `/market`.

- **Живое подтверждение зон M15 (22.12.2026).** Запись `9d292438c2cf`
  (11:54:48 UTC, модель `Hy4 Flash (OpenCode assistant)`) содержит все 4 зоны:
  `zone_below 205.441`, `zone_above 209.488`, `mtf.m15 206.638`,
  `mtf.m15 205.89`. Грейдинг исхода назначен на +37ч
  (`aut_29d9c37d4001Stf24wrpbuezTs`, 24.12 01:00 UTC).

- **Zone Liquidity в sentinel: геометрия как в бэктесте (22.12.2026).**
  `strategy_registry._check_zone` больше не продаёт у любого ближайшего пула
  без трендового фильтра и не пересчитывает TP как `entry ± 2R` от рынка.
  Теперь сигнал берётся из `a["signal"]` движка `analyze_symbol` (он вызывает
  `signal_from_features` с `SYMBOL_PARAMS[sym]`: фильтр `h4/d1/w1`, `zone`,
  `sl_buf`, `tp_buf`), SL/TP считаются от уровня пула и структурной цели
  (`nearest_*`), проверяется корректная геометрия `sl < entry < tp` (sell —
  зеркально) и положительный risk/reward; при `neutral` стратегия молчит.
  `_analysis` из `AnalysisContext` по-прежнему переиспользуется без
  повторного `analyze_all`. Из `METHOD_CAVEATS` удалён `zone_no_filter`.
  Новый `tests/test_zone_strategy.py` (6 тестов). Метрики: **472 pytest**,
  ruff clean, 11/11 node render.

- **NY Open 5m Candle: стратегия снова считается по правилам, а не молчит
  или врёт (22.12.2026).** В `ny_open.py` переписаны поиск опорной свечи и
  машина состояний: берётся именно свеча 09:30 ET нужной сессии (без
  fallback на произвольную премаркет-свечу), используются только закрытые
  свечи, пробой и подтверждение считаются по `close` (фитиль больше не
  считается пробоем), после пробоя вверх ждём возврат в диапазон и закрытие
  снова выше `range_high` (вниз — зеркально, раньше buy подтверждался
  закрытием ниже `range_low`), окно 09:30–11:30 ET применяется, вход — open
  следующей свечи, `risk <= 0` отсекается, SL/TP считаются от 50 % уровня,
  kill zone берётся по свече подтверждения. Убрано падение
  `Timestamp - int` на pandas>=2.2 из-за которого `check()` всегда
  возвращал `None`; tz-naive индекс трактуется как UTC, DST через
  `ZoneInfo("America/New_York")`. `strategy_registry` регистрирует `ny_open`
  с его `DEFAULTS`, а `agent_loop._route` ведёт NY Open только на индексах
  США (SPX/NDX/NQ/ES), не на DAX. Из `METHOD_CAVEATS` удалён
  `ny_open_inverted`. Новый `tests/test_ny_open.py` (12 тестов). Метрики:
  **466 pytest**, ruff clean, 11/11 node render.

- **Фиксы стратегий 22.12: ATR-вето и M5-снайпер.** В `advice.py`
  `risk_guard()` сравнивал `factor >= atr_pause_limit` (2.5), но `factor`
  клампится в [0.5, 2.0] — вето не могло сработать; теперь сравнивается
  `atr / base >= limit` (с обычным срабатыванием при росте волатильности),
  `atr_risk_factor()` возвращает и `base` до обновления, поддерживает
  `update=False` и пишет baseline атомарно; `build_advice()` переиспользует
  один расчёт, не обновляя EWMA дважды (коммит `c60e23f`,
  `tests/test_atr_risk_guard.py`, 5 тестов). В `m5_sniper.py` RR шортов считался
  как риск/награда (теперь награда/риск с проверкой положительных risk/reward),
  направление D1 нормализуется (`bullish`/`bearish` → `buy`/`sell`), а
  H4-согласие сравнивается в одном словаре и возвращает `None`, если H4 нет;
  `strategy_registry._check_m5()` берёт тренды из `AnalysisContext`, не тянет
  дневные свечи заново и при отсутствии кэша считает H4 по 4h, а не по D1;
  `advice.py` убрал мёртвое `if not is_crypto or True:` и выводит `[H4 n/a]`,
  когда метка неизвестна. Из `thesis.METHOD_CAVEATS` удалены закрытые
  `m5_rr_inverted` и `atr_veto_dead`. Новый `tests/test_m5_sniper.py` (5
  тестов). Метрики: **454 pytest**, ruff clean, 11/11 node render.

- **Точечные фиксы ночи 22.12: маркеры графика, кэш analysis в
  Agent Loop, sentinel и watchdog.** `/chart` запрашивает
  `/api/entry-markers?source=all&limit=120&symbol=$SYM` — раньше общий
  top-120 отдавал на символ лишь 6–29 маркеров, остальные стрелки терялись
  (например, EURUSD 15 из 120); тест `chart_progressive_render_test.mjs`
  проверяет наличие `symbol=EURUSD`. `agent_loop.run_loop` прокидывает
  `_analysis` из `AnalysisContext` в подконфиг каждой стратегии, а
  `strategy_registry.check_strategy` читает его из merged-конфига: раньше
  `_check_zone`/`_check_fxssi` звали `analyze_all` заново, несмотря на
  комментарий об обратном; добавлен
  `test_agent_loop_passes_cached_analysis_to_strategy_checks`. Sentinel
  перезапущен (`scripts/restart_sentinel.sh`) — heartbeat снова свежий,
  `/api/health` `feeds.ok=true`, `alerts=[]`; после деплоя фикса перезапущен
  ещё раз. Watchdog `aut_29c0a45d80018Mho17uhcXvspn` (cron `0 1,4,7 * * *`)
  возвращает `{state: ...}` вместо строки (старый `aut_27bb20194001Or380m4qRp35NW`
  падал на схеме `CodeResult`), проверяет health + устаревший heartbeat
  sentinel. Терминальная оценка DAX после грации (09:47 UTC) поставлена на
  09:55 UTC: `aut_29c0a2d9f001W1izD61pJo6vsO`. Метрики: 444 pytest, ruff clean,
  11/11 node render.

- **Холодный сбор тезиса: RSS-фиды параллельно (22.12.2026).**
  `trade_signal.fetch_news_detail()` при протухшем кэше тянет недоступные
  RSS-хосты (ForexLive/FXStreet) параллельно через `ThreadPoolExecutor`
  (до 4 воркеров), результат и кэш собираются в исходном порядке
  `RSS_FEEDS`; один атомарный `_save_news_cache` на весь снимок вместо записи
  после каждого фида. Раньше последовательные `timeout=15` на мёртвых хостах
  задерживали холодный `/api/indicator`/`thesis.collect`. Тест:
  `test_feeds_fetch_in_parallel` (barrier из двух фидов). Метрики: 443 pytest,
  ruff clean, 11/11 node render.

- **Исход прогноза `7cfad4b5…` (22.12.2026, 04:00 UTC).** Automation
  `aut_294235eee001Lh4RWgqBHZ2BK0` сработал в 04:00:00 UTC, `grade_assistant(force=True)`
  вернул `graded=10, pending_until_horizon=1, errors=[]`. Направление по
  закрытию H1 совпало с bias в 4 из 8 измеримых: XAUUSD short −1.27% (hit),
  GBPUSD short −0.08% (hit), EURUSD short +0.19% (miss), GBPJPY short −0.13%
  (hit), USDJPY long +0.12% (hit), AUDUSD short +0.38% (miss), EURJPY short
  +0.29% (miss), USDCHF long −0.08% (miss); 50% — не край. Классы сценариев:
  n=8, Brier mean 0.2483; down 1, sideways 4, up 3. BTCUSD `skip` →
  `not_measurable` (направления и вероятностей не было). Зоны: 16 всего,
  15 разрешено — `touched_reacted` 3 (XAUUSD 3662.3, DAX 25706.189, USDJPY
  161.716), `not_touched` 12, `touched_failed` 0; одна зона DAX 24890.77
  `pending`. **DAX остался pending:** горизонт 03:47 UTC пришёлся на закрытый
  рынок, источник дал 10 закрытых H1-баров из 36 (< порога 24 и без бара на
  горизонте); `SETTLE_GRACE_HOURS=6` истекает в 09:47 UTC, после чего
  auto-grade должен перевести DAX в терминальный `not_measurable`. Поэтому
  `pending_until_horizon=1` и `/api/health` `overdue_pending_*=1` до ~09:47 UTC
  — это ожидаемое состояние, не ошибка grader. Запись сохранила
  `model=Hy4 Flash (OpenCode assistant)`, `provider=OpenCode assistant (not
  verdict cascade)`.
  **Терминальная оценка (09:55 UTC, `aut_29c0a2d9f001W1izD61pJo6vsO`):**
  `graded=0, pending_until_horizon=0, errors=[]`, `stale_pending=0`,
  `overdue_pending_symbol_outcomes=0`. DAX `hourly_outcome`,
  `scenario_outcome` и зона `24890.77` переведены в `not_measurable`
  (9 закрытых H1-баров из 36, на горизонте нет бара), зона `25706.189`
  осталась `touched_reacted`. Итого по 16 зонам прогноза: 3 `touched_reacted`,
  12 `not_touched`, 1 `not_measurable`, 0 `pending`, 0 `touched_failed`.

- **Идентичность модели в авто-прогнозах (22.12.2026).** 131 запись
  `assistant_forecast` из sentinel/webui писалась с устаревшим
  `model=qwen3.8-omni-flash (OpenCode assistant)` — нарушение правила
  «модель в записи равна фактической модели». Добавлен
  `config/assistant_identity.json` (`Hy4 Flash (OpenCode assistant)`);
  `assistant_forecast.py` читает его при импорте, `LD_ASSISTANT_MODEL`
  по-прежнему переопределяет для конкретной сессии, исторический дефолт
  остался только fallback при отсутствии/порче конфига. Исторические записи
  не переписываются. Новый `tests/test_assistant_identity.py` (3 теста).

- **Зоны разворота: M15-уровни в прогноз (22.12.2026).** Пользователь
  указал, что очевидный разворот у 205.90 GBPJPY не попал в прогноз:
  на снимке 06:50 UTC ближайший уровень снизу был `mtf.m15 205.892`,
  но селектор `_zones()` в `assistant_forecast.py` брал только структурные
  типы (`zone_below/support/range.low`) и молча игнорировал M15. Теперь
  для каждой стороны берутся и структурный уровень, и ближайший M15
  из `candidate_reversal_levels` (без дублей). На снимке 06:50 выдаёт
  `zone_below 205.441`, `mtf.m15 205.892`, `zone_above 209.488`,
  `mtf.m15 206.669`. Исторические записи не переписываются — только
  новые прогнозы. Регрессия `tests/test_assistant_forecast.py`.

- **Зоны разворота: ВСЕ M15-уровни, не только ближайший (22.12.2026).**
  Первая версия M15-фикса брала один ближайший M15 с каждой стороны — на
  снимке 11:43 UTC (цена 206.647) оба M15-кандидата (206.638 и 205.89)
  были ниже цены, выбирался только 206.638, и рабочий уровень 205.89
  (тот самый 205.90) снова выпадал. Теперь `_zones()` включает все
  `mtf.m15` из `candidate_reversal_levels`: уровень ниже цены — реакция
  вверх (поддержка), выше — вниз (сопротивление), дубли исключаются,
  уровень строго на текущей цене пропускается. Максимально 3 M15 на
  символ в истории журнала, итого зон ≤ 5. Валидатор
  `validate_structured_forecast` (лимит 3) применяется только к
  chat-каскаду (`verdict.py:627,689`), на assistant-записи не давит.
  На снимке 11:43 новый выход: `zone_below 205.441`, `zone_above
  209.488`, `mtf.m15 206.638`, `mtf.m15 205.89`. Тесты:
  `test_zones_include_all_m15_levels_not_only_nearest`,
  `test_zones_skip_m15_level_at_current_price`.

- **Архивный `paper_trading.py` починен (22.12.2026), удалён 31.12.2026** как
  неиспользуемый дубль `paper_engine.py`. Модуль не подключён
  к живым демонам, но содержал 4 реальных бага: `uuid`/`datetime`
  импортировались после использования, дедуп только по закрытым сделкам
  (создавал дубли открытых на каждом опросе), `tp` читался до присваивания
  в walrus-ветке (`UnboundLocalError`), наивный делитель `10.0` в расчёте
  лота и хардкод equity=1000 (мин-лот EURUSD превышал риск). Теперь: импорты
  вверху, дедуп по открытым, геометрия только из полного плана, лот через
  `alerts.lot_for` + `sizing.size_trade`, equity 100k. `live_send=false`
  не менялся. Новый `tests/test_paper_trading.py` (5 тестов).

- **Баг UI графика: долгая загрузка, мигание при обновлении, синие
  CHIEF-события (22.12.2026).** `web/chart.html`: `load()` больше не ждёт
  `Promise.all` из 8 запросов — свечи и вердикт рисуются сразу, остальные
  панели (`/api/indicator`, маркеры, история, события, алерты, проекции)
  догружаются после первого кадра с явным состоянием загрузки. Глобальные
  события без `symbol` (`CHIEF · llm_review_skipped`, `validation_f9`) больше не
  попадают в маркеры и список событий символа; событие с `symbol=SYM`
  сохраняется. `web/strip.js`: полная перерисовка `host.innerHTML` только
  после завершения всех воркеров, одинаковый HTML пропускается (`lastHtml`),
  ошибка сбрасывает кэш разметки. `liquidity_desk/core/verdict_log.py`:
  `entry_markers()` один раз кэширует времена свечей и использует `bisect`
  вместо ~10 млн `datetime.timestamp()` (выдача побайтово совпала с baseline:
  93 live / 120 replay; тёплый `/api/entry-markers?source=all` ~0.4 с вместо
  8 с). Тесты: новый `tests/chart_progressive_render_test.mjs`,
  обновлён `tests/b2_b3_render_test.mjs` (глобальные CHIEF исключены,
  символьное `SIGNAL · zone` остаётся). Метрики: 442 pytest, ruff clean,
  11/11 node render, `git diff --check` clean.

- **Полный replay 45д × 4ч завершён (21.12.2026).** `LD_PATTERNS=0 python -m
  liquidity_desk.trading.replay --days 45 --step 4` → **261 снимков, 261 запись,
  0 ошибок**, 5192 H1-зон и 2401 M15-зон (журнал `var/replay_journal.json`,
  изолирован от боевого). Затем `--grade`: **graded 2490,
  pending_until_horizon 0, errors []**. Отчёт `var/replay_report.json`
  (создан 2026-12-21T17:26:44 UTC): модель `replay-mechanical-v2 (no LLM,
  fixed rule, closed bars H1/D1/M15/M5)`, протокол closed_bars_only,
  горизонт 36 ч, интервалы 5m/15m/1h/1d (без 1wk), отсутствуют слои
  `news/calendar/fxssi/patterns`. По 376 записей на инструмент: Brier mean
  0.2221–0.2399; доля реакции зон USDJPY 0.762, GBPJPY 0.756, XAUUSD 0.636,
  USDCHF 0.599, GBPUSD 0.558, BTCUSD 0.565, EURJPY 0.541, AUDUSD 0.416,
  EURUSD 0.623, DAX 0.282. Направление в большинстве `not_measurable`:
  graded только USDJPY 54 (hit 0.722), XAUUSD 21 (0.333), EURUSD 21 (1.0),
  EURJPY 9 (1.0) — малые выборки, не доказательство преимущества. Это
  фиксированное механическое правило на закрытых барах, **не PnL-бэктест и не
  утверждение о торговом крае**; `var/replay_pnl_report.json` от 16.12
  (123 снимка) не пересчитывался и к этому прогону не относится.
  Исправлен путь поиска журналов в `calibration.py` и `webui.py` (после
  переноса артефактов в `var/` реплей не попадал в `/api/calibration` и
  `/api/entry-markers`): теперь `/api/calibration` отдаёт
  `replay.status=ok`, Brier n=2353 mean 0.2291 против uniform 0.22222
  (skill −0.031 — хуже равномерной базы), зоны n=2582 hit_rate 58.7%
  [56.8, 60.6] при заявленных 40%, pending 0; `/api/entry-markers?source=replay`
  отдаёт маркеры. Тесты: 442 pytest, ruff, 10 node render — зелёные.
  Сервер перезапущен (PID 30274): `/` HTTP 200, `/api/health` `ok=true`,
  `feeds.ok=false` из-за протухших calendar/thesis-кэшей, отсутствия сигналов
  53.5 ч и устаревших heartbeat `sentinel`/`alerts`; `last_grade_error=null`,
  просроченных pending 0. Торговли вживую нет.

- **Прогноз ассистента после разбора (20.12.2026):** ID
  `7cfad4b5e6a94bae98cf56e57577917c`, снимок 2026-12-20 15:47 UTC (свежий
  `AnalysisContext.build(force=True)`, Yahoo Finance, calendar=ok,
  uncovered=[]), forecast_at 15:47 UTC, горизонт 36 ч (цель
  2026-12-22 03:47 UTC), `bar_finality=unknown_from_source`,
  `market_snapshot_sha256=93e78cd9c4d0df294c10436aeff9b3fbe9a61a1b2f2fb905cfa5032520d2f982`.
  Модель — фактическая идентичность текущей сессии: `Hy4 Flash (OpenCode
  assistant)`, провайдер `OpenCode assistant (not verdict cascade)`
  (передано через `LD_ASSISTANT_MODEL`, дефолт в коде не менялся).
  10 инструментов, зоны только из `candidate_reversal_levels` снимка,
  вероятности целые и суммируются в 100 (субъективная оценка, не калибровка).
  Вердикты: `wait` — 9 инструментов (XAUUSD/GBPUSD/EURUSD/GBPJPY/AUDUSD/EURJPY
  short, USDJPY/USDCHF long, DAX none); `skip` — BTCUSD (нет бэктеста,
  `holdout_ok=null` — направление не выдумывалось). Все движковые сигналы
  `neutral`, поэтому явного входа нет; зафиксированы лишь условные правила
  входа (`entry_rule`) и зоны реакции. Проверка исхода поставлена на
  2026-12-22 04:00 UTC: automation `aut_294235eee001Lh4RWgqBHZ2BK0`
  (`grade_assistant(force=True)`, истекает 2026-12-22 12:00 UTC).
  Дополнительно (20.12, вечер): `grade_assistant(force=True)` разобрал 9
  просроченных исходов записи `86b6807d…` — 8 FX/DAX `not_measurable`
  (горизонт лёг на выходные), BTCUSD `graded` (+1.24%); `last_grade_error=null`,
  просроченных pending 0. Event-аудит продолжен (`docs/EVENT_AUDIT.md` §6):
  `setup=event` записей 0, тираж `low_data`; EURJPY coverage 0.00 объяснён
  holdout из одной записи (0.685 при bracket [0.82, 3.28]) и дублями
  «день × 3 события» — эффективная выборка 2 дня, смещения календаря не
  обнаружено.

- **Терминальные skip-сценарии, heartbeat демонов и автозапись signals_log (19.12.2026).**
  `verdict_log.grade_assistant` проставляет истёкшим skip/wait без
  `scenario_probabilities` (или цены) терминальный
  `scenario_outcome.status=not_measurable` с причиной и критерием, а не держит
  вечный `pending`; `pending_until_horizon` считает только просроченные слоты.
  `/api/health` отдаёт `overdue_pending_{symbol,zone,scenario}_outcomes` и
  `services` (heartbeat `sentinel`/`alerts`: `alive/stale/age_s/interval_s/
  max_age_s/last_heartbeat_at/last_error`); отсутствующий или протухший
  heartbeat попадает в `feeds.alerts` и `feeds.ok=false`, не влияя на вход.
  Auto-grade делает первый проход сразу на старте webui, не ожидая 300 с.
  Sentinel сам пишет наблюдаемые сигналы в `signals_log.record(thesis)` и бьёт
  heartbeat каждым циклом; `alerts.py` бьёт heartbeat каждым poll без
  `LD_ALERTS_LIVE=1`; `scripts/restart_sentinel.sh` поднимает tmux `ld-sentinel`.
  Ручной `grade_assistant(force=True)` закрыл 41 истёкший skip-слот
  (`graded=41`, `pending_until_horizon=0`); просроченных pending в health — 0.
  Дополнительно (19.12.2026): `providers.fetch` не дёргает TwelveData/Finnhub
  с ключами-заглушками, держит короткий circuit breaker на упавшего провайдера
  и идёт в Yahoo раньше медленного Kraken; `MTF_GROUPS` просит у Yahoo
  `15m/60d` вместо невалидного `15m/2mo` (HTTP 422); `thesis.read_good`
  читает `_ts` и возвращает записи, а `collect()` всегда пробует свежий сбор
  по всем символам и использует банк только как фолбэк для упавшего символа.
  `telegram_alert` отвергает заглушки токена/chat_id до сетевого запроса, а
  sentinel отправляет Telegram в фоне: цикл sentinel упал с 597 с до ~60 с.
  Тесты: 415 pytest, ruff, все node render-тесты зелёные; изоляция тестов
  sentinel от боевых `var/signals_log.json` и `var/sentinel_state.json`.

- **План/факт аддонов, справка по меткам и тишина signals_log (19.12.2026).**
  `conditional_plan.attach_plans` кладёт в карточку `addons_allowed` из
  `advice.addon_plan` (тот же расчёт, что в `signals_log`), журнал пишет
  `addons_planned`/`addons_actual` раздельно, `ui_journal._agg` отдаёт
  `addons_planned_total`/`addons_actual_total`, а на `/` у открытой сделки
  появились кнопки «+ аддон» / «− аддон» и строка «план · факт». В FAQ
  добавлен раздел 13 (EMA200 H1, EMA50 H4, SHORT/LONG), ссылка из легенды
  `/chart` ведёт на `/faq#ema`, подсказка `v2.help.side` — на тегах
  SHORT/LONG и в журнале/скринере. `/api/health` получил
  `feeds.feeds.signals` (`last_signal_at`, `age_h`, `stale`) и тревогу
  `signals_log: сигналов нет N ч` при тишине дольше `NO_SIGNAL_ALERT_H`
  (48 ч, env `LD_NO_SIGNAL_ALERT_H`); тревога попадает в `feeds.alerts`,
  поэтому видна в тултипе бейджа «фиды». Тесты: 402 pytest + все node
  render-тесты зелёные; ruff чистый.

- **Наблюдаемость фидов в health и шапке (18.12.2026).**
  `/api/health` теперь отдаёт `feeds` (Yahoo, календарь, кэш тезиса, каждый
  новостной фид, human-readable `alerts` и `ok`) и `last_alert_event` из хвоста
  `alerts_log.jsonl`. На `/` бейдж «фиды ok / N пробл.» с тултипом причин,
  RU/EN. Сейчас единственная честная тревога — `news dead: FXStreet`;
  Yahoo жив, календарь ok, тезис 10/10. Тесты: 398 pytest + все node
  render-тесты зелёные. Демо перезапущено, `/api/health` → 200.

- **Событийный аудит и ожидание события в UI (18.12.2026).**
  `docs/EVENT_AUDIT.md`: n=85 замеров, медиана `mult` 1.09, 60% расширений,
  дефолт 1.5 консервативнее измерения; event-тираж ещё n=0, выводов нет,
  event/base считаются раздельно, новых точек входа событийный слой не даёт.
  `web/desk_v2.html` показывает в карточке индикатора ожидаемое событие
  (`v2.ind.event`: title, минуты, ±range, `mult_source`, число замеров), ru/en
  ключи добавлены. В `indicator._event_info` проброшены `expected_range` и
  `expected_pct`. `docs/TODO_UNCENSORED.md` пункт 6 закрыт. Тесты: 396 pytest +
  все node render-тесты зелёные. Коммит `387539d` запушен в `origin/main`.

- **Бюджет слоя фигур + исключение модели + зелёный chart-рендер (18.12.2026).**
  `verdict.market_snapshot` больше не виснет на холодном кэше паттернов:
  `_attach_patterns_bounded` запускает `patterns.attach_patterns` в отдельном
  потоке с дедлайном (`LD_PATTERNS_TIMEOUT_S`, дефолт 8 с), по таймауту снимок
  возвращается без слоя, недособранный `deepcopy` выбрасывается. В
  `attach_patterns` добавлен `deadline`: воркер прекращает обход символов.
  Тесты `tests/test_patterns_timeout.py` (4): медленный слой не блокирует,
  быстрый сохраняется, дедлайн режет сеть, битый env → дефолт.
  `assistant_forecast`: идентичность модели можно переопределить через
  `LD_ASSISTANT_MODEL` (дефолт прежний, qwen3.8-omni-flash); текущая сессия
  пишет `DeepSeek V4.1 Flash (OpenCode assistant)` как явное исключение.
  Прогноз `9a0f038111ea4d9a9f493c389377bee7`, снимок 2026-12-18 06:56 UTC,
  горизонт 36 ч, 10 инструментов.
  Попутно: `tests/chart_render_test.mjs` падал после коммита слоя УСЛ
  (`a1e55f4`) — заглушка не давала `requestAnimationFrame`, `createElementNS`
  и `timeScale().subscribeVisibleLogicalRangeChange`; добавлены в стенд,
  рендер `CHART RENDER OK`.

- **Двухстадийные уведомления (15.12.2026).** `alerts.py`: за 3 минуты до
  закрытия H1 приходит «будь готов» с условием зоны, после закрытия — точный
  вход (цена, рамка 1×ATR/3×ATR, лот из риска) или «отбой». Касание уровня
  обязательно, повторных предупреждений по бару нет, после GO инструмент молчит
  до нового предикта, не больше 3 предупреждений в час, зоны слабее 55%
  телефон не тревожат. Лента — `/api/alerts` и панель на главной. Попутно:
  `sentinel` звал несуществующий `telegram_alert.send_alert` — Telegram-алерты
  молча не работали; и исправлен лот — раньше `max(0.01, …)` тихо превышал риск.
  `docs/ALERTS.md`, тесты `tests/test_alerts.py`.

- **Один вход без версий (15.12.2026).** `/` — решение (бывшая v2),
  `/classic` — глубокий дашборд, `/screen` — скринер, `/chart` — инструмент,
  `/reviews` — разборы. `/v2` и `/desk` отвечают 307 на `/`, `/tv` — на
  `/classic`. Ярлыки v1/v2 убраны; на главной карточки ведут на график,
  в шапке — «Скринер» и «Классика». Тест `tests/test_routes.py`.

- **Скринер и факт по журналу (15.12.2026).** `/screen` — одна таблица на
  10 инструментов: пресеты ОБЗОР/СИГНАЛЫ/СИЛЬНЫЕ/СЛАБЫЕ/
  ВОЛАТИЛЬНЫЕ, фильтр по классу, сортировка по любому столбцу, ATR% и
  «VS рынок» считаются на клиенте из H1-свечей, лот — из депозита и риска.
  В `/v2` журнал теперь закрывает сделку по цене выхода и считает факт:
  R, деньги, winrate, средний R и профит-фактор. Заодно исправлен старый
  баг: `load()` для журнала перекрывался `async function load()`, поэтому
  `JOURNAL` был Promise и журнал не сохранялся.

- **Выбор языка RU/EN (15.12.2026).** Общий `web/i18n.js`, ключ `ld_lang`,
  `?lang=en`, горячая клавиша `l`. Полностью двуязычная `/v2` (динамические
  строки перерисовываются на месте); на `/desk` и `/chart` переведены шапка,
  навигация и заголовки панелей. Тест `test_all_markup_keys_translated`
  требует ru и en для каждого `data-i18n*`.

- **Ресёрч фигур: что выживает косты (15.12.2026).** `docs/PATTERNS.md`:
  9 фигур × 10 инструментов × 3 горизонта, проверка половин выборки, t и
  сдвига параметров. Прошли: diamond XAUUSD, triangle XAUUSD, triangle USDJPY;
  портфель PF 1.42–1.47 при DD 7–9% (риск 0.5%). Остальные фигуры — минус или
  шум. Продолжение — форвард на демо, не добавление новых фигур.

- **Прогноз в архив после ресёрча (15.12.2026).** ID
  `a7722f53b011497f872cbefac334e33f`, снимок 20:59:42 UTC, горизонт 36 ч,
  `entrypoint=research-patterns`.

- **Стрелки архива снова видны на графике (10.12.2026).** Причина: в старых
  записях нет `entry_rule`, а `bias` нейтрален даже при сигнале `buy/sell`,
  поэтому `/api/entry-markers` отдавал `[]`. `verdict_log.entry_markers()`
  теперь берёт уже зарегистрированные зоны (`condition`, `touch_at`,
  `reaction_hit`) как условия срабатывания — критерии задним числом не меняются;
  для новых записей направление правила выводится из `verdict buy/sell`.
  `/desk` показывает сработавшие зоны стрелкой и подписью с вероятностью.
  Перезапущен `webui.py`: API отдаёт 15 сработавших стрелок по 6 символам.
  Тест `test_entry_markers_include_preregistered_zone_arrows_for_older_records`.

- **Единая палитра графика на трёх страницах (10.12.2026).** `web/index.html`,
  `web/dashboard.html`, `web/desk.html` читают цвета свечей, фона, сетки, осей
  и текста из `--chart-*`, `--long`, `--short`, `--accent`. Канон — Оксид:
  фон `#0e161a`, текст `#9fb3b8`, сетка `#16242a`, оси `#1d3038`,
  up `#3ddc84`, down `#ff3b30`. `/dashboard` по умолчанию открывается в оксиде;
  переключатель «палитра» перекрашивает уже нарисованные графики через
  `applyOptions`. Проверено: 165 pytest + render_test + `node --check` всех трёх
  инлайн-скриптов.

- **Расширение вселенной до 10 инструментов (10.12.2026).** Добавлены
  USDJPY, AUDUSD, EURJPY, USDCHF (`strategy.YAHOO_SYMBOLS`, `SYMBOL_PARAMS`,
  `trade_signal`, `econ_calendar`, `providers.KRACKEN_MAP`). Пары сверены с
  Kraken AssetPairs, все `exact`. Конфиги — лучшая клетка `grid_backtest.py`
  на D1 2y (721 бар), не «на глаз». Честность валидации: EURJPY/USDCHF прошли
  холдаут, USDJPY/AUDUSD — нет; EURJPY провалил OOS, USDCHF не набрал сделок
  в OOS. ETHUSD/XRPUSD исследованы, но в активный снимок не включены: у ETH
  лучшая клетка −0.284R, у XRP нет валидации. Добавлен диапазон Kraken `2y`.

- **Живой снимок после рестарта (10.12.2026).** `webui.py` перезапущен, вызвано
  `/api/thesis?refresh=true`: запись `74c02d55c6844705ab325f721775e261`, снимок
  `2026-12-10T03:25:36+00:00`, горизонт 36 ч, все 10 инструментов. Вердикты:
  `sell` — GBPJPY, EURJPY; `wait` — XAUUSD, GBPUSD, EURUSD, DAX, USDJPY, AUDUSD,
  USDCHF; `skip` — BTCUSD. Проверка исхода запланирована на `2026-12-11T16:25:36Z`
  (automation `aut_25dfcc87e0016a1XVJtHul5VYp`, `grade_assistant(force=True)`).

- **Обязательный прогноз ассистента (10.12.2026).** Запись
  `abeee69ae3f2470e896f7bc0e9ab3078`, снимок `2026-12-10T02:44:53+00:00`,
  горизонт 36 ч, модель `Hy4 Flash (OpenCode assistant)`. Вердикты:
  `sell` — GBPJPY, EURJPY; `wait` — XAUUSD, GBPUSD, EURUSD, DAX, USDJPY,
  AUDUSD, USDCHF; `skip` — BTCUSD (вето + нет бэктеста). Зоны только из
  `candidate_reversal_levels` снимка. Проверка исхода запланирована на
  `2026-12-11T15:47:35Z` (automation `aut_25dd95b66001R7cLxo2qkPzsKL`,
  `grade_assistant(force=True)`).

- **Отдельная страница-справка `/faq` (10.12.2026).** `web/faq.html` — грамотный
  словарь и инструкция: как читать деск за минуту, что такое движок/вердикт/ассистент,
  таймфреймы, KZ с точными окнами UTC, зоны и `basis`, Фибоначчи, фигуры, ATR,
  стрелки, вероятности и Brier, метрики архива, честные ограничения. Ссылки
  добавлены в шапку классики и в меню `/desk`. Без JS и внешних CDN.
  Проверено: `GET /faq` → 200, 165 pytest + render_test зелёные.

- **Закрыт старый «гигантский туду» `IMPROVEMENT_PLAN.md` (10.12.2026).**
  Проверено по коду: 7/9 пунктов внедрены, №8 частично (live-корреляция есть,
  24ч-кэша нет), №9 заменён на `/api/entry-markers`. В шапке документа и у
  каждого пункта проставлены статусы; документ помечен как исторический, не
  активный туду.

- **Визуальный слой 10.12.2026: TradingView Lightweight Charts + стрелки из архива.**
  - Вместо самописного canvas график использует локальную копию
    `TradingView Lightweight Charts 4.2.3` (Apache-2.0, `web/vendor_lwc.js`,
    роут `/vendor/lightweight-charts.js`) и наши свечи `/api/chart`.
    Виджет TradingView — iframe, к нему нельзя привязать наши метки; library даёт
    маркеры по реальному времени бара.
  - `verdict_log.entry_markers()` + `/api/entry-markers`: стрелки ставятся на
    первой закрытой H1-свече, где сработало заранее зарегистрированное правило
    входа из архива; цвет green=hit / red=miss / amber=graded / grey=pending,
    текст несёт размер позиции и capture. Текущий запланированный вход рисуется
    отдельным цветом по конвикшену (25/40/60/80/100%).
  - Под графиком — краткое объяснение «что такое движок», почему именно эта
    свеча, цель/отмена и статистика по архиву. Лишние уровни спрятаны за
    кнопкой «Все уровни».
  - `patterns.py`: детерминированное обнаружение flag / triangle /
    head_and_shoulders по закрытым H1-барам. Уровни фигур — реальные цены баров,
    добавляются в `candidate_reversal_levels` с `basis=pattern.*`, поэтому
    проходят тот же валидатор зон. Но-лукау-тест: новая свеча не переписывает
    старый паттерн.
  - Архив теперь кормит промт не только AI-вердиктами: `feedback_context()`
    добавляет исходы наших собственных прогнозов — hit rate, capture движения,
    favorable/adverse excursion, bars_to_favorable, Brier, зоны. Для лонгов
    отдельная ось «поймал ли основное движение», а не только знак.
  - `RULES_VERSION` → `scenario-probabilities-v2-patterns-assistant-feedback-v1`
    (старые записи сохраняют прежний хэш; сравнение только внутри версии).
  - Тесты: 165 pytest + render_test (фикстуры) + JS-синтаксис зелёные.

- **Аудит-проход 10.12.2026: блокировки журнала, кэш свечей, CSRF, утечки потоков.**
  - `verdict_log.py`: `_save()` держал EX-лок только на получение `Path`, а
    `mkstemp`/`json.dump`/`os.replace` шли уже без блокировки — fcntl не защищал
    запись, два процесса (webui, sentinel) теряли записи друг друга. Ротация
    вызывалась до лока и могла лечь поверх только что созданного архива. Теперь
    есть `_locked()` (RLock + flock) на весь цикл «прочитал → изменил → записал»,
    `_file_lock` реентерабелен внутри потока, ротация и запись — под тем же локом.
    Добавлен регресс `test_parallel_append_under_lock_loses_no_records`
    (4 процесса × 8 дописываний = 32 записи, потеря нулевая).
  - `verdict_log.py`: удалён мёртвый дубликат `_json_safe` (ссылался на
    неимпортированный `math.isfinite` — упал бы с NameError, если бы сработал).
  - `/api/chart`: в кэш попадал голый список свечей, а холодный ответ —
    объект `{symbol, interval, candles}`; при втором открытии страницы график
    пропадал (`(await r.json()).candles === undefined`). Теперь кэшируется
    полный ответ, `market_quotes` читает `.candles`, старый формат в кэше
    понимается. Плюс белые списки `interval`/`range_` (было — произвольная
    строка из query) и ограничение размера кэша с вытеснением.
  - `webui.py`: `guard_writes` сравнивал токен обычным `!=` и не смотрел
    `Origin` — простой POST с чужого сайта проходил до проверки тела. Теперь
    `hmac.compare_digest` по байтам + same-origin проверка `Origin` против
    `Host` (не жёсткий localhost: UI работает и через trycloudflare-туннель),
    исключения — `LD_ALLOWED_ORIGINS`. Регрессы в `tests/test_write_guard.py`.
  - `webui.py`: поток автоградинга жил по `while True: sleep()`, повторный вход
    в lifespan оставлял за собой поток, ошибки глушились `except: pass`.
    Теперь `threading.Event` + join + логирование.
  - `webui.py`: `/api/report/html` вставлял проценты и `return_pct` без
    экранирования (XSS в экспорте). Исправлено.
  - `webui.py`: `POST /api/verdict-log` собирал снимок вторым полным вызовом
    `thesis.collect(force=True)` мимо `AnalysisContext` — двойной расчёт и
    рассинхрон с остальными эндпоинтами. Теперь `request_context(force=True,
    record=False)`.
  - `decision_debug.py`: `decision_debug.log` рос без ротации (272 КБ за сутки
    на каждый wait/skip каждого символа) — теперь `RotatingFileHandler`
    512 КБ × 2 бэкапа.
  - `.gitignore`: `backups/` и `verdict_journal.*.json` больше не висят
    untracked и не попадут в `git add -A`.
  - `web/desk.html`: в `renderPred()` использовалась переменная `live`, которой
    в этой функции нет (ReferenceError — панель прогноза не рисовалась), а в
    панели входа была зашита цена 209.488 (уровень GBPJPY) для всех
    инструментов. Теперь `priceOf(SELECTED, x)` и `x.entry`.
  - `LYRA_PROMPT.md`: 4-D разбор промта вердикта (Lyra) — найден главный
    методологический разрыв: грейдер считает `sideways` по полосе
    `ATR·√N/2·0.5`, а модели это определение не сообщено, поэтому Brier
    измеряет несогласие модели и судьи, а не качество прогноза. Промт v2
    предложен, но не применён (меняет `prompt_version`, решение владельца).
  - `scripts/restart_webui.sh`: перезапуск без self-kill (`pkill -f` убивал
    собственную оболочку), smoke-проверки всех ключевых эндпоинтов.
  - `tests/test_chart_cache.py`: формат ответа из кэша, валидация интервала,
    ограничение размера кэша.
  - `webui.py`: публичный quick-туннель без пароля давал любому читать API и
    писать в журнал/леджер. Добавлен Basic-auth на весь UI/API, включая
    `/api/health` (он тоже читает журнал) при наличии `LD_UI_USER`/`LD_UI_PASS`; креды в константное
    время, не-ASCII и битый base64 дают 401, а не 500. Секрет не кладётся в JS
    (он читался бы из публичного HTML) — браузер кэширует Basic один раз.
  - `.auth.env` (режим 600) и `.gitignore`: локальные креды, не попадают в git;
    `scripts/restart_webui.sh` подхватывает файл и проверяет анонимный доступ.
  - 150 pytest, render_test OK. Smoke через локальный сервер: авторизованные
    запросы 200, анонимный / — 401, невалидный интервал — 400.


- **Прогноз ассистента как обязательный шаг разбора (07.12.2026):** правило
  «разбор без сохранённого исхода — не разбор» зафиксировано в `AGENTS.md`
  (8 жёстких требований к записи + что делать после). Новый срез:
  `587090a370a04e5b9faeacf3ff956939`, снимок 2026-12-07 17:25 UTC,
  forecast_at 17:54 UTC, горизонт 36 ч (цель 09.12 05:55 UTC), 6 инструментов,
  2 зоны на инструмент, `market_snapshot_sha256=d71a689407535e44`,
  `bar_finality=unknown_from_source`. Вердикты: EURUSD/GBPUSD/GBPJPY short-wait,
  DAX wait/long (разворот против собственного прошлого шорта — прошлый исход
  измерил его как убыточный), XAUUSD wait/none (разнобой ТФ), BTCUSD skip
  (нет ни грида, ни календаря). Проверка исхода поставлена на 09.12 12:10 UTC.
- **Грейдер зон и сценария по часовым барам (`04dc0ba`):** раньше зоны
  разворота моего прогноза не сверялись с фактом нигде — `grade()` исключал
  `assistant_forecast`, `grade_assistant()` считал только направление. Теперь
  по закрытым H1-барам целиком внутри горизонта проверяются три независимые
  части: направление, каждая зона (касание → реакция 0.5·ATR(H1) за 6 баров
  против отмены закрытием H1 по другую сторону порога) и класс сценария с
  Brier-оценкой против сигмы `ATR·√N/2`. Критерий сохраняется в каждый исход
  до просмотра факта. Сессионные рынки и разрывы ленты получают терминальный
  `not_measurable` (порог 24 бара наблюдения либо 6 ч грации) вместо вечного
  `pending`. 115 pytest, render_test OK.
- **Первый срез доведён до терминальных исходов (`81888a98`):** 6/6 направлений,
  6/6 сценариев, 12/12 зон. Итог: 3 хита / 2 мисса по пяти направленным,
  зоны — 4 реакция, 1 отмена, 5 не касались, 2 не измеримы (DAX). Средний
  Brier 0.196; худшие — XAUUSD 0.290 и DAX 0.281 (оба миссы), лучший —
  GBPUSD 0.171. Skip по BTC оправдан: инструмент сделал −12.2%.
- **Архивные записи 01.12 оказались непроверенными шестью днями:** `grade()`
  не запускался, `fd732997` (gemini-3.7-flash) и `e5ad2e20` висели `pending`
  по всем горизонтам. Прогнан вручную: 35 исходов засчитано. 5d-горизонты у
  сессионных инструментов остались pending законно — за ними нужны закрытия
  08.12 и далее.

- Шаг 1 раздела 1: транспорт новостей и календаря (кэш, статусы, health) — 9a8b224.
- Шаг 2 раздела 1: типизация смысла, asset_sign через валютную атрибуцию — 9fffb63.
- Шаг 3 раздела 1: событие → точка. events.py: расширение ATR вокруг
  high-impact событий, история измерений, холдаут [0.5, 2.0]×медиана,
  ожидание «через N мин размах ±X» — 1311e95; сводка-выпадашка — 9db0e48.
- Контекст сигнала фиксируется в журнале: тренды, RSI, объём (z к средним 20),
  пробой трендовой, событие в момент записи; задним числом не меняется —
  0bfd85d + 9f799b7. Срезы `_context` в stats() с Wilson и n>=10.
- Прошедшее событие («вышло N мин назад») на карточке и в сводке — fd8756b.
- Дизайн-проход дашборда CSS-слоем: атмосфера, стекло, свечение — 0dd945c.
- **Пирамида (26.11.2026):** `addon_plan()` с правилами, зафиксированными ДО
  выборки (шаг 1R, потолок 2 аддона, запас 0.5R до цели, стоп блока = вход
  предыдущего, запрет аддонов рядом с high-impact событием) — 68a9999;
  ось `addons_allowed` в снимке журнала и срез в `stats()._context` —
  06b89f8; вкладка «Пирамида · демо» с линейкой цен, рисками и сравнением с
  усреднением по убытку — 9e409f2. 80 pytest, render_test в обоих режимах.
- **Ручной журнал вердиктов (01.12.2026):** вкладка «Мои вердикты», ручная
  append-only фиксация цены, bias отдельно от действия wait/buy/sell, уровни,
  тренды, блокеры и заметка. Автосверка направления с 1/3/5 завершёнными
  дневными закрытиями; summary hit-rate и среднего signed return. Данные в
  локальном `verdict_journal.json` (gitignored), торговый журнал не меняется.
  Первый снимок: `e5ad2e2020344775872ca304f904df51`, 2026-12-01 16:32 UTC,
  все 6 action=wait. API: GET/POST `/api/verdict-log`, POST `/grade`.
- **AI feedback loop (01.12.2026):** успешные свежие ответы ИИ автоматически
  добавляются в `verdict_journal.json` один раз на сочетание market snapshot +
  ответ. Хранятся точный JSON рынка, полный prompt и его SHA-256, provider/model,
  собственные verdict/confidence/reason/plan/invalidation и verified outcomes.
  На следующем новом вызове сначала пытается сверить AI-записи с 1/3/5
  завершёнными дневными close (не чаще раза в UTC-день; кнопка проверяет сразу), затем в prompt попадают
  только числовые результаты, а не старые тексты/инструкции. Для wait/skip
  сохраняется фактический ход без ложной маркировки «правильно/неправильно».
  Оценки исходов пока provisional: daily строки по UTC date, финальность и
  биржевые сессии источник не подтверждает.
  Вкладка показывает собственный ответ ИИ и даёт раскрыть полный архив;
  системный ручной снимок помечен отдельно. Это feedback-контекст, не обучение
  весов и не гарантия доходности.
- AI prompt дополнен структурированными сценариями на 3 будущих daily-бара
  источника по UTC-дате (up/down/sideways, сумма 100) и до 3 зон реакции из точных уровней
  текущего среза; ответ валидируется, архивирует эти поля, а UI должен явно
  помечать проценты как субъективные/некалиброванные. Brier пока не включать:
  критерий «боковик» для исхода не утверждён и финальность/provider sessions
  неизвестны.
- **Проверка ревью и структурные прогнозы (локально, без commit):** стороннее
  ревью проверено по исходникам. Подтверждены forming-bar/W1 caveats и UTC-date
  вместо биржевого календаря; опровергнуто утверждение, что WAIT/SKIP считается
  как PnL — AI-журнал хранит фактический ход отдельно. LLM-суммаризатор новостей
  в thesis.collect() не найден. Добавлены обязательные up/down/sideways проценты
  (сумма 100), точные candidate-level зоны, validator и UI. Архив теперь хранит
  request/response timestamps, snapshot hash, prompt/rules version, сырое тело
  ответа. Финальность бара честно `unknown`, времена в точности источника
  (не наносекунды). Исход зон пока только touch/MAE/MFE/close-to-level; класс
  реакции не оценивается без заранее утверждённого порога. Brier/PnL-after-costs
  не считаются. 105 pytest и render_test fixture зелёные.
- Исправлена дистанция тиража: расстояние считается до зоны в сторону bias,
  не до ближайшего пула вообще. EURUSD больше не получает ложный dist=0/B из-за
  нижней buy-зоны при bearish bias — directional sell-zone 12 ATR.
- Календарь: пустая успешная выдача ≠ ошибка; stale/error и uncovered symbol
  теперь fail-closed для новых входов и отдельно видны. `event_after` получает
  отдельные signed minutes; окно больше не мёртвое.
- Демо пирамиды: переменный gap-tail по числу реально добавленных блоков,
  активные стопы показаны отдельно от исходных; усреднение показано с общим
  стопом и ростом риска 1R→1.5R, без ложного утверждения «неизмеримо в принципе».
- 99 pytest зелёных, render_test фикстуры зелёный. Изменения локально в
  `d2d2cbb`; не пушил.
- Исправлен живой баг: record() возвращал 2 значения, webui распаковывал 3 —
  кнопка «записать» падала с ValueError.
- 68 pytest зелёных, render_test (фикстуры) зелёный, сервер на :8000 — 200.

## ЖДЁТ (внешнее действие, не код)

- **Третий срез прогноза ассистента (08.12.2026):** `3a2c8bf8e42e419e9c9cd8b69c54d1e4`,
  снимок 2026-12-08 21:58 UTC, forecast_at 22:00:30, горизонт 36 ч (цель 10.12 10:00 UTC),
  `market_snapshot_sha256=7b22b1d3abe68db0`. Первый в архиве, кто целиком накрывает
  FOMC (09.12 19:00 UTC), BOC, SNB и CPI США. 6 инструментов × 2 зоны, 5 из 6
  verdict=wait, BTCUSD skip, GBPJPY единственный с живым engine_signal=sell.
  Проверка исхода поставлена на 10.12 16:10 UTC.

- **Отзыв скомпрометированного токена** (был опубликован в чате): GitHub → Settings → Developer settings → PAT → revoke. Перевыпуск со скоупом `repo` только на liquidity-desk. Push только через SSH-ключ.
- **NeuroAPI: gemini-3.7-flash и 3.8-flash заблокированы по тарифу**
  (503 model_tariff_unavailable, измерено 27.11.2026). Каскад оставлен с Gemini
  первым по прямому указанию пользователя — модели нельзя менять без спроса.
  Вопрос в техподдержку/доплата за тариф остаются внешними.

## В РАБОТЕ / ДАЛЕЕ

### Состояние на вечер 15.12 (для нового диалога)

- HEAD `d8ca23f`→см. ночные коммиты; тесты: 209 pytest + 5 node-рендеров — зелёные.
- Интерфейс: `/` — решение + журнал + панель уведомлений, `/screen` — скринер,
  `/chart`, `/reviews`, `/classic` (старый дашборд), `/faq`. Язык RU/EN.
- Процесс на телефоне: tmux-сессия `ld` (webui, watchdog рестартит при падении)
  и `ld-alerts` (`python alerts.py --loop`, `live_send: false` — пишет в
  `alerts_log.jsonl`, телефон не трогает).
- Автоматизация OpenCode: cron в 01:00 / 04:00 / 07:00 UTC проверяет `/api/health`.
- Архив: последний предикт `18e15aec1e104fd180f7ab05d7cde772`, снимок 23:32 UTC,
  горизонт 36 ч, оценка ~к 17.12 11:30 UTC. Pending исходов — 80.
- Итог первой ночи алертов (16.12, закрытия 23:00–00:00 UTC): XAUUSD и GBPJPY
  дали `pre` в 23:57, оба → `cancel` по факту закрытия H1, `go` не было.
  GBPJPY-решение сначала пропало молча — баг Yahoo `range=1d` на границе
  UTC-суток; фикс в `11a4d8a` (`range=2d`, `data_wait_min`, событие `nodata`),
  цикл после рестарта восстановил бар 207.765 и закрыл `cancel` сам.
  Решение: `live_send` остаётся false до первого настоящего `go` — канал
  pre→решение по закрытому бару работает end-to-end, но в проде ещё не
  сработал ни разу. Включение: `LD_ALERTS_LIVE=1 bash scripts/restart_alerts.sh`.
  Состав инструментов пока не трогаем.

### Ночь 16.12: replay-симулятор + слияние классики (автономный прогон)

**Прогноз в архив** (по правилу «каждое обращение = запись»): `db955b807def44708a2259475560ee56`,
снимок 2026-12-16 00:40 UTC (кэш thesis), 10 инструментов, все движковые сигналы
neutral → wait, зоны из снимка, оценка ~к 17.12 12:40 UTC.

**Replay (replay.py) — walk-forward симуляция «словно не знаешь, что будет»:**
- Точка времени T → движку отдаются только бары, ЗАКРЫВШИЕСЯ <= T
  (H1: start+1h <= T; D1: только полные дни). Незакрытый бар не попадает в
  снимок — строже живого движка, который видит формирующуюся свечу.
- Календарь/новости/FXSSI/паттерны отключены и честно перечислены в
  report.layers_absent: слоя нет, а не подделан.
- Прогноз механический (таблица вероятностей зафиксирована до прогона,
  константы в replay.py), поле model = «replay-mechanical-v1 (no LLM…)».
- Запись через record_assistant в ИЗОЛИРОВАННЫЙ журнал: env
  `LD_VERDICT_LOG` (verdict_log.py теперь его читает; по умолчанию
  replay_journal.json, в .gitignore). Живая статистика не смешивается.
- Оценка — grade_assistant() без изменений: те же пороги касания, полосы
  сценария и грации. Симулированный response_at = снимок + 2 мин
  (_pin_response_time), иначе горизонт уезжает в реальное будущее.
- Прогон 40д × 4ч (231 снимок, 0 ошибок) частично побит переполнением
  диска; восстановлено 127 уникальных записей (бэкап 87 + пилот 40 +
  спасённый хвост побитого файла 79, дубли убраны), диапазон 06.11–14.12.
  Оценка: 835 исходов, 0 ошибок; зон 437 → reacted 55.8%; Brier 0.2273
  (наивный равномерный ~0.67); направление: 20 оценено, hit 0.70 (выборка
  мала: 1184 wait / 86 short, движок в основном neutral). По зонам:
  GBPJPY 84.9%, USDJPY 76.3%, EURUSD 68.1%, XAUUSD 65.2% против
  AUDUSD 22.9%, DAX 28.1%, GBPUSD 40.0%.
- Команды: `LD_PATTERNS=0 python replay.py --days 40 --step 4` →
  `--grade` → `--report replay_report.json`. Тесты: tests/test_replay.py (6).

**UI: классика слита с главной.** Вкладка «ГЛУБЖЕ» на `/` содержит Валидацию
(DEV/OOS/HOLDOUT), Совет, Пирамиду и Мои вердикты (ленивая загрузка,
компактный стиль). `/classic` и `/tv` → 307 на `/`; ссылки на классику
убраны из chart/faq/reviews/desk. Логика рендеров перенесена из
web/legacy/dashboard.html без изменения API. dashboard.html в репо остался
(история/старые тесты), но в роутах больше не используется.

**Баг производительности (ФИКС 18.12.2026 — см. запись вверху: бюджет 8 с).**
`verdict.market_snapshot()` при `LD_PATTERNS≠0` зовёт
`patterns.attach_patterns(fetcher=providers.fetch)` → на холодном кэше это
сеть TD→Finnhub→Yahoo на каждый символ: /api/verdict и первая запись
прогноза висят минуты. Обход: `LD_PATTERNS=0`. Правильный фикс — таймаут
в attach_patterns и отдача снимка без паттернов при медленной сети.

- scripts/restart_webui.sh: прогрев теперь проверяет /api/health, а не /desk
  (после слияния /desk = 307 и скрипт ложно сообщал «не поднялось»).

- **Ротация журналов и чистка диска (16.12).** Старый лимит 2 МБ на живой
  журнал 7–12 МБ ротировал полную копию на каждый сейв (934 файла, диск 100%).
  Теперь: архивы именуются по stem активного журнала (`verdict_journal.*` /
  `replay_journal.*`), лимит 64 МБ, старые архивы удаляются автоматически
  (держим 3 последних, остальные старше 30 дней — вон; env
  `LD_JOURNAL_KEEP_ARCHIVES`, `LD_JOURNAL_ARCHIVE_MAX_AGE_DAYS`), зависшие
  `.verdict-*.tmp` старше 6 ч тоже убираются. Каждое удаление пишется строкой
  в `backups/journal_cleanup.jsonl` (имя, размер, mtime, причина).

- **Пробой зон как отдельная механика (16.12, день).** GBPJPY упал с 207.74
  до 206.47 после касания зоны 207.696: архив в 00:40 UTC честно говорил
  `wait` (signal neutral) и зону «вверх» — предсказать падение не смогли,
  но и не вошли. Ретро-проверка на двух выборках нашла profitable mechanic:
  пробой зоны закрытием H1 за 0.5 ATR → вход на open следующего бара в
  сторону продолжения, стоп 1.5 ATR, цель 2 ATR. На 123 снимках v2
  (641 H1-зон + 631 M15-зон): **+0.215R**, 225 сделок, WR 57%, PF 1.51,
  t=2.97, train +0.133 / test +0.372, H1 +0.234 / M15 +0.202. Против
  входа на касании (−0.1R). Пороги зафиксированы в `replay_pnl.py` и
  `alerts_config.json` до прогона; отчёты `replay_report.json`,
  `replay_pnl_report.json`. В `alerts.py` — событие `break` (live_send=false);
  на `/` во вкладке ГЛУБЖЕ → «Пробои» H1 (синий) и M15 (голубой) показаны
  отдельно. Прогон 45д×4ч прерван рестартом сервера на 120/261 снимке —
  использованы 123 целых записи, приостановлен вручную, не перезапускался.

- **Ручной ввод исполненных аддонов**: журнал пишет, сколько блоков
  ПОЗВОЛЯЛА геометрия, а сколько добавил человек — сделано 19.12.2026
  (см. запись вверху: `addons_planned`/`addons_actual` и кнопки на `/`).
- Последний срез 2026-12-01 16:32 UTC: движение за неделю было значительным,
  но на момент снимка все движковые сигналы `neutral` (= нет входного триггера,
  не «рынок не двигался»); bias bearish по 5 символам, BTC без направления.
  Все действия wait; ближайшая sell-зона EURUSD 12 ATR, GBPJPY 3.09 ATR.
- AI-вердикты теперь сохраняются автоматически при вызове вкладки «Совет»;
  открыть «Мои вердикты», сверить модель/аргументы и результаты. Не коммитить
  локальный `verdict_journal.json`.
- Чтобы открыть локальную копию на телефоне, запусти `python webui.py` из
  рабочей папки и открой `http://127.0.0.1:8000/#verdict-log`.
- Накопление выборки журнала: цель ~100 закрытых тиражей (сейчас 1 открытая,
  3 not_measurable). Вечером «Разобрать исходы» — иначе петля не крутится.
- Шаг 4 раздела 5 (методология): Wilson CI по срезам, multiple comparisons —
  только после выборки.
- Событийный сетап как отдельный тираж/ось измерения WR (приёмка шага 3).
- Вкладка «Расширенный»: новые инструменты в режиме «смотрим, в журнал не
  пишем», перенос в основной набор по одному при устойчивой картине.
- Пояснение EMA200 H1 / EMA50 H4 / SHORT-LONG-меток на дашборде — сделано
  19.12.2026: FAQ #ema, ссылка из легенды `/chart`, тултипы SHORT/LONG.
- Детектор фигур (флаг/вымпел, расширяющийся диапазон) механическими
  определениями — только как ось контекста в журнал, после выборки.

### Состояние на 22.12 (для следующей сессии)

- HEAD после коммита — см. `git log -1`; main чист, одна ветка.
- tmux: `ld` (webui), `ld-sentinel`, `ld-alerts`, `ld-bot` (telegram).
  Бот отвечает на `/start`, `/help`, `/status`, `/market`, `/stats`; чат
  авторизован (`6072629581`). Лог — `/tmp/opencode/telegram_bot.log`.
- `/api/health` следит за heartbeat `sentinel`, `alerts`, `bot`;
  `scripts/watchdog_services.sh` + automation каждые 15 мин поднимают упавшие.
- `live_send=true`: алерты по tradable-символам идут в Telegram; все 5 символов
  рабочего набора разблокированы по решению владельца (`holdout_override`).
- ОСТАЛОСЬ ПО TELEGRAM:
  1. `/market` без аргументов шлёт весь отчёт несколькими сообщениями (send
     режет по 4000 символов) — при желании сделать компактную сводку.
  2. `/advice SYM` запускает отдельный `advice.py` (до 4 мин) — не проверялся
     на живом боте после включения.
- ВЫПОЛНЕНО 24.12: `grade_assistant(force=True)` → `graded=256`,
  `pending_until_horizon=72`, `errors=[]`. Запись
  `9d292438c2cf4b1b83235b3c83821bab` (`2026-12-22T11:54:48Z`,
  `Hy4 Flash (OpenCode assistant)`) по GBPJPY: `hourly_outcome=graded`,
  return `-0.1944%`, `direction_hit=1`, window_low `205.943`,
  window_high `207.016` (33 H1-бара из 36). `reversal_zones`:
  `zone_below 205.441` → `not_touched`, `zone_above 209.488` →
  `not_touched`, `mtf.m15 206.638` → `touched_reacted`
  (касание 22.12 16:00 UTC, реакция за 1 бар, `reaction_hit=true`),
  **`mtf.m15 205.89` → `not_touched`** (33 бара, до минимума окна
  205.943 не дошло ~5.3 пункта). Фикс «все M15-уровни» подтверждён:
  зона 205.89 присутствует в записи и оценена, nearest-only её бы не было.
  По всей записи: `touched_reacted=9`, `not_touched=17`, `pending=2`.
- F1 по-прежнему заблокирован (нет ключей провайдеров, `costs.json`
  measured=false, `data/mt5`); F10/F18 зависят от F1.
- Старый watchdog `aut_27bb20194001Or380m4qRp35NW` всё ещё падает со схемной
  ошибкой (`CodeResult`) — удалить/обновить может только владеющая сессия.

## Где нужны модели получше

Коротко (полная версия — в mempalace, wing liquidity-desk):
1. **Вердикт ИИ (gemini-3.7-flash)** — заменить на сильнейшую из доступных:
   это лицо системы, цена ошибки — вход не туда.
2. **Долгое окно наблюдения (разбор тиражей по барам)** — дешёвая модель
   достаточна, это механика.
3. **Слепок контекста → выводы по срезам (шаг 4)** — reasoning-модель:
   сотни гипотез, легко наловить ложные корреляции.
4. **Координатор/код** — текущее разделение работает, менять не надо.

- ВЫПОЛНЕНО 24.12: оставшиеся 9 пунктов «скоро» стали read-only экранами/API:
  `/validation` (`/api/validation` — grid DEV/OOS/HOLDOUT со stale-меткой,
  F9/F9b NO-GO, гейты и override владельца), `/replay` (`/api/replay` —
  replay/PnL/walk-forward, `measured=false`), `/verdicts`
  (`/api/verdicts-brier` — Brier/conviction/reliability по размеченным записям),
  `/calibration` (`/api/calibration/entry-score` — честный `no_data` для
  entry_score + live Brier), `/plans` (`/api/plans` — условные планы
  последнего прогноза и открытые журналы), `/closed` (`/api/closed` — честный
  пустой результат при 0 закрытых сделках), `/export` (`/api/export`,
  `/api/export/{kind}?format=json|csv`), `/capital` (`/api/capital` — лимиты,
  paper equity, costs `measured=false`), `/alerts` (`/api/alerts` аддитивно
  с `total` и `counts` по типам, `sent`/`not_sent`).
- Меню: все 16 пунктов активны в `web/shell.js`, RU/EN `shell.page.*` в
  `web/i18n.js`, `ACTIVE_PAGES` 22, node render 17 ok; API ничего не пишут на
  диск, сигналов и ордеров не создают.


- ВЫПОЛНЕНО 25.12: **Autonomous Execution S2 — fill-симуляция pending limit/stop**
  в `liquidity_desk/trading/paper_engine.py` (S1 был `4dc97c8`). Только закрытые
  H1-бары, детерминированно, без сети/брокера:
  - pending заполняется лишь на барах после размещения и до `expires_at`
    (бар, открытый на границе истечения, сначала истекает, не заполняется);
  - penetration buffer = `spread_pct * trigger * 1.0` (та же оценочная
    `config/costs.json`, `measured=false`), простое касание уровня не fill;
  - limit: исполнение по limit, при гэпе сквозь лимит — по `open` (price
    improvement); limit никогда не проскальзывает хуже своего уровня;
  - stop: гэп — по `open`, иначе по триггеру; adverse slippage =
    `spread_pct * trigger * 1.0`, зажат в диапазон `high/low` бара (OHLC не
    знает путь внутри бара);
  - `order["fill"] = {price, bar_time, trigger, requested_entry, penetration,
    penetration_excess, buffer, slippage, spread_pct, measured: false,
    model: "closed_h1_ohlc_assumption"}`; `entry` становится фактической ценой
    fill, исходный триггер сохранён в `requested_entry`;
  - после fill ордер становится `open`; SL/TP проверяются со следующего бара
    (бар fill не закрывает сделку тем же баром — путь внутри бара неизвестен);
  - если в одном баре затронуты и SL, и TP — консервативно SL +
    `ambiguous_exit=true`; у однозначного выхода `false`; в stats добавлен
    `ambiguous_exits`; `mark_to_bars` возвращает `filled` (и по счетам при
    `account="all"`);
  - `cancel_order`/expiry/статусы S1 не менялись; partial fills по-прежнему
    не симулируются (честное ограничение OHLC).
  Новый `tests/test_paper_fills.py` (15 тестов: buffer, limit level/gap,
  stop level/gap/slippage, sell-симметрия, pending→TP, запрет same-bar exit,
  expiry, исторические бары, ambiguous_exit, account="all").
  Проверка: `pytest -q` → **680 passed**; `/opt/venv/bin/ruff check .` clean;
  `node tests/*.mjs` ok (`soon pages render: 17 ok`); `git diff --check` clean.
  S3 (формальное резервирование маржи) по-прежнему ждёт явного одобрения
  владельца.

- ВЫПОЛНЕНО 25.12: **Autonomous Execution S4 — автономный paper-тик**
  в `liquidity_desk/webui.py`. Кэш-онли, детерминированно, без сети/брокера:
  - `POST /api/paper/tick` → `_paper_tick_once`: закрытые H1-бары из кэша →
    `_paper_data_quality` (fail-closed integrity gate) → opt-in авто-сигнал →
    `paper_engine.mark_to_bars(account="all")`;
  - символы с `ok=false` не попадают в mark и остаются видны в
    `data_quality` с честной причиной; live-бар в mark не передаётся;
  - фоновый поток `paper-tick` только при `LD_PAPER_TICK_S > 0` (по
    умолчанию выключен), интервал ≥ 3600 с; перед тиком асинхронное
    обновление кэша H1 (D1 — если включён `LD_PAPER_AUTO`), ожидание 15 с;
  - `LD_PAPER_AUTO=1`: `analyze_symbol` на кэше закрытых H1/D1 (fetcher
    только из кэша) → `build_signal` → `process_signal`; entry = close
    подтверждённой закрытой H1, WAIT и вето Risk Engine не обходятся;
    `signal_id=paper-tick:<symbol>:<bar_time>` (повторный тик — duplicate);
  - `/api/health` аддитивно отдаёт `paper_tick_interval_s`,
    `paper_tick_min_interval_s`, `last_paper_tick_at`,
    `last_paper_tick_count`, `last_paper_tick_error`.
  Новый `tests/test_paper_tick.py` (8 тестов). Проверка: ruff clean, полный
  `pytest -q` → **688 passed**, node render tests ok. S3 gated; S5–S8 далее.

- ВЫПОЛНЕНО 25.12: **Phase C (S5) — setup-level vs execution-level статистика**
  в `paper_engine.py` + `strategy_intelligence.py`:
  - `build_signal` получил `setup_id` (default = `signal_id`, можно задать
    общий setup); `process_signal` пишет `setup_id` в сигнал и ордер, без
    явного id выводит `setup:<signal_id>`;
  - `execution_seq` присваивается любому ордеру с `setup_id` (включая
    market), `None` у ручных без setup;
  - `stats.setup_level`: `n_setups`, `n_with_signal`, `n_with_order`,
    `n_resolved`, `wins`, `winrate`/`setup_winrate`, `avg_closed_r`,
    `unassigned_signals`, `unassigned_orders`; winrate по setup (агрегат
    `closed_r` исполнений setup > 0), независимая единица — setup;
  - `stats.execution_level`: `n_orders`, `n_fills`, статусы ордеров и
    сигналов, `fill_rate`, `expiration_rate`, `cancel_rate`,
    `signal_fill_rate`, `signal_expiration_rate`, `rejection_rate`,
    `missed_rate`, явные `rate_bases` (orders vs signals) и `percent_0_100`;
    пустая выборка — `None`; execution-level не смешивается с setup-level;
  - legacy-ордера/сигналы без setup видны как `unassigned_*`, не прячутся.
  Новый `tests/test_paper_setup_stats.py` (4 теста). Проверка: ruff clean,
  полный `pytest -q` → **692 passed**. S3 gated; S6–S8 далее.

- ВЫПОЛНЕНО 25.12: **Phase D (S6) — cost scenarios + expectancy sensitivity**
  в `costs.py`, `strategy_intelligence.py`, `paper_engine.py`,
  `web/paper.html`:
  - `cost_scenarios()` → `base`, `pessimistic` (2×), `optimistic` (0.5×) на
    configured spread/commission/swap; `measured=false`; базовый сохраняет
    measured исходника, масштабированные всегда `assumption_scenario`/
    `measured=false`; `symbol_costs/cost_r/net_r` не тронуты;
  - `expectancy_under_scenarios(trades)` — средний net R, avg gross/cost,
    total, winrate, PF по сценариям; пустая выборка → `no_data`/`None`,
    некорректные строки видны в `skipped_trades`, все сценарии
    `measured=false`;
  - `account_diagnostics.cost_scenarios`, `stress_2x_cost_net_r` = pessimistic;
    `snapshot.cost_scenarios` по закрытым ордерам;
  - UI-индикатор `#costScenarios` в `web/paper.html` (оптим/база/пессим,
    `assumption, measured=false`, честное «нет закрытых сделок»).
  Новый `tests/test_cost_scenarios.py` (5 тестов). Проверка: ruff clean,
  полный `pytest -q` → **697 passed**, node soon render ok. S3 gated;
  S7–S8 далее.

- ВЫПОЛНЕНО 25.12: **Phase E (S7) — UI pending/fill/expiry/cost + cancel API**
  в `liquidity_desk/webui.py` и `web/paper.html`:
  - `POST /api/paper/orders/{order_id}/cancel` (`paper_cancel`): только
    pending, опциональный `{reason}` (до 300 символов), валидация body 422,
    терминальные/открытые статусы → `ok=false` с причиной;
  - форма: `type` (market/limit/stop), `expires_at` (часы для limit/stop),
    `setup_id`; таблица: тип, setup_id#execution_seq, статус, fill/expiry
    (цена/триггер/slippage/expires_at), издержки measured/assump, кнопки
    «закрыть»/«отменить»;
  - KPI pending/истекло/ambiguous, строка `#execStats` (fill-rate,
    expiration, cancel, missed; базы orders/signals, симуляция).
  Новый `tests/test_paper_ui_cancel.py` (4 теста). Проверка: ruff clean,
  node render tests ok, полный `pytest -q` → **701 passed**. S3 gated;
  S8 далее.

- ВЫПОЛНЕНО 25.12: **Phase F (S8) — design-only `ExecutionAdapter`**
  в `docs/EXECUTION_ADAPTER.md`: контракт `capabilities/submit/cancel/get/
  list_open/reconcile/health/events`, idempotency и crash recovery,
  состояния/терминальность/`unknown` fail-closed, разделение
  Signal/Risk/Adapter, kill-switch/arming без кода активации, маппинг на
  paper-контур и definition of done. Live-режим не реализован и не включён.
  S3 остаётся gated до явного одобрения владельца.

- ВЫПОЛНЕНО 25.12: **S3 — формальное резервирование маржи/плеча (paper,
  assumption)** по явному одобрению владельца, в `risk_guard.py`,
  `sizing.py`, `paper_engine.py`, `config/risk_guard.json`, `web/paper.html`:
  - `margin_leverage=30`, `max_margin_pct=50.0` — настроенное допущение
    (`measured=false`, `source=assumption`), не venue-спека; формула
    `required_usd = lots * contract * price * quote_to_usd / leverage`,
    отсутствие FX-конверсии/невалидный конфиг → fail-closed veto;
  - `pre_trade_check` проверяет `reserved_margin_usd + required_usd <=
    equity * max_margin_pct / 100`, отдаёт детали `margin`; pending/open
    ордера занимают `max_concurrent` и резервируют маржу; `order["margin"]`
    авторитетен на весь срок жизни ордера; cancel/expire/close освобождают
    резерв; legacy без маржи пересчитывается, при отсутствии FX — veto и
    `margin.status=incomplete` в snapshot; snapshot отдаёт `margin`
    (`reserved_usd`, `pending_reserved_usd`, `open_reserved_usd`,
    `cap_usd`, `leverage`, `complete`, `measured=false`);
  - UI: KPI «маржа $» + `#marginInfo` с явной пометкой assumption/
    measured=false и «не спецификация брокера».
  Новый `tests/test_paper_margin_reservation.py` (6 тестов). Проверка:
  ruff clean, node soon render `17 ok`, полный `pytest -q` → **707 passed**,
  live `/api/paper*` smoke после перезапуска. Paper-only; live/S8 не
  активированы.

- ВЫПОЛНЕНО 26.12.2026: **OVERNIGHT MASTER DEVELOPMENT — Phases A→N, 9 верифицированных
  локальных коммитов** (`e51b333` → `5a12382`, push не выполнялся):
  - A `74e4eca`: `docs/OVERNIGHT_ARCHITECTURE_MAP.md` (сверка кода с аудитами),
    2 детерминированных теста `tests/test_data_integrity.py`.
  - B `59fe33c`: opt-in `core/venue_specs.py` + `core/sizing.py` (`venue_spec=None`),
    incomplete=conservative, `tests/test_venue_specs.py` (8).
  - C/D `f6c02b6`: `core/scenario_diagnostics.py` (bull/bear/neutral evidence,
    H1-close invalidation, MTF, WAIT default), `/api/scenario/diagnostics`, 5 тестов.
  - E/F `5a12382`: `research/lifecycle_audit.py` (read-only аудит полей/инвариантов
    SINGLE ENTRY и LOT ACCELERATION + ограниченное сравнение роста с anti-martingale
    и tail-risk/ruin диагностикой), `tests/test_lifecycle_audit.py` (6).
  - G `0f44a60`: append-only `core/signal_registry.py`, opt-in mirror в
    `paper_engine.process_signal`, 3 read-only API, 6 тестов.
  - H `d443d8d`: observation-only `trading/shadow_mode.py` (MFE/MAE в R и %,
    консервативный same-bar SL tie-break), `/api/shadow-mode`, 6 тестов.
  - K `c64def6`: `research/filter_contribution.py` (Holm, paired bootstrap,
    HOLDOUT rejection, обязательные data_quality/risk_engine), 3 теста.
  - L `a714877`: `research/agent_ab.py` (preregistered A/B агентов, DEV/OOS Holm,
    latency/cost, без LLM/сети), 3 теста.
  - M `f20da91`: общий `core/metrics.py`, `/api/metrics`, детерминированный E2E
    fixture, 6 тестов.
  - N: `docs/OVERNIGHT_MASTER_REPORT.md` (все 24 пункта), `.opencode/CHECKPOINT.md`,
    VERIFIED-коррекция в `README.md`.
  Проверка: `pytest -q` → **767 passed**; `ruff check .` → clean; все 12
  `tests/*render_test.mjs` → OK; `var/paper_state.json` не изменялся (0 ордеров).
  F9/F9b остаются NO-GO, `measured=false`, HOLDOUT запечатан; прибыльность не
  заявлена. Phase I/J: только верификация и изолированная диагностика, без
  активации автономной торговли или изменения исполнения/риск-контролей.

- ВЫПОЛНЕНО 26.12.2026 (продолжение): **Phase J/M follow-up, 2 верифицированных коммита**
  (`201e08b` → `7878407`, push не выполнялся):
  - `07afab9`: в `paper_engine.py` закрытые ордера получили наблюдаемые
    post-entry `mfe_r`/`mae_r`/`mfe_pct`/`mae_pct`/`mfe_mae_bars`/`mfe_mae_source`
    из реальных закрытых H1-баров (`marked_bars` с OHLC, обратная совместимость
    с legacy int timestamps); pre-entry и entry бары исключены из расчёта;
    агрегаты в `_stats` и `core/metrics.py`; `tests/test_paper_mfe_mae.py` (5).
  - `7878407`: унифицирована конвенция MFE/MAE — положительная величина
    adverse excursion в R (%) во всех слоях (paper, shadow, lifecycle_audit,
    metrics); новый `core/exit_diagnostics.py` (giveback, MFE capture, bounds
    anomalies, честный sample-size verdict, `diagnostic_only=True`) подключён
    к `/api/metrics`; `tests/test_exit_diagnostics.py` (4).
  - `docs/POSITION_MANAGEMENT_SPEC.md`: формальная спецификация partial TP /
    break-even / trailing stop с консервативным same-bar tie-break и списком
    обязательных детерминированных тестов (**только дизайн, исполнение не
    изменено**).
  Проверка: `pytest -q` → **776 passed**; `ruff check .` → clean; все 12
  render-тестов → OK; `/api/metrics` read-only → `NO_OBSERVED_EXCURSIONS`,
  `var/paper_state.json` не изменялся (0 ордеров).

- ВЫПОЛНЕНО 26.12.2026 (продолжение по слабо проработанным аспектам): **4 верифицированных коммита**
  (`b3aa8ef` → `0c5c68b`, push не выполнялся):
  - `688c520`: `liquidity_desk/data/provider_capabilities.py` — read-only матрица
    возможностей провайдеров из реальных констант `providers.py` (без сети и утечки
    ключей), `/api/provider-capabilities`, `tests/test_provider_capabilities.py` (5).
    Зафиксированы реальные ограничения: у Yahoo нет нативного H4, Finnhub forex
    не обслуживает crypto, у Kraken нет GBPJPY, XAUUSD — proxy.
  - `f4a67a5`: `research/lifecycle_comparison.py` — read-only сравнение
    `single_entry` vs `lot_acceleration` по общим определениям `core.metrics`,
    `core.exit_diagnostics` и `audit_paper_lifecycle`, только уникальные общие
    `signal_id`, вердикт `DESCRIPTIVE_ONLY_NOT_INDEPENDENTLY_VALIDATED`;
    `/api/lifecycle-comparison`, `tests/test_lifecycle_comparison.py` (5).
    `lot_acceleration` не подключён к автономному циклу намеренно.
  - `fec9321`: `core/exit_diagnostics.py open_order_excursions` — read-only
    текущие MFE/MAE открытых ордеров из реальных `marked_bars` через
    `paper_engine._observed_excursion_r`, без фабрикации и мутации ордеров;
    подключено к `combined_report` / `/api/metrics`, +2 теста.
  - `0c5c68b`: read-only страница `/diagnostics` (`web/diagnostics.html`),
    объединяющая `/api/provider-capabilities`, `/api/metrics` и
    `/api/lifecycle-comparison` с явными оговорками; пункт меню и RU/EN-метки в
    `web/shell.js`, `web/i18n.js`; `tests/diagnostics_render_test.mjs` (успех и
    ошибка загрузки) + тест маршрута в `tests/test_routes.py`.
  - Документация приведена в соответствие: `docs/OVERNIGHT_ARCHITECTURE_MAP.md` §3
    (закрытые и оставшиеся пробелы), `docs/OVERNIGHT_MASTER_REPORT.md`,
    `.opencode/CHECKPOINT.md`, `README.md` (актуальный счётчик тестов).
  Проверка: `pytest -q` → **789 passed**; `ruff check .` → clean; все 13
  `tests/*render_test.mjs` → OK; read-only `/api/lifecycle-comparison` →
  `NO_CLOSED_ORDERS`, аномалий 0; `var/paper_state.json` не изменялся.
  F9/F9b NO-GO, `measured=false`, HOLDOUT запечатан; прибыльность не заявлена.
  Остаются внешние блокеры (измеренные издержки, реальные venue specs, чистые
  H1-фиды) и гейтованные изменения (partial TP / break-even / trailing по
  `docs/POSITION_MANAGEMENT_SPEC.md`, календари праздников, live cross-source).

- ВЫПОЛНЕНО 29.12.2026: **детерминированный тест D1 fallback + опциональный
  проверенный календарь праздников/ранних закрытий** (2 коммита: `a2674b6`,
  `842b6fd`; push в `origin/main` после документации):
  - `a2674b6`: `tests/test_paper_tick.py::test_paper_d1_fallback_resamples_validated_h1_6mo_without_network`
    больше не зависит от дня недели: синтетические 8- и 2-слотовые разрывы
    выбираются в будний открытый блок; продакшн-пороги `_paper_data_quality` и
    integrity gate не ослаблялись;
  - `842b6fd`: `liquidity_desk/data/market_calendar.py` — опциональный локальный
    календарь (`LD_MARKET_CALENDAR`, JSON) с обязательной валидацией
    provenance (`_meta.source`, `verified=true`), IANA timezone, дат/времени,
    дублей и конфликтов full/early/late; `full_closures`, `early_closes`,
    `late_opens` в локальном времени площадки; без сети, без встроенного
    биржевого календаря (по умолчанию пусто);
  - `providers.integrity_check` исключает из gap-детектора только слоты,
    доказанно закрытые загруженным календарём, и возвращает
    `calendar_configured/source/error/closures_skipped/skip_reasons`;
    невалидный конфиг виден в отчёте и fail-closed при `policy="reject"`;
    поля календаря проброшены в `_paper_data_quality` и D1-диагностику;
  - read-only `/api/market-calendar`; 10 новых детерминированных тестов в
    `tests/test_market_calendar.py` (валидация, timezone, full/early/late,
    интеграция с integrity_check и paper quality, API);
  - проверка: `pytest -q` → **814 passed in 193.01s**; `ruff check .` → clean;
    все 13 `tests/*render_test.mjs` → OK; `var/paper_state.json` не изменялся
    (sha256 `15f5c05d…`, 0 ордеров). `signal_from_features`, Risk Engine, S3,
    исполнение, позиционное управление и автономная торговля не изменялись.
    Остаётся внешним блокером: реальный экспорт календаря от брокера/биржи и
    live-loop cross-source отчётность (`providers.cross_source_check` не
    подключён к авто-циклу).

- ВЫПОЛНЕНО 29.12.2026 (продолжение): **CME metals daily maintenance break в
  gap-детекторе** (`186d009`):
  - `providers.py`: `METAL_MAINTENANCE_ET = 17:00–18:00 ET`, применяется в
    `_slot_closed` только к `asset_class="metal"` для Mon–Thu с существующим
    NY/DST-якорем (Fri/Sun покрыты weekly close/reopen); forex-слоты 17:00 ET
    не маскируются;
  - эмпирическая проверка на кэше Yahoo XAUUSD H1 (GC=F proxy): 32/32 слотов
    Mon–Thu 17:00 ET отсутствуют за 8 недель; `gap_count` 2mo-кэша снизился
    102→70, 1mo — 52→35; остаточные gap'и — праздничные закрытия (Thanksgiving
    26–27.11, Christmas 24–25.12), которые без проверенного operator-календаря
    по-прежнему честно флажатся;
  - 2 новых детерминированных теста в `tests/test_data_integrity.py` (DST для
    EST/EDT, metals-only, maintenance-слот не gap, реальный пропуск рядом
    остаётся gap);
  - проверка: профильный набор **40 passed**; полный `pytest -q` →
    **816 passed in 223.74s**; `ruff check .` → clean; все 13
    `tests/*render_test.mjs` → OK; `var/paper_state.json` не изменялся
    (sha256 `15f5c05d…`, 0 ордеров, 0 сигналов). `signal_from_features`,
    Risk Engine, S3, исполнение и автономная торговля не изменялись.

- ВЫПОЛНЕНО 29.12.2026 (продолжение): **read-only cross-source discrepancy
  reporting в live-пути** (`0c9a16b`):
  - `liquidity_desk/data/cross_source_monitor.py` — чистый детерминированный
    отчёт расхождений между снимками разных провайдеров для одного кэш-ключа
    через `providers.cross_source_check(policy="flag")`; без сети, без мутации
    свечей, флаги `read_only`/`production_change_allowed=false`/
    `affects_signal_logic=false`/`affects_order_logic=false`;
  - `webui._candle_fetch` сохраняет предыдущий снимок другого провайдера в
    `.alt.json` только при failover/recovery (дополнительных сетевых запросов
    нет); `_paper_tick_once` добавляет аддитивное поле `cross_source`;
    новый read-only `/api/cross-source?symbol=&interval=`;
  - честный статус `insufficient_sources`, пока для ключа закэширован лишь
    один провайдер (на текущем кэше 41 группа, 0 сравнений);
  - 6 новых детерминированных тестов в `tests/test_cross_source_monitor.py`
    (расхождения цен/fidelity, допуск, insufficient, malformed, сохранение alt,
    интеграция с tick/API, отсутствие двойного счёта memory+disk);
  - проверка: `pytest -q` → **822 passed in 220.41s**; `ruff check .` → clean;
    все 13 `tests/*render_test.mjs` → OK; `var/paper_state.json` не изменялся
    (sha256 `15f5c05d…`, 0 ордеров). `signal_from_features`, Risk Engine, S3,
    исполнение и автономная торговля не изменялись.

- ЖИВОЙ СРЕЗ РЫНКА 29.12.2026 22:39–22:47 UTC (без изменений кода/торговли):
  - `thesis.collect(force=True, workers=2)` → 10/10 инструментов, источник
    Yahoo Finance (probe 200, 180.6 с), `errors=None`, `degraded=None`;
    снимок `2026-12-29T22:39:52.323839+00:00`; H1-бары последнего часа
    формируются (`last_bar_final=false`), `integrity.ok=true` для всех 13
    проверенных H1-рядов (FX/металлы имеют 13–35 пропущенных слотов, крипта 0);
    D1 FX отклонён проверкой `invalid candles: impossible OHLC geometry`,
    поэтому 7д/30д для FX не считались; DAX D1 `stale=true` ожидаемо (рынок
    закрыт с 16:30 UTC);
  - записан прогноз в журнал `verdict_log.record_assistant`:
    `id=a8c81be425f147419c91bb7e86dfc168`,
    `snapshot_at=2026-12-29T22:39:52.323839+00:00`,
    `created_at=2026-12-29T22:50:22.443479+00:00`,
    `timestamp_order_valid=true`, `horizon_hours=36`, `entrypoint=live-market-check`,
    `model=Tencent Hunyuan Hy (Hy4 Flash, OpenCode assistant)`; снимок
    `verdict.market_snapshot` (`LD_PATTERNS=0`), зоны буквально из
    `candidate_reversal_levels`;
  - широта 7 short / 3 long / 0 none; у всех 10 согласование 4/4 ТФ, но
    `signal_from_features` = `neutral`, tier C, все `wait` (вход не близко /
    вне kill-zone / холдаут не пройден / нет бэктеста):
    XAUUSD short (3556.2, 24ч −1.41%), GBPUSD short (1.274, −0.25%),
    EURUSD short (1.063, −0.45%), GBPJPY short (207.066, −0.27%),
    AUDUSD short (0.650, −0.18%), EURJPY short (172.889, −0.40%),
    BTCUSD short (47947.828, −1.08%, ~−19.2% за 30д, без бэктеста),
    DAX long (26493.641, +0.19% D1, +2.14% за 7д, холдаут n=4),
    USDJPY long (162.699, +0.03%, холдаут n=9),
    USDCHF long (0.868, +0.36%);
  - крипта вне `YAHOO_SYMBOLS` (дополнительно, keyless Yahoo, не в журнале):
    ETH-USD 1537.71 (24ч −1.31%, 30д −7.53%), XRP-USD 0.7512
    (24ч −2.15%, 30д −20.26%), SOL-USD 59.36 (24ч −0.25%, 30д −18.09%):
    широкий месячный откат, за сутки снижение умеренное;
  - издержки `measured=false`, F9/F9b NO-GO, HOLDOUT запечатан; сценарные
    проценты субъективны и не калиброваны; `var/paper_state.json` не тронут
    (0 ордеров, 0 сигналов).

- ВЫПОЛНЕНО 30.12.2026: **read-only cross-source панель на `/diagnostics`**
  (`97d0ef4`):
  - `web/diagnostics.html` запрашивает `/api/cross-source` и показывает
    статус, checked/skipped, disagreements/metadata mismatches, tolerance,
    флаги `read_only`/`production_change_allowed`/`affects_signal_logic`/
    `affects_order_logic`, сравненные и пропущенные группы; при ошибке
    загрузки — честное сообщение, страница не падает;
  - обновлены `tests/diagnostics_render_test.mjs` (фикстура, 6/6 источников,
    успешный и ошибочный путь) и `tests/test_routes.py`;
  - проверка только точечная (полный прогон не запускался по просьбе
    владельца): `node tests/diagnostics_render_test.mjs` → OK,
    `pytest -q tests/test_routes.py::test_diagnostics_page_is_readonly_view_of_diagnostic_apis tests/test_cross_source_monitor.py`
    → **7 passed**, `ruff check` по изменённым файлам → clean;
  - дополнительно в runtime-кэш `var/cache/candles` положены реальные
    Kraken-снимки `.alt.json` для BTCUSD/EURUSD/USDJPY/XAUUSD 1h/2mo (через
    `providers.fetch(..., prefer="kraken")`; в git не входят). Отчёт
    `/api/cross-source` на них: `status=disagreement`, 4 группы сравнены,
    37 пропущены: BTCUSD 14 расхождений/700 overlap, EURUSD 4/489,
    USDJPY 1239/487, XAUUSD 1790/448. XAUUSD — proxy XAUT (базис отличается),
    USDJPY Kraken `ZUSDZJPY` заметно расходится с Yahoo (требует отдельной
    проверки перед использованием как эталона); сигналы/ордера/гейты не
    затронуты, отчёт остаётся read-only диагностикой.

- ВЫПОЛНЕНО 30.12.2026: **Kraken free OHLC cap — fail closed** (`ff0f49f`):
  - прямыми запросами подтверждено: Kraken `/0/public/OHLC` игнорирует `since`
    старше ~720 баров и отдаёт максимум 721 бар (1h ≈ 30д, 4h ≈ 120д,
    15m ≈ 7.5д); раньше `kraken()` молча возвращал усечённый ряд как полный
    запрошенный range;
  - `providers.py`: `KRACKEN_MAX_BARS=720`, допуск покрытия 5%
    (`KRACKEN_COVERAGE_TOLERANCE`), новый `InsufficientHistoryError`;
    диапазоны, которым нужно больше истории (например 1h/2mo, 15m/60d,
    5m/1mo, 4h/6mo), отклоняются до сетевого запроса (или после ответа, если
    покрытие короче), а `fetch()` не помечает Kraken упавшим по этому поводу
    (circuit breaker не срабатывает); в `KRACKEN_RANGE_DAYS` добавлены `5d` и
    `60d`; срез данных — `tail(need)` вместо `iloc[:need]`;
  - `provider_capabilities.py`: в матрицу добавлен `max_history_bars` (720 для
    Kraken, `None` для остальных);
  - тесты: `test_provider_validation.py` (отказ по cap без сети, приём полного
    721-барового 1h/1mo, отказ при коротком ответе, отсутствие circuit-breaker),
    `test_provider_capabilities.py`; точечно **94 passed** + **11 passed**
    (`chart_cache`, `cross_source_monitor`, diagnostics route), `ruff` clean;
    полный `pytest -q` не запускался по просьбе владельца;
  - следствие: при недоступном Yahoo и диапазонах вне cap Kraken-фолбэк теперь
    честно отдаёт ошибку (thesis использует прошлый good-bank), а не строит
    уровни по молча усечённой истории; сигналы, Risk Engine, S3, paper state не
    изменены.

- ВЫПОЛНЕНО 30.12.2026: **read-only панель календаря на `/diagnostics`**
  - `web/diagnostics.html` запрашивает `/api/market-calendar` и показывает
    статус (`configured`/`not configured`), `env_var`, source/verified,
    exported_at, флаги `affects_gap_detection`/`affects_order_logic`,
    `read_only`/`production_change_allowed`, note и таблицу классов активов
    (timezone, full_closures, число early_closes/late_opens); при ошибке
    загрузки — честное сообщение, страница не падает;
  - обновлены `tests/diagnostics_render_test.mjs` (фикстура `CAL`, 7/7
    источников, успешный и ошибочный путь) и `tests/test_routes.py`;
  - проверка точечная (полный прогон не запускался): `node
    tests/diagnostics_render_test.mjs` → OK; `pytest -q` по диагностическому
    route, `test_market_calendar.py`, `test_cross_source_monitor.py` → **17
    passed**; `ruff check tests/test_routes.py` → clean; сигналы, Risk Engine,
    S3, paper state не изменены.

- ВЫПОЛНЕНО 30.12.2026: **деградация → advisory governance-задача в Research Orchestrator**
  - `research_orchestrator._account_evidence` теперь вызывает Phase 2
    `degradation_monitor` (read-only) и сохраняет состояние в
    `evidence.accounts[strategy].degradation`; для WARNING/DEGRADED/SUSPENDED
    добавляются observed-факт `degradation_state` и weakness
    `STRATEGY_DEGRADATION` (severity high для DEGRADED/SUSPENDED, medium для
    WARNING), без изменения стратегий/лимитов/paper state;
  - lifecycle доведён до явных артефактов: research task категории
    `STRATEGY_DEGRADATION` (`hypothesis_type=degradation_review`) → гипотеза с
    acceptance/rejection критериями → advisory-предложение
    `degradation_governance_review` (`status=PROPOSED_NOT_APPLIED`,
    `production_change_allowed=false`, `requires_human_review=true`) →
    audit-событие `degradation_governance_task` в append-only реестре цикла
    (повтор того же состояния не дублируется; смена state/reasons/flags
    пишет новое событие); в отчёт добавлена секция `degradation` и строка
    состояний;
  - тест `test_degradation_lifecycle_reaches_advisory_governance_task`:
    DEGRADED single_entry, HEALTHY lot_acceleration, задача/гипотеза/
    предложение/audit и отсутствие дубля при повторном цикле;
  - проверка точечная: `pytest -q tests/test_research_orchestrator.py
    tests/test_research_lab.py tests/test_strategy_research.py` → **27 passed**;
    `ruff check` по изменённым файлам → clean; полный `pytest -q` не
    запускался; F9/F9b NO-GO, HOLDOUT sealed, costs measured=false, авто-изменения
    и ордера отсутствуют.

- ВЫПОЛНЕНО 30.12.2026: **read-only ledgers/venue на `/diagnostics` и governance preflight**
  - `web/diagnostics.html` дополнительно запрашивает `/api/shadow-mode`,
    `/api/signal-registry`, `/api/venue-specs` и показывает в панели
    `LOCAL READ-ONLY LEDGERS / VENUE SPECS` shadow-сводку (observations/evaluated,
    by_outcome/strategy/session, MFE/MAE/close, sample caveats), signal-registry
    (signals/events/seq_ok/terminal, by_status, append_only, recent count) и
    venue specs (loaded/measured, authoritative_symbols, conservative flags,
    source_env); при ошибке любого источника — честная отдельная строка,
    общий KPI/мета-статус `10/10` или «есть ошибки загрузки»;
  - `strategy_research.governance_preflight()` — advisory preflight для
    governance-записи: проверяет обязательные поля/стратегию/запрет
    `ACTIVE`/HOLDOUT, выдаёт предупреждения о `supporting_run_id`,
    `rollback_config`, `test_names`, OOS-reference и явном `costs_measured`
    (`false` — допустимая оговорка assumptions, `true` требует `costs_source`);
    результат сохраняется в `change.preflight` при регистрации, ничего не
    активирует (`production_change_allowed=false`, `auto_activation_allowed=false`);
  - тесты: обновлены `tests/diagnostics_render_test.mjs` (10 источников,
    success + error) и `tests/test_routes.py`; добавлен
    `test_governance_preflight_warns_and_never_activates`;
  - проверка точечная: `pytest -q tests/test_strategy_research.py
    tests/test_research_orchestrator.py tests/test_research_lab.py
    tests/test_routes.py::test_diagnostics_page_is_readonly_view_of_diagnostic_apis
    tests/test_market_calendar.py` → **39 passed**; `node
    tests/diagnostics_render_test.mjs` → OK; `ruff check` по изменённым файлам
    → clean; полный `pytest -q` не запускался; сигналы/Risk Engine/S3/paper state
    не изменены.

- ВЫПОЛНЕНО 30.12.2026: **cost provenance в research results, retest-пара для degradation review, UI lifecycle**
  - `research_lab`: helper `cost_provenance(kind)` и структурированное поле
    `cost_provenance` в каждом результате (reversal/reversion:
    `measured=false`, `source=assumption`, `operator_export_env=LD_MEASURED_COSTS`,
    `operator_export_used=false`; regime: `source=none`);
    `results_summary` добавляет `costs_measured`, `costs_measured_runs`,
    `assumption_cost_runs` — оценочные издержки не выдаются за измерения;
  - `research_orchestrator.suggest_experiment_specs` теперь строит для
    гипотезы `degradation_review` preregistered пару через существующий
    `reversal_payoff` evaluator: control `cost_mult=1.0` vs experimental
    `cost_mult=2.0`, один `pair_id`, без нового движка сигналов/бэктеста;
  - `/research` показывает панель `DEGRADATION / GOVERNANCE LIFECYCLE`
    (состояния счетов, reasons/flags, audit-события
    `degradation_governance_task`, `production_change_allowed=false`) и в
    карточках экспериментов `costs_measured`/`cost_source`;
  - тесты: `tests/test_research_lab.py` (provenance, summary),
    `tests/test_research_orchestrator.py` (retest-пара, наличие панели);
  - проверка точечная: `pytest -q tests/test_research_lab.py
    tests/test_research_orchestrator.py tests/test_strategy_research.py` → **28 passed**;
    `ruff check` по изменённым Python-файлам → clean; inline JS `node --check`
    → OK; полный `pytest -q` не запускался; F9/F9b NO-GO, HOLDOUT sealed,
    costs measured=false, paper state и Risk Engine не тронуты.

- ВЫПОЛНЕНО 31.12.2026: **ночной аудит и исправление реальных дефектов диагностики/метрик (без изменения торговой логики)**
  - `1941e8a`: `daily_range.analyze_daily_range(now=None)` падал с TypeError
    (`max(..., None)`); теперь `as_of` = закрытие последнего закрытого бара.
    `breakout_quality` отклоняет non-finite/bool уровень; удалён мёртвый local.
  - `24b11b1`: `core.metrics.from_shadow_observations` для `tp_hit`/`sl_hit`
    берёт реализованный barrier R (`target_r` / `-1`), а не close бара барьера;
    `summarize_trades` игнорирует нечисловой `net_usd`; `max_drawdown_r/pct/usd`
    считаются peak-to-trough от начальной точки; `lifecycle_audit._simulate`
    отдаёт фактическую USD-просадку кривой и корректный R-drawdown;
    `shadow_mode.evaluate_bars` отклоняет `side=wait/none` вместо трактовки как sell.
  - `3c5ec34`: `data/orderbook.py` — поток только из trades возвращает
    `INCOMPLETE/no_book_state` вместо IndexError; no-op delta больше не даёт
    ложный OFI; absorption смотрит агрессированную сторону (buy→asks, sell→bids)
    на лучшем уровне; vacuum qty берутся из отсортированных по цене уровней.
  - `42153b3`: `providers.integrity_check` нормализует `fetched_at` один раз:
    numeric string принимается, invalid/non-finite/bool дают
    `invalid_fetch_time` вместо TypeError в stale-блоке.
  - `1229bee`: `sizing.clamp_risk` отклоняет NaN/Inf (раньше NaN превращался
    в max risk 2.0%); `load_limits` игнорирует non-finite config;
    `size_trade` veto на неизвестный символ и non-finite цену/курс;
    `venue_specs.align_lots` отклоняет неположительные lot_step/min/max.
  - Новые тесты: +11 (всего в offline-safe прогоне **833 passed, 2 skipped**;
    3 известных environment-зависимых fail: нет `var/cache` для daily-range API
    и нет `var/paper_state.json` для read-only route). `ruff check .` clean;
    Node render-тесты OK. Сигнальные формулы, Risk Engine, S3, paper state,
    F9/F9b NO-GO и HOLDOUT не изменялись.
  - Продолжение ночного аудита (без изменения торговой логики):
    `80ce9b0` калибровка игнорирует non-finite/битые вероятности и исходы
    (раньше NaN ронял `_reliability_rows`); `3903b49` `signals_log.stats/grade`
    устойчивы к non-dict строкам, non-finite R и битым `ctx`; `d7de8b8`
    `data/events.py` игнорирует битые записи истории, non-finite TR и
    восстанавливает повреждённый архив; `781be4a` календарь игнорирует битый
    `fetched_at`/non-dict события в кэше; `b25bf48` `filter_contribution._delta_bootstrap`
    индексирует квантили по фактическому числу bootstrap-выборок (раньше IndexError
    на разреженных непересекающихся плечах).
  - `1ee67ca`: добавлен `scripts/test_catalog.py` + сгенерированные
    `tests/CATALOG.md`/`tests/catalog.json` (815 Python-тестов + 13 node-файлов,
    краткое описание к каждому; `select/run --changed <path>` выбирает только
    связанные тесты по импортам; `check` проверяет свежесть каталога). Полный
    offline-safe прогон после всех правок: **841 passed, 2 skipped, 4 deselected**
    (3 известных environment-зависимых fail: кэш daily-range и отсутствие
    `var/paper_state.json`), 99.6 c; `ruff check` clean.
  - **Продуктовый разворот (31.12.2026):** `90888fe` — добавлены
    `docs/PRODUCT_SPEC.md` (spec-driven: цель, capability map, критерии, открытые
    вопросы по монетизации), `docs/README.md` (карта документации; legacy
    `SYSTEM_BRIEF` помечен superseded), обновлён README; сервисные скрипты
    (`restart_*`, `watchdog_services.sh`, `project_audit.py`) стали портируемыми
    через `scripts/_common.sh` (без хардкода `/root/work`), +2 теста.
    `b13a6e2` — `scripts/doctor.py` (read-only: manual/paper READY vs live
    blockers), fail-closed `risk_guard.enforce_holdout` при недоступных гейтах,
    `paper_samples.summary` устойчив к битым полям; +4 теста. Полный offline-safe
    прогон: **847 passed, 2 skipped, 4 deselected** (остались только 2
    environment-fail из-за отсутствия `var/` кэшей; `paper_state` появился после
    тестового paper-тика), 71 c; ruff clean; каталог обновлён (820 Python-тестов).

- **Продуктовые UI-детали (31.12.2026):** `21037bf` — главная `web/desk_v2.html` при `status=no_forecast` показывает понятное пустое состояние (RU/EN); `2233748` — пустое состояние предлагает кнопку «Обновить снимок» и ссылку на `/chart`, а мёртвая ссылка `/classic` убрана (роут ведёт редиректом на `/`); README исправлен про legacy `dashboard.html`; `fd64d40` — регрессионный тест на литеральные JS-ключи перевода, добавлен пропущенный `v2.calibration.low`; `5ee3548` — в шапке главной добавлен бейдж гейтов из `/api/gates`, а при `snapshot_stale`/`owner_override` — явное предупреждение со списком символов и ссылкой на `/capital` (RU/EN). `tests/desk_v2_render_test.mjs` расширен сценариями stale/override/clean/no-forecast; все 13 Node render-тестов OK, `test_ui_modes/test_ui_shell/test_trading_gates` → 39 passed; live `/api/gates` на порту 8765 подтверждает 5 stale и 4 override. Торговая логика/гейты/HOLDOUT не менялись. `599a16e` — кнопка «Обновить снимок» на главной (`/api/thesis?refresh=1`) с индикацией ожидания; `b5484ed` — при stale/degraded ответе показывается честное «снимок не записан», а не «обновлён». Полный offline-safe прогон после изменений: **848 passed, 2 skipped, 4 deselected** (2 env-only fail из-за отсутствия `var/` кэшей), ruff clean, 13 Node OK, каталог 821 Python-тест. `217f651` — `/capital` показывает по каждому гейту `source`, свежесть снимка (`stale/fresh` + возраст), `owner_override` и сводное предупреждение; soon-pages render test расширен. `7b3455d` — бейдж гейтов на `/` при недоступном/пустом `/api/gates` честно показывает «гейты: нет данных». `7c3e0d4` — `paper_samples.summary` отдаёт `latest_entry_points` по каждому символу (последний paper-сигнал/WAIT/quality-blocked с ценой, уровнями и причиной), а `/paper` показывает таблицу «Виртуальные точки входа (paper, не live)»; +тесты API/рендера.

- **M15 intraday research + CI fix (31.12.2026):** `2b2ad3b` — три теста (`test_breakout_quality`, `test_daily_range`, `test_lifecycle_comparison`) сделаны детерминированными без локальных `var/` кэшей; CI снова зелёный (2m14s). `636197b` — добавлен `liquidity_desk/research/m15_strategies.py`: ORB (`orb_m15`), liquidity sweep + reclaim (`liquidity_sweep_m15`), BOS + FVG retest (`bos_fvg_retest_m15`), EMA pullback (`ema_pullback_m15`), детерминированный next-open оценщик со stop-first и явными издержками, описательный `intraday_projection` (импульс в ATR/%, ATR-конверт), CLI и read-only `/api/research/m15` (только кэш 15m, без сети); `docs/M15_STRATEGIES.md` с источниками (Zarattini/Aziz ORB, BuildAlpha ICT/SMC, Backtrex) и ограничениями. 14 новых тестов; полный offline-safe прогон: **864 passed, 2 skipped, 4 deselected** (0 fail), ruff clean, каталог 835 Python-тестов. Стратегии не подключены к live/алертам/paper auto; F9/F9b NO-GO и measured=false не тронуты. `47806d5` — панель «M15 INTRADAY / ENTRY RESEARCH» на `/research` (выбор символа, описательный импульс/ATR-диапазон, сводка стратегий; честный `no_cache`); предварительный скан 10 символов на 60d Yahoo M15 (cost_r=0.05 assumption, без OOS) добавлен в `docs/M15_STRATEGIES.md` §5 как наблюдение, не доказательство edge. Добавлен `sweep()` (train/OOS split, выбор параметров только на train, OOS-сделки с `signal_bar>=split`, экспорт test-trades в CSV через `--out-trades`) и CLI `--sweep`; в `docs/M15_STRATEGIES.md` §6 описан протокол и предварительный sweep EURUSD/XAUUSD (BOS+FVG и sweep провалились на OOS; ORB/EMA положительны на малой выборке — не доказательство).

- **Vembit research layer + virtual paper replay (31.12.2026):** `2cf6bb4` (chart M15 panel + warm cache) and the following Vembit work. Added optional `research/vembit_layer.py` with 15 independent research rules based on Vembit's public list (EMA Trend Cross, Channel Breakout, RSI Reversal, Bollinger Mean Reversion, MACD Momentum, Supertrend Flip, Golden Cross, Ichimoku Cloud Breakout, Heikin Ashi Trend, Keltner Channel Breakout, Session Range Breakout, VWAP Reversion, FVG Retest, ICT Silver Bullet, Liquidity Sweep Reversal); Grid Trader/DCA excluded (scale-in not modelled). No Vembit API/account/keys/live integration; Vembit is new and unlicensed (Deepspot Ai LLC, Wyoming, Oct 2026, no financial licence, cross margin up to 1000x). Opt-in checkbox on `/research` and `/chart`, `vembit=1` on `/api/research/m15` (default off; core results unchanged), `--vembit` CLI; API M15 now uses explicit 0.05R assumption costs instead of 0.0R. Added `research/paper_replay.py`: isolated temporary paper state + historical clock, real `paper_engine` Risk Engine/sizing/margin cap/costs/ledger, M15 SL/TP marking; never touches `var/paper_state.json`. Deep stats: 10 symbols, 60d Yahoo M15 (50,468 bars), 4 core + 15 Vembit, train/OOS 70/30 selection only on train, cost 0.05R assumption: best OOS weighted net R was `v_golden_cross` +0.231R (n=143, 7/9 symbols >0, median PF 1.394) but small sample/multiple testing; `ema_pullback_m15` +0.041R (n=672), `v_fvg_retest` +0.036R (n=1151); most Vembit strategies negative OOS. Paper replay on 5 enabled paper symbols (EURUSD, GBPUSD, GBPJPY, XAUUSD, DAX; max 40 events/strategy/symbol): all vetoes were margin cap at 0.5% risk; paper cost model averaged 0.07-0.19R (above 0.05R assumption); default-param replay positive for 5/15 Vembit strategies (`v_ict_silver_bullet` +0.230R n=121, `v_session_range_breakout` +0.157R n=199, `v_ema_trend_cross` +0.087R n=155, `v_bollinger_mean_reversion` +0.018R, `v_supertrend_flip` +0.017R), 10/15 negative; OOS selected-params replay: `v_ict_silver_bullet` +0.223R (n=40, 18 veto), `v_session_range_breakout` +0.122R (n=79, 0 veto), `v_heikin_ashi_trend` +0.030R, `v_fvg_retest` +0.001R, all others negative; `v_golden_cross` -0.006R (n=46, 28 veto) so no promotion. Also fixed `paper_engine.close_order` to accept optional `exit_epoch` so replay time exits compute holding days from the bar clock, not wall clock; replay tables recalculated. `paper_status=paper_replay_only`, `promotion=research_only_no_promotion`; no strategy wired to live/alerts/paper auto; 0.01 min-lot and `lot_acceleration` account unchanged. Docs: `docs/VEMBIT_LAYER.md`, `docs/TRADING_SKILLS_RESEARCH.md`; tests `tests/test_vembit_layer.py` (9) and `tests/test_paper_replay.py` (4); F9/F9b NO-GO, HOLDOUT, measured=false untouched.

- **Quant audit + 0.01-lot small-deposit replay (31.12.2026):** added pure-Python `research/quant_audit.py` (percentile bootstrap CI for mean net R, normal-approximation t-stat/p-value, Monte Carlo bootstrap max drawdown; no dependencies, descriptive only) with `tests/test_quant_audit.py` (3). Bootstrap audit of the top Vembit/core OOS strategies (`docs/VEMBIT_LAYER.md` §3.3, 1000 resamples, seed 42): `v_golden_cross` +0.2310R CI -0.0539..+0.5271 p=0.132; `ema_pullback_m15` +0.0407R CI -0.0819..+0.1645 p=0.503; `v_fvg_retest` +0.0355R CI -0.0572..+0.1287 p=0.448; `v_session_range_breakout` -0.0006R CI -0.1992..+0.2213 p=0.996; `v_ict_silver_bullet` -0.0183R CI -0.3277..+0.2874 p=0.910 — all 95% CIs include zero, no statistical significance. Extended `research/paper_replay.py`: `min_lot_required_deposit(symbol, entry, stop)` (risk-budget + margin-cap floor for 0.01 lot, assumption) and `replay_events(..., equity=...)` (isolated small-deposit run; honest min-lot veto), `holding_days`; `tests/test_paper_replay.py` now 6 tests; §4.3 records required deposits at 1xATR/0.5% risk (EURUSD $73.86, GBPUSD $98.93, GBPJPY $170.96, XAUUSD $1254.28, DAX $64.81). Docs updated: Vembit layer §3.3/§4.3/§6, README, PRODUCT_SPEC, TRADING_SKILLS_RESEARCH, TASKS, CHECKPOINT. Full offline-safe suite: **887 passed, 2 skipped, 4 deselected** (0 fail); ruff clean; 13 Node render tests OK; catalog 858 Python tests. No production/risk/gate changes; F9/F9b NO-GO, HOLDOUT, `measured=false`, user `var/paper_state.json` untouched.

- **Walk-forward + BH multiple-testing audit (31.12.2026):** added anchored `walk_forward()` and CLI `--walk-forward` (`--folds`, `--initial-train-frac`, `--out-trades`, mutually exclusive with `--sweep`) to `research/m15_strategies.py`: expanding train prefix, parameters selected only on past bars, test events signal and enter inside the next fold; `tests/test_m15_strategies.py` +3 tests (now 21). Added `quant_audit.benjamini_hochberg()` + test (`tests/test_quant_audit.py` now 4). `docs/VEMBIT_LAYER.md` §3.4 walk-forward on 10 symbols/60d M15, cost 0.05R assumption, folds=3, initial_train_frac=0.4: `v_golden_cross` +0.1433R n=284 CI -0.0603..+0.3564 p=0.175 BH q=0.729 3/3 folds >0; `v_ict_silver_bullet` +0.1155R n=153 CI -0.1166..+0.3789 p=0.366 2/3; `v_session_range_breakout` +0.0503R n=333 CI -0.1033..+0.1954 p=0.510 2/3; `ema_pullback_m15` +0.0236R n=1368 p=0.583; `v_fvg_retest` +0.0037R n=2356 p=0.911; all 95% CIs include 0 and BH q > 0.7; at 0.15R only golden (+0.043R) and ICT (+0.016R) stay positive; no promotion (paper replay OOS still negative for golden). Full offline-safe suite: **891 passed, 2 skipped, 4 deselected** (0 fail); ruff clean; 13 Node render tests OK; catalog 862 Python tests. No production/risk/gate changes; F9/F9b NO-GO, HOLDOUT, `measured=false`, user `var/paper_state.json` untouched.

- **M5 BOS sniper offline research + NO-GO, paper min-lot deposit hint (31.12.2026):** added optional `df5=` injection to `research/m5_sniper.py` and new `research/m5_bos.py` (offline bench reusing live `m5_sniper.check`: closed M5 window, causal D1 EMA50 from prior days, H4 EMA50 label from completed 4h bars, next-open entry, stop-first, 24-bar hold, cost 0.05R assumption, 12h dedup, KZ/H4 subsets) + `tests/test_m5_bos.py` (4), `tests/test_m5_sniper.py` +1. `docs/M5_SNIPER_RESEARCH.md`: 10 symbols, Yahoo 5m 1mo (61,386 bars; 166 malformed D1 rows dropped), full 86 trades avg -0.2022R PF 0.627 WR 38.4%, OOS 21 avg -0.2789R PF 0.490 WR 28.6%; KZ-only full 29 avg -0.2145R, OOS 6 avg -0.5061R; H4 agree 65 avg -0.2027R; only XAUUSD full positive (+0.0568R, n=7); cost stress 0.10R -0.2522R / 0.15R -0.3022R; isolated paper replay OOS on 5 paper symbols: 9 closed, avg -0.4958R, avg paper cost 0.1211R, 5 SL / 4 manual / 0 TP, 0 veto. Verdict: NO-GO for active alerts; `config/sentinel_config.json` m5.enabled=false with reason; live code kept for observation. Moved canonical `min_lot_required_deposit` to `core/sizing.py` (paper_replay delegates), `/api/paper/validate` and `/api/paper/orders` return info-only `min_lot_required_deposit` on veto, `/paper` UI shows required deposit for 0.01 lot; +1 paper API test. Full offline-safe suite: **897 passed, 2 skipped, 4 deselected** (0 fail); ruff clean; 13 Node render tests OK; catalog 868 Python tests. HOLDOUT, F9/F9b NO-GO, `signal_from_features()`, Risk Engine/limits, `measured=false`, user `var/paper_state.json` untouched.

- **M5 research H4 causality fix (31.12.2026):** `m5_bos._h4_trends` now resamples 4h bars with left labels and only uses a bar when `start + 4h <= bar_time` (removed 5m/4h lookahead in the H4 label); added `test_h4_trend_uses_only_completed_4h_bars`; removed unused daily-EMA line in `m5_sniper._trends`. Full offline-safe suite: **898 passed, 2 skipped, 4 deselected** (0 fail); ruff clean; 13 Node OK; catalog 869 Python tests. Research-only/label fix; no live signal/gate/Risk Engine change.

- **D1 grading, Telegram bot commands, 0.01-lot hints (31.12.2026, `c289ce5`):** `d1_breakout.grade_signals()` + `--grade` grades pending markers by future D1 bars (hit/miss/time, stop-first, outcome_r); Telegram bot env fallback (`TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID`) and `/d1`, `/signals` commands; D1 signals now include `risk_0_01_usd`/`min_deposit_0_01_usd` from canonical `min_lot_required_deposit`, shown in desk D1 cards and Telegram (DAX ~$1336, EURUSD ~$2647, XAUUSD ~$36690 at 0.5% risk; Risk Engine untouched). DSR skill audit on D1 OOS: DSR 0.120 with N=64 (does not pass 95%; honest caveat in `docs/D1_BREAKOUT_STRATEGY.md`). Services running: webui :8000, d1_breakout loop, telegram_bot polling.

- **D1 validation scorecard 10/10 + paper replay (31.12.2026):** added `research/d1_validation.py` (closed-bar D1 simulation, cost stress 2x/3x, yearly/per-symbol OOS, isolated paper-engine replay with conversion prices, explicit 10-check scorecard) + `tests/test_d1_validation.py` (2). Result: 10/10 positive — full +0.0584R n=869, train +0.0364R n=518, OOS +0.0909R n=351 PF 1.182 WR 43.6%, 2x costs +0.0651R, 3x +0.0394R, 7/10 symbols, 3/4 years, paper replay OOS +0.1046R n=351 PF 1.207 0 veto avg cost 0.0066R. Report: `reports/d1_validation.json`; caveat: bootstrap CI still includes 0, costs assumption, not a forward guarantee.

- **Agents 10-seat local desk (31.12.2026):** added `trading/agent_desk.py`: deterministic 10-seat council (CHIEF/SCOUT/SIGNAL/SNIPER/RISK/EXIT/WHALE/RUG/VERIFY/JOURNAL) on real D1 signals, events appended once per signal id to `var/agent_events.jsonl`, no network/LLM/orders; wired into `d1_breakout.run_once` and CLI; `tests/test_agent_desk.py` (2); live `/api/agents` shows all 10 seats with events.

- **D1 Breakout entries on chart + Telegram + design pass + skills (31.12.2026):** installed trading skills in project scope (`quant-foundations` six skills from aperiodic-io/quant-skills: backtest-audit, lookahead-audit, market-data-hygiene, overfitting-control, performance-metrics, signal-evaluation; design skills `clean`/`modern` from eraseredraw/awesome-design-skills). Removed blanket live/Vembit prohibitions from README/PRODUCT_SPEC/CHECKPOINT/VEMBIT_LAYER/TARGET_SYSTEM_ARCHITECTURE/SYSTEM_BRIEF (secrets/HOLDOUT/fabrication rules kept). Added `trading/d1_breakout.py`: Donchian-20 D1 breakout, 2×ATR stop, 4R target, 20-day hold; 10 symbols Yahoo D1 10y, closed bars only, next-open/stop-first research, cost assumption. Train 2017-2022 518 trades +0.0364R PF 1.067; OOS 2023-2026 351 trades +0.0906R PF 1.181 WR 43.6%, 7/10 symbols >0, 3× costs +0.0392R, CI includes 0 (p≈0.215) — candidate, not guarantee. Wired `d1` into strategy_registry/sentinel (dedup 24h, all 10 sentinel symbols), Telegram `alert_d1_entry`, env fallback `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID`, `/api/d1-signals`, `/api/entry-markers` D1 markers, desk_v2 D1 panel, chart D1 labels. Design pass: `web/redesign.css` modern terminal skin loaded on desk/paper/research/chart/screen/strategy pages; redesign route served. Tests: `tests/test_d1_breakout.py` (8); docs `docs/D1_BREAKOUT_STRATEGY.md`. Telegram actual send pending owner token/chat_id; without them outbox dry-run.


- **D1 paper auto-orders + chart cleanup (31.12.2026):** added independent paper account `d1_breakout` (`paper_engine.ACCOUNTS` / `STRATEGY_BY_ACCOUNT` / `STRATEGY_VERSIONS`; state normalization keeps `single_entry`/`lot_acceleration` untouched). `d1_breakout.place_paper_orders()` auto-submits every D1 signal to `paper_engine.place_order` with the same Risk Engine (risk 0.5%, market, SL/TP from signal, `signal_id` dedupe, veto cooldown 1h); `run_once(..., paper=True)` attaches results to markers and Telegram, `--no-paper` disables; `/api/d1-signals` enriches markers with live paper order status/PnL, D1 panel shows virtual order/veto/outcome, `/paper` has account switcher (`single_entry` / `lot_acceleration` / `d1_breakout`). Every signal, including vetoes, is also written to the account `signals` journal via `paper_engine.record_signal_decision` and shown in the `/paper` table «Сигналы счёта (включая вето)» for later behavior analysis. Current live signals: XAUUSD short 0.02 lot + EURUSD short 0.37 lot open in `d1_breakout`; DAX long recorded as rejected by Risk Engine `max_concurrent 2 >= 2` (retry after cooldown). Chart cleanup per owner screenshots: removed agent-event markers from `/chart` (events remain in the sidebar list), limited reversal zones and conditional entries to the 2 nearest levels, disabled yellow axis labels for them; updated `tests/b2_b3_render_test.mjs` contract. Tests: `test_d1_breakout.py` 16 tests; full offline-safe suite **918 passed, 2 skipped, 4 deselected**; ruff clean; 13 Node render tests OK; catalog 889 Python tests. Risk Engine/limits/gates, HOLDOUT, F9/F9b NO-GO, `measured=false` untouched.


- **MTF H4/H1/M15 scanner + intraday paper account (31.12.2026):** added `liquidity_desk/trading/mtf_signals.py` covering lower timeframes requested by owner: H4 EMA-pullback (`fast=20/slow=50`, 2R), H1 Zone Liquidity engine signal, M15 ORB and EMA-pullback; closed bars only, next-bar placeholder to emit on latest closed bar, explicit cost assumption 0.05R. New independent paper account `intraday` (`paper_engine.ACCOUNTS`/`STRATEGY_BY_ACCOUNT`/`STRATEGY_VERSIONS`, risk 0.25%, same Risk Engine, signal_id dedupe, 1h veto cooldown); every MTF signal including veto recorded in account `signals` journal via `record_signal_decision`. Added `var/mtf_signals.json` markers, `/api/mtf-signals`, `/api/entry-markers` MTF inclusion, `/chart` MTF labels, `/` MTF panel, `/paper` intraday account option. Telegram `mtf_signals.notify()` dedupe; CLI `--once/--loop --interval 900/--no-paper/--no-telegram`. Live first signal: USDJPY M15 EMA pullback sell, paper order open 7.66 lots risk $250 (0.25%), `single_entry`/`lot_acceleration` untouched. Tests: `tests/test_mtf_signals.py` (7); targeted 77 passed; ruff clean; 13 Node render tests OK; catalog 896 Python tests. Docs: `docs/MTF_SIGNALS.md`, PROGRESS/STRICT_TODO/README updated. Research/paper only; no edge claim; F9/F9b/HOLDOUT/Risk Engine untouched.


- **MTF validation + gated scanner (31.12.2026):** added `liquidity_desk/research/mtf_validation.py` (H4 from Yahoo H1 2y, H1 2y, M15 60d cache; train/OOS by time, costs assumption 0.05R ×1/2/3, isolated paper replay) and `reports/mtf_validation.json` / `docs/MTF_VALIDATION.md`. Results: H4 EMA pullback 1/10 (OOS −0.058R, n=1108), H1 EMA pullback 1/10 (OOS −0.114R, n=2095), M15 EMA pullback 1/10 (OOS −0.044R, n=526), H1 Zone Liquidity F9/F9b NO-GO; M15 ORB 9/10 (OOS +0.146R, n=156, PF 1.252, WR 41.7%, paper replay +0.150R, n=122, 34 vetoes; only train negative). Train-only sweep (H4 96 configs, M15 ORB/EMA 24 each) found no robust edge for H4/M15 EMA; M15 ORB 07:00 UTC stays the only validated live candidate. `trading/mtf_signals.py`: `TIMEFRAMES=("15m",)`, `DEFAULTS["15m"]["models"]=("orb_m15",)`, removed `scan_h4`/`scan_h1`/`_h1_zone_signal`; UI labels updated to «MTF · M15 ORB», `/paper` account label `intraday · M15 ORB (paper)`; tests updated (`tests/test_mtf_signals.py`, new `tests/test_mtf_validation.py` 5 tests). Existing open intraday paper orders from disabled models stay until SL/TP; no new signals for them.


- **MTF signal grading (31.12.2026):** added `mtf_signals.grade_signals()` (pending markers graded on subsequent closed bars, stop-first, max 32 bars, hit=rr, miss=−1R, time=close-based R), CLI `--grade`, automatic grading each `--loop` cycle, outcomes exposed by `/api/mtf-signals` and shown on home MTF cards via `signalOutcomeTxt()`. First live outcome: USDJPY M15 EMA pullback — miss −1.00R. Test: `test_grade_signals_hit_miss_and_time` in `tests/test_mtf_signals.py`.


- **Чистка + F1 measured costs + heat + forward paper scoreboard (31.12.2026, ветка `cleanup/f1-measured-costs`).** `4b09d69`: конвертер MT5 M1 экспорта + broker spec → measured JSON с provenance-конвертом, p95 spread, span ≥180d, fail-loud, `slippage_pct` (default 0.0), 6-я проверка `check_f1_ready.py`; `c9250f3`: `research/measured_costs_delta.py` (F9/F9b delta на measured costs, BLOCKED без экспорта, immutable отчёты не перезаписываются); `fbe61bb`: `/heat` больше не блокируется медленным `/api/zones-map`, читает URL-параметры, ссылка `HEAT` на главной (причина «не видно heatmap» — отсутствовал runtime-кэш `var/cache/lock/*_1h_2y.json`, восстановлен); `d676b9b`: удалён неиспользуемый `paper_trading.py` + тест, M5 sniper убран из `sentinel.DEFAULT_CONFIG`/`strategy_registry`/`advice.py`/`strategy.py` (research-бенч и отчёт сохранены), `test_ny_open` проверяет отсутствие m5 в маршрутах; `31f8af8`: `reports/backtest_grid.STALE.md` без перегенерации holdout-гейтов + `snapshot_generated` в `/api/gates`; `094337d`: `core/paper_scoreboard.py` + `/api/paper/scoreboard` + панель на `/paper` — `collecting` <20 closed, `active` avg>0, `demoted` avg≤0; `d1_breakout`/`intraday` не эмитят новые входы у demoted-модели. Документы: `docs/CLEANUP_REPORT.md`, `CHANGELOG.md`, обновлены README/docs/README/REPOSITORY_STATE_REPORT/POSITION_MANAGEMENT_SPEC. F9/F9b NO-GO, HOLDOUT, `signal_from_features()`, Risk Engine не изменялись; F1 остаётся BLOCKED до реального экспорта.

- **Vembit: вторая волна ресёрча (31.12.2026).** `research/vembit_wave2.py` + `reports/vembit_wave2.json` + `tests/test_vembit_wave2.py`; 15 Vembit-style стратегий, расширенные сетки (широкие стопы, tp 1.5–4R/2–4R, периоды), фильтры trend/session, per-symbol assumption издержки `core.costs.cost_r` (measured=false), train-only выбор, OOS/holdout, boundary purge сделок на границах split'ов, BH по всем trial'ам. Отчёт перегенерирован 31.12 после ревью. M15 60d: 2640 trial'ов, 282 train-positive, 0 strict survivors, watchlist пуст; лучший OOS `v_session_range_breakout` trend +0.1421R (n=77, PF 1.218, 6/10, holdout +0.0662R, p=0.480, q=0.564), но OOS n=77 < 100; `v_channel_breakout` session +0.0059R (n=862) и holdout −0.0756R. H1 2y: 810 trial'ов, 90 train-positive, 0 strict survivors; лучший OOS `v_ichimoku_cloud_breakout` all +0.0481R (n=1192, PF 1.091) и holdout −0.0301R, q=0.416; watchlist — `v_ichimoku_cloud_breakout` trend +0.0306/+0.0147/+0.0417R (n=833/698/483, PF 1.027, 4/10, p=0.783, q=0.904). Paper replay: H1 ichimoku trend EURUSD +0.2367R, GBPUSD +0.0681R, XAUUSD −0.1049R; M15 channel session (не watchlist) EURUSD +0.4456R, GBPUSD +0.1754R, XAUUSD −0.0105R; GBPJPY/DAX veto margin cap. Промоушена нет: ничего не подключено к live/Telegram/paper-авто/активным входам; слой остаётся opt-in research-only. Документ: `docs/VEMBIT_LAYER.md` §8.

- **Legacy-чистка и возврат M5 (31.12.2026).** Удалены неиспользуемые `web/index.html`, `web/desk.html`, `web/dashboard.html`, `web/tradingview.html`, `web/legacy/dashboard.html` и проверявшие только их `tests/render_test.mjs`, `tests/desk_render_test.mjs`; обновлены `tests/test_ui_modes.py`, `scripts/project_audit.py` (check_render гоняет все `tests/*.mjs`, check_palette проверяет `chart.html`+`tokens.css`), `docs/LEGACY_PAGES.md`, README, `docs/UI.md`. M5 sniper возвращён по решению владельца: восстановлены `advice.py`, `strategy.py`, `strategy_registry.py`, `sentinel.py`, `config/sentinel_config.json` `m5.enabled=true` с пометкой research NO-GO; `tests/test_ny_open.py` снова проверяет маршрутизацию m5. `/paper` по умолчанию открывает `d1_breakout` вместо пустого `single_entry`.
