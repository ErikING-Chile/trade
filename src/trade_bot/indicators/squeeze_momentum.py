from __future__ import annotations

from dataclasses import dataclass
from math import sqrt
from typing import Literal

from trade_bot.indicators.atr import true_range
from trade_bot.indicators.moving_averages import sma

MomentumClassification = Literal[
    "positive_increasing",
    "positive_decreasing",
    "negative_increasing",
    "negative_decreasing",
    "flat",
    "unknown",
]


@dataclass(frozen=True)
class SqueezeMomentumResult:
    bb_upper: list[float | None]
    bb_middle: list[float | None]
    bb_lower: list[float | None]
    kc_upper: list[float | None]
    kc_middle: list[float | None]
    kc_lower: list[float | None]
    squeeze_active: list[bool | None]
    squeeze_released: list[bool]
    momentum: list[float | None]
    classification: list[MomentumClassification]


def _validate_period(period: int, name: str) -> None:
    if period <= 0:
        msg = f"{name} must be greater than zero"
        raise ValueError(msg)


def _validate_multiplier(multiplier: float, name: str) -> None:
    if multiplier <= 0:
        msg = f"{name} must be greater than zero"
        raise ValueError(msg)


def _validate_ohlc(highs: list[float], lows: list[float], closes: list[float]) -> None:
    if not (len(highs) == len(lows) == len(closes)):
        msg = "highs, lows, and closes must have the same length"
        raise ValueError(msg)
    for high, low in zip(highs, lows, strict=True):
        if high < low:
            msg = "high must be greater than or equal to low"
            raise ValueError(msg)


def bollinger_bands(
    closes: list[float], length: int, multiplier: float
) -> tuple[list[float | None], list[float | None], list[float | None]]:
    _validate_period(length, "length")
    _validate_multiplier(multiplier, "multiplier")
    middle = sma(closes, length)
    upper: list[float | None] = []
    lower: list[float | None] = []

    for index, basis in enumerate(middle):
        if basis is None:
            upper.append(None)
            lower.append(None)
            continue
        window = closes[index - length + 1 : index + 1]
        variance = sum((value - basis) ** 2 for value in window) / length
        deviation = sqrt(variance)
        upper.append(basis + (multiplier * deviation))
        lower.append(basis - (multiplier * deviation))

    return upper, middle, lower


def keltner_channels(
    highs: list[float],
    lows: list[float],
    closes: list[float],
    length: int,
    multiplier: float,
    use_true_range: bool,
) -> tuple[list[float | None], list[float | None], list[float | None]]:
    _validate_period(length, "length")
    _validate_multiplier(multiplier, "multiplier")
    _validate_ohlc(highs, lows, closes)
    middle = sma(closes, length)
    ranges = (
        true_range(highs, lows, closes)
        if use_true_range
        else [high - low for high, low in zip(highs, lows, strict=True)]
    )
    range_average = sma(ranges, length)
    upper: list[float | None] = []
    lower: list[float | None] = []

    for basis, average_range in zip(middle, range_average, strict=True):
        if basis is None or average_range is None:
            upper.append(None)
            lower.append(None)
        else:
            upper.append(basis + (multiplier * average_range))
            lower.append(basis - (multiplier * average_range))

    return upper, middle, lower


def squeeze_momentum(
    highs: list[float],
    lows: list[float],
    closes: list[float],
    bb_length: int,
    bb_multiplier: float,
    kc_length: int,
    kc_multiplier: float,
    use_true_range: bool,
) -> SqueezeMomentumResult:
    _validate_ohlc(highs, lows, closes)

    bb_upper, bb_middle, bb_lower = bollinger_bands(closes, bb_length, bb_multiplier)
    kc_upper, kc_middle, kc_lower = keltner_channels(
        highs, lows, closes, kc_length, kc_multiplier, use_true_range
    )
    active = _squeeze_active(bb_upper, bb_lower, kc_upper, kc_lower)
    released = _squeeze_released(active)
    momentum = _momentum(highs, lows, closes, kc_length)
    classifications = classify_momentum_series(momentum)

    return SqueezeMomentumResult(
        bb_upper=bb_upper,
        bb_middle=bb_middle,
        bb_lower=bb_lower,
        kc_upper=kc_upper,
        kc_middle=kc_middle,
        kc_lower=kc_lower,
        squeeze_active=active,
        squeeze_released=released,
        momentum=momentum,
        classification=classifications,
    )


def _squeeze_active(
    bb_upper: list[float | None],
    bb_lower: list[float | None],
    kc_upper: list[float | None],
    kc_lower: list[float | None],
) -> list[bool | None]:
    active: list[bool | None] = []
    for upper_bb, lower_bb, upper_kc, lower_kc in zip(
        bb_upper, bb_lower, kc_upper, kc_lower, strict=True
    ):
        if upper_bb is None or lower_bb is None or upper_kc is None or lower_kc is None:
            active.append(None)
        else:
            active.append(lower_bb > lower_kc and upper_bb < upper_kc)
    return active


def _squeeze_released(active: list[bool | None]) -> list[bool]:
    released = [False]
    for previous, current in zip(active, active[1:], strict=False):
        released.append(previous is True and current is False)
    return released


def _momentum(
    highs: list[float], lows: list[float], closes: list[float], length: int
) -> list[float | None]:
    _validate_period(length, "length")
    values: list[float | None] = []
    for index, close in enumerate(closes):
        if index + 1 < length:
            values.append(None)
            continue
        highest = max(highs[index - length + 1 : index + 1])
        lowest = min(lows[index - length + 1 : index + 1])
        midpoint = (highest + lowest) / 2.0
        values.append(close - midpoint)
    return values


def classify_momentum_series(momentum: list[float | None]) -> list[MomentumClassification]:
    classifications: list[MomentumClassification] = []
    for index, current in enumerate(momentum):
        previous = momentum[index - 1] if index > 0 else None
        classifications.append(classify_momentum(current, previous))
    return classifications


def classify_momentum(
    current: float | None, previous: float | None
) -> MomentumClassification:
    if current is None or previous is None:
        return "unknown"
    if current == 0 and previous == 0:
        return "flat"
    if current >= 0 and current >= previous:
        return "positive_increasing"
    if current >= 0 and current < previous:
        return "positive_decreasing"
    if current < 0 and current >= previous:
        return "negative_increasing"
    return "negative_decreasing"
