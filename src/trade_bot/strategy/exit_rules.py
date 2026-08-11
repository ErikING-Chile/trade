from __future__ import annotations

from decimal import Decimal

from trade_bot.strategy.models import (
    ExitSignal,
    ExitSignalType,
    TimeframeSnapshot,
    TrendClassification,
)


def evaluate_invalidation(snapshot: TimeframeSnapshot, *, stop: Decimal) -> ExitSignal:
    passed: list[str] = []
    failed: list[str] = []
    invalidated = (
        snapshot.close <= stop
        or snapshot.change_of_character
        or snapshot.trend == TrendClassification.BEARISH
    )
    if invalidated:
        passed.append("long invalidation detected")
        return ExitSignal(
            ExitSignalType.FULL_EXIT, "long invalidation", tuple(passed), tuple(failed)
        )
    failed.append("long invalidation not detected")
    return ExitSignal(ExitSignalType.NONE, "no invalidation", tuple(passed), tuple(failed))


def evaluate_momentum_loss(snapshot: TimeframeSnapshot, *, current_stop: Decimal) -> ExitSignal:
    passed: list[str] = []
    failed: list[str] = []
    lost_momentum = (
        snapshot.momentum < snapshot.previous_momentum and snapshot.plus_di <= snapshot.minus_di
    )
    if not lost_momentum:
        failed.append("momentum loss not detected")
        return ExitSignal(ExitSignalType.NONE, "momentum intact", tuple(passed), tuple(failed))
    passed.append("momentum loss detected")
    recommended_stop = (
        snapshot.last_swing_low
        if snapshot.last_swing_low and snapshot.last_swing_low > current_stop
        else current_stop
    )
    signal_type = (
        ExitSignalType.STOP_ADJUSTMENT
        if recommended_stop > current_stop
        else ExitSignalType.WARNING
    )
    return ExitSignal(signal_type, "momentum loss", tuple(passed), tuple(failed), recommended_stop)


def evaluate_full_exit(
    snapshot: TimeframeSnapshot, *, stop: Decimal, target: Decimal
) -> ExitSignal:
    invalidation = evaluate_invalidation(snapshot, stop=stop)
    if invalidation.signal_type == ExitSignalType.FULL_EXIT:
        return invalidation
    if snapshot.close >= target:
        return ExitSignal(ExitSignalType.FULL_EXIT, "target reached", ("target reached",), ())
    if snapshot.close < snapshot.ema_mid and snapshot.momentum < Decimal("0"):
        return ExitSignal(
            ExitSignalType.FULL_EXIT,
            "trend and momentum exit",
            ("close below mid EMA with negative momentum",),
            (),
        )
    return ExitSignal(ExitSignalType.NONE, "no full exit", (), ("full exit conditions not met",))
