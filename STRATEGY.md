# Strategy

## The game

The bot starts with 1 BTC and trades ETH, SOL and RAY quoted in BTC on
15-minute candles (288 steps, 72 hours). Every trade pays a 0.3% fee and
must be 20–100% of total holdings; fills happen at the next candle's
open. The score is **final BTC × (1 − worst drawdown)**, so a strategy
has to do two things at once: grow the BTC pile and avoid giving it
back. A bot that never trades scores exactly 1.0 (holding BTC), so
trading has to earn its fees.

## What the data looks like

On the practice window (1–4 Dec 2026) the three alt/BTC ratios were
flat to slightly down for the first two thirds, then rallied +9–12% in
the last third. A 15-minute bar moves only ~0.3–0.5% on average, so one
round trip (0.6% in fees) costs roughly one and a half bars of noise:
frequent trading bleeds out, and only multi-percent moves are worth
chasing. That sets the whole design: few trades, meaningful size, wide
exits.

## Indicators (per asset, on log closes in pBTC)

- **EMA 12 / EMA 48** — the trend filter. Uptrend = fast EMA above slow.
- **Bollinger z-score, 20 bars** — how stretched the price is versus its
  own recent range.
- **Momentum 12 bars (3h) and 48 bars (12h)** — confirms the trend is
  real and not a one-bar spike.
- **One-bar return** — vetoes dip buys in a freefall (a single bar down
  more than 1%).

Nothing is fitted to the practice window: every threshold is a round,
textbook value, and the strategy was checked on shifted 192-step
sub-windows of the practice data as well as the full window.

## Entries

After a 48-bar warmup (the slow EMA needs history), at most one trade
per asset per 6 bars:

1. **Dip buy (30% of holdings):** z ≤ −1.2, uptrend, 12h momentum
   positive, no freefall bar. Buys the dip only when the trend is still
   up — never catches a falling knife.
2. **Strong dip buy (40%):** z ≤ −1.8 under the same trend conditions.
3. **Trend buy (40%, only when flat):** uptrend with 12-bar momentum
   above +0.8% and 12h momentum above +0.5%, price not already
   overbought (z < 1.0).

Exposure caps: at most 50% of total holdings in one asset, at most 90%
invested overall. Sizes are capped down (never below the 20% minimum)
when a cap would be breached.

## Exits (checked before entries, every bar)

1. **Hard stop:** close 5% below the volume-weighted average entry
   price → sell 100%.
2. **Very overbought:** z ≥ 2.8 → sell 100%.
3. **Overbought:** z ≥ 2.0 → sell 50%.
4. **Trailing give-back:** close 4% below the highest close since
   entry → sell 50%.
5. **Trend flip:** fast EMA below slow EMA with 12-bar momentum below
   −1.5% → sell 50%.
6. **Stale position:** held over 144 bars (36h) with negative 12h
   momentum → sell 50%.

No new buys in the last 8 bars: an order placed that late barely fills
and would be liquidated at the close anyway.

## Bookkeeping

The bot never sees its balance — it is not in the input. So it mirrors
the exchange ledger itself, in exact integers: BTC balance in pBTC,
positions in 10^-12 units, pending orders settled at the next candle's
open with the 0.3% fee, sells that ask for more than the position
closing the whole position. Total holdings E is the BTC balance plus
every position valued at its latest close, exactly as the grader
computes it. That is what sizes every trade.

## Determinism

Pure Python stdlib, no randomness, no clock, no network, no file
access. Two runs on the same candles produce byte-identical decisions
(verified: 864/864 lines identical), which the grader requires.
