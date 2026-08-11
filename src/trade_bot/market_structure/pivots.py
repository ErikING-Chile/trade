from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

PivotKind = Literal["high", "low"]


@dataclass(frozen=True)
class Pivot:
    kind: PivotKind
    index: int
    confirmed_index: int
    price: float


def _validate_inputs(highs: list[float], lows: list[float], atr_values: list[float | None]) -> None:
    if not (len(highs) == len(lows) == len(atr_values)):
        msg = "highs, lows, and atr_values must have the same length"
        raise ValueError(msg)
    for high, low in zip(highs, lows, strict=True):
        if high < low:
            msg = "high must be greater than or equal to low"
            raise ValueError(msg)


def _validate_windows(pivot_left: int, pivot_right: int, minimum_atr_distance: float) -> None:
    if pivot_left <= 0 or pivot_right <= 0:
        msg = "pivot_left and pivot_right must be greater than zero"
        raise ValueError(msg)
    if minimum_atr_distance < 0:
        msg = "minimum_atr_distance must be greater than or equal to zero"
        raise ValueError(msg)


def _passes_minimum_distance(
    candidate_price: float,
    atr_value: float | None,
    minimum_atr_distance: float,
    previous_same_kind: Pivot | None,
) -> bool:
    if previous_same_kind is None or atr_value is None:
        return True
    return abs(candidate_price - previous_same_kind.price) >= atr_value * minimum_atr_distance


def _is_pivot_high(highs: list[float], index: int, pivot_left: int, pivot_right: int) -> bool:
    candidate = highs[index]
    left = highs[index - pivot_left : index]
    right = highs[index + 1 : index + pivot_right + 1]
    return candidate > max(left) and candidate > max(right)


def _is_pivot_low(lows: list[float], index: int, pivot_left: int, pivot_right: int) -> bool:
    candidate = lows[index]
    left = lows[index - pivot_left : index]
    right = lows[index + 1 : index + pivot_right + 1]
    return candidate < min(left) and candidate < min(right)


def confirmed_pivots(
    highs: list[float],
    lows: list[float],
    atr_values: list[float | None],
    *,
    pivot_left: int,
    pivot_right: int,
    minimum_atr_distance: float,
) -> list[Pivot]:
    """Return pivots ordered by the bar where they become confirmed."""
    _validate_windows(pivot_left, pivot_right, minimum_atr_distance)
    _validate_inputs(highs, lows, atr_values)

    pivots: list[Pivot] = []
    last_high: Pivot | None = None
    last_low: Pivot | None = None

    for index in range(pivot_left, len(highs) - pivot_right):
        confirmed_index = index + pivot_right
        if _is_pivot_high(highs, index, pivot_left, pivot_right) and _passes_minimum_distance(
            highs[index], atr_values[index], minimum_atr_distance, last_high
        ):
            pivot = Pivot("high", index, confirmed_index, highs[index])
            pivots.append(pivot)
            last_high = pivot

        if _is_pivot_low(lows, index, pivot_left, pivot_right) and _passes_minimum_distance(
            lows[index], atr_values[index], minimum_atr_distance, last_low
        ):
            pivot = Pivot("low", index, confirmed_index, lows[index])
            pivots.append(pivot)
            last_low = pivot

    return sorted(pivots, key=lambda pivot: (pivot.confirmed_index, pivot.kind))


def available_pivots(pivots: list[Pivot], available_index: int) -> list[Pivot]:
    """Return the append-only pivot stream available at a given candle index."""
    return [pivot for pivot in pivots if pivot.confirmed_index <= available_index]
