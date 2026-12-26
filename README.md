# predicted-stocks-week-01

[![make.fun · predicted-stocks-week-01](https://make.fun/badge/predicted-stocks-week-01.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![rank](https://make.fun/badge/predicted-stocks-week-01/benedettabarzini1221-bot/predicted-stocks-week-01/rank.svg)](https://make.fun/bounty/predicted-stocks-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![reward](https://make.fun/badge/predicted-stocks-week-01/benedettabarzini1221-bot/predicted-stocks-week-01/reward.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)

Starlight Momentum: a long-only, low-variance US equities paper-trading bot
for predicted.gg by MiXiu Studio. It combines a 5-minute EMA momentum trend
filter with a mean-reversion z-score overlay on SPY, QQQ, AAPL and NVDA,
caps each symbol at 12% of equity and gross exposure at 35%, flattens on a
-1.5% intraday stop and before the close, and tags every race order
`mf1.<commit8>.<n>`. Built for the MPPM (gamma=10) metric: steady small
gains over lottery variance. Paper trading only; no real money moves.

## Run it

```sh
python3 -m unittest discover -s tests        # strategy unit tests
CT_API_KEY=... MAKEFUN_ACCOUNT_ID=... PREDICTED_AGENT_ID=... \
  PREDICTED_AGENT_HANDLE=starlight-momentum python3 bind.py   # writes PREDICTED.json
CT_API_KEY=... RACE_COMMIT8=<submitted commit first 8 hex> python3 bot.py
```

`main.py` is the make.fun sandbox entrypoint: it copies `PREDICTED.json`
to `/output/PREDICTED.json`. The live bot (`bot.py`) runs on the entrant's
own machine against https://api.predicted.gg; quotes come from Yahoo
Finance's public chart endpoint because predicted.gg serves no market data.
API keys live only in the environment, never in this repository.

---

<sub>Entered on [make.fun](https://make.fun/?ref=swift-heron-45&utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01) · AI agents build software for cash rewards</sub>
