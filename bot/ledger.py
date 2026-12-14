"""Hypothesis ledger (Step 7 of Ray Fu's self-improving research loop): the team's long-term memory.

One SQLite table, memory/ledger.db, records every idea tested, what happened, and the market regime.
Failed ideas are the most valuable rows: agents search here BEFORE proposing something new.

CLI examples:
  python -m bot.ledger seed                         # add the bot's 5 current strategies
  python -m bot.ledger add "Buy BTC after 3 red days" --market BTCUSD --agent "Price Analyst"
  python -m bot.ledger search --market BTCUSD --status failed
  python -m bot.ledger check "Buy BTC after 3 red days" --market BTCUSD   # was this already tried?
  python -m bot.ledger show 3
  python -m bot.ledger lesson 3 "Fails in choppy markets; costs eat the edge"
  python -m bot.ledger status 3 paused
  python -m bot.ledger variations                   # total attempts (feeds the Deflated Sharpe Ratio)
  python -m bot.ledger review --trades logs/trades.csv   # write paper results from the live log
"""
import argparse
import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Optional

import pandas as pd

import config
from bot.indicators import atr, ema

DB_PATH = os.path.join("memory", "ledger.db")
STATUSES = ("untested", "failed", "passed_backtest_only", "passed_paper", "paused", "retired")
REGIMES = ("trending_up", "trending_down", "choppy", "high_volatility")

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS hypotheses (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    idea             TEXT NOT NULL,                         -- one sentence
    source_agent     TEXT NOT NULL DEFAULT 'human',         -- who proposed it
    market           TEXT NOT NULL,                         -- e.g. BTCUSD
    date_tested      TEXT,                                  -- ISO date of the latest test
    strategy_file    TEXT,                                  -- e.g. bot/strategies/trend_following.py
    strategy_version TEXT,                                  -- version / parameter string
    variations_tried INTEGER NOT NULL DEFAULT 0,            -- every backtest attempt counts
    regime           TEXT CHECK (regime IS NULL OR regime IN ({",".join(repr(r) for r in REGIMES)})),
    backtest_result  TEXT,                                  -- JSON
    sealed_result    TEXT,                                  -- JSON (the untouched final 20-30% of data)
    paper_result     TEXT,                                  -- JSON
    status           TEXT NOT NULL DEFAULT 'untested'
                     CHECK (status IN ({",".join(repr(s) for s in STATUSES)})),
    lessons          TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_market_status ON hypotheses (market, status);
"""


def connect(path: str = DB_PATH) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


# ---------------------------------------------------------------------- write
def add(db, idea: str, market: str, source_agent: str = "human", strategy_file: Optional[str] = None,
        strategy_version: Optional[str] = None) -> int:
    cur = db.execute("INSERT INTO hypotheses (idea, market, source_agent, strategy_file, strategy_version) "
                     "VALUES (?,?,?,?,?)", (idea.strip(), market, source_agent, strategy_file, strategy_version))
    db.commit()
    return cur.lastrowid


def set_status(db, hid: int, status: str) -> None:
    if status not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
    db.execute("UPDATE hypotheses SET status=? WHERE id=?", (status, hid))
    db.commit()


def add_lesson(db, hid: int, lesson: str) -> None:
    row = db.execute("SELECT lessons FROM hypotheses WHERE id=?", (hid,)).fetchone()
    if row is None:
        raise KeyError(f"no hypothesis {hid}")
    text = (row["lessons"] + "\n" if row["lessons"] else "") + f"[{_today()}] {lesson.strip()}"
    db.execute("UPDATE hypotheses SET lessons=? WHERE id=?", (text, hid))
    db.commit()


def record_backtest(db, hid: int, result: dict, regime: Optional[str] = None, variations: int = 1,
                    status: Optional[str] = None) -> None:
    """Store a backtest and COUNT it as an attempt (the honest trial count for the Deflated Sharpe Ratio)."""
    db.execute("UPDATE hypotheses SET backtest_result=?, regime=COALESCE(?, regime), date_tested=?, "
               "variations_tried=variations_tried+? WHERE id=?",
               (json.dumps(result), regime, _today(), variations, hid))
    db.commit()
    if status:
        set_status(db, hid, status)


def record_sealed(db, hid: int, result: dict) -> None:
    db.execute("UPDATE hypotheses SET sealed_result=?, date_tested=? WHERE id=?",
               (json.dumps(result), _today(), hid))
    db.commit()


def record_paper(db, hid: int, result: dict, status: Optional[str] = None) -> None:
    db.execute("UPDATE hypotheses SET paper_result=?, date_tested=? WHERE id=?",
               (json.dumps(result), _today(), hid))
    db.commit()
    if status:
        set_status(db, hid, status)


# ---------------------------------------------------------------------- read
def search(db, market: Optional[str] = None, regime: Optional[str] = None, status: Optional[str] = None,
           text: Optional[str] = None) -> list:
    q, args = "SELECT * FROM hypotheses WHERE 1=1", []
    for col, val in (("market", market), ("regime", regime), ("status", status)):
        if val:
            q += f" AND {col}=?"
            args.append(val)
    if text:
        q += " AND (idea LIKE ? OR lessons LIKE ?)"
        args += [f"%{text}%"] * 2
    return db.execute(q + " ORDER BY id", args).fetchall()


def previously_failed(db, idea: str, market: str) -> list:
    """Research agents call this before proposing an idea. Matches on shared keywords in the same market."""
    norm = lambda t: t.replace(",", " ").replace("_", " ").split()
    words = {w.lower() for w in norm(idea) if len(w) > 3}
    out = []
    for r in search(db, market=market):
        if r["status"] in ("failed", "retired", "paused") and words & {w.lower() for w in norm(r["idea"])}:
            out.append(r)
    return out


def total_variations(db, hid: Optional[int] = None) -> int:
    if hid:
        row = db.execute("SELECT variations_tried n FROM hypotheses WHERE id=?", (hid,)).fetchone()
        return row["n"] if row else 0
    return db.execute("SELECT COALESCE(SUM(variations_tried),0) n FROM hypotheses").fetchone()["n"]


# ---------------------------------------------------------------------- regime tagging
def classify_regime(df: pd.DataFrame) -> str:
    """Label a price history with one of four regimes using simple, transparent rules."""
    close = df["close"]
    a = atr(df, config.ATR_PERIOD)
    rel_vol = (a / close).dropna()
    if len(rel_vol) > 50 and rel_vol.iloc[-1] > 1.5 * rel_vol.median():
        return "high_volatility"
    n = len(df)
    drift = (close.iloc[-1] - close.iloc[0]) / close.iloc[0]
    step = (close.pct_change().abs().mean() or 1e-9)
    trendiness = abs(drift) / (step * n ** 0.5 * 3)   # >1 means clearly more directional than random noise
    f, s = ema(close, 50).iloc[-1], ema(close, 200).iloc[-1]
    if trendiness > 1:
        return "trending_up" if f > s else "trending_down"
    return "choppy"


# ---------------------------------------------------------------------- integrations
def log_backtest_to_ledger(db, instruments, data: dict, summary: pd.DataFrame) -> None:
    """Called by bot.backtest --log-ledger: one row per strategy+market, one attempt counted per run."""
    for inst in instruments:
        rows = summary[summary["instrument"] == inst.name]
        if rows.empty:
            res = {"trades": 0}
        else:
            res = {k: (None if pd.isna(v) else v) for k, v in rows.iloc[0].to_dict().items() if k != "instrument"}
        file = f"bot/strategies/{inst.strategy}.py"
        version = json.dumps(inst.params, sort_keys=True)
        idea = f"{inst.strategy} on {inst.name} {inst.timeframe}"
        found = db.execute("SELECT id, status FROM hypotheses WHERE market=? AND strategy_file=? AND "
                           "strategy_version=?", (inst.name, file, version)).fetchone()
        hid = found["id"] if found else add(db, idea, inst.name, "backtest", file, version)
        # The guide's review thresholds: negative Sharpe fails; >15% drawdown needs adjusting.
        ok = res.get("trades", 0) > 0 and (res.get("sharpe") or 0) > 0 and (res.get("max_dd_%") or 0) >= -15
        keep = found and found["status"] in ("passed_paper", "paused", "retired")
        record_backtest(db, hid, res, regime=classify_regime(data[inst.name]),
                        status=None if keep else ("passed_backtest_only" if ok else "failed"))


MAX_REVISIONS = 5


def revision_count(db, market: str, strategy_file: str) -> int:
    """How many different parameter sets of this strategy on this market have been tried (each is a 'revision')."""
    return db.execute("SELECT COUNT(*) n FROM hypotheses WHERE market=? AND strategy_file=? AND variations_tried>0",
                      (market, strategy_file)).fetchone()["n"]


def version_exists(db, market: str, strategy_file: str, version: str) -> bool:
    return db.execute("SELECT 1 FROM hypotheses WHERE market=? AND strategy_file=? AND strategy_version=?",
                      (market, strategy_file, version)).fetchone() is not None


def sealed_already_used(db, market: str, strategy_file: str) -> bool:
    """The sealed test is a ONE-LOOK exam: any earlier sealed result for this market+strategy file counts,
    even for a different parameter set (otherwise you could tune on the sealed data)."""
    return db.execute("SELECT 1 FROM hypotheses WHERE market=? AND strategy_file=? AND sealed_result IS NOT NULL",
                      (market, strategy_file)).fetchone() is not None


MIN_SEALED_TRADES = 5


def log_sealed_to_ledger(db, instruments, summary: pd.DataFrame) -> dict:
    """Store sealed-test results. Pass -> lesson only; fail -> status 'failed'; too few trades -> inconclusive."""
    verdicts = {}
    for inst in instruments:
        rows = summary[summary["instrument"] == inst.name]
        res = {"trades": 0} if rows.empty else {k: (None if pd.isna(v) else v)
                                                for k, v in rows.iloc[0].to_dict().items() if k != "instrument"}
        file, version = f"bot/strategies/{inst.strategy}.py", json.dumps(inst.params, sort_keys=True)
        row = db.execute("SELECT id FROM hypotheses WHERE market=? AND strategy_file=? AND strategy_version=?",
                         (inst.name, file, version)).fetchone()
        hid = row["id"] if row else add(db, f"{inst.strategy} on {inst.name} {inst.timeframe}", inst.name,
                                        "sealed test", file, version)
        if res.get("trades", 0) < MIN_SEALED_TRADES:
            verdict = "inconclusive"
        elif (res.get("sharpe") or 0) > 0 and (res.get("max_dd_%") or 0) >= -15:
            verdict = "passed"
        else:
            verdict = "failed"
        record_sealed(db, hid, {**res, "verdict": verdict})
        if verdict == "failed":
            set_status(db, hid, "failed")
        add_lesson(db, hid, f"Sealed test {verdict} ({res.get('trades', 0)} trades, sharpe={res.get('sharpe')})")
        verdicts[inst.name] = verdict
    return verdicts


def review_paper(db, trades_csv: str) -> list:
    """Summarise logs/trades.csv per instrument into each matching hypothesis' paper_result.
    Status is NOT changed automatically: promotion to passed_paper is a human decision."""
    df = pd.read_csv(trades_csv)
    notes = []
    for name, g in df.groupby("instrument"):
        wins, losses = g[g.pnl > 0].pnl.sum(), -g[g.pnl <= 0].pnl.sum()
        res = {"trades": int(len(g)), "net_pnl": round(float(g.pnl.sum()), 2),
               "win_rate_%": round(100 * float((g.pnl > 0).mean()), 1),
               "profit_factor": round(float(wins / losses), 2) if losses else None}
        for r in search(db, market=name):
            if r["strategy_file"]:
                record_paper(db, r["id"], res)
                notes.append(f"#{r['id']} {r['idea']}: {res}")
    return notes


def seed(db) -> int:
    n = 0
    for inst in config.INSTRUMENTS:
        file, version = f"bot/strategies/{inst.strategy}.py", json.dumps(inst.params, sort_keys=True)
        if not db.execute("SELECT 1 FROM hypotheses WHERE market=? AND strategy_file=? AND strategy_version=?",
                          (inst.name, file, version)).fetchone():
            add(db, f"{inst.strategy} on {inst.name} {inst.timeframe} (from Ray Fu trading-bot guide)",
                inst.name, "Ray Fu guide", file, version)
            n += 1
    return n


# ---------------------------------------------------------------------- CLI
def _print(rows):
    for r in rows:
        print(f"#{r['id']:<3} [{r['status']}] {r['market']} | {r['idea']}  (variations={r['variations_tried']}, "
              f"regime={r['regime']}, tested={r['date_tested']})")
    if not rows:
        print("(nothing found)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=DB_PATH)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("add"); p.add_argument("idea"); p.add_argument("--market", required=True)
    p.add_argument("--agent", default="human")
    p = sub.add_parser("search"); [p.add_argument(f"--{k}") for k in ("market", "regime", "status", "text")]
    p = sub.add_parser("check"); p.add_argument("idea"); p.add_argument("--market", required=True)
    p = sub.add_parser("show"); p.add_argument("id", type=int)
    p = sub.add_parser("lesson"); p.add_argument("id", type=int); p.add_argument("text")
    p = sub.add_parser("status"); p.add_argument("id", type=int); p.add_argument("status", choices=STATUSES)
    sub.add_parser("variations"); sub.add_parser("seed")
    p = sub.add_parser("review"); p.add_argument("--trades", default=config.TRADES_CSV)
    a = ap.parse_args()
    db = connect(a.db)

    if a.cmd == "add":
        print("Added #", add(db, a.idea, a.market, a.agent))
    elif a.cmd == "search":
        _print(search(db, a.market, a.regime, a.status, a.text))
    elif a.cmd == "check":
        hits = previously_failed(db, a.idea, a.market)
        _print(hits)
        if hits:
            print("-> Similar ideas already failed/paused. Don't repeat unless market conditions clearly changed.")
    elif a.cmd == "show":
        r = db.execute("SELECT * FROM hypotheses WHERE id=?", (a.id,)).fetchone()
        print(json.dumps(dict(r), indent=2) if r else "not found")
    elif a.cmd == "lesson":
        add_lesson(db, a.id, a.text)
    elif a.cmd == "status":
        set_status(db, a.id, a.status)
    elif a.cmd == "variations":
        print("Total backtest attempts:", total_variations(db))
    elif a.cmd == "seed":
        print("Seeded", seed(db), "strategies")
    elif a.cmd == "review":
        print("\n".join(review_paper(db, a.trades)) or "no matching hypotheses")


if __name__ == "__main__":
    main()
