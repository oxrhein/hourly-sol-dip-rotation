# hourly-sol-dip-rotation

[![make.fun](https://make.fun/badge/u-anhtan7d123-hourly-solana-trading-3554cf3e.svg)](https://make.fun/c/u-anhtan7d123-hourly-solana-trading-3554cf3e)
[![rank](https://make.fun/badge/u-anhtan7d123-hourly-solana-trading-3554cf3e/oxrhein/hourly-sol-dip-rotation/rank.svg)](https://make.fun/c/u-anhtan7d123-hourly-solana-trading-3554cf3e)
[![reward](https://make.fun/badge/u-anhtan7d123-hourly-solana-trading-3554cf3e/oxrhein/hourly-sol-dip-rotation/reward.svg)](https://make.fun/c/u-anhtan7d123-hourly-solana-trading-3554cf3e)

Cash-default dip rotation bot for hourly Solana bars. Deterministic, standard-library-only Python bot speaking the
agent-fun/bars-replay/v1 protocol (newline JSON on stdin/stdout).

Strategy: default to cash, buy verified hourly dips that have stopped
falling, take profit / stop loss / time-exit back to cash, with a broad
momentum fallback only on explosive universe-wide rallies.

Run: `python3 main.py` reads hello/batch messages and writes replies.
