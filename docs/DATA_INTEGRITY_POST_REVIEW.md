# Market Data Integrity Layer — Post-Implementation Verification

**DST & Regression Review** · HEAD (pre-review): `250e2a6` · baseline: `4e7c843` · дата: 2026-12-24

Задание: закрыть два вопроса до accept задачи — (1) корректность FX-календаря при DST,
(2) происхождение единственного failed-теста.

---

## 1. FX DST findings — баг подтверждён и исправлен

Исходная реализация (`250e2a6`) использовала **фиксированную границу Fri 22:00 UTC**:

```python
"forex": {"fri_close_hour": 22, "sun_open_hour": 22}
```

FX-сессия привязана к **NY 17:00 local**, а не к фиксированному UTC. Следствие —
UTC-граница сдвигается с US DST:

| Период | NY close | Эквивалент в UTC |
|---|---|---|
| EST (≈ ноя–мар, ~4 мес) | Fri 17:00 EST | **Fri 22:00 UTC** |
| EDT (≈ мар–ноя, ~8 мес) | Fri 17:00 EDT | **Fri 21:00 UTC** |

Эмпирическая проверка исходного кода (offline, `_slot_closed`):

| Слот (EDT-период) | Реальный рынок | Исходный код | Эффект |
|---|---|---|---|
| Fri 21:00 UTC | закрыт (17:00 EDT) | «ожидается» | **false-positive gap каждую летнюю пятницу** |
| Sun 21:00 UTC | открыт (17:00 EDT) | «закрыт» | false-negative (первый реальный бар недели пропускался) |

Это не косметика: `policy="reject"` → `gap_count > 0` → hard reject
(`providers.py:550-553`). В EDT-период (~8 месяцев в году) paper settlement
H1-FX-данных отвергался бы **каждый недельный цикл** по ложному gap-флагу.

**Исправление** (`liquidity_desk/data/providers.py`): якорь сессии переведён на
`ZoneInfo("America/New_York")`:

- `SESSION_CLOSURE_ET`: forex — закрытие Fri 17:00 ET … Sun 17:00 ET;
  metal — Fri 17:00 ET … Sun 18:00 ET (CME reopen на час позже);
- `_slot_closed` переводит каждый UTC-слот в NY local и сравнивает с границей
  (кортежи `(hour, minute)` — корректно и для 30m-слотов с `:30`);
- `SESSION_CLOSURE_UTC` удалён (все ссылки внутренние, внешних зависимостей нет).

### Почему NY-якорь безопасен для наших провайдеров

Вся fetch-цепочка — `twelvedata`, `finnhub`, `yahoo`, `kraken` — отдаёт
**unix-epoch**, т.е. истинные UTC-инстанты без fixed-offset server time.
MT5 (fixed-offset server time, опциональный external research data) в цепочке
**не участвует**; его конвенция потребовала бы отдельного маппинга при
будущей интеграции (зафиксировано в комментарии кода).

### Недели несовпадения US/EU DST

US переключается 2-е воскресенье марта / 1-е ноября; EU — последнее воскресенье
марта / октября. В окна рассинхрона (март ~2 недели, октябрь–ноябрь ~1 неделя)
европейское время **не влияет**: FX закрывается по NY 17:00. NY-якорь через
`zoneinfo` обрабатывает это автоматически — никакого европейского календаря
не вводилось.

## 2. Calendar implementation assessment

После фикса:

- **Winter (EST)**: поведение идентично исходному (17:00 EST = 22:00 UTC);
  все прежние тесты календаря зелёные без правок логики.
- **Summer (EDT)**: Fri 20:00 UTC — последний ожидаемый слот, Fri 21:00 —
  закрытие (не gap), Sun 21:00 UTC — первый ожидаемый слот недели.
- **US DST переходы**: весна (2023-03-10 EST → 2023-03-17 EDT) и осень
  (2023-11-03 EDT → 2023-11-10 EST) — граница следует за NY.
- **Расхождение US/EU**: 2023-03-24 (US EDT, EU CET) и 2023-10-27 (EU CET,
  US EDT) — закрытие Fri 21:00 UTC по NY, детекция не ослаблена.
- **Metal**: reopen Sun 18:00 ET = 23:00 UTC (EST) / 22:00 UTC (EDT).
- Detection **не ослаблена**: слоты в закрытии исключаются из ожидаемых,
  все слоты открытой сессии по-прежнему проверяются.

## 3. Added tests

8 новых детерминированных offline-тестов в `tests/test_data_integrity.py`:

| Тест | Покрывает |
|---|---|
| `test_fx_edt_summer_friday_close_and_sunday_open` | летняя граница Fri close + Sun reopen, точный missing-слот Sun 21:00 |
| `test_fx_edt_summer_full_weekend_no_false_gap` | летний weekend без ложных gap (регрессия на найденный баг) |
| `test_fx_us_dst_spring_transition_week` | переход US на EDT (март) |
| `test_fx_us_dst_fall_transition_week` | переход US на EST (ноябрь) |
| `test_fx_us_and_eu_dst_differ_ny_anchor_wins` | недели несовпадения US/EU DST |
| `test_fx_sunday_open_boundary_tracks_dst` | Sunday open: 22:00/21:00 UTC по сезону |
| `test_fx_friday_close_boundary_tracks_dst` | Friday close: 22:00/21:00 UTC по сезону |
| `test_metal_weekend_reopen_tracks_dst` | metal reopen 18:00 ET по сезонам |

Комментарий существующего EST-теста (`test_fx_weekend_is_not_missing_and_boundary_slot_is`)
уточнён; сама логика теста не менялась.

## 4. Previous-baseline regression comparison

Метод: изолированный `git worktree` на `4e7c843` во временном каталоге
(рабочее дерево и история основного репо не тронуты), полный `pytest -q`.

| | 4e7c843 (worktree) | 4e7c843 (worktree + тёплый кэш) | 250e2a6 (main repo) | после фикса |
|---|---|---|---|---|
| passed | 607 | **608** | 627 | **635** |
| skipped | 2 | 2 | 2 | 2 |
| failed | 2 | **1** | 1 | 1 |

Ключевая находка сравнения: в свежем worktree на baseline падало **два** теста,
а не один:

1. `tests/test_ui_shell.py::test_asset_routes_serve_f11_files` — **pre-existing,
   подтверждено на `4e7c843`**. Причина: `core.autocrlf=true` → файлы на диске
   содержат CRLF (проверено байтово: 795 CRLF / 795 LF в `components.css`),
   текстовый read конвертирует в `\n`, а served body отдаёт сырые `\r\n` →
   byte-compare падает. Чисто Windows-environment артефакт чекаута.
2. `tests/test_market_quotes_api.py::test_quotes_endpoint_returns_live_bar_price`
   — **артефакт изоляции, не регрессия**. Тест читает `market_quotes()` →
   `_candles_peek` → дисковый кэш `var/cache/candles` (`webui.py:180`,
   untracked runtime data). В свежем worktree кэш пуст → строки
   `{"status": "loading"}` → KeyError `'price'`. После посева кэша из основного
   репо тест на `4e7c843` **проходит**.

Вывод: **единственный genuine failure (CRLF) существовал на `4e7c843` до
коммита `250e2a6`; integrity layer регрессий не внёс.**

## 5. Full test results (после фикса)

| Проверка | Результат |
|---|---|
| `pytest tests/test_data_integrity.py` | **27 passed** (18→26 + переехавший счёт; все календарные/DST) |
| Полный `pytest -q` | **635 passed, 2 skipped, 1 failed** (известный CRLF/LF UI — pre-existing, см. раздел 4; было 627 → +8 новых тестов) |
| `ruff check .` | **All checks passed** |
| Node render tests | **12/12 OK** |
| Diff | только `providers.py` (+40/−16) и `tests/test_data_integrity.py` (+127); `trading/` не тронут, пользовательские данные не тронуты |

## 6. Remaining limitations

1. **Metals daily maintenance hour — устранено 2026-12-29 (`186d009`)**:
   CME-металлы имеют ежедневный перерыв 17:00–18:00 ET (пн–чт). Проверка кэша
   Yahoo XAUUSD H1 (GC=F proxy) подтвердила отсутствие всех 32 слотов Mon–Thu
   17:00 ET за 8 недель при целом остальном cadence; правило добавлено в
   `_slot_closed` только для `metal` с NY/DST-якорем. Ложные gap'и устранены,
   реальные пропуски и праздничные закрытия по-прежнему флажатся; forex-слот
   17:00 ET остаётся торговым и не маскируется.
2. **Index-сессия по-прежнему окно 06–18 UTC без holiday-календаря**
   (без изменений, документировано в исходном отчёте).
3. **Provider timestamp conventions** — подтверждены для fetch-цепочки
   (unix-epoch) по коду; live connectivity остаётся UNVERIFIED (offline-аудит).
   Эмпирическая сверка границы Fri-close с реальными данными провайдеров —
   при первом сетевом прогоне.
4. **MT5** (fixed-offset server time) не входит в fetch-цепочку; при будущей
   интеграции потребуется собственный маппинг календаря.

## 7. Final acceptance verdict

**ACCEPT с исправлением** (зафиксировано коммитом):

- FX-календарь на `250e2a6` содержал реальный DST-баг: false-positive gap на
  летней Friday-закрытии + false-negative на летнем Sunday-открытии, с
  функциональным последствием для paper reject-политики ~8 месяцев в году.
- Исправлен NY-якорем через `zoneinfo` (без новых зависимостей: `tzdata` — уже
  транзитивная зависимость pandas). Detection не ослаблена.
- 8 новых детерминированных DST-тестов; полный pytest 635/2/1, ruff clean,
  Node 12/12.
- Единственный failed-тест — pre-existing Windows CRLF/LF environment-артефакт,
  верифицирован на baseline `4e7c843` изолированным worktree; регрессий от
  integrity layer нет.
- Не тронуто: strategy logic, Risk Engine, F9/F9b, paper engine, historical
  validation, `var/paper_state.json`, исторические отчёты.
