from __future__ import annotations

from decimal import Decimal

from trade_bot.strategy.models import TimeframeSnapshot


def calculate_swing_atr_stop(snapshot: TimeframeSnapshot, *, atr_buffer: Decimal) -> Decimal:
    if snapshot.atr <= 0:
        msg = "ATR must be greater than zero"
        raise ValueError(msg)
    if atr_buffer < 0:
        msg = "atr_buffer must be greater than or equal to zero"
        raise ValueError(msg)
    reference = snapshot.last_swing_low if snapshot.last_swing_low is not None else snapshot.low
    stop = reference - (snapshot.atr * atr_buffer)
    if stop >= snapshot.close:
        fallback = snapshot.close - snapshot.atr
        if fallback >= snapshot.close:
            msg = "long stop must be below entry"
            raise ValueError(msg)
        return fallback
    return stop


def validate_long_stop(*, entry: Decimal, stop: Decimal) -> None:
    if stop >= entry:
        msg = "long stop must be below entry"
        raise ValueError(msg)
