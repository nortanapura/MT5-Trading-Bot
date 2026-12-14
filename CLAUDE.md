# MT5 trading bot (EBC) — project guide for Claude

Python bot trading SPXUSD, NASUSD, BTCUSD, XAUUSD, XTIUSD on MT5 (Windows only for live; everything else runs anywhere). See README.md.

## Safety rules (never bypass)
- DEMO account only. Never set `ALLOW_LIVE`, never read or print `.env`.
- Never edit `risk.json`, `bot/kill_switch.py` or the sealed-test logic in `bot/backtest.py`/`bot/ledger.py` to loosen a limit, unless the user explicitly asks.
- Never run `python -m bot.backtest --sealed` (a one-time exam) unless the user asks for it.
- Research flow: check the ledger first (`python -m bot.ledger check`), write a prediction before backtesting (`python -m bot.prediction create`), log runs with `--log-ledger`, max 5 revisions per idea.

## Commands
- Tests: `python -m pytest -q`
- Backtest: `python -m bot.backtest --source synthetic|csv|mt5 [--log-ledger] [--walkforward] [--stress]`
- Ledger / Critic / dashboard: `python -m bot.ledger ...`, `python -m bot.critic`, `dashboard/index.html`
- Team: subagents in `.claude/agents/` (price-analyst, fundamentals-reader, macro-watcher, skeptic, breaker); memos go in `research/`.
