# Lock / reversal-flip experiments (2026-12-15)

Paper-only research. No broker connection, no orders.

## What was tested

Two variants on 2 years of H1 bars (Yahoo, 10 instruments; results below for
EURUSD, GBPJPY, XAUUSD, BTCUSD):

1. `lock_grid.py` — grid lock: after `step` against the net, add the next lot
   from the sequence; when winners cover losers + target, either close
   everything (`close_all`) or close only the losers and trail the winners
   (`keep_winners`).
2. `flip_lock.py` — the discretionary sequence from the brief: open a base
   leg; at each opposite reversal signal open a larger leg; the previous leg
   becomes a hedge with a breakeven stop at its entry; the basket is trailed
   to a minimum plus and hard-stopped at a fixed loss.

Lot sequence: `0.01, 0.03, 0.05, 0.08, 0.13, 0.21, 0.34`.
Costs: spread + $7/lot round-trip commission; swap 0 by default (sensitivity
only). Balance $10,000, leverage 1:100, hedged margin (larger side). H1
resolution: grid levels trigger on high/low, cover/trail/hard-stop on bar
close. Tick results will be worse around gaps.

Reversal sources in `flip_lock.py`:

- `oracle` — exact H1 swing high/low, executed at the next open. Look-ahead:
  an upper bound, not a tradable result.
- `lagged` — the same swing confirmed `k` bars later.
- `ema` — fast/slow EMA cross, a plain trend flip.

## Results (2y, $10k, hard stop $40)

Frequent swings (`k=2`, min gap 6 bars, min move 0.5 ATR):

| symbol | signal | cycles | win% | required win% | avg win | avg loss | PF | PnL |
|---|---|---|---|---|---|---|---|---|
| EURUSD | oracle | 135 | 64.4 | 81.7 | 3.98 | 17.76 | 0.41 | -506 |
| GBPJPY | oracle | 124 | 67.7 | 69.1 | 5.27 | 11.80 | 0.94 | -29 |
| XAUUSD | oracle | 720 | 72.4 | 51.3 | 19.70 | 20.76 | 2.48 | +6133 |
| BTCUSD | oracle | 621 | 72.8 | 68.4 | 8.97 | 19.37 | 1.24 | +780 |
| EURUSD | lagged | 83 | 59.0 | 70.6 | 7.23 | 17.33 | 0.60 | -235 |
| GBPJPY | lagged | 103 | 64.1 | 71.0 | 6.12 | 14.98 | 0.73 | -150 |
| XAUUSD | lagged | 710 | 56.1 | 59.1 | 20.58 | 29.73 | 0.88 | -1083 |
| BTCUSD | lagged | 495 | 66.3 | 74.9 | 9.26 | 27.59 | 0.66 | -1571 |

Major reversals only (`k=10`, min gap 48 bars, min move 2.0 ATR):

| symbol | signal | cycles | win% | required win% | PnL | max DD |
|---|---|---|---|---|---|---|
| EURUSD | oracle | 70 | 84.3 | 81.1 | +47 | 1.0% |
| GBPJPY | oracle | 81 | 88.9 | 82.5 | +177 | 0.9% |
| XAUUSD | oracle | 136 | 88.2 | 36.9 | +2567 | 0.7% |
| BTCUSD | oracle | 219 | 94.5 | 70.6 | +1702 | 0.9% |
| EURUSD | lagged | 43 | 76.7 | 84.8 | -92 | 1.6% |
| GBPJPY | lagged | 56 | 78.6 | 71.7 | +96 | 1.1% |
| XAUUSD | lagged | 136 | 61.0 | 65.8 | -353 | 4.3% |
| BTCUSD | lagged | 206 | 73.8 | 72.4 | +102 | 3.1% |

Zero-cost check (spread and commission set to 0): EURUSD still loses with
perfect `k=2` timing (-399) and with lagged timing (-221); GBPJPY lagged
still loses (-96). So costs are not the main killer; the reversal timing is.

## What the numbers mean

The break-even win rate for a cycle is

```
required_win_rate = avg_loss / (avg_win + avg_loss)
```

With a $1-5 minimum plus and a $40 hard stop, the average loss is much larger
than the average win. EURUSD oracle: $3.98 win vs $17.76 loss → 81.7% needed,
64.4% delivered. The lock does not change that ratio; it only changes the
shape of the distribution: many small wins, rare large losses. The rare large
loss is not capped at the hard stop either — a gap through it realises more
(the worst XAU cycle lost $289 against a $40 stop).

The oracle numbers are an upper bound. The gap between oracle and lagged is
the timing edge a real rule must supply. A two-bar confirmation already turns
most of the edge into a loss. On XAU/BTC the oracle profit is mostly a
single-leg trend ride, not the lock: only 41-104 flips across 720/621 cycles.

## What would make it viable

1. A reversal rule with a **measured hit rate above the required win rate** on
   a held-out period, not a feeling. The rule must be selective: `k=2` noise
   is a cost generator, `k=10` major swings are closer to the brief.
2. Flip only when the old leg is in profit (`--flip-min-profit`), otherwise the
   new larger leg is opened against an already losing position.
3. Hard caps: max legs, max total lots, max margin use, hard stop per cycle.
   Size the sequence so a gap through the stop is ≤ 1-2% of equity.
4. Do not scale after a losing call. The sequence is a convexity bet on
   reversal timing; a wrong call at 0.34 lots is the tail.
5. Demo first. A 2-year H1 simulation is a filter, not validation.

## MetaTrader 5 plan

Feasible, but the EA is the executor, not the edge.

- **Account:** MT5 hedging mode only. On a netting account the legs do not
  exist; the broker nets them and the breakeven exits are impossible. Check
  the broker's margin rules for hedged positions and FIFO/close-by rules.
- **Split:** Python stays research/analytics (signals, validation, journal).
  MQL5 EA does order lifecycle: open leg, place breakeven stop on the previous
  leg, trail the basket, hard stop, max legs, margin cap.
- **Signal input:** either a coded rule (must pass the validation above) or a
  manual signal (button/Telegram) that the EA executes. Pure discretion cannot
  be backtested; the EA can only replay it forward.
- **State:** persist legs, sequence index, BE targets, magic number, cycle id
  to a file/global variables; restore after restart/reconnect. A missed leg in
  a fast market turns the hedge into a naked position.
- **Execution details:** symbol suffix, lot step/min/max, stops level, freeze
  level, spread filter, slippage, partial fills, requotes, swap, commission.
- **Validation:** MT5 Strategy Tester on real ticks, then demo 3-6 months with
  planned-vs-actual fill comparison, then small live. Do not port the whole
  Python stack into MQL5; keep the research loop in Python.

## Reproduce

```bash
/root/venvs/ld/bin/python lock_grid.py --symbols EURUSD,GBPJPY,XAUUSD,BTCUSD \
  --balance 10000 --max-loss 40 --cover-mode close_all

/root/venvs/ld/bin/python flip_lock.py --symbols EURUSD,GBPJPY,XAUUSD,BTCUSD \
  --signals oracle,lagged,ema --balance 10000 --max-loss 40

/root/venvs/ld/bin/python flip_lock.py --symbols EURUSD,GBPJPY \
  --signals oracle,lagged --swing-k 10 --min-gap 48 --min-move 2.0
```

Data cache: `.cache/lock/<SYMBOL>_1h_2y.json` (gitignored).
