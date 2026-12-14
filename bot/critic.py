"""Weekly Critic (Step 6 of the research-loop guide): a post-mortem on the last 7 days of live trading.

It reads logs/trades.csv, compares each instrument's live results with what the backtest promised
(from memory/ledger.db), checks that stops kept losses near the 1% risk budget, writes
journal/review-YYYY-MM-DD.md, adds lessons to the ledger, and RECOMMENDS pausing weak strategies.

  python -m bot.critic                      # report for the last 7 days
  python -m bot.critic --equity 10000       # equity used to measure losses in "R" (1R = 1% of equity)
  python -m bot.critic --apply-pauses       # also mark recommended strategies "paused" in the ledger

Run it every Sunday (Windows Task Scheduler, see README). The Critic never touches open trades:
a "paused" ledger status is a flag for YOU to act on (e.g. remove the instrument from config.INSTRUMENTS).
"""
import argparse
import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional

import pandas as pd

import config
from bot import ledger, notifier

MIN_TRADES_FOR_VERDICT = 3
PAUSE_NET_R = -3.0          # net loss of 3R (= 3% of equity) in the week -> recommend pause
STOP_BREACH_R = -1.5        # a single loss worse than this means the stop did not do its job
WIN_RATE_GAP = 25.0         # live win rate this many points below backtest (with enough trades)
MIN_TRADES_FOR_GAP = 8


@dataclass
class Finding:
    instrument: str
    trades: int
    net_pnl: float
    net_r: float
    win_rate: Optional[float]
    profit_factor: Optional[float]
    worst_r: Optional[float]
    notes: list = field(default_factory=list)       # observations (become ledger lessons)
    pause: bool = False
    verdict: str = "ok"                              # ok | watch | pause | insufficient data


def load_window(trades_csv: str, now: datetime, days: int = 7) -> pd.DataFrame:
    df = pd.read_csv(trades_csv)
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    return df[df["timestamp"] >= now - timedelta(days=days)]


def _backtest_expectation(db, name: str) -> Optional[dict]:
    for r in ledger.search(db, market=name):
        if r["strategy_file"] and r["backtest_result"]:
            return json.loads(r["backtest_result"])
    return None


def analyze(window: pd.DataFrame, equity: float, expectations: dict) -> list:
    """Pure function (easy to test): trades in the window -> one Finding per instrument."""
    one_r = equity * config.RISK_PER_TRADE
    findings = []
    for name in sorted(set(window["instrument"]) | set(expectations)):
        g = window[window["instrument"] == name]
        n = len(g)
        if n == 0:
            findings.append(Finding(name, 0, 0.0, 0.0, None, None, None, ["no trades this week"],
                                    verdict="insufficient data"))
            continue
        pnl = g["pnl"]
        gross_w, gross_l = pnl[pnl > 0].sum(), -pnl[pnl <= 0].sum()
        f = Finding(name, n, round(float(pnl.sum()), 2), round(float(pnl.sum() / one_r), 2),
                    round(100 * float((pnl > 0).mean()), 1),
                    round(float(gross_w / gross_l), 2) if gross_l else None,
                    round(float(pnl.min() / one_r), 2))
        exp = expectations.get(name)

        if n < MIN_TRADES_FOR_VERDICT:
            f.verdict = "insufficient data"
            f.notes.append(f"only {n} trade(s); too few to judge")
            findings.append(f)
            continue

        # 1) did the stops work?
        if f.worst_r <= STOP_BREACH_R:
            f.notes.append(f"STOP DISCIPLINE: worst loss was {f.worst_r}R (budget is -1R). "
                           "Check for gaps, wide spreads or slippage around that trade.")
            f.pause = True
        # 2) weekly damage
        if f.net_r <= PAUSE_NET_R:
            f.notes.append(f"lost {abs(f.net_r)}R in 7 days (>= {abs(PAUSE_NET_R)}R threshold)")
            f.pause = True
        # 3) live vs backtest
        if exp:
            bt_wr, bt_pf = exp.get("win_rate_%"), exp.get("profit_factor")
            if bt_wr is not None and n >= MIN_TRADES_FOR_GAP and f.win_rate <= bt_wr - WIN_RATE_GAP:
                f.notes.append(f"win rate {f.win_rate}% is far below the backtest's {bt_wr}%")
                f.pause = True
            if bt_pf and bt_pf > 1 and f.profit_factor is not None and f.profit_factor < 1:
                f.notes.append(f"profit factor {f.profit_factor} < 1 but backtest promised {bt_pf}")
                f.verdict = "watch"
            if bt_wr is not None and abs(f.win_rate - bt_wr) <= 10 and not f.pause:
                f.notes.append(f"behaving close to the backtest (win rate {f.win_rate}% vs {bt_wr}%)")
        else:
            f.notes.append("no backtest in the ledger to compare with: run bot.backtest --log-ledger")

        if f.pause:
            f.verdict = "pause"
        elif f.net_r < 0 and f.verdict == "ok":
            f.verdict = "watch"
        findings.append(f)
    return findings


def render(findings: list, now: datetime, equity: float, days: int) -> str:
    total = sum(f.net_pnl for f in findings)
    lines = [f"# Weekly review — {now:%Y-%m-%d}", "",
             f"Window: last {days} days · equity used for R: {equity:,.0f} (1R = {equity * config.RISK_PER_TRADE:,.0f})",
             f"Total net P&L: **{total:+,.2f}**", "",
             "| Instrument | Trades | Net P&L | Net R | Win % | Profit factor | Worst R | Verdict |",
             "|---|---|---|---|---|---|---|---|"]
    for f in findings:
        lines.append(f"| {f.instrument} | {f.trades} | {f.net_pnl:+,.2f} | {f.net_r:+.2f} | "
                     f"{'-' if f.win_rate is None else f.win_rate} | {'-' if f.profit_factor is None else f.profit_factor} | "
                     f"{'-' if f.worst_r is None else f.worst_r} | **{f.verdict}** |")
    lines += ["", "## Notes"]
    for f in findings:
        for note in f.notes:
            lines.append(f"- **{f.instrument}**: {note}")
    paused = [f.instrument for f in findings if f.pause]
    lines += ["", "## Recommendation",
              ("Pause: " + ", ".join(paused) + ". Review these before trading them again.") if paused
              else "No strategy needs pausing this week.",
              "", "_Rule-based review, not financial advice. A week is a small sample: don't over-react to noise._"]
    return "\n".join(lines) + "\n"


def run(trades_csv: str, equity: float, days: int = 7, apply_pauses: bool = False,
        now: Optional[datetime] = None, db_path: str = ledger.DB_PATH, out_dir: str = "journal") -> str:
    now = now or datetime.now(timezone.utc)
    db = ledger.connect(db_path)
    window = load_window(trades_csv, now, days)
    expectations = {i.name: e for i in config.INSTRUMENTS if (e := _backtest_expectation(db, i.name))}
    findings = analyze(window, equity, expectations)
    report = render(findings, now, equity, days)

    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"review-{now:%Y-%m-%d}.md")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(report)

    # Write the lessons back to the ledger so next week's research starts from them.
    for f in findings:
        for r in ledger.search(db, market=f.instrument):
            if not r["strategy_file"]:
                continue
            for note in f.notes:
                if "too few" not in note and "no trades" not in note:
                    ledger.add_lesson(db, r["id"], f"Weekly review {now:%Y-%m-%d}: {note}")
            if f.pause and apply_pauses:
                ledger.set_status(db, r["id"], "paused")
    paused = [f.instrument for f in findings if f.pause]
    notifier.send(f"Weekly review saved to {path}. " + (f"Recommend pausing: {', '.join(paused)}" if paused else "All OK."))
    return path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--trades", default=config.TRADES_CSV)
    ap.add_argument("--equity", type=float, default=config.BACKTEST_START_EQUITY)
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--apply-pauses", action="store_true")
    a = ap.parse_args()
    if not os.path.exists(a.trades):
        raise SystemExit(f"{a.trades} not found: the bot has not closed any trades yet.")
    path = run(a.trades, a.equity, a.days, a.apply_pauses)
    print(open(path, encoding="utf-8").read())


if __name__ == "__main__":
    main()
