from __future__ import annotations

from typing import Literal

AverageType = Literal["SMA", "EMA"]
CrossDirection = Literal["bullish", "bearish"]


def _validate_period(period: int) -> None:
    if period <= 0:
        msg = "period must be greater than zero"
        raise ValueError(msg)


def sma(values: list[float], period: int) -> list[float | None]:
    """Return a simple moving average aligned to the input values."""
    _validate_period(period)
    averages: list[float | None] = []
    window_sum = 0.0

    for index, value in enumerate(values):
        window_sum += value
        if index >= period:
            window_sum -= values[index - period]
        if index + 1 < period:
            averages.append(None)
        else:
            averages.append(window_sum / period)

    return averages


def ema(values: list[float], period: int) -> list[float | None]:
    """Return an exponential moving average using the first full SMA as the seed."""
    _validate_period(period)
    if len(values) < period:
        return [None for _ in values]

    averages: list[float | None] = [None for _ in range(period - 1)]
    multiplier = 2.0 / (period + 1)
    previous = sum(values[:period]) / period
    averages.append(previous)

    for value in values[period:]:
        previous = (value - previous) * multiplier + previous
        averages.append(previous)

    return averages


def moving_average(
    values: list[float], period: int, average_type: AverageType
) -> list[float | None]:
    if average_type == "SMA":
        return sma(values, period)
    if average_type == "EMA":
        return ema(values, period)


def slope(values: list[float | None], lookback: int) -> list[float | None]:
    _validate_period(lookback)
    slopes: list[float | None] = []

    for index, current in enumerate(values):
        previous_index = index - lookback
        if previous_index < 0 or current is None or values[previous_index] is None:
            slopes.append(None)
        else:
            previous = values[previous_index]
            assert previous is not None
            slopes.append((current - previous) / lookback)

    return slopes


def percent_distance(values: list[float], baseline: list[float | None]) -> list[float | None]:
    if len(values) != len(baseline):
        msg = "values and baseline must have the same length"
        raise ValueError(msg)

    distances: list[float | None] = []
    for value, base in zip(values, baseline, strict=True):
        if base is None or base == 0:
            distances.append(None)
        else:
            distances.append(((value - base) / base) * 100.0)
    return distances


def recent_cross_count(
    fast: list[float | None],
    slow: list[float | None],
    lookback: int,
    direction: CrossDirection | None = None,
) -> int:
    _validate_period(lookback)
    if len(fast) != len(slow):
        msg = "fast and slow series must have the same length"
        raise ValueError(msg)

    start = max(1, len(fast) - lookback)
    count = 0
    for index in range(start, len(fast)):
        previous_fast = fast[index - 1]
        previous_slow = slow[index - 1]
        current_fast = fast[index]
        current_slow = slow[index]
        if (
            previous_fast is None
            or previous_slow is None
            or current_fast is None
            or current_slow is None
        ):
            continue

        bullish = previous_fast <= previous_slow and current_fast > current_slow
        bearish = previous_fast >= previous_slow and current_fast < current_slow
        if direction is None and (bullish or bearish):
            count += 1
        elif direction == "bullish" and bullish:
            count += 1
        elif direction == "bearish" and bearish:
            count += 1

    return count


def classify_relation(
    fast: float | None, slow: float | None
) -> Literal["above", "below", "equal", "unknown"]:
    if fast is None or slow is None:
        return "unknown"
    if fast > slow:
        return "above"
    if fast < slow:
        return "below"
    return "equal"
