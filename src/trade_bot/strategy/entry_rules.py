from __future__ import annotations

from decimal import Decimal

from trade_bot.strategy.models import (
    ConditionAudit,
    Signal,
    SignalRejection,
    SignalType,
    TimeframeSnapshot,
)


def evaluate_long_setup(
    snapshot: TimeframeSnapshot, *, expected_timeframe: str = "1h"
) -> ConditionAudit:
    """Evaluate the setup role (TFS-05/D7).

    The expected timeframe is the active mode's setup timeframe; every
    condition label carries that timeframe, so audits stay human-readable in
    every mode while the 1h default preserves the pre-selector behavior.
    """
    passed: list[str] = []
    failed: list[str] = []
    checks = (
        (
            snapshot.timeframe == expected_timeframe,
            f"snapshot timeframe is {expected_timeframe}",
        ),
        (snapshot.closed, f"{expected_timeframe} candle is closed"),
        (
            snapshot.structure.value in {"bullish", "lateral"},
            f"{expected_timeframe} structure allows long setup",
        ),
        (snapshot.close > snapshot.ema_slow, f"{expected_timeframe} close is above slow EMA"),
        (
            snapshot.adx >= 20 and snapshot.plus_di > snapshot.minus_di,
            f"{expected_timeframe} directional force supports long setup",
        ),
        (
            snapshot.momentum_rising or snapshot.squeeze_released,
            f"{expected_timeframe} momentum is improving",
        ),
        (snapshot.atr > 0, f"{expected_timeframe} ATR is available"),
    )
    for condition, label in checks:
        (passed if condition else failed).append(label)
    return ConditionAudit(tuple(passed), tuple(failed))


def evaluate_pullback_trigger(
    snapshot: TimeframeSnapshot, *, stop: Decimal, minimum_risk_reward: Decimal = Decimal("1.8")
) -> Signal | SignalRejection:
    passed: list[str] = []
    failed: list[str] = []
    near_support = snapshot.nearest_support is not None and snapshot.low <= snapshot.nearest_support
    touched_fast_ema = snapshot.low <= snapshot.ema_fast <= snapshot.close
    trigger = near_support or touched_fast_ema
    checks = (
        (snapshot.closed, "pullback candle is closed"),
        (trigger, "pullback touched support or fast EMA and closed above it"),
        (snapshot.close > snapshot.ema_fast, "pullback recovered above fast EMA"),
        (snapshot.momentum_rising, "pullback momentum is rising"),
        (stop < snapshot.close, "pullback stop is below entry"),
    )
    for condition, label in checks:
        (passed if condition else failed).append(label)
    if failed:
        return SignalRejection("pullback trigger rejected", tuple(passed), tuple(failed))
    risk = snapshot.close - stop
    target = snapshot.close + (risk * minimum_risk_reward)
    return Signal(
        SignalType.LONG_PULLBACK,
        snapshot.timeframe,
        snapshot.close,
        stop,
        target,
        tuple(passed),
        (),
    )


def evaluate_breakout_trigger(
    snapshot: TimeframeSnapshot, *, stop: Decimal, minimum_risk_reward: Decimal = Decimal("1.8")
) -> Signal | SignalRejection:
    passed: list[str] = []
    failed: list[str] = []
    breaks_resistance = (
        snapshot.nearest_resistance is not None and snapshot.close > snapshot.nearest_resistance
    )
    checks = (
        (snapshot.closed, "breakout candle is closed"),
        (breaks_resistance, "breakout closed above nearest resistance"),
        (snapshot.break_of_structure, "breakout has bullish break of structure"),
        (snapshot.momentum_rising or snapshot.squeeze_released, "breakout momentum confirms"),
        (stop < snapshot.close, "breakout stop is below entry"),
    )
    for condition, label in checks:
        (passed if condition else failed).append(label)
    if failed:
        return SignalRejection("breakout trigger rejected", tuple(passed), tuple(failed))
    risk = snapshot.close - stop
    target = snapshot.close + (risk * minimum_risk_reward)
    return Signal(
        SignalType.LONG_BREAKOUT,
        snapshot.timeframe,
        snapshot.close,
        stop,
        target,
        tuple(passed),
        (),
    )


def evaluate_long_entry(
    snapshot: TimeframeSnapshot, *, stop: Decimal, minimum_risk_reward: Decimal = Decimal("1.8")
) -> Signal | SignalRejection:
    pullback = evaluate_pullback_trigger(
        snapshot, stop=stop, minimum_risk_reward=minimum_risk_reward
    )
    if isinstance(pullback, Signal):
        return pullback
    breakout = evaluate_breakout_trigger(
        snapshot, stop=stop, minimum_risk_reward=minimum_risk_reward
    )
    if isinstance(breakout, Signal):
        return breakout
    return SignalRejection(
        "no long trigger passed",
        pullback.conditions_passed + breakout.conditions_passed,
        pullback.conditions_failed + breakout.conditions_failed,
    )
