from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

WyckoffClassification = Literal[
    "possible_accumulation",
    "possible_distribution",
    "possible_spring",
    "possible_upthrust",
    "neutral",
]


@dataclass(frozen=True)
class WyckoffResult:
    classification: WyckoffClassification
    confidence: int
    reasons: tuple[str, ...]
    variables: dict[str, float | int | bool]


def _validate_ohlcv(
    highs: list[float], lows: list[float], closes: list[float], volumes: list[float]
) -> None:
    if not (len(highs) == len(lows) == len(closes) == len(volumes)):
        msg = "highs, lows, closes, and volumes must have the same length"
        raise ValueError(msg)
    for high, low in zip(highs, lows, strict=True):
        if high < low:
            msg = "high must be greater than or equal to low"
            raise ValueError(msg)


def classify_wyckoff(
    highs: list[float],
    lows: list[float],
    closes: list[float],
    volumes: list[float],
    *,
    enabled: bool = True,
    minimum_range_bars: int = 20,
    volume_average_length: int = 20,
    distribution_block_threshold: int = 75,
) -> WyckoffResult:
    """Return a conservative Wyckoff-style heuristic with no trading authority."""
    if minimum_range_bars <= 0 or volume_average_length <= 0:
        msg = "Wyckoff lengths must be greater than zero"
        raise ValueError(msg)
    if not 0 <= distribution_block_threshold <= 100:
        msg = "distribution_block_threshold must be between 0 and 100"
        raise ValueError(msg)
    _validate_ohlcv(highs, lows, closes, volumes)

    if not enabled or len(closes) < minimum_range_bars + 2:
        return WyckoffResult("neutral", 0, ("insufficient data or disabled",), {})

    event_index = len(closes) - 2
    confirmation_index = len(closes) - 1
    range_start = max(0, event_index - minimum_range_bars)
    range_high = max(highs[range_start:event_index])
    range_low = min(lows[range_start:event_index])
    range_size = range_high - range_low
    average_volume = sum(volumes[-volume_average_length:]) / min(
        volume_average_length, len(volumes)
    )
    event_volume_ratio = volumes[event_index] / average_volume if average_volume > 0 else 0.0
    close_position = (
        ((closes[event_index] - range_low) / range_size) * 100 if range_size > 0 else 50.0
    )
    variables: dict[str, float | int | bool] = {
        "event_index": event_index,
        "confirmation_index": confirmation_index,
        "range_high": range_high,
        "range_low": range_low,
        "range_size": range_size,
        "average_volume": average_volume,
        "event_volume_ratio": event_volume_ratio,
        "close_position": close_position,
        "distribution_block_threshold": distribution_block_threshold,
    }

    spring = lows[event_index] < range_low and closes[event_index] > range_low
    spring_confirmed = spring and closes[confirmation_index] > highs[event_index]
    if spring_confirmed:
        return WyckoffResult(
            "possible_spring",
            min(100, 55 + int(event_volume_ratio * 15)),
            (
                "price briefly traded below the prior range low",
                "event candle closed back inside the range",
                "following candle confirmed above the event high",
            ),
            variables,
        )

    upthrust = highs[event_index] > range_high and closes[event_index] < range_high
    upthrust_confirmed = upthrust and closes[confirmation_index] < lows[event_index]
    if upthrust_confirmed:
        return WyckoffResult(
            "possible_upthrust",
            min(100, 55 + int(event_volume_ratio * 15)),
            (
                "price briefly traded above the prior range high",
                "event candle closed back inside the range",
                "following candle confirmed below the event low",
            ),
            variables,
        )

    if close_position <= 25 and event_volume_ratio >= 1.0:
        return WyckoffResult(
            "possible_accumulation",
            45,
            ("price is holding in the lower quartile of the observed range",),
            variables,
        )

    if close_position >= distribution_block_threshold and event_volume_ratio >= 1.0:
        return WyckoffResult(
            "possible_distribution",
            45,
            ("price is holding near the upper part of the observed range",),
            variables,
        )

    return WyckoffResult("neutral", 10, ("no confirmed Wyckoff heuristic detected",), variables)
