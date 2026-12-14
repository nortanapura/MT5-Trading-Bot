"""Code-enforced kill switch (Step 5 of the research-loop guide).

Every NEW entry order must pass check_order() before it is sent. The limits live in risk.json,
not in any prompt or strategy, so no strategy (or AI agent) can talk its way around them.
Closing trades and tightening stops are never blocked.

  max_daily_loss_pct   stop opening trades for the rest of the UTC day once equity is this % below the day's start
  max_drawdown_pct     stop opening trades (and the main loop closes everything) this % below peak equity
  max_position_pct     one position may use at most this fraction of equity as MARGIN (0.10 = 10%)
  max_open_positions   never hold more than this many bot positions at once
"""
from dataclasses import dataclass
from typing import Optional

import config


@dataclass
class Decision:
    allowed: bool
    reason: str = ""


def check_order(*, equity: float, peak_equity: float, day_start_equity: float, open_positions: int,
                margin: Optional[float] = None, halted: bool = False, risk: Optional[dict] = None) -> Decision:
    """Return Decision(allowed, reason) for a proposed NEW position.
    `margin` is the margin the new position would need (None = unknown, e.g. in backtests)."""
    risk = risk or config.RISK
    if halted:
        return Decision(False, "bot is halted (circuit breaker) - manual review required")
    if peak_equity > 0:
        dd = (1 - equity / peak_equity) * 100
        if dd >= risk["max_drawdown_pct"]:
            return Decision(False, f"drawdown {dd:.1f}% >= limit {risk['max_drawdown_pct']}%")
    if day_start_equity > 0:
        loss = (1 - equity / day_start_equity) * 100
        if loss >= risk["max_daily_loss_pct"]:
            return Decision(False, f"daily loss {loss:.1f}% >= limit {risk['max_daily_loss_pct']}%")
    if open_positions >= risk["max_open_positions"]:
        return Decision(False, f"{open_positions} open positions >= limit {risk['max_open_positions']}")
    if margin is not None and equity > 0 and margin > equity * risk["max_position_pct"]:
        return Decision(False, f"margin {margin:.2f} is {margin / equity:.1%} of equity, "
                               f"limit {risk['max_position_pct']:.0%} per position")
    return Decision(True)
