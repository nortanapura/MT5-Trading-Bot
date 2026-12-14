"""Deflated Sharpe Ratio (Bailey & Lopez de Prado): how likely is it that a strategy's Sharpe is real
rather than the lucky best of N attempts?"""
import math
from statistics import NormalDist

import pandas as pd

_N = NormalDist()
_EULER = 0.5772156649015329


def deflated_sharpe(returns: pd.Series, n_trials: int) -> float:
    """Probability (0..1) that the true Sharpe is > 0 after accounting for `n_trials` attempts.

    returns: periodic (e.g. daily) returns. n_trials: total backtest attempts across ALL ideas (the ledger's
    total_variations). Rule of thumb: >= 0.95 is convincing, < 0.5 is probably luck. Returns NaN if the
    sample is too short (< 10 observations).

    Simplification: the spread of Sharpe ratios across trials is assumed to be the null estimator spread 1/sqrt(T)
    (we only store the trial COUNT, not every trial's Sharpe).
    """
    r = returns.dropna()
    t = len(r)
    if t < 10 or r.std() == 0:
        return float("nan")
    sr = r.mean() / r.std()
    skew, kurt = r.skew(), r.kurt() + 3          # pandas gives excess kurtosis; the formula wants raw
    n = max(int(n_trials), 1)
    if n == 1:
        sr0 = 0.0
    else:
        sr0 = math.sqrt(1 / t) * ((1 - _EULER) * _N.inv_cdf(1 - 1 / n) + _EULER * _N.inv_cdf(1 - 1 / (n * math.e)))
    denom = 1 - skew * sr + (kurt - 1) / 4 * sr ** 2
    if denom <= 0:
        return float("nan")
    return _N.cdf((sr - sr0) * math.sqrt(t - 1) / math.sqrt(denom))
