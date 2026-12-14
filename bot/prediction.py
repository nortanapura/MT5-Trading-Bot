"""Write down what you EXPECT before you backtest (Step 4 rule). The file is never overwritten, so you can't
quietly move the goalposts after seeing results.

  python -m bot.prediction create XAUUSD --win-rate 40 --profit-factor 1.3 --max-dd 10 --why "gold trends for weeks"
  python -m bot.prediction show XAUUSD
"""
import argparse
import json
import os
import re
from datetime import datetime, timezone
from typing import Optional

import config

DIR = "backtests"


def _strategy_for(market: str) -> str:
    for i in config.INSTRUMENTS:
        if i.name == market:
            return i.strategy
    raise SystemExit(f"{market} is not in config.INSTRUMENTS")


def path_for(market: str) -> str:
    return os.path.join(DIR, f"{market}-{_strategy_for(market)}-prediction.md")


def create(market: str, win_rate: float, profit_factor: float, max_dd: float, why: str) -> str:
    path = path_for(market)
    if os.path.exists(path):
        raise FileExistsError(f"{path} already exists. Predictions are never edited; that is the point.")
    os.makedirs(DIR, exist_ok=True)
    data = {"win_rate_%": win_rate, "profit_factor": profit_factor, "max_dd_%": -abs(max_dd)}
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"# Prediction: {_strategy_for(market)} on {market}\n\n"
                f"Written {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC, before any backtest. Do not edit.\n\n"
                f"**Why I expect this:** {why}\n\n```json\n{json.dumps(data, indent=2)}\n```\n")
    return path


def load(market: str) -> Optional[dict]:
    path = path_for(market)
    if not os.path.exists(path):
        return None
    m = re.search(r"```json\n(.*?)\n```", open(path, encoding="utf-8").read(), re.S)
    return json.loads(m.group(1)) if m else None


def compare(pred: dict, row: dict) -> list:
    """Plain-English comparison of a prediction with a backtest summary row."""
    out = []
    if row.get("trades", 0) == 0:
        return ["no trades, so nothing to compare"]
    wr, pf, dd = row.get("win_rate_%"), row.get("profit_factor"), row.get("max_dd_%")
    if wr is not None and abs(wr - pred["win_rate_%"]) > 10:
        out.append(f"win rate {wr}% vs predicted {pred['win_rate_%']}% (off by more than 10 points)")
    if pf == pf and pf is not None and pf < pred["profit_factor"] * 0.7:
        out.append(f"profit factor {pf} vs predicted {pred['profit_factor']} (30%+ worse)")
    if dd is not None and dd < pred["max_dd_%"] - 5:
        out.append(f"max drawdown {dd}% vs predicted {pred['max_dd_%']}% (5+ points worse)")
    return out or ["close to what you predicted"]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create")
    c.add_argument("market")
    c.add_argument("--win-rate", type=float, required=True, help="expected win rate in %%")
    c.add_argument("--profit-factor", type=float, required=True)
    c.add_argument("--max-dd", type=float, required=True, help="expected max drawdown in %% (positive number)")
    c.add_argument("--why", required=True)
    s = sub.add_parser("show")
    s.add_argument("market")
    a = ap.parse_args()
    if a.cmd == "create":
        print("Saved", create(a.market, a.win_rate, a.profit_factor, a.max_dd, a.why))
    else:
        print(load(a.market) or "no prediction yet")


if __name__ == "__main__":
    main()
