import pytest

from bot import ledger
from bot.backtest import run_backtest, summarize, synthetic_data
import config


@pytest.fixture
def db(tmp_path):
    return ledger.connect(str(tmp_path / "l.db"))


def test_add_search_and_status(db):
    hid = ledger.add(db, "Buy BTC after three red days", "BTCUSD", "Price Analyst")
    assert ledger.search(db, market="BTCUSD")[0]["status"] == "untested"
    ledger.set_status(db, hid, "failed")
    assert [r["id"] for r in ledger.search(db, status="failed")] == [hid]
    with pytest.raises(ValueError):
        ledger.set_status(db, hid, "great")


def test_variations_are_counted(db):
    hid = ledger.add(db, "idea", "XAUUSD")
    ledger.record_backtest(db, hid, {"sharpe": 1.0}, regime="choppy")
    ledger.record_backtest(db, hid, {"sharpe": 1.1}, variations=2)
    assert ledger.total_variations(db, hid) == 3 and ledger.total_variations(db) == 3


def test_regime_constraint(db):
    hid = ledger.add(db, "idea", "XAUUSD")
    with pytest.raises(Exception):
        ledger.record_backtest(db, hid, {}, regime="sideways")


def test_previously_failed_and_lessons(db):
    hid = ledger.add(db, "Buy BTC after three red days", "BTCUSD")
    ledger.set_status(db, hid, "failed")
    ledger.add_lesson(db, hid, "costs ate the edge")
    assert ledger.previously_failed(db, "Buy Bitcoin after red days again", "BTCUSD")
    assert not ledger.previously_failed(db, "Buy BTC after three red days", "XAUUSD")
    assert "costs ate the edge" in ledger.search(db, text="costs")[0]["lessons"]


def test_backtest_logging_and_seed(db):
    assert ledger.seed(db) == 5 and ledger.seed(db) == 0
    insts = [i for i in config.INSTRUMENTS if i.name in ("XAUUSD", "SPXUSD")]
    data = synthetic_data(months=1)
    trades, curve, _ = run_backtest(data, instruments=insts)
    ledger.log_backtest_to_ledger(db, insts, data, summarize(trades, curve, config.BACKTEST_START_EQUITY))
    assert ledger.total_variations(db) == 2
    assert all(r["regime"] in ledger.REGIMES for r in ledger.search(db) if r["market"] in ("XAUUSD", "SPXUSD"))
