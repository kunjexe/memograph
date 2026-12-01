"""Backtest the baseline strategies on one stock.

Run:  PYTHONPATH=src python scripts/run_backtest.py SAP.DE 3
      (ticker, years to test; default 3)
"""
import asyncio
import sys

from memograph.data.cache import init_db
from memograph.data.market import get_prices
from memograph.trading.backtest import run_backtest
from memograph.trading.strategies import BASELINES

WARMUP = 200  # the 200-day average needs 200 days of history before the first decision


def pct(x: float) -> str:
    return f"{x * 100:+.1f}%"


async def main(ticker: str, years: int) -> None:
    await init_db()
    prices = await get_prices(ticker, days=years * 365 + 320)  # extra ~300 calendar days for the warm-up
    if len(prices) <= WARMUP + 20:
        print(f"Not enough price history for {ticker}: {len(prices)} days")
        return
    start, end = prices[WARMUP].day, prices[-1].day
    print(f"\n{ticker}: {start} to {end} ({len(prices) - WARMUP} trading days), start 10,000, "
          f"fee 0.10% + slippage 0.05% per trade, decision at close, trade next day\n")
    print(f"{'Strategy':<22}{'Return':>9}{'Per year':>10}{'Max fall':>10}{'Volatility':>12}{'Sharpe':>8}{'Trades':>8}{'Fees':>9}")
    for name, strategy in BASELINES.items():
        m = (await run_backtest(name, ticker, prices, strategy, start_index=WARMUP)).metrics
        print(f"{name:<22}{pct(m['total_return']):>9}{pct(m['cagr']):>10}{pct(m['max_drawdown']):>10}"
              f"{m['volatility'] * 100:>11.1f}%{m['sharpe']:>8.2f}{m['trades']:>8}{m['fees_paid']:>9.2f}")
    print("\nPer year = average yearly growth. Max fall = biggest drop from a peak. "
          "Sharpe = return per unit of risk (higher is better).")


if __name__ == "__main__":
    t = sys.argv[1] if len(sys.argv) > 1 else "SAP.DE"
    y = int(sys.argv[2]) if len(sys.argv) > 2 else 3
    asyncio.run(main(t, y))
