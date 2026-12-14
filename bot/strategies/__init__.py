from dataclasses import dataclass
from typing import Optional


@dataclass
class Signal:
    """What a strategy wants to do on the latest CLOSED candle."""
    exit: bool = False                 # close the current position
    enter: Optional[str] = None        # "long" / "short" / None
    reason: str = ""


class Strategy:
    min_bars = 50

    def __init__(self, **params):
        self.params = params
        self.sl_atr = float(params.get("sl_atr", 1.0))        # initial hard stop, in ATRs
        self.trail_atr = params.get("trail_atr")               # trailing stop, in ATRs (or None)

    def signal(self, df, position: Optional[str]) -> Signal:  # pragma: no cover
        raise NotImplementedError


def make_strategy(name: str, params: dict) -> Strategy:
    from .mean_reversion import MeanReversion
    from .momentum_breakout import MomentumBreakout
    from .trend_following import TrendFollowing

    table = {
        "mean_reversion": MeanReversion,
        "momentum_breakout": MomentumBreakout,
        "trend_following": TrendFollowing,
    }
    return table[name](**params)
