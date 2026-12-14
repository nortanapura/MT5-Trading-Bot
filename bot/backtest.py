"""Portfolio backtester using the SAME strategy + risk code as the live bot.

Examples:
  python -m bot.backtest --source synthetic          # try it anywhere, fake data
  python -m bot.backtest --source csv --dir data     # data/SPXUSD.csv etc (see README)
  python -m bot.backtest --source mt5                # pulls history from your MT5 terminal (Windows)

Simplifications (be aware): P&L is in "price x units" (assumes USD-quoted CFDs, no swap/financing,
no commission), stops are checked against candle high/low, and a stop that gaps is filled at the open.
"""
import argparse
import json
import os
from dataclasses import dataclass

import numpy as np
import pandas as pd

import config
from bot import kill_switch, risk_manager
from bot.indicators import atr
from bot.stats import deflated_sharpe
from bot.strategies import make_strategy

WINDOW = config.LOOKBACK_BARS


@dataclass
class Trade:
    name: str
    direction: str
    entry_time: pd.Timestamp
    entry: float
    units: float
    sl: float
    exit_time: pd.Timestamp = None
    exit: float = None
    pnl: float = 0.0


def _fill(price: float, direction: str, opening: bool, slip: float) -> float:
    """Slippage always hurts: buy higher, sell lower."""
    buying = (direction == "long") == opening
    return price * (1 + slip) if buying else price * (1 - slip)


def run_backtest(data: dict, start_equity=config.BACKTEST_START_EQUITY,
                 slippage=config.BACKTEST_SLIPPAGE, instruments=None, event_start=None):
    """event_start: {instrument: first candle time to TRADE}. Earlier candles are used only as indicator warm-up."""
    instruments = instruments or [i for i in config.INSTRUMENTS if i.name in data]
    strategies = {i.name: make_strategy(i.strategy, i.params) for i in instruments}
    tf_min = config.TIMEFRAME_MINUTES

    # One event per candle close, across all instruments, in time order.
    events = []
    for inst in instruments:
        df = data[inst.name]
        start = strategies[inst.name].min_bars
        close_times = df.index + pd.Timedelta(minutes=tf_min[inst.timeframe])
        lo = start
        if event_start and inst.name in event_start:
            lo = max(start, int(df.index.searchsorted(event_start[inst.name])))
        events += [(close_times[i], inst.name, i) for i in range(lo, len(df))]
    events.sort(key=lambda e: e[0])

    cash, peak, halted = start_equity, start_equity, False
    cur_day, day_start = None, start_equity
    open_pos: dict = {}
    last_price: dict = {}
    trades: list = []
    curve = []
    inst_by_name = {i.name: i for i in instruments}

    def mark_equity():
        eq = cash
        for n, t in open_pos.items():
            d = 1 if t.direction == "long" else -1
            eq += d * t.units * (last_price[n] - t.entry)
        return eq

    def close(name, time, price):
        nonlocal cash
        t = open_pos.pop(name)
        t.exit_time, t.exit = time, _fill(price, t.direction, False, slippage)
        d = 1 if t.direction == "long" else -1
        t.pnl = d * t.units * (t.exit - t.entry)
        cash += t.pnl
        trades.append(t)

    for ts, name, i in events:
        if halted:
            break
        inst, strat, df = inst_by_name[name], strategies[name], data[name]
        bar = df.iloc[i]
        last_price[name] = bar["close"]
        if ts.date() != cur_day:                      # new UTC day: reset the daily-loss baseline
            cur_day, day_start = ts.date(), mark_equity()

        # 1) did the hard/trailing stop get hit inside this candle?
        t = open_pos.get(name)
        if t:
            if t.direction == "long" and bar["low"] <= t.sl:
                close(name, ts, min(bar["open"], t.sl))
            elif t.direction == "short" and bar["high"] >= t.sl:
                close(name, ts, max(bar["open"], t.sl))

        window = df.iloc[max(0, i - WINDOW + 1): i + 1]
        atr_val = atr(window, config.ATR_PERIOD).iloc[-1]
        close_px = bar["close"]
        t = open_pos.get(name)
        direction = t.direction if t else None
        sig = strat.signal(window, direction)

        if t and sig.exit:
            close(name, ts, close_px)
            t = None
        elif t and strat.trail_atr and atr_val == atr_val:
            t.sl = risk_manager.trail_stop(t.direction, t.sl, close_px, atr_val, float(strat.trail_atr))

        if t is None and sig.enter and atr_val == atr_val and atr_val > 0:
            dirs = {n: p.direction for n, p in open_pos.items()}
            allowed = kill_switch.check_order(equity=mark_equity(), peak_equity=peak, day_start_equity=day_start,
                                              open_positions=len(open_pos)).allowed
            if allowed and not risk_manager.correlation_blocked(name, sig.enter, dirs):
                equity = mark_equity()
                dist = risk_manager.stop_distance(atr_val, strat.sl_atr)
                entry = _fill(close_px, sig.enter, True, slippage)
                units = risk_manager.units_for_risk(equity, dist, price=entry)
                if units > 0:
                    open_pos[name] = Trade(name, sig.enter, ts, entry, units,
                                           risk_manager.stop_price(sig.enter, entry, dist))

        equity = mark_equity()
        peak = max(peak, equity)
        curve.append((ts, equity))
        if risk_manager.breaker_tripped(equity, peak):
            for n in list(open_pos):
                close(n, ts, last_price[n])
            halted = True
            curve.append((ts, mark_equity()))

    # close anything still open at the end so it counts in the stats
    if events:
        for n in list(open_pos):
            close(n, events[-1][0], last_price[n])
        curve.append((events[-1][0], cash))

    equity_curve = pd.Series({t: e for t, e in curve})
    equity_curve = equity_curve[~equity_curve.index.duplicated(keep="last")]
    return trades, equity_curve, halted


# ---------------------------------------------------------------------- statistics
def _max_dd(eq: pd.Series) -> float:
    if eq.empty:
        return 0.0
    return float(((eq - eq.cummax()) / eq.cummax()).min())


def _daily_returns(eq: pd.Series) -> pd.Series:
    return eq.resample("1D").last().ffill().pct_change().dropna()


def _sharpe(eq: pd.Series) -> float:
    daily = _daily_returns(eq)
    if len(daily) < 2 or daily.std() == 0:
        return 0.0
    return float(daily.mean() / daily.std() * np.sqrt(365))


def summarize(trades, equity_curve, start_equity, n_trials: int = 1) -> pd.DataFrame:
    rows = []
    for name in sorted({t.name for t in trades}) + ["PORTFOLIO"]:
        ts = trades if name == "PORTFOLIO" else [t for t in trades if t.name == name]
        pnl = np.array([t.pnl for t in ts]) if ts else np.array([])
        wins, losses = pnl[pnl > 0], pnl[pnl <= 0]
        if name == "PORTFOLIO":
            eq = equity_curve
        else:  # per-instrument equity = start + cumulative pnl of that instrument's trades
            s = pd.Series({t.exit_time: t.pnl for t in ts}).sort_index().cumsum() + start_equity
            eq = pd.concat([pd.Series({equity_curve.index[0]: start_equity}), s])
        rows.append({
            "instrument": name, "trades": len(ts),
            "win_rate_%": round(100 * len(wins) / len(ts), 1) if ts else 0,
            "avg_win": round(wins.mean(), 2) if len(wins) else 0,
            "avg_loss": round(losses.mean(), 2) if len(losses) else 0,
            "profit_factor": round(wins.sum() / abs(losses.sum()), 2) if len(losses) and losses.sum() else float("nan"),
            "max_dd_%": round(100 * _max_dd(eq), 1),
            "sharpe": round(_sharpe(eq), 2),
            "dsr": round(deflated_sharpe(_daily_returns(eq), n_trials), 2),
            "return_%": round(100 * pnl.sum() / start_equity, 1) if ts else 0,
        })
    return pd.DataFrame(rows)


def print_report(trades, equity_curve, halted, start_equity, n_trials: int = 1):
    table = summarize(trades, equity_curve, start_equity, n_trials)
    print(table.to_string(index=False))
    print(f"\n(dsr = Deflated Sharpe Ratio given {n_trials} total attempt(s): >= 0.95 convincing, < 0.5 probably luck)")
    if halted:
        print(f"\n!! Circuit breaker ({config.RISK['max_drawdown_pct']}% drawdown from peak) tripped during this backtest.")
    for _, r in table.iterrows():
        if r["sharpe"] < 0:
            print(f"FLAG: {r['instrument']} has a negative Sharpe ratio")
        if r["max_dd_%"] < -15:
            print(f"FLAG: {r['instrument']} max drawdown {r['max_dd_%']}% exceeds 15% - adjust parameters")
        if r["dsr"] == r["dsr"] and r["dsr"] < 0.95 and r["trades"] > 0:
            print(f"NOTE: {r['instrument']} deflated Sharpe {r['dsr']} < 0.95 - the result may be luck")
    return table


def save_plot(equity_curve, path="backtest_results.png"):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(10, 4))
    equity_curve.plot(ax=ax)
    ax.set_title("Portfolio equity (backtest)")
    ax.set_ylabel("Equity")
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    print(f"Saved {path}")


# ---------------------------------------------------------------------- data sources
def synthetic_data(months=config.BACKTEST_MONTHS, seed=1) -> dict:
    """Random-walk candles with regime changes. ONLY for testing the code - proves nothing about profit."""
    rng = np.random.default_rng(seed)
    start = {"SPXUSD": 5800, "NASUSD": 20000, "BTCUSD": 90000, "XAUUSD": 2700, "XTIUSD": 70}
    vol = {"SPXUSD": .0006, "NASUSD": .0008, "BTCUSD": .004, "XAUUSD": .0015, "XTIUSD": .002}
    out = {}
    for inst in config.INSTRUMENTS:
        step = config.TIMEFRAME_MINUTES[inst.timeframe]
        n = int(months * 30 * 24 * 60 / step) + config.LOOKBACK_BARS
        idx = pd.date_range("2026-01-01", periods=n, freq=f"{step}min")
        drift = np.repeat(rng.normal(0, vol[inst.name] * 0.15, n // 200 + 1), 200)[:n]
        ret = drift + rng.normal(0, vol[inst.name], n)
        close = start[inst.name] * np.exp(np.cumsum(ret))
        open_ = np.r_[close[0], close[:-1]]
        spread = np.abs(rng.normal(0, vol[inst.name] * 0.5, n)) * close
        out[inst.name] = pd.DataFrame({
            "open": open_, "high": np.maximum(open_, close) + spread,
            "low": np.minimum(open_, close) - spread, "close": close,
            "tick_volume": rng.integers(100, 1000, n) * (1 + 2 * (np.abs(ret) > 2 * vol[inst.name])),
        }, index=idx)
    return out


def csv_data(folder: str) -> dict:
    out = {}
    for inst in config.INSTRUMENTS:
        path = os.path.join(folder, f"{inst.name}.csv")
        if not os.path.exists(path):
            print(f"(skipping {inst.name}: {path} not found)")
            continue
        df = pd.read_csv(path, parse_dates=["time"]).set_index("time").sort_index()
        if "tick_volume" not in df:
            df["tick_volume"] = df.get("volume", 1)
        out[inst.name] = df[["open", "high", "low", "close", "tick_volume"]]
    return out


def mt5_data(months=config.BACKTEST_MONTHS) -> dict:
    from bot.mt5_client import MT5Client
    client = MT5Client()
    client.connect()
    out = {}
    try:
        for inst in config.INSTRUMENTS:
            client.ensure_symbol(inst.symbol)
            step = config.TIMEFRAME_MINUTES[inst.timeframe]
            count = int(months * 30 * 24 * 60 / step) + config.LOOKBACK_BARS
            out[inst.name] = client.get_rates(inst.symbol, inst.timeframe, count)
    finally:
        client.shutdown()
    return out


SEALED_FRACTION = 0.25


def split_data(data: dict, sealed_frac: float = SEALED_FRACTION):
    """Cut each instrument's history: the first 75% is for development, the final 25% is SEALED.
    Returns (dev_data, sealed_start_times)."""
    dev, starts = {}, {}
    for name, df in data.items():
        cut = int(len(df) * (1 - sealed_frac))
        dev[name] = df.iloc[:cut]
        starts[name] = df.index[cut]
    return dev, starts


def main():
    ap = argparse.ArgumentParser(description="Backtest. By default only the first 75%% of the data is used; "
                                 "the final 25%% is sealed for a single final exam (--sealed).")
    ap.add_argument("--source", choices=["synthetic", "csv", "mt5"], default="synthetic")
    ap.add_argument("--dir", default="data")
    ap.add_argument("--months", type=int, default=config.BACKTEST_MONTHS)
    ap.add_argument("--no-plot", action="store_true")
    ap.add_argument("--log-ledger", action="store_true", help="record results in memory/ledger.db")
    ap.add_argument("--sealed", action="store_true",
                    help="run the ONE-TIME sealed final test (always logged to the ledger)")
    ap.add_argument("--walkforward", action="store_true", help="also run 5 consecutive walk-forward windows")
    ap.add_argument("--stress", action="store_true", help="also run the 2x-cost stress test on the 5 worst periods")
    ap.add_argument("--no-prediction", action="store_true", help="skip the written-prediction requirement")
    ap.add_argument("--force-revision", action="store_true", help="allow more than 5 parameter revisions per idea")
    ap.add_argument("--force-sealed", action="store_true",
                    help="re-run a sealed test that was already used (your result is then contaminated)")
    a = ap.parse_args()
    data = {"synthetic": lambda: synthetic_data(a.months), "csv": lambda: csv_data(a.dir),
            "mt5": lambda: mt5_data(a.months)}[a.source]()
    if not data:
        raise SystemExit("No data loaded.")
    insts = [i for i in config.INSTRUMENTS if i.name in data]
    dev, sealed_starts = split_data(data)
    start_eq = config.BACKTEST_START_EQUITY

    db = None
    if a.log_ledger or a.sealed:
        from bot import ledger
        db = ledger.connect()

    if a.sealed:
        used = [i.name for i in insts if ledger.sealed_already_used(db, i.name, f"bot/strategies/{i.strategy}.py")]
        if used and not a.force_sealed:
            raise SystemExit(f"Sealed data already used for: {', '.join(used)}. A second look is cheating yourself "
                             "(you would be tuning on the exam). Use --force-sealed only if you accept that.")
        print("=== SEALED TEST (final 25% of data, unseen during development) ===")
        trades, curve, halted = run_backtest(data, event_start=sealed_starts)
        n_trials = max(ledger.total_variations(db), 1)
        print_report(trades, curve, halted, start_eq, n_trials)
        verdicts = ledger.log_sealed_to_ledger(db, insts, summarize(trades, curve, start_eq, n_trials))
        print("\nSealed verdicts:", verdicts)
        print(f"(a strategy needs >= {ledger.MIN_SEALED_TRADES} sealed trades, Sharpe > 0 and drawdown within 15% to pass)")
    else:
        from bot import prediction
        if db:   # recorded runs must follow the rules: a written prediction first, and a cap on revisions
            if not a.no_prediction:
                missing = [i.name for i in insts if prediction.load(i.name) is None]
                if missing:
                    raise SystemExit("Write your prediction BEFORE backtesting (it can't be edited later). Missing: "
                                     f"{', '.join(missing)}\n  e.g. python -m bot.prediction create {missing[0]} "
                                     "--win-rate 45 --profit-factor 1.3 --max-dd 10 --why \"your reason\"\n"
                                     "(or pass --no-prediction to skip this rule)")
            for i in insts:
                f, v = f"bot/strategies/{i.strategy}.py", json.dumps(i.params, sort_keys=True)
                if (not ledger.version_exists(db, i.name, f, v) and not a.force_revision
                        and ledger.revision_count(db, i.name, f) >= ledger.MAX_REVISIONS):
                    raise SystemExit(f"{i.name}: already {ledger.MAX_REVISIONS} parameter revisions of this idea. "
                                     "Endless tweaking = overfitting. Retire it or use --force-revision.")
        print("=== DEVELOPMENT RUN (first 75% of data; final 25% stays sealed) ===")
        trades, curve, halted = run_backtest(dev)
        n_trials = (ledger.total_variations(db) + len(insts)) if db else 1
        table = print_report(trades, curve, halted, start_eq, n_trials)
        for i in insts:
            pred = prediction.load(i.name)
            row = table[table["instrument"] == i.name]
            if pred and not row.empty:
                print(f"PREDICTION vs RESULT {i.name}: " + "; ".join(prediction.compare(pred, row.iloc[0].to_dict())))
        extra = []
        if a.walkforward or a.stress:
            from bot import validation
            if a.walkforward:
                wf = validation.walk_forward(dev)
                validation.print_walk_forward(wf)
                extra.append(f"Walk-forward: {wf['profitable']}/{len(wf['folds'])} windows profitable -> "
                             f"{'PASS' if wf['passed'] else 'FAIL'}")
            if a.stress:
                st = validation.stress_test(dev)
                validation.print_stress(st)
                extra.append(f"Stress x{st['cost_mult']:g} costs: {'SURVIVED' if st['survived'] else 'FAILED'}")
        if db:
            ledger.log_backtest_to_ledger(db, insts, dev, summarize(trades, curve, start_eq, n_trials))
            for i in insts:
                row = db.execute("SELECT id FROM hypotheses WHERE market=? AND strategy_file=? AND strategy_version=?",
                                 (i.name, f"bot/strategies/{i.strategy}.py",
                                  json.dumps(i.params, sort_keys=True))).fetchone()
                for line in extra:
                    ledger.add_lesson(db, row["id"], line)
            print(f"Logged to ledger. Total backtest attempts so far: {ledger.total_variations(db)}")
    if not a.no_plot and len(curve):
        save_plot(curve)


if __name__ == "__main__":
    main()
