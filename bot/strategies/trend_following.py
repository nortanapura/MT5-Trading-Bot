"""XAUUSD / XTIUSD: 50/200 EMA crossover on 4-hour candles, with a wide trailing ATR stop."""
from bot.indicators import ema
from . import Signal, Strategy


class TrendFollowing(Strategy):
    def __init__(self, fast=50, slow=200, **kw):
        super().__init__(**kw)
        self.fast, self.slow = int(fast), int(slow)
        self.min_bars = self.slow + 50

    def signal(self, df, position):
        f, s = ema(df["close"], self.fast), ema(df["close"], self.slow)
        crossed_up = f.iloc[-2] <= s.iloc[-2] and f.iloc[-1] > s.iloc[-1]
        crossed_down = f.iloc[-2] >= s.iloc[-2] and f.iloc[-1] < s.iloc[-1]

        # Trades only on a fresh cross, so the bot never jumps into an old trend mid-way.
        if position == "long" and crossed_down:
            return Signal(exit=True, enter="short", reason="EMA50 crossed below EMA200")
        if position == "short" and crossed_up:
            return Signal(exit=True, enter="long", reason="EMA50 crossed above EMA200")
        if position is None:
            if crossed_up:
                return Signal(enter="long", reason="EMA50 crossed above EMA200")
            if crossed_down:
                return Signal(enter="short", reason="EMA50 crossed below EMA200")
        return Signal()
