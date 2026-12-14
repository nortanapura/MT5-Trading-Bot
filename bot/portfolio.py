"""Remembers things between restarts (peak equity, halted flag, open trades) and writes CSV logs."""
import csv
import json
import os
from datetime import datetime, timezone

import config


class Portfolio:
    def __init__(self, path: str = config.STATE_FILE):
        self.path = path
        self.state = {"peak_equity": 0.0, "halted": False, "open": {}, "day": "", "day_start_equity": 0.0}
        if os.path.exists(path):
            with open(path) as f:
                self.state.update(json.load(f))

    def save(self) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.state, f, indent=2)
        os.replace(tmp, self.path)

    # ------------------------------------------------------------------ equity tracking
    @property
    def peak(self) -> float:
        return self.state["peak_equity"]

    @property
    def halted(self) -> bool:
        return self.state["halted"]

    def update_equity(self, equity: float) -> None:
        if equity > self.state["peak_equity"]:
            self.state["peak_equity"] = equity
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if self.state["day"] != today:
            if self.state["day"]:
                self._append(config.DAILY_PNL_CSV, ["date", "start_equity", "end_equity", "pnl", "pnl_pct"],
                             [self.state["day"], f'{self.state["day_start_equity"]:.2f}', f"{equity:.2f}",
                              f'{equity - self.state["day_start_equity"]:.2f}',
                              f'{(equity / self.state["day_start_equity"] - 1) * 100:.2f}'
                              if self.state["day_start_equity"] else "0"])
            self.state["day"], self.state["day_start_equity"] = today, equity
        self.save()

    def halt(self) -> None:
        self.state["halted"] = True
        self.save()

    # ------------------------------------------------------------------ open trade bookkeeping
    def record_open(self, name: str, ticket: int, direction: str, price: float, lots: float, sl: float) -> None:
        self.state["open"][name] = {"ticket": ticket, "direction": direction, "entry": price, "lots": lots,
                                    "sl": sl, "time": datetime.now(timezone.utc).isoformat()}
        self.save()

    def forget(self, name: str) -> None:
        self.state["open"].pop(name, None)
        self.save()

    def log_trade(self, name: str, info: dict, exit_price: float, pnl: float, exit_time) -> None:
        self._append(config.TRADES_CSV,
                     ["timestamp", "instrument", "direction", "entry_price", "exit_price", "pnl", "position_size"],
                     [exit_time.isoformat(), name, info["direction"], info["entry"], exit_price,
                      f"{pnl:.2f}", info["lots"]])

    @staticmethod
    def _append(path: str, header: list, row: list) -> None:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        new = not os.path.exists(path)
        with open(path, "a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(header)
            w.writerow(row)
