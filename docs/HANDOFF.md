# HANDOFF — Liquidity Desk (выжимка для нового чата)

## Главная цель
Превратить `liquidity-desk` в реально рабочую систему для ручной/paper-торговли: точки входа на графике, Telegram-уведомления, виртуальная торговля, агенты, нормальный дизайн. Работать автономно, пока владелец сам не остановит. Важные изменения коммитить и пушить в GitHub.

Репозиторий: `eraseredraw/liquidity-desk`
Worktree: `/root/.capy/worktrees/jam_01MB4KGT2YWAWFGSH1PEG3PKNX/liquidity-desk`
Последний код-коммит: `0fd0ebd` (D1 paper auto-orders + chart cleanup); далее `3bce738`, `7b08b18`. CI run `52914816581` — success.

## Требования и решения владельца
- Работать без остановки, пока владелец не остановит; не спрашивать «продолжать?».
- Важные изменения — commit + push; проверять CI.
- Скептицизм: удалять ненужное, не тащить мёртвый код, не подгонять тесты, не ослаблять Risk Engine.
- Не фабриковать результаты, не светить секреты.
- После каждого шага помечать сделанное: `docs/PROGRESS.md`, `docs/STRICT_TODO.md`, `docs/TASKS.md`, `.opencode/CHECKPOINT.md`; перечитывать `/root/.capy/work/USER_MESSAGES.md`.
- Не гонять весь набор тестов каждый раз: `tests/CATALOG.md`, `scripts/test_catalog.py`, targeted-тесты + `ruff` + затронутые Node render-тесты; полный offline-safe прогон — при изменениях общего кода.
- Устанавливать годные quant/design-скиллы, делать рисерч.
- Главное для продукта: точки входа на графике и Telegram; брокеры не нужны.
- Внутридневные движения D1/H1/M5–M15, без минутного скальпинга; параметры подбирать по сделкам/статистике; проверять на вирт-системе без будущего.
- Risk Engine — авторитет; малый депозит честно получает вето/подсказку нужного депозита; вход с 0.01 лота с любого депозита и разгон.
- Vembit — отдельный research-слой с галочкой, глубокий рисерч и обязательный paper-тест до внедрения; golden cross OOS отрицательный; API/аккаунт не запрещены, ключей нет.
- Каждый сигнал должен автоматически попадать в виртуальную торговлю, чтобы анализировать поведение системы.
- Дизайн — конкурентоспособный и понятный рядовому человеку.
- По скринам `/chart`: убрать маркеры агентов с графика (остались в событиях), зоны/УСЛ — 2 ближайших уровня без жёлтых подписей на оси.
- Удалить ненужные промты (`docs/LYRA_PROMPT.md`, `docs/PROMPT_EXTERNAL_MODEL_REVIEW.md` — удалены); вести `docs/PROGRESS.md`.

## Что сделано
- D1 Donchian-20 breakout (2×ATR stop, 4R, 20 дней): scorecard 10/10 (`reports/d1_validation.json`), но bootstrap CI включает 0, DSR 0.120 при N=64, издержки assumption — кандидат, не гарантия.
- График: D1-стрелки входа на `/chart`, `/api/entry-markers`, D1-панель на `/`.
- Telegram: алерты с дедупом, бот `/d1`, `/signals`, `/status`, env-fallback; тест и 3 сигнала отправлены.
- Агенты: 10 мест (`CHIEF, SCOUT, SIGNAL, SNIPER, RISK, EXIT, WHALE, RUG, VERIFY, JOURNAL`) пишут события в `var/agent_events.jsonl`; `/api/agents` — 10/10 мест.
- Paper D1: отдельный счёт `d1_breakout`; `d1_breakout.place_paper_orders()` автоматически отправляет сигналы через Risk Engine (risk 0.5%, дедуп по `signal_id`, вето-кулдаун 1 ч); `--no-paper` отключает; `--dry` не размещает. `paper_engine.record_signal_decision()` пишет каждый сигнал (opened/rejected) в `signals` счёта. `/paper?account=d1_breakout` — переключатель счетов и таблица «Сигналы счёта (включая вето)». `/api/d1-signals` и D1-панель показывают виртуальный статус/ордер/PNL.
- Дизайн: `web/redesign.css` на `/`, `/paper`, `/research`, `/chart`, `/screen`, `/strategy`; скиллы установлены в `~/.capy/drive/project-home/skills/`.
- Удалены старые промт-доки; добавлен `docs/PROGRESS.md`.

## Текущее состояние (проверено)
- Полный offline-safe прогон: **918 passed, 2 skipped, 4 deselected**.
- Targeted после последних правок: **108 passed**; `ruff check .` — clean; 13 Node render-тестов — OK; каталог — 889 Python-тестов.
- Сервисы: webui `http://127.0.0.1:8000/`, D1 loop `--interval 300`, Telegram-бот polling.
- `var/paper_state.json`: `d1_breakout` — 3 сигнала (2 opened, 1 rejected), 2 открытых ордера: XAUUSD SELL 0.02, EURUSD SELL 0.37; DAX BUY rejected `max_concurrent 2 >= 2` (записан, повтор после кулдауна). `single_entry`/`lot_acceleration` не тронуты.

## Что делать дальше
1. Прочитать `docs/PROGRESS.md`, `docs/STRICT_TODO.md`, `docs/TASKS.md`, `docs/D1_BREAKOUT_STRATEGY.md`, `/root/.capy/work/USER_MESSAGES.md`.
2. Проверить сервисы, `/api/paper?account=d1_breakout`, `/api/d1-signals`.
3. Наблюдать paper-исходы D1 и анализировать журнал сигналов (включая вето), улучшать график/мобильную вёрстку/главную, убирать legacy, искать рабочие H1/M15/M5-стратегии с честной OOS и paper-проверкой.
4. Не ослаблять Risk Engine/лимиты/гейты, не трогать HOLDOUT, F9/F9b NO-GO, `signal_from_features()`, `measured=false`; не коммитить секреты и runtime `var/*`.
5. После каждого изменения — отметка в `docs/PROGRESS.md`/`STRICT_TODO.md`, targeted-тесты + ruff + Node, commit/push, зелёный CI.

## Команды
```bash
python3 -m pytest -q -m 'not slow' --ignore=tests/test_market_quotes_api.py
ruff check .
for f in tests/*.mjs; do node "$f"; done
python3 scripts/test_catalog.py update|check
python3 -m liquidity_desk.trading.d1_breakout --once --no-telegram
python3 -m liquidity_desk.trading.d1_breakout --loop --interval 300
LD_HOST=127.0.0.1 LD_PORT=8000 python3 -u -m liquidity_desk.webui
git -c credential.helper='!gh auth git-credential' push origin HEAD:main
gh run list --repo eraseredraw/liquidity-desk --limit 3 --json databaseId,headSha,status,conclusion,displayTitle
```
