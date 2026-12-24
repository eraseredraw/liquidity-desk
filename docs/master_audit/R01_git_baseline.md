# REPORT 1 — GIT AND PROJECT BASELINE

**Дата аудита:** 2026-12-24 | **Режим:** READ-ONLY

## Git state (проверено командами, не по README)

| Параметр | Значение | Evidence |
|---|---|---|
| Branch | `main` | `git branch --show-current` |
| HEAD | `4707912d799506674da94d109a8c58dd33c8eb47` | `git rev-parse HEAD` |
| origin/main | `4707912d...` — **идентичен локальному** | `git ls-remote origin main` |
| Working tree | чистый (0 modified, 0 untracked) | `git status --short` |
| Remote branches | `main` (default, HEAD `4707912`), `master` (legacy, `1f6ec65`), tag `backup-pre-h1-20260819_2312` | `git ls-remote origin` |
| Python | 3.12 local; CI matrix — 3.13 | `.github/workflows/ci.yml` |

## Последние 10 коммитов (main)

```
4707912 docs: tradingview integration audit and feature matrix (read-only audit)
403a37d docs: refresh README to current verified state
c5525c7 feat(p0): gate snapshot-age, measured-costs schema, provider provenance envelope
ee7a633 docs: master system audit phase a-d reports
e220e11 feat: complete phase 1-3 paper core, strategy intelligence, research lab
5c4ea42 fix(windows): support verdict journal file locks
27ae738 fix(data): reject invalid provider candles
cd93f51 docs: prioritize trading intelligence research
d7c7681 Make buy/sell direction explicit in Telegram alerts
```

## Разрешение «загадки 226 commits»

GitHub-счётчик, который видели внешние проверки, относится к **legacy-ветке
`master`** (`1f6ec65`) — длинная история раннего проекта. Default branch `main`
был пере-основан (squash/пересоздание) до начала текущей фазы и содержит 7
коммитов: `d7c7681 → cd93f51 → 27ae738 → 5c4ea42 → e220e11 → ee7a633 →
c5525c7 → 403a37d → 4707912` (итого 8). Расхождение счётчиков — не признак
несинхронности: **local main == origin/main побайтово**.

## Верифицированные проверки в этой сессии

- `pytest --collect-only -q` → **611 tests collected** (README строка 182 теперь
  соответствует: «611 collected: 608 passed...»).
- `ruff check .` → **All checks passed**.
- CI: активен `ci.yml` (push/PR → main; Python 3.13, Node 20;
  `pytest -q -m "not slow" --ignore=tests/test_market_quotes_api.py`;
  Node render tests; offline config stub). `tests.yml` помечен DEPRECATED
  (2026-12-19), только `workflow_dispatch`.
- `.opencode/` содержит только `CHECKPOINT.md` (инструкции для агента —
  рабочая память сессий, не контракт проекта).

## Integrity verdict

Репозиторий синхронизирован, история чистая, незащищённой локальной работы нет,
`var/paper_state.json` (runtime пользователя) не затронут. База для аудита —
валидная.
