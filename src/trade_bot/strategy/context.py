from __future__ import annotations

from trade_bot.strategy.models import ConditionAudit, TimeframeSnapshot, TrendClassification


def evaluate_long_context(
    snapshot: TimeframeSnapshot, *, expected_timeframe: str = "4h"
) -> ConditionAudit:
    """Evaluate the macro-context role (TFS-05/D7).

    The expected timeframe is the active mode's context timeframe; every
    condition label carries that timeframe, so audits stay human-readable in
    every mode while the 4h default preserves the pre-selector behavior.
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
            snapshot.trend == TrendClassification.BULLISH,
            f"{expected_timeframe} trend is bullish",
        ),
        (
            snapshot.structure.value in {"bullish", "lateral"},
            f"{expected_timeframe} structure is not bearish",
        ),
        (
            snapshot.close > snapshot.ema_mid > snapshot.ema_slow,
            f"{expected_timeframe} close is above aligned mid/slow EMAs",
        ),
        (
            snapshot.adx >= 23 and snapshot.plus_di > snapshot.minus_di,
            f"{expected_timeframe} directional force supports longs",
        ),
        (
            not snapshot.change_of_character,
            f"{expected_timeframe} has no bearish change of character",
        ),
        (
            snapshot.wyckoff not in {"possible_distribution", "possible_upthrust"},
            f"{expected_timeframe} Wyckoff does not block longs",
        ),
    )
    for condition, label in checks:
        (passed if condition else failed).append(label)
    return ConditionAudit(tuple(passed), tuple(failed))
