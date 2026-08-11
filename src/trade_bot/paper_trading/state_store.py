from __future__ import annotations

import json
import os
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from trade_bot.paper_trading.models import (
    OrderSide,
    OrderStatus,
    OrderType,
    PaperAccountState,
    PaperFill,
    PaperOrder,
    PaperPosition,
)


def _decimal_to_text(value: Decimal) -> str:
    return format(value, "f")


def _datetime_to_text(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def account_state_to_dict(state: PaperAccountState) -> dict[str, Any]:
    return {
        "quote_asset": state.quote_asset,
        "base_asset": state.base_asset,
        "quote_balance": _decimal_to_text(state.quote_balance),
        "position": {
            "base_asset": state.position.base_asset,
            "quantity": _decimal_to_text(state.position.quantity),
            "average_entry_price": _decimal_to_text(state.position.average_entry_price),
        },
        "orders": [order_to_dict(order) for order in state.orders],
        "updated_at": _datetime_to_text(state.updated_at),
    }


def order_to_dict(order: PaperOrder) -> dict[str, Any]:
    return {
        "order_id": order.order_id,
        "side": order.side.value,
        "order_type": order.order_type.value,
        "status": order.status.value,
        "quantity": _decimal_to_text(order.quantity),
        "requested_price": _decimal_to_text(order.requested_price),
        "created_at": _datetime_to_text(order.created_at),
        "client_order_id": order.client_order_id,
        "fill": fill_to_dict(order.fill) if order.fill else None,
        "reason": order.reason,
    }


def fill_to_dict(fill: PaperFill) -> dict[str, Any]:
    return {
        "fill_id": fill.fill_id,
        "order_id": fill.order_id,
        "side": fill.side.value,
        "price": _decimal_to_text(fill.price),
        "quantity": _decimal_to_text(fill.quantity),
        "gross_value": _decimal_to_text(fill.gross_value),
        "fee": _decimal_to_text(fill.fee),
        "fee_asset": fill.fee_asset,
        "created_at": _datetime_to_text(fill.created_at),
    }


def account_state_from_dict(payload: dict[str, Any]) -> PaperAccountState:
    position_payload = payload["position"]
    return PaperAccountState(
        quote_asset=str(payload["quote_asset"]),
        base_asset=str(payload["base_asset"]),
        quote_balance=Decimal(str(payload["quote_balance"])),
        position=PaperPosition(
            base_asset=str(position_payload["base_asset"]),
            quantity=Decimal(str(position_payload["quantity"])),
            average_entry_price=Decimal(str(position_payload["average_entry_price"])),
        ),
        orders=tuple(order_from_dict(order) for order in payload["orders"]),
        updated_at=datetime.fromisoformat(str(payload["updated_at"])),
    )


def order_from_dict(payload: dict[str, Any]) -> PaperOrder:
    fill_payload = payload.get("fill")
    return PaperOrder(
        order_id=str(payload["order_id"]),
        side=OrderSide(str(payload["side"])),
        order_type=OrderType(str(payload["order_type"])),
        status=OrderStatus(str(payload["status"])),
        quantity=Decimal(str(payload["quantity"])),
        requested_price=Decimal(str(payload["requested_price"])),
        created_at=datetime.fromisoformat(str(payload["created_at"])),
        client_order_id=payload.get("client_order_id"),
        fill=fill_from_dict(fill_payload) if fill_payload else None,
        reason=str(payload.get("reason", "")),
    )


def fill_from_dict(payload: dict[str, Any]) -> PaperFill:
    return PaperFill(
        fill_id=str(payload["fill_id"]),
        order_id=str(payload["order_id"]),
        side=OrderSide(str(payload["side"])),
        price=Decimal(str(payload["price"])),
        quantity=Decimal(str(payload["quantity"])),
        gross_value=Decimal(str(payload["gross_value"])),
        fee=Decimal(str(payload["fee"])),
        fee_asset=str(payload["fee_asset"]),
        created_at=datetime.fromisoformat(str(payload["created_at"])),
    )


class JsonPaperStateStore:
    def __init__(self, path: Path | str, initial_state: PaperAccountState) -> None:
        self.path = Path(path)
        self.initial_state = initial_state

    def load(self) -> PaperAccountState:
        if not self.path.exists():
            return self.initial_state
        with self.path.open("r", encoding="utf-8") as state_file:
            payload = json.load(state_file)
        return account_state_from_dict(payload)

    def save(self, state: PaperAccountState) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = account_state_to_dict(state)
        with NamedTemporaryFile(
            "w", encoding="utf-8", dir=self.path.parent, delete=False, newline="\n"
        ) as temp_file:
            json.dump(payload, temp_file, indent=2, sort_keys=True)
            temp_file.write("\n")
            temp_path = Path(temp_file.name)
        os.replace(temp_path, self.path)

    def reset(self) -> PaperAccountState:
        state = replace(self.initial_state, updated_at=datetime.now(UTC))
        self.save(state)
        return state
