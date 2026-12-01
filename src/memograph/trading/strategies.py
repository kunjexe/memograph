"""Simple rule-based strategies. They are the BASELINES: the AI must beat them to be worth anything.

A strategy gets the price history up to and including the decision day, nothing later,
(plus the current weight, which these simple rules ignore) and returns a Proposal: how much of the portfolio it wants in the stock.
"""
from statistics import mean

from memograph.data.schemas import PriceBar
from memograph.trading.risk import Proposal


def buy_and_hold(ticker: str, history: list[PriceBar], current: float = 0.0) -> Proposal:
    """Buy once, never sell. The benchmark most active strategies fail to beat."""
    return Proposal(ticker, "buy", 1.0, reason="always fully invested")


def stay_in_cash(ticker: str, history: list[PriceBar], current: float = 0.0) -> Proposal:
    """Never invest. A sanity check: its return must be exactly 0."""
    return Proposal(ticker, "sell", 0.0, reason="never invested")


def ma_crossover(ticker: str, history: list[PriceBar], current: float = 0.0, fast: int = 50, slow: int = 200) -> Proposal:
    """Invested while the 50-day average is above the 200-day average (an uptrend), else in cash."""
    if len(history) < slow:
        return Proposal(ticker, "hold", 0.0, reason="not enough history yet")
    closes = [p.close for p in history]
    f, s = mean(closes[-fast:]), mean(closes[-slow:])
    if f > s:
        return Proposal(ticker, "buy", 1.0, reason=f"{fast}-day average {f:.2f} above {slow}-day {s:.2f}")
    return Proposal(ticker, "sell", 0.0, reason=f"{fast}-day average {f:.2f} below {slow}-day {s:.2f}")


BASELINES = {"Buy and hold": buy_and_hold, "MA 50/200 crossover": ma_crossover, "Cash": stay_in_cash}
