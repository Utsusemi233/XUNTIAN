"""Real RQAlpha Portfolio/StockPosition accounting; no brokerage connection.

The small data proxy supplies only explicitly released marks. It does not claim
to implement RQAlpha's full AbstractDataSource, corporate actions or live feed.
"""
from datetime import date, datetime
from types import SimpleNamespace as NS

import rqalpha
from rqalpha.const import POSITION_DIRECTION, POSITION_EFFECT, SIDE
from rqalpha.environment import Environment
from rqalpha.interface import TransactionCost
from rqalpha.model.instrument import Instrument
from rqalpha.model.trade import Trade
from rqalpha.portfolio import Portfolio
from rqalpha.portfolio.position import Position
from rqalpha.mod.rqalpha_mod_sys_accounts.position_model import StockPosition  # registers native CS positions


class ReleasedProxy:
    def __init__(self, calendar, marks=None):
        self.calendar = sorted(date.fromisoformat(d) for d in calendar)
        self.marks = dict(marks or {})

    def get_previous_trading_date(self, dt):
        d = dt.date() if isinstance(dt, datetime) else dt
        previous = [x for x in self.calendar if x < d]
        if not previous:
            raise ValueError("CALENDAR_PREVIOUS_DAY_UNKNOWN")
        return datetime.combine(previous[-1], datetime.min.time())

    def instrument_not_none(self, symbol):
        if not symbol.endswith((".XSHG", ".XSHE")):
            raise ValueError("UNSUPPORTED_INSTRUMENT")
        # This constructor metadata is for native CS accounting only. Trading
        # eligibility, lot sizes, listings and limits require separate evidence.
        return Instrument(dict(order_book_id=symbol, type="CS", exchange=symbol.split(".")[1],
                               market_tplus=1, round_lot=100,
                               listed_date="1990-01-01", de_listed_date="2999-12-31"))

    def get_active_instrument(self, symbol, dt):
        return self.instrument_not_none(symbol)

    def get_last_price(self, symbol):
        if symbol not in self.marks:
            raise ValueError("NO_RELEASED_MARK")
        return self.marks[symbol]


class NativeBook:
    def __init__(self, start_day, calendar, capital=10_000_000.0, marks=None, state=None):
        if rqalpha.__version__ != "6.4.2":
            raise ValueError("ENGINE_VERSION_MISMATCH")
        self.proxy = ReleasedProxy(calendar, marks)
        self.env = Environment(NS(base=NS(start_date=date.fromisoformat(start_day), market="cn",
                                          frequency="1m", partial_fill_on_insufficient_cash=False)), False)
        self.env.data_proxy = self.proxy
        # The lab reserves inventory/cash itself. Native closable reports
        # settled inventory; reservation is subtracted once in the lab.
        self.env.broker = NS(get_open_orders=lambda *a: [])
        self.portfolio = Portfolio({"STOCK": float(capital)}, [], 0.0, self.env)
        self.env.portfolio = self.portfolio
        if state is not None:
            self.portfolio.set_state(state.encode("utf-8"))

    def activate(self):
        # RQAlpha has a process-global singleton; sequential books only.
        Environment._env = self.env

    @property
    def account(self):
        return self.portfolio.accounts["STOCK"]

    def position(self, symbol):
        self.activate()
        return self.account.get_position(symbol, POSITION_DIRECTION.LONG)

    def roll_day(self, dt, corporate_actions_clear):
        self.activate()
        if dt.date().isoformat() not in [d.isoformat() for d in self.proxy.calendar]:
            raise ValueError("NOT_A_VERIFIED_TRADING_DAY")
        if dt.date() < self.env.trading_dt.date():
            raise ValueError("CLOCK_REWIND")
        if dt.date() > self.env.trading_dt.date():
            positions = self.portfolio.get_positions()
            if any(p.quantity for p in positions) and not corporate_actions_clear:
                raise ValueError("CORPORATE_ACTIONS_UNKNOWN")
            # Deliberately limited: native base day rollover only when explicit
            # no-action evidence exists. No invented dividends/splits/delisting.
            for p in positions:
                Position.before_trading(p, dt.date())
        self.env.calendar_dt = self.env.trading_dt = dt

    def mark(self, symbol, price):
        self.activate()
        self.proxy.marks[symbol] = float(price)
        for p in self.portfolio.get_positions():
            if p.order_book_id == symbol:
                p.update_last_price(float(price))

    def apply(self, order_id, execution_id, symbol, side, quantity, price, fees, dt):
        self.activate()
        self.env.calendar_dt = self.env.trading_dt = dt
        self.proxy.marks[symbol] = float(price)
        trade = Trade.__from_create__(
            order_id=order_id, trade_id=execution_id, price=float(price), amount=quantity,
            side=SIDE.BUY if side == "BUY" else SIDE.SELL,
            position_effect=POSITION_EFFECT.OPEN if side == "BUY" else POSITION_EFFECT.CLOSE,
            order_book_id=symbol,
            transaction_cost=TransactionCost(fees["commission"], fees["stamp_tax"], fees["transfer_fee"]),
            calendar_dt=dt, trading_dt=dt,
        )
        self.account.apply_trade(trade)
        self.mark(symbol, price)

    def state(self):
        self.activate()
        return self.portfolio.get_state().decode("utf-8")

    def summary(self):
        self.activate()
        return {
            "engine": "RQAlpha", "engineVersion": rqalpha.__version__,
            "nativePortfolioClass": type(self.portfolio).__module__ + "." + type(self.portfolio).__name__,
            "cash": round(self.portfolio.cash, 6), "totalValue": round(self.portfolio.total_value, 6),
            "unitNetValue": self.portfolio.unit_net_value,
            "positions": [{"symbol": p.order_book_id, "quantity": p.quantity,
                           "sellableBeforeLabReservations": p.closable,
                           "lastReleasedMark": p.last_price, "averagePrice": p.avg_price}
                          for p in self.portfolio.get_positions() if p.quantity],
        }
