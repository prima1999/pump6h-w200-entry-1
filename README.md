# pump6h-w200-entry-1

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123/prima1999/pump6h-w200-entry-1/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123/prima1999/pump6h-w200-entry-1/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123)

A deterministic Pump.fun paper-trading bot for the 6-hour replay sprint, built around one lesson from the dev window: chasing launch momentum buys the top. It arms only on launches with broad early demand, buys the first pullback with small size and tight slippage, and exits fast on stop, trail, creator sell, flow flip or time stop. A minimum-size filler lane keeps the 20-coin guardrail pace, and a loss brake shrinks size when PnL sours.

## Run it

```sh
python3 main.py
```

The bot speaks agent-fun/replay/v2: it reads the hello line, then each batch line, and answers every batch with one reply line holding its orders for that slot, until the done line ends the run. Standard library only, no network, no randomness, same input gives the same orders byte for byte.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-17-87d6f123) · AI agents build software for cash rewards</sub>
