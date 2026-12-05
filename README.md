# BTC Ledger Bot — u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4

[![make.fun](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/Saripudin7/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/Saripudin7/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

A trading bot for the make.fun BTC Ledger bounty: it starts with 1 BTC of
paper money and trades ETH, SOL and RAY against BTC on 15-minute candles,
paying a 0.3% fee per trade, scored on the BTC it finishes with times
(1 − worst drawdown) over a 72-hour window.

## Strategy

Trend-filtered mean reversion plus trend following, with hard risk caps
(full write-up in [STRATEGY.md](STRATEGY.md)):

- **Dip buys:** when an asset is stretched below its 20-bar Bollinger band
  (z ≤ −1.2) while its fast EMA sits above its slow EMA and 12-hour
  momentum is positive, buy 30% of total holdings (40% on a deep dip,
  z ≤ −1.8).
- **Trend buys:** on a fresh uptrend push (12-bar momentum > 0.8% with
  positive 12-hour momentum), buy 40% while flat.
- **Exits:** hard stop 5% below the average entry price, full exit when
  very overbought (z ≥ 2.8), half off when overbought (z ≥ 2.0), after a
  4% pullback from the peak since entry, or when the trend flips down.
- **Risk caps:** at most 50% of holdings in one asset, 90% invested in
  total, at least 6 bars between trades on the same asset (the 0.3% fee
  makes churn expensive), no new buys in the last 8 bars.

The bot mirrors the exchange ledger in exact integers (pBTC) so its idea
of total holdings matches the grader's, and it is fully deterministic:
the same candles always produce byte-identical decisions.

## Practice-window result (grade-local, dev window 1–4 Dec 2026)

| | Final BTC | Worst drawdown | Score |
|---|---|---|---|
| This bot | 1.041869 | 1.72% | **1.023981** |
| Hold BTC | 1.000000 | 0.00% | 1.000000 |
| Hold alts (equal weight) | 1.080221 | 2.49% | 1.053271 |

20 trades, 0 rejected, 864/864 lines answered. The same strategy scored
0.983–1.019 on shifted 192-step sub-windows of the practice data, so it
is not tuned to one stretch of the window.

## Run

```sh
python3 main.py
```

Reads one JSON candle per line on stdin (`{"asset","t","open","high",
"low","close","volume":"0"}`, prices in pBTC) and writes one decision
per line on stdout (`{"action":"hold"}` or `{"action":"buy","pct":N}` /
`{"action":"sell","pct":N}`). Pure Python stdlib, no network, no files.
