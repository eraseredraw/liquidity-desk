# AI confidence calibration — отчёт

Сгенерировано: 2027-01-02T11:13:29.137028+00:00
Минимальная выборка для вывода: n ≥ 30; меньшие ячейки помечены «предварительно (n<30)».

Методика: gross = `bias_return_pct` направленного вердикта на горизонте 1/3/5 завершённых provider daily бара; cost = round-trip из `core/costs.py` (spread+commission+swap×дни+slippage; assumption/measured по символу); net = gross − cost. Random baseline: случайное направление (accuracy 50%, ожидаемый gross 0) → net = −cost. Это описательная калибровка архива, стратегии и правила не менялись.

## Вывод

- **направленных graded-вердиктов AI: n=0 < 30 — недостаточно**
- **v2-вердиктов с confirmations: n=0 < 30 — недостаточно**
- **Честный вывод: данных мало (n<30) — по архиву нельзя утверждать, что результат растёт с conviction или числом подтверждений.**

## Источники

- `verdict_journal.json`: записей 100, ai_verdict 0, assistant_forecast 100
- `verdict_journal.20261225.1.json`: записей 620, ai_verdict 14, assistant_forecast 605
- `verdict_journal.20261225.2.json`: записей 621, ai_verdict 14, assistant_forecast 606
- `verdict_journal.20261225.3.json`: записей 621, ai_verdict 14, assistant_forecast 606
- `20261218T192254Z-verdict_journal.json`: записей 71, ai_verdict 11, assistant_forecast 59
- дубликаты записей между архивами дедуплицированы по (record_id, symbol, horizon); счётчики файлов — до дедупликации.

## Итоги

- уникальных записей ai_verdict: **14**
- направленных graded-вердиктов AI: **0**
- v2-вердиктов с confirmations: **0**
- abstention-слотов (wait/skip) graded: 213
- assistant_forecast graded: 1491 (уникальных записей: 410)

## По уровням conviction (все горизонты)

| conviction | n | accuracy % | mean gross % | mean cost % | mean net % | random net % | excess vs random % | статус |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | 0 | — | — | — | — | — | — | — |
| 2 | 0 | — | — | — | — | — | — | — |
| 3 | 0 | — | — | — | — | — | — | — |
| 4 | 0 | — | — | — | — | — | — | — |
| 5 | 0 | — | — | — | — | — | — | — |
| unknown | 0 | — | — | — | — | — | — | — |

## По числу подтверждений (prompt v2, все горизонты)

| confirmations | n | accuracy % | mean gross % | mean cost % | mean net % | random net % | excess vs random % | статус |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| 0 | 0 | — | — | — | — | — | — | — |
| 1 | 0 | — | — | — | — | — | — | — |
| 2 | 0 | — | — | — | — | — | — | — |
| 3 | 0 | — | — | — | — | — | — | — |
| 4+ | 0 | — | — | — | — | — | — | — |
| legacy | 0 | — | — | — | — | — | — | — |

`legacy` — записи v1 без списка подтверждений; они не участвуют в оценке роста результата по confirmations.

## По горизонтам

### Горизонт 1 daily бар(ов)

Направленных graded-слотов нет (n=0).

### Горизонт 3 daily бар(ов)

Направленных graded-слотов нет (n=0).

### Горизонт 5 daily бар(ов)

Направленных graded-слотов нет (n=0).

## Abstention-слоты (wait/skip/manual_review)

- горизонт 1: n=108, mean |move|=0.917%
- горизонт 3: n=62, mean |move|=1.875%
- горизонт 5: n=43, mean |move|=3.277%

## Assistant forecasts (детерминированный прогноз, не промт v2)

| conviction | n | accuracy % | mean gross % | mean cost % | mean net % | random net % | excess vs random % | статус |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | 0 | — | — | — | — | — | — | — |
| 2 | 11 | 18.2 | -0.596 | 0.021 | -0.617 | -0.021 | -0.596 | предварительно (n<30) |
| 3 | 1480 | 54.6 | 0.012 | 0.017 | -0.005 | -0.017 | 0.012 | n≥30 |
| 4 | 0 | — | — | — | — | — | — | — |
| 5 | 0 | — | — | — | — | — | — | — |
| unknown | 0 | — | — | — | — | — | — | — |

У assistant_forecast нет списка confirmations и v2-схемы; conviction выводится из детерминированного снимка. Строка приведена для контекста.

## Форвард-журнал signals_log.json

- `signals_log.json`: сигналов 79, с рассчитанным r 2 (предварительно, n<30)
- engine signals, not AI verdicts; no confirmation list; r semantics not re-verified here

## Ограничения

- Издержки по умолчанию — assumption (`config/costs.json`), не измерения; measured-флаг берётся из `core/costs.py`.
- Исходы — provider daily bars по UTC-датам; финальность и границы сессий источником не подтверждены.
- Выборка архива мала: выводы о росте результата с conviction/confirmations делаются только при n≥30 в каждой ячейке; иначе это гипотеза для накопления.
- Отчёт не является доказательством края и не меняет торговые правила.
