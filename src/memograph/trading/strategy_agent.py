"""The strategy agent: turns a research memo into a trade PROPOSAL.

It only proposes. The risk engine (risk.py) decides. Two versions:
- propose_with_ai: an LLM reads the memo and the current position and suggests buy/sell/hold.
- memo_rule: no AI, just follows the memo's own recommendation. A useful comparison
  ("does the extra AI step add anything?") and the fallback when the LLM fails.
"""
from pydantic import BaseModel, Field

from memograph.core.config import settings
from memograph.core.llm import get_provider
from memograph.trading.risk import Proposal

SYSTEM = (
    "You are a cautious portfolio manager. You see a research memo and the current position. "
    "Decide whether to buy, sell or hold, using ONLY the memo. When the memo is mixed or weakly "
    "supported, prefer hold. Reply only with JSON in the requested shape."
)


class TradeIdea(BaseModel):
    # Field order matters: the model writes the JSON top to bottom, so reasons come FIRST (think, then
    # decide). With the numbers first it committed to 0 before reasoning, then argued the opposite.
    # No "action" field: the code derives buy/sell/hold from the size, so they can't contradict.
    # No max_length: Ollama doesn't enforce it while writing, so a 4th reason failed the whole answer.
    reasons: list[str] = Field(description="1-3 short reasons, each based on the memo")
    confidence: int = Field(ge=0, le=100, description="how sure you are of this decision: 0 = not at all, 100 = certain")
    target_weight: float = Field(ge=0, le=1, description=(
        "how much of the money allowed for this stock you want invested after this decision, "
        "consistent with your reasons: 0 = none, 0.5 = half, 1 = all of it. Keep the current level to hold."))


def _memo_text(memo: dict) -> str:
    lines = [f"Recommendation: {memo['recommendation'].upper()}, confidence {memo['confidence']}/100"]
    for section in ("thesis", "recommendation_reason", "risks", "technicals", "recent_developments"):
        for c in memo.get(section) or []:
            lines.append(f"- [{section}] {c['text']}")
    return "\n".join(lines)


def memo_rule(ticker: str, memo: dict, current_weight: float, max_weight: float) -> Proposal:
    rec, conf = memo["recommendation"], memo["confidence"]
    if rec == "buy":
        return Proposal(ticker, "buy", max_weight, conf, "memo says buy")
    if rec == "sell":
        return Proposal(ticker, "sell", 0.0, conf, "memo says sell")
    return Proposal(ticker, "hold", current_weight, conf, "memo says hold")


async def propose_with_ai(ticker: str, memo: dict, current_weight: float, max_weight: float) -> Proposal:
    held = current_weight / max_weight if max_weight else 0.0
    prompt = (
        f"Stock: {ticker}\nCurrently invested: {held * 100:.0f}% of the amount allowed for this stock.\n\n"
        f"Research memo (claims that passed a citation check):\n{_memo_text(memo)}\n\n"
        "How much should be invested in this stock now?"
    )
    try:
        idea = await get_provider().generate_structured(prompt, TradeIdea, model=settings.strategy_model or settings.orchestrator_model, system=SYSTEM)
    except Exception as e:  # the LLM failed: fall back to the plain rule, and say so
        p = memo_rule(ticker, memo, current_weight, max_weight)
        p.reason = f"AI failed ({type(e).__name__}: {str(e)[:120]}), fell back to the memo rule"
        return p
    target = idea.target_weight * max_weight
    action = "buy" if target > current_weight + 1e-9 else "sell" if target < current_weight - 1e-9 else "hold"
    return Proposal(ticker, action, target, idea.confidence, "; ".join(idea.reasons[:3]))
