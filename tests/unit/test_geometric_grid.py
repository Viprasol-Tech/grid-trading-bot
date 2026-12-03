"""Tests for geometric (log-spaced) grid spacing."""

from __future__ import annotations

import math

from grid_trading_bot.exchange import SimulatedExchange
from grid_trading_bot.grid import GridSpacing, GridStrategy
from grid_trading_bot.models import Side


def test_geometric_lines_have_constant_ratio() -> None:
    strat = GridStrategy(
        lower=100.0, upper=400.0, levels=3, quantity=1.0, spacing=GridSpacing.GEOMETRIC
    )
    lines = strat.grid_lines()
    assert math.isclose(lines[0], 100.0)
    assert math.isclose(lines[1], 200.0)  # 100 * 2
    assert math.isclose(lines[2], 400.0)  # 100 * 2^2
    # Equal ratio between successive lines.
    assert math.isclose(lines[1] / lines[0], lines[2] / lines[1])


def test_geometric_endpoints_match_bounds() -> None:
    strat = GridStrategy(
        lower=50.0, upper=150.0, levels=7, quantity=1.0, spacing=GridSpacing.GEOMETRIC
    )
    lines = strat.grid_lines()
    assert math.isclose(lines[0], 50.0)
    assert math.isclose(lines[-1], 150.0)
    assert len(lines) == 7


def test_geometric_orders_fill_at_line_prices() -> None:
    ex = SimulatedExchange(balances={"USDT": 10_000.0}, fee_rate=0.0)
    strat = GridStrategy(
        lower=100.0, upper=400.0, levels=3, quantity=1.0, spacing=GridSpacing.GEOMETRIC
    )
    strat.on_price("BTC/USDT", 400.0, ex)
    orders = strat.on_price("BTC/USDT", 90.0, ex)
    assert [o.price for o in orders] == strat.grid_lines()[1::-1]  # 200 then 100


def test_geometric_buys_on_dip() -> None:
    ex = SimulatedExchange(balances={"USDT": 10_000.0}, fee_rate=0.0)
    strat = GridStrategy(
        lower=80.0, upper=125.0, levels=11, quantity=1.0, spacing=GridSpacing.GEOMETRIC
    )
    # The 100 line computes as 99.99999999999997; 100.0 still counts as on it.
    strat.on_price("BTC/USDT", 100.0, ex)
    orders = strat.on_price("BTC/USDT", 85.0, ex)
    lines = strat.grid_lines()
    assert [o.side for o in orders] == [Side.BUY] * 3
    assert [o.price for o in orders] == [lines[4], lines[3], lines[2]]  # ~95.6, ~91.5, ~87.5


def test_geometric_differs_from_arithmetic() -> None:
    arith = GridStrategy(lower=100.0, upper=400.0, levels=3, quantity=1.0)
    geo = GridStrategy(
        lower=100.0, upper=400.0, levels=3, quantity=1.0, spacing=GridSpacing.GEOMETRIC
    )
    assert arith.grid_lines()[1] == 250.0
    assert geo.grid_lines()[1] == 200.0
