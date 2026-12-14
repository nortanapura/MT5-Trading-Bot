"""BTCUSD: trade breaks of the 20-bar high/low, but only on strong volume. Uses a trailing ATR stop."""
from . import Signal, Strategy


class MomentumBreakout(Strategy):
    def __init__(self, period=20, vol_mult=1.5, **kw):
        super().__init__(**kw)
        self.period, self.vol_mult = int(period), float(vol_mult)
        self.min_bars = self.period + 20

    def signal(self, df, position):
        # Compare the latest closed bar against the PREVIOUS `period` bars (excluding itself).
        prev = df.iloc[-(self.period + 1):-1]
        last = df.iloc[-1]
        high_n, low_n = prev["high"].max(), prev["low"].min()
        # MT5 gives "tick_volume" for CFDs (number of price updates) - a fine proxy for activity.
        vol_ok = last["tick_volume"] >= self.vol_mult * prev["tick_volume"].mean()

        broke_up = last["close"] > high_n
        broke_down = last["close"] < low_n

        if position == "long" and broke_down:
            return Signal(exit=True, enter="short" if vol_ok else None, reason="broke 20-bar low")
        if position == "short" and broke_up:
            return Signal(exit=True, enter="long" if vol_ok else None, reason="broke 20-bar high")
        if position is None and vol_ok:
            if broke_up:
                return Signal(enter="long", reason="20-bar high break + volume")
            if broke_down:
                return Signal(enter="short", reason="20-bar low break + volume")
        return Signal()
