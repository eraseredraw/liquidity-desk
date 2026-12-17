"""Хендофф-контекст для смены модели (hy4-flash → hy4-flash / любая).

САТУРАЦИЯ:妈妈的 37k токенов диалога сгорели не на код, а на болтовню
и повторные чтения. Новая модель получает этот файл и продолжает без потерь.

== КТО Я И ГДЕ ==
Проект /root/work/liquidity-desk — торговый « Liquidity Desk»: Python + FastAPI
(webui.py), 34 модуля, 227 pytest (216 baseline + 11 гейтов), рендер-тесты Node.
Хозяин спит, просил работать автономно, проверит через пару часов.
Язык чата: русский, стиль: тerse (caveman), без filler.

== ЧТО УЖЕ СДЕЛАНО ЗА ЭТУ СЕССИЮ ==
1. Holdout-гейт (PLAN P2.2) — ЗАКРЫТ ПОЛНОСТЬЮ:
   - trading_gates.py: единый источник правды, читает symbol_gates из
     sentinel_config.json, mtime-кэш, битый конфиг → дефолт (GBPJPY enabled,
     остальные 4 disabled с reason «holdout failed: grid overfit»).
   - strategy.py: gated-out символ → params=None → signal="disabled" ДО фетча.
   - sentinel.py: скип + gate в result. alerts.py: нет зон. advice.py: честный reason.
   - webui.py: /api/gates + tradable/gate_reason в /api/status.
   - tests/test_trading_gates.py: 11 тестов. test_alerts.py: autouse allow-all.
   - PLAN.md:p2.2 обновлён. 227 passed, рендер OK, ruff на новых файлах clean.

2. Ключ Finnhub уже лежал в data_source.json. Проверено live:
   - РАБОТАЕТ: /quote, /stock/recommendation, /stock/earnings,
     /stock/metric, /stock/peers, /stock/insider-transactions, /company-news.
   - 403: /forex/candle, /stock/candle, /crypto/candle, /stock/price-target.
     => свечи по-прежнему только Yahoo. Ключ — только для цен+сентимента по акциям.
   - finnhub_stocks.py: DONE — снимок 5 акций + /api/stocks + 5 тестов.
     Топ 2026-12-16: MSFT 96.9%, AMZN 94.3%, AVGO 93.0%, V 89.8%, META 88.2% BUY.

== ВСЁ ВЫПОЛНЕНО (240 passed, 2026-12-16) ==
P2.1 consensus удалён, P2.2 гейт, P2.3 event-тираж, 5 акций, /api/stocks.
Детали — TASKS.md. Ниже исходный план оставлен для контекста.

== БЫЛА АКТИВНАЯ ЗАДАЧА (P2.1) — ЗАКРЫТА ==
Вердикт по мёртвому consensus-слою. Изучено:
- signals_cache.json НЕ существует, positions.json = [] и НикЕМ не пишутся.
- Читатели: advice.py:22-24 (импорты), :404, :612 (consensus), :640 (дамп в palace),
  risk_guard.py:18 (POSITIONS_FILE — но check_risk_guard() НИГДЕ не вызывается!),
  signals_watch.py (CLI-утилита, README:93, CHECKLIST:19 «работает»).
- advice.py:345 risk_guard() содержит cons-вето (:379-382) и :580 consensus_boost 1.5.
- ВЕРОДИКТ: удалить consensus-путь из advice (вето, буст, строки, импорты),
  оставить signals_watch.py как standalone CLI (он без данных возвращает wait —
  не роняет), НЕ трогать остальные правила advice.risk_guard.
  Обоснование:生产者 нет, буст x1.5 недостижим, вето на пустых данных = мусор,
  слишком дорого строить продюссер ради 5 акций, которые гейт не торгует.

== ПОРЯДОК РАБОТЫ (в точности) ==
1. finnhub_stocks.py → подключить к /api/status и /api/gates как отдельный
   блок "stocks" (не в symbol_gates! это другой рынок); тест на мок-responses.
2. P2.1: вырезать consensus из advice.py:
   - убрать импорты :22-24
   - risk_guard(): убрать параметр cons и ветку :379-382
   - build_advice(): убрать cons-вызовы :404, :612, boosting :576-583
   - remove cons-дамп :640 (signals_cache) из palace-дампа, оставить analysis/backtest/journal/positions? positions тоже мёртв → убрать оба
   - load_risk_guard(): убрать consensus_boost из defaults, если нигде не используется
   - НЕ трогать signals_watch.py, risk_guard.py, theme/docstring про consensus в thesis.py:452 — обновить текст в thesis (гейт мёртв → удалён).
   - Tests: novel tests/test_consensus_removal.py: build_advice без консенсуса,
     нет KeyError 'cons'; full pytest 227仍 зелёный.
3. PLAN.md:p2.1 → «DONE, удалён, причина».
4. ПРОВЕРКА ПОСЛЕ КАЖДОГО ШАГА: python -m pytest -q (должно быть зелёным,
   сейчас 227), node tests/desk_v2_render_test.mjs, node tests/screen_render_test.mjs.
5. TASKS.md: итоги + спорные решения.

== ЧЕГО НЕ ДЕЛАТЬ ==
- Не трогать trading_gates.py без нужды — он работает и покрыт тестами.
- Не трогать порядок провайдеров, strategy_signal.py, verdict_log, grid_backtest логику.
- Не гонять ruff --fix по всему проекту (586 legacy-ошибок, шум); только новые файлы.
- Не переключать модель «на hy4-flash» — мы УЖЕ на hy4-flash; дешевле qwen3.7-flash,
  но это решение хозяина.
- Не писать длинных объяснений в чат: хозяин спит, токены дорогие.
  Работа → файл → короткая строка результата.

== СТИЛЬ ==
- Caveman, terse, русский. technical terms exact.
- Коммиты/код/комменты — английский.
- Все файлы UTF-8.
- Free models только при острой нужде (openrouter 403 с этой сети).
