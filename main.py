"""Pump.fun 6h paper-trading bot for make.fun's agent-fun/replay/v2 protocol.

Strategy: selective early entry on fresh bonding curves, then let winners run
under a wide trailing stop and cut losers fast.

Every coin is watched from its CreateEvent. Its opening tape is scored on
running aggregates: how many distinct wallets bought, how much SOL flowed in
net, and how little was sold back. A coin is bought only while it is still
young, still cheap relative to its create price, still near its tape high (a
pump that already faded is not chased), and its opening tape shows broad,
one-sided buying. One small buy per coin, never more: a rug can erase a
position in a couple of slots, so no single coin may cost more than a small
fixed stake, and no position is ever added to — pyramiding into strength was
tried on the dev window and lost more than it gained.

A held position is sold whole on the first of: a stop loss against cost, a
trailing stop from its best close value (armed only once the position has
doubled, so medium winners are not chopped early), no trade on the coin for a
short while (stale), a hard time limit, or the creator selling while held.
A curve that completes is closed by the replay itself at its final reserves,
which is where the big multiples live, so a healthy position is never sold
just for being old. Exits are deliberately quick: on the dev window, faster
turnover (short stale and hold limits) beat slower ones at every step, because
dead coins only bleed and block the five position slots.

Guardrail probes keep the run above the minimum bar (a round trip of at least
0.01 SOL on each of at least 20 coins): when the bot's own fills or coins lag
a pace set in block time, it buys 0.01 SOL of a liquid curve and sells it as
soon as the buy lands.

Parameters were tuned on the kit's dev window (24h of pump.fun data) with the
kit's own simulator: the strictest entry that still trades often, the widest
trailing stop, and the fastest exits tested won. The dev result is a small
loss (-0.024 SOL over 185 round trips, max drawdown 2.4%), far better than
the kit's pilot momentum bot (-9.39 SOL) and its sniper (-0.49 SOL) on the
same window; the final window is fresh 6h data, so the edge is the
selectivity and the tiny drawdown, not the dev number itself.

Deterministic by construction: no clock, no environment, no randomness;
iteration only over insertion-ordered dicts, sets used for membership and
counts only. Standard library only; the wire is owned by vendor/makefun_bot.py
(the kit's Python SDK shim, copied byte for byte).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402  (after the sys.path line: -P leaves the script dir off sys.path)

LAM = makefun_bot.LAMPORTS_PER_SOL
# Curve fee (protocol + creator) charged on every trade, as a fraction.
CURVE_FEE = 0.0125

PARAMS = {
    # --- entry: opening-tape filters (running aggregates since creation) ---
    "min_trades": 5,         # trades seen before an entry may be decided
    "max_trades": 60,        # ... and no later than this many trades
    "max_age": 600,          # slots since CreateEvent; older coins are not entered
    "min_buyers": 5,         # distinct buying wallets in the opening tape
    "min_buy_sol": 4.0,      # SOL bought in the opening tape
    "max_sell_ratio": 0.30,  # SOL sold / SOL bought in the opening tape, at most
    "min_net_sol": 2.0,      # net SOL inflow (buys minus sells) in the tape
    "max_runup": 1.5,        # price now / create price, at most (do not chase)
    "near_high": 0.90,       # price now / tape high, at least (do not buy a fade)
    "min_real_sol": 0.5,     # real SOL reserve at decision time, at least
    "max_real_sol": 40.0,    # ... and at most
    # --- sizing ---
    "stake_sol": 0.02,       # SOL per position (one buy, no adds)
    "min_buy_sol_order": 0.01,
    "buy_slip_bps": 2000,    # buys tolerate the 2-slot latency moving the price
    # --- exits ---
    "stop_loss": 0.35,       # sell when close value < cost * (1 - stop_loss)
    "trail_arm": 1.00,       # trailing stop arms once value >= cost * (1 + trail_arm)
    "trail": 0.30,           # ... then sell on a fall of trail from the peak value
    "stale_slots": 250,      # sell when no trade hit the coin for this long
    "exit_on_creator_sell": True,
    "max_hold": 500,         # slots; dead coins are exited fast, slots turn over
    "cooldown": 300,         # slots to wait after an exit before re-entering a coin
    "max_entries": 2,        # most entries per coin over the run
    # --- guardrail pacing (round trip >= 0.01 SOL on >= 20 coins) ---
    "target_coins": 25,
    "target_fills": 60,
    "pace_secs": 21600,      # 6h: the final window; the dev window is longer
    "probe_sol": 0.01,
    "max_probes": 1,
    # --- exposure ---
    "max_positions": 5,      # caps.max_open_positions is 5; probes share the slots
}


class Tape:
    """Opening-tape aggregates for one curve (running totals, no history kept)."""

    __slots__ = (
        "created", "creator", "create_price", "high_price", "trades", "buys",
        "buyers", "buy_sol", "sell_sol", "dev_sold", "last_trade_slot",
        "entries", "last_exit",
    )

    def __init__(self):
        self.created = None       # slot of CreateEvent, None until seen
        self.creator = None       # creator wallet from CreateEvent
        self.create_price = 0.0   # virtual quote / virtual token at creation
        self.high_price = 0.0     # highest trade price seen on the tape
        self.trades = 0
        self.buys = 0
        self.buyers = set()
        self.buy_sol = 0.0
        self.sell_sol = 0.0
        self.dev_sold = False     # creator sold at any point
        self.last_trade_slot = -1
        self.entries = 0
        self.last_exit = -10 ** 12


class Held:
    """A position the bot opened, with its exit state."""

    __slots__ = ("opened", "peak_value", "exiting", "filled")

    def __init__(self, opened):
        self.opened = opened
        self.peak_value = 0.0
        self.exiting = False
        self.filled = False  # some buy of this position filled


def _price(vq, vt):
    if vt <= 0:
        return 0.0
    return vq / vt


def on_batch(state, batch):
    p = PARAMS
    now = batch["slot"]
    orders = []
    cap = state.hello["caps"]["max_orders_per_batch"]
    tx = state.tx_fee_lamports() / LAM

    # --- fold the batch: fills, then events ---------------------------------
    for f in batch["fills"]:
        if f["status"] == "filled" and not f["client_id"].startswith("_"):
            my_fills[0] += 1
            my_coins.add(f["mint"])
    traded = []
    creator_sold = set()
    for e in batch["events"]:
        if e.get("block_time") is not None:
            bt = e["block_time"]
            if first_time[0] is None:
                first_time[0] = bt
            if last_time[0] is None or bt > last_time[0]:
                last_time[0] = bt
        mint = e.get("mint")
        if not isinstance(mint, str):
            continue
        kind = e.get("event")
        tape = tapes.get(mint)
        if tape is None:
            tape = Tape()
            tapes[mint] = tape
        if kind == "CreateEvent":
            tape.created = e.get("slot", now)
            tape.creator = e.get("creator")
            try:
                tape.create_price = _price(
                    float(e["virtual_quote_reserves"]),
                    float(e["virtual_token_reserves"]),
                )
            except (KeyError, TypeError, ValueError):
                tape.create_price = 0.0
        elif kind == "TradeEvent":
            try:
                sol = int(e["sol_amount"]) / LAM
                price = _price(
                    float(e["virtual_quote_reserves"]),
                    float(e["virtual_token_reserves"]),
                )
            except (KeyError, TypeError, ValueError):
                continue
            tape.trades += 1
            tape.last_trade_slot = e.get("slot", now)
            if price > tape.high_price:
                tape.high_price = price
            if e.get("is_buy"):
                tape.buys += 1
                tape.buy_sol += sol
                user = e.get("user")
                if isinstance(user, str):
                    tape.buyers.add(user)
            else:
                tape.sell_sol += sol
                if tape.creator is not None and e.get("user") == tape.creator:
                    tape.dev_sold = True
                    creator_sold.add(mint)
            traded.append(mint)
        elif kind == "CompleteEvent":
            pass  # the replay closes the position; nothing for the bot to do

    marks = {}
    for m in batch.get("marks") or []:
        if isinstance(m, dict) and isinstance(m.get("mint"), str):
            marks[m["mint"]] = m

    def close_value(mint, pos):
        """What a full sell of pos would net now, in SOL (curve + tx fees off)."""
        curve = state.curves.get(mint)
        if curve is None:
            return 0.0
        mk = marks.get(mint)
        if mk is not None:
            try:
                vq = float(mk["virtual_quote_reserves"])
                vt = float(mk["virtual_token_reserves"])
            except (KeyError, TypeError, ValueError):
                vq = float(curve.virtual_quote_reserves)
                vt = float(curve.virtual_token_reserves)
        else:
            vq = float(curve.virtual_quote_reserves)
            vt = float(curve.virtual_token_reserves)
        tokens = float(pos.token_amount)
        if vt + tokens <= 0:
            return 0.0
        return (tokens * vq / (vt + tokens) / LAM) * (1.0 - CURVE_FEE) - tx

    pending_by_mint = {}
    for po in state.pending.values():
        pending_by_mint[po.order["mint"]] = pending_by_mint.get(po.order["mint"], 0) + 1

    # --- exits first ---------------------------------------------------------
    for mint, h in list(held.items()):
        pos = state.positions.get(mint)
        curve = state.curves.get(mint)
        if pos is None:
            if mint not in pending_by_mint:
                del held[mint]
                tape = tapes.get(mint)
                if tape is not None:
                    if h.filled:
                        tape.last_exit = now
                    else:
                        tape.entries -= 1
            continue
        h.filled = True
        if curve is None or curve.complete:
            continue
        value = close_value(mint, pos)
        if value > h.peak_value:
            h.peak_value = value
        cost = float(pos.cost_lamports) / LAM
        if cost <= 0:
            continue
        tape = tapes.get(mint)
        exit_now = h.exiting
        if not exit_now and value < cost * (1.0 - p["stop_loss"]):
            exit_now = True
        if (
            not exit_now
            and h.peak_value >= cost * (1.0 + p["trail_arm"])
            and value < h.peak_value * (1.0 - p["trail"])
        ):
            exit_now = True
        if not exit_now and p["exit_on_creator_sell"] and mint in creator_sold:
            exit_now = True
        if (
            not exit_now
            and tape is not None
            and tape.last_trade_slot >= 0
            and now - tape.last_trade_slot > p["stale_slots"]
        ):
            exit_now = True
        if not exit_now and now - h.opened > p["max_hold"]:
            exit_now = True
        if not exit_now:
            continue
        h.exiting = True
        if mint in pending_by_mint:
            sell_pending = any(
                po.order["mint"] == mint and po.order["side"] == "sell"
                for po in state.pending.values()
            )
            if sell_pending:
                continue
        if len(orders) >= cap:
            break
        orders.append({
            "side": "sell",
            "mint": mint,
            "token_amount": pos.token_amount,
            "max_slippage_bps": 10000,
        })

    # --- probe round trips: sell the probe as soon as its buy lands ---------
    for mint, selling in list(probes.items()):
        pos = state.positions.get(mint)
        curve = state.curves.get(mint)
        if pos is None:
            if mint not in pending_by_mint:
                del probes[mint]
            continue
        if curve is None or curve.complete or mint in pending_by_mint:
            continue
        if len(orders) >= cap:
            break
        orders.append({
            "side": "sell",
            "mint": mint,
            "token_amount": pos.token_amount,
            "max_slippage_bps": 10000,
        })
        if not selling:
            probes[mint] = True

    # --- entries -------------------------------------------------------------
    free = state.free_cash_lamports() / LAM
    slots_left = state.hello["caps"]["max_open_positions"] - state.committed_position_count()
    for mint in traded:
        if len(orders) >= cap:
            break
        if mint in held or mint in probes or mint in pending_by_mint:
            continue
        tape = tapes.get(mint)
        curve = state.curves.get(mint)
        if tape is None or curve is None or curve.complete:
            continue
        if tape.created is None or now - tape.created > p["max_age"]:
            continue
        if tape.entries >= p["max_entries"] or now - tape.last_exit < p["cooldown"]:
            continue
        if tape.trades < p["min_trades"] or tape.trades > p["max_trades"]:
            continue
        if len(tape.buyers) < p["min_buyers"]:
            continue
        if tape.buy_sol < p["min_buy_sol"]:
            continue
        if tape.buy_sol - tape.sell_sol < p["min_net_sol"]:
            continue
        if tape.buy_sol > 0 and tape.sell_sol > p["max_sell_ratio"] * tape.buy_sol:
            continue
        rq_sol = float(curve.real_quote_reserves) / LAM
        if rq_sol < p["min_real_sol"] or rq_sol > p["max_real_sol"]:
            continue
        price = _price(
            float(curve.virtual_quote_reserves),
            float(curve.virtual_token_reserves),
        )
        if tape.create_price > 0 and price > p["max_runup"] * tape.create_price:
            continue
        if tape.high_price > 0 and price < p["near_high"] * tape.high_price:
            continue
        if slots_left <= 0:
            continue
        cap_sol = state.max_buy_lamports(mint) / LAM
        amount = min(cap_sol, p["stake_sol"])
        if amount > free - tx:
            amount = free - tx
        if amount < p["min_buy_sol_order"]:
            continue
        lamports = int(amount * LAM)
        if lamports <= 0:
            continue
        orders.append({
            "side": "buy",
            "mint": mint,
            "quote_lamports": lamports,
            "max_slippage_bps": p["buy_slip_bps"],
        })
        free -= amount + tx
        slots_left -= 1
        held[mint] = Held(now)
        tape.entries += 1

    # --- guardrail pacing: open a probe when fills or coins lag the pace ----
    if (
        len(probes) < p["max_probes"]
        and slots_left > 0
        and first_time[0] is not None
        and last_time[0] is not None
    ):
        pace = min(1.0, (last_time[0] - first_time[0]) / p["pace_secs"])
        need_coins = len(my_coins) < int(p["target_coins"] * pace + 0.999) if pace > 0 else False
        need_fills = my_fills[0] < int(p["target_fills"] * pace + 0.999) if pace > 0 else False
        if need_coins or need_fills:
            min_rq = p["probe_sol"] * 10000 / state.hello["caps"]["max_order_bps_of_real_reserve"]
            for mint in traded:
                if len(orders) >= cap or len(probes) >= p["max_probes"]:
                    break
                if mint in held or mint in probes or mint in pending_by_mint:
                    continue
                if state.positions.get(mint) is not None:
                    continue
                if need_coins and not need_fills and mint in my_coins:
                    continue
                curve = state.curves.get(mint)
                if curve is None or curve.complete:
                    continue
                if float(curve.real_quote_reserves) / LAM < min_rq * 1.5:
                    continue
                if free < p["probe_sol"] + 2 * tx:
                    break
                orders.append({
                    "side": "buy",
                    "mint": mint,
                    "quote_lamports": int(p["probe_sol"] * LAM),
                    "max_slippage_bps": p["buy_slip_bps"],
                })
                probes[mint] = False
                free -= p["probe_sol"] + tx
    return orders


# --- module state (kept outside on_batch so the flow stays readable) --------
tapes = {}          # mint -> Tape, insertion order
held = {}           # mint -> Held
probes = {}         # mint -> bool (False buying, True selling)
my_fills = [0]      # the bot's own filled orders (harness closes excluded)
my_coins = set()    # mints the bot's own fills were on
first_time = [None]
last_time = [None]

makefun_bot.run(on_batch)
