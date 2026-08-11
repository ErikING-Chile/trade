from __future__ import annotations

from trade_bot.strategy.models import ConditionAudit, TimeframeSnapshot, TrendClassification


def evaluate_long_context(snapshot: TimeframeSnapshot) -> ConditionAudit:
    passed: list[str] = []
    failed: list[str] = []

    checks = (
        (snapshot.timeframe == "4h", "snapshot timeframe is 4h"),
        (snapshot.closed, "4h candle is closed"),
        (snapshot.trend == TrendClassification.BULLISH, "4h trend is bullish"),
        (snapshot.structure.value in {"bullish", "lateral"}, "4h structure is not bearish"),
        (
            snapshot.close > snapshot.ema_mid > snapshot.ema_slow,
            "4h close is above aligned mid/slow EMAs",
        ),
        (
            snapshot.adx >= 23 and snapshot.plus_di > snapshot.minus_di,
            "4h directional force supports longs",
        ),
        (not snapshot.change_of_character, "4h has no bearish change of character"),
        (
            snapshot.wyckoff not in {"possible_distribution", "possible_upthrust"},
            "4h Wyckoff does not block longs",
        ),
    )
    for condition, label in checks:
        (passed if condition else failed).append(label)
    return ConditionAudit(tuple(passed), tuple(failed))
