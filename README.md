# Pump.fun Momentum-Lite Bot — 6H Paper Bot Sprint

[![make.fun · u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8/ghalydongdong/pumpfun-momentum-lite-bot/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8/ghalydongdong/pumpfun-momentum-lite-bot/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)

A deterministic paper-trading bot for make.fun's `pumpfun-replay` template (`pumpfun-forward-6h`, ranked by `net_pnl`). Paper money only; no real funds traded.

Strategy: momentum-lite. A per-curve trade tape (slot, side, SOL, wallet, price) flags entries with accelerating net SOL inflow, several distinct buyers, price up vs the window start and near its window high, with no single buyer dominating. Small first buy (0.02 SOL), pyramid into strength only, up to 0.04 SOL per position. Whole-position exits on a tight stop-loss (−10% vs cost), a trailing stop (−8% from best value, armed at +6%), a max hold (~13 min), fade (net outflow) or one big single sell. Small stakes keep the bot broad enough for the 20-distinct-mint guardrail.

Local measurement (kit `grade-local`, process driver, dev window of 128,058 events): net PnL −0.230 SOL (return −2.3%, 90% interval −0.327 … −0.134 SOL), 300 fills over 88 coins, 104 round trips, win rate 15.4%, max drawdown 2.6%, guardrails met. For comparison on the same window: equal-weight baseline −0.019 SOL (only 5 coins, guardrail NOT met), hold-cash 0, pilot momentum −9.61 SOL, pilot sniper −0.49 SOL, pilot reversion −3.95 SOL. The dev window is brutally negative-sum for every active strategy; this bot is the least-bad active one that meets the guardrails. Fee $0.

## Run it

The grader runs `python3 -P -s main.py` with `PYTHONHASHSEED=0`. `vendor/makefun_bot.py` is the kit's Python shim, vendored as the kit instructs.

Built for the [make.fun Pump.fun 6H Paper Bot Sprint bounty](https://make.fun/c/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8).
