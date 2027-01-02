# BASELINE — прогон реестра гипотез и random-baseline

Дата прогона: 2027-01-02 (UTC). Ветка: `eng/I1`, база `main @728b114e`.
Реестр: 58 JSON-файлов `hypotheses/*.json` (схема `hypotheses_v1`), без изменений.

## 0. Данные и воспроизводимость

- Источник (только чтение): `/root/work/liquidity-desk/var/cache` — `lock/*_1h_2y.json` + `candles/*_1h_*.json` (кроме `.alt`), `candles/*_1d_6mo.json`, `candles/*_15m_5d.json`.
- Рабочая копия кэша собрана в gitignored `var/hyp_cache/` (схема `hyp_bars_v1`, дедуп по timestamp, более свежий источник перекрывает старый).
- Покрытие после гигиены движка (`hypothesis_data.sanitize_bars`):
  - `1h`: 10 символов, 121 216 баров, 2024-12-15 … 2026-12-29 (~2 года);
  - `4h`: 10 символов, 31 743 бара (агрегация из 1h движком);
  - `1d`: 9 символов (нет GBPJPY), 1 237 баров, 2026-06-23 … 2026-12-25 (~6 мес, 123–184 бара на символ);
  - `15m`: 4 символа (XAUUSD, EURUSD, DAX, BTCUSD), 1 494 бара, 2026-12-14 … 2026-12-18 (5 дней).
- **Объём (volume) в кэше отсутствует** (`volume=0` во всех барах). Поэтому 7 гипотез, требующих объём (`vwap_reclaim` × 5 и `poc_retest` с `method=volume` × 2), дают `n=0` — это отсутствие данных, а не провал стратегии (P0-4).
- **Фандинг в кэше отсутствует**: `btc_funding_extreme_d1` получает `funding_data_unavailable` и `n=0`.
- **D1-история 6 мес (<200 баров)**: гипотезы с EMA200 (`d1_momentum_cont5_swing`, `d1_rsi2_meanrev_trend_swing`, `btc_momentum_cont5_d1`) не набирают сигналов (`n=0`) — это ограничение данных, а не вердикт.
- **1d-кэш помечен R (HOME-53) как битый — на нём не считаем.** Все 8 гипотез с `tf=1d` в таблицах ниже приведены для полноты прогона, но их цифры провизорны и в вывод не входят; для решений используются только 1h/4h и (с оговоркой малой выборки) 15m.
- Издержки: в 1h прогоне `cost_r_avg` составляет ~0.10–0.18R на FX (например, `h1_donchian20_intraday` 0.105R, `h1_nowick_retest_liquidity` 0.182R), 0.018R на XAUUSD (`h1_xau_gold_breakout`), 0.270R на BTCUSD (`btc_rsi2_meanrev_h1`) — согласуется с оценкой R (FX 10–16.5%, XAU/DAX 2.2–2.7%, BTC 45.8% в соответствующих единицах); на многих 1h-гипотезах издержки превращают gross≈0 в net<0.
- Команды: `python -m liquidity_desk.desk.hypotheses run --offline --store var/desk_hypotheses.json`; `python -m liquidity_desk.desk.baseline run --offline --variants 200 --out var/baseline.json`.

## 1. Прогон реестра 58 гипотез

**Сводка:** всего 58, candidate **0**, rejected **22**, insufficient **36**, promoted 0.

Множественные проверки: `n_tested=58`, BH-FDR порог `q<=0.05`, DSR порог `>=0.95`, PBO порог `<0.5`; PBO = **0.0106** (CSCV, 16 блоков, 12870 разбиений, T=744); DSR SR0 = **0.1743** (V[SR]=0.00558220, T=744).

**Важно (P0-2):** колонка `avg_r_net_oos` — это хвостовые 30% той же выборки (recent tail), а не независимый holdout. Никакой параметр на нём не тюнился и не будет.

Причины insufficient/rejected (счётчики по реестру): `avg_r_net_le_0`=20, `avg_r_net_oos_le_0`=19, `ci_low_le_0`=20, `dsr_lt_0.95`=22, `fdr_q_gt_0.05`=22, `funding_data_unavailable`=1, `n_lt_30`=28, `oos_n_lt_20`=36, `symbols_positive_lt_6`=22, `years_positive_lt_50pct`=19.

| id | tf | n | avg_r_net | avg_r_net_oos (recent tail) | q | DSR | PBO | вердикт | причины |
|---|---|---:|---:|---:|---:|---:|---:|---|---|
| `btc_funding_extreme_d1` | 1d | 0 | — | — | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20, funding_data_unavailable |
| `btc_momentum_cont5_d1` | 1d | 0 | — | — | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `btc_rsi2_meanrev_h1` | 1h | 913 | -0.2762 | -0.2662 | 1.0000 | 0.0000 | 0.0106 | rejected | avg_r_net_le_0, avg_r_net_oos_le_0, ci_low_le_0, fdr_q_gt_0.05, dsr_lt_0.95, symbols_positive_lt_6, years_positive_lt_50pct |
| `d1_compression_swing` | 1d | 8 | -0.4874 | -0.4098 | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `d1_donchian10_swing` | 1d | 88 | -0.1139 | -0.0099 | 1.0000 | 0.0000 | 0.0106 | rejected | avg_r_net_le_0, avg_r_net_oos_le_0, ci_low_le_0, fdr_q_gt_0.05, dsr_lt_0.95, symbols_positive_lt_6, years_positive_lt_50pct |
| `d1_momentum_cont5_swing` | 1d | 0 | — | — | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `d1_rsi2_meanrev_trend_swing` | 1d | 0 | — | — | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `h1_compression_intraday` | 1h | 2236 | -0.1178 | -0.1187 | 1.0000 | 0.0000 | 0.0106 | rejected | avg_r_net_le_0, avg_r_net_oos_le_0, ci_low_le_0, fdr_q_gt_0.05, dsr_lt_0.95, symbols_positive_lt_6, years_positive_lt_50pct |
| `h1_donchian20_intraday` | 1h | 7102 | -0.1131 | -0.1120 | 1.0000 | 0.0000 | 0.0106 | rejected | avg_r_net_le_0, avg_r_net_oos_le_0, ci_low_le_0, fdr_q_gt_0.05, dsr_lt_0.95, symbols_positive_lt_6, years_positive_lt_50pct |
| `h1_donchian20_trend_against` | 1h | 3188 | -0.1315 | -0.1563 | 1.0000 | 0.0000 | 0.0106 | rejected | avg_r_net_le_0, avg_r_net_oos_le_0, ci_low_le_0, fdr_q_gt_0.05, dsr_lt_0.95, symbols_positive_lt_6, years_positive_lt_50pct |
| `h1_donchian20_vol_mid` | 1h | 2413 | -0.1373 | -0.1164 | 1.0000 | 0.0000 | 0.0106 | rejected | avg_r_net_le_0, avg_r_net_oos_le_0, ci_low_le_0, fdr_q_gt_0.05, dsr_lt_0.95, symbols_positive_lt_6, years_positive_lt_50pct |
| `h1_donchian20_wide_maker` | 1h | 4481 | -0.0117 | -0.0206 | 1.0000 | 0.0000 | 0.0106 | rejected | avg_r_net_le_0, avg_r_net_oos_le_0, ci_low_le_0, fdr_q_gt_0.05, dsr_lt_0.95, symbols_positive_lt_6, years_positive_lt_50pct |
| `h1_ema_pullback_intraday` | 1h | 1099 | -0.1844 | -0.1744 | 1.0000 | 0.0000 | 0.0106 | rejected | avg_r_net_le_0, avg_r_net_oos_le_0, ci_low_le_0, fdr_q_gt_0.05, dsr_lt_0.95, symbols_positive_lt_6, years_positive_lt_50pct |
| `h1_nowick_retest_liquidity` | 1h | 3082 | -0.1072 | -0.0287 | 1.0000 | 0.0000 | 0.0106 | rejected | avg_r_net_le_0, avg_r_net_oos_le_0, ci_low_le_0, fdr_q_gt_0.05, dsr_lt_0.95, symbols_positive_lt_6, years_positive_lt_50pct |
| `h1_nowick_retest_liquidity_be05` | 1h | 3325 | -0.1240 | -0.0680 | 1.0000 | 0.0000 | 0.0106 | rejected | avg_r_net_le_0, avg_r_net_oos_le_0, ci_low_le_0, fdr_q_gt_0.05, dsr_lt_0.95, symbols_positive_lt_6, years_positive_lt_50pct |
| `h1_poc_retest_tpo` | 1h | 6473 | -0.1333 | -0.1749 | 1.0000 | 0.0000 | 0.0106 | rejected | avg_r_net_le_0, avg_r_net_oos_le_0, ci_low_le_0, fdr_q_gt_0.05, dsr_lt_0.95, symbols_positive_lt_6, years_positive_lt_50pct |
| `h1_poc_retest_vol` | 1h | 0 | — | — | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `h1_vwap_reclaim_intraday` | 1h | 0 | — | — | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `h1_xau_gold_breakout` | 1h | 341 | 0.1686 | 0.1480 | 0.3406 | 0.0017 | 0.0106 | rejected | fdr_q_gt_0.05, dsr_lt_0.95, symbols_positive_lt_6 |
| `h1_xau_gold_breakout_retest` | 1h | 310 | 0.1881 | 0.1408 | 0.3406 | 0.0024 | 0.0106 | rejected | fdr_q_gt_0.05, dsr_lt_0.95, symbols_positive_lt_6 |
| `h4_compression_nr7_swing` | 4h | 623 | -0.1339 | -0.2437 | 1.0000 | 0.0000 | 0.0106 | rejected | avg_r_net_le_0, avg_r_net_oos_le_0, ci_low_le_0, fdr_q_gt_0.05, dsr_lt_0.95, symbols_positive_lt_6, years_positive_lt_50pct |
| `h4_donchian20_maker` | 4h | 1326 | -0.0404 | -0.0291 | 1.0000 | 0.0000 | 0.0106 | rejected | avg_r_net_le_0, avg_r_net_oos_le_0, ci_low_le_0, fdr_q_gt_0.05, dsr_lt_0.95, symbols_positive_lt_6, years_positive_lt_50pct |
| `h4_donchian20_swing` | 4h | 1326 | -0.0575 | -0.0471 | 1.0000 | 0.0000 | 0.0106 | rejected | avg_r_net_le_0, avg_r_net_oos_le_0, ci_low_le_0, fdr_q_gt_0.05, dsr_lt_0.95, symbols_positive_lt_6, years_positive_lt_50pct |
| `h4_ema_pullback_swing` | 4h | 294 | -0.1784 | -0.0591 | 1.0000 | 0.0000 | 0.0106 | rejected | avg_r_net_le_0, avg_r_net_oos_le_0, ci_low_le_0, fdr_q_gt_0.05, dsr_lt_0.95, symbols_positive_lt_6, years_positive_lt_50pct |
| `h4_momentum_cont3_swing` | 4h | 2272 | -0.0490 | -0.0383 | 1.0000 | 0.0000 | 0.0106 | rejected | avg_r_net_le_0, avg_r_net_oos_le_0, ci_low_le_0, fdr_q_gt_0.05, dsr_lt_0.95, symbols_positive_lt_6, years_positive_lt_50pct |
| `h4_rsi2_meanrev_trend_swing` | 4h | 861 | -0.0202 | -0.0086 | 1.0000 | 0.0000 | 0.0106 | rejected | avg_r_net_le_0, avg_r_net_oos_le_0, ci_low_le_0, fdr_q_gt_0.05, dsr_lt_0.95, symbols_positive_lt_6 |
| `m15_choch_fvg_fade_2r` | 15m | 42 | 0.2536 | -0.1928 | 1.0000 | 0.0000 | 0.0106 | insufficient | oos_n_lt_20 |
| `m15_compression_intraday` | 15m | 21 | -0.2272 | -0.1925 | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `m15_donchian20_intraday` | 15m | 91 | -0.0695 | -0.2739 | 1.0000 | 0.0000 | 0.0106 | rejected | avg_r_net_le_0, avg_r_net_oos_le_0, ci_low_le_0, fdr_q_gt_0.05, dsr_lt_0.95, symbols_positive_lt_6, years_positive_lt_50pct |
| `m15_donchian20_london` | 15m | 20 | 0.6054 | 0.5098 | 0.3406 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `m15_donchian20_ny` | 15m | 12 | -0.1479 | -0.0099 | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `m15_donchian20_trend_with` | 15m | 28 | -0.1917 | -0.3390 | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `m15_donchian20_vol_high` | 15m | 45 | -0.3316 | -0.3987 | 1.0000 | 0.0000 | 0.0106 | insufficient | oos_n_lt_20 |
| `m15_donchian20_wide_maker` | 15m | 49 | 0.3172 | 0.1839 | 0.3406 | 0.0000 | 0.0106 | insufficient | oos_n_lt_20 |
| `m15_ema_pullback_intraday` | 15m | 5 | 0.5418 | 0.7369 | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `m15_ema_pullback_london` | 15m | 0 | — | — | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `m15_ema_pullback_vol_low` | 15m | 2 | -0.0474 | 1.2595 | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `m15_momentum_cont3_intraday` | 15m | 72 | -0.1870 | -0.1624 | 1.0000 | 0.0000 | 0.0106 | rejected | avg_r_net_le_0, avg_r_net_oos_le_0, ci_low_le_0, fdr_q_gt_0.05, dsr_lt_0.95, symbols_positive_lt_6, years_positive_lt_50pct |
| `m15_nowick_retest_2r` | 15m | 25 | -0.1365 | 0.2350 | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `m15_nowick_retest_2r_be05` | 15m | 30 | -0.3494 | -0.6661 | 1.0000 | 0.0000 | 0.0106 | insufficient | oos_n_lt_20 |
| `m15_nowick_retest_liquidity` | 15m | 26 | -0.5547 | -0.6355 | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `m15_nowick_retest_liquidity_be05` | 15m | 30 | -0.3193 | -0.5914 | 1.0000 | 0.0000 | 0.0106 | insufficient | oos_n_lt_20 |
| `m15_nowick_retest_nofilter` | 15m | 55 | -0.5634 | -0.5742 | 1.0000 | 0.0000 | 0.0106 | insufficient | oos_n_lt_20 |
| `m15_nowick_retest_nofilter_be05` | 15m | 61 | -0.4166 | -0.5321 | 1.0000 | 0.0000 | 0.0106 | insufficient | oos_n_lt_20 |
| `m15_nowick_retest_strong` | 15m | 9 | -0.5176 | -0.5744 | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `m15_nowick_retest_strong_be05` | 15m | 9 | -0.2947 | -0.2390 | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `m15_orb_nr4_london_2r` | 15m | 0 | — | — | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `m15_orb_nr4_ny_2r` | 15m | 1 | -1.0539 | -1.0539 | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `m15_orb_nr7_london_3r` | 15m | 0 | — | — | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `m15_poc_retest_tpo` | 15m | 63 | -0.2401 | -0.2365 | 1.0000 | 0.0000 | 0.0106 | insufficient | oos_n_lt_20 |
| `m15_poc_retest_vol` | 15m | 0 | — | — | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `m15_rsi2_meanrev_intraday` | 15m | 74 | -0.0911 | 0.0633 | 1.0000 | 0.0000 | 0.0106 | rejected | avg_r_net_le_0, ci_low_le_0, fdr_q_gt_0.05, dsr_lt_0.95, symbols_positive_lt_6, years_positive_lt_50pct |
| `m15_sweep_asia_cont_2r` | 15m | 13 | -0.1155 | -0.5658 | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `m15_sweep_pd_cont_2r` | 15m | 14 | -0.5316 | -0.5053 | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `m15_vwap_reclaim_intraday` | 15m | 0 | — | — | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `m15_vwap_reclaim_london` | 15m | 0 | — | — | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `m15_vwap_reclaim_trend_with` | 15m | 0 | — | — | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |
| `m15_vwap_reclaim_wide_maker` | 15m | 0 | — | — | 1.0000 | 0.0000 | 0.0106 | insufficient | n_lt_30, oos_n_lt_20 |

## 2. Random-baseline harness (`liquidity_desk/desk/baseline.py`)

Для каждой гипотезы с `n>0` строится **N=200** случайных вариантов:
- те же символы и то же число сделок на каждый символ/сторону/час UTC (каждая наблюдаемая сделка заменяется случайным сигнальным баром того же символа, стороны и часа суток UTC);
- та же геометрия риска: стоп/цель пересчитываются движком (`compute_geometry`) в случайном баре point-in-time;
- тот же вход (next-open или limit для `no_wick_retest`/`breakout_retest`/`choch_fvg_fade`), тот же грейдинг stop-first/гэпы/таймаут (`_simulate_exit`), те же издержки (`default_trade_cost` с тем же market/maker_both и swap по `hold_days`), то же `hold_bars` и `breakeven`;
- метрика: `p_value = (1 + #{random mean net R >= observed mean net R}) / (N + 1)`; при N=200 минимальное p = 0.004975. Дополнительно: среднее случайного net R, std, edge = observed − random_mean, доля `share_ge`.

**Сводка baseline:** с baseline 44 из 58; без baseline (n=0) 14; raw p<=0.05: **6**; raw p<=0.10: 8; observed avg_r_net>0: 6; edge>0: 17.

**Поправка на множественность для baseline:** BH-FDR по 58 гипотезам (n=0 считаются p=1.0) даёт минимальный q = **0.0962** — ни одна гипотеза не проходит q<=0.05. Сырые p-value ниже — описательные.

| id | n | observed avg_r_net | random mean net R | random std | edge | p_value | share_ge | BH q (baseline) | бьёт baseline (raw p<=0.05) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `btc_rsi2_meanrev_h1` | 913 | -0.2762 | -0.2832 | 0.0368 | 0.0070 | 0.4279 | 0.425 | 1.0000 | нет |
| `d1_compression_swing` | 8 | -0.4874 | -0.0310 | 0.2771 | -0.4564 | 0.9801 | 0.980 | 1.0000 | нет |
| `d1_donchian10_swing` | 88 | -0.1139 | -0.0184 | 0.1068 | -0.0954 | 0.8109 | 0.810 | 1.0000 | нет |
| `h1_compression_intraday` | 2236 | -0.1178 | -0.1112 | 0.0287 | -0.0066 | 0.5871 | 0.585 | 1.0000 | нет |
| `h1_donchian20_intraday` | 7102 | -0.1131 | -0.1134 | 0.0137 | 0.0002 | 0.4627 | 0.460 | 1.0000 | нет |
| `h1_donchian20_trend_against` | 3188 | -0.1315 | -0.1177 | 0.0207 | -0.0138 | 0.7413 | 0.740 | 1.0000 | нет |
| `h1_donchian20_vol_mid` | 2413 | -0.1373 | -0.1121 | 0.0232 | -0.0252 | 0.8458 | 0.845 | 1.0000 | нет |
| `h1_donchian20_wide_maker` | 4481 | -0.0117 | -0.0204 | 0.0152 | 0.0087 | 0.2985 | 0.295 | 1.0000 | нет |
| `h1_ema_pullback_intraday` | 1099 | -0.1844 | -0.0979 | 0.0395 | -0.0865 | 0.9900 | 0.990 | 1.0000 | нет |
| `h1_nowick_retest_liquidity` | 3082 | -0.1072 | -0.2647 | 0.0243 | 0.1575 | 0.0050 | 0.000 | 0.0962 | да |
| `h1_nowick_retest_liquidity_be05` | 3325 | -0.1240 | -0.2653 | 0.0168 | 0.1413 | 0.0050 | 0.000 | 0.0962 | да |
| `h1_poc_retest_tpo` | 6473 | -0.1333 | -0.1048 | 0.0155 | -0.0285 | 0.9801 | 0.980 | 1.0000 | нет |
| `h1_xau_gold_breakout` | 341 | 0.1686 | -0.0138 | 0.0750 | 0.1824 | 0.0199 | 0.015 | 0.1924 | да |
| `h1_xau_gold_breakout_retest` | 310 | 0.1881 | -0.7987 | 0.0432 | 0.9869 | 0.0050 | 0.000 | 0.0962 | да |
| `h4_compression_nr7_swing` | 623 | -0.1339 | -0.0472 | 0.0582 | -0.0867 | 0.9453 | 0.945 | 1.0000 | нет |
| `h4_donchian20_maker` | 1326 | -0.0404 | -0.0263 | 0.0357 | -0.0141 | 0.6119 | 0.610 | 1.0000 | нет |
| `h4_donchian20_swing` | 1326 | -0.0575 | -0.0406 | 0.0338 | -0.0170 | 0.6766 | 0.675 | 1.0000 | нет |
| `h4_ema_pullback_swing` | 294 | -0.1784 | -0.0220 | 0.0845 | -0.1564 | 0.9652 | 0.965 | 1.0000 | нет |
| `h4_momentum_cont3_swing` | 2272 | -0.0490 | -0.0427 | 0.0297 | -0.0063 | 0.5622 | 0.560 | 1.0000 | нет |
| `h4_rsi2_meanrev_trend_swing` | 861 | -0.0202 | -0.0437 | 0.0427 | 0.0236 | 0.2886 | 0.285 | 1.0000 | нет |
| `m15_choch_fvg_fade_2r` | 42 | 0.2536 | -0.0367 | 0.1330 | 0.2902 | 0.0100 | 0.005 | 0.1154 | да |
| `m15_compression_intraday` | 21 | -0.2272 | -0.1359 | 0.2593 | -0.0914 | 0.6766 | 0.675 | 1.0000 | нет |
| `m15_donchian20_intraday` | 91 | -0.0695 | -0.0314 | 0.1282 | -0.0381 | 0.6169 | 0.615 | 1.0000 | нет |
| `m15_donchian20_london` | 20 | 0.6054 | 0.0390 | 0.2573 | 0.5664 | 0.0100 | 0.005 | 0.1154 | да |
| `m15_donchian20_ny` | 12 | -0.1479 | -0.1218 | 0.3815 | -0.0261 | 0.5323 | 0.530 | 1.0000 | нет |
| `m15_donchian20_trend_with` | 28 | -0.1917 | -0.0516 | 0.2278 | -0.1401 | 0.7363 | 0.735 | 1.0000 | нет |
| `m15_donchian20_vol_high` | 45 | -0.3316 | -0.0885 | 0.1655 | -0.2431 | 0.9154 | 0.915 | 1.0000 | нет |
| `m15_donchian20_wide_maker` | 49 | 0.3172 | 0.0957 | 0.1559 | 0.2214 | 0.0796 | 0.075 | 0.5771 | нет |
| `m15_ema_pullback_intraday` | 5 | 0.5418 | -0.1668 | 0.5128 | 0.7086 | 0.0697 | 0.065 | 0.5771 | нет |
| `m15_ema_pullback_vol_low` | 2 | -0.0474 | -0.3474 | 0.8791 | 0.3000 | 0.3731 | 0.370 | 1.0000 | нет |
| `m15_momentum_cont3_intraday` | 72 | -0.1870 | -0.0301 | 0.1519 | -0.1569 | 0.8408 | 0.840 | 1.0000 | нет |
| `m15_nowick_retest_2r` | 25 | -0.1365 | -0.2119 | 0.2670 | 0.0754 | 0.3781 | 0.375 | 1.0000 | нет |
| `m15_nowick_retest_2r_be05` | 30 | -0.3494 | -0.2202 | 0.1723 | -0.1292 | 0.7811 | 0.780 | 1.0000 | нет |
| `m15_nowick_retest_liquidity` | 26 | -0.5547 | -0.2757 | 0.2058 | -0.2790 | 0.9254 | 0.925 | 1.0000 | нет |
| `m15_nowick_retest_liquidity_be05` | 30 | -0.3193 | -0.2430 | 0.1733 | -0.0763 | 0.6517 | 0.650 | 1.0000 | нет |
| `m15_nowick_retest_nofilter` | 55 | -0.5634 | -0.4050 | 0.1416 | -0.1583 | 0.8756 | 0.875 | 1.0000 | нет |
| `m15_nowick_retest_nofilter_be05` | 61 | -0.4166 | -0.3765 | 0.1128 | -0.0401 | 0.6418 | 0.640 | 1.0000 | нет |
| `m15_nowick_retest_strong` | 9 | -0.5176 | -0.4025 | 0.3544 | -0.1152 | 0.5721 | 0.570 | 1.0000 | нет |
| `m15_nowick_retest_strong_be05` | 9 | -0.2947 | -0.3892 | 0.3070 | 0.0945 | 0.3632 | 0.360 | 1.0000 | нет |
| `m15_orb_nr4_ny_2r` | 1 | -1.0539 | -0.0027 | 1.6808 | -1.0512 | 0.9104 | 0.910 | 1.0000 | нет |
| `m15_poc_retest_tpo` | 63 | -0.2401 | -0.2154 | 0.1312 | -0.0247 | 0.5672 | 0.565 | 1.0000 | нет |
| `m15_rsi2_meanrev_intraday` | 74 | -0.0911 | -0.1081 | 0.1407 | 0.0170 | 0.4279 | 0.425 | 1.0000 | нет |
| `m15_sweep_asia_cont_2r` | 13 | -0.1155 | -0.2306 | 0.3735 | 0.1151 | 0.3781 | 0.375 | 1.0000 | нет |
| `m15_sweep_pd_cont_2r` | 14 | -0.5316 | -0.1011 | 0.3301 | -0.4305 | 0.8856 | 0.885 | 1.0000 | нет |

Гипотезы без baseline (`n=0`, 14 шт.): `btc_funding_extreme_d1`, `btc_momentum_cont5_d1`, `d1_momentum_cont5_swing`, `d1_rsi2_meanrev_trend_swing`, `h1_poc_retest_vol`, `h1_vwap_reclaim_intraday`, `m15_ema_pullback_london`, `m15_orb_nr4_london_2r`, `m15_orb_nr7_london_3r`, `m15_poc_retest_vol`, `m15_vwap_reclaim_intraday`, `m15_vwap_reclaim_london`, `m15_vwap_reclaim_trend_with`, `m15_vwap_reclaim_wide_maker`.

## 3. TRIALS.csv

`docs/audit/TRIALS.csv` — 58 строк (все гипотезы реестра на 2027-01-01), колонки: `id,date,hypothesis,changes,avg_r_net,n,status,reasons`. Отброшенные и insufficient-варианты включены; `changes` — заметки варианта из реестра.

**P0-3:** исторические варианты, испробованные до появления реестра (если они были), в репозитории не зафиксированы; TRIALS.csv начинается с 58 гипотез. DSR в движке использует N=58 (число файлов реестра) — это совпадает с текущим TRIALS.csv, но является нижней границей числа испытаний: если реально пробовалось больше вариантов, DSR должен быть ниже (SR0 растёт с N).

## 4. Аудит DSR / PBO / BH-FDR

- **BH-FDR** (`bh_fdr`): стандартный step-up `q_i = min_{j>=i} p_j*m/j`, m = все гипотезы реестра (58), p=1.0 для n=0. Сверено с независимой реализацией в `tests/test_hypotheses_stats.py`.
- **PSR/DSR** (`psr`, `expected_max_sr`, `deflated_sharpe`, `deflated_sharpe_matrix`): формулы Bailey & López de Prado (2012/2014) на per-period Sharpe и raw kurtosis; проверен пример статьи (DSR=0.9004), сверено с независимой реализацией; DSR монотонно падает с ростом N. `deflated_sharpe_matrix` считает V[SR] по столбцам всего реестра и передаёт `n_trials=len(order)`.
- **PBO** (`pbo_cscv`): CSCV по дневной матрице net R, S=16 блоков, все C(16,8)=12 870 разбиений, ранг OOS со средним рангом при связях, `logit <= 0`; сверено с независимой реализацией и детерминированными случаями (flip → 1.0, persist → 0.0).
- **Покрытие всего реестра:** `run_registry` передаёт в BH-FDR p-values всех 58 гипотез, в `deflated_sharpe_matrix` — матрицу 744×58 со всеми столбцами (включая нулевые) и `n_trials=58`, в `pbo_cscv` — ту же матрицу 744×58. Это закреплено тестом `test_run_registry_feeds_whole_registry_into_fdr_dsr_pbo`.
- **Найденные ограничения (не исправлялись в этом PR, чтобы не менять замороженные контракты/гейты):**
  - PBO — одно число на весь реестр (P1-2), а не по семейству/гипотезе; при 58 столбцах и разном покрытии по времени (1h ~2 года, 1d ~6 мес, 15m 5 дней) дневная матрица содержит нули вне окна торговли каждой гипотезы; это влияет на сравнение Sharpe столбцов;
  - bootstrap p-value — iid по сделкам, игнорирует корреляцию сделок в один день (P1-4);
  - `symbols_positive >= 6/10` делает одиночные гипотезы (BTCUSD-only, XAUUSD-only) непроходимыми по построению (P1-1);
  - `slippage=0` для FX и модель `maker_both` занижают стоп-выходы (P1-5); издержки — assumption/measured из `config/costs*.json`, не измерение исполнения;
  - DSR/PBO считаются по дневной матрице net R; для гипотез с n=0 столбец нулевой и остаётся в матрице как испытание с Sharpe 0;
  - PBO 0.0106 не означает «есть кандидат»: при 0 candidate он лишь говорит, что in-sample лидер обычно остаётся выше медианы OOS в этой матрице (в основном за счёт устойчиво разных по знаку столбцов).

### Сверка с аудитом S (HOME-52)

Расхождение воспроизведено и объяснено составом данных, а не кодом.

**Что делал S:** лоадер `~/.capy/work/audit_S.py` берёт только `candles/{SYM}_{tf}_6mo.json`, иначе `candles/{SYM}_{tf}_2mo.json`; 4h — агрегацией из этого 1h; 15m — `candles/{SYM}_15m_5d.json`; 1d — `candles/{SYM}_1d_6mo.json`; funding=[]; `run_registry(resamples=200, write=False)`. При точном повторении этого состава у меня получились ровно цифры S: **0 candidate / 19 rejected / 39 insufficient**, `pbo=0.4263`, `sr0=0.183713`, `v_sr=0.00620285`, `T=187`.

**Что делал я:** 1h/4h — слияние `lock/{SYM}_1h_2y.json` + `candles/{SYM}_1h_*` (10 символов, ~2 года, 121 216 баров 1h); 15m и 1d — те же файлы, что у S. Отсюда 0/22/36, `pbo=0.0106`, `sr0=0.17428`, `v_sr=0.0055822`, `T=744`.

**Какие гипотезы перешли между статусами (3, все S insufficient → мой rejected):**

| id | S: n / n_oos / avg_r_net | мой прогон: n / n_oos / avg_r_net | причина |
|---|---|---|---|
| `h1_xau_gold_breakout` | 28 / 9 / -0.1946 (XAUUSD 1h 2 мес) | 341 / 103 / +0.1686 (2 года) | S недобрал MIN_N=30/MIN_OOS_N=20; на 2 месяцах знак отрицательный, на 2 годах положительный |
| `h1_xau_gold_breakout_retest` | 23 / 7 / -0.0834 (XAUUSD 1h 2 мес) | 310 / 93 / +0.1881 (2 года) | то же |
| `h4_ema_pullback_swing` | 40 / 12 / +0.0926 (4h 6 мес) | 294 / 89 / -0.1784 (2 года) | S недобрал n_oos=12<20; на 6 месяцах знак положительный, на 2 годах отрицательный |

Других переходов нет: 19 rejected S — подмножество 22 rejected моего прогона. На XAUUSD/DAX/BTCUSD у S было только 2 месяца 1h (923/370/1466 баров) против 2 лет у меня.

**Почему PBO 0.4263 против 0.0106:**
- Длина дневной матрицы: T=187 дней у S (16 CSCV-блоков по ~11.7 строки) против T=744 у меня (~46.5 строки на блок). На коротком окне per-block Sharpe шумный, in-sample лидер часто не удерживается OOS → PBO ближе к 0.5. Диагностика: та же полная матрица, усечённая до последних 187 дней, даёт PBO ≈0.38 (близко к 0.4263 S-матрицы), т.е. длина окна — главный драйвер.
- Состав лидеров: у S в топе по Sharpe короткие 5-дневные M15-гипотезы (`m15_donchian20_london` 0.144, `m15_donchian20_wide_maker` 0.120, `m15_choch_fvg_fade_2r` 0.084) — они не переносятся OOS; у меня в топе 2-летние XAU-гипотезы (`h1_xau_gold_breakout_retest` 0.077, `h1_xau_gold_breakout` 0.074) и `m15_donchian20_london` 0.072 — устойчиво положительный XAU-край на 2 годах держит in-sample лидера выше медианы OOS, поэтому PBO падает до 0.0106.
- `V[SR]` и `SR0` меняются вслед за составом столбцов: 0.00620 → 0.00558 и 0.1837 → 0.1743.

Вывод сверки: код движка и `run_registry` дают одинаковый результат на одинаковых данных; разница 19/39 vs 22/36 и PBO 0.426 vs 0.011 — целиком следствие того, что S считал 1h/4h по 6 мес (XAU/DAX/BTC — 2 мес), а я — по 2 годам из `lock`. Для XAU это меняет даже знак net R, что подтверждает: 2-месячное окно для вердиктов непригодно, а PBO чувствителен к длине T и неоднородности окон (см. P1-2).

## 5. Вывод: кто бьёт свой random-baseline

Сырой `p<=0.05` (до поправки на 58 гипотез) у 6 гипотез; после BH-FDR по baseline ни одна не проходит (min q=0.0962):

| id | n | avg_r_net | random mean | p | статус | комментарий |
|---|---:|---:|---:|---:|---|---|
| `h1_nowick_retest_liquidity` | 3082 | -0.1072 | -0.2647 | 0.0050 | rejected | бьёт random, но net R отрицательный: издержки/исполнение съедают edge |
| `h1_nowick_retest_liquidity_be05` | 3325 | -0.1240 | -0.2653 | 0.0050 | rejected | бьёт random, но net R отрицательный |
| `h1_xau_gold_breakout` | 341 | 0.1686 | -0.0138 | 0.0199 | rejected | положительный net R, бьёт random; rejected: q=0.34, DSR≈0, один символ XAUUSD (гейт 6/10 непроходим) |
| `h1_xau_gold_breakout_retest` | 310 | 0.1881 | -0.7987 | 0.0050 | rejected | положительный net R, бьёт random; rejected: q=0.34, DSR≈0, один символ XAUUSD |
| `m15_choch_fvg_fade_2r` | 42 | 0.2536 | -0.0367 | 0.0100 | insufficient | положительный net R, бьёт random; insufficient: n=42, n_oos=13<20, 15m-данные 5 дней |
| `m15_donchian20_london` | 20 | 0.6054 | 0.0390 | 0.0100 | insufficient | положительный net R, бьёт random; insufficient: n=20<30, n_oos=6<20, 15m-данные 5 дней |

**Итог (без опоры на битый 1d-кэш):** ни одна из 58 гипотез не является `candidate`; ни одна не проходит random-baseline с поправкой на множественность. 4 гипотезы с положительным net R бьют свой random-baseline на сыром p<=0.05, но не проходят гейты (2 XAUUSD-only — из-за гейта 6/10 и DSR/FDR; 2 M15 — из-за малой выборки 5 дней). 2 nowick-гипотезы бьют random-baseline, оставаясь убыточными после издержек. Для 14 гипотез baseline не существует, потому что нет сделок (нет volume, funding, 200 баров D1 или сигналов на 5 днях 15m).

**Дальше:** первый тест на чистых данных от D (HOME-54) — TSMOM H1 2y, 12 предзарегистрированных вариантов (lookback 24–240 баров, 10 символов, vol-scaling, random baseline, издержки, DSR/PBO). Гипотезы уже оформлены новыми файлами `hypotheses/h1_tsmom_*.json` с `registered_at=2027-01-02` до первого прогона (существующие 58 не менялись): `tsmom` entry (знак `close/close[lookback]-1`), стоп 1.5×ATR14, `target=none` (только стоп/таймаут), `vol_scaling={vol_target:0.10, ewma_com:60, cap:2.0}` (EWMA(COM=60) H1, аннуализация 365×24, вес применяется к gross/cost/net R). Прогон одной командой после данных D: `bash ops/run_tsmom.sh` (readiness-check → hypotheses run → baseline run → `var/tsmom_summary.json` + upsert в `docs/audit/TRIALS.csv`).

