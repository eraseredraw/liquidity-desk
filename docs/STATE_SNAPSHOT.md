# STATE SNAPSHOT · 2026-12-19 · 398d9fc

Снимок состояния main после закрытия F17 и UI-фазы F11–F16. Код не трогался.
F17 принят формально: запись в `docs/CHECKLIST.md` (раздел
«F17 — Signals update», коммит `a21463e`), отчёт `docs/SESSION_REPORT_F17.md`.
Hash выше — состояние main до коммита этого снимка.

## 1. Что работает
- E5b+E5c (positive lock, `chain.py`, 17/17 unit-тестов, delta 0.127%
  против точной формулы zero-P&L SL — `docs/SESSION_REPORT_F8.md`).
- LLM review (F7, бык/медведь/судья, сравнение с оракулом).
- UI-кокпит B1–B9 (F11–F16): `tokens.css`/`components.css`/`shell.js`
  + B2 лента, B3 события графика, B4 портфель, B5 места, B6а зоны,
  B6б сигналы, B6в поток событий, B7 вкладки, B8 тосты, B9 статус-бар.
- Сетапы + бэктест + издержки (F3–F4): reversal/breakout, событийный
  бэктест без lookahead, модель издержек (пока assumption).
- Сигналы + Wilson + `verdict_log` (F5–F6): тиры A–D, интервалы,
  архив вердиктов с SHA-256 снимка.

## 2. Что НЕ работает (честный итог)
- H70 («70% WR») — ОТВЕРГНУТА (F9: 18/20 kill, 0 GO).
- Fallback (1 ATR / 3–4 ATR) — ОТВЕРГНУТА (F9b: 36/40 kill, 0 GO).
- Combined MT (F9+F9b): 60 гипотез, 0 отклонений после поправки
  Bonferroni/Holm/BH, min raw p 0.12288.
- Рабочая форма: НЕ ВЫБРАНА.
- Издержки: assumption (`costs_measured=false`, `costs_source=assumption`,
  F1 BLOCKED).

## 3. Что заблокировано
- F10 (forward) — F1 + положительный кандидат.
- F18 (release) — F10.
- F1 — пользователь (TwelveData key + MT5 M1 export).

## 4. Что готово к мержу (ждёт решения пользователя)
- Ветка `chore/ci-and-research`: CI, F1-скрипты (`import_mt5`,
  `validate_costs`), post-F9b research. Behind 4 / ahead 6 vs main
  (проверено `git rev-list --left-right --count main...chore/ci-and-research`).
  В эту сессию мерж НЕ делается; параллельный worktree не тронут.

## 5. Тесты сейчас
- `pytest -q`: 432 passed.
- `ruff check .`: clean.
- Node render-тесты: 10/10 OK.
- E5c (`pytest tests/test_hedge_zero_risk.py -q`): 17/17 passed.
- Routes: 5 passed; `git diff --check` clean; `ld_*`-ключи без изменений.

## 6. Что дальше
- Мерж `chore/ci-and-research` (после теста на main-состоянии).
- F1 unblock (пользователь): **как экспортировать MT5 M1 и заполнить costs —
  `docs/MT5_EXPORT_GUIDE.md`**; готовность проверяется командой
  `python scripts/check_f1_ready.py`. Ветка `chore/f1-unblock-guide`.
- F10 (только после F1 + положительный кандидат).
- F18 (только после F10).
