"""Tests for take-profit, stop-loss, and trailing-grid risk controls."""

from __future__ import annotations

import math

import pytest

from grid_trading_bot.exchange import SimulatedExchange
from grid_trading_bot.grid import GridStrategy
from grid_trading_bot.models import Side


def test_take_profit_liquidates_inventory_and_stops() -> None:
    ex = SimulatedExchange(balances={"USDT": 10_000.0, "BTC": 3.0}, fee_rate=0.0)
    strat = GridStrategy(lower=85.0, upper=115.0, levels=13, quantity=1.0, take_profit=120.0)
    strat.on_price("BTC/USDT", 100.0, ex)
    orders = strat.on_price("BTC/USDT", 121.0, ex)
    assert len(orders) == 1
    assert orders[0].side is Side.SELL
    assert math.isclose(orders[0].quantity, 3.0)  # full inventory
    assert not strat.stopped  # not until the balance confirms the sell
    ex.execute(orders[0])
    # Once flat, the grid stops: no further orders even if price dips.
    assert strat.on_price("BTC/USDT", 90.0, ex) == []
    assert strat.stopped


def test_unfilled_liquidation_is_resent_until_flat() -> None:
    # Audit finding: the grid marked itself stopped before the liquidation filled,
    # so a rejected sell left it dormant while still holding the inventory.
    ex = SimulatedExchange(balances={"USDT": 1_000.0, "BTC": 2.0}, fee_rate=0.0)
    strat = GridStrategy(lower=85.0, upper=115.0, levels=13, quantity=1.0, stop_loss=80.0)
    strat.on_price("BTC/USDT", 100.0, ex)
    assert [o.quantity for o in strat.on_price("BTC/USDT", 79.0, ex)] == [2.0]
    # The broker rejected it: the next tick (even back inside the grid) re-sends it.
    resent = strat.on_price("BTC/USDT", 90.0, ex)
    assert [(o.side, o.quantity, o.price) for o in resent] == [(Side.SELL, 2.0, 90.0)]
    # Only half fills: the remainder is sent again.
    ex.execute(resent[0].model_copy(update={"quantity": 1.0}))
    remainder = strat.on_price("BTC/USDT", 88.0, ex)
    assert [o.quantity for o in remainder] == [1.0]
    assert not strat.stopped
    ex.execute(remainder[0])
    assert strat.on_price("BTC/USDT", 88.0, ex) == []
    assert strat.stopped


def test_liquidation_rounds_down_to_lot_step_and_ignores_dust() -> None:
    ex = SimulatedExchange(balances={"USDT": 1_000.0, "BTC": 0.30000000000000004}, fee_rate=0.0)
    strat = GridStrategy(
        lower=85.0, upper=115.0, levels=13, quantity=0.1, stop_loss=80.0, lot_step=0.01
    )
    strat.on_price("BTC/USDT", 100.0, ex)
    orders = strat.on_price("BTC/USDT", 79.0, ex)
    assert [o.quantity for o in orders] == [0.3]  # on the 0.01 step, not 0.30000000000000004
    ex.execute(orders[0])
    assert strat.on_price("BTC/USDT", 79.0, ex) == []  # dust below one step counts as flat
    assert strat.stopped


def test_stop_loss_liquidates_inventory_and_stops() -> None:
    ex = SimulatedExchange(balances={"USDT": 1_000.0, "BTC": 2.0}, fee_rate=0.0)
    strat = GridStrategy(lower=85.0, upper=115.0, levels=13, quantity=1.0, stop_loss=80.0)
    strat.on_price("BTC/USDT", 100.0, ex)
    orders = strat.on_price("BTC/USDT", 79.0, ex)
    assert len(orders) == 1
    assert orders[0].side is Side.SELL
    assert math.isclose(orders[0].quantity, 2.0)
    ex.execute(orders[0])
    assert strat.on_price("BTC/USDT", 79.0, ex) == []
    assert strat.stopped


def test_stop_with_no_inventory_just_stops() -> None:
    ex = SimulatedExchange(balances={"USDT": 1_000.0}, fee_rate=0.0)
    strat = GridStrategy(lower=85.0, upper=115.0, levels=13, quantity=1.0, stop_loss=80.0)
    strat.on_price("BTC/USDT", 100.0, ex)
    assert strat.on_price("BTC/USDT", 70.0, ex) == []
    assert strat.stopped


def test_trailing_grid_slides_up_on_breakout() -> None:
    ex = SimulatedExchange(balances={"USDT": 10_000.0, "BTC": 5.0}, fee_rate=0.0)
    strat = GridStrategy(lower=85.0, upper=115.0, levels=13, quantity=1.0, trailing=True)
    strat.on_price("BTC/USDT", 100.0, ex)
    strat.on_price("BTC/USDT", 130.0, ex)  # break above upper -> slide
    assert math.isclose(strat.upper, 130.0)
    assert math.isclose(strat.lower, 100.0)  # width 30 preserved
    assert not strat.stopped


def test_trailing_does_not_stop_at_top() -> None:
    ex = SimulatedExchange(balances={"USDT": 10_000.0, "BTC": 5.0}, fee_rate=0.0)
    strat = GridStrategy(lower=85.0, upper=115.0, levels=13, quantity=1.0, trailing=True)
    strat.on_price("BTC/USDT", 100.0, ex)
    # After sliding, a further rise keeps trading rather than selling everything.
    strat.on_price("BTC/USDT", 130.0, ex)
    assert strat.upper > 115.0


def test_trailing_gap_fills_crossed_lines_before_sliding() -> None:
    ex = SimulatedExchange(balances={"USDT": 10_000.0, "BTC": 5.0}, fee_rate=0.0)
    strat = GridStrategy(lower=85.0, upper=115.0, levels=13, quantity=1.0, trailing=True)
    strat.on_price("BTC/USDT", 100.0, ex)
    orders = strat.on_price("BTC/USDT", 130.0, ex)
    # Same sells a gradual climb would have made, one per line while BTC lasts.
    assert [o.price for o in orders] == [102.5, 105.0, 107.5, 110.0, 112.5]
    assert math.isclose(strat.upper, 130.0)
    # Re-centred on 130: the next buy rests one step below, not at the current price.
    assert strat.on_price("BTC/USDT", 129.0, ex) == []
    assert [o.price for o in strat.on_price("BTC/USDT", 127.5, ex)] == [127.5]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"take_profit": -1.0},
        {"stop_loss": 0.0},
        {"trailing": True, "take_profit": 200.0},
    ],
)
def test_invalid_risk_params_raise(kwargs: dict[str, float | bool]) -> None:
    with pytest.raises(ValueError):
        GridStrategy(lower=85.0, upper=115.0, levels=13, quantity=1.0, **kwargs)  # type: ignore[arg-type]
