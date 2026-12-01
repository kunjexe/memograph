"""Strategy agent and monthly AI backtest, with a fake LLM and fake memos: fast, no network."""
import json
from datetime import date, timedelta

from memograph.data.schemas import PriceBar
from memograph.trading import ai_backtest, strategy_agent
from memograph.trading.ai_backtest import from_memos, monthly_decision_days, research_memos
from memograph.trading.backtest import run_backtest
from memograph.trading.risk import RiskLimits
from memograph.trading.strategy_agent import memo_rule, propose_with_ai

MEMO = {"recommendation": "buy", "confidence": 70, "thesis": [{"text": "Strong margins.", "sources": ["R:net_margin"]}],
        "recommendation_reason": [], "risks": [], "technicals": [], "recent_developments": []}


def bars(n, start=date(2026, 1, 1), price=100.0, step=0.0):
    return [PriceBar(day=start + timedelta(days=i), close=price + step * i, volume=1) for i in range(n)]


class FakeLLM:
    def __init__(self, reply=None, fail=False):
        self.reply, self.fail, self.prompts = reply, fail, []

    async def generate_structured(self, prompt, schema, **kw):
        self.prompts.append(prompt)
        if self.fail:
            raise TimeoutError("ollama down")
        return schema.model_validate(self.reply)


def test_memo_rule():
    assert memo_rule("X", MEMO, 0.0, 0.1).target_weight == 0.1
    assert memo_rule("X", {**MEMO, "recommendation": "sell"}, 0.05, 0.1).target_weight == 0.0
    assert memo_rule("X", {**MEMO, "recommendation": "hold"}, 0.05, 0.1).target_weight == 0.05


async def test_ai_proposal_scales_to_the_allowed_size(monkeypatch):
    llm = FakeLLM({"target_weight": 0.5, "confidence": 75, "reasons": ["margins"]})
    monkeypatch.setattr(strategy_agent, "get_provider", lambda: llm)
    p = await propose_with_ai("X", MEMO, current_weight=0.0, max_weight=0.10)
    assert p.action == "buy" and abs(p.target_weight - 0.05) < 1e-9 and p.confidence == 75
    assert "Strong margins." in llm.prompts[0] and "BUY, confidence 70" in llm.prompts[0]


async def test_ai_failure_falls_back_to_memo_rule(monkeypatch):
    monkeypatch.setattr(strategy_agent, "get_provider", lambda: FakeLLM(fail=True))
    p = await propose_with_ai("X", MEMO, 0.0, 0.1)
    assert p.target_weight == 0.1 and "fell back" in p.reason


def test_monthly_decision_days():
    days = monthly_decision_days(bars(70), start_index=0)   # 1 Jan to 11 Mar
    assert days == [date(2026, 1, 1), date(2026, 2, 1), date(2026, 3, 1)]


async def test_research_resumes_and_uses_the_day_after(monkeypatch, tmp_path):
    calls = []

    async def fake_research(ticker, as_of=None):
        calls.append(as_of)
        return {"memo": MEMO, "citation_report": {"faithfulness": 0.9}, "news_items": [], "timings": {"x": 1}}

    monkeypatch.setattr(ai_backtest, "run_research", fake_research)
    (tmp_path / "2026-01-01.json").write_text(json.dumps({"memo": MEMO, "news_articles": 0}))  # finished earlier
    memos = await research_memos("X", [date(2026, 1, 1), date(2026, 2, 1)], tmp_path, on_progress=lambda m: None)
    assert calls == [date(2026, 2, 2)]          # only the missing month, as of the NEXT day (no look-ahead)
    assert set(memos) == {date(2026, 1, 1), date(2026, 2, 1)}
    assert (tmp_path / "2026-02-01.json").exists()


async def test_memo_strategy_trades_only_after_decision_days():
    prices = bars(60, step=1.0)
    memos = {prices[10].day: {"memo": MEMO}, prices[40].day: {"memo": {**MEMO, "recommendation": "sell"}}}

    async def rule(t, memo, cur, mx):
        return memo_rule(t, memo, cur, mx)

    r = await run_backtest("rule", "X", prices, from_memos(memos, rule, 1.0), limits=RiskLimits(max_position_weight=1.0))
    log = r.decisions
    assert [f.day for f in r.fills] == [prices[11].day, prices[41].day]   # the day after each decision
    assert [e["action"] for e in log] == ["buy", "sell"] and all(e["approved"] for e in log)


async def test_low_confidence_ai_buy_is_rejected_and_logged():
    prices = bars(20)
    memos = {prices[5].day: {"memo": {**MEMO, "confidence": 30}}}

    async def rule(t, memo, cur, mx):
        return memo_rule(t, memo, cur, mx)

    r = await run_backtest("rule", "X", prices, from_memos(memos, rule, 1.0), limits=RiskLimits(max_position_weight=1.0))
    log = r.decisions
    assert r.metrics["trades"] == 0 and not log[0]["approved"] and "confidence 30" in log[0]["risk"]


async def test_action_comes_from_the_size_not_the_model(monkeypatch):
    # Real case (SAP, 3 Sep 2026): the model said "hold" at 0% while arguing to buy.
    def reply(w):
        return FakeLLM({"target_weight": w, "confidence": 70, "reasons": ["r"]})
    for w, current, expected in [(0.5, 0.0, "buy"), (0.0, 0.05, "sell"), (0.5, 0.05, "hold")]:
        monkeypatch.setattr(strategy_agent, "get_provider", lambda: reply(w))
        assert (await propose_with_ai("X", MEMO, current, 0.10)).action == expected


def test_reasons_come_before_the_numbers():
    # The model fills the JSON in schema order: it must reason before it commits to a size.
    from memograph.trading.strategy_agent import TradeIdea
    assert list(TradeIdea.model_json_schema()["properties"]) == ["reasons", "confidence", "target_weight"]


async def test_extra_reasons_are_cut_not_fatal(monkeypatch):
    # Real case (SAP, 3 Sep 2026): a 4th reason made the whole answer fail.
    llm = FakeLLM({"reasons": ["a", "b", "c", "d"], "confidence": 70, "target_weight": 1.0})
    monkeypatch.setattr(strategy_agent, "get_provider", lambda: llm)
    p = await propose_with_ai("X", MEMO, 0.0, 0.1)
    assert p.action == "buy" and p.reason == "a; b; c"
