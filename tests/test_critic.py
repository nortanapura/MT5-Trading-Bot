import json
from datetime import datetime, timezone

import pandas as pd

from bot import critic, ledger

NOW = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)


def trades(rows):
    return pd.DataFrame(rows, columns=["instrument", "pnl"]).assign(
        timestamp=pd.Timestamp("2026-12-12", tz="UTC"))


def by(findings, name):
    return next(f for f in findings if f.instrument == name)


def test_few_trades_no_verdict():
    f = by(critic.analyze(trades([("SPXUSD", -100)] * 2), 10_000, {}), "SPXUSD")
    assert f.verdict == "insufficient data" and not f.pause


def test_big_weekly_loss_recommends_pause():
    f = by(critic.analyze(trades([("BTCUSD", -100)] * 4), 10_000, {}), "BTCUSD")  # -4R
    assert f.pause and f.verdict == "pause"


def test_stop_breach_flagged():
    f = by(critic.analyze(trades([("XAUUSD", 50), ("XAUUSD", 40), ("XAUUSD", -180)]), 10_000, {}), "XAUUSD")
    assert f.pause and any("STOP DISCIPLINE" in n for n in f.notes)


def test_matches_backtest_is_ok():
    exp = {"XAUUSD": {"win_rate_%": 50.0, "profit_factor": 1.5}}
    rows = [("XAUUSD", 100), ("XAUUSD", -90), ("XAUUSD", 120), ("XAUUSD", -80)]
    f = by(critic.analyze(trades(rows), 10_000, exp), "XAUUSD")
    assert f.verdict == "ok" and any("close to the backtest" in n for n in f.notes)


def test_win_rate_gap_vs_backtest():
    exp = {"NASUSD": {"win_rate_%": 60.0, "profit_factor": 1.4}}
    rows = [("NASUSD", 20)] * 2 + [("NASUSD", -30)] * 6
    assert by(critic.analyze(trades(rows), 10_000, exp), "NASUSD").pause


def test_end_to_end_writes_report_and_ledger(tmp_path):
    db_path = str(tmp_path / "l.db")
    db = ledger.connect(db_path)
    hid = ledger.add(db, "trend_following on XAUUSD", "XAUUSD", "t", "bot/strategies/trend_following.py", "{}")
    ledger.record_backtest(db, hid, {"win_rate_%": 50, "profit_factor": 1.4})
    csv = tmp_path / "trades.csv"
    pd.DataFrame({"timestamp": ["2026-12-12T10:00:00+00:00"] * 3, "instrument": ["XAUUSD"] * 3,
                  "direction": ["long"] * 3, "entry_price": [1] * 3, "exit_price": [1] * 3,
                  "pnl": [-120.0, -100.0, -90.0], "position_size": [0.1] * 3}).to_csv(csv, index=False)
    path = critic.run(str(csv), 10_000, apply_pauses=True, now=NOW, db_path=db_path, out_dir=str(tmp_path / "j"))
    assert "XAUUSD" in open(path).read() and path.endswith("review-2026-12-14.md")
    row = ledger.search(ledger.connect(db_path), market="XAUUSD")[0]
    assert row["status"] == "paused" and "Weekly review" in row["lessons"]
