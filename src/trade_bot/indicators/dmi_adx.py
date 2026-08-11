from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from trade_bot.indicators.atr import true_range


@dataclass(frozen=True)
class DmiAdxResult:
    plus_di: list[float | None]
    minus_di: list[float | None]
    dx: list[float | None]
    adx: list[float | None]


ForceClassification = Literal["bullish_force", "bearish_force", "neutral"]


def _validate_period(period: int, name: str) -> None:
    if period <= 0:
        msg = f"{name} must be greater than zero"
        raise ValueError(msg)


def _wilder_sum(values: list[float], period: int) -> list[float | None]:
    if len(values) < period:
        return [None for _ in values]

    smoothed: list[float | None] = [None for _ in range(period - 1)]
    previous = sum(values[:period])
    smoothed.append(previous)
    for value in values[period:]:
        previous = previous - (previous / period) + value
        smoothed.append(previous)
    return smoothed


def dmi_adx(
    highs: list[float],
    lows: list[float],
    closes: list[float],
    di_length: int,
    adx_smoothing: int,
) -> DmiAdxResult:
    """Return DMI/ADX series using Wilder smoothing."""
    _validate_period(di_length, "di_length")
    _validate_period(adx_smoothing, "adx_smoothing")
    if not (len(highs) == len(lows) == len(closes)):
        msg = "highs, lows, and closes must have the same length"
        raise ValueError(msg)

    plus_dm = [0.0]
    minus_dm = [0.0]
    for index in range(1, len(highs)):
        up_move = highs[index] - highs[index - 1]
        down_move = lows[index - 1] - lows[index]
        plus_dm.append(up_move if up_move > down_move and up_move > 0 else 0.0)
        minus_dm.append(down_move if down_move > up_move and down_move > 0 else 0.0)

    tr_sum = _wilder_sum(true_range(highs, lows, closes), di_length)
    plus_sum = _wilder_sum(plus_dm, di_length)
    minus_sum = _wilder_sum(minus_dm, di_length)

    plus_di: list[float | None] = []
    minus_di: list[float | None] = []
    dx: list[float | None] = []
    for tr_value, plus_value, minus_value in zip(tr_sum, plus_sum, minus_sum, strict=True):
        if tr_value is None or plus_value is None or minus_value is None or tr_value == 0:
            plus_di.append(None)
            minus_di.append(None)
            dx.append(None)
            continue

        current_plus = 100.0 * (plus_value / tr_value)
        current_minus = 100.0 * (minus_value / tr_value)
        plus_di.append(current_plus)
        minus_di.append(current_minus)
        di_sum = current_plus + current_minus
        dx.append(0.0 if di_sum == 0 else 100.0 * abs(current_plus - current_minus) / di_sum)

    adx = _adx_from_dx(dx, adx_smoothing)
    return DmiAdxResult(plus_di=plus_di, minus_di=minus_di, dx=dx, adx=adx)


def _adx_from_dx(dx: list[float | None], period: int) -> list[float | None]:
    adx: list[float | None] = [None for _ in dx]
    valid_values: list[float] = []
    previous: float | None = None

    for index, value in enumerate(dx):
        if value is None:
            continue
        valid_values.append(value)
        if len(valid_values) < period:
            continue
        if previous is None:
            previous = sum(valid_values[-period:]) / period
        else:
            previous = ((previous * (period - 1)) + value) / period
        adx[index] = previous

    return adx


def adx_slope(adx: list[float | None], lookback: int) -> list[float | None]:
    _validate_period(lookback, "lookback")
    values: list[float | None] = []
    for index, current in enumerate(adx):
        previous_index = index - lookback
        if previous_index < 0 or current is None or adx[previous_index] is None:
            values.append(None)
        else:
            previous = adx[previous_index]
            assert previous is not None
            values.append((current - previous) / lookback)
    return values


def crossed_key_level(adx: list[float | None], key_level: float, index: int) -> bool:
    if index <= 0 or index >= len(adx):
        return False
    previous = adx[index - 1]
    current = adx[index]
    return previous is not None and current is not None and previous < key_level <= current


def classify_force(
    plus_di: float | None,
    minus_di: float | None,
    adx: float | None,
    key_level: float,
) -> ForceClassification:
    if plus_di is None or minus_di is None or adx is None or adx < key_level:
        return "neutral"
    if plus_di > minus_di:
        return "bullish_force"
    if minus_di > plus_di:
        return "bearish_force"
    return "neutral"
