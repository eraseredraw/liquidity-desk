# STRICT TODO — Liquidity Desk (HOME-3)

Дата: 31.12.2026. Строгий рабочий список по всем сообщениям владельца.
Статус: `[x]` сделано и проверено, `[~]` в работе, `[ ]` не сделано.
Правило: после каждого пункта — тест/проверка, затем коммит/пуш важного.

## P0 — чтобы продукт реально работал уже сейчас

- [x] **Скиллы установлены в проектный scope**
  - `~/.capy/drive/project-home/skills/`: `backtest-audit`, `lookahead-audit`,
    `market-data-hygiene`, `overfitting-control`, `performance-metrics`,
    `signal-evaluation` (aperiodic-io/quant-skills, MIT).
  - `clean`, `modern` (eraseredraw/awesome-design-skills, MIT).
  - Проверка: `find ~/.capy/drive/project-home/skills -name SKILL.md`.
- [x] **Запреты, мешавшие работе, убраны из правил** (live/Vembit API не
  запрещены при ключах владельца; секреты/HOLDOUT/фейковые результаты
  запрещены). Файлы: README, PRODUCT_SPEC, CHECKPOINT, VEMBIT_LAYER,
  TARGET_SYSTEM_ARCHITECTURE, SYSTEM_BRIEF.
- [x] **Стратегия с положительным OOS-ожиданием после издержек**
  - `D1 Breakout` (Donchian-20, 2×ATR stop, 4R target, 20 дней):
    train 518 сделок +0.0364R PF 1.067; OOS 351 сделка +0.0906R PF 1.181,
    WR 43.6%, 7/10 символов >0; 3× издержки +0.0392R; CI включает 0 —
    кандидат, не гарантия. Документ: `docs/D1_BREAKOUT_STRATEGY.md`.
  - Проверка: offline-тесты `tests/test_d1_breakout.py` (9).
- [x] **Точки входа на графике**
  - `/api/d1-signals`, `/api/entry-markers` (basis=d1_breakout), маркеры
    `D1 LONG/SHORT` на `/chart`, панель `D1 BREAKOUT · точки входа` на `/`.
  - Проверка: live curl `/api/d1-signals` (3 сигнала) и `/api/entry-markers`
    для DAX (1 маркер).
- [x] **Telegram-уведомления**
  - `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` настроены владельцем; тестовое
    сообщение отправлено (`True`); 3 текущих D1-сигнала отправлены (`sent=true`).
  - Дедупликация по signal id (`var/d1_alerts_state.json`), цикл
    `d1_breakout --loop --interval 300` запущен; dry-run в
    `var/alerts/outbox.log` при отсутствии токена.
- [x] **Дизайн-проход**
  - `web/redesign.css`: современная типографика, стеклянные панели, единые
    кнопки/фокус, пилюли навигации, карточки D1, адаптив; подключён на
    `/`, `/paper`, `/research`, `/chart`, `/screen`, `/strategy`.
  - Документ: `docs/DESIGN_PASS.md`; `test_ui_shell.py` обновлён под новый
    общий CSS.
- [x] **Агенты: скауты, сигнал, снайпер, риск, выход, судья, журнал**
  - `trading/agent_desk.py` — локальный детерминированный конвейер 10 мест
    (CHIEF, SCOUT, SIGNAL, SNIPER, RISK, EXIT, WHALE, RUG, VERIFY, JOURNAL)
    на реальных D1-сигналах; без сети, LLM и ордеров; дедуп по signal id;
    события в `var/agent_events.jsonl`.
  - Вызов из `d1_breakout.run_once`; CLI `python3 -m liquidity_desk.trading.agent_desk --once`.
  - Проверка: `tests/test_agent_desk.py` (2); live `/api/agents` →
    `seats_with_events=10`, 30 событий по 3 сигналам (все 10 мест).
- [~] **Коммит и пуш текущего результата** (D1 + TG + design + skills + agents + docs)
  и зелёный CI.

## P1 — рабочая система и деньги

- [x] **Проверить D1 на виртуальной paper-системе**: `research/d1_validation.py`
  прогоняет 351 OOS-событие через настоящий `paper_engine` (equity $100k,
  risk 0.5%): 351 закрыто, 0 вето, avg **+0.1046R**, WR 41.3%, PF 1.207,
  paper-издержки 0.0066R. Scorecard **10/10** (см. `reports/d1_validation.json`,
  `docs/D1_BREAKOUT_STRATEGY.md`).
- [ ] **Оценка исходов D1-сигналов**: грейдить сигналы по будущим барам
  (SL/TP/time), показывать WR/avg R в панели D1; не подгонять задним числом.
- [ ] **Больше точек входа без потери качества**: проверить H4/другие
  стратегии на train/OOS; H4 Donchian уже проверен — отрицательный OOS,
  не добавлять. M15/Vembit оставить research-only до положительного paper OOS.
- [ ] **Telegram-бот**: команды `/d1`, `/signals`, `/status`; ссылка на
  график; защита от спама/дублей; тест канала.
- [ ] **0.01 лот и разгон**: проверить `min_lot_required_deposit` и
  `lot_acceleration` на D1-стопах; не ослаблять Risk Engine.
- [~] **Применить quant-скиллы к D1**: scorecard/paper replay уже
  воспроизводимы; осталось прогнать DSR/PBO/backtest-audit скриптами
  quant-skills на сделках D1 и зафиксировать выводы.
- [ ] **Vembit**: слой остаётся в `/research`; D1 golden cross проверен —
  OOS отрицательный; не подключать как источник сигналов без paper OOS.

## P2 — продукт и UX

- [ ] **Живой скриншот/визуальная проверка** на устройстве с браузером
  (в этой сессии браузера нет; проверить через `/` и `/chart` вручную).
- [ ] **Упростить главную**: оставить на первом экране D1-сигналы, WAIT/план,
  риск и свежесть; глубокие панели свернуть.
- [ ] **Мобильная проверка** `/`, `/chart`, `/paper`, `/research`.
- [ ] **Удалить/пометить legacy** после проверки маршрутов и тестов.
- [ ] **Обновить docs/README, TASKS, CHECKPOINT** по каждому этапу.

## Definition of Done для текущего этапа

- [ ] Все 10 мест агентов имеют реальные события по D1-сигналам.
- [ ] `pytest` offline-safe зелёный, `ruff check .` clean, Node render-тесты OK.
- [ ] `git status` чистый после коммита, `origin/main` обновлён, CI success.
- [ ] В ответе владельцу: что работает, какие сигналы ушли в TG, что осталось.
