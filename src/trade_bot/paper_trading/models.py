from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum


class OrderSide(StrEnum):
    BUY = "buy"
    SELL = "sell"


class OrderType(StrEnum):
    MARKET = "market"


class OrderStatus(StrEnum):
    OPEN = "open"
    FILLED = "filled"
    CANCELED = "canceled"
    REJECTED = "rejected"


@dataclass(frozen=True)
class PaperFill:
    fill_id: str
    order_id: str
    side: OrderSide
    price: Decimal
    quantity: Decimal
    gross_value: Decimal
    fee: Decimal
    fee_asset: str
    created_at: datetime


@dataclass(frozen=True)
class PaperOrder:
    order_id: str
    side: OrderSide
    order_type: OrderType
    status: OrderStatus
    quantity: Decimal
    requested_price: Decimal
    created_at: datetime
    client_order_id: str | None = None
    fill: PaperFill | None = None
    reason: str = ""


@dataclass(frozen=True)
class PaperPosition:
    base_asset: str = "BTC"
    quantity: Decimal = Decimal("0")
    average_entry_price: Decimal = Decimal("0")


@dataclass(frozen=True)
class PaperAccountState:
    quote_asset: str = "USDT"
    base_asset: str = "BTC"
    quote_balance: Decimal = Decimal("10000")
    position: PaperPosition = field(default_factory=PaperPosition)
    orders: tuple[PaperOrder, ...] = ()
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def base_balance(self) -> Decimal:
        return self.position.quantity
