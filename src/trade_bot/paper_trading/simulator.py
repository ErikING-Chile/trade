from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from trade_bot.paper_trading.models import (
    OrderSide,
    OrderStatus,
    OrderType,
    PaperAccountState,
    PaperFill,
    PaperOrder,
    PaperPosition,
)


class PaperTradingError(ValueError):
    pass


class PaperOrderRejected(PaperTradingError):
    pass


def simulate_market_order(
    state: PaperAccountState,
    *,
    side: OrderSide,
    order_type: OrderType,
    quantity: Decimal,
    mark_price: Decimal,
    taker_fee: Decimal,
    slippage_percentage: Decimal,
    client_order_id: str | None = None,
    minimum_notional: Decimal = Decimal("0"),
) -> PaperAccountState:
    if order_type is not OrderType.MARKET:
        msg = "paper trading supports market orders only"
        raise PaperOrderRejected(msg)
    if quantity <= 0:
        msg = "quantity must be greater than zero"
        raise PaperOrderRejected(msg)
    if mark_price <= 0:
        msg = "mark_price must be greater than zero"
        raise PaperOrderRejected(msg)
    if taker_fee < 0 or slippage_percentage < 0:
        msg = "fees and slippage must be greater than or equal to zero"
        raise PaperOrderRejected(msg)
    if client_order_id is not None and any(
        order.client_order_id == client_order_id for order in state.orders
    ):
        return state

    fill_price = mark_price * (
        Decimal("1") + slippage_percentage
        if side is OrderSide.BUY
        else Decimal("1") - slippage_percentage
    )
    gross_value = quantity * fill_price
    fee = gross_value * taker_fee
    if gross_value < minimum_notional:
        msg = "order notional is below the minimum"
        raise PaperOrderRejected(msg)

    quote_balance = state.quote_balance
    base_quantity = state.position.quantity
    average_entry_price = state.position.average_entry_price

    if side is OrderSide.BUY:
        total_cost = gross_value + fee
        if total_cost > quote_balance:
            msg = "insufficient quote balance"
            raise PaperOrderRejected(msg)
        quote_balance -= total_cost
        new_base_quantity = base_quantity + quantity
        average_entry_price = (
            ((base_quantity * average_entry_price) + gross_value) / new_base_quantity
            if new_base_quantity > 0
            else Decimal("0")
        )
        base_quantity = new_base_quantity
    else:
        if quantity > base_quantity:
            msg = "insufficient base balance"
            raise PaperOrderRejected(msg)
        quote_balance += gross_value - fee
        base_quantity -= quantity
        if base_quantity == 0:
            average_entry_price = Decimal("0")

    created_at = datetime.now(UTC)
    order_id = str(uuid4())
    fill = PaperFill(
        fill_id=str(uuid4()),
        order_id=order_id,
        side=side,
        price=fill_price,
        quantity=quantity,
        gross_value=gross_value,
        fee=fee,
        fee_asset=state.quote_asset,
        created_at=created_at,
    )
    order = PaperOrder(
        order_id=order_id,
        side=side,
        order_type=order_type,
        status=OrderStatus.FILLED,
        quantity=quantity,
        requested_price=mark_price,
        created_at=created_at,
        client_order_id=client_order_id,
        fill=fill,
    )

    return replace(
        state,
        quote_balance=quote_balance,
        position=PaperPosition(
            base_asset=state.base_asset,
            quantity=base_quantity,
            average_entry_price=average_entry_price,
        ),
        orders=(*state.orders, order),
        updated_at=created_at,
    )
