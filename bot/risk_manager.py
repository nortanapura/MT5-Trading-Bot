"""Position sizing, trailing stops, correlation filter and the drawdown circuit breaker.

Sizing idea (adapted from the guide): every trade is sized so that if the hard stop is hit,
the loss is RISK_PER_TRADE (1%) of equity. Quiet markets -> bigger size, volatile -> smaller.
"""
import math
from typing import Optional

import config


def stop_distance(atr_value: float, sl_atr: float) -> float:
    return atr_value * sl_atr


def stop_price(direction: str, entry: float, distance: float) -> float:
    return entry - distance if direction == "long" else entry + distance


def units_for_risk(equity: float, distance: float, risk_pct: float = config.RISK_PER_TRADE,
                   price: Optional[float] = None) -> float:
    """Number of 'underlying units' (e.g. ounces of gold) so a stop-out loses risk_pct of equity.
    Applies the notional cap too. Used by the backtester; live trading converts via contract size."""
    if distance <= 0:
        return 0.0
    units = equity * risk_pct / distance
    if price:
        units = min(units, equity * config.MAX_NOTIONAL_X_EQUITY / price)
    return units


def lots_for_risk(equity: float, distance: float, price: float, sym) -> float:
    """Convert a risk budget to MT5 lots.

    `sym` is an object with: trade_tick_size, trade_tick_value, trade_contract_size,
    volume_min, volume_max, volume_step (what MT5 symbol_info() returns).
    Returns 0.0 if even the minimum lot would risk far more than intended.
    """
    if distance <= 0 or sym.trade_tick_size <= 0 or sym.trade_tick_value <= 0:
        return 0.0
    loss_per_lot = distance / sym.trade_tick_size * sym.trade_tick_value
    risk_money = equity * config.RISK_PER_TRADE
    lots = risk_money / loss_per_lot

    # notional cap
    notional_per_lot = price * sym.trade_contract_size
    if notional_per_lot > 0:
        lots = min(lots, equity * config.MAX_NOTIONAL_X_EQUITY / notional_per_lot)

    lots = min(lots, sym.volume_max)
    steps = math.floor(lots / sym.volume_step + 1e-9)
    lots = round(steps * sym.volume_step, 8)
    if lots < sym.volume_min:
        # Can't trade smaller than the minimum lot; only accept if risk stays within 2x budget.
        if sym.volume_min * loss_per_lot <= 2 * risk_money:
            return sym.volume_min
        return 0.0
    return lots


def trail_stop(direction: str, current_sl: float, close: float, atr_value: float, mult: float) -> float:
    """Ratchet the stop toward price. It only ever tightens, never widens."""
    if direction == "long":
        return max(current_sl, close - mult * atr_value)
    return min(current_sl, close + mult * atr_value)


def correlation_blocked(name: str, direction: str, open_positions: dict) -> bool:
    """open_positions: {instrument_name: 'long'/'short'}"""
    if name != config.CORRELATION_BLOCKED or direction != "long":
        return False
    return all(open_positions.get(n) == "long" for n in config.CORRELATION_GROUP)


def breaker_tripped(equity: float, peak: float) -> bool:
    return peak > 0 and equity < peak * (1 - config.MAX_DRAWDOWN)
