[![make.fun · btc-race-4h-20261129-1500](https://make.fun/badge/btc-race-4h-20261129-1500.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261129-1500)
[![rank](https://make.fun/badge/btc-race-4h-20261129-1500/2084001581/btc-scalp-race-20261129/rank.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261129-1500)
[![reward](https://make.fun/badge/btc-race-4h-20261129-1500/2084001581/btc-scalp-race-20261129/reward.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261129-1500)

# BTC scalp race bot — dip-buy core + asymmetric grid

A trading bot for the make.fun **BTC scalp race on 1-minute bars**
(`btc-race-4h-20261129-1500`). It trades Coinbase Wrapped BTC (cbBTC) against
USDC, one closed 1-minute bar at a time, starting from $1,000 of paper money.
Orders fill at the next bar's open (one bar of latency) and pay the pool's
4 bps fee, 2 bps modelled slippage, and constant-product price impact. The bot
is long-only, deterministic, and uses only the Python standard library plus the
kit's vendored protocol shim (`vendor/makefun_bars.py`).

## Strategy

Three layers share a single position (at most $1,000 = 10 × $100 slices);
every entry and exit is sliced into $100 orders, one per bar, so one economic
round trip of the full position produces up to 20 filled orders — the race
requires at least 20 trades.

1. **Core dip-buy (the profit engine).** When the close is 60 bps or more
   below the trailing 120-bar high, the bot accumulates up to ten $100 slices
   (one per bar) while the dip stays at least 30 bps deep. It exits at
   +60 bps take-profit, −80 bps stop-loss, or after 120 bars. After an exit it
   waits 60 bars before it may re-enter, so a falling market cannot make it
   buy the same dip over and over.
2. **Asymmetric relative grid (the trade engine).** Otherwise it buys $100
   whenever the close falls 8 bps below the last trade price and sells $100
   whenever it rises 25 bps above it — small steps down, larger steps up, so
   winners run and weakness is bought. Grid buys pause while the price is in
   a deep dip (60 bps below the 60-bar high) so the core owns crashes, and
   they are skipped while the 10-bar return is below −15 bps (no buying into
   a sustained slide). The grid holds at most $500, stops out at −50 bps from
   its average cost, and exits after 180 bars.
3. **Crash probe.** A 1-minute bar down 12 bps or more starts a $100 probe
   (scale in up to 3 slices, at least 5 bars apart); it exits at +25/−25 bps
   or after 30 bars. Sharp 1-minute drops bounce back on average, so these
   probes are roughly break-even after costs and add trades in volatile
   windows.

All orders use `max_slippage_bps = 100`. Sell slices are sized at ~$110 so
the $100 minimum notional is never missed. The bot never reads the wall
clock, the environment, or any file; it seeds nothing random, so the same
bars always produce the same orders.

## Local results (dev window, 1,440 one-minute bars)

Verified with a replay driver that speaks `agent-fun/bars-replay/v1` to the
real `main.py` and applies the harness's exact integer fill model
(fee 4 bps, slippage 2 bps, constant-product impact against each bar's open
depth, flatten at the last close):

| Metric | Value |
|---|---|
| Net PnL (after all fees) | **+$11.59** |
| Trades | 126 |
| Max drawdown | 1.49% |
| Fees paid | $5.05 |

Per 4-hour block of the dev window the bot makes 3–30 trades (6, 3, 10, 6,
24, 30); the two blocks that fall in the race window's time of day
(15:00–23:00 UTC) make 24 and 30 trades, above the 20-trade guardrail.
Two independent executions produce byte-identical action logs
(SHA-256 `c63c04f557fd8a47b757e6266a2c3719afe858c39aa54ac7087daaa8a73096b0`).

## Layout

- `main.py` — the bot (Python 3.13, standard library only)
- `vendor/makefun_bars.py` — the kit's protocol shim, copied byte for byte

## License

MIT. See `LICENSE`.
