"""A simulated exchange for paper trading and backtests.

Holds base/quote balances and fills orders instantly at a given price, charging a
proportional fee. Symbols are ``BASE/QUOTE`` (e.g. ``BTC/USDT``). Balances are
kept as exact decimals, so repeated fills do not accumulate binary-float drift.

Part of Grid Trading Bot by Viprasol Tech Private Limited (https://viprasol.com).
"""

from __future__ import annotations

import math
from decimal import Decimal

from grid_trading_bot.models import Fill, Order, Side, exact


class SimulatedExchange:
    """In-memory exchange with configurable fees and balances.

    Args:
        balances: Starting balances keyed by asset (e.g. ``{"USDT": 10_000}``).
        fee_rate: Proportional fee on each fill's notional (e.g. ``0.001`` = 10 bps).

    Raises:
        ValueError: If ``fee_rate`` is negative or not finite.
    """

    def __init__(self, balances: dict[str, float] | None = None, fee_rate: float = 0.001) -> None:
        if not math.isfinite(fee_rate) or fee_rate < 0:
            raise ValueError("fee_rate must be a finite non-negative number")
        self._balances: dict[str, Decimal] = {
            asset: exact(amount) for asset, amount in (balances or {}).items()
        }
        self._prices: dict[str, float] = {}
        self.fee_rate = fee_rate

    def set_price(self, symbol: str, price: float) -> None:
        """Update the current price used for fills and equity valuation."""
        self._prices[symbol] = price

    def price(self, symbol: str) -> float:
        """Return the last known price for ``symbol`` (``0.0`` if unseen)."""
        return self._prices.get(symbol, 0.0)

    def balance(self, asset: str) -> float:
        """Return the held quantity of ``asset`` (``0.0`` if none)."""
        return float(self._balances.get(asset, Decimal(0)))

    def execute(self, order: Order) -> Fill:
        """Fill ``order`` at its price, updating balances and charging the fee.

        Buys debit the quote asset (notional + fee) and credit the base asset.
        Sells credit the quote asset (notional - fee) and debit the base asset.

        Args:
            order: The order to execute.

        Returns:
            A :class:`Fill` recording the order and the fee paid.
        """
        base, quote = order.symbol.split("/")
        quantity = exact(order.quantity)
        notional = exact(order.price) * quantity
        fee = notional * exact(self.fee_rate)
        balances = self._balances
        zero = Decimal(0)
        if order.side is Side.BUY:
            balances[quote] = balances.get(quote, zero) - notional - fee
            balances[base] = balances.get(base, zero) + quantity
        else:
            balances[base] = balances.get(base, zero) - quantity
            balances[quote] = balances.get(quote, zero) + notional - fee
        return Fill(order=order, fee=float(fee))

    def equity(self, quote: str = "USDT") -> float:
        """Total equity valued in ``quote`` at the latest known prices.

        Sums the quote balance plus every base balance marked to its last price.
        """
        total = self.balance(quote)
        for symbol, price in self._prices.items():
            base = symbol.split("/")[0]
            total += self.balance(base) * price
        return total
