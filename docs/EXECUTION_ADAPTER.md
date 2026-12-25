# ExecutionAdapter — design-only interface (Phase F / S8)

**Статус: ТОЛЬКО ПРОЕКТ, НЕ РЕАЛИЗАЦИЯ.** В репозитории нет кода адаптера,
нет активации live-исполнения, нет брокерских ключей и сетевых вызовов
биржа/брокер. Paper-only остаётся единственным включённым режимом.
Любая будущая реализация — отдельный этап после явного одобрения владельца,
F1 (измеренные издержки), F9/F9b и проверки kill-switch/reconciliation.

## 1. Цель и границы

`ExecutionAdapter` — тонкая граница между **уже принятым решением** (сигнал +
Risk Engine + геометрия + размер) и **исполнителем** (сейчас
`paper_engine`, в будущем — demo/live venue). Адаптер не является источником
сигналов, не считает лоты/стопы/цели, не обходит Risk Engine и не меняет
лимиты риска.

```
signal/plan → Risk Engine (authoritative) → ExecutionAdapter.submit()
                                                  │
                         ┌────────────────────────┴────────────────────────┐
                  PaperAdapter                           LiveAdapter (future,
                  (existing paper_engine)                 NOT IMPLEMENTED)
```

### Не-цели (non-goals)

- никаких автоматических live-ордеров, плеча, маржи или подключения счёта;
- адаптер не принимает решения о входе/выходе и не изменяет `risk_pct`,
  `lots`, `stop`, `tp`, `entry`;
- не заменяет F9/F9b, holdout-гейты, measured-costs и карантин;
- не вводит «умное» усреднение, мартингейл, partial-fill эвристики без
  данных venue;
- не является реализацией venue-маржи/плеча: S3 в paper-контуре — только
  настроенное допущение (`margin_leverage`/`max_margin_pct`,
  `measured=false`), не спецификация брокера. Для live adapter нужны
  реальные venue-спеки и отдельное одобрение владельца; `risk_money` —
  риск-бюджет сделки, а не маржа площадки.

## 2. Контракт (концептуальные типы)

Типы ниже — проектные; при реализации это `TypedDict`/dataclass с явной
JSON-сериализацией и версией контракта.

### 2.1 `OrderIntent` (вход, неизменяемый)

| Поле | Тип | Смысл |
|---|---|---|
| `intent_version` | str | версия контракта, например `"1"` |
| `intent_id` | str | UUID/детерминированный id решения |
| `signal_id` | str \| None | id сигнала (traceability) |
| `setup_id` | str \| None | сетап для setup-level статистики |
| `execution_seq` | int \| None | номер исполнения в сетапе |
| `strategy`, `strategy_version` | str | стратегия и её версия |
| `symbol`, `side` | str | whitelist-символ, `buy`/`sell` |
| `order_type` | str | `market` / `limit` / `stop` |
| `entry`, `stop`, `tp` | float | геометрия из Risk Engine/сигнала |
| `lots` | float | размер, уже одобренный Risk Engine |
| `risk_pct`, `risk_money` | float | риск-бюджет (не маржа!) |
| `expires_at` | float \| None | epoch UTC; обязателен для limit/stop |
| `cost_model` | dict | снимок assumptions/scenarios + `measured` |
| `data_quality` | dict \| None | снимок integrity/quality на момент решения |
| `created_at` | str | ISO UTC |
| `idempotency_key` | str | ключ дедупликации submit |

Инварианты: `lots > 0`, геометрия валидна для стороны, `intent_id` не
переиспользуется для другой заявки, поля не мутируются после submit.

### 2.2 `ExecutionCapabilities` (read-only)

```text
capabilities() -> {
  "adapter": "paper" | "venue_name",
  "live": false,
  "order_types": ["market", "limit", "stop"],
  "partial_fills": bool,        # paper: false (OHLC честно не умеет)
  "cancel": bool,
  "modify": false,
  "reconcile": true,
  "asset_classes": [...],
  "contract_version": "1",
  "notes": [...]
}
```

### 2.3 Методы

| Метод | Мутация | Контракт |
|---|---|---|
| `capabilities()` | нет | заявляет поддержку; неподдерживаемый тип → отказ до отправки |
| `submit(intent, idempotency_key=None)` | да | один вызов = максимум одна заявка на venue; повтор с тем же ключом возвращает прежний результат, не дублирует |
| `cancel(order_id, reason)` | да | отмена только незаполненной части; терминальный статус неизменяем |
| `get(order_id)` | нет | чтение состояния из журнала/venue без выдумывания |
| `list_open()` | нет | открытые/pending заявки |
| `reconcile(venue_snapshot)` | да (журнал) | сверка с venue; расхождение → `DIVERGENT`, fail-closed, без автоматического «исправления» ордерами |
| `health()` | нет | доступность/задержка/последняя сверка; не влияет на Risk Engine |
| `events(since)` | нет | append-only события для аудита |

`modify`/`replace` в v1 отсутствуют осознанно: изменение цены/объёма
равносильно новой заявке и требует нового прохождения Risk Engine.

### 2.4 Состояния и результат

```text
OrderState = pending | submitted | acked | open | partially_filled
           | filled | cancelled | rejected | expired | unknown | divergent
```

Правила:
- `unknown` (таймаут/нет ответа venue) — **не** «отменён» и **не** повод
  повторять submit; только `get`/`reconcile` до выяснения. Повтор с новым
  ключом запрещён.
- `partially_filled` возможен только если venue реально сообщает fills;
  paper-адаптер его не эмулирует (`partial_fills=false`).
- `rejected`/`expired`/`cancelled` — терминальны, без «воскрешения».
- `exchange_order_id`/`venue_ts` хранятся отдельно от локального `intent_id`;
  связь many-to-one не допускается.
- Каждый fill содержит `price`, `qty`, `fee`, `fee_currency`, `venue_ts`,
  `source="venue_fill"`; никаких синтетических fill в live-адаптере.

## 3. Разделение ответственности

| Слой | Отвечает | Не делает |
|---|---|---|
| Signal layer | `signal_from_features`/setups → направление и геометрия | не отправляет ордера |
| Risk Engine (`risk_guard`, `sizing`, `trading_gates`) | вето, лимиты, лоты, риск | не знает venue |
| `ExecutionAdapter` | идемпотентная отправка, статус, cancel, reconcile, аудит | не считает риск и не меняет intent |
| Paper engine | детерминированная симуляция по закрытым H1 | не ходит в сеть |
| Live adapter (future) | реальные вызовы venue, сверка fills | не включается без arming/approval |

Адаптер получает **только** уже одобренный intent. Если `intent` не прошёл
`risk_guard`/`sizing`, `submit` обязан отказать (`precondition_failed`) и не
делать сетевых вызовов.

## 4. Идемпотентность, восстановление, сверка

1. `idempotency_key` = детерминированный ключ (`strategy:setup_id:execution_seq`
   или UUID решения), сохраняется в append-only журнале до отправки.
2. Crash recovery: после рестарта адаптер читает журнал, помечает
   незавершённые `submitted` как `unknown`, затем вызывает `reconcile`;
   повторная отправка возможна только с тем же ключом и только если venue
   подтвердил отсутствие заявки.
3. `reconcile` — обязательная операция перед `open`-статусом после простоя и
   по расписанию; результат: `matched` / `local_only` / `venue_only` /
   `divergent`. Любое расхождение блокирует новые submit до ручного
   разбора (`kill_switch`/`arming=false`), но не удаляет аудит.
4. Все времена — UTC ISO/epoch; расхождение часов venue фиксируется в
   событии, но не «исправляет» цену fill.
5. Секреты: только через environment/secret-store вне репозитория; никогда
   в логах, событиях, URL, git, `var/`; ключи не переиспользуются между
   средами; ротация и отзыв — процедурой владельца.

## 5. Kill-switch и arming

- `live` по умолчанию `false`; активация — только явный ручной флаг владельца
  + отдельный конфиг, не переменная в репозитории.
- Kill-switch останавливает новые submit, отменяет/не трогает уже открытые
  позиции без явного решения владельца, оставляет `get`/`reconcile`/аудит
  доступными. Срабатывание пишется в события и видно в `/api/health`.
- Никакой автоматический переход `paper → live` при «хорошей статистике»
  невозможен: нет кода активации, только отдельное одобрение.

## 6. Маппинг на текущий paper-контур (reference only)

Future `PaperExecutionAdapter` должен быть обёрткой над существующими
`paper_engine.place_order/cancel_order/mark_to_bars/close_order`, сохраняя
текущие честные ограничения:
- fill только по закрытым H1-барам, penetration buffer/slippage — assumption;
- `ambiguous_exit=true` при одновременном SL+TP;
- partial fills не эмулируются;
- `measured=false` для оценочных издержек/scenarios;
- setup_id/execution_seq и статистика S5 сохраняются.

`LiveExecutionAdapter` (в будущем) не может переиспользовать OHLC-допущения
как fill-факт: его истина — подтверждённые venue fills и сверка; при
отсутствии данных статус `unknown`, а не догадка.

## 7. Требования к будущей реализации (definition of done для этапа)

1. Контрактные тесты одного набора для paper/fake-venue адаптеров:
   idempotent submit, duplicate key, cancel pending/open, terminal
   immutability, unknown timeout без повтора, reconcile divergence,
   restart recovery, kill-switch, валидация intent, отсутствие сетевых
   вызовов при veto/предусловиях.
2. Fake venue с управляемыми задержками/реджектами/partial fills; никаких
   реальных ключей в CI.
3. Аудит append-only, без секретов; health-поля адаптера в `/api/health`
   аддитивно.
4. Явное одобрение владельца на demo/live этап, F1 measured costs,
   F9/F9b, отдельное решение по live-марже/плечу (paper-S3 assumption не
   является venue-спекой), проверенный kill-switch и reconciliation.
5. До выполнения этих условий любые упоминания `LiveExecutionAdapter` —
   только этот документ; кода активации нет и не добавляется.
