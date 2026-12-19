# Signals update (F9 → F9b, F17)

Сводка состояния сигнального слоя после фаз F0–F9b и UI-фаз F11–F16.
Подробные отчёты — `docs/SESSION_REPORT_F9.md`, `docs/SESSION_REPORT_F9b.md`,
`docs/SIGNALS.md`, `docs/COSTS.md`.

## 1. Краткий вердикт

- **F9 — NO-GO.** Гипотеза **H70 rejected**: ни одна клетка не подтвердила
  WR ≥ 70% на holdout; 18/20 клеток убиты, 2 живых не прошли GO-гейт.
- **F9b — NO-GO.** Fallback-форма **отклонена на holdout**: 36/40 клеток
  убиты, 4 живых, 0 GO; **0/40** клеток попали в ожидаемый WR 30–45%.
- **Combined multiple testing:** 60 клеток (20 F9 + 40 F9b), Bonferroni /
  Holm / BH — **0 отклонений**, минимальный raw p = **0.12288**.
- **Издержки:** везде `costs_source="assumption"`, `costs_measured=false`.
  **F1 BLOCKED** до реального TwelveData-ключа и MT5 M1/тикового экспорта.
- **F10/F18:** не начаты; F10 (forward validation) ждёт разблокировки F1,
  F18 — после F10. Движок не исполняет ордера: торговля ручная.

## 2. F9 — проверка H70

Протокол `validation_f9.py`: 10 символов × 2 сетапа (`breakout_h1`,
`reversal_m5`) = 20 клеток; хронологический DEV/OOS/HOLDOUT 50/25/25;
bootstrap 1000 (seed 42), walk-forward 12×3 мес, buy-and-hold, Wilson-kill,
Bonferroni/Holm/BH, аудит lookahead, survivorship.

- **H70 rejected:** максимальный holdout WR 50% (n=18), порог 70% не достигнут.
- **18/20 клеток убиты** по kill-критерию (`n<10`, net-exp ≤ 0 или
  Wilson-верх WR < required WR).
- **2 живых клетки**, обе не прошли GO (`net_exp >= +0.3R` и `n >= 20`):
  - `XAUUSD:reversal_m5` — n=11, exp **+0.0681R**, raw p=0.36563;
  - `BTCUSD:reversal_m5` — n=18, exp **+0.4019R**, raw p=0.12288.
- **0 GO-кандидатов**, lookup/аудит: lookahead 20/20 passed, survivorship 10/10.
- Fallback-форма была зафиксирована как гипотеза для F9b: stop 1 ATR,
  target 3–4 ATR, ожидаемый WR 30–45%, при условии положительного net-эджа,
  измеренного на holdout после F1.

## 3. F9b — fallback-форма (stop 1 ATR / target 3–4 ATR)

Протокол `validation_f9b.py`: те же 10 символов и 2 детектора входа, но
геометрия выхода переопределена после входа: stop **1.0 ATR**, target
**3.0 / 4.0 ATR** от фактического входа; вход — open следующего бара;
параметры зафиксированы до прогона, детекторы и C2-формулы не менялись.

- **40 клеток** (10 × 2 × 2 target); закрытых сделок DEV **6162** /
  OOS **3074** / HOLDOUT **3091**.
- Средний holdout expR: target 3 ATR **−0.5069R**, target 4 ATR
  **−0.6046R**; breakout_h1 **−0.1367R**, reversal_m5 **−0.9749R**.
- Средний WR: target 3 ATR **19.8%**, target 4 ATR **13.9%**; breakout
  **22.2%**, reversal **11.4%**. **0/40** в диапазоне 30–45% (максимум
  29.9%, `EURJPY:breakout_h1:t3`).
- **36/40 убиты**, **4 живых**, все ниже GO-порога +0.3R (максимум
  **+0.0662R**); **0/40 GO**:
  - `DAX:breakout_h1:t4` — n=55, WR 21.8%, exp +0.0662R, PF 1.083;
  - `EURJPY:breakout_h1:t3` — n=134, WR 29.9%, exp +0.0350R, PF 1.043;
  - `BTCUSD:breakout_h1:t4` — n=211, WR 21.3%, exp +0.0193R, PF 1.023;
  - `BTCUSD:reversal_m5:t3` — n=22, WR 27.3%, exp +0.0048R, PF 1.006.
- **Вердикт F9b: NO-GO.** Fallback-форма на holdout не подтверждена;
  H70 остаётся rejected (F9b проверяет payoff-форму, не WR ≥ 70%).

## 4. Combined multiple testing (F9 + F9b)

- 60 клеток: 20 F9 + 40 F9b; holdout bootstrap p-values объединены.
- **Bonferroni / Holm / BH — 0 отклонений** по всем трём поправкам.
- Минимальный raw p: **0.12288** (`F9:BTCUSD:reversal_m5`); лучший F9b
  raw p: **0.39660** (`F9b:EURJPY:breakout_h1:t3`).
- Kill-критерий: `n<10` или `net_exp <= 0` или Wilson-верх WR < required WR.
- GO-критерий: `net_exp >= +0.3R` и `n >= 20`; 0/60 подтверждённых клеток.

## 5. Издержки и блокер F1

- `config/costs.json`: `_meta.measured=false`, `source=assumption`; значения
  консервативны, но **не являются измерением**.
- Каждый net-показатель в отчётах и API несёт `costs_source` /
  `costs_measured`; `verified_edge=false` сохраняется.
- **F1 BLOCKED:** нет реального TwelveData-ключа (заглушка) и MT5 demo
  экспорта M1/тиков (spread/commission/swap).
- После разблокировки F1: пересчитать `costs.json` (`measured=true`),
  пересчитать F9 и F9b, выполнить delta comparison. До этого любые
  net-выводы условны.

## 6. Статистическая честность и инварианты

- **Lookahead:** F9 — 20/20 passed; F9b — 40/40 passed (сравнено 752 сделки
  в audit-окнах), вход всегда по open следующего бара.
- **Survivorship:** 10/10 в F9 и F9b (вселенная из 10 инструментов,
  `filtered_out=[]`).
- **DEV/OOS/HOLDOUT:** хронологический split по сделкам; holdout не участвует
  в подгонке; kill/GO и bootstrap-параметры зафиксированы до прогона.
- **Издержки:** assumption-флаги протянуты через сводки, таблицы и вердикт;
  Brier/LLM-ревью не подменяют исходы сделок.
- **C2-контракты:** `signal_from_features`, `lotsFor`, `tradePnl`, `tradeR`,
  `journalStats`, ключи `localStorage` не изменялись.

## 7. Что движок даёт сейчас

- `indicator.py` — прозрачный скор 0–100 (тренды, holdout, сигнал+RR,
  близость зоны, сессия/вето, контекст ±5), жёсткие гейты, статусы
  `entry` / `watch` / `observe` / `none`, условный план (`conditional`, не
  ордер). `verified_edge=false` на текущем снимке; новостные ленты пусты →
  «нет данных», знак не выдумывается.
- `setups.py` / `setups_backtest.py` — `reversal_m5` и `breakout_h1`, тиры
  A–D с Wilson; живой бэктест EURUSD/GBPJPY отрицателен по net (издержки
  съедают gross). Событийный тир `event` измеряется отдельно от `base` и не
  добавляет фильтр входа.
- `core/trading_gates.py` — holdout-гейты из `config/sentinel_config.json`;
  прошедшие holdout включаются, остальные остаются наблюдаемыми.

## 8. Инфраструктура сигналов F0–F8

- **F5** — sizing: quarter-Kelly, cap 2%, антимартингейл, трейлинг SL,
  holdout-гейт.
- **F6** — композитный индикатор входа, `/api/indicator`, панели на `/` и
  `/chart`.
- **F7** — LLM-ревью бык/медведь/судья в `agent_loop`, события
  `llm_review` / `llm_review_skipped`, сравнение с оракулом; сигналы не
  меняются.
- **F8** — zero-risk hedge / positive lock кандидаты E5b/E5c (`chain.py`),
  события цепочки, лимиты в `risk_guard.json`; движок только генерирует
  кандидатов и не открывает позиции.
- **Автогрейдинг** — вердикты грейдятся каждые 300 с; счётчики
  `last_grade_at`, `last_grade_error`, `pending_symbol_outcomes` в
  `/api/health`.

## 9. UI и наблюдаемость F11–F15

- **F11** — единый `:root` в `web/tokens.css` (oxide/fable, 10 мест B5,
  радиусы, отступы, числовая типографика), общие компоненты в
  `web/components.css`, оболочка `web/shell.js` (меню/подменю, i18n,
  темы, UTC-часы + сессия, пилюля «N мест · research/demo», статус-бар B9).
- **F12** — B2 лента инструментов с holdout-бейджами и sparkline 48 H1,
  B3 маркеры событий/алертов/архива на графике с поповером и панелью
  «События на графике», честное пустое состояние.
- **F13–F15** — портфель из закрытого журнала (B4), 10 мест AI-деска (B5),
  лента событий (B6в), тосты (B8), hash-вкладки (B7) и зоны/сигнальный
  фид (B6а/б) — без выдуманных чисел и ордеров.

## 10. Честность отображения

- Каждый net-показатель обязан нести `costs_source` / `costs_measured`.
- `holdout_ok=false` инструменты показываются как «НАБЛЮДЕНИЕ» /
  «ПЕРЕОБУЧЕН»; в `trading_gates` — `reason`.
- Условные сценарии (`projection`, `indicator`) помечены `conditional=true`,
  `executed=false` и не попадают в факт-стрелки.
- Пустые данные (новости, события, фиды, журнал) отображаются как
  «нет данных» / пустое состояние; `esc()` применяется ко всем вставкам
  JSON/HTML.

## 11. Ближайшие шаги и блокеры

1. **F1 unblock:** реальный TwelveData-ключ + MT5 demo экспорт M1/тиков →
   `costs.json measured=true`, пересчёт F9/F9b и delta comparison.
2. **F10 (forward validation):** только после F1; без measured costs не
   начинать.
3. **F18:** после F10; зависит от forward-валидации.
4. UI-фазы F11–F17 закрываются документально; новых торговых правил и
   автоисполнения не добавляется.

## 12. Ссылки и артефакты

- Отчёты: `docs/SESSION_REPORT_F9.md`, `docs/SESSION_REPORT_F9b.md`,
  `docs/SESSION_REPORT_F11.md` … `docs/SESSION_REPORT_F17.md`.
- Машинные отчёты: `reports/f9_validation_report.json`,
  `reports/f9b_validation_report.json` (схемы `f9.validation.v1`,
  `f9b.validation.v1`).
- Связанные документы: `docs/COSTS.md`, `docs/SIGNALS.md`,
  `docs/ENGINE.md`, `docs/CONFIG.md`, `docs/UI.md`,
  `docs/CHECKLIST.md`.
- Код валидации: `liquidity_desk/trading/validation_f9.py`,
  `liquidity_desk/trading/validation_f9b.py`,
  `liquidity_desk/trading/setups_backtest.py`.
