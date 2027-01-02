# Реестр заранее объявленных гипотез

70 гипотез в `hypotheses/<id>.json`: 50 зарегистрированы **2027-01-01** до
первого прогона движка, 8 MQL/ICT-логик — **2027-01-02** до их первого
прогона, ещё 12 TSMOM H1 — **2027-01-02** до первого прогона на чистых данных
D (HOME-54). Это единый вход конвейера «Гипотезы»: реестр → детерминированный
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

- **TSMOM H1 (12, registered_at 2027-01-02, R/HOME-53):** полная сетка
  lookback {24, 72, 168, 240} × hold {24, 72, 168} баров H1, все 10 символов,
  обе стороны. Сигнал — знак доходности `close[i]/close[i-lookback]-1` по
  закрытому бару i; вход по open i+1; стоп 1.5×ATR14; цели нет
  (`target.type="none"`, выход только по стопу или таймауту `hold_bars`);
  грейдинг stop-first. Vol-scaling: `vol_scaling={"vol_target":0.10,
  "ewma_com":60,"cap":2.0}` — вес позиции `min(0.10 / vol_ann, 2.0)`, где
  `vol_ann` — EWMA(COM=60, min_periods=60) квадратов лог-доходностей H1,
  аннуализированная по календарю 365×24 бара (8760 в год); вес применяется к
  `gross_r`, `cost_r` и `net_r` (метрика — vol-targeted R в единицах
  базового риска), считается point-in-time на баре сигнала. Параметры
  зафиксированы до первого прогона на чистых данных; прогон и random-baseline
  — после D.
- **MQL/ICT-логики (8, registered_at 2027-01-02):**
  - *Gold-style H1 breakout (2):* `donchian_breakout`-20 по тренду EMA50/200
    на XAUUSD H1 (стоп 1.5×ATR14, цель 2R, hold 48) и его вариант с лимитным
    входом на ретесте границы диапазона (`breakout_retest`, окно 12ч).
  - *ORB NR4/NR7 (3):* `orb_breakout` — opening range из первых 4 баров M15
    после открытия Лондона 07:00 UTC (NR4 → 2R; NR7 → 3R) и Нью-Йорка
    13:30 UTC (NR4 → 2R); стоп 1×ATR14, hold 32 бара, все 10 символов.
    NR4/NR7 считается по завершённым UTC-дням из M15-баров (point-in-time).
  - *CHoCH + FVG fade (1):* `choch_fvg_fade` — swing-пивоты fractal 2/2
    (подтверждение через 2 бара), CHoCH = пробой последнего подтверждённого
    swing-экстремума, затем первый FVG в ту же сторону и лимит на ближнюю
    границу гэпа (окно 12ч); стоп `swing_extreme` (10 баров + 0.1×ATR14),
    цель 2R, hold 32 бара, M15, все символы.
  - *Sweep continuation (2):* `sweep_continuation` — снятие экстремума
    Asia range (00:00–07:00 UTC) или прошлого торгового дня и закрытие за
    ним в сторону снятия; вход по open следующего бара, стоп 1×ATR14,
    цель 2R, hold 32 бара, M15, все символы.

Всего 70 гипотез; все имена `id` уникальны и совпадают с именами файлов.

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
| `h1_xau_gold_breakout` | breakout | intraday | 1h | XAUUSD H1 пробой 20-барного диапазона по тренду EMA50/200, стоп 1.5×ATR, цель 2R |
| `h1_xau_gold_breakout_retest` | breakout | intraday | 1h | XAUUSD H1 пробой 20-барного диапазона + лимит на ретесте границы (12ч) |
| `m15_orb_nr4_london_2r` | breakout | intraday | 15m | M15 ORB NR4 от 07:00 UTC, ORB 4 бара, стоп 1×ATR, цель 2R |
| `m15_orb_nr7_london_3r` | breakout | intraday | 15m | M15 ORB NR7 от 07:00 UTC, ORB 4 бара, стоп 1×ATR, цель 3R |
| `m15_orb_nr4_ny_2r` | breakout | intraday | 15m | M15 ORB NR4 от 13:30 UTC, ORB 4 бара, стоп 1×ATR, цель 2R |
| `m15_choch_fvg_fade_2r` | pullback | intraday | 15m | M15 CHoCH + FVG fade: фрактал 2/2, лимит на ретест FVG, стоп за swing, цель 2R |
| `m15_sweep_asia_cont_2r` | breakout | intraday | 15m | M15 sweep continuation: снятие Asia range и закрытие за ним, цель 2R |
| `m15_sweep_pd_cont_2r` | breakout | intraday | 15m | M15 sweep continuation: снятие экстремума прошлого дня, цель 2R |
| `h1_tsmom_lb24_h24` | momentum | intraday | 1h | H1 TSMOM lookback 24, hold 24, vol target 10% (cap 2×), стоп 1.5×ATR14 |
| `h1_tsmom_lb24_h72` | momentum | intraday | 1h | H1 TSMOM lookback 24, hold 72, vol target 10% (cap 2×), стоп 1.5×ATR14 |
| `h1_tsmom_lb24_h168` | momentum | intraday | 1h | H1 TSMOM lookback 24, hold 168, vol target 10% (cap 2×), стоп 1.5×ATR14 |
| `h1_tsmom_lb72_h24` | momentum | intraday | 1h | H1 TSMOM lookback 72, hold 24, vol target 10% (cap 2×), стоп 1.5×ATR14 |
| `h1_tsmom_lb72_h72` | momentum | intraday | 1h | H1 TSMOM lookback 72, hold 72, vol target 10% (cap 2×), стоп 1.5×ATR14 |
| `h1_tsmom_lb72_h168` | momentum | intraday | 1h | H1 TSMOM lookback 72, hold 168, vol target 10% (cap 2×), стоп 1.5×ATR14 |
| `h1_tsmom_lb168_h24` | momentum | intraday | 1h | H1 TSMOM lookback 168, hold 24, vol target 10% (cap 2×), стоп 1.5×ATR14 |
| `h1_tsmom_lb168_h72` | momentum | intraday | 1h | H1 TSMOM lookback 168, hold 72, vol target 10% (cap 2×), стоп 1.5×ATR14 |
| `h1_tsmom_lb168_h168` | momentum | intraday | 1h | H1 TSMOM lookback 168, hold 168, vol target 10% (cap 2×), стоп 1.5×ATR14 |
| `h1_tsmom_lb240_h24` | momentum | intraday | 1h | H1 TSMOM lookback 240, hold 24, vol target 10% (cap 2×), стоп 1.5×ATR14 |
| `h1_tsmom_lb240_h72` | momentum | intraday | 1h | H1 TSMOM lookback 240, hold 72, vol target 10% (cap 2×), стоп 1.5×ATR14 |
| `h1_tsmom_lb240_h168` | momentum | intraday | 1h | H1 TSMOM lookback 240, hold 168, vol target 10% (cap 2×), стоп 1.5×ATR14 |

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
