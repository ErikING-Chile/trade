from __future__ import annotations


def _validate_ohlc(highs: list[float], lows: list[float], closes: list[float]) -> None:
    if not (len(highs) == len(lows) == len(closes)):
        msg = "highs, lows, and closes must have the same length"
        raise ValueError(msg)


def true_range(highs: list[float], lows: list[float], closes: list[float]) -> list[float]:
    """Return true range values using only the current candle and previous close."""
    _validate_ohlc(highs, lows, closes)
    ranges: list[float] = []

    for index, (high, low) in enumerate(zip(highs, lows, strict=True)):
        if high < low:
            msg = "high must be greater than or equal to low"
            raise ValueError(msg)
        if index == 0:
            ranges.append(high - low)
            continue

        previous_close = closes[index - 1]
        ranges.append(max(high - low, abs(high - previous_close), abs(low - previous_close)))

    return ranges


def atr(
    highs: list[float], lows: list[float], closes: list[float], period: int
) -> list[float | None]:
    """Return Wilder's ATR aligned to the input candles."""
    if period <= 0:
        msg = "period must be greater than zero"
        raise ValueError(msg)

    ranges = true_range(highs, lows, closes)
    if len(ranges) < period:
        return [None for _ in ranges]

    values: list[float | None] = [None for _ in range(period - 1)]
    previous = sum(ranges[:period]) / period
    values.append(previous)

    for range_value in ranges[period:]:
        previous = ((previous * (period - 1)) + range_value) / period
        values.append(previous)

    return values
