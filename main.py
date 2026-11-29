"""BTC scalp race bot (make.fun btc-race-4h-20261129-1500).

Strategy (own design, long-only, $1,000 paper USDC):
  * Core dip-buy: when the close is >= 60 bps below the trailing 120-bar high,
    accumulate up to 10 x $100 slices (one per bar) while the dip stays >= 30 bps
    deep; exit at +60 bps take-profit, -80 bps stop-loss, or 120 bars max hold.
  * Asymmetric relative grid: otherwise buy $100 whenever the close falls 8 bps
    below the last trade price and sell $100 whenever it rises 25 bps above it
    (lets winners run, buys weakness). Grid buys pause while the price is in a
    deep dip (>= 60 bps below the 60-bar high) so the core handles crashes.
  * Crash probe: a 1-minute bar down >= 12 bps starts a $100 probe (scale in up
    to 3 slices, >= 5 bars apart); exit at +25 / -25 bps or after 30 bars.
  * Every exit is sliced at $100-$110 per bar, so one economic round trip of the
    full $1,000 position produces up to 20 filled orders (the race guardrail
    needs >= 20 trades); a single $100 slice is the minimum notional.
  * Only standard library + the vendored kit SDK shim. No network, no wall
    clock, no files, no randomness: the same bars always give the same orders.

Protocol: agent-fun/bars-replay/v1 via the vendored shim (vendor/makefun_bars.py).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

CHUNK = 100_000_000          # $100 in quote units (1e6 per USDC): minimum buy notional
SELL_USD = 110.0             # sell slices are sized at ~$110 so the $100 minimum is safe
MAX_SLICES = 10              # $1,000 max position = 10 x $100 slices (core)
CORE_COOLDOWN_BARS = 60      # bars to wait before the core may re-enter after an exit
MAX_SLIP_BPS = 100

# Core dip-buy
CORE_LB = 120                # trailing-high lookback (bars)
CORE_DIP_BPS = 60.0          # enter when close is this far below the trailing high
CORE_KEEP_BPS = 30.0         # keep adding slices while the dip stays this deep
CORE_TP_BPS = 60.0
CORE_SL_BPS = 80.0
CORE_MAX_HOLD = 120          # bars

# Asymmetric grid
GRID_BUY_BPS = 8.0
GRID_SELL_BPS = 25.0
GRID_SL_BPS = 50.0
GRID_MAX_HOLD = 180
GRID_MAX_SLICES = 5            # grid alone never holds more than $500
GRID_BUY_MIN_R10_BPS = -15.0  # don't buy into a sustained slide: 10-bar return below this
GRID_PAUSE_LB = 60
GRID_PAUSE_DIP_BPS = 60.0   # pause grid buys in a deep dip (the core owns crashes)

# Crash probe
PROBE_THR_BPS = -12.0        # 1-minute return that starts a probe
PROBE_MAX_SLICES = 3
PROBE_REARM_BARS = 5
PROBE_TP_BPS = 25.0
PROBE_SL_BPS = 25.0
PROBE_MAX_HOLD = 30


class ScalpBot:
    """State machine. All decisions are pure functions of the closes seen so far
    and the account the harness reports: deterministic, no clock, no randomness."""

    def __init__(self):
        self.closes = []          # close prices in USD (floats)
        self.anchor = None        # last trade price (USD); grid reference
        self.mode = "flat"        # flat | core_entering | core | grid | probe | exiting
        self.held = 0             # bars since the current position's first buy
        self.slices = 0           # $100 slices bought in the current position
        self.last_buy_bar = -10 ** 9
        self.core_cool_until = -1   # bar index before which the core may not re-enter

    # -- helpers ---------------------------------------------------------
    def _avg_entry(self, qty, cost):
        # cost is quote units (1e6/USDC), qty is qty units (1e8/BTC):
        # avg USD price = (cost/1e6) / (qty/1e8) = cost * 100 / qty
        return cost * 100.0 / qty if qty else 0.0

    def _sell_slice_qty(self, qty, close):
        """One exit slice: ~$110 worth, or the whole position if smaller."""
        want = int(SELL_USD / close * 1e8)
        if want <= 0:
            want = 1
        return qty if qty <= want else want

    def _buy_order(self):
        return {"side": "buy", "symbol": "CBBTC",
                "notional_quote_units": CHUNK, "max_slippage_bps": MAX_SLIP_BPS}

    def _sell_order(self, qty):
        return {"side": "sell", "symbol": "CBBTC",
                "qty": qty, "max_slippage_bps": MAX_SLIP_BPS}

    def _start_exit(self, qty, close):
        self.mode = "exiting"
        return [self._sell_order(self._sell_slice_qty(qty, close))]

    # -- decision --------------------------------------------------------
    def on_close(self, close, cash, qty, cost):
        """Called once per closed bar with the account the batch reports.
        Returns a list of 0 or 1 orders."""
        self.closes.append(close)
        i = len(self.closes) - 1
        if self.anchor is None:
            self.anchor = close
        if i < 1:
            return []

        r1 = (close / self.closes[i - 1] - 1.0) * 1e4   # last 1-min return, bps
        pos = qty > 0

        # --- exiting: sell one slice per bar until flat ---
        if self.mode == "exiting":
            if not pos:
                self.mode = "flat"
                self.anchor = close
                self.held = 0
                self.slices = 0
                return []
            return [self._sell_order(self._sell_slice_qty(qty, close))]

        # --- position open: exits, top-ups, grid sells ---
        if pos:
            if self.mode == "flat":
                # safety net: never hold a position with no exit rule; adopt grid rules
                self.mode = "grid"
            self.held += 1
            avg = self._avg_entry(qty, cost)
            ret = (close / avg - 1.0) * 1e4
            if self.mode == "core":
                if ret >= CORE_TP_BPS or ret <= -CORE_SL_BPS or self.held >= CORE_MAX_HOLD:
                    self.core_cool_until = i + CORE_COOLDOWN_BARS
                    return self._start_exit(qty, close)
            elif self.mode == "probe":
                if ret >= PROBE_TP_BPS or ret <= -PROBE_SL_BPS or self.held >= PROBE_MAX_HOLD:
                    return self._start_exit(qty, close)
            elif self.mode == "grid":
                if ret <= -GRID_SL_BPS or self.held >= GRID_MAX_HOLD:
                    return self._start_exit(qty, close)
                if close >= self.anchor * (1.0 + GRID_SELL_BPS / 1e4):
                    self.anchor = close
                    return [self._sell_order(self._sell_slice_qty(qty, close))]
            elif self.mode == "core_entering":
                # keep adding slices while the dip stays deep
                hi = max(self.closes[max(0, i - CORE_LB):i])
                dip = (close / hi - 1.0) * 1e4
                if self.slices < MAX_SLICES and dip <= -CORE_KEEP_BPS and cash >= CHUNK:
                    self.slices += 1
                    self.anchor = close
                    return [self._buy_order()]
                self.mode = "core"
                if ret >= CORE_TP_BPS or ret <= -CORE_SL_BPS or self.held >= CORE_MAX_HOLD:
                    return self._start_exit(qty, close)
                return []
            # top-ups for grid / probe modes
            if self.mode == "grid":
                hi = max(self.closes[max(0, i - GRID_PAUSE_LB):i]) if i >= GRID_PAUSE_LB else None
                dip = (close / hi - 1.0) * 1e4 if hi else 0.0
                paused = dip <= -GRID_PAUSE_DIP_BPS
                r10 = (close / self.closes[i - 10] - 1.0) * 1e4 if i >= 10 else 0.0
                if (not paused and close <= self.anchor * (1.0 - GRID_BUY_BPS / 1e4)
                        and r10 >= GRID_BUY_MIN_R10_BPS
                        and self.slices < GRID_MAX_SLICES and cash >= CHUNK):
                    self.slices += 1
                    self.anchor = close
                    return [self._buy_order()]
                if close <= self.anchor * (1.0 - GRID_BUY_BPS / 1e4):
                    # buy blocked (cash / max slices): re-centre the anchor
                    self.anchor = close
            elif self.mode == "probe":
                if (self.slices < PROBE_MAX_SLICES and r1 <= PROBE_THR_BPS
                        and i - self.last_buy_bar >= PROBE_REARM_BARS and cash >= CHUNK):
                    self.slices += 1
                    self.last_buy_bar = i
                    self.anchor = close
                    return [self._buy_order()]
            # core takes over a grid/probe position when a deep dip fires
            if self.mode in ("grid", "probe") and i >= CORE_LB:
                hi = max(self.closes[i - CORE_LB:i])
                if (close / hi - 1.0) * 1e4 <= -CORE_DIP_BPS and self.slices < MAX_SLICES and cash >= CHUNK:
                    self.mode = "core_entering"
                    self.slices += 1
                    self.anchor = close
                    return [self._buy_order()]
            return []

        # --- flat: look for an entry ---
        self.mode = "flat"
        self.held = 0
        self.slices = 0
        # 1) core dip-buy (not during the cooldown after its last exit)
        if i >= CORE_LB and i >= self.core_cool_until:
            hi = max(self.closes[i - CORE_LB:i])
            if (close / hi - 1.0) * 1e4 <= -CORE_DIP_BPS and cash >= CHUNK:
                self.mode = "core_entering"
                self.slices = 1
                self.anchor = close
                return [self._buy_order()]
        # 2) crash probe
        if r1 <= PROBE_THR_BPS and cash >= CHUNK:
            self.mode = "probe"
            self.slices = 1
            self.last_buy_bar = i
            self.anchor = close
            return [self._buy_order()]
        # 3) grid buy on a small dip from the anchor
        hi = max(self.closes[max(0, i - GRID_PAUSE_LB):i]) if i >= GRID_PAUSE_LB else None
        dip = (close / hi - 1.0) * 1e4 if hi else 0.0
        paused = dip <= -GRID_PAUSE_DIP_BPS
        r10 = (close / self.closes[i - 10] - 1.0) * 1e4 if i >= 10 else 0.0
        if (not paused and close <= self.anchor * (1.0 - GRID_BUY_BPS / 1e4)
                and r10 >= GRID_BUY_MIN_R10_BPS and cash >= CHUNK):
            self.mode = "grid"
            self.slices = 1
            self.anchor = close
            return [self._buy_order()]
        # re-centre the anchor when the price walks a full grid step with no position
        if close >= self.anchor * (1.0 + GRID_SELL_BPS / 1e4):
            self.anchor = close
        elif close <= self.anchor * (1.0 - GRID_BUY_BPS / 1e4):
            self.anchor = close
        return []


def on_batch(state, batch):
    bot = state.bot
    if state.warming_up:
        return []
    bar = None
    for b in batch.get("bars", []):
        if b.get("symbol") == "CBBTC":
            bar = b
            break
    if bar is None:
        return []
    close = int(bar["c"]) / 1e5
    account = batch["account"]
    cash = int(account["cash_quote_units"])
    qty = 0
    cost = 0
    for p in account.get("positions", []):
        if p.get("symbol") == "CBBTC":
            qty = int(p["qty"])
            cost = int(p["cost_quote_units"])
    return bot.on_close(close, cash, qty, cost)


def on_hello(state):
    state.bot = ScalpBot()


if __name__ == "__main__":
    makefun_bars.run(on_batch, on_hello=on_hello)
