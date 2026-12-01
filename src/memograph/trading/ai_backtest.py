"""Backtest the AI: one research memo per month, using only what was known on that day.

Two stages:
1. research_memos(): runs MemoGraph as of each month's first trading day. Slow (minutes per memo),
   so each memo is saved to disk as soon as it is done, and a re-run skips the ones already made.
2. from_memos(): turns those memos into a strategy for backtest.run_backtest, the same engine the
   baselines use, so the AI is judged under exactly the same rules.

Known limits (also printed with the results):
- The free news plan only reaches back about a month, so older decisions are made without news.
- The LLM was trained on text up to some date. For decision days before that date it may
  "remember" what happened next. Only results after the model's training cutoff are clean.
"""
import json
from datetime import date, timedelta
from pathlib import Path
from typing import Awaitable, Callable

from memograph.data.schemas import PriceBar
from memograph.research.graph import run_research
from memograph.trading.risk import Proposal

MemoAgent = Callable[[str, dict, float, float], Awaitable[Proposal]]  # (ticker, memo, current, max) -> proposal


def monthly_decision_days(prices: list[PriceBar], start_index: int) -> list[date]:
    """The first trading day of every month from start_index on."""
    days = []
    for i in range(start_index, len(prices)):
        if i == start_index or prices[i].day.month != prices[i - 1].day.month:
            days.append(prices[i].day)
    return days


async def research_memos(ticker: str, days: list[date], folder: Path, on_progress=print) -> dict[date, dict]:
    """One memo per decision day, as of that day's close. Saved per day; finished days are skipped."""
    folder.mkdir(parents=True, exist_ok=True)
    memos = {}
    for n, d in enumerate(days, 1):
        path = folder / f"{d.isoformat()}.json"
        if path.exists():
            memos[d] = json.loads(path.read_text())
            on_progress(f"[{n}/{len(days)}] {d}: already done ({memos[d]['memo']['recommendation'].upper()})")
            continue
        # as_of = the next day: prices up to and including d's close, news up to d-1, filings filed before d+1
        state = await run_research(ticker, as_of=d + timedelta(days=1))
        if not state.get("memo"):
            on_progress(f"[{n}/{len(days)}] {d}: no memo ({state.get('errors')}), skipped")
            continue
        record = {
            "memo": state["memo"],
            "faithfulness": state.get("citation_report", {}).get("faithfulness"),
            "news_articles": len(state.get("news_items") or []),
            "errors": state.get("errors", {}),
            "seconds": round(sum((state.get("timings") or {}).values())),
        }
        path.write_text(json.dumps(record, indent=1, default=str))
        memos[d] = record
        m = record["memo"]
        on_progress(f"[{n}/{len(days)}] {d}: {m['recommendation'].upper()} {m['confidence']}/100, "
                    f"{record['news_articles']} articles, {record['seconds']}s")
    return memos


def from_memos(memos: dict[date, dict], agent: MemoAgent, max_weight: float):
    """Turns saved memos into a strategy for backtest.run_backtest: decides only on days with a memo."""
    async def strategy(ticker: str, history: list[PriceBar], current: float) -> Proposal | None:
        record = memos.get(history[-1].day)
        return await agent(ticker, record["memo"], current, max_weight) if record else None
    return strategy
