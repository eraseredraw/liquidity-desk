# TRADING CHECKLIST — h04xjrn_2.0\trading

Статус на 2026-08-18. Система на стадии **предпродакшн / демо-валидации**:
ядро работает, но реальной статистики по сделкам нет (journal пуст), оракул только запущен.

---

## 1. Стадия разработки (где мы)

| Компонент | Статус |
|---|---|
| Анализ уровней/пулов/трендов (strategy.py) | работает |
| Advice-генератор (advice.py) | работает, скор+уверенность+риск-менеджмент |
| Sentinel (фоновый алертер, адаптивная зона по ATR) | работает |
| Backtest (честный, = лайв-логике, signal.py) | работает, парам. перекалиброваны |
| Grid-search (grid_backtest.py, = лайв-логике) | работает |
| Оракул (oracle.py: советы vs факт) | запущен, первые результаты через 24ч+ |
| Journal (journal.py) | пуст — КРИТИЧНО: вести все сделки |
| Сигналы-копирование (signals_watch.py) | работает |
| Mempalace (память, wing trading) | работает (75 чанков) |

## 2. Что исправлено 2026-08-18

- [x] Backtest считал НЕ ту логику, что лайв (разные сигналы) — вынесено в signal.py, общий источник правды
- [x] Баг: TP ниже входа → фантомные «win» с отрицательным R (DAX -0.24/-0.33 и т.п.) — guard sl<entry<tp
- [x] Degenerate условие пула (строгий `<`) — сигналы вообще не стреляли — заменено на `<=` (пул = ближайшая структура)
- [x] H4-тренд в бэктесте брался с дневного прокси — теперь реальные 4h-свечи; H1 EMA200 как в лайве
- [x] Краш advice.py (risk_pct до инициализации) при первом buy/sell — исправлен
- [x] DAX отключён: честный OOS -0.35R (переобучение)
- [x] EURUSD включён заново: честный OOS +0.51R (78 сделок, filter both)
- [x] Параметры инструментов перекалиброваны по честной сетке
- [x] **Фикс sell-фильтра (вечер)**: для "both" продажи требовали BULLISH H4+D1 (баг) — buy = все источники BULLISH, sell = все BEARISH. Вскрыл артефакт: EURUSD/GBPJPY ОТКЛЮЧЕНЫ (0 сделок в холдауте / нет кандидатов exp>0.2). Активны: XAUUSD + GBPUSD
- [x] W1-тренд фильтр (h4|d1|w1|both|w1d1|w1h4) + weekly EMA50 в бэктесте (W-FRI, ffill — без заглядывания)
- [x] Сессия (Лондон/NY/Азия) в советах
- [x] Новости старше 24ч отфильтрованы
- [x] ATR-скейлинг риска (базлайн v волатильность сейчас, x0.5-2.0)
- [x] Sentinel: зона входа = 0.5*(4хATR_h1 в % от цены), кламп 0.1-1.5%
- [x] Вердикт «ЦЕНА В ЗОНЕ» для нейтральных сигналов у зоны
- [x] Disabled-инструменты не пишут advice-файлы
- [x] **Источники данных (вечер 2)**: providers.py — цепочка TwelveData → Finnhub → Yahoo; ключи в data_source.json (TD работает, Finnhub-free свечи НЕ даёт — платно)
- [x] **Унификация на TD-spot (вечер 2)**: strategy.fetch_candles = обёртка над провайдерами; Yahoo → fetch_candles_yahoo (ретрай 3x+2 хоста). Золото: GC=F фьючерс vs XAU/USD спот (~1.5%) — теперь везде спот
- [x] **Перекалибровка на spot**: холдаут-гейт прошёл ТОЛЬКО GBPJPY (45 сделок, 64.4%, +1.07R, DD 5.1R; zone 1.005/sl 0.995/tp 1.008/hold 20/k 1/filter w1). XAUUSD/GBPUSD/EURUSD/DAX — disabled. Выводы чувствительны к источнику — менять набор только перекалибровкой
- [x] **MCP mempalace** в opencode.json + скиллы из farmage: test-master, code-reviewer, pandas-pro, fastapi-expert, debugging-wizard, security-reviewer (установлены в ~/.config/opencode/skills)

## 3. Честные цифры (после исправлений, 2y D1, данные TD spot)

| Инструмент | Сделок | Winrate | Expectancy | Total R | MaxDD |
|---|---|---|---|---|---|
| GBPJPY | 45 | 64.4% | +1.07R | +48.27 | 5.13R |
| XAUUSD | 20 | 5.0% | −0.67R | −13.47 | 13.47R |
| GBPUSD | 30 | 23.3% | −0.65R | −19.64 | 21.79R |
| EURUSD | 16 | 6.2% | −0.87R | −13.98 | 13.98R |
| DAX | 11 | 36.4% | −0.11R | −1.20 | 6.08R |

GBPJPY — dev-прогон (все 45 сделок), остальные — holdout-окно 6 мес.
(DAX: holdout дал 4 сделки без значимой статистики, в таблице его OOS-прогон).
Ни один из XAUUSD/GBPUSD/EURUSD/DAX holdout не прошёл (`holdout_ok: false`);
сигналы по ним пишутся в архив в режиме наблюдения, к входу не рекомендуются.

Старые цифры (62.9%/0.9R XAUUSD и т.п.) были фантомом — валидировали другую логику.

## 4. Ежедневный цикл

1. `run_sentinel.bat` — фоном (или Task Scheduler каждые 10 мин: `sentinel.py --once`)
2. `run_advice.bat` — утром/после новостей, читать advices/*.md
3. `run_oracle.bat` — раз в день (после 24ч от советов)
4. `run_research.bat` — раз в неделю (перекалибровка парам)
5. journal.py add/close — КАЖДУЮ сделку обязательно

## 5. Кандидаты инструментов (что добавить)

Критерий: НЕ кореллирует с текущим набором (XAUUSD/GBPUSD).

| Инструмент | Yahoo | Корр с набором | Вердикт |
|---|---|---|---|
| WTI нефть (CL=F) | CL=F | низкая | ДА — диверсификация, свои зоны |
| USDJPY | USDJPY=X | ср. (доллар) | ДА — мажор, ликвидность |
| Brent (BZ=F) | BZ=F | ср. с WTI | дубль — только один из двух |
| XAG (серебро) | SI=F | высокая с золотом | НЕТ — дубль XAUUSD |
| Bitcoin (BTC-USD) | BTC-USD | низкая | ВНИМАНИЕ — 24/7, высокая вола; зоны ликвидности работают; риск стоп-аута |
| Nasdaq (^NDX) | ^NDX | низкая | ДА — вместо DAX (индексный легат) |
| AUDUSD/NZDUSD | AUDUSD=X | ср. (доллар) | опционально |

Порядок действий при добавлении: 1) добавить в YAHOO_SYMBOLS + SYMBOL_PARAMS=лучшая конфиг после run_research; 2) прогнать backtest; 3) OOS за 1y ≥ +0.3R иначе не включать; 4) 2 недели демо через оракул.

## 6. Ресерч-бэклог (по приоритету)

1. **Демо-валидация**: 20-40 реальных сделок через journal + oracle. Только после этого менять скор/пороги. Сейчас порог escore>=60 и confidence-веса — гипотезы без данных.
2. **M5-входы**: сейчас вход «от зоны» по D1/H4. Исследовать: вход по M5-подтверждению (разворотная структура) в зоне вместо лимитника.
3. **Оракул-калибровка**: собрать >50 проверок зон → реальный hit-rate зон по инструменту → веса в entry_score.
4. **Walk-forward OOS**: пошаговый walk-forward (12 окон по 3 мес) поверх DEV→OOS→HOLDOUT.
5. **Стоимость сделки**: включить спред/своп/комиссию в backtest (реальные данные из MT5).
6. [x] **Корр-гейтинг позиций**: блокировать одновременные сделки на пары с корр >0.7 — ВЕТО внедрено (risk_guard).
7. **Сессионная статистика**: входят ли сделки в Лондон лучше, чем в Азию → фильтр сессии.
8. **Новостной фильтр времени**: NFP/FOMC/CPI — для свинга не критичен (эффект в свечах бэктеста); при ручном входе смотреть календарь. MT5-календарь — кандидат.
9. **ATR-перцентиль вместо базлайна**: риск по месту ATR в историческом диапазоне (10-90%), не по EWMA. [x] Частично: atr_pause_limit=2.5 вето при разгоне.
10. **Kelly-сайзинг**: размер лота от expectancy/winrate, а не фикс 1-1.5%.
11. **Трейлинг**: TP фиксирован. Протестировать трейл по H4-структуре (половина в безубыток + трейл — правило СЕЙФ уже есть в тексте).
12. **Telegram/почта алерты**: sentinel сейчас только звук+файл — добавить push.
13. **Разгон-верификация**: signals_watch разгоняет копи-сигналы — сопоставить их реальные результаты с журналом, убрать из копирования убыточные.
14. **VPIN через MT5-тики**: токсичность потока как контекст лота (Yahoo-FX объёмы — мусор).
15. **Mean-reversion как вторая стратегия**: в диапазонах, некоррелированный источник (контекст RSI/равновесие уже в советах).
16. **Бенчмарк vs B&H**: equity-кривая стратегии против удержания инструмента (AIMM-практика).

## 8. Идеи из open-source (проверено, применено к ручной торговле — роботы НЕ нужны)

| Проект | Что берём | Как в нашей системе |
|---|---|---|
| **AIMM** (github.com/olaxbt/ai-market-maker, 2.1k⭐) | Risk Guard с правом ВЕТО + бенчмарк против buy-and-hold | [x] ВЕТО внедрено (advice.py risk_guard): недельный DD <= -5R → стоп-торговля; |корр|>0.7 с открытой позицией → блок; консенсус против → блок. Бенчмарк vs B&H — бэклог |
| **TradingAgents** (github.com/TauricResearch/TradingAgents, 94k⭐, arxiv 2412.20138) | Дебат бык/медведь → риск-судья выдаёт структурированное решение | [x] llm_review.py готов (БЫК/МЕДВЕДЬ/СУДЬЯ, вердикт в advices/llm_reviews + mempalace). Ждёт LiteLLM-роутер: LLM_BASE/LLM_MODEL/LLM_API_KEY, default http://localhost:4000/v1. Ревьюер структуры, НЕ источник сигнала. F7: интегрирован в `agent_loop` (события `llm_review` / `llm_review_skipped` в `agent_events.jsonl`), качество голосов сверяется с `verdict_log` |
| **AutoHypothesis** (github.com/arteemg/AutoHypothesis) | Протокол DEV → one-shot HOLD BACK gate → WALK-FORWARD → HOLDOUT + авто-реверт | [x] Внедрено в grid_backtest.py: DEV(train 2y-365d) → OOS 6м → HOLDOUT 6м; holdout_ok = exp>=0.3 и n>=5. 18.08: все 4 пары прошли, DAX нет (подтверждено отключение) |
| **thumber-trader / VPIN_HFT** | VPIN (токсичность потока) + Quote Imbalance | НЕ внедрено: нужны тики — Yahoo-FX объёмы мусор. Источник: MT5-экспорт. Ресерч-пункт |
| **Mean-Reversion-Gap-Strategy-Bot** | Вторая стратегия: возврат к среднему | [x] Контекст добавлен: RSI H1 + дист до равновесия D1 в каждом совете. Отдельная стратегия — бэклог |
| **awesome-systematic-trading / awesome-ai-in-finance** | Карты проектов — источник идей | Чек раз в 2 недели |
| **MQL5/MT5-проекты** | MT5 = реальные котировки со спредами; MQL5-алерты | Бэклог: (1) алерт-скрипт на наши зоны (сигнал, не робот); (2) спреды/комиссия в бэктест |
| **Mempalace** | Память системы | [x] chromadb установлен (python3.13) — mem_write работает в advice/oracle/journal/llm_review. wing_trading добавлен в wing_config.json. Нота trading_system.md + запись сессии в hall_events |
| **W1-тренд фильтр** | Недельный тренд как контекст для свинга | [x] trend_w1 (weekly EMA50, W-FRI) в strategy/backtest/grid; фильтры: h4\|d1\|w1\|both\|w1d1\|w1h4. В сетке не выиграл (конфиги остались на d1), но тренд W1 теперь в советах |
| **Фикс sell-фильтра** | Баг: для "both" продажи требовали BULLISH H4+D1 | [x] Исправлено: buy = все источники BULLISH, sell = все BEARISH. Вскрыл артефакт: EURUSD/GBPJPY ОТКЛЮЧЕНЫ (0 сделок в холдауте / нет кандидатов exp>0.2). Активны: XAUUSD + GBPUSD |
| **Weekday-эффекты** | Исследование: умерли в 1990-х для мейджоров (Yamori 2004), данные противоречивы (2024) | НЕ ВНЕДРЯТЬ — переобучение на шуме |
| **News-blackout** | NFP/FOMC/CPI — спреды x10-20, стоп-хантинг | Для свинга фильтр НЕ нужен: эффект уже внутри реальных свечей бэктеста, стопы далеко от цены. При ручном входе — смотреть календарь (NFP 1-я пятница 13:30 UTC, FOMC, CPI). MT5-календарь — бэклог |
| **ATR-гейт** | Пауза входа при аномальной волатильности (>2x базлайна) | [x] Вето: atr_pause_limit=2.5 в risk_guard.json — рынок в разгоне, вход запрещён |
| **Max concurrent** | Лимит одновременных позиций | [x] max_concurrent=2 в risk_guard.json — вето при превышении |

Приоритет внедрения: (1) [x] LLM-дебат-ревью — скрипт готов, нужен запущенный LiteLLM-роутер; (2) [x] Risk Guard вето-правила; (3) [x] 4-сплит протокол в grid (DEV→OOS→HOLDOUT); (4) MT5-данные (спреды + VPIN); (5) mean-reversion как вторая стратегия (контекст RSI уже в советах).

## 7. Правила риска (не менять без данных; лимиты — risk_guard.json)

- Риск на сделку 0.5-2.0% (ATR-фактор + консенсус, cap 2.0%)
- GBPJPY: из-за maxDD 30R — только половинный лот, пока оракул не подтвердит
- Не открывать связанные инструменты одновременно (корр >0.7)
- СЕЙФ: +15-20 пунктов → закрыть 50%, SL в безубыток
- Правило дня: не открывать новое после +40 пунктов
- Демо сначала, реал только после 20 сделок в журнале

DISCLAIMER: framework повышает вероятность, не гарантирует. Адаптируйся или стой.

---

## Фазы контракта (R/F)

### F0 — Карта аудита движка и совместимости
- Дата: 2026-12-17
- Вердикт: принята пользователем. R-перепроверка пропущена по решению пользователя.
- Артефакт: `docs/F0_AUDIT.md` (инвентарь I1–I12, карта «существующее → E1–E8», карта совместимости R15)
- Коммит: 6de851a (docs), baseline WIP: 5de9690
- Метрики: pytest 249 passed, 5 node render-тестов OK; I1–I12 снят.

### F1 — Модель издержек (P0)
- Дата: 2026-12-17
- Артефакты: `costs.py`, `costs.json` (`measured:false`, source=assumption), `docs/COSTS.md`, `tests/test_costs.py`.
- Метрики: 7 тестов; покрытие TwelveData H1 2y проверено на 4 символах; M1/тики — нет данных (честно отмечено).
- Коммит: 8f8d9a3 (плюс фикс F821 в `strategy_registry.py`).

### F2 — Holdout-гейт, тир events, ruff, slow-маркеры
- Дата: 2026-12-17
- Holdout-гейт (`trading_gates.py`) и event-тир (`signals_log.py`) уже были реализованы и покрыты `test_trading_gates.py` / `test_event_tier.py`; зафиксировано в записи.
- Добавлено: `pyproject.toml` (ruff E9/F63/F7/F82, pytest marker slow), ruff-шаг в CI, маркировка 4 подпроцессных тестов; быстрый цикл `pytest -m "not slow"`.
- Метрики: ruff clean; full pytest 292 passed (на момент записи F4), fast cycle без slow.
- Коммит: 0d9a7de.

### F3 — Сетапы reversal + breakout (E1)
- Дата: 2026-12-17
- Артефакт: `setups.py` — reversal M5 BOS в зоне, breakout H1 close за зоной + 0.5ATR (SL 1.5ATR, TP 2ATR), свежий пробой, тиры A–D, Wilson в `tier_stats`.
- Тесты: `tests/test_setups.py` (16 тестов: long/short, зона, свежесть, отсутствие lookahead, тиры, Wilson).
- Коммит: 8491801 (обновлён в F4: 12cccc5).

### F4 — Event-driven бэктест сетапов (E2)
- Дата: 2026-12-17
- Артефакты: `setups_backtest.py` (те же детекторы, вход на open следующего бара, split 70/30, walk-forward 12×3м, Wilson/bootstrap/kill, B&H, Holm), `tests/test_setups_backtest.py` (15 тестов), отчёт `setups_backtest_report.json`.
- Метрики: на EURUSD/GBPJPY breakout_h1 и reversal_m5 — net-ожидание отрицательное, kill=True (gross частично положителен у reversal EURUSD, издержки съедают); costs measured=false.
- Коммит: 12cccc5.

### Добавка — forward-проекция (по запросу: «куда может уйти и где открыться»)
- Дата: 2026-12-17
- Артефакты: `projection.py`, `tests/test_projection.py`, аддитивный роут `/api/projection` (цели вверх/вниз + условные входы с SL/TP/RR/horizon; `kind=projection`, `conditional=true`, `executed=false`).
- Важно: no-lookahead в детекторах/бэктесте сохранён (иначе метрики врут); «взгляд вперёд» вынесен в отдельный сценарный слой и не попадает в факт-стрелки.
- Метрики: 5 тестов; полный pytest 292 passed.
- Коммит: 41e019d.

### F5 / E5 — Риск-сайзинг и управление позицией
- Дата: 2026-12-18
- Артефакты: `sizing.py` (quarter-Kelly с cap из `risk_guard.json`, антимартингейл после убытков, трейлинг SL: безубыток на +1R и далее по структуре/ATR, holdout-гейт в `size_trade`), `tests/test_sizing.py` (12 тестов).
- Интеграция: `advice.py` при закрытом журнале ≥10 сделок режет риск по quarter-Kelly (cap 2%), при неположительном эдже — 0%; `webui.py` — аддитивные `/api/sizing`, `/api/setups`, `/api/healthz`, GZip для тяжёлых JSON (verdict-log list).
- Метрики: pytest 311 passed, ruff clean; holdout enforce покрыт тестом, мартингейл заблокирован тестом; `lotsFor`/`SPECS` не менялись.

### F6 — Композитный индикатор входа (торговые данные + новости)
- Дата: 2026-12-18
- Артефакты: `indicator.py` — прозрачный скор 0–100 из трендов W1/D1/H4/H1 (25), холдаута (25), сигнала движка и RR (20), близости зоны ATR (15), сессии/вето (10), контекста ±5 (сентимент, новости, RSI, близкое событие). Жёсткие гейты входа + `entry_ready`, условный план из движка/`projection.py` (уровень, SL/TP, RR), исторический блок из `setups_backtest_report.json` с `verified_edge` только при measured-издержках и положительном net.
- API/UI: аддитивный `/api/indicator[?symbol=]`; панели на `desk_v2.html` и `chart.html`, i18n ru/en; рендер-тесты обновлены.
- Честность: `verified_edge=false` на текущем снимке (издержки assumption, 19/20 конфигов kill); на снимке 0 входов, 3 watch (GBPJPY/EURJPY/USDCHF), 7 observe; новостные ленты пусты → «нет данных», не выдумывается знак.
- Метрики: pytest 321 passed (10 новых тестов `tests/test_indicator.py`), ruff clean, node render-тесты (chart/desk_v2/desk/screen/render) OK.

### R15 + R16 + repo cleanup — 2026-12-18
- R15: все Python-модули перенесены в пакет `liquidity_desk/` (`core`, `data`, `trading`, `research`, `llm`, `webui.py`); в корне не осталось `.py`. Конфиги → `config/` (секреты игнорируются), отчёты → `reports/`, runtime state/кэши/логи → `var/` (в git только `.gitkeep`), docs → `docs/`. Обновлены импорты, CLI-команды (`python -m ...`), скрипты рестарта/Windows и тесты.
- R15 факты: 49 роутов (45 GET + 4 POST), 40 `test_*.py` + 5 `*.mjs`, 321 тест собран; localStorage 6 ключей (`ld_journal_v2`, `ld_equity`, `ld_risk`, `ld_lang`, `ld_mode`, `ld_theme`); `i18n.js` ru/en; `lotsFor`/`tradePnl`/`tradeR`/`journalStats` в `web/desk_v2.html`; `signal_from_features` в `liquidity_desk/trading/strategy_signal.py`.
- R16: tracked-секретов в HEAD нет; `config/data_source.json` (chmod 600) и `.auth.env` в `.gitignore`; `var/` игнорируется; `/snapshots/{filename}` whitelist; 0 HTTP-вызовов без timeout (AST); значения ключей не найдены в логах/DOM/API; `esc()` используется во всех динамических вставках, рендер-тесты OK.
- F1: модель издержек `config/costs.json` остаётся `_meta.measured=false` (assumption). Finnhub-ключ валиден (quote 200), TwelveData-ключ — заглушка `YOUR...` (401), MT5 demo экспорта и M1/тиков нет → F1 не закрыт, нужен реальный TD-ключ и MT5-экспорт.
- Метрики: `pytest -q` 321 passed, ruff clean, node 5/5 OK; сервер перезапущен и отвечает на `:8000` (`/api/healthz` ok, `/api/indicator` 200).

### Статус-сверка перед F1 — 2026-12-18
- R15: WARN по числу тестов снят. `pytest --collect-only -q` → 321 tests collected; `pytest -q` → 321 passed; быстрый цикл → 317 passed, 4 deselected. README уже указывает 321 тест.
- R16: `ruff check .` — clean; node render-тесты (`desk_v2`, `screen`, `chart`, `render`) — OK; `esc()` присутствует во всех шаблонных вставках (chart 46, dashboard 144, desk 20, desk_v2 82, reviews 6, screen 5); HTTP-таймауты в `liquidity_desk/data/providers.py` (timeout=15) и join timeout в `liquidity_desk/webui.py`; guard-мидлвары на месте. R15/R16 закрыты.
- F1 (проба): `finnhub_key` — валиден (`/quote` HTTP 200); `twelvedata_key` — заглушка `YOUR_...` (не вызывался, ранее 401); MT5 demo экспорта M1/тиков нет; M1 история отсутствует; H1 ≥2y есть в `var/cache/lock/*_1h_2y.json` для всех 10 символов universe. `config/costs.json` остаётся `_meta.measured=false` (assumption). F1 BLOCKED до реального TD-ключа и MT5-экспорта.

### F6 — приёмка (постфактум) — 2026-12-18
- Фаза: F6 (композитный индикатор входа)
- Вердикт: принята
- Метрики: 321 тест зелёный, ruff clean, node 4/4 OK, fast cycle 317 passed / 4 deselected
- Hash коммита: 141df25
- Примечание: приёмка зафиксирована постфактум по запросу пользователя

### F1 — BLOCKED (ожидание данных) — 2026-12-18
- Статус: F1 не закрыт; `config/costs.json` остаётся `_meta.measured=false` (assumption), `twelvedata_key` — заглушка, MT5 M1/тикового экспорта нет.
- expected_unblock: пользователь даст реальный TwelveData key + MT5 M1 export (spread/commission/swap).
- после unblock: `config/costs.json` `measured=true`, пересчёт SL_B в F8 unit-тестах с measured costs, delta comparison, приёмка F1.

### F8 — E5b + E5c: zero-risk hedge / positive lock (реализация)
- Дата: 2026-12-18
- Статус: реализовано, ожидает приёмки пользователя; финальная приёмка условна до пересчёта на measured costs после разблокировки F1.
- Артефакты: `liquidity_desk/trading/chain.py` (генератор кандидатов E5c, события `chain_candidate` / `chain_candidate_blocked` / `chain_candidate_expired` в `var/agent_events.jsonl`, `chainStats`), `tests/test_hedge_zero_risk.py` (17 тестов).
- Конфиг (аддитивно): `chain_max_depth=10`, `growth_cap=1.25`, `chain_margin_reserve=0.25`, `chain_brier_gate=false` в `config/risk_guard.json`; дефолты также в `risk_guard.py`.
- Интеграция (аддитивно): `sizing.can_grow_lot`, `risk_guard.enforce_holdout`/`pre_trade_check`, `journal.record_chain_leg`, `GET /api/desk/events`.
- Решения: D1 — внутри цепочки 1 активный хедж на ногу, BE-переход продолжает цепочку (leg k+1 становится новым A), SL(k+1) завершает цепочку; D2 — движок только генерирует кандидатов и не открывает позиции/не пишет журнал; D3 — Brier-гейт опционален и выключен по умолчанию.
- Формула SL: для кандидата используется точное решение zero-P&L (note 10a) с издержками из `costs.py`; E5b p.2 приближение сохранено для сравнения. Влияние assumption-издержек: exact SL delta 0,127%, approx delta 0,032% (оба ≤1% F8-гейта). На всех кандидатах `costs_source="assumption"`, `costs_measured=false`.
- Метрики: `pytest -q` 338 passed; fast 334 passed / 4 deselected; ruff clean; node render 5/5 OK; 50 GET + 4 POST роутов. C2-контракты не изменены.
- Внешняя проверка: F8-коммиты в `origin/main` (`5153a5f` — реализация, `ef3ad75` — отчёт F8).

### F7 — E4: LLM review в пайплайне (бык/медведь/судья)
- Дата: 2026-12-18
- Фаза: F7 (E4 LLM review в `agent_loop`, E3 пайплайн)
- Вердикт: GO (реализовано, ожидает приёмки пользователя)
- Артефакты: `liquidity_desk/llm/llm_review.py` (`router_configured`, `review_setup`, `review_signal`, `emit_llm_review`, `emit_llm_review_skipped`, `parse_judge_stance`, `extract_oracle_outcome`, `compare_with_oracle`), `liquidity_desk/trading/agent_loop.py` (`_run_llm_reviews` после SYNTHESIS), `tests/test_llm_review_pipeline.py` (5 тестов: 4 обязательных + 1 интеграционный), отчёт `docs/SESSION_REPORT_F7.md`.
- События: `var/agent_events.jsonl` — `kind="llm_review"` с `seat="CHIEF"`, `text`, `artifact={bull, bear, judge}`; при отсутствии роутера — `kind="llm_review_skipped"`, `reason="no_llm_router"` (честный пропуск, не краш). Ревью — только анализ структуры сетапа, НЕ источник сигнала; сигналы не изменяются.
- Качество: голоса быка/медведя/судьи сравниваются с фактическим исходом из `verdict_log` (`compare_with_oracle`: `bull_correct`, `bear_correct`, `judge_correct`; `NEUTRAL` — abstention).
- Метрики: `pytest -q` 343 passed (338 базовых + 5 F7), collect 343, ruff clean, node render 5/5 OK; E5c `test_hedge_zero_risk.py` 17/17 зелёные; `chain.py` и `chain_*`-ключи не тронуты; C2-контракты не изменены.
- Hash коммита: ba86c03
- Следующее действие: ждать «F7 принято» → следующая сессия F9; F1 остаётся BLOCKED (отложен пользователем).

### F9 — валидация сетапов: H70, DEV/OOS/HOLDOUT, kill/GO
- Дата: 2026-12-18
- Фаза: F9 (валидация сетапов/бэктестов против H70 и holdout-гейта)
- Вердикт: **NO-GO** (H70 rejected; 18/20 kill; 0 GO-кандидатов; все издержки — assumption, `costs_measured=false`)
- Артефакты: `liquidity_desk/trading/validation_f9.py` (DEV/OOS/HOLDOUT 50/25/25, per-tier таблицы, bootstrap 1000 CI на expR/WR, walk-forward 12×3м, B&H, Bonferroni/Holm/BH, kill/oracle n/a, H70, lookahead, schema validation, событие `validation_f9` в `var/agent_events.jsonl`), `tests/test_f9_validation.py` (13 тестов), `reports/f9_validation_report.json` (`schema_version=f9.validation.v1`), `docs/SESSION_REPORT_F9.md`.
- Изменения `setups_backtest.py` (аддитивно): `profit_factor`, `required_win_rate`, `bootstrap_stats`, `go_criteria`, `bonferroni_adjust`, `bh_adjust`, Wilson-kill в `kill_criteria`, флаги `costs_source`/`costs_measured` в `summary`.
- Живой прогон: 20 клеток (10 символов × breakout_h1/reversal_m5); закрытых сделок DEV 3035 / OOS 1523 / HOLDOUT 1543; holdout средний expR breakout −0.1062R, reversal −0.7067R; 2 живых клетки (XAUUSD reversal_m5 n=11 exp +0.0681R; BTCUSD reversal_m5 n=18 exp +0.4019R) не прошли GO (n<20); max holdout WR 50.0% (<70%); MT (20 клеток, Bonferroni/Holm/BH) — 0 отклонений; lookahead 20/20 passed (358 сделок); survivorship 10/10.
- H70 fallback shape: stop 1 ATR, target 3–4 ATR, ожидаемый WR 30–45%, условие — положительное net-ожидание на holdout после разблокировки F1.
- Метрики: `pytest -q` 356 passed (343 базовых + 13 F9), fast 352 passed / 4 deselected, collect 356, ruff clean, node render 5/5 OK; C2-контракты, `chain.py`, `tests/test_hedge_zero_risk.py`, `chain_*` не тронуты.
- Hash коммита: cb6a9ba
- F1 остаётся BLOCKED (`measured=false`, assumption); после unblock — пересчёт F9 на measured costs и delta comparison. Следующее действие: ждать приёмки F9; следующая сессия — F11–F16 (UI), F10 только после F1.

### F11 — общий UI-каркас: tokens.css, components.css, shell.js (B1 + B9)
- Дата: 2026-12-18
- Статус: реализовано, ожидает приёмки пользователя.
- Артефакты: `web/tokens.css` (единый `:root`: oxide/fable, 10 мест B5, радиусы, отступы, числовая типографика), `web/components.css` (общие блоки, B1 shell bar, B9 статус-бар, адаптив `<=768px`, reduced-motion), `web/shell.js` (меню/подменю с aria и клавиатурой, темы oxide/fable, i18n, пилюля «N мест · research/demo», UTC-часы + сессия, B9 статус-бар из `/api/health` + `/api/healthz`), `tests/test_ui_shell.py` (10 тестов), `docs/SESSION_REPORT_F11.md`.
- Страницы: `desk_v2`, `screen`, `chart`, `reviews`, `faq` и остальные HTML (включая legacy) без локальных `:root`, подключают `/tokens.css` + `/components.css`; активные — `/shell.js`.
- API (аддитивно): `/tokens.css`, `/components.css`, `/shell.js`; `/api/health` получил `substituted_count`/`no_source_count` из fidelity кэша тезиса.
- Метрики: `pytest -q` 366 passed (356 базовых + 10 F11), fast 362 passed / 4 deselected, collect 366, ruff clean, node render 5/5 OK; сервер перезапущен на `:8000`, все страницы/ассеты/API — 200. C2-контракты, `chain.py`, `test_hedge_zero_risk.py`, `chain_*` не тронуты.
- Hash коммита: 763b355
- Верификация 2026-12-19: контракт F11 подтверждён (единственный `:root`, 6 подменю 2-го уровня, RU/EN, темы, пилюля, UTC/сессия, B9); добавлен тест `test_shell_two_level_menu_and_lang_toggle`; `pytest -q` 427 passed, ruff clean, node 7/7, E5c 17/17; ключи `ld_*` не переименованы.
- F1 остаётся BLOCKED; F9 — NO-GO. Следующее действие: ждать приёмки F11; далее F12+.

### F12 — B2 лента инструментов + B3 события графика + кнопка меню
- Дата: 2026-12-18
- Статус: реализовано, ожидает приёмки пользователя.
- Артефакты: `web/screen.html` (лента `#strip`, бейджи валидации HOLDOUT OK / ПЕРЕОБУЧЕН / НЕТ ДАННЫХ, SVG-sparkline по 48 H1-свечам, Δ24Ч, клик → `focusSym` + `/chart?symbol=`), `web/chart.html` (маркеры `/api/entry-markers?source=all&limit=120` + `/api/alerts` + `/api/desk/events`, поповер `#markerPopover`, панель «События на графике» с пустым состоянием), `web/shell.js` (`LD_SHELL.focusSym` + событие `ld:focus-symbol`), `web/components.css` (бейджи, лента, поповер, **кнопка меню**: pill + hamburger/шеврон + open/hover/focus, мобильный `display: contents` с полноширинной панелью), `web/i18n.js` (ru+en ключи B2/B3), `liquidity_desk/webui.py` (путь `reports/backtest_grid.json` в `_validation_table`), `tests/b2_b3_render_test.mjs`.
- Метрики: `pytest -q` 366 passed, ruff clean, node render 6/6 OK (включая новый `b2_b3_render_test.mjs`); сервер перезапущен, `/api/overview` отдаёт заполненный `validation`, страницы/ассеты 200.
- Hash коммита: 6317402
- Верификация 2026-12-19: B2/B3-контракт подтверждён; подпись `Δ24Ч` в `web/strip.js` и `web/screen.html` переведена на i18n-ключ `screen.th.chg` (ru/en); добавлены API-down сценарий в `tests/strip_render_test.mjs` (карточки «НЕТ ДАННЫХ», без выдуманных чисел) и тест `test_b2_b3_labels_escaped_and_i18n`; `pytest -q` 428 passed, ruff clean, node 7/7, E5c 17/17.
- Замечание: `config/costs.json` остаётся `measured=false`, F1 BLOCKED.

### B2 shared — лента инструментов на всех страницах
- Дата: 2026-12-18
- Статус: реализовано, ожидает приёмки пользователя.
- Артефакты: `web/strip.js` (общая лента `[data-ld-strip]`: 10 карточек с 48-H1 sparkline, Δ24Ч, holdout-бейджи, live-цена, сигнал, фильтры классов, скелетон, автообновление 120 с, сохранение скролла, клик → `/chart?symbol=`), маршрут `/strip.js` в `webui.py`, подключение на `/`, `/chart`, `/reviews`, `/faq`; `web/components.css` (`.ld-strip-*`, градиент/hover карточек, чипы, скелетон), `web/i18n.js` (`strip.hint`, `strip.empty`), `tests/strip_render_test.mjs`, `tests/test_ui_shell.py` (проверка подключения и маршрута).
- Мобильная полировка (≤640px): одна колонка карточек, scroll-snap ленты, компактная шапка/статус-бар (крошки и лишние поля скрыты), таблица скринера без форсированных 980px (скрыты второстепенные столбцы), график 52vh, таблицы reviews/faq в горизонтальном скролле.
- Метрики: `node tests/strip_render_test.mjs` OK; `tests/test_ui_shell.py` включает проверки мобильных правил.

### P0 #1 — серверный условный план карточек
- Дата: 2026-12-18
- Артефакты: `liquidity_desk/trading/conditional_plan.py` (`plan_for_symbol`, `attach_plans`; буферы из `core/symbols`, формула как в `strategy_signal.signal_from_features`), `/api/assistant-forecast/latest` возвращает `conditional_plan` + `spec` на символ без мутации записи; `web/desk_v2.html` (`planFor` берёт серверный план, `specFor` — серверный spec, fallback на C2 `SPECS` сохранён), `tests/test_conditional_plan.py` (7 тестов), `tests/desk_v2_render_test.mjs` проверяет серверные уровни в карточке.
- Метрики: pytest 382 passed, ruff clean, node render 4/4 OK (desk_v2/b2_b3/strip/screen).

### P0 #12 — ясность карточек и мобильный UX
- Дата: 2026-12-18
- Артефакты: `web/desk_v2.html` (строка необходимого депозита для `0.01*`, skip-карточка без пустой сетки), `web/i18n.js` (`v2.card.minLotDeposit`, «условный план (не сигнал)»), `tests/desk_v2_render_test.mjs` (проверки депозита, skip-карточки, серверного плана).
- Метрики: node render 4/4 OK; полный pytest — см. итог сессии.

### P1 #8 — журнал сделок синхронизирован с сервером
- Дата: 2026-12-18
- Артефакты: `liquidity_desk/core/ui_journal.py` (`var/ui_journal.json`, `GET/PUT /api/ui-journal`, `POST /api/ui-journal/import`, сводка `stats` по символам и setup, `trade_r` / `trade_pnl_usd`), `liquidity_desk/webui.py`, `web/desk_v2.html` (зеркалирование `ld_journal_v2`, загрузка с сервера, экспорт/импорт JSON, поля `setup`, `comment`, `forecast_id`), `web/i18n.js`, `tests/test_ui_journal.py` (7 тестов), проверка PUT в `tests/desk_v2_render_test.mjs`.
- Метрики: 7 новых тестов; R/PnL совпадают с UI-кейсом (+200 / R+2); полный pytest — см. итог сессии.

### P0 #3 — observe-режим в алертах (поверхности)
- Дата: 2026-12-18
- Артефакты: `liquidity_desk/trading/alerts.py` (`dispatch` повторно проверяет `trading_gates.is_enabled`; observe-событие не отправляется, помечается `blocked: observe`), `tests/test_observe_mode.py` (+2 теста: `plan_from` не включает observe-символ; `live_send=true` не отправляет stale-событие observe-символа).
- Метрики: observe/alerts/gates 29 passed; полный pytest — см. итог сессии.

### P1 #7 — честные тиражи и статистика
- Дата: 2026-12-18
- Артефакты: `liquidity_desk/core/signals_log.py` (`edge_verdict`, поле `edge` в тиражах/контекстах/событийных сетапах, вывод в `report_text`), `tests/test_signals_log.py` (+3 теста: small-n не объявляет преимущество, CI-overlap, «измеримое преимущество» только при n≥100 и ci_low>50, анти-эдж).
- Метрики: signals/event/calibration 24 passed; полный pytest — см. итог сессии.

### P2 #10/#11 — API hardening, CI, бэкапы, Telegram /stats
- Дата: 2026-12-18
- Артефакты: `liquidity_desk/webui.py` (`Cache-Control: no-store` для `/api/entry-markers`), `.github/workflows/ci.yml` (py_compile, ruff, pytest, node render), `scripts/backup_state.sh` (timestamped-копии состояния в `var/backups`, retention `LD_BACKUP_KEEP`), `liquidity_desk/trading/telegram_bot.py` (команда `/stats` = экранированный `signals_log.report_text()`), `tests/test_api_hardening.py` (заголовок кэша, dry-run `/stats`).
- Метрики: полный pytest — см. итог сессии; бэкап-скрипт проверен живым прогоном (4 файла, retention 7).

### F16 — документация UI (`docs/UI.md`)
- Дата: 2026-12-18
- Артефакт: `docs/UI.md` — страницы/маршруты, токены (`tokens.css` — единственный `:root`, oxide/fable, 10 мест B5), компоненты (`components.css`), оболочка B1+B9 (`shell.js`: меню, темы, i18n, пилюля, UTC/сессия, статус-бар), блоки B2/B3, аддитивные API, C2-контракты и команды проверки.
- Статус: закрыто.

### F17 — документация движка и конфигов (`docs/ENGINE.md`, `docs/CONFIG.md`, `docs/SIGNALS_UPDATE.md`)
- Дата: 2026-12-18
- Артефакты: `docs/ENGINE.md` (поток данных, `signal_from_features`, протокол DEV/OOS/HOLDOUT, F9 NO-GO, издержки/сайзинг, сигналы/вердикты/цепочки/LLM-ревью, инварианты); `docs/CONFIG.md` (все `config/*.json`, env-переменные, единый источник `core/symbols.py`); `docs/SIGNALS_UPDATE.md` (состояние валидации и следующие шаги).
- Код-долги: ключи провайдеров переведены в заголовки (`Authorization: apikey` для TwelveData, `X-Finnhub-Token` для Finnhub — `providers.py`, `finnhub_stocks.py`); добавлен единый источник `liquidity_desk/core/symbols.py` + `/api/symbols`; `strategy.py` и `econ_calendar.py` реэкспортируют его; `tests/test_symbols.py` (7 тестов) фиксирует совпадение `SPECS` и отсутствие ключей в query string.
- Статус: закрыто.

### F9b — fallback-валидация H70: stop 1 ATR / target 3–4 ATR
- Дата: 2026-12-19
- Фаза: F9b (fallback-валидация после F9 NO-GO)
- Вердикт: **NO-GO** (36/40 kill; 4 alive, 0 GO; 0/40 WR в 30–45%; combined MT 60 тестов F9+F9b — 0 отклонений; все издержки — assumption, `costs_measured=false`)
- Артефакты: `liquidity_desk/trading/validation_f9b.py` (fallback stop 1.0 ATR / targets 3.0 и 4.0 ATR от фактического входа, DEV/OOS/HOLDOUT 50/25/25, bootstrap 1000 seed 42, WF 12×3м, B&H, combined F9+F9b multiple-testing, Wilson-kill, GO `exp>=+0.3R & n>=20`, lookahead, schema `f9b.validation.v1`, событие `validation_f9b` в `var/agent_events.jsonl`); `tests/test_f9b_validation.py` (11 тестов); `reports/f9b_validation_report.json`; `docs/SESSION_REPORT_F9b.md`.
- Изменения аддитивно: `setups_backtest.run_event_backtest(..., exit_shape=None)` — переопределение SL/TP после входа без изменения детекторов и C2-формул; `validation_f9.lookahead_audit(..., exit_shape=None)`.
- Живой прогон: 40 клеток (10 символов × breakout_h1/reversal_m5 × targets 3/4 ATR); закрытых сделок DEV 6162 / OOS 3074 / HOLDOUT 3091; средний holdout expR target 3 ATR −0.5069R, target 4 ATR −0.6046R; breakout −0.1367R, reversal −0.9749R; средний WR 19.8% / 13.9%; 0/40 WR в 30–45%; 4 живых (`DAX breakout_h1 t4` n=55 exp +0.0662R; `EURJPY breakout_h1 t3` n=134 exp +0.0350R; `BTCUSD breakout_h1 t4` n=211 exp +0.0193R; `BTCUSD reversal_m5 t3` n=22 exp +0.0048R) не прошли GO (max exp +0.0662R < +0.3R); MT 60 клеток (20 F9 + 40 F9b) — Bonferroni/Holm/BH 0 отклонений, min raw p 0.12288; lookahead 40/40 passed (752 сделки); survivorship 10/10.
- H70 остаётся rejected (F9); fallback-форма на holdout не подтверждена; `costs_measured=false`, `costs_source="assumption"` везде.
- Метрики: `pytest -q` 426 passed (415 базовых + 11 F9b), collect 426, ruff clean, node render 7/7 OK, E5c `test_hedge_zero_risk.py` 17/17; C2-контракты, `chain.py`, `tests/test_hedge_zero_risk.py`, `chain_*` не тронуты; сервер на `:8000` отвечает, `/api/health` ok, `feeds.ok=true`, `live_send=false`.
- Hash коммита: d9a90f1
- F1 остаётся BLOCKED; после unblock — пересчёт F9/F9b на measured costs и delta comparison. F9b STOP; F10/F11 в эту сессию не начинать.

### F17 — Signals update: 12 разделов + README validation (2026-12-19)
- Статус: закрыто, готово к внешней проверке.
- Артефакты: `docs/SIGNALS_UPDATE.md` переписан в 12 разделов (H70 rejected; F9b fallback NO-GO: 36/40 kill, 4 живых, 0 GO, 0/40 WR 30–45%, max exp +0.0662R; combined MT 60 клеток — Bonferroni/Holm/BH 0 отклонений, min raw p 0.12288; costs assumption `costs_measured=false`; F1 BLOCKED; F10/F18 не начаты); `README.md` — F9b-вердикт и ссылка на `SIGNALS_UPDATE.md`; `docs/SESSION_REPORT_F17.md`.
- Метрики: `pytest -q` 426 passed; `ruff check .` clean; `pytest tests/test_hedge_zero_risk.py tests/test_routes.py` 22 passed (E5c 17/17); node render 7/7 OK; 12/12 разделов.
- Commits: `d64a0ff` (`docs(signals): add SIGNALS_UPDATE with H70 and fallback verdicts (F17)`), `d5a3f78` (`docs(readme): link SIGNALS_UPDATE and F17 verdict (F17)`), запись CHECKLIST+report — следующим коммитом.
- C2-код, `chain.py`, `test_hedge_zero_risk.py`, `chain_*` не тронуты; секретов нет. F1 BLOCKED.

### F13 — B4 портфель по закрытым сделкам (2026-12-19)
- Статус: реализовано, готово к внешней проверке.
- Артефакты: `web/desk_v2.html` (панель `#portfolioP`: `portfolioTrades`, `portfolioData`, SVG-кривая накопленного P&L с кликабельными/клавиатурными точками, пустое состояние без чисел), `web/components.css` (`.pf-*`), `web/i18n.js` (ru/en `v2.pf.*`, 14 ключей × 2), `tests/portfolio_render_test.mjs`, `.github/workflows/ci.yml` (добавлены `portfolio`/`chart`/`render` node-тесты), `docs/SESSION_REPORT_F13.md`.
- Правила: только `status=closed` с числовым `exit`; открытые позиции исключены; P&L/R — сохранённые или производные через C2 `tradePnl`/`tradeR`; пустой журнал → `portfolioData() === null`, ноль выдуманных чисел; `esc()` на вставках; ru/en.
- Метрики: `pytest -q` 428 passed, `ruff check .` clean, node render 8/8 OK (`portfolio` PASS), E5c 17/17; `git diff --check` clean; `ld_*` ключи и C2/API/`chain.py` не тронуты; `costs.json` — `measured=false`, F1 BLOCKED.
- Hash коммита: 2c4bd38

### F14 — B5 10 мест, B6в поток событий, B8 тосты (2026-12-19)
- Статус: реализовано, готово к внешней проверке.
- Артефакты: `liquidity_desk/webui.py` (аддитивный read-only `GET /api/agents`: 10 мест, активность только из `chain.load_events`, `state="events_recorded"|"no_events"`, `events_count`, `last_event`, `mode="research/demo"`, `read_only=true`, `orders_sent=false`); проверен существующий `/api/desk/events`; `web/desk_v2.html` (вкладка `ДЕСК`: `#agentsP`/`#agentsList`, `#eventsP`/`#eventsList`, `#eventsRefresh`, `renderAgents`, `renderDeskEvents`, тост только на новые события, `#desk` hash, ru/en); `web/shell.js` (`#ldToasts`, `toast(msg, kind, ttl)`, экспорт `LD_SHELL.toast`, NAV `shell.nav.seats → /#desk`); `web/components.css` (`.ld-toasts`, `.seats-grid`, `.seat-card`, `.evstream`, `.evitem`); `web/i18n.js` (`v2.tab.desk`, `v2.agents.*`, `v2.events.*`, `v2.toast.newEvents`, ru/en); `tests/test_agents_api.py` (4 теста); `tests/desk_agents_render_test.mjs`; `.github/workflows/ci.yml` (+9-й node-тест); `docs/SESSION_REPORT_F14.md`.
- Честность: места без событий → `no_events` + `.off` + «нет событий»; пустые состояния обязательны; ошибки API — явные баннеры без выдуманных чисел/строк; `esc()` на вставках; нет статусов online/auto/live/trading.
- Метрики: `pytest -q` 432 passed, `ruff check .` clean, node render 9/9 OK, E5c 17/17, routes 5 passed; `git diff --check` clean; `chain.py`, C2, `ld_*` ключи не тронуты; `costs.json` — `measured=false`, F1 BLOCKED.
- Hash коммита: 81e4c07

### F15 — B6а лестница зон, B6б лента сигналов, B7 вкладки портфеля (2026-12-19)
- Статус: реализовано, готово к внешней проверке.
- Артефакты: `web/desk_v2.html` (`#zonesP`/`#zoneSym`/`#zonesLadder` — `renderZones()` только из `DATA.symbols[].reversal_zones` + цена; `#signalsP`/`#signalsFeed` — `renderSignals()`/`signalEntries()` только из фактических `engine_signal` снимка и `action` индикатора, с условным планом и явными блокировками holdout/вето/kill-зона/нет уровня; `#deskPortfolioP` — `#b7Tabs` с метками `ПОЗИЦИИ`/`РИСК-ЛИМИТЫ`/`ИСТОРИЯ СДЕЛОК`/`ПОТОК КАПИТАЛА`, панели `#b7Positions`/`#b7RiskLimits`/`#b7TradeHistory`/`#b7CapitalFlow`, `selectB7()`/`renderB7()`, `/api/sizing`, deep-link `#desk/<tab>` через `applyHash()`); `web/i18n.js` (ru/en `v2.zones.*`, `v2.signals.*`, `v2.b7.*`, 53 ключа × 2); `web/components.css` (`.zladder`, `.zrow`, `.sigfeed`, `.sigitem`, `.b7tabs`, `.b7pane`, `.b7row`, `.b7risk-grid` + мобильная раскладка); `tests/desk_f15_render_test.mjs`; `.github/workflows/ci.yml` (+10-й node-тест); `docs/SESSION_REPORT_F15.md`.
- Честность: зоны/сигналы только из снимка; вероятности реакции — условная оценка, не калибровка; условный план «не ордер»; открытые позиции — только журнал планов, история/поток — только закрытые сделки; пустые состояния без выдуманных чисел; ошибки API — явные баннеры; `esc()` на вставках; нет статусов auto/live/trading/online.
- Метрики: `pytest -q` 432 passed, `ruff check .` clean, node render 10/10 OK, E5c 17/17, routes 5 passed; `git diff --check` clean; `ld_*` ключи, C2, `chain.py`, формулы/пороги не тронуты; `costs.json` — `measured=false`, F1 BLOCKED.
- Hash коммита: dc5d123

### F16 — a11y / 360px / первый кадр + docs/UI.md, docs/ENGINE.md (2026-12-19)
- Статус: реализовано, готово к внешней проверке.
- Артефакты: `web/desk_v2.html` (скип-линк `.ld-skip` → `#main`, `aria-busy` на `#zonesLadder`/`#signalsFeed`/`#b7RiskLimits` со сбросом после отрисовки, ARIA-связки B7 `role="tab"`/`aria-controls`/`aria-labelledby`/`tabindex`, roving tabindex и навигация стрелками/Home/End с переносом фокуса); `web/i18n.js` (`v2.a11y.skip`, `v2.b7.tablist.aria`, ru/en); `web/components.css` (глобальный `:focus-visible`, `.ld-skip`, `@media (max-width: 360px)`, `content-visibility: auto` + `contain-intrinsic-size` для внеэкранных панелей); `tests/desk_f15_render_test.mjs` (блок 4: a11y/360px/first-paint контракты и keyboard-навигация); `docs/UI.md` (разделы 5 и 8, API, `ld_*`, команды проверки); `docs/ENGINE.md` (read-only UI-слой, инварианты, ссылки); `docs/SESSION_REPORT_F16.md`.
- Честность: скелетоны без выдуманных чисел; пустые состояния и баннеры ошибок сохранены; нет статусов auto/live/trading/online; C2, `chain.py`, `chain_*`, `ld_*`, формулы/пороги не тронуты; API не ломался; `costs.json` — `measured=false`, F1 BLOCKED.
- Метрики: `pytest -q` 432 passed, `ruff check .` clean, node render 10/10 OK, E5c 17/17, routes 5 passed; `git diff --check` clean; секретов нет.
- Hash коммита: fc3bf8d
- F15+F16 закрыты. F10 ждёт F1, F18 ждёт F10.

### merge parallel — CI + F1-скрипты + post-F9b research (2026-12-19)
- Дата: 2026-12-19
- Фаза: merge parallel (CI + F1-скрипты + post-F9b research)
- Вердикт: **merged** — `chore/ci-and-research` (`3a71b1d`) в main (`7dca9a6`) через `git merge --no-ff`, конфликтов нет (ветка не трогала UI/README/CHECKLIST/costs).
- Артефакты: `.github/workflows/tests.yml` (новый), `.github/workflows/ci.yml` (синхронизирован с tests.yml: Python 3.13, setup-node 20, timeout 15, stub `data_source.json`, `pytest -q -m "not slow" --ignore=tests/test_market_quotes_api.py`, цикл по `tests/*.mjs`), `docs/SESSION_REPORT_PARALLEL.md`, `liquidity_desk/data/import_mt5.py`, `liquidity_desk/data/validate_costs.py`, `tests/test_import_mt5.py`, `tests/test_validate_costs.py`, `reports/research/post_f9b/analysis.md`; отчёт `docs/SESSION_REPORT_MERGE_PARALLEL.md`.
- Решение по дублирующимся CI: оба workflow имели одинаковый конфиг и триггеры (push→main, PR) → прогоны дублировались. Оставлен **один канонический `ci.yml`**; `tests.yml` **deprecate, не удалён молча**: добавлен баннер, автоматические триггеры заменены на `workflow_dispatch` (только ручной запуск), файл сохранён для истории.
- Метрики (финальный прогон на main после мержа): `pytest -q` **439 passed**; `ruff check .` clean; `for f in tests/*.mjs; do node "$f"; done` **10/10 OK**; `pytest tests/test_hedge_zero_risk.py -q` **17/17**; `pytest tests/test_routes.py -q` **5/5**; `git diff --check` clean; `ld_*`-ключи без изменений.
- Запретные зоны не тронуты: C2, `chain.py`, `tests/test_hedge_zero_risk.py`, `chain_*`, UI, `costs.json`, формулы/пороги; секретов нет. F1 BLOCKED (`costs_measured=false`); F10/F18 не начинались.
- Hash коммита мержа: c516d97
- Статус: закрыто. Дальше — по решению пользователя (F1 unblock → F10 → F18).

### merge f1-unblock-guide — MT5 guide + check_f1_ready (2026-12-19)
- Дата: 2026-12-19
- Фаза: merge f1-unblock-guide (MT5 guide + check_f1_ready)
- Вердикт: **merged** — `chore/f1-unblock-guide` (`8e72092`) в main (`ab90bd3`) через `git merge --no-ff`, конфликтов нет (`0 5` до мержа); ветка уже смержила main.
- Артефакты из ветки: `docs/MT5_EXPORT_GUIDE.md` (154 строки), `docs/SESSION_REPORT_F1_UNBLOCK.md`, `scripts/check_f1_ready.py`, `tests/test_check_f1_ready.py`, `.gitignore` (`data/`), `docs/STATE_SNAPSHOT.md` (ссылка на `MT5_EXPORT_GUIDE.md`); отчёт `docs/SESSION_REPORT_MERGE_F1_UNBLOCK.md`.
- Проверки после мержа: `tests.yml` — DEPRECATED (только `workflow_dispatch`), `ci.yml` — канонический (`push`→main + `pull_request`), `STATE_SNAPSHOT.md` содержит ссылку на MT5-гайд, `data/` в `.gitignore`; `git diff --check` clean.
- Метрики (финальный прогон на main после мержа): `pytest -q` **442 passed**; `pytest --collect-only -q` **442 tests collected**; `ruff check .` clean; `for f in tests/*.mjs; do node "$f"; done` **10/10 OK**; `pytest tests/test_hedge_zero_risk.py -q` **17/17**; `python scripts/check_f1_ready.py` → **1/5 OK, exit 1** (`data_source.json` найден; provider keys / costs measured / costs schema / MT5 M1 exports — FAIL). F1 остаётся BLOCKED; в чистом CI без локального `data_source.json` ожидается 0/5.
- Запретные зоны не тронуты: C2, E5c (`chain.py`, `test_hedge_zero_risk.py`, `chain_*`), UI, `config/costs.json`, формулы/пороги; `tests.yml` deprecate сохранён; секретов нет. F1 BLOCKED; F10/F18 не начинались.
- Hash коммита мержа: 8651aa1
- Статус: закрыто. main содержит F1-unblock guide; ждёт F1 unblock от пользователя.

### contract + gates/config fixes (2026-12-23)
- Дата: 2026-12-23
- Фаза: fix after phone commits (`85b006d`, затем контракт analysis).
- Вердикт: **готово**. (1) `trading_gates.load_gates`: `status()`/`/api/gates` с `force=True` при тёплом mtime-кэше возвращал `DEFAULT_GATES` и сбрасывал включённые владельцем символы в процессе; теперь force/изменение mtime перечитывают файл, регрессии в `tests/test_trading_gates.py`. (2) `config/data_source.json.example`: `chat_id` `000000000` → `0` (валидный JSON), тест `test_all_tracked_config_json_parses`. (3) `thesis._levels` + `AnalysisContext.analysis_for`: полный контракт `strategy.analyze_symbol` (confluence/fib/fib_swing/mtf_levels/tline_*/h4_support/h4_resistance/ема-уровни), fallback для старых кэшей; `advice.build_advice` больше не падает `KeyError: 'confluence'`, `/api/analysis` отдаёт заполненные поля. Тесты в `tests/test_analysis_context.py` (+3).
- Метрики: `pytest -q` **492 passed**; `ruff check .` clean; node render **11/11 OK**; живой `advice --symbol GBPJPY --no-mem` exit 0; `/api/health` 200, `/api/gates` все 5 owner-enabled True, `/api/analysis?symbol=GBPJPY` `confluence=true`.
- Запретные зоны не тронуты: C2, `chain.py`, `tests/test_hedge_zero_risk.py`, `chain_*`, `config/costs.json` (`measured`), формулы/пороги; owner `holdout_override` сохранён. Локальный `config/data_source.json` остаётся заглушкой (не коммитится).
- Осталось: F1 BLOCKED (нет ключей/measured/MT5); живой Telegram `/advice` проверить можно только на сервере с токеном; грейдинг зоны `9d292438c2cf` — 24.12 01:00 UTC.
- Статус: закрыто; изменения в `main`.
