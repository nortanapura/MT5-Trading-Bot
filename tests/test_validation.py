import json

import pandas as pd
import pytest

import config
from bot import ledger, prediction, validation
from bot.backtest import synthetic_data


@pytest.fixture(scope="module")
def data():
    d = synthetic_data(months=3)
    return {k: d[k] for k in ("SPXUSD", "XAUUSD")}


def test_walk_forward_returns_five_folds(data):
    r = validation.walk_forward(data)
    assert len(r["folds"]) == 5 and 0 <= r["profitable"] <= 5 and isinstance(r["passed"], bool)
    assert all(f["from"] < f["to"] for f in r["folds"])


def test_worst_periods_are_non_overlapping(data):
    ps = validation.worst_periods(data, days=14, k=5)
    assert len(ps) >= 3
    assert all((b - a).days >= 14 for a, b in zip(ps, ps[1:]))


def test_stress_test_structure(data):
    r = validation.stress_test(data)
    assert r["cost_mult"] == 2.0 and len(r["periods"]) >= 3 and isinstance(r["survived"], bool)


def test_higher_costs_make_the_same_trade_worse(data):
    # Compare identical trades: end-of-run equity is not comparable because the drawdown breaker caps losses.
    from bot.backtest import run_backtest
    base, _, _ = run_backtest(data, slippage=config.BACKTEST_SLIPPAGE)
    heavy, _, _ = run_backtest(data, slippage=config.BACKTEST_SLIPPAGE * 4)
    a, b = base[0], heavy[0]
    assert (a.name, a.entry_time, a.direction) == (b.name, b.entry_time, b.direction)
    assert b.pnl < a.pnl


def test_prediction_never_overwritten(tmp_path, monkeypatch):
    monkeypatch.setattr(prediction, "DIR", str(tmp_path))
    p = prediction.create("XAUUSD", 40, 1.3, 10, "gold trends")
    with pytest.raises(FileExistsError):
        prediction.create("XAUUSD", 60, 2.0, 5, "changed my mind")
    assert prediction.load("XAUUSD") == {"win_rate_%": 40, "profit_factor": 1.3, "max_dd_%": -10}
    assert prediction.load("SPXUSD") is None
    pred = prediction.load("XAUUSD")
    assert "close to" in prediction.compare(pred, {"trades": 9, "win_rate_%": 42, "profit_factor": 1.2, "max_dd_%": -11})[0]
    assert len(prediction.compare(pred, {"trades": 9, "win_rate_%": 20, "profit_factor": 0.5, "max_dd_%": -25})) == 3


def test_revision_cap(tmp_path):
    db = ledger.connect(str(tmp_path / "l.db"))
    f = "bot/strategies/trend_following.py"
    for n in range(5):
        hid = ledger.add(db, "tf", "XAUUSD", "t", f, json.dumps({"fast": 10 + n}))
        ledger.record_backtest(db, hid, {})
    assert ledger.revision_count(db, "XAUUSD", f) == 5
    assert ledger.version_exists(db, "XAUUSD", f, json.dumps({"fast": 12}))
    assert not ledger.version_exists(db, "XAUUSD", f, json.dumps({"fast": 99}))
