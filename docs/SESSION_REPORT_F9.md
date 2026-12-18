# SESSION REPORT · F9 · 2026-12-18 · cb6a9ba

Кодовый коммит F9: `cb6a9ba` (`feat(validation): add F9 validation protocol with H70 verdict`).

## 1. Изменения
- Новые файлы:
  - `liquidity_desk/trading/validation_f9.py` — протокол валидации F9 (DEV/OOS/HOLDOUT, тиры, bootstrap, walk-forward, B&H, Bonferroni/Holm/BH, kill/GO, H70, lookahead, событие `validation_f9`).
  - `tests/test_f9_validation.py` — 13 тестов.
  - `reports/f9_validation_report.json` — машинный отчёт полного прогона (`schema_version=f9.validation.v1`).
  - `docs/SESSION_REPORT_F9.md`.
- Изменённые файлы:
  - `liquidity_desk/trading/setups_backtest.py` — аддитивно: `profit_factor`, `required_win_rate`, `avg_win_r`/`avg_loss_r`/`profit_factor`/`required_win_rate` в `summarize`, `bootstrap_stats` (CI на expR и WR, 1000 итераций), `go_criteria`, `bonferroni_adjust`, `bh_adjust`; `kill_criteria` дополнен Wilson-проверкой (`Wilson-upper < required -> kill`) и полями `wilson_upper`/`required_win_rate`/`wilson_kill`; `summary` получил флаги `costs_source`/`costs_measured`.
  - `docs/CHECKLIST.md` — запись F9.
- Коммиты (Conventional Commits):
```text
cb6a9ba feat(validation): add F9 validation protocol with H70 verdict
```

## 2. Живые прогоны (фактические выводы, не пересказ)

### pytest -q
```text
356 passed in 16.15s
```

### pytest --collect-only -q | tail -1
```text
356 tests collected in 4.97s
```

### pytest -q -m "not slow"
```text
352 passed, 4 deselected
```

### ruff check .
```text
All checks passed!
```

### node render-тесты
```text
tests/chart_render_test.mjs: CHART RENDER OK
tests/desk_render_test.mjs: DESK RENDER OK
tests/desk_v2_render_test.mjs: DESK V2 RENDER OK
tests/render_test.mjs: OK: все проверки пройдены
tests/screen_render_test.mjs: SCREEN RENDER OK
```
Итог: **5/5 OK**.

### F9 полный прогон
```text
LD_F9_PREFER_CACHE=1 python -m liquidity_desk.trading.validation_f9
F9 cells=20 killed=18 go=0 h70=N lookahead=True verdict=NO-GO
Saved: reports/f9_validation_report.json
```
- Данные: 10 символов × 2 сетапа = 20 клеток; H1 2 г (`var/cache/lock/*_1h_2y.json`, 2024-12-15..2026-12-15) и M5 1 мес (`var/cache/f9/*_5m_1mo.json`, 2026-11-18..2026-12-18); источник в отчёте — `cache` (сеть проверялась, graceful fallback покрыт тестами).
- Всего закрытых сделок: DEV **3035**, OOS **1523**, HOLDOUT **1543**.
- `costs_measured=false`, `costs_source="assumption"` во всех метриках, таблицах и вердикте (F1 BLOCKED).

## 3. Ключевые метрики HOLDOUT (все 20 клеток)

| symbol | setup | n | WR% [Wilson 95%] | expR net | PF | maxDD R | req WR% | kill |
|---|---|---:|---|---:|---:|---:|---:|---|
| XAUUSD | breakout_h1 | 128 | 35.2 [27.4, 43.8] | -0.1949 | 0.704 | 26.277 | 43.5 | Y |
| XAUUSD | reversal_m5 | 11 | 36.4 [15.2, 64.6] | +0.0681 | 1.102 | 5.251 | 34.1 | N |
| GBPUSD | breakout_h1 | 154 | 46.8 [39.0, 54.6] | -0.0358 | 0.941 | 26.964 | 48.3 | Y |
| GBPUSD | reversal_m5 | 11 | 9.1 [1.6, 37.7] | -1.1874 | 0.095 | 13.062 | 51.4 | Y |
| EURUSD | breakout_h1 | 161 | 39.1 [31.9, 46.8] | -0.2002 | 0.706 | 36.795 | 47.7 | Y |
| EURUSD | reversal_m5 | 13 | 30.8 [12.7, 57.6] | -1.3503 | 0.313 | 17.779 | 58.7 | Y |
| GBPJPY | breakout_h1 | 143 | 43.4 [35.5, 51.5] | -0.1190 | 0.814 | 26.266 | 48.5 | Y |
| GBPJPY | reversal_m5 | 18 | 16.7 [5.8, 39.2] | -1.1514 | 0.170 | 23.579 | 54.1 | Y |
| DAX | breakout_h1 | 58 | 44.8 [32.7, 57.5] | -0.0079 | 0.986 | 9.163 | 45.2 | Y |
| DAX | reversal_m5 | 4 | 0.0 [0.0, 49.0] | -1.0533 | 0.000 | 4.213 | 100.0 | Y |
| BTCUSD | breakout_h1 | 220 | 42.3 [35.9, 48.9] | -0.0554 | 0.907 | 15.888 | 44.7 | Y |
| BTCUSD | reversal_m5 | 18 | 50.0 [29.0, 71.0] | +0.4019 | 1.750 | 3.168 | 36.4 | N |
| USDJPY | breakout_h1 | 137 | 38.7 [30.9, 47.0] | -0.1817 | 0.726 | 29.295 | 46.5 | Y |
| USDJPY | reversal_m5 | 9 | 22.2 [6.3, 54.7] | -0.5632 | 0.431 | 6.931 | 39.9 | Y |
| AUDUSD | breakout_h1 | 161 | 46.6 [39.0, 54.3] | -0.0424 | 0.928 | 22.212 | 48.5 | Y |
| AUDUSD | reversal_m5 | 8 | 25.0 [7.1, 59.1] | -0.9706 | 0.314 | 8.557 | 51.5 | Y |
| EURJPY | breakout_h1 | 133 | 42.1 [34.1, 50.6] | -0.1447 | 0.782 | 26.445 | 48.2 | Y |
| EURJPY | reversal_m5 | 14 | 14.3 [4.0, 39.9] | -0.9005 | 0.211 | 12.607 | 44.2 | Y |
| USDCHF | breakout_h1 | 132 | 43.2 [35.0, 51.7] | -0.0802 | 0.870 | 24.988 | 46.6 | Y |
| USDCHF | reversal_m5 | 10 | 30.0 [10.8, 60.3] | -0.3604 | 0.591 | 4.408 | 42.0 | Y |

- Средний holdout expR: **breakout_h1 −0.1062R** (n=1427), **reversal_m5 −0.7067R** (n=116).
- Убито 18/20; 2 живых по механическому kill (`XAUUSD:reversal_m5`, `BTCUSD:reversal_m5`) не прошли GO: n<20 (11 и 18), а у BTCUSD exp +0.4019R при n=18 < 20.
- `wilson_kill` (Wilson-upper WR < required): сработал в 6 клетках; остальные убиты по `n<10`/`net_exp<=0`.

## 4. Статистический протокол (фактические проверки)

- **DEV/OOS/HOLDOUT**: хронологический index-split 50/25/25 по сделкам; раздельные метрики в `symbols.<sym>.<setup>.splits.{dev,oos,holdout}`.
- **Тиры**: все исторические сделки — tier **B** (сетап есть, живые A-условия: holdout-гейт, новостное вето, согласие ТФ — движком истории не оцениваются); в `tables` 240 строк (20 клеток × 3 сплита × 4 тира), ненулевые — 60 строк tier B, A/C/D n=0.
- **Bootstrap**: 1000 итераций, seed 42, детерминирован; CI на `net_exp` и `winrate_net` в каждой клетке/сплите (пример EURUSD breakout holdout: exp −0.2002R, 95% CI [−0.3871, −0.0136]; WR 39.13%, CI [31.06, 47.20]).
- **Walk-forward**: 12м train / 3м test, окна не пересекаются; пример EURUSD breakout_h1: 5 окон, положительных test-окон **0**, test exp mean −0.168R, median −0.2237R.
- **B&H benchmark**: по holdout-окну каждого сетапа, конвертация return% в R через средний риск entry→SL; пример EURUSD breakout: B&H −5.24% ≈ −42.778R против стратегии −32.234R, p(strategy>B&H)=0.24975.
- **Multiple testing**: 20 клеток; Bonferroni 20, Holm 20, BH 20; отклонённых H0 — **0** (min raw p = 0.12288, max 1.0).
- **Lookahead**: 20/20 passed, сравнено 358 сделок; проверка усечения, пертурбации будущего и входа по open следующего бара.
- **Survivorship**: universe 10/10 включены, missing=0, filtered_out=0, passed=true.
- **Oracle comparison**: `applicable=false` — F9 историческая валидация, `oracle.py` оценивает live-советы; F1 measured costs BLOCKED.

## 5. H70 и вердикт

- **H70: rejected** (status `N`, confirmed=false).
- Критерии H70: WR ≥ 70%, n ≥ 50, Wilson-low ≥ 60%, holdout exp ≥ +0.3R. Ни одна клетка не имеет WR ≥ 70% на holdout (максимум 50.0% у BTCUSD reversal_m5, n=18).
- **Fallback shape** зафиксирован в отчёте: stop **1 ATR**, target **3–4 ATR**, ожидаемый WR **30–45%**, условие — положительное net-ожидание, измеренное на holdout после разблокировки F1.
- **GO/NO-GO**: holdout GO-критерий (net_exp ≥ +0.3R и n ≥ 20) — 0 клеток → **NO-GO**.
- Итоговый вердикт F9: **NO-GO** (H70 rejected; 18/20 kill; 0 GO-кандидатов; все издержки — assumption, `costs_measured=false`).

## 6. F9 unit-тесты (13 штук)

| # | test | pass/fail | что проверяет |
|---|---|---|---|
| 1 | test_split_dev_oos_holdout_chronological | PASS | chronological 50/25/25, ranges, boundaries |
| 2 | test_tier_tables_required_metrics_and_flags | PASS | per-tier n/WR/Wilson/expR/PF/maxDD/reqWR, пустые тиры, флаги assumption |
| 3 | test_bootstrap_1000_deterministic_on_exp_and_wr | PASS | 1000 итераций, детерминизм, CI на expR и WR |
| 4 | test_walk_forward_12x3_in_cell | PASS | 12м/3м окна, непересечение, dev/oos/holdout, tier B |
| 5 | test_kill_criterion_wilson_upper_below_required | PASS | Wilson-upper < required → kill; alive-контрпример |
| 6 | test_go_criteria_and_h70_confirmed_vs_rejected | PASS | GO exp≥0.3/n≥20; H70 n≥50/WR≥70/Wilson-low≥60; fallback shape |
| 7 | test_multiple_testing_bonferroni_holm_bh | PASS | Bonferroni/BH adjusted p, k_tests, rejected |
| 8 | test_lookahead_audit_passes_on_synthetic_series | PASS | causality audit проходит; короткий ряд → insufficient_bars |
| 9 | test_graceful_skip_without_network_and_no_cache | PASS | сеть упала + кэша нет → ошибка клетки, NO-GO, схема валидна |
| 10 | test_cache_fallback_without_network | PASS | сеть упала + кэш есть → source=cache, колонки OHLC |
| 11 | test_run_validation_schema_and_multiple_testing_counts | PASS | schema validation, 20→2 клетки, MT counts, 24 table rows, lookahead, oracle n/a |
| 12 | test_event_recording_schema | PASS | событие `validation_f9`: ровно {ts,seat,kind,text,artifact}, CHIEF, флаги assumption |
| 13 | test_validate_report_schema_rejects_broken | PASS | битая схема ловится |

Живой прогон тестов: `tests/test_f9_validation.py` — 13 passed in 4.22s.

## 7. C2 и E5c — что не сломано
- `signal_from_features`: не тронут **Y**.
- `lotsFor`/`tradePnl`/`tradeR`/`journalStats`: не тронуты **Y** (`web/` diff пуст).
- `chain.py`, `tests/test_hedge_zero_risk.py`, `chain_*`-ключи в `config/risk_guard.json`: не тронуты **Y** (diff пуст; 17/17 E5c зелёные в полном прогоне 356).
- Базовая линия 343 теста: **Y** (356 = 343 + 13 F9).

## 8. Вердикт и что опровергло бы
- **F9 реализован; вердикт валидации — NO-GO.**
- Что опровергло бы NO-GO: holdout-клетка с `net_exp >= +0.3R` и `n >= 20` после пересчёта (переводит в GO conditional); H70 confirmed при `WR>=70%`, `n>=50`, `Wilson-low>=60%`; падение любого из 356 тестов или `ruff`; провал lookahead/schema; изменение C2-контрактов, `chain.py`, `test_hedge_zero_risk.py` или `chain_*`.
- NO-GO остаётся условным по издержкам: после разблокировки F1 (measured costs) требуется пересчёт F9 и сравнение delta.

## 9. F1 статус и следующее действие
- **F1 BLOCKED**: `config/costs.json` `_meta.measured=false`, `source=assumption`; TwelveData-ключ — заглушка; MT5 M1/тикового экспорта нет.
- Следующее действие: ждать приёмки F9. F10 (forward) — только после разблокировки F1; следующая сессия — F11–F16 (UI).
