"""Tests for grid level math, buy/sell behaviour, and validation."""

from __future__ import annotations

import math

import pytest

from grid_trading_bot.backtest import run_backtest
from grid_trading_bot.exchange import SimulatedExchange
from grid_trading_bot.grid import GridStrategy
from grid_trading_bot.models import Side


def test_grid_lines_are_evenly_spaced() -> None:
    strat = GridStrategy(lower=100.0, upper=200.0, levels=5, quantity=1.0)
    assert strat.grid_lines() == [100.0, 125.0, 150.0, 175.0, 200.0]
    assert math.isclose(strat.step, 25.0)


@pytest.mark.parametrize(
    ("lower", "upper", "levels", "quantity"),
    [
        (0.0, 100.0, 5, 1.0),  # lower not > 0
        (100.0, 50.0, 5, 1.0),  # upper <= lower
        (100.0, 100.0, 5, 1.0),  # upper == lower
        (50.0, 100.0, 1, 1.0),  # levels < 2
        (50.0, 100.0, 5, 0.0),  # quantity not > 0
    ],
)
def test_invalid_params_raise_value_error(
    lower: float, upper: float, levels: int, quantity: float
) -> None:
    with pytest.raises(ValueError):
        GridStrategy(lower=lower, upper=upper, levels=levels, quantity=quantity)


def test_buys_on_dip() -> None:
    ex = SimulatedExchange(balances={"USDT": 10_000.0}, fee_rate=0.0)
    strat = GridStrategy(lower=85.0, upper=115.0, levels=13, quantity=1.0)
    strat.on_price("BTC/USDT", 100.0, ex)  # establish starting grid index
    orders = strat.on_price("BTC/USDT", 90.0, ex)  # price fell through 4 lines
    assert [o.side for o in orders] == [Side.BUY] * 4
    assert [o.price for o in orders] == [97.5, 95.0, 92.5, 90.0]  # one per line, at the line


def test_sells_on_rise_when_holding_base() -> None:
    ex = SimulatedExchange(balances={"USDT": 10_000.0, "BTC": 5.0}, fee_rate=0.0)
    strat = GridStrategy(lower=85.0, upper=115.0, levels=13, quantity=1.0)
    strat.on_price("BTC/USDT", 100.0, ex)
    orders = strat.on_price("BTC/USDT", 110.0, ex)  # price rose through 4 lines
    assert [o.side for o in orders] == [Side.SELL] * 4
    assert [o.price for o in orders] == [102.5, 105.0, 107.5, 110.0]


def test_sells_stop_when_inventory_runs_out_mid_move() -> None:
    ex = SimulatedExchange(balances={"USDT": 10_000.0, "BTC": 2.0}, fee_rate=0.0)
    strat = GridStrategy(lower=85.0, upper=115.0, levels=13, quantity=1.0)
    strat.on_price("BTC/USDT", 100.0, ex)
    orders = strat.on_price("BTC/USDT", 110.0, ex)
    assert [o.price for o in orders] == [102.5, 105.0]  # 2 BTC held -> only 2 sells


def test_chop_between_lines_does_not_trade() -> None:
    # Audit finding: with nearest-line rounding, 104.9 <-> 105.1 on a 100/110/120
    # grid bought and sold at the midpoint for 0.2 a round trip.
    ex = SimulatedExchange(balances={"USDT": 10_000.0}, fee_rate=0.001)
    result = run_backtest(
        "BTC/USDT", [110.0, 104.9, 105.1, 104.9, 105.1], GridStrategy(100.0, 120.0, 3, 1.0), ex
    )
    assert result.num_fills == 0


def test_round_trip_earns_the_full_grid_step() -> None:
    ex = SimulatedExchange(balances={"USDT": 10_000.0}, fee_rate=0.0)
    result = run_backtest("BTC/USDT", [110.0, 99.0, 111.0], GridStrategy(100.0, 120.0, 3, 1.0), ex)
    assert [(f.order.side, f.order.price) for f in result.fills] == [
        (Side.BUY, 100.0),
        (Side.SELL, 110.0),
    ]
    assert result.pnl == 10.0


def test_gap_trades_once_per_line_and_stays_paired() -> None:
    # Audit finding: a 140 -> 100 drop bought once but the climb back sold four times.
    ex = SimulatedExchange(balances={"USDT": 10_000.0}, fee_rate=0.0)
    result = run_backtest("BTC/USDT", [140.0, 100.0, 140.0], GridStrategy(100.0, 140.0, 5, 1.0), ex)
    assert [f.order.price for f in result.fills if f.order.side is Side.BUY] == [
        130.0,
        120.0,
        110.0,
        100.0,
    ]
    assert [f.order.price for f in result.fills if f.order.side is Side.SELL] == [
        110.0,
        120.0,
        130.0,
        140.0,
    ]
    assert ex.balance("BTC") == 0.0
    assert result.pnl == 40.0  # four lots, each sold one 10-point step above its buy


def test_decimal_lot_sizes_sell_every_lot() -> None:
    # Audit finding: 0.3 - 0.1 - 0.1 == 0.09999999999999998 failed the >= 0.1 check.
    ex = SimulatedExchange(balances={"USDT": 10_000.0, "BTC": 0.3}, fee_rate=0.0)
    result = run_backtest(
        "BTC/USDT", [100.0, 110.0, 120.0, 130.0], GridStrategy(100.0, 140.0, 5, 0.1), ex
    )
    assert result.num_sells == 3
    assert ex.balance("BTC") == 0.0


@pytest.mark.parametrize(
    "kwargs",
    [
        {"lower": math.nan},
        {"upper": math.inf},
        {"quantity": math.nan},
        {"stop_loss": math.nan},
        {"stop_loss": 130.0},  # above the grid: would trip on the first tick
        {"stop_loss": 100.0},  # equal to lower
        {"take_profit": 110.0},  # inside the grid
        {"take_profit": math.inf},
        {"lot_step": 0.0},
        {"quantity": 0.15, "lot_step": 0.1},  # quantity off the exchange step
    ],
)
def test_non_finite_and_out_of_range_inputs_rejected(kwargs: dict[str, float]) -> None:
    params: dict[str, float] = {"lower": 100.0, "upper": 120.0, "quantity": 1.0, **kwargs}
    with pytest.raises(ValueError):
        GridStrategy(levels=3, **params)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad_price", [math.nan, math.inf, 0.0, -5.0])
def test_bad_price_tick_raises_instead_of_parking_the_grid(bad_price: float) -> None:
    ex = SimulatedExchange(balances={"USDT": 10_000.0}, fee_rate=0.0)
    strat = GridStrategy(lower=85.0, upper=115.0, levels=13, quantity=1.0)
    with pytest.raises(ValueError):
        strat.on_price("BTC/USDT", bad_price, ex)


def test_no_sell_without_base_balance() -> None:
    ex = SimulatedExchange(balances={"USDT": 10_000.0}, fee_rate=0.0)
    strat = GridStrategy(lower=85.0, upper=115.0, levels=13, quantity=1.0)
    strat.on_price("BTC/USDT", 100.0, ex)
    orders = strat.on_price("BTC/USDT", 110.0, ex)  # would sell, but no BTC held
    assert orders == []


def test_first_tick_emits_no_orders() -> None:
    ex = SimulatedExchange(balances={"USDT": 10_000.0}, fee_rate=0.0)
    strat = GridStrategy(lower=85.0, upper=115.0, levels=13, quantity=1.0)
    assert strat.on_price("BTC/USDT", 100.0, ex) == []
