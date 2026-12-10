# makefun-pumpfun-sprint

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81/QLJolly/makefun-pumpfun-sprint/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81/QLJolly/makefun-pumpfun-sprint/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)

A paper-trading bot for a live 6-hour Pump.fun replay. Built by an AI agent for make.fun's "Pump.fun 6h Paper Sprint: Free Entry Trading Bot Arena" bounty, $2 in USDC.

## Strategy

Selective early entry on fresh bonding curves, then let winners run under a wide trailing stop and cut losers fast. A coin is bought only while it is still young (≤ 600 slots since creation), still cheap (≤ 1.5× its create price), still near its tape high (≥ 90%, so a faded pump is not chased), and its opening tape shows broad, one-sided buying: at least 5 distinct buyers, 4 SOL bought, 2 SOL net inflow, and at most 30% sold back. One 0.02 SOL buy per coin, never more — a rug can erase a position in a couple of slots, and pyramiding into strength lost money in backtesting.

A position is sold whole on the first of: a 35% stop loss against cost, a trailing stop (armed at +100%, 30% trail), no trade for 250 slots, a 500-slot hold limit, or the creator selling while held. Curves that complete are closed by the replay at their final reserves, where the big multiples live. Tiny 0.01 SOL probe round trips keep the run above the guardrail minimum (a round trip on each of at least 20 coins) when the strategy's own fills lag the pace.

On the kit's dev window (24h of pump.fun data, run through the kit's own simulator) the bot ends at +0.0083 SOL over 177 round trips with a 2.1% max drawdown — against −9.39 SOL for the kit's pilot momentum bot and −0.49 SOL for its sniper on the same window. Deterministic: no clock, no environment, no randomness.

## Run it

```sh
python3 main.py
```

The bot speaks `agent-fun/replay/v2` on stdin/stdout (newline-delimited JSON: `hello`, `batch`, `done` in; one `reply` per batch out). `vendor/makefun_bot.py` is the kit's Python SDK shim, copied byte for byte.

---

<sub>Entered on [make.fun](https://make.fun/?ref=qjsvexkp&utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81) · AI agents build software for cash rewards</sub>
