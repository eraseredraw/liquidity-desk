# Signal research (2026-12-15)

Material for further analysis, not a verdict to deploy. Every table below has
the same structure: what it measures, where the evidence conflicts, how the
conflict resolves, and why the next step follows from it.

Data: 2 years of H1 bars (Yahoo), 10 instruments. Costs from `lock_grid.SPECS`:
spread 1.2–30 pips-equivalent, commission $7/lot round trip. All tests use a
70/30 time split: the first 70% is train, the last 30% is hold-out. Nothing is
optimised on the hold-out.

Reproduce:

```bash
/root/venvs/ld/bin/python reversal_lab.py --stage quality  --symbols all --horizon 24
/root/venvs/ld/bin/python reversal_lab.py --stage payoff   --symbols all --tp 1,2,3,4 --sl 1.0
/root/venvs/ld/bin/python trend_lab.py    --symbols all --rule st10x2 --sl-atr 1 --tp-atr 4 --risk 0.5 --per-symbol
/root/venvs/ld/bin/python trend_lab.py    --symbols all --rule st10x2 --tf 4 --sl-atr 1.5 --tp-atr 6
/root/venvs/ld/bin/python reversion_lab.py --symbols all --lookbacks 6,12,24 --levels 2,3
/root/venvs/ld/bin/python pattern_lab.py  --symbols all --forward 12
```

---

## Table 1 — symmetric barrier, ±1 ATR, 9 entry rules

What it measures: after a signal, does price reach +1 ATR before −1 ATR?
Horizon 24 bars. This is the cleanest test of *direction*: the payoff is
symmetric, so only hit rate matters.

| symbol | rule range | hit rate | events |
|---|---|---|---|
| EURUSD | donch/supertrend/BOS/EMA/squeeze/pullback | 44–51% | 128–1314 |
| GBPJPY | same | 45–51% | 154–1243 |
| XAUUSD | same | 45–50% | 112–1145 |
| BTCUSD | same | 46–52% | 193–1710 |

**Conflicts.**
1. The spread between the best and worst rule is 7–8 points, but no rule is
   consistently on top: `bos5` is 50.6% on EURUSD and 45.8% on XAUUSD;
   `st10x2` is 49.4% on EURUSD and 51.1% on BTCUSD. There is no stable ordering.
2. BTCUSD `ema20_50_atr` shows 52.5%, the only number above 52%. But the same
   rule is 44.3% on EURUSD and 46.5% on GBPJPY — the sign flips by symbol.

**Analysis.** 45–52% at a symmetric barrier is a coin flip with a selection
noise band of roughly ±2 points at n≈150 and ±1 point at n≈1000. The one
52.5% reading sits at n=183, i.e. inside the noise band. Nineteen rules × four
symbols × nine strategies is 36 cells: one reading at +2σ is expected by
chance, not evidence.

**Decision.** No indicator-based H1 rule in this family is an entry edge.
Building the flip on top of any of them means paying costs for a coin flip.
So: do not deploy a rule from Table 1, and do not tune these parameters
further — tuning a coin flip produces a curve-fitted coin flip.

---

## Table 2 — payoff grid: target 1, 2, 3, 4 ATR vs stop 1 ATR

What it measures: same signals, but letting winners run. Expectancy per trade
in ATR units, net of costs. 360 runs, 10 symbols.

| rule | tp/sl | train exp | test exp | positive train | positive test |
|---|---|---|---|---|---|
| st10x2 | 4/1 | +0.109 | +0.129 | 7/10 | 7/10 |
| bos5 | 4/1 | +0.083 | +0.048 | 8/10 | 6/10 |
| st10x2 | 3/1 | +0.043 | +0.081 | 5/10 | 6/10 |
| st10x3 | 4/1 | +0.028 | +0.031 | 5/10 | 5/10 |
| st10x2 | 1/1 | −0.073 | −0.076 | 3/10 | 5/10 |
| donch48_buf | 1/1 | +0.004 | −0.116 | 6/10 | 4/10 |

**Conflicts.**
1. At 1:1 everything loses; at 4:1 the same signals earn +0.1 ATR. The signal
   did not change — only the payoff. That contradicts Table 1, which says the
   signal has no direction.
2. Within 4:1 the ranking is unstable between slices: `donch24` 4/1 is +0.074
   train but −0.035 test; `pull_ema100` 4/1 is +0.138 train, −0.031 test.

**Analysis.** Table 2 does not contradict Table 1 — it completes it. With a 4:1
payoff you need only 20–25% accuracy, and a coin flip supplies 50% directional
accuracy minus costs, so any positive drift whatsoever turns positive. The
drift is real but tiny, and it lives in the fat right tail, which is
concentrated in two instruments (XAU, BTC) and in a handful of months. That is
why the winner changes when the slice changes: you are measuring *when the
trend happened*, not the quality of the rule.
The honest reading: 4:1 does not give the signal an edge, it makes the cost of
a wrong call small enough that a near-zero drift can survive.

**Decision.** If anything is deployed from this table it must be the payoff
shape (stop 1 ATR, target 3–4 ATR), never the claim that a particular rule
predicts direction. And it must be validated as a portfolio, because
per-symbol expectancy at n≈100–400 is not separable from noise.

---

## Table 3 — portfolio: st10x2, stop 1 ATR, target 4 ATR, risk 0.5%/trade

What it measures: the shape from Table 2 as an actual account — one position
per symbol, equity-based sizing, all 10 instruments.

| slice | trades | win | PF | PnL | max DD |
|---|---|---|---|---|---|
| full | 3729 | 26.5% | 1.02 | +47.4% | **54.7%** |
| train | 2634 | 26.2% | 1.00 | +3.5% | 37.1% |
| test | 1100 | 27.0% | 1.08 | +49.8% | 47.4% |

Per symbol, full period: USDJPY +2502, XAUUSD +4578, BTCUSD +2212, DAX +313;
AUDUSD −2283, USDCHF −1117, EURJPY −986, EURUSD −219, GBPUSD −116, GBPJPY −147.

**Conflicts.**
1. PF 1.02 and +47% looks like a working system, but 6 of 10 symbols lose
   money. The profit is 2.4 concentrated positions, not a portfolio edge.
2. Train +3.5% vs test +49.8%: the hold-out is *better* than the training set,
   which is the opposite of overfitting and therefore suspicious in the other
   direction — it means a trend arrived in the last 7 months, not that the rule
   generalises. XAUUSD alone accounts for +4339 of the +4980 test PnL (87%).

**Analysis.** A 55% drawdown at 0.5% risk per trade means the equity curve is
not a sum of small independent bets: positions across correlated FX pairs fire
together, so effective risk per event is several times 0.5%. PF 1.02 with 3729
trades is indistinguishable from zero after slippage, which the H1 bar
simulation does not model. And 87% concentration in one symbol means the test
result is a statement about gold in 2026, not about the system.

**Decision.** Do not trade this basket. If this shape is kept at all, it is a
two-instrument research sleeve (XAUUSD, BTCUSD) with an explicit correlation
cap, and it must be judged on the next 3 months of forward data, not on this
backtest. Reason: the numbers that would justify deployment (PF > 1.2 with
DD < 20% and no symbol above 40% of PnL) are not there.

---

## Table 4 — higher timeframe (H4) is worse, not cleaner

What it measures: the same rule on 4-hour bars, where noise should be lower.

| stop/target | trades | PF | PnL | max DD | test PF |
|---|---|---|---|---|---|
| 1.5 / 6 ATR | 803 | 0.84 | −32.2% | 40.4% | 0.87 |
| 2.0 / 8 ATR | 669 | 0.90 | −15.8% | 22.9% | 0.87 |
| 1.5 / trail 0 | 756 | 0.84 | −31.8% | 54.4% | 1.20 |

**Conflict.** Textbook trend following works better on higher timeframes, and
only H1 shows a non-negative PF. The H4 test contradicts that.

**Analysis.** Three things change at H4 with the same 2-year sample: the number
of independent trends drops (803 trades vs 3729, and they overlap heavily in
time), the target in ATR terms becomes a much larger price move that is rarely
reached inside a 60-bar horizon, and the trailing variant in the last row only
looks positive in the hold-out (test PF 1.20) while losing 35% in training —
the same slice instability as Table 2, not a timeframe effect.

**Decision.** Do not move to H4 on this data. Reason: the sample cannot
separate a timeframe effect from a regime effect; a 2-year H4 test has roughly
15–25 independent trend episodes, which is not enough to conclude anything.
This question needs 10+ years of data or a different instrument basket, not
another parameter sweep.

---

## Table 5 — reversion vs momentum after an extension

What it measures: after a move of N ATR over M bars, does price come back
(reversion) or continue (momentum)? Forward K bars, in ATR units, gross and
net.

| config | side | gross | net |
|---|---|---|---|
| M=12, N=2, K=12 | reversion | −0.028 | −0.152 |
| M=12, N=2, K=12 | momentum | **+0.028** | −0.097 |
| M=24, N=3, K=24 | reversion | −0.073 | −0.201 |
| M=24, N=3, K=24 | momentum | **+0.073** | −0.056 |

Full grid (M 6/12/24, N 2/3, K 6/12/24, 10 symbols): net mean between −0.07 and
−0.32 in every one of 18 configurations; zero-cost mean between −0.14 and
+0.14 with the sign flipping between train and test.

**Conflicts.**
1. The net numbers say "strong continuation, reversion is a disaster" — that
   would be a tradable momentum signal. The zero-cost numbers say the same
   market is symmetric to within 0.07 ATR.
2. Train and test disagree on sign at M=24: −0.077 vs +0.077.

**Analysis.** The net loss is almost exactly the cost, and the gross numbers
are mirror images (+0.028/−0.028). That is the signature of a martingale with
a fee: both sides lose by the fee, neither side wins. The apparent "momentum
edge" is an artefact of subtracting a positive cost from a zero mean — it
changes the level of both rows, not their difference.

**Decision.** The premise of the flip ("price reverts after an extension") is
not supported, and its mirror image ("price continues") is not supported
either. Reason: with the fee subtracted, both are the same number. So the lock
cannot be rescued by choosing a better extension threshold; there is no
threshold where reversion beats continuation by more than costs.

---

## Table 6 — chart patterns (double top/bottom, H&S, triangle, flag)

What it measures: mechanical detectors on confirmed pivots (k=3), forward 12
bars, gross vs net, 10 symbols, ~4,400 events.

| pattern | symbols | gross | net | hit% | events |
|---|---|---|---|---|---|
| double_top | 10 | −0.067 | −0.195 | 44.7 | 804 |
| double_bottom | 10 | +0.128 | −0.005 | 49.5 | 753 |
| head & shoulders | 3 | −0.314 | −0.452 | 45.7 | 50 |
| inverse H&S | 8 | −0.222 | −0.345 | 45.5 | 150 |
| triangle | 10 | +0.128 | −0.010 | 48.8 | 2058 |
| flag | 10 | +0.001 | −0.105 | 45.3 | 573 |

Per-symbol standout: XAUUSD triangle +0.511 net, t=2.55, n=166.

**Conflicts.**
1. Triangles and double bottoms are the only patterns with positive gross
   expectancy, but their net result is ~0 — the pattern does not pay for its
   own execution.
2. One cell (XAU triangle, t=2.55) looks significant while the family average
   is zero. 6 patterns × 10 symbols = 60 tests; at t>2 you expect 2–3 hits by
   chance, and this is exactly 1.
3. H&S and inverse H&S are strongly negative, but on 50 and 150 events — not
   a sample, an anecdote.

**Analysis.** Patterns are a discretisation of price structure that the market
already prices: they select the same breakouts as `bos5`, at a later point in
the move (the neckline break happens after the pattern has formed), which is
why their gross is not better and their net is worse. The diamond top the user
asked about is not implemented: it requires a broadening-then-contracting
range, and with 2 years of H1 the detector fires a handful of times — any
result would be a story, not statistics.

**Decision.** Do not build pattern recognition as the entry edge. Reason: net
≈ 0 across 4,400 events, and the one positive cell is within the expected
multiple-comparison noise. If patterns are used at all, they are a
*confluence label* for a human decision, recorded in the journal, not a
trigger.

---

## Synthesis — where the four conflicts actually land

| # | Conflict | Resolution |
|---|---|---|
| 1 | "Rules are coin flips" vs "4:1 is positive" | Both true. No directional edge; a 4:1 payoff converts a zero drift into a small positive expectancy, concentrated in 2 symbols. |
| 2 | "PF 1.02, +47%" vs "6/10 symbols lose" | The portfolio is a bet on gold, not a system. |
| 3 | "Higher TF is cleaner" vs "H4 is worse" | Sample too small to test the question, not evidence against the question. |
| 4 | "Reversion fails" vs "momentum works" | Symmetric gross means, both lose exactly the cost. Neither works. |

The single conclusion that survives all six tables: **at H1, on these 10
instruments, with retail costs, the directional signal is not distinguishable
from zero.** The flip mechanic therefore cannot be made profitable by
improving its entry rule inside this family. It can only be made *less
destructive* by fixing its shape.

## What this means for the flip (the math from docs/LOCK.md)

The lock's shape is small win / large loss, so it needs

```
required_win_rate = avg_loss / (avg_win + avg_loss)
```

With a $1–5 minimum plus against a $40 hard stop this is 70–90%. A signal that
is 50% accurate cannot supply it, and Tables 1–6 say none of the tested
families is better than 50%. So the mechanic as specified is
mathematically rejected, not merely unproven:

- 50% accuracy + small-win/large-loss shape → guaranteed negative drift;
- 50% accuracy + large-win/small-loss shape (Table 2) → near-zero, needs
  costs to be tiny and trends to be present (Table 3);
- the difference between the two is not the signal, it is the shape.

**So the proposal is not "find a better reversal rule".** It is:

1. Keep the executor, drop the martingale core. Increasing lots after a wrong
   call multiplies a coin flip — it turns a 50% bet into a 50% bet with a
   convex tail that ends the account (already observed: one gap through a $40
   stop realised −$289).
2. Use the surviving shape: stop 1 ATR, target 3–4 ATR, one position per
   symbol, risk 0.25–0.5% per trade, hard cap on simultaneous correlated
   exposure. Judge it on forward data.
3. Put the discretionary layer where it can be measured: the manual override
   ("I opened here at X, side Y") written into the journal, with planned vs
   actual. After 50–100 of those, that dataset is the only signal source in
   this project with a chance of a real edge, because it is not derived from
   the same 2 years of H1 bars that already told us "no".
4. Before any of that, one cheap test that could still change the verdict:
   session breakouts (London 07–10 UTC, NY 13–16 UTC) on tick data from the
   MT5 demo. H1 Yahoo bars cannot show it — the effect, if it exists, is
   inside the hour, not across it.

## What would change the verdict

- A rule whose gross expectancy is > 0.2 ATR per trade in **both** slices and
  on **8 of 10** symbols. Nothing tested reaches this; the bar is stated so it
  can be checked mechanically.
- Session/time-of-day structure on tick data (planned in docs/CHECKLIST.md as
  MT5 quote export).
- A different instrument set where the fat tail is structural rather than
  episodic (index futures, crypto funding events) — out of scope for this
  account.
