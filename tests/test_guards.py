import numpy as np
import pandas as pd
import pytest

import config
from bot import kill_switch, ledger
from bot.backtest import run_backtest, split_data, summarize, synthetic_data
from bot.stats import deflated_sharpe

BASE = dict(equity=10_000, peak_equity=10_000, day_start_equity=10_000, open_positions=0)


def test_all_clear():
    assert kill_switch.check_order(**BASE, margin=500).allowed


def test_daily_loss_blocks():
    d = kill_switch.check_order(**{**BASE, "equity": 9_790})          # -2.1% on the day
    assert not d.allowed and "daily loss" in d.reason
    assert kill_switch.check_order(**{**BASE, "equity": 9_850}).allowed


def test_drawdown_blocks():
    d = kill_switch.check_order(**{**BASE, "equity": 9_190, "day_start_equity": 9_200})   # -8.1% from peak
    assert not d.allowed and "drawdown" in d.reason


def test_max_positions_and_margin_and_halt():
    assert not kill_switch.check_order(**{**BASE, "open_positions": 5}).allowed
    assert not kill_switch.check_order(**BASE, margin=1_001).allowed       # >10% of equity as margin
    assert kill_switch.check_order(**BASE, margin=999).allowed
    assert not kill_switch.check_order(**BASE, halted=True).allowed


def test_custom_limits_and_validation(tmp_path):
    p = tmp_path / "risk.json"
    p.write_text('{"max_open_positions": 1}')
    assert config.load_risk(str(p))["max_open_positions"] == 1
    p.write_text('{"max_daily_loss_pct": -3}')
    with pytest.raises(ValueError):
        config.load_risk(str(p))


def test_dsr_more_trials_means_lower_confidence():
    rng = np.random.default_rng(0)
    r = pd.Series(rng.normal(0.001, 0.01, 250))
    one, many = deflated_sharpe(r, 1), deflated_sharpe(r, 200)
    assert 0 <= many < one <= 1
    assert np.isnan(deflated_sharpe(r.head(5), 1))


def test_dsr_pure_noise_is_not_convincing():
    r = pd.Series(np.random.default_rng(3).normal(0, 0.01, 300))
    assert deflated_sharpe(r, 50) < 0.5


def test_split_is_75_25_and_sealed_candles_not_traded():
    data = synthetic_data(months=2)
    dev, starts = split_data(data)
    n = len(data["XAUUSD"])
    assert len(dev["XAUUSD"]) == int(n * 0.75) and starts["XAUUSD"] == data["XAUUSD"].index[int(n * 0.75)]
    insts = [i for i in config.INSTRUMENTS if i.name == "SPXUSD"]
    trades, _, _ = run_backtest(dev, instruments=insts)
    assert all(t.exit_time <= dev["SPXUSD"].index[-1] + pd.Timedelta(minutes=15) for t in trades)
    s_trades, _, _ = run_backtest(data, instruments=insts, event_start=starts)
    assert all(t.entry_time > starts["SPXUSD"] for t in s_trades)       # nothing traded before the seal


def test_sealed_is_one_look(tmp_path):
    db = ledger.connect(str(tmp_path / "l.db"))
    insts = [i for i in config.INSTRUMENTS if i.name == "XAUUSD"]
    ledger.seed(db)
    assert not ledger.sealed_already_used(db, "XAUUSD", "bot/strategies/trend_following.py")
    summ = pd.DataFrame([{"instrument": "XAUUSD", "trades": 10, "sharpe": -1.0, "max_dd_%": -5.0}])
    assert ledger.log_sealed_to_ledger(db, insts, summ) == {"XAUUSD": "failed"}
    assert ledger.sealed_already_used(db, "XAUUSD", "bot/strategies/trend_following.py")
    row = ledger.search(db, market="XAUUSD")[0]
    assert row["status"] == "failed"


def test_sealed_few_trades_inconclusive(tmp_path):
    db = ledger.connect(str(tmp_path / "l.db"))
    insts = [i for i in config.INSTRUMENTS if i.name == "XAUUSD"]
    summ = pd.DataFrame([{"instrument": "XAUUSD", "trades": 2, "sharpe": 3.0, "max_dd_%": -1.0}])
    assert ledger.log_sealed_to_ledger(db, insts, summ) == {"XAUUSD": "inconclusive"}


def test_backtest_respects_max_open_positions(monkeypatch):
    monkeypatch.setitem(config.RISK, "max_open_positions", 1)
    data = synthetic_data(months=1)
    trades, _, _ = run_backtest(data)
    events = sorted([(t.entry_time, 1) for t in trades] + [(t.exit_time, -1) for t in trades],
                    key=lambda e: (e[0], e[1]))
    open_n = 0
    for _, d in events:
        open_n += d
        assert open_n <= 1
