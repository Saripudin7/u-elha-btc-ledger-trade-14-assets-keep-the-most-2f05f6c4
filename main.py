#!/usr/bin/env python3
"""BTC Ledger bot: trades ETH, SOL and RAY against BTC on 15-minute candles.

Strategy (see STRATEGY.md for the full write-up): trend-filtered
mean reversion plus trend following, with hard risk caps.

  * Per asset we track log closes and compute a fast/slow EMA pair
    (12 / 48 bars), a 20-bar Bollinger band (z-score) and short/long
    momentum (12 / 48 bars).
  * Buy the dip when the price is stretched below its band while the
    trend is not down, or join an uptrend on a momentum push.
  * Sell on overbought stretch, trend flip, trailing give-back, or a
    hard stop-loss below the average entry price.
  * Position sizes are small (25-30% of total holdings per trade),
    total exposure is capped, and a cooldown between trades on the
    same asset keeps the 0.3% fee from eating the edge.

The bot mirrors the exchange ledger in integers (pBTC, 10^-12 units)
so its idea of total holdings E matches the grader's: fills happen at
the next candle's open with the 0.3% fee, sells that ask for more than
the position holds close the whole position.

Pure Python stdlib. No randomness, no wall clock, no network, no file
access: the same input always produces byte-identical output.
"""

import json
import math
import sys

START_PBTC = 1_000_000_000_000
SCALE = 10 ** 12
FEE_NUM = 9970          # 0.3% fee: keep 9970 / 10000
FEE_DEN = 10000

ASSETS = ("ETH", "SOL", "RAY")
TOTAL_STEPS = 288       # fixed by the competition rules (dev and final)

# --- Strategy parameters: round, textbook values, not tuned to any window.
EMA_FAST = 12
EMA_SLOW = 48
BB_LEN = 20
WARMUP = 48             # bars of history before the first trade
COOLDOWN = 6            # bars between two trades on the same asset
ENDGAME_BARS = 8        # no new buys in the last bars of the window

DIP_Z = -1.2            # buy the dip below this z-score
STRONG_DIP_Z = -1.8     # stronger dip: slightly bigger size
OVERBOUGHT_Z = 2.0      # take half off above this z-score
VERY_OVERBOUGHT_Z = 2.8  # exit fully above this z-score
TREND_MOM = 0.008       # 12-bar log momentum that counts as a push
TREND_MOM48 = 0.005     # 48-bar log momentum confirming the trend
FLIP_MOM = -0.015       # 12-bar log momentum that counts as a flip
FREEFALL_BAR = -0.01    # one-bar drop that vetoes a dip buy
STOP_LOSS = 0.05        # exit fully 5% below the average entry price
TRAIL_GIVEBACK = 0.04   # take half off after a 4% pullback from peak
TIME_STOP_BARS = 144    # stale position + negative long momentum: trim

BUY_PCT_DIP = 30
BUY_PCT_STRONG_DIP = 40
BUY_PCT_TREND = 40
SELL_PCT_TRIM = 50
SELL_PCT_FULL = 100

MAX_ASSET_PCT = 50      # cap on one asset's value, % of total holdings
MAX_TOTAL_PCT = 90      # cap on all positions together, % of total holdings


def value_pbtc(qty, price_pbtc):
    """floor(qty * price / 10^12): value of qty (10^-12 units) at price."""
    return (qty * price_pbtc) // SCALE


class AssetState:
    """Per-asset price history, indicators and position bookkeeping."""

    def __init__(self):
        self.log_closes = []      # log of close prices (pBTC per unit)
        self.ema_fast = None
        self.ema_slow = None
        self.count = 0            # lines seen for this asset
        self.last_trade_bar = -10 ** 9
        # Position bookkeeping (mirrors the grader's ledger).
        self.qty = 0              # 10^-12 units held
        self.avg_entry = 0.0      # volume-weighted entry price (pBTC)
        self.peak_since_entry = 0.0
        self.entry_bar = -1
        self.pending = None       # ("buy", spend_pbtc, step) or
                                  # ("sell", qty, step)
        self.latest_close = 0     # latest close price (pBTC per unit)

    def update_indicators(self, close_pbtc):
        lp = math.log(close_pbtc)
        self.log_closes.append(lp)
        a_fast = 2.0 / (EMA_FAST + 1)
        a_slow = 2.0 / (EMA_SLOW + 1)
        if self.ema_fast is None:
            self.ema_fast = lp
            self.ema_slow = lp
        else:
            self.ema_fast = a_fast * lp + (1.0 - a_fast) * self.ema_fast
            self.ema_slow = a_slow * lp + (1.0 - a_slow) * self.ema_slow
        self.latest_close = close_pbtc
        if self.qty > 0 and close_pbtc > self.peak_since_entry:
            self.peak_since_entry = float(close_pbtc)

    def ready(self):
        return len(self.log_closes) >= WARMUP

    def zscore(self):
        """Bollinger z-score of the latest log close, or None."""
        n = len(self.log_closes)
        if n < BB_LEN:
            return None
        window = self.log_closes[-BB_LEN:]
        mean = sum(window) / BB_LEN
        var = sum((x - mean) ** 2 for x in window) / BB_LEN
        std = math.sqrt(var)
        if std <= 0.0:
            return 0.0
        return (self.log_closes[-1] - mean) / std

    def momentum(self, bars):
        """Log return over the last `bars` candles, or None."""
        n = len(self.log_closes)
        if n <= bars:
            return None
        return self.log_closes[-1] - self.log_closes[-1 - bars]

    def bar_return(self):
        """Log return of the latest single candle, or None."""
        n = len(self.log_closes)
        if n < 2:
            return None
        return self.log_closes[-1] - self.log_closes[-2]


class Bot:
    def __init__(self):
        self.btc = START_PBTC
        self.assets = {a: AssetState() for a in ASSETS}
        self.t0 = None
        self.step = 0

    # -- ledger ---------------------------------------------------------

    def total_holdings(self):
        total = self.btc
        for a in ASSETS:
            st = self.assets[a]
            if st.qty > 0 and st.latest_close > 0:
                total += value_pbtc(st.qty, st.latest_close)
        return total

    def pending_buy_spend(self):
        spend = 0
        for a in ASSETS:
            p = self.assets[a].pending
            if p is not None and p[0] == "buy":
                spend += p[1]
        return spend

    def apply_fill(self, st, open_pbtc):
        """Settle a pending order for this asset at this candle's open."""
        p = st.pending
        if p is None:
            return
        kind, amount, _step = p
        st.pending = None
        if kind == "buy":
            spend = amount
            if spend > self.btc:
                return  # rejected: not enough BTC (should not happen)
            qty = ((spend * FEE_NUM // FEE_DEN) * SCALE) // open_pbtc
            if qty <= 0:
                return  # rejected at the fill, takes no BTC
            self.btc -= spend
            new_qty = st.qty + qty
            if new_qty > 0:
                st.avg_entry = (
                    st.avg_entry * st.qty + float(open_pbtc) * qty
                ) / new_qty
            st.qty = new_qty
            if st.entry_bar < 0:
                st.entry_bar = st.count
            st.peak_since_entry = max(st.peak_since_entry, float(open_pbtc))
        else:  # sell
            qty = min(amount, st.qty)
            if qty <= 0:
                return
            proceeds = value_pbtc(qty, open_pbtc) * FEE_NUM // FEE_DEN
            self.btc += proceeds
            st.qty -= qty
            if st.qty == 0:
                st.avg_entry = 0.0
                st.peak_since_entry = 0.0
                st.entry_bar = -1

    # -- decisions ------------------------------------------------------

    def decide(self, asset, st):
        """Return a decision dict for this line's asset."""
        if not st.ready():
            return {"action": "hold"}
        total = self.total_holdings()
        if total <= 0:
            return {"action": "hold"}

        z = st.zscore()
        mom12 = st.momentum(12)
        mom48 = st.momentum(48)
        r1 = st.bar_return()
        if z is None or mom12 is None or mom48 is None or r1 is None:
            return {"action": "hold"}

        uptrend = st.ema_fast >= st.ema_slow
        cooled = (st.count - st.last_trade_bar) >= COOLDOWN
        endgame = self.step >= TOTAL_STEPS - ENDGAME_BARS

        # --- exits first: protect what we hold -------------------------
        if st.qty > 0:
            pos_value = value_pbtc(st.qty, st.latest_close)
            # Hard stop: 3.5% below the average entry price.
            if st.latest_close < st.avg_entry * (1.0 - STOP_LOSS):
                return self._sell(st, total, SELL_PCT_FULL)
            # Very overbought: exit fully.
            if z >= VERY_OVERBOUGHT_Z:
                return self._sell(st, total, SELL_PCT_FULL)
            # Overbought: trim half.
            if z >= OVERBOUGHT_Z:
                return self._sell(st, total, SELL_PCT_TRIM)
            # Trailing give-back from the peak since entry.
            if (
                st.peak_since_entry > 0
                and st.latest_close < st.peak_since_entry * (1.0 - TRAIL_GIVEBACK)
            ):
                return self._sell(st, total, SELL_PCT_TRIM)
            # Trend flipped down with negative short momentum.
            if not uptrend and mom12 < FLIP_MOM:
                return self._sell(st, total, SELL_PCT_TRIM)
            # Stale position drifting down over the long window.
            if (
                st.entry_bar >= 0
                and (st.count - st.entry_bar) > TIME_STOP_BARS
                and mom48 < 0.0
            ):
                return self._sell(st, total, SELL_PCT_TRIM)
            # Hold the rest; entries below may still add (dip buys).
            if pos_value * 100 >= MAX_ASSET_PCT * total:
                return {"action": "hold"}

        # --- entries ----------------------------------------------------
        if not cooled or endgame:
            return {"action": "hold"}

        total_pos_value = sum(
            value_pbtc(self.assets[a].qty, self.assets[a].latest_close)
            for a in ASSETS
            if self.assets[a].qty > 0
        )
        if total_pos_value * 100 >= MAX_TOTAL_PCT * total:
            return {"action": "hold"}

        pct = 0
        if z <= STRONG_DIP_Z and uptrend and mom48 > 0.0:
            pct = BUY_PCT_STRONG_DIP
        elif z <= DIP_Z and uptrend and mom48 > 0.0 and r1 > FREEFALL_BAR:
            pct = BUY_PCT_DIP
        elif (
            st.qty == 0
            and uptrend
            and mom12 > TREND_MOM
            and mom48 > TREND_MOM48
            and z < 1.0
        ):
            pct = BUY_PCT_TREND
        if pct == 0:
            return {"action": "hold"}

        # Respect the per-asset and total exposure caps.
        pct = self._cap_buy_pct(asset, st, total, total_pos_value, pct)
        if pct < 20:
            return {"action": "hold"}
        return self._buy(st, total, pct)

    def _cap_buy_pct(self, asset, st, total, total_pos_value, pct):
        """Shrink pct so the caps hold; returns an integer pct (maybe <20)."""
        room_asset = MAX_ASSET_PCT * total // 100 - value_pbtc(
            st.qty, st.latest_close
        )
        room_total = MAX_TOTAL_PCT * total // 100 - total_pos_value
        room = min(room_asset, room_total)
        if room <= 0:
            return 0
        # spend = floor(total * pct / 100) must stay <= room.
        max_pct = room * 100 // total
        return min(pct, max_pct)

    def _buy(self, st, total, pct):
        spend = total * pct // 100
        if spend <= 0:
            return {"action": "hold"}
        if spend > self.btc - self.pending_buy_spend():
            return {"action": "hold"}
        st.pending = ("buy", spend, st.count)
        st.last_trade_bar = st.count
        return {"action": "buy", "pct": int(pct)}

    def _sell(self, st, total, pct):
        if st.qty <= 0 or st.latest_close <= 0:
            return {"action": "hold"}
        amount = (total * pct // 100) * SCALE // st.latest_close
        if amount <= 0:
            return {"action": "hold"}
        qty = min(amount, st.qty)
        st.pending = ("sell", qty, st.count)
        st.last_trade_bar = st.count
        return {"action": "sell", "pct": int(pct)}

    # -- main loop ------------------------------------------------------

    def run(self):
        out = sys.stdout
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
                asset = msg["asset"]
                open_p = int(msg["open"])
                close_p = int(msg["close"])
            except (ValueError, KeyError, TypeError):
                out.write('{"action":"hold"}\n')
                out.flush()
                continue
            if asset not in self.assets:
                out.write('{"action":"hold"}\n')
                out.flush()
                continue
            st = self.assets[asset]
            if self.t0 is None:
                try:
                    self.t0 = int(msg["t"])
                except (ValueError, KeyError, TypeError):
                    self.t0 = 0
            try:
                self.step = (int(msg["t"]) - self.t0) // 900000
            except (ValueError, KeyError, TypeError):
                pass
            st.count += 1
            # A pending order fills at this candle's open when it was
            # decided on the previous step; if this asset skipped a
            # step the order never filled and is dropped.
            if st.pending is not None:
                if st.count - st.pending[2] == 1:
                    self.apply_fill(st, open_p)
                elif st.count - st.pending[2] > 1:
                    st.pending = None
            st.update_indicators(close_p)
            decision = self.decide(asset, st)
            out.write(json.dumps(decision, separators=(",", ":")) + "\n")
            out.flush()


def main():
    Bot().run()


if __name__ == "__main__":
    main()
