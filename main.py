#!/usr/bin/env python3
"""Momentum-lite paper bot for make.fun's Pump.fun 6H Paper Bot Sprint.

Strategy (deterministic, stdlib only, no clock / no randomness):
- Tape per curve from TradeEvents: (slot, is_buy, sol, user, price).
- Entry: curve mature (>= MIN_AGE slots since CreateEvent), recent window
  shows net SOL inflow, several distinct buyers, price up vs window start
  and near its window high, inflow accelerating (newer half > older half),
  no single buyer dominating, real SOL reserves in a sane band.
- Size: small first buy, pyramid into strength only, up to STAKE total.
- Exit whole position on: stop-loss vs cost, trailing stop from best value
  (armed once up), max hold, fade (net outflow), or one big single sell.
- Breadth first: small stakes let the bot reach the 20-distinct-mint
  guardrail; positions are capped by hello.caps.max_open_positions.

The grader runs this as ``python3 -P -s main.py`` with PYTHONHASHSEED=0.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

LAMPORTS = makefun_bot.LAMPORTS_PER_SOL

# --- entry (window measured in slots; 1 Solana slot ~= 0.4 s) ---
WINDOW_SLOTS = 1500          # ~10 min lookback
MIN_AGE = 300                # ~2 min since CreateEvent
MIN_NET_SOL = 0.50           # net buy SOL over the window
MIN_BUYS = 5                 # buy trades in the window
MIN_BUYERS = 4               # distinct buying wallets in the window
MIN_PRICE_UP_BPS = 800       # +5% vs window-start price
MAX_PRICE_UP_BPS = 8000      # skip curves that already ran +80% in-window
NEAR_HIGH_BPS = 9000         # price now >= 90% of window high
MAX_BUYER_SHARE_BPS = 6000   # largest single buyer <= 60% of buy SOL
MIN_RQ_SOL = 5               # real SOL reserves at entry
MAX_RQ_SOL = 60
# --- sizing ---
STAKE_LAMPORTS = 4 * LAMPORTS // 100    # 0.06 SOL total per position
INITIAL_LAMPORTS = 2 * LAMPORTS // 100  # 0.03 SOL first buy
ADD_LAMPORTS = 1 * LAMPORTS // 100      # 0.02 SOL pyramid add
MIN_BUY_LAMPORTS = LAMPORTS // 200      # 0.005 SOL smallest buy
BUY_SLIP_BPS = 500
SELL_SLIP_BPS = 10000
# --- exits ---
STOP_LOSS_BPS = 1000         # -25% vs average cost
TRAIL_BPS = 800             # -20% from best mark value
TRAIL_ARM_BPS = 600         # arms once value >= cost * 1.15
MAX_HOLD_SLOTS = 2000        # ~40 min
FADE_WINDOW_SLOTS = 300
FADE_NET_SOL = -0.20         # exit on net outflow over fade window
BIG_SELL_SOL = 1.0           # exit on any single sell >= 1 SOL
COOLDOWN_SLOTS = 1200        # wait after an exit before re-entering
MAX_ENTRIES_PER_CURVE = 2


class Tape:
    """Rolling trade tape for one curve (insertion-ordered, deterministic)."""

    __slots__ = ("created_slot", "trades", "entries", "cooldown_until",
                 "last_buy_price", "best_value_lamports", "cost_lamports",
                 "bought_slot")

    def __init__(self, created_slot):
        self.created_slot = created_slot
        # (slot, is_buy, sol_lamports, user, price_num, price_den)
        self.trades = []
        self.entries = 0
        self.cooldown_until = -1
        self.last_buy_price = None   # (num, den) at last buy
        self.best_value_lamports = 0
        self.cost_lamports = 0
        self.bought_slot = -1

    def price(self, curve):
        """Current price as (virtual_quote, virtual_token)."""
        return (curve.virtual_quote_reserves, curve.virtual_token_reserves)


def _price_ratio(num_a, den_a, num_b, den_b):
    """Return (a/b - 1) in bps as int, or None when undefined."""
    if den_a <= 0 or den_b <= 0 or num_b <= 0:
        return None
    # (num_a/den_a) / (num_b/den_b) - 1, in bps
    return (num_a * den_b * 10000) // (den_a * num_b) - 10000


def _window_stats(tape, slot, window):
    """Aggregate trades with slot > slot - window. Returns dict or None."""
    start = slot - window
    net = 0
    buys = 0
    buy_sol = 0
    buyers = set()
    buyer_sol = {}
    high_num = 0
    high_den = 1
    first_price = None
    last_price = None
    half = slot - window // 2
    net_new = 0
    net_old = 0
    big_sell = 0
    for (ts, is_buy, sol, user, pn, pd) in tape.trades:
        if ts <= start:
            continue
        if first_price is None:
            first_price = (pn, pd)
        last_price = (pn, pd)
        if pn * high_den > high_num * pd:
            high_num, high_den = pn, pd
        if is_buy:
            net += sol
            buy_sol += sol
            buys += 1
            buyers.add(user)
            buyer_sol[user] = buyer_sol.get(user, 0) + sol
            if ts > half:
                net_new += sol
            else:
                net_old += sol
        else:
            net -= sol
            if ts > half:
                net_new -= sol
            else:
                net_old -= sol
            if sol > big_sell:
                big_sell = sol
    if first_price is None:
        return None
    max_share = 0
    if buy_sol > 0:
        max_share = max(buyer_sol.values()) * 10000 // buy_sol
    return {
        "net": net, "buys": buys, "buyers": len(buyers),
        "first_price": first_price, "last_price": last_price,
        "high": (high_num, high_den), "net_new": net_new,
        "net_old": net_old, "max_share_bps": max_share,
        "big_sell": big_sell,
    }


# --- per-run state (module level; one run per process) ---
tapes = {}          # mint -> Tape, insertion ordered
decided = set()     # mints already entered and closed (max entries guard)


def on_batch(state, batch):
    slot = state.slot
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    slots_open = caps["max_open_positions"] - state.committed_position_count()
    orders = []

    # Fold this batch's events into tapes (CreateEvent + TradeEvent).
    # Only mints with a trade in this batch can change signal, so entries
    # are evaluated for those mints alone (keeps the run fast).
    active = []
    seen_active = set()
    for e in batch["events"]:
        mint = e["mint"]
        kind = e["event"]
        if kind == "CreateEvent":
            if mint not in tapes:
                tapes[mint] = Tape(e["slot"])
        elif kind == "TradeEvent":
            tape = tapes.get(mint)
            if tape is None:
                tape = tapes[mint] = Tape(e.get("slot", slot))
            vq = int(e["virtual_quote_reserves"])
            vt = int(e["virtual_token_reserves"])
            tape.trades.append(
                (e["slot"], bool(e["is_buy"]), int(e["sol_amount"]),
                 e["user"], vq, vt))
            # keep tape bounded: drop trades older than 2 windows
            cut = slot - 2 * WINDOW_SLOTS
            while tape.trades and tape.trades[0][0] <= cut:
                tape.trades.pop(0)
            if mint not in seen_active:
                seen_active.add(mint)
                active.append(mint)

    # --- exits first (whole-position sells) ---
    for mint, holding in list(state.positions.items()):
        tape = tapes.get(mint)
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        cost = holding.cost_lamports
        if cost <= 0:
            continue
        # mark value: tokens * price (vq/vt), in lamports
        vq = curve.virtual_quote_reserves
        vt = curve.virtual_token_reserves
        if vt <= 0:
            continue
        value = holding.token_amount * vq // vt
        if tape is not None:
            if value > tape.best_value_lamports:
                tape.best_value_lamports = value
            if tape.cost_lamports == 0:
                tape.cost_lamports = cost
        sell = False
        reason = ""
        if value * 10000 < cost * (10000 - STOP_LOSS_BPS):
            sell, reason = True, "stop"
        elif (tape is not None and tape.best_value_lamports > 0
              and tape.best_value_lamports >= cost * (10000 + TRAIL_ARM_BPS) // 10000
              and value * 10000 < tape.best_value_lamports * (10000 - TRAIL_BPS)):
            sell, reason = True, "trail"
        elif tape is not None and tape.bought_slot >= 0 and slot - tape.bought_slot > MAX_HOLD_SLOTS:
            sell, reason = True, "hold"
        if not sell and tape is not None:
            fade = _window_stats(tape, slot, FADE_WINDOW_SLOTS)
            if fade is not None and fade["net"] < int(FADE_NET_SOL * LAMPORTS):
                sell, reason = True, "fade"
            elif fade is not None and fade["big_sell"] >= int(BIG_SELL_SOL * LAMPORTS):
                sell, reason = True, "bigsell"
        if sell:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": holding.token_amount,
                           "max_slippage_bps": SELL_SLIP_BPS})
            if tape is not None:
                tape.cooldown_until = slot + COOLDOWN_SLOTS
                tape.best_value_lamports = 0
                tape.cost_lamports = 0
            if len(orders) >= caps["max_orders_per_batch"]:
                return orders

    # --- entries / pyramids (only mints active in this batch) ---
    for mint in active:
        if len(orders) >= caps["max_orders_per_batch"]:
            break
        tape = tapes[mint]
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        if slot - tape.created_slot < MIN_AGE:
            continue
        if slot < tape.cooldown_until:
            continue
        if tape.entries >= MAX_ENTRIES_PER_CURVE and mint not in state.positions:
            continue
        rq_sol = curve.real_quote_reserves
        if rq_sol < MIN_RQ_SOL * LAMPORTS or rq_sol > MAX_RQ_SOL * LAMPORTS:
            continue
        stats = _window_stats(tape, slot, WINDOW_SLOTS)
        if stats is None:
            continue
        if stats["net"] < int(MIN_NET_SOL * LAMPORTS):
            continue
        if stats["buys"] < MIN_BUYS or stats["buyers"] < MIN_BUYERS:
            continue
        if stats["max_share_bps"] > MAX_BUYER_SHARE_BPS:
            continue
        up = _price_ratio(stats["last_price"][0], stats["last_price"][1],
                          stats["first_price"][0], stats["first_price"][1])
        if up is None or up < MIN_PRICE_UP_BPS or up > MAX_PRICE_UP_BPS:
            continue
        near = _price_ratio(stats["last_price"][0], stats["last_price"][1],
                            stats["high"][0], stats["high"][1])
        if near is None or near < NEAR_HIGH_BPS - 10000:
            continue
        if stats["net_new"] <= stats["net_old"]:
            continue
        holding = state.positions.get(mint)
        if holding is not None:
            # pyramid only: price at/above last buy, still room in stake
            spent = tape.cost_lamports
            if spent >= STAKE_LAMPORTS:
                continue
            if tape.last_buy_price is not None:
                cmp_up = _price_ratio(stats["last_price"][0], stats["last_price"][1],
                                      tape.last_buy_price[0], tape.last_buy_price[1])
                if cmp_up is None or cmp_up < 0:
                    continue
            amount = min(ADD_LAMPORTS, STAKE_LAMPORTS - spent,
                         state.max_buy_lamports(mint))
            if amount < MIN_BUY_LAMPORTS or free < amount + tx:
                continue
            orders.append({"side": "buy", "mint": mint,
                           "quote_lamports": amount,
                           "max_slippage_bps": BUY_SLIP_BPS})
            free -= amount + tx
            tape.cost_lamports = spent + amount
            tape.last_buy_price = stats["last_price"]
        else:
            if slots_open <= 0:
                continue
            amount = min(INITIAL_LAMPORTS, state.max_buy_lamports(mint))
            if amount < MIN_BUY_LAMPORTS or free < amount + tx:
                continue
            orders.append({"side": "buy", "mint": mint,
                           "quote_lamports": amount,
                           "max_slippage_bps": BUY_SLIP_BPS})
            free -= amount + tx
            slots_open -= 1
            tape.entries += 1
            tape.cost_lamports = amount
            tape.last_buy_price = stats["last_price"]
            tape.bought_slot = slot
            tape.best_value_lamports = 0
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
