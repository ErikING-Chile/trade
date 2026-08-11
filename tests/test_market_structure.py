from __future__ import annotations

from trade_bot.market_structure.dow import analyze_dow_structure, classify_pivots
from trade_bot.market_structure.elliott import analyze_elliott_wave
from trade_bot.market_structure.pivots import Pivot, available_pivots, confirmed_pivots
from trade_bot.market_structure.support_resistance import levels_from_pivots
from trade_bot.market_structure.wyckoff import classify_wyckoff


def test_pivots_confirm_after_right_side_bars_without_mutating_emitted_stream() -> None:
    highs = [1.0, 2.0, 5.0, 2.0, 1.0]
    lows = [0.5, 1.0, 2.0, 1.0, 0.5]
    atr_values: list[float | None] = [1.0 for _ in highs]

    pivots = confirmed_pivots(
        highs,
        lows,
        atr_values,
        pivot_left=2,
        pivot_right=2,
        minimum_atr_distance=0.0,
    )
    before_confirmation = available_pivots(pivots, available_index=3)
    at_confirmation = available_pivots(pivots, available_index=4)

    assert before_confirmation == []
    assert at_confirmation == [Pivot("high", index=2, confirmed_index=4, price=5.0)]
    assert before_confirmation == []


def test_dow_classifies_higher_highs_lows_and_bullish_structure() -> None:
    pivots = [
        Pivot("low", 1, 2, 10.0),
        Pivot("high", 2, 3, 15.0),
        Pivot("low", 3, 4, 12.0),
        Pivot("high", 4, 5, 18.0),
    ]

    structure = analyze_dow_structure(pivots, current_index=5)

    assert [point.label for point in structure.points] == [
        "initial_low",
        "initial_high",
        "HL",
        "HH",
    ]
    assert structure.trend == "bullish"
    assert structure.break_of_structure is True


def test_dow_classifies_bearish_and_lateral_structure() -> None:
    bearish = analyze_dow_structure(
        [
            Pivot("high", 1, 2, 20.0),
            Pivot("low", 2, 3, 14.0),
            Pivot("high", 3, 4, 18.0),
            Pivot("low", 4, 5, 12.0),
        ],
        current_index=5,
    )
    lateral = analyze_dow_structure(
        [
            Pivot("low", 1, 2, 10.0),
            Pivot("high", 2, 3, 15.0),
            Pivot("low", 3, 4, 12.0),
            Pivot("high", 4, 5, 14.0),
        ],
        current_index=5,
    )

    assert bearish.trend == "bearish"
    assert bearish.break_of_structure is True
    assert lateral.trend == "lateral"


def test_dow_detects_change_of_character_from_confirmed_pivots() -> None:
    structure = analyze_dow_structure(
        [
            Pivot("low", 1, 2, 10.0),
            Pivot("high", 2, 3, 15.0),
            Pivot("low", 3, 4, 12.0),
            Pivot("high", 4, 5, 18.0),
            Pivot("low", 5, 6, 9.0),
        ],
        current_index=6,
    )

    assert structure.change_of_character is True


def test_dow_ignores_future_confirmed_pivots_until_available() -> None:
    pivots = [
        Pivot("low", 1, 2, 10.0),
        Pivot("high", 2, 3, 15.0),
        Pivot("low", 3, 4, 12.0),
        Pivot("high", 4, 10, 18.0),
    ]

    before_future_confirmation = analyze_dow_structure(pivots, current_index=9)
    at_future_confirmation = analyze_dow_structure(pivots, current_index=10)

    assert [point.pivot for point in before_future_confirmation.points] == pivots[:3]
    assert before_future_confirmation.trend == "unknown"
    assert before_future_confirmation.break_of_structure is False
    assert [point.pivot for point in at_future_confirmation.points] == pivots
    assert at_future_confirmation.trend == "bullish"
    assert at_future_confirmation.break_of_structure is True


def test_classify_pivots_labels_equal_prices_as_lower_or_non_higher() -> None:
    points = classify_pivots(
        [Pivot("high", 1, 2, 10.0), Pivot("high", 3, 4, 10.0)]
    )

    assert [point.label for point in points] == ["initial_high", "LH"]


def test_support_resistance_levels_are_derived_from_confirmed_pivots() -> None:
    levels = levels_from_pivots(
        [
            Pivot("low", 1, 2, 10.0),
            Pivot("high", 2, 3, 15.0),
            Pivot("low", 4, 5, 10.2),
        ],
        merge_tolerance=0.5,
    )

    assert levels[0].kind == "support"
    assert levels[0].price == 10.1
    assert levels[0].confirmed_index == 5
    assert levels[0].touches == 2
    assert levels[1].kind == "resistance"
    assert levels[1].price == 15.0


def test_wyckoff_possible_spring_requires_following_confirmation() -> None:
    highs = [10.0 for _ in range(20)] + [9.8, 10.4]
    lows = [8.0 for _ in range(20)] + [7.5, 8.7]
    closes = [9.0 for _ in range(20)] + [8.3, 10.2]
    volumes = [100.0 for _ in range(20)] + [180.0, 130.0]

    result = classify_wyckoff(
        highs,
        lows,
        closes,
        volumes,
        minimum_range_bars=20,
        volume_average_length=20,
    )
    unconfirmed = classify_wyckoff(
        highs[:-1],
        lows[:-1],
        closes[:-1],
        volumes[:-1],
        minimum_range_bars=20,
        volume_average_length=20,
    )

    assert result.classification == "possible_spring"
    assert result.confidence > 0
    assert result.reasons
    assert result.variables["event_index"] == 20
    assert unconfirmed.classification == "neutral"


def test_wyckoff_possible_upthrust_requires_following_confirmation() -> None:
    highs = [10.0 for _ in range(20)] + [10.7, 9.4]
    lows = [8.0 for _ in range(20)] + [8.6, 7.9]
    closes = [9.0 for _ in range(20)] + [9.7, 8.2]
    volumes = [100.0 for _ in range(20)] + [180.0, 130.0]

    result = classify_wyckoff(
        highs,
        lows,
        closes,
        volumes,
        minimum_range_bars=20,
        volume_average_length=20,
    )
    unconfirmed = classify_wyckoff(
        highs[:-1],
        lows[:-1],
        closes[:-1],
        volumes[:-1],
        minimum_range_bars=20,
        volume_average_length=20,
    )

    assert result.classification == "possible_upthrust"
    assert result.confidence > 0
    assert result.reasons
    assert result.variables["confirmation_index"] == 21
    assert unconfirmed.classification == "neutral"


def test_wyckoff_neutral_when_no_confirmed_heuristic_exists() -> None:
    result = classify_wyckoff(
        highs=[10.0 for _ in range(22)],
        lows=[8.0 for _ in range(22)],
        closes=[9.0 for _ in range(22)],
        volumes=[100.0 for _ in range(22)],
        minimum_range_bars=20,
        volume_average_length=20,
    )

    assert result.classification == "neutral"
    assert result.reasons == ("no confirmed Wyckoff heuristic detected",)
    assert "range_high" in result.variables


def test_elliott_wave_is_disabled_by_default_and_has_no_decision_authority() -> None:
    result = analyze_elliott_wave([1.0, 2.0, 3.0])
    enabled = analyze_elliott_wave([1.0, 2.0, 3.0, 4.0, 5.0, 6.0], enabled=True)

    assert result.enabled is False
    assert result.waves == ()
    assert result.decision_authority is False
    assert enabled.enabled is True
    assert enabled.waves == (2.0, 3.0, 4.0, 5.0, 6.0)
    assert enabled.decision_authority is False
