# MT5 Trading Bot (EBC)

A Python trading bot for **MetaTrader 5 at EBC**, adapted from Ray Fu's
[Claude trading bot](https://www.raycfu.com/guides/claude-fable-trading-bot) and
[self-improving research loop](https://www.raycfu.com/guides/self-improving-ai-trading-research-loop) guides.
It trades 5 markets with 3 strategies, protects the account with code-enforced limits, and includes a backtester,
a results dashboard, a weekly review (the "Critic") and a memory of every idea tested (the "ledger").

> **Educational only. Not financial advice.** Most retail traders lose money. The guides' profit claims are anecdotes with no
> verified results. **Use a DEMO account** and test for weeks before even considering real money.

**Status:** the code is unit-tested (`python -m pytest`) and the backtester has been run on synthetic data, but the live bot has
**not yet been run against a real MT5 terminal**. Expect to debug small things on your first demo run.

---

## 1. What it trades

| EBC symbol | Market | Strategy | Candles | Initial stop |
|---|---|---|---|---|
| `SPXUSD` | S&P 500 | Mean reversion: 20-bar average, enter beyond ±1.5 SD, exit at the average | 15 min | 1 ATR |
| `NASUSD` | Nasdaq | Mean reversion, enter beyond ±1.8 SD | 15 min | 1 ATR |
| `BTCUSD` | Bitcoin | Breakout of the 20-bar high/low with volume ≥ 1.5× average | 1 hour | 2 ATR, trailing |
| `XAUUSD` | Gold | EMA 50 / EMA 200 crossover | 4 hour | 3 ATR, trailing |
| `XTIUSD` | Oil | EMA 50 / EMA 200 crossover | 4 hour | 3 ATR, trailing |

Signals use only **closed** candles. Shorting is allowed on all five. Change markets or parameters in `config.py`.

**Risk rules (all enforced in code):**
- Every trade is sized so that hitting its stop loses **1% of equity** (ATR-based; quiet markets get bigger positions). The stop is sent to the broker with the order.
- Trailing stops only ever tighten.
- If SPXUSD and NASUSD are both long, no new BTCUSD long (correlation filter).
- The [kill switch](#5-the-kill-switch-riskjson) blocks new trades after a 2% daily loss and halts the bot at an 8% drawdown.

---

## 2. Requirements

- **Windows** with the MT5 desktop terminal installed and logged in (a PC or a Windows VPS). The `MetaTrader5` Python package does not work on Mac/Linux.
  Everything except live trading (tests, backtests on CSV/synthetic data, dashboard) runs anywhere.
- Python 3.10 or newer.
- An **EBC demo account**.

## 3. Setup

1. **MT5:** install it from EBC and log in to your demo account once. In *Tools → Options → Expert Advisors*, tick **Allow algorithmic trading**.
   In *Market Watch*, check that `SPXUSD, NASUSD, BTCUSD, XAUUSD, XTIUSD` exist. If your account adds a suffix (e.g. `SPXUSD.r`), set `SYMBOL_SUFFIX` in `.env`.
2. **Install:** in this folder run
   ```bash
   pip install -r requirements.txt
   ```
3. **Credentials:** copy `.env.example` to `.env` and fill in `MT5_LOGIN`, `MT5_PASSWORD`, `MT5_SERVER` (the exact server name shown in MT5's login box).
   Never share or commit `.env`. Optionally add a Telegram bot token and chat id for alerts.
4. **Check everything works:**
   ```bash
   python -m pytest -q
   ```
5. **Backtest first** (see [section 6](#6-backtesting-and-validating-a-strategy)), then **run the bot on the demo account**:
   ```bash
   python -m bot.main
   ```
   Leave it running (a Windows VPS is ideal) for **at least 2–4 weeks**. Stop it with Ctrl+C: open positions keep their broker-side stops.

The bot **refuses to run on a real-money account** unless `.env` contains `ALLOW_LIVE=YES_I_UNDERSTAND`.

## 4. Day-to-day use

| What | How |
|---|---|
| Run the bot | `python -m bot.main` (logs to the console; trades go to `logs/trades.csv`, daily results to `logs/daily_pnl.csv`) |
| See results | Open `dashboard/index.html` in a browser and drop in `logs/trades.csv` |
| Weekly review | `python -m bot.critic --equity <your balance>` (see [section 8](#8-weekly-critic)) |
| Restart after a halt | The bot halts itself at the drawdown limit. Review what happened, then delete `state.json` to resume |

**Results dashboard.** A single HTML file that runs entirely in your browser (nothing is uploaded). It shows net P&L, win rate, profit factor,
max drawdown, an equity curve, daily and per-instrument P&L and the trade list. Set "Starting equity" to your balance; "Load sample data" shows a demo.

---

## 5. The kill switch (`risk.json`)

Every **new** entry must pass `bot/kill_switch.py` before an order is sent. The limits live in `risk.json`, outside any strategy or AI prompt,
so nothing can talk its way around them. Closing trades and tightening stops are never blocked. A block is logged and sent to Telegram once a day.

| Setting | Default | Meaning |
|---|---|---|
| `max_daily_loss_pct` | 2.0 | no new trades for the rest of the UTC day once equity is 2% below the day's start |
| `max_drawdown_pct` | 8.0 | no new trades, and the main loop closes everything and halts, 8% below peak equity |
| `max_position_pct` | 0.10 | one position may use at most 10% of equity as **margin** (the CFD version of a position-size limit) |
| `max_open_positions` | 5 | never hold more than 5 bot positions |

These are the guide's example values, not advice. Other safety limits live in `config.py`: positions capped at 3× equity notional (`MAX_NOTIONAL_X_EQUITY`),
new trades skipped if the spread exceeds 25% of one ATR (`MAX_SPREAD_ATR`), and no trade may use over 50% of free margin (`MARGIN_USE_LIMIT`).
The backtester applies the daily-loss, drawdown and position-count limits too.

---

## 6. Backtesting and validating a strategy

Data sources: `--source mt5` (pulls history from your terminal), `--source csv --dir data` (files like `data/SPXUSD.csv` with columns
`time,open,high,low,close,tick_volume`) or `--source synthetic` (random data, only proves the code runs).

```bash
python -m bot.backtest --source mt5 --months 12
```

By default a backtest trades only the **first 75%** of each market's history. The final 25% is **sealed** for a one-time final test.
The report shows trades, win rate, average win/loss, profit factor, max drawdown, Sharpe, Deflated Sharpe (`dsr`) and return per market and for the portfolio.
Assumptions: 0.05% slippage per fill, no commission or swap, P&L in USD.

**The validation steps** (each is a flag or command):

| Step | Command / flag | What it does |
|---|---|---|
| 1. Predict first | `python -m bot.prediction create XAUUSD --win-rate 40 --profit-factor 1.3 --max-dd 10 --why "..."` | Writes your expectation to `backtests/` **before** the backtest. It can't be overwritten. Recorded runs refuse to start without one (`--no-prediction` skips), and print prediction vs result |
| 2. Count every attempt | `--log-ledger` | Records the run in the ledger. Each run counts as an attempt, which feeds the Deflated Sharpe. Max **5 parameter revisions** per strategy and market (`--force-revision` overrides) |
| 3. Walk-forward | `--walkforward` | Runs 5 consecutive time windows. Needs 60%+ profitable and no breaker halt. (There's no parameter optimiser, so this is a consistency check) |
| 4. Stress test | `--stress` | Doubles costs over the whole period and the 5 most violent two-week windows. Survives if Sharpe stays positive and no window draws down past 12% |
| 5. Sealed test | `--sealed` | Runs the final 25% of data, **once** per strategy and market. `passed` needs 5+ trades, Sharpe > 0 and drawdown within 15%. A second run is refused (`--force-sealed` overrides, but then the result is contaminated) |

**Deflated Sharpe Ratio (`dsr`)** is the probability that a Sharpe is real rather than the lucky best of N attempts. 0.95+ is convincing, below 0.5 is probably luck;
`NaN` means too little data. It simplifies by assuming the spread of Sharpe ratios across attempts, since only the attempt *count* is stored.

Practical tips: use `--months 12` or more so the sealed slice holds enough trades (slow 4-hour strategies make few). Costs matter a lot: 0.05% per fill is heavy for 15-minute
index trades, so measure EBC's real spreads and adjust `BACKTEST_SLIPPAGE` in `config.py`. Because the drawdown breaker caps losses, compare trades or windows, not just final equity.

---

## 7. The ledger (memory)

`bot/ledger.py` keeps `memory/ledger.db` (SQLite) with one row per idea tested: the market, regime (trending up/down, choppy, high volatility),
backtest / sealed / paper results, number of attempts, **status** (`untested`, `failed`, `passed_backtest_only`, `passed_paper`, `paused`, `retired`) and lessons learned.
Failed ideas are the most valuable rows. Backtests apply the guide's thresholds automatically (negative Sharpe or drawdown worse than 15% marks a run `failed`);
promoting to `passed_paper` is always your decision.

```bash
python -m bot.ledger seed                                           # add the 5 current strategies
python -m bot.ledger check "buy BTC after red days" --market BTCUSD # was this already tried? (agents run this first)
python -m bot.ledger search --market BTCUSD --status failed
python -m bot.ledger show 3
python -m bot.ledger lesson 3 "Fails when the market is choppy"
python -m bot.ledger status 3 paused
python -m bot.ledger review --trades logs/trades.csv                # write paper results from the live log
python -m bot.ledger variations                                     # total attempts (feeds the Deflated Sharpe)
```

## 8. Weekly Critic

`python -m bot.critic` reviews the last 7 days of `logs/trades.csv` and writes `journal/review-YYYY-MM-DD.md`.
For each market it shows net P&L in **R** (1R = 1% of equity), win rate, profit factor and worst loss, and compares them with the backtest in the ledger.
It recommends **pause** if a week loses 3R or more, a single loss is worse than 1.5R (the stop didn't hold), or the win rate is 25+ points below
the backtest (8+ trades). Under 3 trades there is no verdict. Notes become ledger lessons; `--apply-pauses` also marks those strategies `paused`.
It **does not stop the bot**: to really pause a market, remove it from `INSTRUMENTS` in `config.py` and restart. Pass `--equity` with your real balance.

Schedule it for Sundays (run once in a Windows terminal):
```bash
schtasks /Create /TN "BotCritic" /SC WEEKLY /D SUN /ST 20:00 /TR "cmd /c cd /d C:\path\to\MT5-Trading-Bot && python -m bot.critic --equity 10000"
```

## 9. The research team (Claude Code subagents)

`.claude/agents/` defines five agents you can use from Claude Code in this folder:
**price-analyst**, **fundamentals-reader**, **macro-watcher** (each proposes up to 3 ideas, after checking the ledger), **skeptic** (rates each idea *test / rework / drop*)
and **breaker** (runs walk-forward and stress tests). Memos go in `research/`. `CLAUDE.md` tells every agent what it must never touch
(`risk.json`, the kill switch, the sealed test, `.env`, real-money settings).

**The weekly loop:** analysts write memos → skeptic filters → you write predictions for the survivors → backtest with `--log-ledger --walkforward --stress` (the breaker can do this) →
you decide on the one-time `--sealed` test → paper trade on demo → Critic reviews on Sunday and writes lessons to the ledger → repeat.

---

## 10. How this differs from the original (Alpaca) guide

- **Lots, not shares:** sizes come from each symbol's tick size, tick value and contract size, rounded to the broker's lot step. If even the minimum lot would risk more than 2× the 1% budget, the trade is skipped.
- **Stops vs "1 ATR = 1%":** the guide's sizing rule and its 2–3 ATR trailing stops conflict. Here the initial stop is `sl_atr` ATRs (see `config.py`) and size is set so hitting it costs 1%.
- **Extra safeguards:** notional cap, spread filter and margin limits (ATR sizing alone can create positions several times your equity on a leveraged CFD account).
- **Volume** is MT5 *tick volume* (price updates), a proxy for real traded volume.
- **Prices differ** from the ETFs (SPXUSD in index points, XTIUSD in dollars per barrel). Every threshold is ratio- or ATR-based, so nothing is tied to a price level.
- **Market hours** are handled by MT5's own pre-trade check: orders sent while a market is closed are rejected and retried on the next candle. MT5 times are broker server time, not UTC.
- **Drawdown breaker** is 8% (the research-loop guide's example), not the 10% in the first guide.
- **Not built:** the guide's Cowork morning/evening briefings (the bot sends a simple Telegram summary at 00:00 and 14:00 UTC instead).

## 11. Troubleshooting

| Problem | Try |
|---|---|
| `MetaTrader5 package is only available on Windows` | Run the live bot on Windows (PC or VPS) |
| `MT5 initialize failed` | Open the MT5 terminal and log in once; check `MT5_LOGIN`, `MT5_PASSWORD`, `MT5_SERVER`; set `MT5_PATH` to `terminal64.exe` if needed |
| `Symbol ... not found` | Check the exact name in Market Watch and set `SYMBOL_SUFFIX` |
| `This is a REAL account` | Intended. Use a demo account |
| Orders rejected / nothing trades | Enable *Allow algorithmic trading* in MT5 and the toolbar button; the market may be closed; read the log for `order_check rejected` or `KILL SWITCH` lines |
| "Write your prediction BEFORE backtesting" | Create one with `python -m bot.prediction create ...` (or `--no-prediction` for a throwaway run) |
| "Sealed data already used" | By design: the sealed test is one look per strategy and market |
| No Telegram messages | Run `python -m bot.notifier`: it checks your `.env` values and prints the exact reason Telegram gave (e.g. `chat not found` = press Start in your bot's chat first) |
| Bot says it is HALTED | The drawdown breaker fired. Review, then delete `state.json` |

## 12. Files

```
config.py                  settings and instruments          risk.json            kill-switch limits
bot/main.py                live trading loop                 bot/kill_switch.py   order gate
bot/mt5_client.py          MT5 connection and orders         bot/risk_manager.py  sizing, trailing stops, filters
bot/strategies/            the three strategies              bot/portfolio.py     state, CSV logs
bot/backtest.py            backtester + sealed test          bot/validation.py    walk-forward, stress test
bot/prediction.py          written predictions               bot/stats.py         Deflated Sharpe
bot/ledger.py              hypothesis ledger (memory)        bot/critic.py        weekly review
bot/notifier.py            Telegram alerts                   bot/indicators.py    SMA, EMA, ATR
dashboard/index.html       results dashboard                 .claude/agents/      research subagents
tests/                     unit tests                        CLAUDE.md            rules for AI agents
```
Generated and git-ignored: `.env`, `state.json`, `logs/`, `memory/ledger.db`, `journal/`, `backtest_results.png`. Your `backtests/` predictions and `research/` memos are kept in git.
