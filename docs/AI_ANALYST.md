# AI-аналитик v2: независимый разбор → проверка системы → фильтры → вердикт

Документ описывает промт v2 (`PROMPT_HEAD_V2` в `liquidity_desk/llm/verdict.py`),
валидатор `validate_structured_forecast`, хранение в архиве
(`liquidity_desk/core/verdict_log.py`), калибровку уверенности
(`liquidity_desk/llm/calibration.py`, отчёт [AI_CALIBRATION.md](AI_CALIBRATION.md))
и заполнение `config/system_rules.json`.

Коротко: модель больше не начинает с торговой системы. Сначала она независимо
разбирает рынок по срезу (шаг A), затем проверяет правила системы (шаг B), затем
контекстные фильтры (шаг C), и только потом даёт комбинированный вердикт с
измеримой уверенностью и списком подтверждений (шаг D). Все четыре шага — в одном
строгом JSON-ответе.

## 1. Схема ответа (schema_version = 2)

Корень:

```json
{
  "schema_version": 2,
  "market_read": "1–2 фразы о рынке целиком",
  "total_risk_note": "суммарный риск при текущей широте",
  "system_check_status": "OK | SYSTEM_RULES_NOT_SET",
  "system_rules_version": "строка или null",
  "symbols": { "<SYMBOL>": { "step_a_independent": {}, "step_b_system_check": {},
                              "step_c_filters": {}, "step_d_verdict": {} } }
}
```

`symbols` обязан точно совпадать с символами среза. Поля шагов:

### Шаг A — независимый рыночный разбор (до системы)

| Поле | Допустимые значения | Проверка |
|---|---|---|
| `htf_bias` | `bullish` / `bearish` / `mixed` / `unknown` | enum; не противоречит `independent_direction` |
| `structure` | `uptrend` / `downtrend` / `range` / `transition` / `unknown` | enum |
| `independent_direction` | `long` / `short` / `none` | enum; при `long` `up_pct >= down_pct`, при `short` `down_pct >= up_pct` |
| `volatility` | `{"atr_h1": <из среза или null>, "assessment": "low"\|"normal"\|"high"\|"unknown"}` | `atr_h1` равен `atr_h1` среза (или null, если его нет) |
| `session` | `{"utc_hour": 0..23, "session": "<из среза>", "kill_zone": bool, "kill_zone_name": ...}` | `utc_hour`, `session`, `kill_zone` совпадают со срезом |
| `key_levels` | до 6 объектов `{"level", "basis", "role"}`; `role`: `support`/`resistance`/`target`/`invalidation`/`liquidity` | каждая пара `(basis, level)` точно из `candidate_reversal_levels` среза |
| `scenario_probabilities` | `{"up_pct", "down_pct", "sideways_pct"}` — целые 0..100, сумма 100; `null` при невалидной цене | см. определение ниже |
| `reversal_zones` | опционально, до 3 зон как в v1 | точный уровень/базис из среза, `direction_after_touch` up/down, вероятность 0..100, непустой `condition` |
| `risks` | непустой массив строк | — |
| `data_trust`, `invalidates` | непустые строки | — |

В шаге A запрещены ссылки на торговую систему и её правила.

**Определение сценариев (единое для промта и грейдера).** Горизонт — 3 завершённых
provider daily бара, `N = 72` часа. В `core/verdict_log.py` это `SCENARIO_DEFINITION`,
`scenario_sigma()`, `scenario_band()`, `scenario_criterion_text()`; промт подставляет
ту же строку, поэтому модель и грейдер не могут разойтись:

```
Δ = close(горизонт) − price(снимок); N = число часов горизонта;
sigma = ATR(H1)*sqrt(N)/2; полоса sideways = ATR(H1)*sqrt(N)/2*0.5;
up: Δ > +полоса; down: Δ < -полоса; sideways: |Δ| ≤ полоса
```

При невалидной/отсутствующей цене: `scenario_probabilities=null`, `key_levels=[]`,
`independent_direction="none"`, итог `SKIP`, `direction="none"`, `confidence=1`,
`confirmations=[]`.

### Шаг B — проверка торговой системы

`step_b_system_check`:

- `status`: `OK` или `SYSTEM_RULES_NOT_SET`; равен корневому `system_check_status`.
- `checks`: при `OK` — по одной записи на каждое правило из
  `config/system_rules.json`: `rule_id`, `rule_text` (дословная цитата поля `rule`),
  `result` (`pass`/`fail`), `evidence`. Все правила обязательны, дубли `rule_id`
  запрещены. При `SYSTEM_RULES_NOT_SET` — `checks=[]`.
- `system_signal`: `long` / `short` / `none` / `unknown`. При любом `fail` обязательно
  `none`; при `SYSTEM_RULES_NOT_SET` обязательно `unknown`.

AI не имеет права создать сигнал, если правило не выполнено: `EXECUTE` запрещён при
`SYSTEM_RULES_NOT_SET`, любом `fail` или неполном наборе проверок. Модель только
показывает несоответствие.

### Шаг C — контекстные фильтры

Четыре фильтра: `news`, `liquidity_session`, `macro_regime`,
`correlation_open_positions`. Каждый: `{"status": "OK|WARN|BLOCK|NO_DATA", "reason": "..."}`.

- `news`: high-impact события календаря в окне −15…+120 минут для валют инструмента
  (из `calendar_120m` среза). Есть событие → `WARN`/`BLOCK`; нет события → не `BLOCK`;
  календарь недоступен → `NO_DATA`.
- `liquidity_session`: сессия/kill-zone и близость к пулам ликвидности из среза.
- `macro_regime`: макро-режим из `context.macro`; если данных нет — только `NO_DATA`.
- `correlation_open_positions`: корреляции с открытыми позициями из
  `context.open_positions`; если позиций нет — `OK` или `NO_DATA`; если позиции есть,
  но корреляции не посчитаны — `NO_DATA`.

Фильтры могут вето (`BLOCK` запрещает `EXECUTE`), но не могут создать сигнал.

### Шаг D — комбинированный вердикт

`step_d_verdict`:

- `verdict`: `EXECUTE` / `SKIP` / `WAIT` / `MANUAL_REVIEW`.
- `direction`: `long` / `short` / `none` (для `EXECUTE` — только long/short).
- `confidence`: целое 1..5 (якоря ниже).
- `confidence_anchors`: непустой массив строк — какие якоря сработали.
- `confirmations`: массив `{"source": "market|system|filter", "name": "...", "detail": "..."}`.
- `divergence`: `{"present": bool, "independent_side": ..., "system_side": ..., "note": "..."}`.
- `reason`, `plan`: непустые строки. Если в срезе `cost_context.status="OK"`, в `plan`
  указываются cost-adjusted R и breakeven WR из `cost_context` (см. §5).

**Расхождение A и B.** Если `independent_direction` и `system_signal` оба направленные
(long/short) и различны, `divergence.present=true`, вердикт обязан быть `WAIT` или
`MANUAL_REVIEW`, а `note` показывает обе стороны. Валидатор вычисляет расхождение сам
и отвергает несовпадающий `divergence.present` или `EXECUTE` при расхождении.

## 2. Уверенность (confidence 1–5)

Уверенность не декоративная: она привязана к числу и весу уникальных подтверждений.

- Вес подтверждения по источнику: `market=1`, `system=2`, `filter=1`.
- **Double-count guard**: одно и то же подтверждение (одинаковое `name`, без учёта
  регистра/пробелов) нельзя указать дважды, даже из разных источников — валидатор
  отвергает дубль.
- `system`-подтверждение допустимо только при `pass` хотя бы одного правила;
  `filter`-подтверждение — только при статусе `OK` хотя бы одного фильтра.

Якоря:

| confidence | Требования |
|---:|---|
| 1 | подтверждений нет или они противоречат; направление не подтверждено |
| 2 | 1 подтверждение или только рыночный разбор без системы; есть оговорки к данным |
| 3 | ≥2 уникальных подтверждения, суммарный вес ≥2; A и B согласны по направлению; нет `BLOCK`; **минимальный уровень для `EXECUTE`** |
| 4 | ≥3 подтверждения, ≥2 источника, вес ≥4; все правила системы `pass`; фильтры без `WARN`/`BLOCK` |
| 5 | ≥4 подтверждения, все 3 источника (`market`+`system`+`filter`), вес ≥5; все фильтры `OK`; все правила `pass`; нет расхождений; в срезе нет `data_quality` issues |

Валидатор проверяет якоря для `EXECUTE`: `confidence >= 3` требует ≥2 уникальных
подтверждений и вес ≥2; `>= 4` — ≥3 подтверждения, ≥2 источника, вес ≥4, без WARN/BLOCK;
`5` — ≥4 подтверждения, все 3 источника, вес ≥5, все фильтры `OK`, нет data_quality
issues. Для `SKIP`/`WAIT`/`MANUAL_REVIEW` уверенность выражает уверенность в
воздержании и не обязана опираться на подтверждения направления.

Полный список запретов для `EXECUTE`: `SYSTEM_RULES_NOT_SET`, любой `fail` правила,
`BLOCK` фильтра, расхождение A/B, `confidence < 3`, несовпадение
`independent_direction = system_signal = direction`, отсутствие валидной цены.

## 3. Как заполнить `config/system_rules.json`

Формат «правило → условие → проверка»:

```json
{
  "version": "2027-01-02-1",
  "rules": [
    {
      "id": "direction_matches_d1_h4",
      "tier": 1,
      "rule": "Вход только по направлению, в котором совпадают тренды D1 и H4.",
      "condition": "direction = long, если trends.d1 и trends.h4 оба bullish; direction = short, если оба bearish; иначе сигнала нет.",
      "check": "Сверить trends.d1 и trends.h4 в срезе символа; при совпадении bullish/bearish правило pass, иначе fail."
    }
  ]
}
```

- `id` — уникальный идентификатор правила;
- `rule` — текст правила; модель обязана процитировать его в `rule_text` **дословно**
  (валидатор сравнивает строку с конфигом);
- `condition` — условие, при котором правило выполнено;
- `check` — как проверить по полям среза;
- `tier` — необязательная метка (в проверке не участвует).

Шаблон с примерами — `config/system_rules.example.json`. Рабочий файл
`config/system_rules.json` в репозиторий не коммитится (это правила пользователя).
Пока файла нет, нет валидных правил (`id`, `rule`, `condition`, `check`) или JSON
битый: `load_system_rules()` возвращает `SYSTEM_RULES_NOT_SET`, шаг B пропускается
(`checks=[]`, `system_signal="unknown"`), а `EXECUTE` запрещён. Это fail-closed.

## 4. Срез и контекст

`market_snapshot(thesis)` (v2) добавляет к прежнему срезу:

- `context.session` и `session` у символа: `utc_hour`, `session`, `kill_zone`,
  `kill_zone_name` по `core/sessions.py` на момент `thesis.generated`;
- `context.calendar` / `calendar_120m`: high-impact события из
  `var/calendar_cache.json` в окне −15…+120 минут по валютам символа; если кэша нет
  или он старше 3600 с — `NO_DATA` (fail-closed);
- `context.macro`: `var/macro_context.json` или `thesis.crypto_context`; иначе `NO_DATA`;
- `context.open_positions`: позиции из `var/positions.json`; при наличии пытается
  посчитать корреляции по кэшу `desk/context.py` (без сети); иначе
  `NO_OPEN_POSITIONS`/`NO_DATA`;
- `cost_context` у символа: round-trip cost в % и в R, `cost_adjusted_r` и
  `breakeven_wr_pct` из `core/costs.py` (дни = 3) при наличии `entry/sl/tp`.

## 5. План и издержки

Если в срезе есть `entry`, `sl`, `tp`, `cost_context` содержит:

- `round_trip_pct`, `cost_r` — издержки по `core/costs.py` (assumption/measured по
  символу, `measured` и `source` сохраняются);
- `gross_r = |tp-entry| / |entry-sl|`;
- `cost_adjusted_r = gross_r − cost_r`;
- `breakeven_wr_pct = 100 * (1 + cost_r) / (1 + gross_r)` — безубыточный winrate с
  учётом издержек.

Промт требует указывать эти цифры в `plan`, не выдумывая свои. Это не меняет
стратегии и не создаёт сигнал.

## 6. Архив, грейдинг и совместимость

- `PROMPT_HEAD` (v1) оставлен как историческая константа; `PROMPT_HEAD_V2` —
  отдельная константа. `prompt_version()` хэширует `ai-analyst-v2` + `PROMPT_HEAD_V2`
  + `FEEDBACK_PROMPT_HEAD` + `RULES_VERSION` + версию правил системы. Старые записи
  архива остаются читаемыми; `validate_structured_forecast` валидирует v1-ответы по
  старой схеме, а v2 — по новой (`schema_version=2`).
- `record_ai` для v2 сохраняет прежние канонические поля (`ai_verdict`, `ai_conviction`,
  `scenario_probabilities`, `reversal_zones`, `ai_reason`, ...) и добавляет
  `schema_version`, `combined_verdict`, `confidence`, `confidence_anchors`,
  `confirmations`, `confirmation_count`, `confirmation_weight`,
  `confirmation_sources`, `system_check_status`, `system_checks`, `system_signal`,
  `filters`, `divergence`, `independent_analysis`.
- Сценарий v2-записи грейдится на горизонте 3 daily бара (`N=72` часа) той же
  функцией `_grade_scenario` и тем же определением полосы, что в промте. Записи v1
  не перегрейдиваются по новому определению.
- Кэш вердикта инвалидируется при смене `prompt_version()` (включая версию правил
  системы) или `schema_version`; stale-кэш v1 наружу не отдаётся.

## 7. Калибровка уверенности

Скрипт: `python -m liquidity_desk.llm.calibration --journal <файл> [--journal ...]
[--signals-log var/signals_log.json] [--out docs/AI_CALIBRATION.md]`.

Он читает архивы вердиктов (`var/verdict_journal*.json`, `var/backups/*`), дедуплицирует
записи по `(record_id, symbol, horizon)` и считает по уровням `conviction` и по числу
подтверждений (`0,1,2,3,4+`, отдельно `legacy` без confirmations):

- `gross` = `bias_return_pct` направленного вердикта на горизонте 1/3/5 daily бара;
- `cost` = round-trip из `core/costs.py` (spread+commission+swap×дни+slippage);
- `net = gross − cost`;
- random baseline: случайное направление (accuracy 50%, ожидаемый gross 0) → `net = −cost`;
- `excess vs random = mean net − random net`;
- ячейки с `n < 30` помечаются «предварительно (n<30)»; вывод о росте результата с
  conviction/confirmations делается только при n≥30.

Фактический прогон на архиве пользователя (2027-01-02, отчёт
[AI_CALIBRATION.md](AI_CALIBRATION.md)): уникальных записей `ai_verdict` — 14,
направленных graded-вердиктов AI — **0** (все 213 graded-слотов — `wait`/`skip`,
`direction_correct=null`), v2-записей с confirmations — **0**. Вывод честный:
**данных n<30 недостаточно**, чтобы утверждать, что результат растёт с conviction или
числом подтверждений. Для контекста: детерминированный `assistant_forecast` (не промт v2)
имеет 1480 graded-слотов с conviction 3 (accuracy 54.6%, gross +0.012%, cost 0.017%,
net −0.005%, random −0.017%) и 11 слотов с conviction 2 (предварительно); это не
калибровка AI-уверенности. Форвард-журнал `signals_log.json`: 79 сигналов, 2 с
рассчитанным `r` — предварительно, не AI-вердикты.

## 8. Ограничения и предложения

- Калибровка на архиве пока пустая по направленным AI-вызовам: v1-промт почти всегда
  давал `wait`/`skip`. Нужно накопить n≥30 направленных v2-вердиктов с confirmations.
- Издержки в отчёте — assumption (`config/costs.json`), пока нет измеренных данных;
  measured-флаги сохраняются.
- Макро-данные и корреляции доступны только при наличии кэшей
  (`var/macro_context.json`, `desk_cache`); иначе фильтры честно `NO_DATA`.
- Вне скоупа этой ветки (предложения по HOME-53 §6.1): persistent cooldown/dedup
  алертов, portfolio heat и дневные/недельные circuit breakers, детерминированное
  fail-closed вето по календарю в торговом цикле (сейчас оно уже есть в `econ_calendar`
  с окном 30 мин, а в промте v2 — 120 мин как контекстный фильтр), перепроверка
  семантики `r` в `signals_log.json` (net/cost).
