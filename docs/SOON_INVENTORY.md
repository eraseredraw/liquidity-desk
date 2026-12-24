# Инвентарь «скоро»: 16 пунктов из меню и план реализации

Дата: 2026-12-23. Репо: `eraseredraw/liquidity-desk`, HEAD `910e1a6`.
Источник меню: `web/shell.js:23-58`, тег `shell.nav.soon` = `"скоро"` (`web/i18n.js:169`, `:594`).

## Классификация

| # | Ярлык (RU) | Ключ / секция | Статус | Что уже есть | Разрыв | Приоритет |
|---|---|---|---|---|---|---|
| 1 | `Карта зон` | `shell.nav.zonesMap` / РЫНОК | PARTIALLY IMPLEMENTED | `data.thesis.collect()` даёт `levels.mtf` (intraday/m15/h1/h4/d1/global), `support`, `resistance`, `h4_support/resistance`, `fib`, `tline_*`; `web/desk_v2.html:317` «Лестница зон» | Нет отдельной страницы/API карты зон по всем символам; нет визуального поля «цена ↔ зоны» | P1 |
| 2 | `Развороты` | `shell.nav.reversals` / ЗОНЫ | PARTIALLY IMPLEMENTED | `trading/setups.py:reversal_setup` (M5 BOS в зоне), `research/reversal_lab.py`, `reports/setups_backtest_report.json` (`reversal_m5` с train/test, Wilson, kill), `/api/setups` | Нет страницы и API с разбором разворотов: гипотеза, триггер, геометрия, результат по символам | P1 |
| 3 | `Пробои (train/test)` | `shell.nav.breakouts` / ЗОНЫ | IMPLEMENTED BUT NEEDS FIXES | `trading/setups.py:breakout_setup`, `setups_backtest.py` (70/30 split + walk-forward 12м/3м, Holm, bootstrap, kill), `reports/setups_backtest_report.json` (`breakout_h1`), `/api/setups` (только summary) | `/api/setups` не отдаёт `split_70_30`, `walk_forward`, `bootstrap`, `p_value`, `buy_and_hold`, `zone_count`; нет страницы train/test | P1 |
| 4 | `Конвейер E3` | `shell.nav.pipeline` / АГЕНТЫ | IMPLEMENTED BUT NEEDS FIXES | `trading/agent_loop.py:run_loop` (routing→planner→step→evaluator→stop→synthesis, `trace`); `sentinel.py:184` запускает его; `var/sentinel_state.json` хранит только `strategies_run/num_signals/stop_reason` | `trace` и `evaluations` не сохраняются и не отдаются API; `docs/F0_AUDIT.md:28` прямо помечает «формата мест/событий и API нет → EXTEND» | P1 |
| 5 | `Бык/Медведь/Судья` | `shell.nav.llmReview` / АГЕНТЫ | IMPLEMENTED BUT NEEDS FIXES | `llm/llm_review.py` (BULL/BEAR/JUDGE, `review_signal`, `compare_with_oracle`, честный skip `no_llm_router`), `agent_loop._run_llm_reviews`, события `llm_review` / `llm_review_skipped` в `var/agent_events.jsonl`; legacy `var/llm_reviews/*.md` | Нет API чтения событий ревью и качества судей; `docs/ROADMAP.md:158` упоминает хардкод путей (фактически уже заменён на env) | P1 |
| 6 | `Оракул` | `shell.nav.oracle` / АГЕНТЫ | PARTIALLY IMPLEMENTED | `llm/oracle.py` CLI: `var/oracle.json`, `var/oracle_report.json`, `var/oracle_report.md`, 66 проверок; `llm_review.compare_with_oracle`, `verdict_log` auto-grade | Нет API и страницы; отчёт от 2026-08-18 (устарел, `var/advices` пуст); `docs/ROADMAP.md:158` упоминает хардкод путей (фактически уже заменён на env) | P2 |

Примечание: в меню ещё 9 пунктов «скоро» (`devOosHoldout`, `wfReplay`, `verdictsBrier`, `calibration`, `plans`, `closed`, `export`, `capital`, `alerts`) — не входили в семь ярлыков скриншота; реализованы 2026-12-24 (см. ниже).

## План по фазам

### Фаза 1 — данные (API, без изменения торговой логики)
1. `GET /api/zones-map` — карта зон из `analysis_context.request_context().thesis` (или `data.thesis.collect`): по символу `price`, `direction`, `zone_below/above`, `support/resistance`, `h4_support/resistance`, `fib`, `tline_*`, `mtf`, `dist_atr`, `tier`, `blocking`, `gate`, `fidelity`. Никаких выдуманных уровней, только то, что уже считает движок.
2. `GET /api/setups` — аддитивно добавить `split_70_30`, `walk_forward`, `bootstrap`, `p_value`, `buy_and_hold`, `zone_count` из того же отчёта (существующие поля не трогать).
3. `GET /api/pipeline` — сохранять `trace` и `evaluations` из `sentinel.run_cycle()` в `var/sentinel_state.json` (аддитивно к `loop`), отдавать их + `/api/agents` + `/api/desk/events`; только факты, исследовательский режим.
4. `GET /api/llm-reviews` — чтение `llm_review` / `llm_review_skipped` из `agent_events.jsonl`, `router_configured()`/`router_available()`, `parse_judge_stance`, `compare_with_oracle` по последним событиям.
5. `GET /api/oracle` — чтение `var/oracle_report.json`, `var/oracle_report.md`, `var/oracle.json` с `generated`, `stale`, `status`, интерпретацией «advice vs fact»; без перезапуска oracle на запрос (это офлайн-CLI).

### Фаза 2 — страницы и меню
6. Шесть новых страниц в `web/` по образцу `reviews.html`: `/zones-map`, `/reversals`, `/breakouts`, `/pipeline`, `/llm-review`, `/oracle` — каждая с `/tokens.css`, `/components.css`, `/i18n.js`, `/mode.js`, `/shell.js`, `data-ld-strip`, `PAGE_KEYS`, RU/EN `i18n` ключи.
7. Включить `href` в `web/shell.js` для 7 пунктов. Сохранить точные RU/EN ярлыки. Не вставлять в `shell.js` слова `auto`, `trading`, `live` (запрет `test_ui_shell.py:174-184`).
8. `ACTIVE_PAGES` в `tests/test_ui_shell.py` расширять только вместе с добавлением всех обязательных ассетов на каждую новую страницу.

### Фаза 3 — проверка
9. Тесты: `tests/test_soon_features_api.py` (pytest, мок/временные файлы, без сети), обновить `tests/test_ui_shell.py` при необходимости; node render-тест для новых страниц.
10. Прогон: `pytest -q`, `ruff check`, `node tests/*.mjs`, живой smoke `curl` по всем новым роутам.
11. Снять «скоро» только после зелёной проверки. Отчёт по каждому пункту + коммит.

## Ограничения честности
- Ни один новый экран не является источником сигнала: только чтение уже посчитанных данных.
- Никаких выдуманных данных провайдера: если отчёт/событий нет — честный статус `no_report` / `empty`, не заглушка.
- Не заявлять доходность: train/test и oracle показывают фактические цифры с `measured=false` и предупреждениями об издержках.

## Фактический результат (2026-12-23)

Все 7 пунктов сняли тег «скоро» после зелёной проверки: `pytest -q` 499 passed, `ruff check .` clean, 12 node render-тестов, live smoke 11/11 HTTP 200.

| Пункт | Статус | Экран / API |
|---|---|---|
| `Карта зон` | реализовано (чтение снимка) | `/zones-map`, `/api/zones-map` |
| `Развороты` | реализовано (чтение отчёта) | `/reversals`, `/api/setups` (+ `split_70_30`) |
| `Пробои (train/test)` | реализовано (чтение отчёта) | `/breakouts`, `/api/setups` (+ split/WF/bootstrap/p/H&B) |
| `Конвейер E3` | реализовано (трассировка) | `/pipeline`, `/api/pipeline`, `sentinel_state.json` (+ `trace`, `evaluations`) |
| `Бык/Медведь/Судья` | реализовано (чтение событий) | `/llm-review`, `/api/llm-review` |
| `Оракул` | реализовано (чтение отчёта, stale-метка) | `/oracle`, `/api/oracle` |

Новые файлы: `web/{zones_map,reversals,breakouts,pipeline,llm_review,oracle}.html`, `tests/test_soon_features_api.py`, `tests/soon_pages_render_test.mjs`.
Изменены: `liquidity_desk/webui.py`, `liquidity_desk/trading/sentinel.py`, `web/shell.js`, `web/i18n.js`, `tests/test_ui_shell.py`.

Остаются 9 пунктов «скоро» вне скриншота (`devOosHoldout`, `wfReplay`, `verdictsBrier`, `calibration`, `plans`, `closed`, `export`, `capital`, `alerts`) — не трогались.
Ограничения: без LLM-роутера ревью честно пишут `no_llm_router`; отчёт оракула от 2026-08-18 помечен устаревшим; издержки в бэктесте оценочные (`measured=false`); доходность не заявляется.

## Дополнение 2026-12-23: виртуальный терминал (отдельный блок, не из меню «скоро»)

По решению владельца добавлен вирт-терминал с открытием/закрытием ордеров и стопами:
- `liquidity_desk/trading/paper_engine.py` — детерминированный движок, изолированное состояние `var/paper_state.json` (не трогает архивный `var/journal.json` и `var/ui_journal.json`). Открытие только по явной заявке; ИИ не имеет права открывать ордера (гипотеза — только аннотация).
- Авторитетность: `core.trading_gates.status()` (holdout/override), `core.risk_guard.pre_trade_check` (недельный DD, `max_concurrent`, 2% hard cap, ATR/корреляция), `core.sizing.size_trade`, `core.costs.cost_r` (`measured=false`, gross и net раздельно).
- Исполнение и SL/TP — только по закрытым H1-барам из кэша `/api/chart`; при одновременном SL и TP в одном баре консервативно считается стоп; повторный mark идемпотентен (`marked_bars`).
- Роуты: `/paper`, `/api/paper`, `POST /api/paper/validate`, `POST /api/paper/orders`, `POST /api/paper/orders/{id}/close`, `POST /api/paper/mark`.
- Страница `web/paper.html` + пункт `shell.nav.paper` / `shell.page.paper` (RU/EN), `ACTIVE_PAGES` расширен.
- Тесты: `tests/test_paper_engine.py` (6), `tests/soon_pages_render_test.mjs` (7-я страница). Итого `pytest -q` 505 passed, `ruff` clean, 12/12 node render.
- Брокера нет, реальных ордеров нет, курсы для не-USD пар берутся только из загруженных котировок (без выдуманных значений); доходность не заявляется.

## Дополнение 2026-12-23: heat liquidity (плотность касаний по истории)

Источник выбран владельцем: «Плотность касаний по истории». В репо не было стакана/тиков/реального объёма; для heat используются только сохранённые закрытые H1-бары `var/cache/lock/{SYMBOL}_1h_2y.json` (11 символов, ~11–17 тыс. баров), без сети и новых провайдеров.
- `liquidity_desk/core/heat.py`: сетка ±8% шагом 0.25% от последней цены; `touches` = число H1-баров, чей `[low, high]` задел интервал; `reject_up`/`reject_down` = фитиль ≥ 50% диапазона с экстремумом в интервале; `heat = touches / peak`; соседние интервалы ≥ 60% пика и ≥ 3 касаний объединяются в горячие зоны. Окна 1mo/3mo/6mo/1y/2y. Отставание истории от последнего H1-бара выводится явно (`hist_stale_hours`).
- Роуты: `/heat` и `GET /api/heat[?symbol=…&window=…]`. Страница `web/heat.html` + пункт `shell.nav.heat` / `shell.page.heat` (RU/EN), `ACTIVE_PAGES` расширен. Уровни из `/api/zones-map` показаны отдельным блоком для контекста, не как источник heat.
- Явная подпись на странице и в API: «Не стакан, не реальный объём, не прогноз и не сигнал».
- Тесты: `tests/test_heat.py` (5), `tests/soon_pages_render_test.mjs` (8-я страница). Итого `pytest -q` 510 passed, `ruff` clean, 12/12 node render, live `/heat` и `/api/heat` HTTP 200.



## Дополнение 2026-12-24: оставшиеся 9 пунктов «скоро» (read-only)

Все 9 сняли тег «скоро»: только чтение уже сохранённых данных, без сети, без генерации сигналов и ордеров.

| Пункт | Экран / API | Источник фактов | Честные ограничения |
|---|---|---|---|
| `DEV→OOS→HOLDOUT` | `/validation`, `/api/validation` | `reports/backtest_grid.json`, `reports/f9_validation_report.json`, `reports/f9b_validation_report.json`, `core.trading_gates.status()/holdout_override()` | grid от 2026-08-18 помечается `stale`; F9/F9b NO-GO; издержки `measured=false`; override владельца показан отдельно |
| `Walk-forward/Replay` | `/replay`, `/api/replay` | `var/replay_report.json`, `var/replay_pnl_report.json`, `reports/setups_backtest_report.json` (`walk_forward`) | отчёты исторические; `status=no_report` при отсутствии; издержки оценочные |
| `Вердикты+Brier` | `/verdicts`, `/api/verdicts-brier` | `verdict_log.list_records()` (limit 1..100), `calibration.report(include_replay=False)` | Brier n только по размеченным записям; это не вероятность прибыли |
| `Калибровка entry_score` | `/calibration`, `/api/calibration/entry-score` | готовность `var/advices` (пар advice+исход) + live Brier/conviction/reliability из `calibration.report` | `entry_score` пока `no_data`: в архиве нет пар score→исход (F1/forward недоступен); корзины пустые с `low_data=true` |
| `Планы` | `/plans`, `/api/plans` | последний `verdict_log.latest_assistant_forecast()` + `conditional_plan.attach_plans()`, `projection.build_projection()`, открытые `var/journal.json` и `ui_journal` | условные планы не ордера; `actionable=false` при failed holdout/вето |
| `Закрытые` | `/closed`, `/api/closed` | `paper_engine.snapshot()`, `ui_journal.payload()`, `var/journal.json`, размеченные `var/signals_log.json` | пусто = честный 0; сигналы с исходом не сделки; брокерской истории нет |
| `Экспорт` | `/export`, `/api/export`, `/api/export/{kind}?format=json|csv` | те же journal/paper/signals/alerts | выгрузка как есть; `verdict_journal.json` (73 МБ) не отдаётся; секретов/брокерских данных нет |
| `Капитал и риск` | `/capital`, `/api/capital` | `config/risk_guard.json`, `core.sizing.load_limits()`, `config/costs.json`, paper equity, `var/positions.json`, `trading_gates.status()` | `costs measured=false`; доходность не заявляется |
| `Алерты` | `/alerts`, `/api/alerts?limit=...` | `var/alerts_log.jsonl`, `config/alerts_config.json`, `alerts.load_state()` | `/api/alerts` аддитивно получил `total` и `counts` (по типам: total/sent/not_sent); алерты — уведомления, не ордера |

Новые файлы: `web/{validation,replay,verdicts,calibration,plans,closed,export,capital,alerts}.html`.
Изменены: `liquidity_desk/webui.py` (9 страниц + API, аддитивное расширение `/api/alerts`), `web/shell.js` (все ссылки активны, `PAGE_KEYS`), `web/i18n.js` (RU/EN `shell.page.*`), `tests/test_soon_features_api.py`, `tests/soon_pages_render_test.mjs`, `tests/test_ui_shell.py` (`ACTIVE_PAGES` 22).

Проверка: `pytest -q`, `ruff check .`, `node tests/*.mjs` (soon pages render: 17 ok), live smoke новых роутов.
