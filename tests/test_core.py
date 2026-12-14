import types

import numpy as np
import pandas as pd

import config
from bot import risk_manager
from bot.backtest import run_backtest, synthetic_data
from bot.indicators import atr, ema
from bot.strategies.mean_reversion import MeanReversion
from bot.strategies.momentum_breakout import MomentumBreakout
from bot.strategies.trend_following import TrendFollowing


def frame(close, vol=500):
    close = np.asarray(close, float)
    return pd.DataFrame({"open": close, "high": close + 1, "low": close - 1, "close": close,
                         "tick_volume": np.full(len(close), vol)},
                        index=pd.date_range("2026-01-01", periods=len(close), freq="15min"))


def test_atr_positive():
    assert atr(frame(np.linspace(100, 110, 60))).iloc[-1] > 0


def test_mean_reversion_long_short_and_exit():
    base = [100.0] * 40 + [100, 101] * 5
    s = MeanReversion(period=20, z=1.5)
    assert s.signal(frame(base + [90]), None).enter == "long"
    assert s.signal(frame(base + [110]), None).enter == "short"
    assert s.signal(frame(base + [100]), None).enter is None
    assert s.signal(frame([100] * 40 + [90] * 3 + [100.6]), "long").exit


def test_breakout_needs_volume():
    df = frame([100] * 40)
    df.iloc[-1, df.columns.get_loc("close")] = 150
    df.iloc[-1, df.columns.get_loc("high")] = 151
    s = MomentumBreakout(period=20, vol_mult=1.5)
    assert s.signal(df, None).enter is None            # no volume spike
    df.iloc[-1, df.columns.get_loc("tick_volume")] = 2000
    assert s.signal(df, None).enter == "long"


def test_trend_cross_detected_once():
    close = list(np.linspace(200, 100, 300)) + list(np.linspace(100, 300, 150))
    s = TrendFollowing(fast=50, slow=200)
    f, sl = ema(pd.Series(close), 50), ema(pd.Series(close), 200)
    cross = next(i for i in range(250, len(close)) if f[i] > sl[i] and f[i - 1] <= sl[i - 1])
    assert s.signal(frame(close[:cross + 1]), None).enter == "long"
    assert s.signal(frame(close[:cross + 2]), None).enter is None


def test_lots_sizing_risks_one_percent():
    sym = types.SimpleNamespace(trade_tick_size=0.01, trade_tick_value=1.0, trade_contract_size=100,
                                volume_min=0.01, volume_max=100, volume_step=0.01)
    lots = risk_manager.lots_for_risk(10_000, distance=20.0, price=2700, sym=sym)
    loss = lots * 20.0 / 0.01 * 1.0
    assert 0 < loss <= 100.0001 and loss > 80          # ~1% of 10k, rounded down to the lot step


def test_min_lot_too_big_returns_zero():
    sym = types.SimpleNamespace(trade_tick_size=0.01, trade_tick_value=1.0, trade_contract_size=100,
                                volume_min=1.0, volume_max=100, volume_step=1.0)
    assert risk_manager.lots_for_risk(1_000, distance=20.0, price=2700, sym=sym) == 0.0


def test_trailing_only_tightens():
    assert risk_manager.trail_stop("long", 95, 110, 2, 2) == 106
    assert risk_manager.trail_stop("long", 95, 96, 2, 2) == 95
    assert risk_manager.trail_stop("short", 105, 90, 2, 2) == 94
    assert risk_manager.trail_stop("short", 105, 104, 2, 2) == 105


def test_correlation_filter():
    both = {"SPXUSD": "long", "NASUSD": "long"}
    assert risk_manager.correlation_blocked("BTCUSD", "long", both)
    assert not risk_manager.correlation_blocked("BTCUSD", "short", both)
    assert not risk_manager.correlation_blocked("BTCUSD", "long", {"SPXUSD": "long"})


def test_circuit_breaker():
    assert risk_manager.breaker_tripped(9100, 10000)
    assert not risk_manager.breaker_tripped(9300, 10000)


def test_backtest_runs_and_losses_capped_near_one_percent():
    data = synthetic_data(months=1)
    trades, curve, _ = run_backtest(data, instruments=[i for i in config.INSTRUMENTS if i.name in ("XAUUSD", "SPXUSD")])
    assert len(curve) > 0
    # no single trade should lose much more than ~1% (+ slippage/gap allowance)
    assert all(t.pnl > -0.03 * config.BACKTEST_START_EQUITY for t in trades)
