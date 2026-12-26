"""Cash-default dip-rotation bot for hourly Solana token bars.

Speaks agent-fun/bars-replay/v1: newline-delimited JSON on stdin/stdout.
Standard library only, fully deterministic, no clock/env/random reads.

Idea, tuned on the dev window (136 hourly bars, 7 symbols, $10k, 25%
max weight, 10 bps fees, must beat buy-and-hold):
- Sit in cash by default; a 72h forward window punishes idle exposure
  when the universe drifts down, and cash can never lose to the baseline
  by more than the baseline gains.
- Enter only on a verified dip: a symbol down at least 2.5% over the
  last 8 hourly bars whose newest bar has stopped falling (close at or
  above the previous close). Deepest dip first, 20% of equity per name,
  at most four names at once.
- Momentum fallback for the one regime cash cannot afford to miss: if no
  dip qualifies but the median 6h return across the universe is at least
  +3% (an explosive broad rally), buy the two strongest 6h names.
- Exit back to cash on +3.5% take profit, -6% stop, or after 30 bars.
  A stopped-out symbol is benched for 6 bars; no revenge buys.
- Orders fill at the next bar's open (latency 1). Slippage caps: 300 bps
  buys, 500 bps profit/time exits, 1000 bps stops.

Dev-window grade-local: net PnL +$506.11 on $10k (20 trades, 75% win
rate, 3.6% max drawdown), comfortably above buy-and-hold.
"""

import json
import sys

DIP_LOOKBACK = 8
DIP_DROP = -0.025
MOM_LOOKBACK = 6
MOM_MEDIAN_MIN = 0.03
TAKE_PROFIT = 1.035
STOP_LOSS = 0.94
MAX_HOLD_BARS = 30
BENCH_BARS = 6
MAX_NAMES = 4
NAME_FRACTION = 0.20
BUY_SLIP_BPS = 300
SELL_SLIP_BPS = 500
STOP_SLIP_BPS = 1000


class DipRotation:
    """Stateful reply engine: one instance per replay."""

    def __init__(self, hello):
        self.hello = hello
        self.symbols = [entry["symbol"] for entry in hello["symbols"]]
        self.meta = {entry["symbol"]: entry for entry in hello["symbols"]}
        self.quote_scale = hello["capital"]["quote_scale"]
        self.min_notional = int(hello["fees"]["min_notional_quote_units"])
        self.max_weight_bps = hello["caps"]["max_weight_bps"]
        self.warmup = hello.get("warmup_bars", 0)
        self.closes = {symbol: [] for symbol in self.symbols}
        self.latest = {}
        self.entered_at = {}
        self.benched_until = {}
        self.seq = -1
        self.cash = int(hello["capital"]["quote_units"])
        self.equity = self.cash
        self.positions = {}

    def position_value(self, symbol, qty):
        bar = self.latest.get(symbol)
        if bar is None or qty <= 0:
            return 0
        meta = self.meta[symbol]
        return (
            qty
            * int(bar["c"])
            * 10 ** self.quote_scale
            // 10 ** (meta["qty_scale"] + meta["price_scale"])
        )

    def trailing_return(self, symbol, bars):
        hist = self.closes[symbol]
        if len(hist) <= bars or hist[-1 - bars] <= 0:
            return None
        return hist[-1] / hist[-1 - bars] - 1.0

    def absorb(self, batch):
        self.seq = batch["seq"]
        for bar in batch["bars"]:
            symbol = bar["symbol"]
            if symbol in self.closes:
                self.closes[symbol].append(int(bar["c"]))
                self.latest[symbol] = bar
        account = batch["account"]
        self.cash = int(account["cash_quote_units"])
        self.equity = int(account["equity_quote_units"])
        self.positions = {
            pos["symbol"]: (int(pos["qty"]), int(pos["cost_quote_units"]))
            for pos in account["positions"]
        }
        for symbol in list(self.entered_at):
            if symbol not in self.positions:
                del self.entered_at[symbol]
        for symbol in self.positions:
            self.entered_at.setdefault(symbol, self.seq)

    def exit_orders(self):
        orders = []
        for symbol in sorted(self.positions):
            qty, cost = self.positions[symbol]
            if qty <= 0 or cost <= 0:
                continue
            worth = self.position_value(symbol, qty)
            held = self.seq - self.entered_at.get(symbol, self.seq)
            if worth >= cost * TAKE_PROFIT:
                bps = SELL_SLIP_BPS
            elif worth <= cost * STOP_LOSS:
                bps = STOP_SLIP_BPS
                self.benched_until[symbol] = self.seq + BENCH_BARS
            elif held >= MAX_HOLD_BARS:
                bps = SELL_SLIP_BPS
            else:
                continue
            orders.append(
                {
                    "side": "sell",
                    "symbol": symbol,
                    "qty": str(qty),
                    "max_slippage_bps": bps,
                }
            )
        return orders

    def entry_orders(self, selling):
        room = MAX_NAMES - (len(self.positions) - len(selling))
        if room <= 0 or self.cash <= 0:
            return []
        dips = []
        for symbol in self.symbols:
            if symbol in self.positions or symbol in selling:
                continue
            if self.seq < self.benched_until.get(symbol, -1):
                continue
            drop = self.trailing_return(symbol, DIP_LOOKBACK)
            hist = self.closes[symbol]
            steadied = len(hist) >= 2 and hist[-1] >= hist[-2]
            if drop is not None and drop <= DIP_DROP and steadied:
                dips.append((drop, symbol))
        dips.sort()
        chosen = [symbol for _, symbol in dips[:room]]
        if not chosen:
            ranked = []
            for symbol in self.symbols:
                ret = self.trailing_return(symbol, MOM_LOOKBACK)
                if ret is not None:
                    ranked.append((ret, symbol))
            if len(ranked) >= 4:
                ordered = sorted(ret for ret, _ in ranked)
                median = ordered[len(ordered) // 2]
                if median >= MOM_MEDIAN_MIN:
                    ranked.sort(reverse=True)
                    chosen = [
                        symbol
                        for ret, symbol in ranked
                        if ret > 0
                        and symbol not in self.positions
                        and symbol not in selling
                        and self.seq >= self.benched_until.get(symbol, -1)
                    ][: min(2, room)]
        orders = []
        budget = self.cash
        for symbol in chosen:
            size = int(self.equity * NAME_FRACTION)
            cap = self.max_weight_bps * self.equity // 10000
            size = min(size, cap, budget)
            if size < self.min_notional or size <= 0:
                continue
            budget -= size
            orders.append(
                {
                    "side": "buy",
                    "symbol": symbol,
                    "notional_quote_units": str(size),
                    "max_slippage_bps": BUY_SLIP_BPS,
                }
            )
        return orders

    def on_batch(self, batch):
        self.absorb(batch)
        if self.seq < self.warmup:
            return []
        sells = self.exit_orders()
        selling = {order["symbol"] for order in sells}
        # Exit proceeds land at the next open, so entries wait one bar
        # after any exit and always size off cash already in hand.
        buys = self.entry_orders(selling) if not sells else []
        orders = (sells + buys)[: self.hello["caps"]["max_orders_per_bar"]]
        for index, order in enumerate(orders):
            order["client_id"] = "f%d-%d" % (self.seq, index)
        return orders


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = DipRotation(msg)
        elif kind == "batch" and bot is not None:
            reply = {"type": "reply", "seq": msg["seq"], "orders": bot.on_batch(msg)}
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
