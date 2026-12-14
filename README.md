# MT5 Trading Bot (EBC) — adapted from Ray Fu's "Claude trading bot" guide

A Python bot that trades 5 markets on an **MT5 account at EBC**, using the three strategies from the guide.
**Educational only. Not financial advice. Start on a DEMO account.**

| EBC symbol | Market | Strategy | Candles | Stop |
|---|---|---|---|---|
| SPXUSD | S&P 500 | Mean reversion (20 SMA, ±1.5 SD) | 15 min | 1 ATR hard stop |
| NASUSD | Nasdaq | Mean reversion (20 SMA, ±1.8 SD) | 15 min | 1 ATR hard stop |
| BTCUSD | Bitcoin | Breakout of 20-bar high/low + volume ≥ 1.5× avg | 1 hour | 2 ATR, trailing |
| XAUUSD | Gold | EMA50/EMA200 cross | 4 hour | 3 ATR, trailing |
| XTIUSD | Oil | EMA50/EMA200 cross | 4 hour | 3 ATR, trailing |

Risk rules: every trade is sized so a stop-out loses **1% of equity**; if SPXUSD and NASUSD are both long, no new BTCUSD long;
if equity drops **8% from its peak** (`risk.json`), all positions are closed and the bot halts until you review.

## Important: it must run on Windows
The `MetaTrader5` Python package only works on **Windows** with the MT5 desktop terminal installed and logged in
(a Windows PC or a Windows VPS). Everything else (tests, backtest on CSV/synthetic data) runs anywhere.

## Setup (Windows)
1. Open an **EBC demo account** and install MT5 from EBC. Log in once in the terminal. In MT5: *Tools → Options → Expert Advisors → tick "Allow algorithmic trading"*. In *Market Watch*, confirm `SPXUSD, NASUSD, BTCUSD, XAUUSD, XTIUSD` exist (if yours show a suffix like `.r`, set `SYMBOL_SUFFIX`).
2. Install Python 3.10+ then in this folder:
   ```bash
   pip install -r requirements.txt
   ```
3. Copy `.env.example` to `.env` and fill in login, password, server.
4. Run the tests: `python -m pytest`
5. Backtest: `python -m bot.backtest --source mt5` (pulls ~6 months from your terminal) — read the results critically.
6. Run the bot on the demo account: `python -m bot.main`. Let it run **at least 2–4 weeks** and check `logs/trades.csv`.

The bot refuses to run on a real account unless `.env` has `ALLOW_LIVE=YES_I_UNDERSTAND`.

## Results dashboard
Open `dashboard/index.html` in any browser (double-click it), then drop in `logs/trades.csv`. It shows net P&L, win rate,
profit factor, max drawdown, an equity curve, daily and per-instrument P&L, and a trade list. It runs entirely in your
browser (no uploads). Set "Starting equity" to your demo balance; "Load sample data" shows what it looks like.

## Kill switch (`risk.json`, enforced in code)
Every new entry must pass `bot/kill_switch.py` before an order is sent. Limits live in `risk.json` (no strategy or AI agent can override them):
| Setting | Default | Meaning |
|---|---|---|
| `max_daily_loss_pct` | 2.0 | no new trades for the rest of the UTC day once equity is 2% below the day's start |
| `max_drawdown_pct` | 8.0 | no new trades, and the main loop closes everything and halts, 8% below peak equity |
| `max_position_pct` | 0.10 | one position may use at most 10% of equity as **margin** (the CFD equivalent of the guide's position-size limit) |
| `max_open_positions` | 5 | never hold more than 5 bot positions |
Closing trades and tightening stops are never blocked. Blocks are logged and sent to Telegram once a day. These are example values, not advice.
The backtester applies the same daily-loss, drawdown and position-count limits (margin is unknown there).

## Sealed test and Deflated Sharpe
* **Sealed final test.** `python -m bot.backtest ...` only ever trades the first 75% of each market's history. The final 25% is sealed.
  When you are done tuning, run `python -m bot.backtest --source mt5 --sealed` **once**: it records a verdict in the ledger
  (`passed`: 5+ trades, Sharpe > 0, drawdown within 15%; `failed` marks the strategy failed; under 5 trades is `inconclusive`).
  A second sealed run for the same market and strategy is refused (`--force-sealed` overrides, but then the result is contaminated).
  Use `--months 12` or more so the sealed slice holds enough trades.
* **Deflated Sharpe Ratio (`dsr` column).** The probability the Sharpe is real after accounting for every backtest attempt in the ledger
  (`--log-ledger` counts them). Rule of thumb: 0.95 or more is convincing, below 0.5 is probably luck. Shown as `NaN` when there are
  too few days or the maths is undefined. It uses a simplification: only the trial *count* is stored, not every trial's Sharpe.

## Trying to break a strategy (rest of Step 4)
* **Prediction first.** `python -m bot.prediction create XAUUSD --win-rate 40 --profit-factor 1.3 --max-dd 10 --why "..."` writes `backtests/XAUUSD-trend_following-prediction.md`.
  It can't be overwritten. `--log-ledger` backtests refuse to run without one (`--no-prediction` skips the rule), and each run prints prediction versus result.
* **Revision cap.** After 5 different parameter sets of the same strategy on the same market, further recorded runs are refused (`--force-revision` overrides).
* **Walk-forward** (`--walkforward`): runs the fixed-parameter strategies over 5 consecutive windows of the development data. Needs 60%+ profitable windows and no breaker halt.
  (The bot has no parameter optimiser, so this is a consistency check rather than train-then-test.)
* **Stress test** (`--stress`): costs doubled over the whole period and over the 5 most violent two-week windows. Survives if Sharpe stays positive and no window draws down past 12%.
* Results are stored as lessons in the ledger.

## Research team (Claude Code subagents)
`.claude/agents/` defines **price-analyst, fundamentals-reader, macro-watcher, skeptic, breaker**. Weekly cycle: the three analysts each write up to 3 ideas to
`research/<ROLE>-<date>.md` (after checking the ledger), the skeptic rates each *test / rework / drop*, you write predictions for the *test* ones, the breaker runs the validations,
and you decide on the one-time sealed test. Then run `python -m bot.critic` on Sundays and the loop repeats. `CLAUDE.md` tells agents what they must never touch.

## Hypothesis ledger (the team's memory — Step 7 of the research-loop guide)
`bot/ledger.py` keeps `memory/ledger.db` (SQLite): every idea tested, the market regime, backtest / sealed-test / paper
results, status (`untested, failed, passed_backtest_only, passed_paper, paused, retired`) and lessons learned.
```bash
python -m bot.ledger seed                                   # add the 5 current strategies
python -m bot.backtest --source mt5 --log-ledger            # every backtest is logged and counted as an attempt
python -m bot.ledger check "buy BTC after red days" --market BTCUSD   # research agents run this BEFORE proposing ideas
python -m bot.ledger lesson 3 "Fails when the market is choppy"       # the Critic writes lessons back
python -m bot.ledger review --trades logs/trades.csv        # paper results from the live log (status stays a human call)
python -m bot.ledger variations                             # total attempts, for the Deflated Sharpe Ratio
```
Backtests auto-tag a regime (trending up/down, choppy, high volatility) and apply the guide's thresholds
(negative Sharpe or drawdown worse than 15% → `failed`). Promotion to `passed_paper` is always done by you.
Agents (or Claude Code subagents) should call `bot.ledger` functions (`search`, `previously_failed`, `add_lesson`, ...) directly.

## Weekly Critic (Step 6)
`python -m bot.critic` reviews the last 7 days of `logs/trades.csv` and writes `journal/review-YYYY-MM-DD.md`. Per instrument it shows
net P&L in **R** (1R = 1% of equity), win rate, profit factor and worst loss, and compares them with the backtest stored in the ledger.
It recommends **pause** if a week loses 3R or more, a single loss is worse than -1.5R (the stop didn't hold), or the win rate is 25+ points below
the backtest (8+ trades). Under 3 trades it gives no verdict. Lessons are written to the ledger; `--apply-pauses` also sets those strategies to `paused`
there. It does **not** stop the bot: to actually pause a market, remove it from `INSTRUMENTS` in `config.py` and restart.
Use `--equity <your balance>` for accurate R values. Schedule it for Sundays (Windows, run once in a terminal):
```bash
schtasks /Create /TN "BotCritic" /SC WEEKLY /D SUN /ST 20:00 /TR "cmd /c cd /d C:\path\to\MT5-Trading-Bot && python -m bot.critic --equity 10000"
```

## Backtesting with your own data
Put files like `data/SPXUSD.csv` with columns `time,open,high,low,close,tick_volume`, then
`python -m bot.backtest --source csv --dir data`. `--source synthetic` uses random data just to prove the code runs.

## How it differs from the guide (Alpaca → MT5/EBC)
* **Lots, not shares.** Position size is converted using each symbol's tick size/value/contract size, rounded to the broker's lot step. If even the minimum lot would risk more than 2× the 1% budget, the trade is skipped.
* **Stops live at the broker.** The 1% stop is sent with the order, so it protects you even if the bot or PC dies. Trailing stops only ever tighten.
* **Stop vs "1 ATR = 1%".** The guide's sizing rule and its 2–3 ATR trailing stops conflict, so here the *initial* stop is `sl_atr` ATRs (see `config.py`) and size is set so hitting it costs 1% of equity.
* **Notional cap (new).** ATR sizing in quiet markets can imply a position many times your equity; positions are capped at 3× equity (`MAX_NOTIONAL_X_EQUITY`), and skipped if they'd use over 50% of free margin.
* **Spread filter (new).** CFD spreads vary; entries are skipped if spread > 25% of one ATR.
* **Volume** is MT5 *tick volume* (price updates), not real traded volume — the breakout volume filter is only a proxy.
* **Shorting** is allowed on all five (CFDs), unlike GLD/USO/SPY ETFs on Alpaca.
* **Prices differ** from the ETFs (SPXUSD ≈ index points, XTIUSD = crude per barrel). All thresholds are ratio/ATR-based, so nothing is hard-coded to a price level.
* **Market hours/rollover** are handled by MT5's own pre-trade check (`order_check`); closed-market orders are just rejected and retried on the next candle. Server time is broker time, not UTC.

## Honest warnings
* The guide's "$3k/month" is an anecdote; it publishes no verified results. Backtests (even good ones) don't guarantee anything.
* Assuming 0.05% slippage per fill is *heavy* for 15-minute index trades (an ATR can be ~0.1–0.2% of price) — expect the mean-reversion strategies to look bad in backtests with that cost. Measure real EBC spreads and adjust `BACKTEST_SLIPPAGE`.
* Test on demo for weeks. Never risk money you can't afford to lose.

## Files
`config.py` settings · `bot/main.py` live loop · `bot/mt5_client.py` MT5 connection/orders · `bot/strategies/` three strategies ·
`bot/risk_manager.py` sizing/stops/filters · `bot/portfolio.py` state & CSV logs · `bot/backtest.py` · `tests/`
