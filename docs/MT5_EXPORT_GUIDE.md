# MT5 M1 export → measured costs (F1 unblock guide)

Статус: **F1 BLOCKED**. Нужны две вещи от пользователя: реальный ключ
TwelveData и MT5 M1 export. Этот документ — только инструкция: он **не**
меняет `config/costs.json`, торговую логику и пороги. Работать можно с телефона:
шаги MT5 делаются на ПК, остальное — команды в терминале.

## 1. Что экспортировать

Точный список из `config/sentinel_config.json` (`symbols`):

| Символ | Гейт в sentinel |
|--------|-----------------|
| XAUUSD | `observe_all` (holdout failed) |
| GBPUSD | `observe_all` (holdout failed) |
| EURUSD | `observe_all` (holdout failed) |
| GBPJPY | `enabled: true` (holdout passed) |
| DAX    | `observe_all` (holdout failed) |

Это **пять** символов. `EURJPY` и `BTCUSD` есть в `config/costs.json`, но в
sentinel-universe не входят — их можно экспортировать дополнительно, они не
являются обязательными для F1. Используйте **точные имена брокера** в MT5
(например, DAX может называться `#DAX` или `DE40Cash`, XAUUSD — `XAUUSDm`):
имя файла должно совпадать с символом в `config/costs.json`.

Период: **≥ 6 месяцев M1 без пропусков** (§11 контракта F1; см. также
`docs/COSTS.md`: «>=6 мес M1 / тики — НЕТ ДАННЫХ»). Ориентир по объёму:
FX 24/5 ≈ 26 недель × 5 дней × 1440 ≈ **187 000 баров** на символ;
BTC 24/7 ≈ 260 000. Weekend-пустоты у FX нормальны, внутренние пропуски в
торговые дни — нет.

## 2. Формат экспорта MT5

Колонки ровно в этом порядке (Tab-разделитель):

```
DATE\tTIME\tOPEN\tHIGH\tLOW\tCLOSE\tTICKVOL\tVOL\tSPREAD
```

Пример строки:

```
2026.06.03\t14:05:00\t1.08421\t1.08438\t1.08419\t1.08435\t127\t0\t15
```

- `SPREAD` — в **пoints MT5** (не в долях цены, не в пипсах). Это данные, не сигнал.
- Парсер принимает TSV/CSV/«;», заголовок `<DATE>...` или `DATE`, даты
  `YYYY.MM.DD`, `YYYY-MM-DD`, `DD.MM.YYYY`, время `HH:MM[:SS]`, а также
  объединённую колонку `DATE TIME`.
- Минимально достаточно 6 колонок; отсутствующие `VOL`/`SPREAD` дают 0/None,
  но для измеренных издержек `SPREAD` обязателен.

## 3. Как экспортировать в MT5

1. Открыть терминал MT5 (демо-счёт достаточно).
2. `Tools → History Center` (Инструменты → Центр истории).
3. Во вкладке экспорта выбрать символ → таймфрейм **M1** → период
   (.start ≥ 6 мес назад, end = сегодня) → **Export…** → CSV.
4. Повторить для каждого из пяти символов.
5. Проверить в файле: есть заголовок, даты идут по возрастанию, колонка
   `SPREAD` заполнена, число строк ≈ ожидаемому.

Если в History Center нет M1, сначала в `Tools → Symbols → Bars` выбрать
символ и нажать **Request** / обновить историю, затем повторить экспорт.

## 4. Куда положить

```
data/mt5/<symbol>_M1.csv
```

Например: `data/mt5/GBPJPY_M1.csv`, `data/mt5/XAUUSD_M1.csv`.
Каталог `data/` добавлен в `.gitignore` — экспорты **не коммитятся**.

## 5. Как запустить

Из корня репозитория:

```bash
python -m liquidity_desk.data.import_mt5 data/mt5/GBPJPY_M1.csv
python -m liquidity_desk.data.validate_costs config/costs.json
python scripts/check_f1_ready.py
```

`import_mt5` печатает `bars`, `first`, `last` и `spread` со статистикой
`avg / median / p95 / max / count` (в points MT5). `p95` — nearest-rank.

## 6. Как заполнить `config/costs.json`

Только после реального экспорта. Текущий файл — `assumption`, его нельзя
помечать как measured «по оценке».

Схема (все три поля обязательны и в `defaults`, и в каждой записи `symbols`):

```json
{
  "_meta": {
    "source": "mt5-demo-2026-12-19",
    "measured": true,
    "date": "2026-12-19",
    "note": "измерено по MT5 M1 export, 6 мес, спред p95"
  },
  "defaults": {
    "spread_pct": 0.00014,
    "commission_pct": 0.00005,
    "swap_pct_per_day": 0.00002
  },
  "symbols": {
    "GBPJPY": {"spread_pct": 0.00015, "commission_pct": 0.00005, "swap_pct_per_day": 0.00002}
  }
}
```

Правила:

- `_meta.measured` = `true`; `_meta.source` — непустая строка, **не** `assumption`.
- `spread_pct` > 0; `commission_pct` ≥ 0; `swap_pct_per_day` ≥ 0; все числа конечные.
- Перевод points → доля цены: `spread_pct ≈ p95(spread_points) × 10^(-digits) / mid_price`,
  где `digits` — число знаков символа в MT5 (FX: 5, JPY: 3, XAUUSD: 2, уточнить
  в specs символа). Пример: EURUSD, 15 points, digits 5 → 0.00015 цены;
  при цене 1.085 → `0.000138`. Для консервативности берите p95, а не avg.
- `commission_pct` — из контракта брокера, **round-trip** (открытие+закрытие),
  не из M1 CSV. `swap_pct_per_day` — из таблицы свопов брокера.
- Модель издержек и пороги **не менять**: `total = spread + commission + swap×days + slippage`,
  `cost_r = cost_price / |entry-stop|`, GO считается только по `net_r`
  (`docs/COSTS.md`). `slippage_pct` — опциональное поле (по умолчанию 0.0,
  assumption-числа не меняются); для measured-файла берите его из
  контракта/исполнения брокера.

### 6.1. Конвертер «экспорт → measured JSON с provenance»

Вместо ручного заполнения `config/costs.json` используйте конвертер:

```bash
python -m liquidity_desk.data.build_measured_costs \
  --mt5-dir data/mt5 \
  --spec data/mt5/broker_spec.json \
  --out data/measured_costs.json
LD_MEASURED_COSTS=$PWD/data/measured_costs.json python scripts/check_f1_ready.py
```

`data/mt5/broker_spec.json` (не коммитится, лежит в `data/`):

```json
{
  "_meta": {"source": "mt5-demo-2026-12-31", "date": "2026-12-31", "broker": "..."},
  "symbols": {
    "EURUSD": {"digits": 5, "commission_pct": 0.00005,
               "swap_pct_per_day": 0.00002, "slippage_pct": 0.00002},
    "XAUUSD": {"digits": 2, "commission_pct": 0.0, "swap_pct_per_day": 0.00003,
               "slippage_pct": 0.00001, "export_file": "XAUUSDm_M1.csv"}
  }
}
```

Что делает конвертер:

- парсит `<SYMBOL>_M1.csv/.tsv/.txt` через `import_mt5.parse_mt5_csv`;
- считает `spread_pct` как p95 (nearest-rank) от
  `spread_points × 10^-digits / close` по каждому бару;
- требует SPREAD во всех строках, строго возрастающие метки времени и
  покрытие ≥ 180 дней (настраивается `--min-days`);
- пишет provenance-конверт: sha256 экспортов и spec, rows/first/last/span,
  spread points stats, метод расчёта, per-symbol источники полей;
- `measured=true` ставится только если все символы спецификации прошли
  проверки; при любой ошибке файл **не пишется** (громкий отказ).

## 7. Чеклист «F1 готов» — 7 пунктов

1. [ ] Реальный `twelvedata_key` в `config/data_source.json` (не `YOUR_...`);
       файл остаётся gitignored, в git не попадает.
2. [ ] M1 export ≥ 6 мес для всех пяти символов sentinel
       (XAUUSD, GBPUSD, EURUSD, GBPJPY, DAX) лежит в `data/mt5/*.csv`.
3. [ ] `import_mt5` на каждом файле: бары есть, `spread.count > 0`, даты
       покрывают ≥ 6 мес,first/last не пустые.
4. [ ] `config/costs.json` заполнен: `measured=true`, `source != assumption`,
       spread/commission/swap есть и в `defaults`, и по каждому символу.
5. [ ] `validate_costs config/costs.json` → exit 0 и
       `python scripts/check_f1_ready.py` → все пункты OK.
6. [ ] Пересчёт бэктестов F4/F9/F9b на измеренных издержках по протоколу
       верификации; отчёты обновлены, `net_r` считается с реальными costs.
7. [ ] Полный прогон зелёный (`pytest -q`, `ruff check .`, node `tests/*.mjs`,
       `pytest tests/test_hedge_zero_risk.py -q`) + review перед запуском F10.

## 8. Чего НЕ делать

- Не выдумывать спреды/комиссии и не ставить `measured=true` без экспорта.
- Не коммитить `config/data_source.json`, `data/mt5/`, кэши и секреты.
- Не менять C2-логику, E5c, UI, формулы издержек и пороги GO/kill.
- Не запускать F10/F18 до положительного кандидата на measured costs.

Ссылки: `docs/STATE_SNAPSHOT.md`, `docs/COSTS.md`, `docs/CHECKLIST.md` (F1),
`liquidity_desk/data/import_mt5.py`, `liquidity_desk/data/validate_costs.py`,
`scripts/check_f1_ready.py`.
