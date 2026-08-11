from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal


@dataclass(frozen=True)
class ExchangeFilters:
    step_size: Decimal
    min_qty: Decimal
    max_qty: Decimal
    min_notional: Decimal


@dataclass(frozen=True)
class PositionSizeResult:
    accepted: bool
    quantity: Decimal
    notional: Decimal
    risk_amount: Decimal
    reason: str


def _round_down_to_step(quantity: Decimal, step_size: Decimal) -> Decimal:
    if step_size <= 0:
        msg = "step_size must be greater than zero"
        raise ValueError(msg)
    return (quantity / step_size).to_integral_value(rounding=ROUND_DOWN) * step_size


def calculate_position_size(
    *,
    equity: Decimal,
    risk_per_trade: Decimal,
    entry: Decimal,
    stop: Decimal,
    filters: ExchangeFilters,
) -> PositionSizeResult:
    if equity <= 0 or risk_per_trade <= 0:
        raise ValueError("equity and risk_per_trade must be greater than zero")
    if stop >= entry:
        raise ValueError("long stop must be below entry")
    risk_per_unit = abs(entry - stop)
    risk_amount = equity * risk_per_trade
    raw_quantity = risk_amount / risk_per_unit
    quantity = _round_down_to_step(raw_quantity, filters.step_size)
    notional = quantity * entry
    if quantity < filters.min_qty:
        return PositionSizeResult(False, quantity, notional, risk_amount, "quantity below min_qty")
    if quantity > filters.max_qty:
        return PositionSizeResult(False, quantity, notional, risk_amount, "quantity above max_qty")
    if notional < filters.min_notional:
        return PositionSizeResult(
            False, quantity, notional, risk_amount, "notional below min_notional"
        )
    return PositionSizeResult(True, quantity, notional, risk_amount, "accepted")
