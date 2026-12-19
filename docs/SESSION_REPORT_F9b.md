# SESSION REPORT · F9b · 2026-12-19 · d9a90f1

Кодовый коммит F9b: `d9a90f1` (`feat(validation): add F9b fallback-shape validation`).

## 1. Изменения
- Новые файлы:
  - `liquidity_desk/trading/validation_f9b.py` — F9b-протокол fallback-формы: stop 1.0 ATR, target 3.0/4.0 ATR, DEV/OOS/HOLDOUT 50/25/25, bootstrap 1000 seed 42, walk-forward 12×3, B&H, combined multiple-testing F9+F9b, kill/GO, lookahead, schema `f9b.validation.v1`, событие `validation_f9b`.
  - `tests/test_f9b_validation.py` — 11 тестов.
  - `reports/f9b_validation_report.json` — машинный отчёт полного прогона.
  - `docs/SESSION_REPORT_F9b.md`.
- Изменённые файлы (только аддитивно):
  - `liquidity_desk/trading/setups_backtest.py` — опциональный `exit_shape` в `run_event_backtest`: после входа следующим открытием переопределяет SL/TP как `entry ± stop_atr*ATR` / `entry ± target_atr*ATR`; при `None` поведение F9 не меняется. Детекторы входа и C2-формулы не тронуты.
  - `liquidity_desk/trading/validation_f9.py` — опциональный `exit_shape` в `lookahead_audit`, чтобы аудит проверял ту же fallback-геометрию; при `None` поведение F9 не меняется.
  - `docs/CHECKLIST.md` — запись F9b.
- Fallback-форма зафиксирована до прогона: `stop_atr=1.0`, `target_atr=[3.0, 4.0]`, ожидаемый WR 30–45%; вход — те же детекторы, что в F9, фактическое исполнение — open следующего бара; параметры под holdout не тюнились.
- Коммит: `d9a90f1`.

## 2. Живые прогоны (фактические выводы)

### pytest -q
```text
426 passed in 26.85s
```

### pytest --collect-only -q | tail -1
```text
426 tests collected in 3.51s
```

### ruff check . и git diff --check
```text
All checks passed!
```
`git diff --check` — чисто.

### node render-тесты (7 файлов)
```text
tests/b2_b3_render_test.mjs: B2/B3 RENDER OK
tests/chart_render_test.mjs: CHART RENDER OK
tests/desk_render_test.mjs: DESK RENDER OK
tests/desk_v2_render_test.mjs: DESK V2 RENDER OK
tests/render_test.mjs: OK: все проверки пройдены
tests/screen_render_test.mjs: SCREEN RENDER OK
tests/strip_render_test.mjs: STRIP RENDER OK
```
Итог: **7/7 OK**.

### F9b полный прогон
```text
LD_F9_PREFER_CACHE=1 python -m liquidity_desk.trading.validation_f9b
F9b cells=40 killed=36 go=0 mt=60 (F9=20+F9b=40) lookahead=True verdict=NO-GO
Saved: reports/f9b_validation_report.json
real 16m54.876s
```
- Данные: 10 символов × 2 сетапа × 2 цели = 40 клеток; H1 2 г (`2024-12-15..2026-12-15`) и M5 1 мес (`2026-11-18..2026-12-18`), источник `cache`.
- Закрытых сделок: DEV **6162**, OOS **3074**, HOLDOUT **3091**; flat-сделки (не закрылись за 24 бара) — 477 / 246 / 248 соответственно. Всего сделок в клетках: 13298 (target 3 ATR — 6787, target 4 ATR — 6511).
- `costs_measured=false`, `costs_source="assumption"` во всех метриках, таблицах и вердикте (F1 BLOCKED).

## 3. Ключевые метрики HOLDOUT (все 40 клеток)

| symbol | setup | target | n | WR% [Wilson 95%] | expR net | PF | maxDD R | req WR% | kill | GO |
|---|---|---:|---:|---|---:|---:|---:|---:|---|---|
| XAUUSD | breakout_h1 | 3 ATR | 127 | 22.8 [16.4, 30.9] | -0.1075 | 0.863 | 23.306 | 25.5 | Y | N |
| GBPUSD | breakout_h1 | 3 ATR | 162 | 28.4 [22.0, 35.8] | -0.0590 | 0.931 | 34.307 | 29.9 | Y | N |
| EURUSD | breakout_h1 | 3 ATR | 168 | 21.4 [15.9, 28.2] | -0.3162 | 0.657 | 59.378 | 29.3 | Y | N |
| GBPJPY | breakout_h1 | 3 ATR | 144 | 22.9 [16.8, 30.4] | -0.2775 | 0.698 | 49.082 | 29.9 | Y | N |
| DAX | breakout_h1 | 3 ATR | 60 | 25.0 [15.8, 37.2] | -0.0248 | 0.968 | 13.129 | 25.6 | Y | N |
| BTCUSD | breakout_h1 | 3 ATR | 225 | 25.8 [20.5, 31.9] | -0.0157 | 0.980 | 32.361 | 26.2 | Y | N |
| USDJPY | breakout_h1 | 3 ATR | 140 | 24.3 [17.9, 32.0] | -0.1610 | 0.811 | 34.078 | 28.3 | Y | N |
| AUDUSD | breakout_h1 | 3 ATR | 169 | 27.2 [21.1, 34.4] | -0.0626 | 0.925 | 35.207 | 28.8 | Y | N |
| EURJPY | breakout_h1 | 3 ATR | 134 | 29.9 [22.8, 38.1] | +0.0350 | 1.043 | 28.454 | 29.0 | N | N |
| USDCHF | breakout_h1 | 3 ATR | 141 | 23.4 [17.2, 31.0] | -0.1944 | 0.775 | 52.163 | 28.3 | Y | N |
| XAUUSD | breakout_h1 | 4 ATR | 116 | 19.8 [13.6, 28.0] | -0.0299 | 0.963 | 20.553 | 20.4 | Y | N |
| GBPUSD | breakout_h1 | 4 ATR | 149 | 22.8 [16.8, 30.2] | -0.0544 | 0.941 | 29.319 | 23.9 | Y | N |
| EURUSD | breakout_h1 | 4 ATR | 158 | 14.6 [9.9, 20.9] | -0.4489 | 0.554 | 74.829 | 23.5 | Y | N |
| GBPJPY | breakout_h1 | 4 ATR | 135 | 19.3 [13.5, 26.7] | -0.2322 | 0.759 | 42.028 | 23.9 | Y | N |
| DAX | breakout_h1 | 4 ATR | 55 | 21.8 [12.9, 34.4] | +0.0662 | 1.083 | 12.834 | 20.5 | N | N |
| BTCUSD | breakout_h1 | 4 ATR | 211 | 21.3 [16.3, 27.3] | +0.0193 | 1.023 | 39.921 | 20.9 | N | N |
| USDJPY | breakout_h1 | 4 ATR | 128 | 18.0 [12.3, 25.5] | -0.2345 | 0.746 | 43.260 | 22.7 | Y | N |
| AUDUSD | breakout_h1 | 4 ATR | 154 | 19.5 [14.0, 26.4] | -0.1790 | 0.807 | 35.308 | 23.1 | Y | N |
| EURJPY | breakout_h1 | 4 ATR | 121 | 19.0 [13.0, 26.9] | -0.2102 | 0.776 | 40.708 | 23.2 | Y | N |
| USDCHF | breakout_h1 | 4 ATR | 130 | 17.7 [12.1, 25.2] | -0.2459 | 0.735 | 62.186 | 22.6 | Y | N |
| XAUUSD | reversal_m5 | 3 ATR | 12 | 25.0 [8.9, 53.2] | -0.0846 | 0.896 | 5.418 | 27.1 | Y | N |
| GBPUSD | reversal_m5 | 3 ATR | 11 | 9.1 [1.6, 37.7] | -1.4172 | 0.126 | 15.589 | 44.2 | Y | N |
| EURUSD | reversal_m5 | 3 ATR | 13 | 15.4 [4.3, 42.2] | -1.0012 | 0.280 | 13.015 | 39.3 | Y | N |
| GBPJPY | reversal_m5 | 3 ATR | 20 | 5.0 [0.9, 23.6] | -1.4521 | 0.070 | 29.043 | 43.0 | Y | N |
| DAX | reversal_m5 | 3 ATR | 4 | 0.0 [0.0, 49.0] | -1.1080 | 0.000 | 4.432 | 100.0 | Y | N |
| BTCUSD | reversal_m5 | 3 ATR | 22 | 27.3 [13.2, 48.2] | +0.0048 | 1.006 | 6.455 | 27.2 | N | N |
| USDJPY | reversal_m5 | 3 ATR | 15 | 13.3 [3.7, 37.9] | -0.9236 | 0.260 | 13.854 | 37.1 | Y | N |
| AUDUSD | reversal_m5 | 3 ATR | 9 | 22.2 [6.3, 54.7] | -1.0017 | 0.355 | 9.715 | 44.6 | Y | N |
| EURJPY | reversal_m5 | 3 ATR | 15 | 13.3 [3.7, 37.9] | -1.0697 | 0.245 | 16.046 | 38.5 | Y | N |
| USDCHF | reversal_m5 | 3 ATR | 15 | 13.3 [3.7, 37.9] | -0.9018 | 0.290 | 13.527 | 34.6 | Y | N |
| XAUUSD | reversal_m5 | 4 ATR | 10 | 0.0 [0.0, 27.8] | -1.0830 | 0.000 | 10.830 | 100.0 | Y | N |
| GBPUSD | reversal_m5 | 4 ATR | 10 | 0.0 [0.0, 27.8] | -1.7843 | 0.000 | 17.843 | 100.0 | Y | N |
| EURUSD | reversal_m5 | 4 ATR | 13 | 15.4 [4.3, 42.2] | -0.8474 | 0.391 | 11.168 | 31.7 | Y | N |
| GBPJPY | reversal_m5 | 4 ATR | 20 | 5.0 [0.9, 23.6] | -1.4022 | 0.102 | 28.043 | 34.1 | Y | N |
| DAX | reversal_m5 | 4 ATR | 4 | 0.0 [0.0, 49.0] | -1.1080 | 0.000 | 4.432 | 100.0 | Y | N |
| BTCUSD | reversal_m5 | 4 ATR | 20 | 20.0 [8.1, 41.6] | -0.0834 | 0.904 | 8.057 | 21.7 | Y | N |
| USDJPY | reversal_m5 | 4 ATR | 14 | 7.1 [1.3, 31.5] | -1.0985 | 0.179 | 15.562 | 30.1 | Y | N |
| AUDUSD | reversal_m5 | 4 ATR | 9 | 22.2 [6.3, 54.7] | -0.7796 | 0.498 | 8.716 | 36.4 | Y | N |
| EURJPY | reversal_m5 | 4 ATR | 14 | 7.1 [1.3, 31.5] | -1.2647 | 0.167 | 17.705 | 31.5 | Y | N |
| USDCHF | reversal_m5 | 4 ATR | 14 | 7.1 [1.3, 31.5] | -1.0916 | 0.198 | 15.282 | 27.9 | Y | N |

### Сводка по holdout
- Средний cell expR: **target 3 ATR −0.5069R**, **target 4 ATR −0.6046R**; breakout_h1 **−0.1367R**, reversal_m5 **−0.9749R**.
- Средний WR: target 3 ATR **19.8%**, target 4 ATR **13.9%**; breakout_h1 **22.2%**, reversal_m5 **11.4%**.
- **0/40** клеток попали в заявленный fallback-диапазон WR 30–45%; максимум — 29.9% (`EURJPY breakout_h1`, 3 ATR).
- Убито **36/40**; `wilson_kill` (Wilson-верх < required WR) — **10/40**.
- Живые **4/40**, все не проходят GO:
  - `DAX:breakout_h1:t4` — n=55, WR 21.8%, exp +0.0662R, PF 1.083, CI exp [−0.4788, +0.6116];
  - `EURJPY:breakout_h1:t3` — n=134, WR 29.9%, exp +0.0350R, PF 1.043, CI exp [−0.2609, +0.3384];
  - `BTCUSD:breakout_h1:t4` — n=211, WR 21.3%, exp +0.0193R, PF 1.023, CI exp [−0.2412, +0.3020];
  - `BTCUSD:reversal_m5:t3` — n=22, WR 27.3%, exp +0.0048R, PF 1.006, CI exp [−0.7169, +0.7299].
- Максимальный holdout expR **+0.0662R** < GO-порога +0.3R; GO-кандидатов **0/40**.

## 4. Статистический протокол (фактические проверки)
- **Fallback-геометрия**: stop 1.0 ATR от фактического входа, target 3.0/4.0 ATR; вход — open следующего бара, детекторы и их формулы не менялись; параметры зафиксированы до прогона.
- **DEV/OOS/HOLDOUT**: хронологический 50/25/25 split по сделкам внутри каждой клетки; закрытых сделок 6162 / 3074 / 3091; 480 строк per-tier таблиц (40 клеток × 3 сплита × 4 тира), ненулевые только tier B.
- **Bootstrap**: 1000 итераций, seed 42, детерминирован; CI на `net_exp` и `winrate_net` в каждой клетке/сплите.
- **Walk-forward**: 12м train / 3м test, окна не пересекаются, для каждой клетки.
- **Buy & Hold**: бенчмарк на holdout каждой клетки (`buy_and_hold_benchmark`).
- **Combined multiple-testing**: **60 тестов = 20 F9 + 40 F9b**; Bonferroni/Holm/BH — **0 отклонений** по всем трём поправкам; минимальный raw p **0.12288** (`F9:BTCUSD:reversal_m5`), лучший F9b raw p **0.39660** (`F9b:EURJPY:breakout_h1:t3`).
- **Kill-критерий**: `n<10` или net expectancy ≤ 0 или Wilson-upper WR < required WR → kill; 36/40 killed.
- **GO-критерий**: holdout `net_exp >= +0.3R` и `n >= 20`; 0/40.
- **H70**: остаётся rejected из F9; F9b проверяет fallback-форму, а не гипотезу WR ≥ 70%.
- **Lookahead**: 40/40 passed, сравнивалось 752 сделки в audit-окнах; **survivorship**: 10/10.
- **Oracle comparison**: `applicable=false` — историческая валидация, `oracle.py` оценивает live-советы; F1 measured costs BLOCKED.

## 5. F9b unit-тесты (11 штук)

| # | test | PASS/FAIL | что проверяет |
|---|---|---|---|
| 1–2 | test_fallback_geometry_uses_actual_entry_and_atr_distances[long/short] | PASS | SL/TP = entry ± 1 ATR / 3 ATR, вход по next open, шорт/лонг |
| 3 | test_fallback_shape_constants_pre_registered | PASS | stop 1.0, targets [3.0, 4.0], WR band [30, 45] |
| 4 | test_fallback_lookahead_audit_passes_with_exit_shape | PASS | causality audit с exit_shape для 3 и 4 ATR |
| 5 | test_evaluate_cell_metrics_bootstrap_wf_and_costs | PASS | split, bootstrap 1000, WF 12×3, tier B, assumption-флаги |
| 6 | test_run_validation_combined_multiple_testing_counts | PASS | 40 клеток → таблицы 480, combined MT F9+F9b |
| 7 | test_run_validation_go_gate_requires_n20_and_exp03 | PASS | GO при n≥20 и exp≥+0.3R, conditional=true |
| 8 | test_offline_graceful_skip_without_cache | PASS | нет сети/кэша → ошибки клеток, NO-GO, схема валидна |
| 9 | test_event_recording_schema | PASS | событие `validation_f9b`, ровно {ts,seat,kind,text,artifact} |
| 10 | test_validate_report_schema_rejects_broken | PASS | битая схема ловится |
| 11 | test_actual_f9_report_supplies_20_cells | PASS | F9-отчёт даёт 20 клеток для combined MT |

Живой прогон: `tests/test_f9b_validation.py` — 11 passed; общий `pytest -q` — 426 passed (415 базовых + 11 F9b).

## 6. C2 и E5c — что не сломано
- `signal_from_features`: не тронут **Y**.
- `lotsFor`/`tradePnl`/`tradeR`/`journalStats`: не тронуты **Y** (`web/` diff пуст).
- `chain.py`, `tests/test_hedge_zero_risk.py`, `chain_*`-ключи в `config/risk_guard.json`: не тронуты **Y**; E5c `test_hedge_zero_risk.py` — 17/17 passed.
- Базовая линия 415 тестов: **Y** (426 = 415 + 11 F9b).
- `live_send=false`; `LD_ALERTS_LIVE=1` не включался; `docs/TODO_UNCENSORED.md` не менялся.

## 7. Вердикт и что опровергло бы
- **F9b fallback-форма: NO-GO** (36/40 kill, 4 alive, 0 GO, 0/40 WR в 30–45%, combined MT 0/60, все издержки — assumption, `costs_measured=false`).
- H70 остаётся **rejected** (F9). F9b не подтвердил fallback-форму на holdout: средний net-exp отрицателен, ни одна клетка не дошла до +0.3R и ни одна не попала в ожидаемый WR-диапазон.
- Что опровергло бы NO-GO: holdout-клетка fallback-формы с `net_exp >= +0.3R` и `n >= 20`; попадание WR в 30–45% при положительном net-ожидании; отклонение H0 после combined MT-поправки. После разблокировки F1 (measured costs) требуется пересчёт F9/F9b и delta comparison.

## 8. F1 статус и следующее действие
- **F1 BLOCKED**: `config/costs.json` `_meta.measured=false`, `source=assumption`; MT5 M1/тикового экспорта нет.
- После F9b — STOP по фазе F9b. Не начинать F10/F11 в этой сессии; F1 остаётся внешним блокером.
