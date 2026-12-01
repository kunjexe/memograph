"""Replay history day by day and see what a strategy would have done.

One engine for every strategy: rule-based baselines and the AI alike, so all are
judged under exactly the same rules.

Honesty rules (each one makes results look worse, and each one is closer to reality):
- No look-ahead: the strategy decides at day t's close using data up to day t only,
  and the trade happens at day t+1's close. It never sees the price it trades at.
- Every trade pays a fee and slippage.
- Every proposal goes through the same risk engine as live trading would.
"""
import inspect
import math
from dataclasses import dataclass, field
from datetime import date
from statistics import mean, stdev
from typing import Awaitable, Callable

from memograph.data.schemas import PriceBar
from memograph.trading.portfolio import Fill, Portfolio
from memograph.trading.risk import Proposal, RiskLimits, review

# (ticker, history up to today, current weight) -> a proposal, None for "no decision today", or an awaitable of either
Strategy = Callable[[str, list[PriceBar], float], "Proposal | None | Awaitable[Proposal | None]"]
TRADING_DAYS = 252


@dataclass
class BacktestResult:
    name: str
    equity: list[tuple[date, float]]
    fills: list[Fill]
    decisions: list[dict] = field(default_factory=list)  # every proposal and what the risk engine did with it
    metrics: dict = field(default_factory=dict)


def performance(equity: list[float], start_value: float) -> dict:
    """Total return, yearly growth, volatility, Sharpe ratio, biggest fall."""
    rets = [equity[i] / equity[i - 1] - 1 for i in range(1, len(equity))]
    years = len(rets) / TRADING_DAYS or 1
    total = equity[-1] / start_value - 1
    vol = stdev(rets) * math.sqrt(TRADING_DAYS) if len(rets) > 1 else 0.0
    peak, max_dd = equity[0], 0.0
    for v in equity:
        peak = max(peak, v)
        max_dd = min(max_dd, v / peak - 1)
    return {
        "total_return": round(total, 4),
        "cagr": round((1 + total) ** (1 / years) - 1, 4),             # average yearly growth
        "volatility": round(vol, 4),
        "sharpe": round(mean(rets) / stdev(rets) * math.sqrt(TRADING_DAYS), 2) if vol else 0.0,  # return per unit of risk
        "max_drawdown": round(max_dd, 4),
    }


async def run_backtest(
    name: str, ticker: str, prices: list[PriceBar], strategy: Strategy, *,
    start_index: int = 0, start_cash: float = 10_000, fee_bps: float = 10, slippage_bps: float = 5,
    limits: RiskLimits | None = None, min_change: float = 0.01,
) -> BacktestResult:
    """start_index: first day to trade (earlier days are only history, e.g. for a 200-day average).
    fee_bps=10 means 0.10% per trade; slippage_bps=5 means 0.05%. min_change: ignore tiny rebalances.
    limits=None: no risk engine (proposals are followed as they are)."""
    # ponytail: one ticker per backtest; a multi-stock portfolio needs a price per held ticker each day
    pf = Portfolio(cash=start_cash)
    equity: list[tuple[date, float]] = []
    decisions: list[dict] = []
    pending: float | None = None   # target weight decided yesterday, traded today
    prev_value = start_cash

    for i in range(start_index, len(prices)):
        bar = prices[i]
        now = {ticker: bar.close}
        if pending is not None:  # execute yesterday's decision at today's close
            if abs(pending - pf.weight(ticker, now)) >= min_change:
                pf.rebalance_to(bar.day, ticker, pending, now, fee_bps, slippage_bps)
            pending = None
        value = pf.value(now)
        equity.append((bar.day, value))
        day_return, prev_value = value / prev_value - 1, value

        current = pf.weight(ticker, now)
        proposal = strategy(ticker, prices[: i + 1], current)   # sees data up to today only
        if inspect.isawaitable(proposal):
            proposal = await proposal
        if proposal is None:
            continue
        if limits is None:
            approved, target, risk = True, current if proposal.action == "hold" else proposal.target_weight, ""
        else:
            d = review(proposal, limits, current, day_return)
            approved, target, risk = d.approved, d.target_weight, "; ".join(d.reasons)
        decisions.append({"day": bar.day.isoformat(), "action": proposal.action, "proposed": round(proposal.target_weight, 3),
                          "confidence": proposal.confidence, "approved": approved, "target": round(target, 3),
                          "why": proposal.reason, "risk": risk})
        if abs(target - current) >= min_change:
            pending = target

    values = [v for _, v in equity]
    metrics = performance(values, start_cash)
    metrics.update({
        "trades": len(pf.fills),
        "fees_paid": round(sum(f.fee for f in pf.fills), 2),
        "final_value": round(values[-1], 2),
        "days": len(values),
    })
    return BacktestResult(name, equity, pf.fills, decisions, metrics)
