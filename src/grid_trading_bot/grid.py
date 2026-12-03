"""Grid trading strategy.

Lays a ladder of price levels between ``lower`` and ``upper``. Levels can be
spaced **arithmetically** (equal price distance) or **geometrically** (equal
ratio, i.e. log-spaced — natural for assets that move in percentage terms).

The grid behaves like resting limit orders: a buy waits at the first line below
the last traded line and a sell at the first line above it. Each line the price
crosses fills at that line's price, so a gap through several lines trades once
per line, and a lot bought at one line is sold one full step higher. Sells need
enough held base asset, so the grid never goes short. A classic, fully
mechanical range-trading approach that harvests volatility in a sideways market.

Optional risk controls:

* **Take-profit / stop bounds** — if price trades at or above ``take_profit`` or
  at or below ``stop_loss`` the strategy halts and sells its base inventory,
  re-sending the sell on every tick until the exchange balance confirms it is
  flat, then goes dormant, so a breakout does not bleed the grid.
* **Trailing grid** — when enabled, a breakout *above* the grid slides the whole
  ladder upward to re-center on the new price, letting the grid follow a trend
  instead of selling out at the top.

Part of Grid Trading Bot by Viprasol Tech Private Limited (https://viprasol.com).
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from enum import Enum

from grid_trading_bot.exchange import SimulatedExchange
from grid_trading_bot.models import Order, Side, exact

# A price this close (relative) to a grid line counts as sitting on it, so float
# noise in computed line prices cannot place an order at the current price.
_ON_LINE_REL_TOL = 1e-9


class GridSpacing(str, Enum):
    """How grid levels are distributed between ``lower`` and ``upper``."""

    ARITHMETIC = "arithmetic"
    GEOMETRIC = "geometric"


class GridStrategy:
    """Buy as price falls through grid lines, sell as it rises through them.

    The grid has ``levels`` lines from ``lower`` to ``upper``. With
    :attr:`GridSpacing.ARITHMETIC` spacing the lines are equally far apart in
    price; with :attr:`GridSpacing.GEOMETRIC` they are equally far apart in
    ratio (log-spaced), so each step is the same *percentage* move.

    Args:
        lower: Bottom of the price grid (must be ``> 0``).
        upper: Top of the price grid (must be ``> lower``).
        levels: Number of grid lines (must be ``>= 2``).
        quantity: Base-asset quantity traded each time a line is crossed.
        spacing: Arithmetic or geometric level distribution.
        take_profit: Liquidate inventory and stop if price reaches this level
            (must be above ``upper`` when set).
        stop_loss: Liquidate inventory and stop if price falls to this level
            (must be ``> 0`` and below ``lower`` when set).
        trailing: If ``True`` the grid slides up to re-center when price breaks
            above ``upper``, following an uptrend instead of selling out.
        lot_step: The exchange's base-quantity step. When set, ``quantity`` must
            be a whole multiple of it and the liquidation sell is rounded down to
            it, so leftover dust below one step counts as flat.

    Raises:
        ValueError: If an input is not finite, ``lower <= 0``, ``upper <= lower``,
            ``levels < 2``, ``quantity <= 0``, a bound is non-positive or inside
            the grid, ``trailing`` is combined with ``take_profit`` (they
            contradict each other), or ``quantity`` is off the ``lot_step``.
    """

    name = "grid"

    def __init__(
        self,
        lower: float,
        upper: float,
        levels: int,
        quantity: float,
        spacing: GridSpacing = GridSpacing.ARITHMETIC,
        take_profit: float | None = None,
        stop_loss: float | None = None,
        trailing: bool = False,
        lot_step: float | None = None,
    ) -> None:
        numbers = {
            "lower": lower,
            "upper": upper,
            "quantity": quantity,
            "take_profit": take_profit,
            "stop_loss": stop_loss,
            "lot_step": lot_step,
        }
        for field, value in numbers.items():
            if value is not None and not math.isfinite(value):
                raise ValueError(f"{field} must be a finite number")
        if lower <= 0:
            raise ValueError("lower must be greater than 0")
        if upper <= lower:
            raise ValueError("upper must be greater than lower")
        if levels < 2:
            raise ValueError("levels must be >= 2")
        if quantity <= 0:
            raise ValueError("quantity must be greater than 0")
        if take_profit is not None and take_profit <= upper:
            raise ValueError("take_profit must be above upper")
        if stop_loss is not None and stop_loss <= 0:
            raise ValueError("stop_loss must be greater than 0")
        if stop_loss is not None and stop_loss >= lower:
            raise ValueError("stop_loss must be below lower")
        if trailing and take_profit is not None:
            raise ValueError("trailing and take_profit cannot be combined")
        if lot_step is not None and lot_step <= 0:
            raise ValueError("lot_step must be greater than 0")
        if lot_step is not None and exact(quantity) % exact(lot_step) != 0:
            raise ValueError("quantity must be a whole multiple of lot_step")

        self.lower = lower
        self.upper = upper
        self.levels = levels
        self.quantity = quantity
        self.spacing = spacing
        self.take_profit = take_profit
        self.stop_loss = stop_loss
        self.trailing = trailing
        self.lot_step = lot_step

        self._recompute_lines()
        self._anchored = False  # set on the first tick
        self._next_buy = -1  # line index of the resting buy (-1: none)
        self._next_sell = levels  # line index of the resting sell (levels: none)
        self._halted = False
        self._stopped = False

    def _recompute_lines(self) -> None:
        """(Re)compute grid line prices and the spacing step from the bounds."""
        if self.spacing is GridSpacing.GEOMETRIC:
            ratio = (self.upper / self.lower) ** (1.0 / (self.levels - 1))
            self._lines = [self.lower * ratio**i for i in range(self.levels)]
            self.step = ratio
        else:
            step = (self.upper - self.lower) / (self.levels - 1)
            self._lines = [self.lower + i * step for i in range(self.levels)]
            self.step = step

    def grid_lines(self) -> list[float]:
        """Return the absolute prices of every grid line, low to high."""
        return list(self._lines)

    @property
    def stopped(self) -> bool:
        """True once a bound was hit and the exchange balance shows the inventory sold."""
        return self._stopped

    def _anchor_at(self, price: float) -> None:
        """Rest the buy at the first line below ``price`` and the sell at the first above."""
        lines = self._lines
        below = bisect_left(lines, price)
        above = bisect_right(lines, price)
        if below > 0 and math.isclose(lines[below - 1], price, rel_tol=_ON_LINE_REL_TOL):
            below -= 1
        if above < len(lines) and math.isclose(lines[above], price, rel_tol=_ON_LINE_REL_TOL):
            above += 1
        self._next_buy, self._next_sell = below - 1, above

    def _sellable(self, held: float) -> float:
        """``held`` rounded down to ``lot_step`` (all of it when no step is set)."""
        if held <= 0:
            return 0.0
        if self.lot_step is None:
            return held
        step = exact(self.lot_step)
        return float(exact(held) // step * step)

    def _liquidate(self, symbol: str, price: float, exchange: SimulatedExchange) -> list[Order]:
        """Sell all held base inventory at ``price``; mark the grid stopped once flat.

        Called on every tick after a bound is hit, so a rejected or partly filled
        liquidation is sent again until the exchange balance confirms it.
        """
        quantity = self._sellable(exchange.balance(symbol.split("/")[0]))
        if quantity <= 0:
            self._stopped = True
            return []
        return [Order(symbol=symbol, side=Side.SELL, quantity=quantity, price=price)]

    def on_price(self, symbol: str, price: float, exchange: SimulatedExchange) -> list[Order]:
        """React to a new ``price`` tick and return any orders to execute.

        On the first tick the strategy only records its grid position. On later
        ticks it emits one BUY per line the price has fallen to and one SELL per
        line it has risen to (while the held base balance covers it), each priced
        at its grid line.

        Take-profit / stop bounds (if set) are checked first; once one is hit the
        strategy only emits the liquidation sell until it is confirmed. When
        ``trailing`` is enabled and price breaks above ``upper`` the grid
        re-centers upward instead of selling out.

        Args:
            symbol: Market symbol in ``BASE/QUOTE`` form.
            price: The latest traded price.
            exchange: Exchange used to check available base balance for sells.

        Returns:
            A list of zero or more :class:`Order` for this tick.

        Raises:
            ValueError: If ``price`` is not a finite number above 0.
        """
        if not (math.isfinite(price) and price > 0):
            raise ValueError(f"price must be a finite number above 0, got {price!r}")
        if self._stopped:
            return []

        hit_take_profit = self.take_profit is not None and price >= self.take_profit
        hit_stop_loss = self.stop_loss is not None and price <= self.stop_loss
        if self._halted or hit_take_profit or hit_stop_loss:
            self._halted = True
            return self._liquidate(symbol, price, exchange)

        orders: list[Order] = []
        if self._anchored:
            orders = self._cross_lines(symbol, price, exchange)
        else:
            self._anchor_at(price)
            self._anchored = True

        if self.trailing and price > self.upper:
            self._slide_up(price)
        return orders

    def _cross_lines(self, symbol: str, price: float, exchange: SimulatedExchange) -> list[Order]:
        """Fill every resting line ``price`` has reached, one order per line."""
        orders: list[Order] = []
        while self._next_buy >= 0 and price <= self._lines[self._next_buy]:
            line = self._lines[self._next_buy]
            orders.append(Order(symbol=symbol, side=Side.BUY, quantity=self.quantity, price=line))
            self._anchor_at(line)

        held = exact(exchange.balance(symbol.split("/")[0]))
        lots = int(held // exact(self.quantity)) if held > 0 else 0
        while self._next_sell < len(self._lines) and price >= self._lines[self._next_sell]:
            line = self._lines[self._next_sell]
            if lots > 0:
                orders.append(
                    Order(symbol=symbol, side=Side.SELL, quantity=self.quantity, price=line)
                )
                lots -= 1
            self._anchor_at(line)
        return orders

    def _slide_up(self, price: float) -> None:
        """Shift the whole grid up so its top sits at ``price`` (trailing mode)."""
        width = self.upper - self.lower if self.spacing is GridSpacing.ARITHMETIC else None
        if width is not None:
            self.lower = price - width
            self.upper = price
        else:
            factor = price / self.upper
            self.lower *= factor
            self.upper = price
        self._recompute_lines()
        self._anchor_at(price)
