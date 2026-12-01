"""A simple portfolio: cash plus shares. Every trade pays a fee and slippage.

Slippage: you never trade at exactly the quoted price; buying costs a little more,
selling earns a little less. Ignoring it makes backtests look better than reality.
Fractional shares are allowed to keep the maths simple.
"""
from dataclasses import dataclass, field
from datetime import date


@dataclass
class Fill:
    day: date
    ticker: str
    qty: float          # positive = bought, negative = sold
    price: float        # price actually paid/received, after slippage
    fee: float


@dataclass
class Portfolio:
    cash: float
    positions: dict[str, float] = field(default_factory=dict)  # ticker -> shares
    fills: list[Fill] = field(default_factory=list)

    def value(self, prices: dict[str, float]) -> float:
        return self.cash + sum(q * prices[t] for t, q in self.positions.items() if q)

    def weight(self, ticker: str, prices: dict[str, float]) -> float:
        total = self.value(prices)
        return self.positions.get(ticker, 0.0) * prices[ticker] / total if total else 0.0

    def trade(self, day: date, ticker: str, qty: float, price: float, fee_bps: float, slippage_bps: float) -> Fill:
        side = 1 if qty > 0 else -1
        exec_price = price * (1 + side * slippage_bps / 10_000)
        fee = abs(qty * exec_price) * fee_bps / 10_000
        cost = qty * exec_price + fee
        if cost > self.cash + 1e-6:
            raise ValueError(f"not enough cash: need {cost:.2f}, have {self.cash:.2f}")
        if qty < 0 and -qty > self.positions.get(ticker, 0.0) + 1e-9:
            raise ValueError("cannot sell more shares than held (long only)")
        self.cash -= cost
        self.positions[ticker] = self.positions.get(ticker, 0.0) + qty
        fill = Fill(day, ticker, qty, exec_price, fee)
        self.fills.append(fill)
        return fill

    def rebalance_to(self, day: date, ticker: str, target_weight: float, prices: dict[str, float],
                     fee_bps: float, slippage_bps: float) -> Fill | None:
        """Buy or sell so `ticker` makes up `target_weight` of the portfolio. `prices`: every held ticker."""
        price = prices[ticker]
        total = self.value(prices)
        current = self.positions.get(ticker, 0.0)
        target_shares = total * target_weight / price
        qty = target_shares - current
        if qty > 0:  # leave room for fee + slippage so a 100% target doesn't overdraw cash
            qty = min(qty, self.cash / (price * (1 + slippage_bps / 10_000) * (1 + fee_bps / 10_000)))
        if abs(qty * price) < 1e-6:
            return None
        return self.trade(day, ticker, qty, price, fee_bps, slippage_bps)
