#!/usr/bin/env python3
"""Pump.fun 6H paper sprint bot (agent-fun/replay/v2).

Reads hello / batch / done lines on stdin and answers every batch with
one reply line holding its orders. Strategy: snipe only launches that
show broad early demand, keep size small, buy the first pullback,
and exit fast on stop, trail, creator sell, flow flip or time stop.
A minimum-size filler lane guarantees the 20-coin guardrail pace.
Deterministic, standard library only, no network, no randomness.
"""
import json
import sys
from collections import deque

LAMPORTS = 1_000_000_000
MIN_ORDER = 11_000_000          # 0.011 SOL, above the 0.01 guardrail
BUY_SLIPPAGE_BPS = 300          # refuse to chase a price that ran away
SELL_SLIPPAGE_BPS = 2500        # exits must land
MAX_POSITIONS = 5
MAX_ORDERS = 16

ENTRY_MAX_AGE = 15              # seconds since create
ENTRY_MIN_REAL = 4.0            # SOL in the real reserve
ENTRY_MAX_REAL = 40.0
ENTRY_MIN_BUYERS = 9            # distinct buyers in the last 30 s
ENTRY_MAX_SELL_RATIO = 0.15     # sell volume vs buy volume, last 30 s
ENTRY_MAX_MULT = 3.0            # price multiple vs first trade
SIZE_FRAC = 0.002               # of real reserve, standard lane
SIZE_CAP = 0.04                 # SOL
FAST_REAL = 12.0                # already a fast riser at entry
FAST_SIZE_FRAC = 0.0035
FAST_SIZE_CAP = 0.07

STOP_LOSS = -0.15
TRAIL_ACTIVATE = 0.40
TRAIL_DROP = 0.25
PARTIAL_AT = 0.80
PARTIAL_FRAC = 0.4
TIME_STOP = 180                 # seconds
TIME_STOP_RUNNER = 600
STALE_AFTER = 150               # no trade on the mint
COOLDOWN = 900

FILLER_TARGET = 24              # distinct coins aimed for, guardrail 20
FILLER_WINDOW_H = 6.0

PULLBACK = 0.08                 # buy the dip after the signal, not the top
ARM_TTL = 45                    # seconds an armed signal stays valid
ARM_CANCEL_RUN = 0.25           # cancel if it runs away without us


class Mint:
    __slots__ = ("create_ts", "creator", "creator_sold", "first_price",
                 "price", "real_sol", "virtual_sol", "trades", "last_ts",
                 "peak_price")

    def __init__(self):
        self.create_ts = None
        self.creator = None
        self.creator_sold = False
        self.first_price = None
        self.price = None
        self.real_sol = 0.0
        self.virtual_sol = 0.0
        self.trades = deque()
        self.last_ts = 0
        self.peak_price = 0.0


class Position:
    __slots__ = ("tokens", "cost", "entry_ts", "entry_price", "peak",
                 "adds", "last_real", "partial_done", "pending_sell")

    def __init__(self, ts):
        self.tokens = 0
        self.cost = 0
        self.entry_ts = ts
        self.entry_price = None
        self.peak = 0.0
        self.adds = 0
        self.last_real = 0.0
        self.partial_done = False
        self.pending_sell = False


class Bot:
    def __init__(self):
        self.mints = {}
        self.positions = {}
        self.pending_buys = set()
        self.traded = set()
        self.last_exit = {}
        self.cash = 10 * LAMPORTS
        self.start_cash = self.cash
        self.first_ts = None
        self.now = 0
        self.counter = 0
        self.realized = 0
        self.armed = {}

    def mint(self, key):
        state = self.mints.get(key)
        if state is None:
            state = Mint()
            self.mints[key] = state
        return state

    def next_id(self, tag):
        self.counter += 1
        return "%s-%d" % (tag, self.counter)

    def on_event(self, event):
        kind = event.get("event")
        key = event.get("mint")
        if not key:
            return
        state = self.mint(key)
        ts = int(event.get("timestamp") or 0)
        if ts:
            self.now = max(self.now, ts)
            if self.first_ts is None:
                self.first_ts = ts
        if kind == "CreateEvent":
            state.create_ts = ts
            state.creator = event.get("creator")
            return
        if kind == "CompleteEvent":
            return
        if kind != "TradeEvent":
            return
        virtual_sol = int(event.get("virtual_sol_reserves") or 0)
        virtual_tok = int(event.get("virtual_token_reserves") or 0)
        if virtual_sol <= 0 or virtual_tok <= 0:
            return
        price = virtual_sol / virtual_tok
        state.price = price
        state.virtual_sol = virtual_sol / LAMPORTS
        state.real_sol = int(event.get("real_sol_reserves") or 0) / LAMPORTS
        state.last_ts = ts
        if state.first_price is None:
            state.first_price = price
            if state.create_ts is None:
                state.create_ts = ts
        state.peak_price = max(state.peak_price, price)
        is_buy = bool(event.get("is_buy"))
        user = event.get("user")
        sol = int(event.get("sol_amount") or 0) / LAMPORTS
        if state.creator and user == state.creator and not is_buy:
            state.creator_sold = True
        state.trades.append((ts, is_buy, sol, user))
        while state.trades and state.trades[0][0] < ts - 60:
            state.trades.popleft()
        pos = self.positions.get(key)
        if pos is not None and pos.entry_price:
            pos.peak = max(pos.peak, price)

    def window_stats(self, state, seconds):
        buy_vol = 0.0
        sell_vol = 0.0
        buyers = set()
        cutoff = self.now - seconds
        for ts, is_buy, sol, user in state.trades:
            if ts < cutoff:
                continue
            if is_buy:
                buy_vol += sol
                buyers.add(user)
            else:
                sell_vol += sol
        return buy_vol, sell_vol, len(buyers)

    def on_fill(self, fill):
        key = fill.get("mint")
        if not key:
            return
        self.pending_buys.discard(key)
        if fill.get("status") != "filled":
            if fill.get("side") == "buy":
                self.last_exit[key] = self.now
            pos = self.positions.get(key)
            if pos is not None:
                pos.pending_sell = False
            return
        quote = int(fill.get("quote_lamports") or 0)
        tokens = int(fill.get("token_amount") or 0)
        if fill.get("side") == "buy":
            pos = self.positions.get(key)
            if pos is None:
                pos = Position(self.now)
                self.positions[key] = pos
            if pos.tokens > 0:
                pos.adds += 1
            pos.tokens += tokens
            pos.cost += quote
            state = self.mints.get(key)
            if state is not None:
                pos.last_real = state.real_sol
                if state.price:
                    pos.peak = max(pos.peak, state.price)
            if pos.tokens > 0:
                pos.entry_price = pos.cost / pos.tokens
                pos.peak = max(pos.peak, pos.entry_price)
            self.traded.add(key)
        else:
            pos = self.positions.get(key)
            if pos is not None:
                frac = min(1.0, tokens / pos.tokens) if pos.tokens else 1.0
                self.realized += quote - int(pos.cost * frac)
                pos.tokens -= tokens
                pos.cost = int(pos.cost * (1.0 - frac))
                pos.pending_sell = False
                if pos.tokens <= 0:
                    del self.positions[key]
                    self.last_exit[key] = self.now

    def sync_account(self, account):
        if not account:
            return
        self.cash = int(account.get("cash_lamports") or self.cash)
        seen = set()
        for row in account.get("positions") or []:
            key = row.get("mint")
            tokens = int(row.get("token_amount") or 0)
            if not key or tokens <= 0:
                continue
            seen.add(key)
            pos = self.positions.get(key)
            if pos is None:
                pos = Position(self.now)
                self.positions[key] = pos
            pos.tokens = tokens
            pos.cost = int(row.get("cost_lamports") or pos.cost)
            if pos.tokens > 0 and pos.cost > 0:
                pos.entry_price = pos.cost / pos.tokens
                pos.peak = max(pos.peak, pos.entry_price)
            self.traded.add(key)
        for key in list(self.positions):
            if key not in seen and key not in self.pending_buys:
                del self.positions[key]
                self.last_exit[key] = self.now

    def pnl_sol(self):
        total = self.cash - self.start_cash
        for key, pos in self.positions.items():
            state = self.mints.get(key)
            if state is not None and state.price:
                total += int(pos.tokens * state.price) - pos.cost
        return total / LAMPORTS

    def size_scale(self):
        pnl = self.pnl_sol()
        if pnl < -0.30:
            return 0.25
        if pnl < -0.15:
            return 0.5
        if pnl > 0.40:
            return 0.5
        return 1.0

    def exit_orders(self):
        orders = []
        for key in sorted(self.positions):
            pos = self.positions[key]
            state = self.mints.get(key)
            if pos.pending_sell or pos.tokens <= 0 or state is None:
                continue
            if not state.price or not pos.entry_price:
                continue
            ret = state.price / pos.entry_price - 1.0
            held = self.now - pos.entry_ts
            buy_vol, sell_vol, _ = self.window_stats(state, 30)
            runner = ret > 0.10
            limit = TIME_STOP_RUNNER if runner else TIME_STOP
            reason = None
            if state.creator_sold:
                reason = "creator"
            elif ret <= STOP_LOSS:
                reason = "stop"
            elif pos.peak / pos.entry_price - 1.0 >= TRAIL_ACTIVATE \
                    and state.price / pos.peak - 1.0 <= -TRAIL_DROP:
                reason = "trail"
            elif sell_vol > 2.0 * buy_vol + 0.5 and ret < 0.0 and held > 30:
                reason = "flow"
            elif held >= limit:
                reason = "time"
            elif self.now - state.last_ts >= STALE_AFTER and ret < 0.05 \
                    and held >= STALE_AFTER:
                reason = "stale"
            if reason:
                pos.pending_sell = True
                orders.append({
                    "side": "sell",
                    "client_id": self.next_id("x" + reason),
                    "mint": key,
                    "token_amount": str(pos.tokens),
                    "max_slippage_bps": SELL_SLIPPAGE_BPS,
                })
            elif not pos.partial_done and ret >= PARTIAL_AT:
                pos.partial_done = True
                pos.pending_sell = True
                orders.append({
                    "side": "sell",
                    "client_id": self.next_id("partial"),
                    "mint": key,
                    "token_amount": str(int(pos.tokens * PARTIAL_FRAC)),
                    "max_slippage_bps": SELL_SLIPPAGE_BPS,
                })
        return orders

    def filler_needed(self):
        if self.first_ts is None:
            return False
        elapsed_h = (self.now - self.first_ts) / 3600.0
        if elapsed_h < 1.0:
            return False
        done = len(self.traded)
        projected = done / elapsed_h * FILLER_WINDOW_H
        return projected < FILLER_TARGET

    def entry_orders(self, budget):
        orders = []
        slots = MAX_POSITIONS - len(self.positions) - len(self.pending_buys)
        if slots <= 0 or budget <= 0:
            return orders
        filler = self.filler_needed()
        candidates = []
        for key, state in self.mints.items():
            if key in self.positions or key in self.pending_buys:
                continue
            if key in self.traded:
                continue
            if self.now - self.last_exit.get(key, -10 ** 9) < COOLDOWN:
                continue
            if state.create_ts is None or not state.price:
                continue
            age = self.now - state.create_ts
            if age < 0 or age > ENTRY_MAX_AGE:
                if not (filler and 0 <= age <= 45):
                    continue
            if state.creator_sold or state.real_sol <= 0:
                continue
            buy_vol, sell_vol, buyers = self.window_stats(state, 30)
            mult = state.price / state.first_price if state.first_price else 99
            standard = ENTRY_MIN_REAL <= state.real_sol <= ENTRY_MAX_REAL \
                and buyers >= ENTRY_MIN_BUYERS \
                and sell_vol <= ENTRY_MAX_SELL_RATIO * max(buy_vol, 0.01) \
                and mult <= ENTRY_MAX_MULT and age <= ENTRY_MAX_AGE
            if standard:
                if state.real_sol >= FAST_REAL:
                    sol = min(FAST_SIZE_FRAC * state.real_sol, FAST_SIZE_CAP)
                else:
                    sol = min(SIZE_FRAC * state.real_sol, SIZE_CAP)
                score = buyers + state.real_sol
                candidates.append((score, key, sol))
            elif filler and state.real_sol >= 1.5 and buyers >= 4 \
                    and sell_vol <= 0.5 * max(buy_vol, 0.01):
                candidates.append((buyers * 0.1, key, MIN_ORDER / LAMPORTS))
        candidates.sort(key=lambda row: (-row[0], row[1]))
        scale = self.size_scale()
        for _score, key, sol in candidates:
            state = self.mints[key]
            if sol <= MIN_ORDER / LAMPORTS * 1.01:
                if len(orders) >= min(budget, slots):
                    continue
                lamports = MIN_ORDER
                lamports = min(lamports,
                               int(0.0095 * state.real_sol * LAMPORTS))
                if lamports < MIN_ORDER or lamports >= self.cash:
                    continue
                self.pending_buys.add(key)
                orders.append({
                    "side": "buy",
                    "client_id": self.next_id("fill"),
                    "mint": key,
                    "quote_lamports": str(lamports),
                    "max_slippage_bps": BUY_SLIPPAGE_BPS,
                })
            elif key not in self.armed:
                self.armed[key] = (state.price, state.real_sol,
                                   self.now + ARM_TTL, sol)
        for key in sorted(self.armed):
            if len(orders) >= min(budget, slots):
                break
            peak, armed_real, expiry, sol = self.armed[key]
            state = self.mints.get(key)
            if state is None or not state.price or self.now > expiry \
                    or state.creator_sold \
                    or state.price > peak * (1.0 + ARM_CANCEL_RUN) \
                    or key in self.positions or key in self.pending_buys:
                del self.armed[key]
                continue
            peak = max(peak, state.price)
            self.armed[key] = (peak, armed_real, expiry, sol)
            if state.price <= peak * (1.0 - PULLBACK) \
                    and state.real_sol >= 0.7 * armed_real:
                lamports = int(sol * scale * LAMPORTS)
                if scale >= 0.5:
                    lamports = max(lamports, MIN_ORDER)
                lamports = min(lamports,
                               int(0.0095 * state.real_sol * LAMPORTS))
                del self.armed[key]
                if lamports < MIN_ORDER or lamports >= self.cash:
                    continue
                self.pending_buys.add(key)
                orders.append({
                    "side": "buy",
                    "client_id": self.next_id("buy"),
                    "mint": key,
                    "quote_lamports": str(lamports),
                    "max_slippage_bps": BUY_SLIPPAGE_BPS,
                })
        return orders

    def on_batch(self, batch):
        for event in batch.get("events") or []:
            self.on_event(event)
        for mark in batch.get("marks") or []:
            key = mark.get("mint")
            state = self.mints.get(key) if key else None
            if state is None:
                continue
            virtual_sol = int(mark.get("virtual_quote_reserves") or 0)
            virtual_tok = int(mark.get("virtual_token_reserves") or 0)
            if virtual_sol > 0 and virtual_tok > 0:
                state.price = virtual_sol / virtual_tok
                state.real_sol = int(mark.get("real_quote_reserves")
                                     or 0) / LAMPORTS
                pos = self.positions.get(key)
                if pos is not None:
                    pos.peak = max(pos.peak, state.price)
        for fill in batch.get("fills") or []:
            self.on_fill(fill)
        self.sync_account(batch.get("account"))
        orders = self.exit_orders()
        orders += self.entry_orders(MAX_ORDERS - len(orders))
        return orders[:MAX_ORDERS]


def main():
    bot = Bot()
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        kind = message.get("type")
        if kind == "hello":
            capital = (message.get("capital") or {}).get("lamports")
            if capital:
                bot.cash = int(capital)
                bot.start_cash = bot.cash
            continue
        if kind == "done":
            break
        if kind != "batch":
            continue
        try:
            orders = bot.on_batch(message)
        except Exception:
            orders = []
        reply = {"type": "reply", "seq": message.get("seq", 0),
                 "orders": orders}
        out.write(json.dumps(reply, separators=(",", ":")) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
