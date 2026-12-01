"""The risk engine: plain-code rules that approve, shrink or reject every trade idea.

The AI (or any strategy) only PROPOSES. This module decides. It has no AI in it,
so it behaves the same way every time and every rule has a unit test.
"""
from dataclasses import dataclass, field
from typing import Literal


@dataclass
class Proposal:
    ticker: str
    action: Literal["buy", "sell", "hold"]
    target_weight: float      # share of the portfolio wanted in this stock, 0.0 to 1.0
    confidence: int = 100     # 0-100; rule-based strategies are always 100
    reason: str = ""


@dataclass
class RiskLimits:
    max_position_weight: float = 0.10   # no stock bigger than 10% of the portfolio
    max_daily_loss: float = 0.02        # after a 2% loss in a day: no new buying that day
    min_confidence: int = 60            # ignore buy ideas the strategy itself isn't sure about
    allowed_tickers: set[str] | None = None  # None = any
    kill_switch: bool = False           # True = no orders at all


@dataclass
class RiskDecision:
    approved: bool
    target_weight: float      # what may actually be traded to
    reasons: list[str] = field(default_factory=list)


def review(p: Proposal, limits: RiskLimits, current_weight: float, day_return: float = 0.0) -> RiskDecision:
    """Check one proposal. current_weight = the stock's weight now; day_return = portfolio's return today."""
    keep = RiskDecision(False, current_weight)
    if limits.kill_switch:
        keep.reasons.append("kill switch is on: no orders")
        return keep
    if limits.allowed_tickers is not None and p.ticker not in limits.allowed_tickers:
        keep.reasons.append(f"{p.ticker} is not on the allowed list")
        return keep
    if not 0.0 <= p.target_weight <= 1.0:
        keep.reasons.append(f"target weight {p.target_weight} is outside 0-1 (long only, no borrowing)")
        return keep
    if p.action == "hold":
        return RiskDecision(True, current_weight, ["hold: no change"])
    if p.action == "sell":  # reducing risk is always allowed
        return RiskDecision(True, min(p.target_weight, current_weight), ["sell: reducing a position is always allowed"])

    # buy
    if p.confidence < limits.min_confidence:
        keep.reasons.append(f"confidence {p.confidence} is below the minimum {limits.min_confidence}")
        return keep
    if day_return <= -limits.max_daily_loss:
        keep.reasons.append(f"daily loss limit hit ({day_return * 100:.1f}%): no new buying today")
        return keep
    target, reasons = p.target_weight, []
    if target > limits.max_position_weight:
        reasons.append(f"shrunk from {target * 100:.0f}% to the {limits.max_position_weight * 100:.0f}% position limit")
        target = limits.max_position_weight
    if target <= current_weight:
        return RiskDecision(True, current_weight, reasons + ["already at or above the allowed size: no buy"])
    return RiskDecision(True, target, reasons or ["within all limits"])
