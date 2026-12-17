# F0 — Карта аудита движка и совместимости

Дата: 2026-12-17. Код не менялся. Приёмка: карта принята пользователем.

## 1. Инвентарь I1–I12

| # | Пункт | Факт в репо |
|---|-------|-------------|
| I1 | Модули | 48 `.py`; ядро: `strategy.py`, `strategy_signal.py`, `alerts.py`, `grid_backtest.py`, `backtest.py`, `risk_guard.py`, `signals_log.py`, `journal.py`, `replay.py`, `replay_pnl.py`, `verdict_log.py`, `thesis.py`, `assistant_forecast.py`, `analysis_context.py`, `calibration.py`, `trading_gates.py`, `oracle.py`, `events.py`, `econ_calendar.py`, `providers.py`, `webui.py` + лаборатории |
| I2 | API | 37 роутов. Контрактные: `/api/overview`, `/api/assistant-forecast/latest`, `/api/market/quotes`, `/api/alerts`, `/api/replay-report`, `/api/replay-pnl`, `/api/verdict-log` (+POST/POST grade), `/api/pyramid`, `/api/thesis`, `/api/verdict`, `/api/news`, `/api/health`, `/api/chart`, `/api/entry-markers`. Аддитивные: `/api/calibration`, `/api/crypto/context`, `/api/fxssi`, `/api/stocks`, `/api/gates`, `/api/status`, `/api/analysis`, `/api/advices`, `/api/ledger`, `/api/verdict-review(s)`, `/api/report/html` |
| I3 | Конфиги | `risk_guard.json` (dd -5R, corr 0.7, risk 0.5–2%, escore 60, max 2, atr 2.5), `sentinel_config.json` (gates, observe_all, m5), `alerts_config.json` (live_send=false), `atr_baseline.json`; `data_source.json` в `.gitignore` |
| I4 | Артефакты | gitignored: `advices/`, `alerts/`, `snapshots/`, `llm_reviews/`, `replay_journal*`, `verdict_journal`, `signals_log`, `journal.json`, кэши, `.cache/`, `backups/`, `*.log` |
| I5 | UI-страницы | `/` desk_v2 (ПЛАН/ЖУРНАЛ/ГЛУБЖЕ/НАСТРОЙКИ), `/screen`, `/chart`, `/reviews`, `/faq`; `/classic`, `/v2`, `/desk`, `/tv` → 307 на `/`; `web/legacy/dashboard.html` |
| I6 | Тесты | 33 `test_*.py` + 5 `*_render_test.mjs`; включая `test_routes`, `test_ui_modes`, `test_all_markup_keys_translated`, `test_audit_fixes` |
| I7 | localStorage | `ld_journal_v2`, `ld_equity`, `ld_risk`, `ld_lang`, `ld_mode`, `ld_theme` — не переименовывать |
| I8 | i18n | `web/i18n.js`, 352 ключа ru/en; тест полноты |
| I9 | Формулы/пороги | `signal_from_features` (единый источник), `lotsFor`/`tradePnl`/`tradeR`/`journalStats` в desk_v2 JS, `SPECS`, `required_win_rate`, `holdout_ok = exp>=0.3 & n>=5`, пороги risk_guard, корр 0.7, cap 2% |
| I10 | Роуты/редиректы | см. I5; 307-редиректы работают |
| I11 | Темы/режимы | `mode.js` detail-only; темы oxide/fable (`data-theme`); `web/tokens.css`, `web/components.css` отсутствуют (стили инлайн) |
| I12 | Документы | `PLAN.md`, `SYSTEM_BRIEF.md`, `SIGNALS.md`, `LOCK.md`, `ALERTS.md`, `CHECKLIST.md`, `TASKS.md`, `ROADMAP.md`; отсутствуют `docs/CONFIG.md`, `docs/UI.md`, `docs/ENGINE.md`, `docs/SIGNALS_UPDATE.md` |

## 2. Карта «существующее → целевое E1–E8» (теги С1)

| Цель | Существует | Чего нет | Тег |
|------|-----------|----------|-----|
| **E1** `setups.py`: reversal (M5 BOS в зоне) + breakout (H1 close>zone+0.5ATR, SL 1.5ATR, TP 2ATR), тиры A–D+Wilson | `alerts.py:bar_breaks`, `m5_sniper.py`, `strategy_signal.py`, `signals_log.py` | единого `setups.py` нет, логика разрознена | EXTEND |
| **E2** `setups_backtest.py`: event-driven=live, издержки, 70/30+WF 12×3м, Wilson/bootstrap/kill, B&H, multiple-testing | `grid_backtest.py` DEV→OOS→HOLDOUT, `backtest.py`, `replay.py`, `replay_pnl.py`, `pattern_sweep.py` | нет издержек в net, WF/bootstrap/B&H/multiple-testing | EXTEND + REPLACE+migration |
| **E3** `agent_loop` + `agent_events.jsonl` (10 мест), `/api/agents`, `/api/desk/events` | `agent_loop.py`, `sentinel.py` | формата мест/событий и API нет | EXTEND |
| **E4** `llm_review` бык/медведь/судья, качество через оракул | `llm_review.py` | нет LLM-роутера — честный пропуск | EXTEND |
| **E5** риск: enforce холдаута, Kelly 1/4 cap 2%, lotsFor не менять, трейл, запрет мартингейла | `risk_guard.py`+json, `trading_gates.py`, gates | enforce в сигнал-пути, `sizing.py`, тест запрета мартингейла | EXTEND |
| **E6** валидация: forward-демо, калибровка entry_score, Brier | `oracle.py`, `journal.py`, `verdict_log.py`, `calibration.py` | forward-демо и MT5 EA | EXTEND |
| **E7** наблюдаемость: JSON logging, `/api/healthz`, snapshot_id | `/api/health`, `decision_debug.log`, ротация | JSON-логи, healthz, tracing | EXTEND |
| **E8** конфиги: jsonschema-warning, `docs/CONFIG.md` | 4 json-конфига | валидация и дока | EXTEND |

## 3. Карта совместимости R15

- `signal_from_features` → **KEEP** (единственный источник; новые сетапы вызывают её).
- 37 API-роутов → **KEEP** (новые только аддитивные `/api/desk/events`, `/api/setups`, `/api/agents`, `/api/healthz`).
- localStorage (6 ключей), i18n-ключи, CSS-переменные, формулы `lotsFor`/`tradePnl`/`tradeR`/`journalStats`, `SPECS`, пороги → **KEEP**.
- UI-страницы → **EXTEND**; миграция на `web/tokens.css` + `web/components.css`, локальные `:root` удалять только после замены.
- `grid_backtest.py` → **KEEP**; новый `setups_backtest.py` → **EXTEND**.
- `web/legacy/dashboard.html` → **DEPRECATE** (мигрирован, редиректы работают).
- Документы `docs/UI.md`, `ENGINE.md`, `CONFIG.md`, `SIGNALS_UPDATE.md` → создать в F16/F17/F8.
