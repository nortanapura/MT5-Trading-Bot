"""SPXUSD / NASUSD: buy when price is far below its average, sell when far above, exit at the average."""
from bot.indicators import sma, std
from . import Signal, Strategy


class MeanReversion(Strategy):
    def __init__(self, period=20, z=1.5, **kw):
        super().__init__(**kw)
        self.period, self.z = int(period), float(z)
        self.min_bars = self.period + 20

    def signal(self, df, position):
        close = df["close"]
        mean = sma(close, self.period).iloc[-1]
        sd = std(close, self.period).iloc[-1]
        price = close.iloc[-1]
        if sd != sd or sd == 0:  # NaN / flat market
            return Signal()
        zscore = (price - mean) / sd

        if position == "long" and price >= mean:
            return Signal(exit=True, reason=f"back at mean (z={zscore:.2f})")
        if position == "short" and price <= mean:
            return Signal(exit=True, reason=f"back at mean (z={zscore:.2f})")
        if position is None:
            if zscore < -self.z:
                return Signal(enter="long", reason=f"z={zscore:.2f} below -{self.z}")
            if zscore > self.z:
                return Signal(enter="short", reason=f"z={zscore:.2f} above {self.z}")
        return Signal()
