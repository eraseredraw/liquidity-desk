# Реестр заранее объявленных гипотез

50 гипотез в `hypotheses/<id>.json`, зарегистрированных **2027-01-01** до первого
прогона движка. Это единый вход конвейера «Гипотезы»: реестр → детерминированный
бэктест с издержками → гейты (OOS, bootstrap CI, BH-FDR по всему реестру, DSR,
PBO, устойчивость по символам и годам) → вердикт `candidate` / `rejected` /
`insufficient`.

## Принципы pre-registration

- **Параметры фиксируются до прогона.** Все значения взяты из здравого смысла,
  учебников и литературы (Donchian/Turtle, NR7, RSI(2), EMA50/200, сессионный
  VWAP, ATR-стопы), а не из результата бэктеста. После первого прогона менять
  параметры в файле нельзя.
- **Одна гипотеза — один id.** Если нужен другой lookback, стоп, цель, фильтр
  или ТФ, это новая гипотеза с новым `id` и новой датой `registered_at`. Старый
  файл остаётся в реестре как есть.
- **Все попытки учитываются.** Каждый файл реестра — отдельный тест. BH-FDR
  считается по всему реестру, DSR/PBO — по всем попыткам прогона. Нельзя
  «спрятать» неудачный вариант, удалив файл после прогона.
- **Без подгонки под результат.** Запуск движка не меняет реестр; изменение
  реестра — только добавление новых файлов до следующего прогона. Фильтры и
  варианты исполнения объявлены заранее и считаются наравне с базовыми идеями.
- **Честные издержки и исполнение.** Вход по open следующего бара после сигнала
  на закрытом баре, stop-first при неоднозначности внутри бара, таймаут
  `hold_bars`, издержки `core.costs.cost_r` (спред + комиссия + своп +
  проскальзывание). `execution=maker_both` использует модель `maker_both_v1`
  из `desk/experiments.py` (0.5×commission + 0.5×spread + swap + slippage);
  это гипотеза об исполнении, а не подтверждённые maker-филы.
- **Мало данных — не вывод.** При `n < 30` или `n_oos < 20` гипотеза получает
  `insufficient`; для `funding_extreme` без `funding_history` — тоже
  `insufficient`, без подмены сигнала.

## Что уже проверено и как это учтено

- **HOME-19 / HOME-26** (M15-правила и разбор 5596 входов): `vwap_reclaim` и
  `ema_pullback_m15` в старом журнале после издержек имели отрицательное
  ожидание; `maker_both` и широкий стоп снижали `cost_r`, но не выводили книгу
  в плюс. Здесь эти семейства проверяются заново в едином движке на барах
  15m/1h/4h/1d с общими гейтами; M15-варианты с широким стопом и
  `maker_both` вынесены в отдельные гипотезы.
- **HOME-28** (свинг 1–5 дней): 9 заранее объявленных вариантов не прошли
  гейты; D1-стопы шире и `cost_r` ~0.019R, но gross-край мал. В реестре
  свинговые идеи представлены новыми комбинациями (Donchian 10/20 на H4/D1,
  momentum continuation 3/5, compression NR7+ATR%, RSI(2) с трендовым
  фильтром, maker-исполнение на H4). Совпадающие по смыслу с HOME-28 попытки
  (например, H4 Donchian-20) считаются отдельными pre-registered попытками в
  новом конвейере и входят в общий FDR/DSR — прошлый результат не используется
  для выбора параметров.

## Покрытие реестра

- **Свинг H4/D1 (9):** Donchian 10/20, EMA50/200 + RSI(2), momentum 3/5,
  compression NR7 + ATR-перцентиль, RSI(2) mean reversion с трендовым фильтром.
- **Интрадей M15/H1 (10):** Donchian-20, EMA50/200 + RSI(2), compression,
  VWAP reclaim (только 15m/1h), momentum-3, RSI(2) mean reversion.
- **Фильтры-варианты (10) для 4 базовых идей:** сессия `london`/`ny`,
  `vol_bucket` `low`/`mid`/`high`, `trend` `with`/`against`.
- **Исполнение `maker_both` (4):** широкий стоп ×3 на M15/H1/VWAP и H4
  Donchian с maker-входом/целью.
- **Крипто-специфичные (3):** `funding_extreme` только по BTCUSD,
  momentum-5 по BTCUSD с фиксированным стопом 5%, RSI(2) mean reversion по
  BTCUSD на H1.
- **Видео-методы (9):** «свеча без теней» (`no_wick_retest`: импульсная свеча
  без тени на ведущей стороне, лимит на её open живёт 24ч, стоп
  `candle_extreme` = экстремум свечи + 1×ATR14) и «возврат к POC»
  (`poc_retest`: POC фиксированного окна 20 баров строго до сигнала по
  volume- или TPO-профилю, касание и возврат на ту же сторону, стоп
  1.5×ATR14, цель `liquidity_extreme` = прошлый 20-барный экстремум).
  Пять вариантов no-wick: M15 с целью-ликвидностью, M15 с целью 2R, M15
  только сильные импульсы (тело ≥ 1×ATR14), M15 без фильтров, H1 с
  целью-ликвидностью; четыре варианта POC: M15/H1 × volume/TPO. Вход
  лимитный исполняется по цене лимита без улучшения на гэпе, издержки
  считаются как `market` (консервативно). На FX/DAX `volume=0`, поэтому
  volume-POC гипотезы торгуют только там, где объём есть (XAUUSD, BTCUSD).
  Claim-check «почти 9 из 10 возврат к свече за сутки»:
  `python -m liquidity_desk.desk.hypotheses claim-check`.
- **Правило положительного риска (5):** для каждого из пяти no-wick входов
  добавлен отдельный pre-registered вариант `*_be05` с опциональным полем
  `breakeven: {"at_r": 0.5, "offset_r": 0.0}` — при достижении +0.5R стоп
  переносится в безубыток (entry) со следующего бара; в баре срабатывания
  правила проверяются старый стоп и цель (консервативно). Это отдельные
  гипотезы, старые no-wick остаются в реестре без изменений.

Всего 50 гипотез; все имена `id` уникальны и совпадают с именами файлов.

## Таблица гипотез

| id | Семейство | Горизонт | ТФ | Идея |
|---|---|---|---|---|
| `h4_donchian20_swing` | breakout | swing | 4h | H4 Donchian-20 пробой, свинг 1–5 дней |
| `d1_donchian10_swing` | breakout | swing | 1d | D1 Donchian-10 пробой, свинг 1–5 дней |
| `h4_ema_pullback_swing` | pullback | swing | 4h | H4 откат к EMA50/200 с RSI(2), свинг 1–5 дней |
| `h4_momentum_cont3_swing` | momentum | swing | 4h | H4 продолжение импульса 3 бара, свинг 1–5 дней |
| `d1_momentum_cont5_swing` | momentum | swing | 1d | D1 продолжение импульса 5 дней, свинг 1–5 дней |
| `h4_compression_nr7_swing` | compression | swing | 4h | H4 сжатие NR7 + ATR-перцентиль, пробой, свинг 1–5 дней |
| `d1_compression_swing` | compression | swing | 1d | D1 сжатие NR7 + ATR-перцентиль, пробой, свинг 1–5 дней |
| `h4_rsi2_meanrev_trend_swing` | mean_reversion | swing | 4h | H4 RSI(2) mean reversion по тренду, свинг 1–5 дней |
| `d1_rsi2_meanrev_trend_swing` | mean_reversion | swing | 1d | D1 RSI(2) mean reversion по тренду, свинг 1–5 дней |
| `m15_donchian20_intraday` | breakout | intraday | 15m | M15 Donchian-20 пробой, интрадей |
| `h1_donchian20_intraday` | breakout | intraday | 1h | H1 Donchian-20 пробой, интрадей |
| `m15_ema_pullback_intraday` | pullback | intraday | 15m | M15 откат к EMA50/200 с RSI(2), интрадей |
| `h1_ema_pullback_intraday` | pullback | intraday | 1h | H1 откат к EMA50/200 с RSI(2), интрадей |
| `m15_compression_intraday` | compression | intraday | 15m | M15 сжатие NR7/ATR, пробой, интрадей |
| `h1_compression_intraday` | compression | intraday | 1h | H1 сжатие NR7/ATR, пробой, интрадей |
| `m15_vwap_reclaim_intraday` | vwap | intraday | 15m | M15 возврат к VWAP сессии, интрадей |
| `h1_vwap_reclaim_intraday` | vwap | intraday | 1h | H1 возврат к VWAP сессии, интрадей |
| `m15_momentum_cont3_intraday` | momentum | intraday | 15m | M15 продолжение импульса 3 бара, интрадей |
| `m15_rsi2_meanrev_intraday` | mean_reversion | intraday | 15m | M15 RSI(2) mean reversion, интрадей |
| `m15_donchian20_london` | breakout | intraday | 15m | M15 Donchian-20, только Лондон, интрадей |
| `m15_donchian20_ny` | breakout | intraday | 15m | M15 Donchian-20, только Нью-Йорк, интрадей |
| `m15_donchian20_vol_high` | breakout | intraday | 15m | M15 Donchian-20, высокая волатильность, интрадей |
| `m15_donchian20_trend_with` | breakout | intraday | 15m | M15 Donchian-20, только по тренду EMA50/200, интрадей |
| `h1_donchian20_vol_mid` | breakout | intraday | 1h | H1 Donchian-20, средняя волатильность, интрадей |
| `h1_donchian20_trend_against` | breakout | intraday | 1h | H1 Donchian-20, против тренда EMA50/200, интрадей |
| `m15_ema_pullback_london` | pullback | intraday | 15m | M15 откат EMA50/200, только Лондон, интрадей |
| `m15_ema_pullback_vol_low` | pullback | intraday | 15m | M15 откат EMA50/200, низкая волатильность, интрадей |
| `m15_vwap_reclaim_london` | vwap | intraday | 15m | M15 возврат к VWAP, только Лондон, интрадей |
| `m15_vwap_reclaim_trend_with` | vwap | intraday | 15m | M15 возврат к VWAP по тренду EMA50/200, интрадей |
| `m15_donchian20_wide_maker` | breakout | intraday | 15m | M15 Donchian-20, широкий стоп ×3, maker-исполнение |
| `h1_donchian20_wide_maker` | breakout | intraday | 1h | H1 Donchian-20, широкий стоп ×3, maker-исполнение |
| `m15_vwap_reclaim_wide_maker` | vwap | intraday | 15m | M15 возврат к VWAP, широкий стоп ×3, maker-исполнение |
| `h4_donchian20_maker` | breakout | swing | 4h | H4 Donchian-20, maker-исполнение, свинг 1–5 дней |
| `btc_funding_extreme_d1` | funding | swing | 1d | BTCUSD экстремальный funding, D1, свинг |
| `btc_momentum_cont5_d1` | momentum | swing | 1d | BTCUSD продолжение импульса 5 дней, D1 |
| `btc_rsi2_meanrev_h1` | mean_reversion | intraday | 1h | BTCUSD RSI(2) mean reversion, H1, интрадей |
| `m15_nowick_retest_liquidity` | pullback | intraday | 15m | M15 свеча без тени: лимит на open 24ч, цель — ликвидность |
| `m15_nowick_retest_2r` | pullback | intraday | 15m | M15 свеча без тени: лимит на open 24ч, цель 2R |
| `m15_nowick_retest_strong` | pullback | intraday | 15m | M15 свеча без тени, сильный импульс (тело ≥ 1×ATR), цель — ликвидность |
| `m15_nowick_retest_nofilter` | pullback | intraday | 15m | M15 свеча без тени без фильтров, цель — ликвидность |
| `h1_nowick_retest_liquidity` | pullback | intraday | 1h | H1 свеча без тени: лимит на open 24ч, цель — ликвидность |
| `m15_poc_retest_vol` | pullback | intraday | 15m | M15 возврат к POC (volume), цель — ликвидность |
| `m15_poc_retest_tpo` | pullback | intraday | 15m | M15 возврат к POC (TPO), цель — ликвидность |
| `h1_poc_retest_vol` | pullback | intraday | 1h | H1 возврат к POC (volume), цель — ликвидность |
| `h1_poc_retest_tpo` | pullback | intraday | 1h | H1 возврат к POC (TPO), цель — ликвидность |
| `m15_nowick_retest_liquidity_be05` | pullback | intraday | 15m | M15 свеча без тени + безубыток при +0.5R, цель — ликвидность |
| `m15_nowick_retest_2r_be05` | pullback | intraday | 15m | M15 свеча без тени + безубыток при +0.5R, цель 2R |
| `m15_nowick_retest_strong_be05` | pullback | intraday | 15m | M15 свеча без тени (сильный импульс) + безубыток при +0.5R |
| `m15_nowick_retest_nofilter_be05` | pullback | intraday | 15m | M15 свеча без тени без фильтров + безубыток при +0.5R |
| `h1_nowick_retest_liquidity_be05` | pullback | intraday | 1h | H1 свеча без тени + безубыток при +0.5R, цель — ликвидность |

## Как запустить

```bash
python -m liquidity_desk.desk.hypotheses run
python -m liquidity_desk.desk.hypotheses claim-check --offline --tf 15m,1h
```

Движок читает `hypotheses/*.json`, прогоняет каждую гипотезу на барах 15m/1h/4h/1d
(кэш и гигиена — `desk/hypothesis_data.py`), применяет единые гейты и пишет
результат в `var/desk_hypotheses.json`. Кандидаты можно продвинуть в форвардный
paper-трекинг (`var/desk_hyp_forward.json`, отдельный журнал
`var/desk_hyp_forward.jsonl`); API — `/api/desk/hypotheses*`, экран
«Гипотезы».

Запуск не является подгонкой: реестр после прогона не редактируется. Новая
проверка — только новый файл `hypotheses/<новый_id>.json` до следующего прогона.
