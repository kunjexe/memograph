"""Backtest the AI strategy month by month against the baselines, on the same days and rules.

Run:  PYTHONPATH=src python scripts/run_ai_backtest.py SAP.DE 12
      (ticker, number of months; each month needs one memo, ~4 min on a laptop)

Safe to stop and re-run: finished memos are saved in output/ai_backtest/<ticker>/ and skipped.
"""
import asyncio
import json
import logging
import sys
import time
from pathlib import Path

from memograph.data.cache import init_db
from memograph.data.market import get_prices
from memograph.trading.ai_backtest import from_memos, monthly_decision_days, research_memos
from memograph.trading.backtest import run_backtest
from memograph.trading.risk import RiskLimits
from memograph.trading.strategies import buy_and_hold, ma_crossover
from memograph.trading.strategy_agent import memo_rule, propose_with_ai

WARMUP = 200
# One stock per test, so it may use the whole account; every other rule stays as in live trading.
LIMITS = RiskLimits(max_position_weight=1.0)


def pct(x: float) -> str:
    return f"{x * 100:+.1f}%"


async def main(ticker: str, months: int) -> None:
    await init_db()
    prices = await get_prices(ticker, days=months * 31 + 330)
    start_index = max(WARMUP, len(prices) - round(months * 21))   # ~21 trading days a month
    days = monthly_decision_days(prices, start_index)
    folder = Path("output") / "ai_backtest" / ticker
    print(f"\n{ticker}: {prices[start_index].day} to {prices[-1].day}, {len(days)} monthly decisions\n")

    t0 = time.perf_counter()
    memos = await research_memos(ticker, days, folder)
    print(f"Research done in {(time.perf_counter() - t0) / 60:.0f} min\n")

    async def rule(t, memo, cur, mx):
        return memo_rule(t, memo, cur, mx)

    mx = LIMITS.max_position_weight
    runs = [("AI strategy agent", from_memos(memos, propose_with_ai, mx)),
            ("Memo rule (no AI step)", from_memos(memos, rule, mx)),
            ("Buy and hold", buy_and_hold), ("MA 50/200 crossover", ma_crossover)]
    results = [await run_backtest(n, ticker, prices, s, start_index=start_index, limits=LIMITS) for n, s in runs]
    ai_log = results[0].decisions

    lines = [f"{'Strategy':<26}{'Return':>9}{'Max fall':>10}{'Sharpe':>8}{'Trades':>8}{'Fees':>9}"]
    for r in results:
        m = r.metrics
        lines.append(f"{r.name:<26}{pct(m['total_return']):>9}{pct(m['max_drawdown']):>10}{m['sharpe']:>8.2f}"
                     f"{m['trades']:>8}{m['fees_paid']:>9.2f}")
    lines += ["", "AI decisions:"]
    for e in ai_log:
        verdict = "approved" if e["approved"] else "REJECTED"
        lines.append(f"  {e['day']} {e['action'].upper():<4} to {e['target'] * 100:3.0f}% (conf {e['confidence']}, {verdict})"
                     f" | {e['why'][:90]}" + (f" | risk: {e['risk']}" if not e["approved"] else ""))
    no_news = sum(1 for m in memos.values() if not m["news_articles"])
    lines += ["", f"Caveats: {no_news} of {len(memos)} decisions had no news (the free news plan only reaches back "
              "about a month). The LLM may 'remember' events before its training cutoff, so only results after "
              "that date are free of hindsight. One stock and one period is an anecdote, not proof."]
    report = "\n".join(lines)
    print(report)
    (folder / "summary.txt").write_text(report + "\n")
    (folder / "ai_decisions.json").write_text(json.dumps(ai_log, indent=1))
    print(f"\nSaved to {folder}/summary.txt")


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="  ! %(message)s")
    t = sys.argv[1] if len(sys.argv) > 1 else "SAP.DE"
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 12
    asyncio.run(main(t, n))
