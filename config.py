"""All settings in one place. Edit this file to change the bot's behaviour."""
import json
import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()

# ---------------------------------------------------------------- credentials
MT5_LOGIN = int(os.getenv("MT5_LOGIN", "0") or 0)
MT5_PASSWORD = os.getenv("MT5_PASSWORD", "")
MT5_SERVER = os.getenv("MT5_SERVER", "")
MT5_PATH = os.getenv("MT5_PATH", "") or None
ALLOW_LIVE = os.getenv("ALLOW_LIVE", "NO") == "YES_I_UNDERSTAND"
SYMBOL_SUFFIX = os.getenv("SYMBOL_SUFFIX", "")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

# ---------------------------------------------------------------- risk rules
RISK_PER_TRADE = 0.01          # a stopped-out trade loses ~1% of equity
ATR_PERIOD = 14


def load_risk(path: str = os.path.join(os.path.dirname(os.path.abspath(__file__)), "risk.json")) -> dict:
    """Hard limits enforced in code by bot/kill_switch.py. Edit risk.json, not this file."""
    risk = {"max_daily_loss_pct": 2.0, "max_drawdown_pct": 8.0, "max_position_pct": 0.10, "max_open_positions": 5}
    if os.path.exists(path):
        with open(path) as f:
            risk.update(json.load(f))
    for k, v in risk.items():
        if not isinstance(v, (int, float)) or v <= 0:
            raise ValueError(f"risk.json: {k} must be a positive number, got {v!r}")
    return risk


RISK = load_risk()
MAX_DRAWDOWN = RISK["max_drawdown_pct"] / 100   # circuit breaker: close all & halt this far below peak equity
# Safety cap: a position's notional value may not exceed this multiple of equity.
# (ATR sizing alone can create huge positions in quiet markets on a leveraged CFD account.)
MAX_NOTIONAL_X_EQUITY = 3.0
MAX_SPREAD_ATR = 0.25          # skip entries if spread is more than 25% of one ATR
MARGIN_USE_LIMIT = 0.5         # never use more than 50% of free margin on one new trade
# If SPXUSD and NASUSD are both long, block new BTCUSD longs.
CORRELATION_GROUP = ("SPXUSD", "NASUSD")
CORRELATION_BLOCKED = "BTCUSD"

# ---------------------------------------------------------------- bot runtime
MAGIC_NUMBER = 20260101        # tags this bot's orders so it never touches your manual trades
DEVIATION_POINTS = 30          # max slippage allowed on market orders (points)
POLL_SECONDS = 20              # how often the loop wakes up to look for new candles
LOOKBACK_BARS = 400            # candles fetched per instrument (EMA200 needs plenty)
STATE_FILE = "state.json"
TRADES_CSV = "logs/trades.csv"
DAILY_PNL_CSV = "logs/daily_pnl.csv"
SUMMARY_HOURS_UTC = (0, 14)    # send a Telegram summary at these UTC hours (if Telegram is set)

# ---------------------------------------------------------------- backtest
BACKTEST_SLIPPAGE = 0.0005     # 0.05% per fill
BACKTEST_START_EQUITY = 10_000.0
BACKTEST_MONTHS = 6


@dataclass(frozen=True)
class Instrument:
    name: str                  # EBC symbol without suffix
    timeframe: str             # "M15", "H1", "H4"
    strategy: str              # key in bot/strategies/__init__.py
    params: dict = field(default_factory=dict)

    @property
    def symbol(self) -> str:
        return self.name + SYMBOL_SUFFIX


TIMEFRAME_MINUTES = {"M15": 15, "H1": 60, "H4": 240}

INSTRUMENTS = [
    Instrument("SPXUSD", "M15", "mean_reversion", {"period": 20, "z": 1.5, "sl_atr": 1.0}),
    Instrument("NASUSD", "M15", "mean_reversion", {"period": 20, "z": 1.8, "sl_atr": 1.0}),
    Instrument("BTCUSD", "H1", "momentum_breakout",
               {"period": 20, "vol_mult": 1.5, "sl_atr": 2.0, "trail_atr": 2.0}),
    Instrument("XAUUSD", "H4", "trend_following",
               {"fast": 50, "slow": 200, "sl_atr": 3.0, "trail_atr": 3.0}),
    Instrument("XTIUSD", "H4", "trend_following",
               {"fast": 50, "slow": 200, "sl_atr": 3.0, "trail_atr": 3.0}),
]
