# Signals update (F9 → F12)

Короткая сводка состояния сигнального слоя после фаз F0–F12. Подробные
отчёты — `docs/SESSION_REPORT_F9.md`, `docs/SIGNALS.md`, `docs/COSTS.md`.

## 1. Где мы по валидации

- **F9 — NO-GO.** Протокол DEV/OOS/HOLDOUT 50/25/25 на 20 клетках
  (10 символов × `breakout_h1` / `reversal_m5`):
  - H70 rejected: максимальный WR на holdout 50% (нужно ≥70%);
  - 18/20 клеток — kill; 2 живых (XAUUSD reversal_m5 n=11 exp +0.068R;
    BTCUSD reversal_m5 n=18 exp +0.402R) не прошли GO из-за n<20;
  - 0 GO-кандидатов; MT (Bonferroni/Holm/BH) — 0 отклонений;
  - lookahead 20/20 passed; survivorship 10/10.
- **Причина осторожности:** `config/costs.json` `_meta.measured=false`
  (assumption), MT5 M1/тикового экспорта нет, TwelveData-ключ — заглушка.
  F1 заблокирован; F9 пересчитывается на measured costs после разблокировки
  F1; F10 (forward validation) отложена до F1.

## 2. Что можно использовать как форму, а не как эдж

Fallback-форма H70 (зафиксирована в F9, не является рекомендацией):
stop 1 ATR, target 3–4 ATR, ожидаемый WR 30–45%. Смысл f9: сигнал не даёт
доказанного направленного эджа, но payoff 3–4:1 позволяет почти нулевому
drift выживать после издержек — проверять только как портфель и только на
measured costs.

## 3. Индикатор входа (F6)

`trading/indicator.py` — прозрачный скор 0–100 (тренды 25, holdout 25,
сигнал+RR 20, близость зоны 15, сессия/вето 10, контекст ±5), жёсткие
гейты, статусы `entry` / `watch` / `observe` / `none`, условный план
(`conditional`, не ордер). `verified_edge=false` на текущем снимке;
новостные ленты пусты → «нет данных», знак не выдумывается. На снимке F6:
0 входов, 3 watch (GBPJPY/EURJPY/USDCHF), 7 observe.

## 4. Сетапы и их бэктест (F3/F4)

`setups.py` — `reversal_m5` и `breakout_h1`, тиры A–D с Wilson; живой
бэктест `setups_backtest.py` на EURUSD/GBPJPY: net-ожидание отрицательное,
kill=true (gross частично положителен у reversal EURUSD — издержки съедают).
Событийный тир `event` в `signals_log.py` измеряется отдельно от `base` и
не добавляет фильтр входа; вердикт/ревью пока не подключены к нему.

## 5. Что изменилось в инфраструктуре сигналов

- **F5** — sizing: quarter-Kelly, cap 2%, антимартингейл, трейлинг SL,
  holdout-гейт.
- **F6** — индикатор, `/api/indicator`, панели на `/` и `/chart`.
- **F7** — LLM-ревью бык/медведь/судья в `agent_loop`, события
  `llm_review`/`llm_review_skipped`, сравнение с оракулом; сигналы не
  меняются, ревью — только анализ структуры.
- **F8** — zero-risk hedge / positive lock кандидаты E5b/E5c (`chain.py`),
  события цепочки, лимиты в `risk_guard.json`; движок не открывает позиции.
- **F11/F12** — UI: единые токены/компоненты/shell, лента инструментов с
  бейджами валидации, маркеры событий на графике, статус-бар источников.
- **Auto-grading** — грейд вердиктов каждые 300 с, счётчики
  `last_grade_at`, `last_grade_error`, `pending_symbol_outcomes` в
  `/api/health`.

## 6. Наблюдаемость честности

- Каждый net-показатель несёт `costs_source` / `costs_measured`.
- `holdout_ok=false` инструменты показываются как «НАБЛЮДЕНИЕ»/«ПЕРЕОБУЧЕН»,
  в `trading_gates` — `reason`.
- Условные сценарии (`projection`, `indicator`) помечены `conditional=true`,
  `executed=false` и не попадают в факт-стрелки.
- Пустые данные (новости, события, фиды) отображаются как «нет данных».

## 7. Следующие шаги (по приоритетам)

1. Разблокировать F1 (реальный TwelveData-ключ + MT5 M1/тики) → пересчёт
   `costs.json` (`measured=true`), F9 и delta comparison.
2. После F1 — F10 (forward validation) и пересчёт портфеля.
3. Исследовательская петля: calibration loop (Brier/conviction/reliability),
   событийный драйвер → вердикт/ревью, наблюдаемость фидов в шапке.
