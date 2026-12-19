# SESSION REPORT · F17 · 2026-12-19

Кодовые коммиты F17:
- `d64a0ff` — `docs(signals): add SIGNALS_UPDATE with H70 and fallback verdicts (F17)`
- `d5a3f78` — `docs(readme): link SIGNALS_UPDATE and F17 verdict (F17)`

## 1. Изменения

- `docs/SIGNALS_UPDATE.md` переписан в **12 разделов**:
  1. Краткий вердикт (F9 NO-GO, F9b NO-GO, F1 BLOCKED, F10/F18 не начаты).
  2. F9 — H70 rejected, 18/20 kill, 2 живых, 0 GO, lookahead 20/20,
     survivorship 10/10.
  3. F9b — fallback-форма stop 1 ATR / target 3–4 ATR: 40 клеток,
     DEV/OOS/HOLDOUT 6162/3074/3091, 36/40 kill, 4 живых, 0 GO, 0/40 WR
     в 30–45%, максимум expR +0.0662R, средние −0.5069R / −0.6046R.
  4. Combined multiple testing — 60 клеток (20 F9 + 40 F9b),
     Bonferroni/Holm/BH 0 отклонений, min raw p 0.12288.
  5. Издержки — `costs_source="assumption"`, `costs_measured=false`,
     F1 BLOCKED, план пересчёта после measured costs.
  6. Статистическая честность — lookahead 20/20 и 40/40 (752 сделки),
     survivorship 10/10, зафиксированные kill/GO-критерии, C2-инварианты.
  7. Что движок даёт сейчас — indicator, setups, event-тир, trading_gates.
  8. Инфраструктура F0–F8 — sizing, indicator, LLM review, chain, автогрейдинг.
  9. UI и наблюдаемость F11–F15 — токены/компоненты/shell, B2/B3, B4–B8.
  10. Честность отображения — costs-флаги, overfit-статусы, conditional,
      пустые состояния, `esc()`.
  11. Ближайшие шаги и блокеры — F1 → F9/F9b пересчёт → F10 → F18.
  12. Ссылки и артефакты.
- `README.md` — раздел Validation дополнен вердиктом **F9b NO-GO** (40 клеток,
  36/40 kill, 0 GO, combined MT 0/60, min raw p 0.12288) и ссылкой на
  [`docs/SIGNALS_UPDATE.md`](SIGNALS_UPDATE.md) как 12-разделённую сводку;
  H70 остаётся rejected.
- `docs/CHECKLIST.md` — запись F17 (этот коммит).
- `docs/SESSION_REPORT_F17.md` — этот отчёт.

## 2. Живые прогоны (фактические)

### pytest -q
```text
426 passed in 30.24s
```

### ruff check .
```text
All checks passed!
```

### pytest -q tests/test_hedge_zero_risk.py tests/test_routes.py
```text
22 passed in 3.43s
```
(E5c 17/17 + routes 5/5.)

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

### Проверка 12 разделов
```text
sections 12 ['1', ..., '12']
H70 rejected True
36/40 True
60 клеток True
0.12288 True
costs_measured=false True
F1 BLOCKED True
0/40 True
NO-GO True
4 живых True
```

## 3. C2 и сохранность

- Код не менялся: только `docs/SIGNALS_UPDATE.md`, `README.md`,
  `docs/CHECKLIST.md`, `docs/SESSION_REPORT_F17.md`.
- `signal_from_features`, `lotsFor`, `tradePnl`, `tradeR`, `journalStats`,
  `localStorage`-ключи, `chain.py`, `tests/test_hedge_zero_risk.py`,
  `chain_*`-ключи — не тронуты.
- F1 остаётся **BLOCKED** (`costs.json._meta.measured=false`,
  `source=assumption`); F10 и F18 не начинались.
- Секретов в изменениях нет.

## 4. Вердикт и что опровергло бы

- F17 (документация сигнального слоя) — **DONE / готово к внешней проверке**:
  H70 rejected, fallback F9b rejected, combined MT 60 → 0, assumption costs
  и F1 BLOCKED отражены явно, README ведёт на сводку.
- Что опровергло бы: расхождение чисел с `reports/f9_validation_report.json`
  / `reports/f9b_validation_report.json`, отсутствие любого из 12 разделов,
  заявление о measured costs или GO без данных, падение тестов/ruff/node
  после документационного коммита.
- Следующее действие: внешняя проверка F17 и фаз F11–F16; F10 — только
  после разблокировки F1, F18 — после F10.
