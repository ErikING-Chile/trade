from __future__ import annotations

import asyncio
from dataclasses import replace
from decimal import Decimal
from typing import Protocol

from trade_bot.paper_trading.models import (
    OrderSide,
    OrderStatus,
    OrderType,
    PaperAccountState,
    PaperOrder,
)
from trade_bot.paper_trading.simulator import PaperOrderRejected, simulate_market_order
from trade_bot.paper_trading.state_store import JsonPaperStateStore


class Broker(Protocol):
    async def get_balance(self) -> PaperAccountState: ...

    async def place_order(
        self,
        *,
        side: OrderSide,
        order_type: OrderType,
        quantity: Decimal,
        mark_price: Decimal,
        client_order_id: str | None = None,
    ) -> PaperOrder: ...

    async def cancel_order(self, order_id: str) -> PaperOrder: ...

    async def get_order(self, order_id: str) -> PaperOrder | None: ...

    async def get_open_orders(self) -> tuple[PaperOrder, ...]: ...


class PaperBroker:
    def __init__(
        self,
        store: JsonPaperStateStore,
        *,
        taker_fee: Decimal,
        slippage_percentage: Decimal,
        minimum_notional: Decimal = Decimal("0"),
    ) -> None:
        self.store = store
        self.taker_fee = taker_fee
        self.slippage_percentage = slippage_percentage
        self.minimum_notional = minimum_notional
        self._mutation_lock = asyncio.Lock()

    async def get_balance(self) -> PaperAccountState:
        return self.store.load()

    async def place_order(
        self,
        *,
        side: OrderSide,
        order_type: OrderType,
        quantity: Decimal,
        mark_price: Decimal,
        client_order_id: str | None = None,
    ) -> PaperOrder:
        async with self._mutation_lock:
            state = self.store.load()
            duplicate = self._find_by_client_order_id(state, client_order_id)
            if duplicate is not None:
                return duplicate
            next_state = simulate_market_order(
                state,
                side=side,
                order_type=order_type,
                quantity=quantity,
                mark_price=mark_price,
                taker_fee=self.taker_fee,
                slippage_percentage=self.slippage_percentage,
                client_order_id=client_order_id,
                minimum_notional=self.minimum_notional,
            )
            self.store.save(next_state)
            return next_state.orders[-1]

    async def cancel_order(self, order_id: str) -> PaperOrder:
        async with self._mutation_lock:
            state = self.store.load()
            order = self._find_by_order_id(state, order_id)
            if order is None:
                msg = "order not found"
                raise PaperOrderRejected(msg)
            if order.status is not OrderStatus.OPEN:
                msg = "only open orders can be canceled"
                raise PaperOrderRejected(msg)
            canceled_order = replace(order, status=OrderStatus.CANCELED)
            next_orders = tuple(
                canceled_order if current.order_id == order_id else current
                for current in state.orders
            )
            self.store.save(replace(state, orders=next_orders))
            return canceled_order

    async def reset(self) -> PaperAccountState:
        async with self._mutation_lock:
            return self.store.reset()

    async def get_order(self, order_id: str) -> PaperOrder | None:
        return self._find_by_order_id(self.store.load(), order_id)

    async def get_open_orders(self) -> tuple[PaperOrder, ...]:
        orders = self.store.load().orders
        return tuple(order for order in orders if order.status is OrderStatus.OPEN)

    @staticmethod
    def _find_by_order_id(state: PaperAccountState, order_id: str) -> PaperOrder | None:
        return next((order for order in state.orders if order.order_id == order_id), None)

    @staticmethod
    def _find_by_client_order_id(
        state: PaperAccountState, client_order_id: str | None
    ) -> PaperOrder | None:
        if client_order_id is None:
            return None
        return next(
            (order for order in state.orders if order.client_order_id == client_order_id),
            None,
        )


class BinanceTestnetBroker:
    def __init__(self, *_args: object, **_kwargs: object) -> None:
        msg = "Binance testnet connectivity is intentionally not implemented in Phase 6"
        raise NotImplementedError(msg)
