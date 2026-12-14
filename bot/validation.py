"""Extra tests that try to BREAK a strategy (Step 4): walk-forward folds and a 2x-cost stress test
on the five worst periods. Both use only the development data (the sealed 25% is never touched here).
"""
import numpy as np
import pandas as pd

import config
from bot.backtest import WINDOW, _max_dd, _sharpe, run_backtest

FOLDS = 5
STRESS_DAYS = 14
STRESS_PERIODS = 5
STRESS_COST_MULT = 2.0
MIN_PROFITABLE_FOLDS = 0.6


def _slice(data: dict, start: pd.Timestamp, end: pd.Timestamp):
    """Cut every instrument to [start, end), keeping extra earlier candles purely as indicator warm-up."""
    out, event_start = {}, {}
    step = {i.name: config.TIMEFRAME_MINUTES[i.timeframe] for i in config.INSTRUMENTS}
    for name, df in data.items():
        lo = start - pd.Timedelta(minutes=step[name] * (WINDOW + 10))
        part = df.loc[(df.index >= lo) & (df.index < end)]
        if len(part) > 0:
            out[name], event_start[name] = part, start
    return out, event_start


def _run(data, start, end, slippage=config.BACKTEST_SLIPPAGE) -> dict:
    sliced, ev = _slice(data, start, end)
    if not sliced:
        return {"trades": 0, "return_%": 0.0, "max_dd_%": 0.0, "halted": False}
    trades, curve, halted = run_backtest(sliced, slippage=slippage, event_start=ev)
    eq0 = config.BACKTEST_START_EQUITY
    ret = (curve.iloc[-1] / eq0 - 1) * 100 if len(curve) else 0.0
    return {"trades": len(trades), "return_%": round(float(ret), 2),
            "max_dd_%": round(100 * _max_dd(curve), 1) if len(curve) else 0.0, "halted": bool(halted),
            "sharpe": round(_sharpe(curve), 2) if len(curve) > 2 else 0.0}


def _bounds(data: dict):
    return min(df.index[0] for df in data.values()), max(df.index[-1] for df in data.values())


# ---------------------------------------------------------------------- walk-forward
def walk_forward(data: dict, folds: int = FOLDS) -> dict:
    """Run the (fixed-parameter) strategies over `folds` consecutive, independent time windows.
    A real edge should work in most windows, not just one lucky stretch."""
    t0, t1 = _bounds(data)
    edges = [t0 + (t1 - t0) * i / folds for i in range(folds + 1)]
    results = [{"from": edges[i].date(), "to": edges[i + 1].date(), **_run(data, edges[i], edges[i + 1])}
               for i in range(folds)]
    profitable = sum(r["return_%"] > 0 for r in results)
    passed = (profitable / folds >= MIN_PROFITABLE_FOLDS and not any(r["halted"] for r in results)
              and sum(r["trades"] for r in results) > 0)
    return {"folds": results, "profitable": profitable, "passed": bool(passed)}


# ---------------------------------------------------------------------- stress test
def worst_periods(data: dict, days: int = STRESS_DAYS, k: int = STRESS_PERIODS) -> list:
    """The k most violent non-overlapping windows: price range (high-low) relative to each market's normal range,
    averaged across markets."""
    t0, t1 = _bounds(data)
    span, step = pd.Timedelta(days=days), pd.Timedelta(days=days / 2)
    starts, s = [], t0
    while s + span <= t1:
        starts.append(s)
        s += step
    ranges = {name: [] for name in data}
    for s in starts:
        for name, df in data.items():
            w = df.loc[(df.index >= s) & (df.index < s + span), "close"]
            ranges[name].append((w.max() - w.min()) / w.iloc[0] if len(w) > 2 else np.nan)
    score = np.zeros(len(starts))
    for name, r in ranges.items():
        r = np.array(r, dtype=float)
        med = np.nanmedian(r)
        score += np.nan_to_num(r / med if med else r)
    picked = []
    for idx in np.argsort(-score):
        if all(abs((starts[idx] - p).days) >= days for p in picked):
            picked.append(starts[idx])
        if len(picked) == k:
            break
    return sorted(picked)


def stress_test(data: dict, mult: float = STRESS_COST_MULT, days: int = STRESS_DAYS,
                k: int = STRESS_PERIODS) -> dict:
    """Costs x `mult` over (a) the whole period and (b) the k worst periods. Survived = the full run keeps a positive
    Sharpe AND no bad period loses more than 1.5x the drawdown limit."""
    slip = config.BACKTEST_SLIPPAGE * mult
    t0, t1 = _bounds(data)
    full = _run(data, t0, t1 + pd.Timedelta(days=1), slip)
    periods = []
    for s in worst_periods(data, days, k):
        periods.append({"from": s.date(), "to": (s + pd.Timedelta(days=days)).date(),
                        **_run(data, s, s + pd.Timedelta(days=days), slip)})
    limit = -1.5 * config.RISK["max_drawdown_pct"]
    survived = full.get("sharpe", 0) > 0 and all(p["max_dd_%"] >= limit for p in periods)
    return {"cost_mult": mult, "full": full, "periods": periods, "survived": bool(survived)}


# ---------------------------------------------------------------------- printing
def print_walk_forward(res: dict) -> None:
    print(f"\n--- Walk-forward ({len(res['folds'])} consecutive windows, fixed parameters) ---")
    for r in res["folds"]:
        print(f"  {r['from']} -> {r['to']}: trades={r['trades']:<3} return={r['return_%']:+.2f}%  "
              f"maxDD={r['max_dd_%']}%{'  HALTED' if r['halted'] else ''}")
    print(f"  profitable windows: {res['profitable']}/{len(res['folds'])} -> {'PASS' if res['passed'] else 'FAIL'} "
          f"(needs {MIN_PROFITABLE_FOLDS:.0%}+ profitable and no breaker halt)")


def print_stress(res: dict) -> None:
    f = res["full"]
    print(f"\n--- Stress test: costs x{res['cost_mult']:g} ---")
    print(f"  whole period: return={f['return_%']:+.2f}%  sharpe={f.get('sharpe')}  maxDD={f['max_dd_%']}%")
    for p in res["periods"]:
        print(f"  worst period {p['from']} -> {p['to']}: trades={p['trades']:<3} return={p['return_%']:+.2f}%  "
              f"maxDD={p['max_dd_%']}%{'  HALTED' if p['halted'] else ''}")
    print(f"  -> {'SURVIVED' if res['survived'] else 'FAILED'} (needs positive Sharpe at higher costs and no bad period "
          f"deeper than {1.5 * config.RISK['max_drawdown_pct']:.0f}% drawdown)")
