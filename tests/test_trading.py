"""Risk engine rules and backtest honesty, with made-up prices: no network, no AI."""
from datetime import date, timedelta

import pytest

from memograph.data.schemas import PriceBar
from memograph.trading.backtest import run_backtest
from memograph.trading.portfolio import Portfolio
from memograph.trading.risk import Proposal, RiskLimits, review
from memograph.trading.strategies import buy_and_hold, ma_crossover, stay_in_cash

LIMITS = RiskLimits()


def bars(closes):
    return [PriceBar(day=date(2024, 1, 1) + timedelta(days=i), close=c, volume=1) for i, c in enumerate(closes)]


# ---------- risk engine ----------

def test_position_limit_shrinks_big_buys():
    d = review(Proposal("SAP.DE", "buy", 0.5, 80), LIMITS, current_weight=0.0)
    assert d.approved and d.target_weight == 0.10 and "shrunk" in d.reasons[0]


def test_low_confidence_rejected():
    d = review(Proposal("SAP.DE", "buy", 0.05, 40), LIMITS, current_weight=0.0)
    assert not d.approved and d.target_weight == 0.0


def test_daily_loss_limit_blocks_buys_not_sells():
    assert not review(Proposal("X", "buy", 0.05, 90), LIMITS, 0.0, day_return=-0.03).approved
    assert review(Proposal("X", "sell", 0.0, 90), LIMITS, 0.08, day_return=-0.03).approved


def test_kill_switch_blocks_everything():
    off = RiskLimits(kill_switch=True)
    assert not review(Proposal("X", "sell", 0.0), off, 0.05).approved
    assert not review(Proposal("X", "buy", 0.05), off, 0.0).approved


def test_allowed_list_and_no_borrowing():
    only = RiskLimits(allowed_tickers={"SAP.DE"})
    assert not review(Proposal("DBK.DE", "buy", 0.05), only, 0.0).approved
    assert not review(Proposal("SAP.DE", "buy", 1.5), only, 0.0).approved   # >100% = borrowing


def test_sell_can_only_reduce():
    d = review(Proposal("X", "sell", 0.5), LIMITS, current_weight=0.08)
    assert d.target_weight == 0.08   # a "sell" can't be used to buy more


# ---------- portfolio ----------

def test_fees_and_slippage_cost_money():
    pf = Portfolio(cash=10_000)
    pf.rebalance_to(date(2024, 1, 1), "X", 1.0, {"X": 100.0}, fee_bps=10, slippage_bps=5)
    assert pf.cash >= 0
    assert pf.value({"X": 100.0}) < 10_000   # bought above the quote and paid a fee


def test_cannot_overspend_or_short():
    pf = Portfolio(cash=100)
    with pytest.raises(ValueError):
        pf.trade(date(2024, 1, 1), "X", 5, 100.0, 0, 0)
    with pytest.raises(ValueError):
        pf.trade(date(2024, 1, 1), "X", -1, 100.0, 0, 0)


# ---------- backtest ----------

async def test_cash_returns_exactly_zero():
    r = await run_backtest("cash", "X", bars([100 + i for i in range(50)]), stay_in_cash)
    assert r.metrics["total_return"] == 0 and r.metrics["trades"] == 0


async def test_buy_and_hold_follows_the_price_minus_costs():
    r = await run_backtest("bh", "X", bars([100] * 5 + [200] * 5), buy_and_hold)
    assert r.metrics["trades"] == 1
    assert 0.98 < r.metrics["total_return"] < 1.0   # price doubled; a little lost to fee and slippage


async def test_no_look_ahead_strategy_never_sees_tomorrow():
    prices = bars([100 + i for i in range(30)])
    seen = []

    def spy(ticker, history, current):
        seen.append(len(history))
        return buy_and_hold(ticker, history)

    await run_backtest("spy", "X", prices, spy, start_index=10)
    assert seen[0] == 11 and seen[-1] == 30   # day i sees exactly i+1 bars, never more


async def test_trade_happens_the_day_after_the_decision():
    r = await run_backtest("bh", "X", bars([100, 100, 150]), buy_and_hold)
    assert r.fills[0].day == date(2024, 1, 2)   # decided on day 1, traded on day 2


async def test_crossover_exits_a_falling_market():
    up, down = [100 + i for i in range(250)], [349 - 2 * i for i in range(150)]
    prices = bars(up + down)
    bh = await run_backtest("bh", "X", prices, buy_and_hold, start_index=200)
    ma = await run_backtest("ma", "X", prices, ma_crossover, start_index=200)
    assert ma.metrics["max_drawdown"] > bh.metrics["max_drawdown"]   # smaller fall (less negative)
    assert ma.metrics["trades"] == 2                                 # in once, out once


async def test_risk_engine_in_the_loop():
    r = await run_backtest("bh", "X", bars([100] * 10), buy_and_hold, limits=RiskLimits(max_position_weight=0.10))
    assert r.fills[0].qty * r.fills[0].price == pytest.approx(1_000, rel=0.01)   # capped at 10% of 10,000


async def test_every_decision_is_logged_with_the_risk_verdict():
    r = await run_backtest("bh", "X", bars([100] * 5), buy_and_hold, limits=RiskLimits(min_confidence=101))
    assert len(r.decisions) == 5 and not r.decisions[0]["approved"] and "confidence" in r.decisions[0]["risk"]
