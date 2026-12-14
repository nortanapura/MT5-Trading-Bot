"""The live trading loop.  Run with:  python -m bot.main"""
import logging
import time
from datetime import datetime, timezone

import config
from bot import kill_switch, notifier, risk_manager
from bot.indicators import atr
from bot.mt5_client import MT5Client
from bot.portfolio import Portfolio
from bot.strategies import make_strategy

log = logging.getLogger("bot")


class Bot:
    def __init__(self):
        self.client = MT5Client()
        self.portfolio = Portfolio()
        self.strategies = {i.name: make_strategy(i.strategy, i.params) for i in config.INSTRUMENTS}
        self.last_bar = {}          # instrument name -> time of last candle we processed
        self.last_summary_hour = None
        self.block_notices = set()   # (date, kind) so a kill-switch block is announced once a day

    # ------------------------------------------------------------------ helpers
    def directions(self) -> dict:
        out = {}
        for inst in config.INSTRUMENTS:
            ps = self.client.positions(inst.symbol)
            if ps:
                out[inst.name] = self.client.direction(ps[0])
        return out

    def sync_closed_trades(self) -> None:
        """Detect trades closed by the broker (stop hit) or by us, and write them to trades.csv."""
        for inst in config.INSTRUMENTS:
            info = self.portfolio.state["open"].get(inst.name)
            if info and not self.client.positions(inst.symbol):
                res = self.client.closed_trade(info["ticket"])
                if res:
                    exit_price, pnl, t = res
                    self.portfolio.log_trade(inst.name, info, exit_price, pnl, t)
                    notifier.send(f"CLOSED {inst.name} {info['direction']} pnl={pnl:+.2f}")
                self.portfolio.forget(inst.name)

    def close_all(self, why: str) -> None:
        for p in self.client.positions():
            self.client.close(p, why)

    # ------------------------------------------------------------------ one instrument
    def process(self, inst, equity: float) -> None:
        df = self.client.get_rates(inst.symbol, inst.timeframe, config.LOOKBACK_BARS)
        df = df.iloc[:-1]                       # drop the still-forming candle: only trade closed bars
        bar_time = df.index[-1]
        if self.last_bar.get(inst.name) == bar_time:
            return
        strat = self.strategies[inst.name]
        if len(df) < strat.min_bars:
            log.warning("%s: only %d bars, need %d", inst.name, len(df), strat.min_bars)
            return
        self.last_bar[inst.name] = bar_time

        atr_val = atr(df, config.ATR_PERIOD).iloc[-1]
        close = df["close"].iloc[-1]
        positions = self.client.positions(inst.symbol)
        pos = positions[0] if positions else None
        direction = self.client.direction(pos) if pos else None

        sig = strat.signal(df, direction)
        log.info("%s %s bar=%s close=%.2f atr=%.4f pos=%s -> exit=%s enter=%s %s",
                 inst.name, inst.timeframe, bar_time, close, atr_val, direction, sig.exit, sig.enter, sig.reason)

        if pos and sig.exit:
            self.client.close(pos, sig.reason)
            pos = None
        elif pos and strat.trail_atr:
            new_sl = risk_manager.trail_stop(direction, pos.sl, close, atr_val, float(strat.trail_atr))
            if new_sl != pos.sl:
                self.client.modify_sl(pos, new_sl)

        if pos is None and sig.enter:
            self.sync_closed_trades()
            self.try_enter(inst, strat, sig, atr_val, equity)

    def kill_switch_allows(self, name: str, equity: float, margin=None) -> bool:
        d = kill_switch.check_order(equity=equity, peak_equity=self.portfolio.peak,
                                    day_start_equity=self.portfolio.state["day_start_equity"],
                                    open_positions=len(self.client.positions()), margin=margin,
                                    halted=self.portfolio.halted)
        if not d.allowed:
            log.warning("KILL SWITCH blocked %s: %s", name, d.reason)
            key = (datetime.now(timezone.utc).date(), d.reason.split()[0])
            if key not in self.block_notices:
                self.block_notices.add(key)
                notifier.send(f"KILL SWITCH: new entries blocked ({d.reason})")
        return d.allowed

    def try_enter(self, inst, strat, sig, atr_val: float, equity: float) -> None:
        if not self.kill_switch_allows(inst.name, equity):      # cheap early check (limits that need no margin)
            return
        if risk_manager.correlation_blocked(inst.name, sig.enter, self.directions()):
            log.info("%s long blocked by correlation filter", inst.name)
            return
        info = self.client.symbol_info(inst.symbol)
        tick_ask, tick_bid = info.ask, info.bid
        spread = tick_ask - tick_bid
        if spread > config.MAX_SPREAD_ATR * atr_val:
            log.info("%s: spread %.4f too wide vs ATR %.4f, skipping", inst.name, spread, atr_val)
            return
        price = tick_ask if sig.enter == "long" else tick_bid
        distance = risk_manager.stop_distance(atr_val, strat.sl_atr)
        sl = risk_manager.stop_price(sig.enter, price, distance)
        lots = risk_manager.lots_for_risk(equity, distance, price, info)
        if lots <= 0:
            log.warning("%s: position size would be 0 (min lot too large for 1%% risk), skipping", inst.name)
            return
        margin = self.client.margin_for(inst.symbol, sig.enter, lots, price)
        if margin is None or margin > self.client.free_margin() * config.MARGIN_USE_LIMIT:
            log.warning("%s: not enough free margin for %.2f lots, skipping", inst.name, lots)
            return
        if not self.kill_switch_allows(inst.name, equity, margin):
            return
        res = self.client.open(inst.symbol, sig.enter, lots, sl, sig.reason)
        if res:
            opened = self.client.positions(inst.symbol)
            ticket = opened[0].ticket if opened else res.order
            self.portfolio.record_open(inst.name, ticket, sig.enter, res.price, lots, sl)
            notifier.send(f"OPENED {inst.name} {sig.enter} {lots} lots @ {res.price} SL {sl:.2f} ({sig.reason})")

    # ------------------------------------------------------------------ summaries
    def maybe_summary(self, equity: float) -> None:
        now = datetime.now(timezone.utc)
        key = (now.date(), now.hour)
        if now.hour in config.SUMMARY_HOURS_UTC and key != self.last_summary_hour:
            self.last_summary_hour = key
            peak = self.portfolio.peak
            dd = (1 - equity / peak) * 100 if peak else 0
            pos = ", ".join(f"{n}:{d}" for n, d in self.directions().items()) or "none"
            day_pnl = equity - self.portfolio.state["day_start_equity"]
            notifier.send(f"Summary {now:%Y-%m-%d %H:%M} UTC\nEquity {equity:.2f} (today {day_pnl:+.2f})\n"
                          f"Drawdown from peak {dd:.1f}%\nOpen: {pos}")

    # ------------------------------------------------------------------ main loop
    def run(self) -> None:
        self.client.connect()
        for inst in config.INSTRUMENTS:
            self.client.ensure_symbol(inst.symbol)
        if self.portfolio.halted:
            raise SystemExit("Bot is HALTED by the drawdown circuit breaker. Review, then delete "
                             f"{config.STATE_FILE} (or set halted=false) to resume.")
        notifier.send("Bot started")
        try:
            while True:
                try:
                    equity = self.client.equity()
                    self.portfolio.update_equity(equity)
                    if risk_manager.breaker_tripped(equity, self.portfolio.peak):
                        self.close_all("circuit breaker")
                        self.portfolio.halt()
                        notifier.send(f"CIRCUIT BREAKER: equity {equity:.2f} is >{config.MAX_DRAWDOWN:.0%} "
                                      f"below peak {self.portfolio.peak:.2f}. All positions closed. Bot halted.")
                        break
                    self.sync_closed_trades()
                    for inst in config.INSTRUMENTS:
                        try:
                            self.process(inst, equity)
                        except Exception:
                            log.exception("Error processing %s", inst.name)
                    self.maybe_summary(equity)
                except Exception:
                    log.exception("Loop error (will retry)")
                time.sleep(config.POLL_SECONDS)
        except KeyboardInterrupt:
            log.info("Stopped by user. Open positions keep their broker-side stop losses.")
        finally:
            self.client.shutdown()


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    Bot().run()


if __name__ == "__main__":
    main()
