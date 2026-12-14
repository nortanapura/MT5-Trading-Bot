"""Thin wrapper around the MetaTrader5 Python package (Windows only; MT5 terminal must be installed)."""
import logging
from datetime import datetime, timezone
from typing import Optional

import pandas as pd

import config

log = logging.getLogger("mt5")

try:
    import MetaTrader5 as mt5
except ImportError:  # lets the rest of the project (tests, backtest from CSV) run on Mac/Linux
    mt5 = None


def _need_mt5():
    if mt5 is None:
        raise RuntimeError("The MetaTrader5 package is only available on Windows. "
                           "Run the live bot on Windows (or a Windows VPS).")


class MT5Client:
    def connect(self) -> None:
        _need_mt5()
        kwargs = dict(login=config.MT5_LOGIN, password=config.MT5_PASSWORD, server=config.MT5_SERVER)
        if config.MT5_PATH:
            kwargs["path"] = config.MT5_PATH
        if not mt5.initialize(**kwargs):
            raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")
        acc = mt5.account_info()
        if acc is None:
            raise RuntimeError(f"Could not read account info: {mt5.last_error()}")
        is_real = acc.trade_mode == mt5.ACCOUNT_TRADE_MODE_REAL
        log.info("Connected: login=%s server=%s %s balance=%.2f %s", acc.login, acc.server,
                 "REAL" if is_real else "DEMO", acc.balance, acc.currency)
        if is_real and not config.ALLOW_LIVE:
            mt5.shutdown()
            raise RuntimeError("This is a REAL account. Refusing to trade. "
                               "Set ALLOW_LIVE=YES_I_UNDERSTAND in .env only after weeks of demo testing.")

    def shutdown(self) -> None:
        if mt5:
            mt5.shutdown()

    # ------------------------------------------------------------------ market data
    def ensure_symbol(self, symbol: str) -> None:
        info = mt5.symbol_info(symbol)
        if info is None:
            raise RuntimeError(f"Symbol {symbol} not found on this broker. Check SYMBOL_SUFFIX / Market Watch.")
        if not info.visible and not mt5.symbol_select(symbol, True):
            raise RuntimeError(f"Could not enable {symbol} in Market Watch")

    def symbol_info(self, symbol: str):
        return mt5.symbol_info(symbol)

    def get_rates(self, symbol: str, timeframe: str, count: int) -> pd.DataFrame:
        tf = getattr(mt5, f"TIMEFRAME_{timeframe}")
        rates = mt5.copy_rates_from_pos(symbol, tf, 0, count)
        if rates is None or len(rates) == 0:
            raise RuntimeError(f"No rates for {symbol} {timeframe}: {mt5.last_error()}")
        df = pd.DataFrame(rates)
        df["time"] = pd.to_datetime(df["time"], unit="s")
        return df.set_index("time")

    def equity(self) -> float:
        return mt5.account_info().equity

    def free_margin(self) -> float:
        return mt5.account_info().margin_free

    # ------------------------------------------------------------------ positions
    def positions(self, symbol: Optional[str] = None):
        res = mt5.positions_get(symbol=symbol) if symbol else mt5.positions_get()
        return [p for p in (res or []) if p.magic == config.MAGIC_NUMBER]

    @staticmethod
    def direction(pos) -> str:
        return "long" if pos.type == mt5.POSITION_TYPE_BUY else "short"

    # ------------------------------------------------------------------ orders
    def _filling(self, symbol: str):
        mode = mt5.symbol_info(symbol).filling_mode
        if mode & 2:
            return mt5.ORDER_FILLING_IOC
        if mode & 1:
            return mt5.ORDER_FILLING_FOK
        return mt5.ORDER_FILLING_RETURN

    def _send(self, request: dict):
        check = mt5.order_check(request)
        if check is None or check.retcode != 0:
            log.warning("order_check rejected %s: %s", request.get("symbol"),
                        None if check is None else f"{check.retcode} {check.comment}")
            return None
        result = mt5.order_send(request)
        if result is None or result.retcode != mt5.TRADE_RETCODE_DONE:
            log.error("order_send failed %s: %s", request.get("symbol"),
                      None if result is None else f"{result.retcode} {result.comment}")
            return None
        return result

    def open(self, symbol: str, direction: str, lots: float, sl: float, comment: str = "bot"):
        info = mt5.symbol_info(symbol)
        tick = mt5.symbol_info_tick(symbol)
        buy = direction == "long"
        price = tick.ask if buy else tick.bid
        # Broker minimum stop distance
        min_dist = info.trade_stops_level * info.point
        if abs(price - sl) < min_dist:
            log.warning("%s: stop too close to price (min %.5f); skipping", symbol, min_dist)
            return None
        req = {
            "action": mt5.TRADE_ACTION_DEAL, "symbol": symbol, "volume": lots,
            "type": mt5.ORDER_TYPE_BUY if buy else mt5.ORDER_TYPE_SELL,
            "price": price, "sl": round(sl, info.digits), "deviation": config.DEVIATION_POINTS,
            "magic": config.MAGIC_NUMBER, "comment": comment[:30],
            "type_time": mt5.ORDER_TIME_GTC, "type_filling": self._filling(symbol),
        }
        return self._send(req)

    def close(self, pos, comment: str = "bot close"):
        tick = mt5.symbol_info_tick(pos.symbol)
        buy_to_close = pos.type == mt5.POSITION_TYPE_SELL
        req = {
            "action": mt5.TRADE_ACTION_DEAL, "symbol": pos.symbol, "volume": pos.volume,
            "type": mt5.ORDER_TYPE_BUY if buy_to_close else mt5.ORDER_TYPE_SELL,
            "position": pos.ticket, "price": tick.ask if buy_to_close else tick.bid,
            "deviation": config.DEVIATION_POINTS, "magic": config.MAGIC_NUMBER,
            "comment": comment[:30], "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": self._filling(pos.symbol),
        }
        return self._send(req)

    def modify_sl(self, pos, new_sl: float):
        info = mt5.symbol_info(pos.symbol)
        req = {"action": mt5.TRADE_ACTION_SLTP, "symbol": pos.symbol, "position": pos.ticket,
               "sl": round(new_sl, info.digits), "tp": pos.tp}
        return self._send(req)

    def margin_for(self, symbol: str, direction: str, lots: float, price: float) -> Optional[float]:
        """Margin (account currency) this position would need, or None if MT5 can't say."""
        kind = mt5.ORDER_TYPE_BUY if direction == "long" else mt5.ORDER_TYPE_SELL
        return mt5.order_calc_margin(kind, symbol, lots, price)

    # ------------------------------------------------------------------ history
    def closed_trade(self, position_ticket: int):
        """Find how a position ended. Returns (exit_price, profit, exit_time) or None."""
        deals = mt5.history_deals_get(position=position_ticket)
        if not deals:
            return None
        out = [d for d in deals if d.entry == mt5.DEAL_ENTRY_OUT]
        if not out:
            return None
        profit = sum(d.profit + d.commission + d.swap for d in deals)
        last = out[-1]
        return last.price, profit, datetime.fromtimestamp(last.time, tz=timezone.utc)
