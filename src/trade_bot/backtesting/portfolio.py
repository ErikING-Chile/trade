from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from trade_bot.backtesting.models import (
    BacktestOrder,
    BacktestTrade,
    Candle,
    OrderSide,
    OrderType,
    Position,
)


@dataclass
class Portfolio:
    cash: Decimal
    taker_fee: Decimal
    slippage_percentage: Decimal
    asset_quantity: Decimal = Decimal("0")
    position: Position | None = None
    orders: list[BacktestOrder] = field(default_factory=list)
    trades: list[BacktestTrade] = field(default_factory=list)
    _entry_order: BacktestOrder | None = None

    def equity(self, mark_price: Decimal) -> Decimal:
        return self.cash + (self.asset_quantity * mark_price)

    def enter_long(
        self, candle: Candle, *, fraction: Decimal, stop_loss: Decimal | None, reason: str
    ) -> None:
        if self.position is not None:
            return
        budget = self.cash * fraction
        if budget <= 0:
            return

        fill_price = candle.close * (Decimal("1") + self.slippage_percentage)
        if stop_loss is not None and stop_loss >= fill_price:
            msg = "long stop_loss must be below entry fill price"
            raise ValueError(msg)
        quantity = budget / (fill_price * (Decimal("1") + self.taker_fee))
        gross_value = quantity * fill_price
        fee = gross_value * self.taker_fee
        total_cost = gross_value + fee
        if quantity <= 0 or total_cost > self.cash:
            return

        self.cash -= total_cost
        self.asset_quantity += quantity
        self.position = Position(
            quantity=quantity,
            entry_price=fill_price,
            entry_time=candle.close_time,
            stop_loss=stop_loss,
        )
        order = BacktestOrder(
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            candle_time=candle.close_time,
            requested_price=candle.close,
            fill_price=fill_price,
            quantity=quantity,
            gross_value=gross_value,
            fee=fee,
            reason=reason,
        )
        self.orders.append(order)
        self._entry_order = order

    def exit_long(
        self, candle: Candle, *, requested_price: Decimal, order_type: OrderType, reason: str
    ) -> None:
        if self.position is None or self._entry_order is None:
            return

        quantity = self.position.quantity
        fill_price = requested_price * (Decimal("1") - self.slippage_percentage)
        gross_value = quantity * fill_price
        fee = gross_value * self.taker_fee
        self.cash += gross_value - fee
        self.asset_quantity -= quantity

        order = BacktestOrder(
            side=OrderSide.SELL,
            order_type=order_type,
            candle_time=candle.close_time,
            requested_price=requested_price,
            fill_price=fill_price,
            quantity=quantity,
            gross_value=gross_value,
            fee=fee,
            reason=reason,
        )
        self.orders.append(order)

        gross_pnl = gross_value - self._entry_order.gross_value
        net_pnl = gross_pnl - self._entry_order.fee - fee
        invested = self._entry_order.gross_value + self._entry_order.fee
        self.trades.append(
            BacktestTrade(
                entry_time=self.position.entry_time,
                exit_time=candle.close_time,
                quantity=quantity,
                entry_price=self.position.entry_price,
                exit_price=fill_price,
                gross_entry_value=self._entry_order.gross_value,
                gross_exit_value=gross_value,
                entry_fee=self._entry_order.fee,
                exit_fee=fee,
                gross_pnl=gross_pnl,
                net_pnl=net_pnl,
                return_percentage=net_pnl / invested,
                exit_reason=reason,
            )
        )
        self.position = None
        self._entry_order = None
        if abs(self.asset_quantity) < Decimal("1E-24"):
            self.asset_quantity = Decimal("0")

    def stop_breached(self, candle: Candle) -> Decimal | None:
        if self.position is None or self.position.stop_loss is None:
            return None
        stop_loss = self.position.stop_loss
        if candle.open < stop_loss:
            return candle.open
        if candle.low <= stop_loss:
            return stop_loss
        return None
