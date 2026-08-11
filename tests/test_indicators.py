from __future__ import annotations

import pytest

from trade_bot.indicators.atr import atr, true_range
from trade_bot.indicators.dmi_adx import adx_slope, classify_force, crossed_key_level, dmi_adx
from trade_bot.indicators.moving_averages import (
    classify_relation,
    ema,
    moving_average,
    percent_distance,
    recent_cross_count,
    slope,
    sma,
)
from trade_bot.indicators.squeeze_momentum import (
    bollinger_bands,
    classify_momentum,
    keltner_channels,
    squeeze_momentum,
)


def test_sma_known_values() -> None:
    assert sma([1.0, 2.0, 3.0, 4.0, 5.0], 3) == [None, None, 2.0, 3.0, 4.0]


def test_ema_known_values() -> None:
    assert ema([1.0, 2.0, 3.0, 4.0, 5.0], 3) == [None, None, 2.0, 3.0, 4.0]


def test_moving_average_dispatches_supported_average_types() -> None:
    values = [1.0, 2.0, 3.0, 4.0]

    assert moving_average(values, 2, "SMA") == [None, 1.5, 2.5, 3.5]
    assert moving_average(values, 2, "EMA") == [None, 1.5, 2.5, 3.5]


def test_slope_aligns_to_lookback_and_preserves_unknown_values() -> None:
    assert slope([None, 2.0, 4.0, 7.0], lookback=2) == [None, None, None, 2.5]


def test_percent_distance_handles_unknown_and_zero_baselines() -> None:
    assert percent_distance([110.0, 90.0, 5.0], [100.0, None, 0.0]) == [10.0, None, None]


def test_percent_distance_rejects_length_mismatch() -> None:
    with pytest.raises(ValueError, match="same length"):
        percent_distance([1.0], [1.0, 2.0])


def test_classify_relation_covers_above_below_equal_and_unknown() -> None:
    assert classify_relation(2.0, 1.0) == "above"
    assert classify_relation(1.0, 2.0) == "below"
    assert classify_relation(2.0, 2.0) == "equal"
    assert classify_relation(None, 2.0) == "unknown"


def test_recent_cross_count_counts_only_completed_crosses() -> None:
    fast = [None, 1.0, 3.0, 2.0, 4.0]
    slow = [None, 2.0, 2.0, 3.0, 3.0]

    assert recent_cross_count(fast, slow, lookback=4) == 3
    assert recent_cross_count(fast, slow, lookback=4, direction="bullish") == 2
    assert recent_cross_count(fast, slow, lookback=4, direction="bearish") == 1


def test_atr_known_values() -> None:
    highs = [10.0, 12.0, 13.0, 15.0]
    lows = [9.0, 10.0, 11.0, 14.0]
    closes = [9.5, 11.0, 12.0, 14.5]

    assert true_range(highs, lows, closes) == [1.0, 2.5, 2.0, 3.0]
    assert atr(highs, lows, closes, period=3) == [
        None,
        None,
        pytest.approx(1.833333),
        pytest.approx(2.222222),
    ]


def test_dmi_adx_bullish_and_bearish_force_conditions() -> None:
    bullish = dmi_adx(
        highs=[10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0],
        lows=[9.0, 9.5, 10.0, 10.5, 11.0, 11.5, 12.0],
        closes=[9.5, 10.5, 11.5, 12.5, 13.5, 14.5, 15.5],
        di_length=3,
        adx_smoothing=3,
    )
    bearish = dmi_adx(
        highs=[16.0, 15.0, 14.0, 13.0, 12.0, 11.0, 10.0],
        lows=[12.0, 11.5, 11.0, 10.5, 10.0, 9.5, 9.0],
        closes=[15.5, 14.5, 13.5, 12.5, 11.5, 10.5, 9.5],
        di_length=3,
        adx_smoothing=3,
    )

    assert bullish.plus_di[-1] is not None
    assert bullish.minus_di[-1] is not None
    assert bullish.adx[-1] is not None
    assert bullish.plus_di[-1] > bullish.minus_di[-1]
    assert (
        classify_force(bullish.plus_di[-1], bullish.minus_di[-1], bullish.adx[-1], 23.0)
        == "bullish_force"
    )

    assert bearish.plus_di[-1] is not None
    assert bearish.minus_di[-1] is not None
    assert bearish.adx[-1] is not None
    assert bearish.minus_di[-1] > bearish.plus_di[-1]
    assert (
        classify_force(bearish.plus_di[-1], bearish.minus_di[-1], bearish.adx[-1], 23.0)
        == "bearish_force"
    )


def test_adx_slope_aligns_to_lookback_and_preserves_unknown_values() -> None:
    assert adx_slope([None, 20.0, 25.0, 31.0], lookback=2) == [None, None, None, 5.5]


def test_crossed_key_level_only_reports_upward_cross_at_valid_index() -> None:
    adx = [None, 22.0, 23.0, 24.0]

    assert crossed_key_level(adx, key_level=23.0, index=2) is True
    assert crossed_key_level(adx, key_level=23.0, index=0) is False
    assert crossed_key_level(adx, key_level=23.0, index=3) is False
    assert crossed_key_level(adx, key_level=23.0, index=4) is False


def test_bollinger_bands_known_values() -> None:
    upper, middle, lower = bollinger_bands([1.0, 2.0, 3.0], length=3, multiplier=2.0)

    assert upper == [None, None, pytest.approx(3.632993)]
    assert middle == [None, None, 2.0]
    assert lower == [None, None, pytest.approx(0.367007)]


def test_bollinger_bands_rejects_non_positive_multiplier() -> None:
    with pytest.raises(ValueError, match="multiplier must be greater than zero"):
        bollinger_bands([1.0, 2.0, 3.0], length=3, multiplier=0.0)


def test_keltner_channels_known_values_without_true_range() -> None:
    upper, middle, lower = keltner_channels(
        highs=[3.0, 5.0, 7.0],
        lows=[1.0, 3.0, 5.0],
        closes=[2.0, 4.0, 6.0],
        length=2,
        multiplier=1.5,
        use_true_range=False,
    )

    assert upper == [None, 6.0, 8.0]
    assert middle == [None, 3.0, 5.0]
    assert lower == [None, 0.0, 2.0]


def test_keltner_channels_rejects_non_positive_multiplier() -> None:
    with pytest.raises(ValueError, match="multiplier must be greater than zero"):
        keltner_channels(
            highs=[2.0],
            lows=[1.0],
            closes=[1.5],
            length=1,
            multiplier=0.0,
            use_true_range=True,
        )


def test_keltner_channels_rejects_invalid_ohlc_without_true_range() -> None:
    with pytest.raises(ValueError, match="high must be greater than or equal to low"):
        keltner_channels(
            highs=[1.0],
            lows=[2.0],
            closes=[1.5],
            length=1,
            multiplier=1.0,
            use_true_range=False,
        )


def test_squeeze_momentum_active_release_and_classification() -> None:
    result = squeeze_momentum(
        highs=[12.0, 12.0, 12.0, 12.0, 23.0],
        lows=[8.0, 8.0, 8.0, 8.0, 21.0],
        closes=[10.0, 10.0, 10.0, 10.0, 22.0],
        bb_length=3,
        bb_multiplier=2.0,
        kc_length=3,
        kc_multiplier=1.5,
        use_true_range=True,
    )

    assert result.squeeze_active == [None, None, True, True, False]
    assert result.squeeze_released == [False, False, False, False, True]
    assert result.momentum[-2] == 0.0
    latest_momentum = result.momentum[-1]
    assert latest_momentum is not None
    assert latest_momentum > 0
    assert result.classification[-1] == "positive_increasing"
    assert classify_momentum(-1.0, -2.0) == "negative_increasing"


def test_squeeze_momentum_rejects_non_positive_multipliers() -> None:
    with pytest.raises(ValueError, match="multiplier must be greater than zero"):
        squeeze_momentum(
            highs=[2.0],
            lows=[1.0],
            closes=[1.5],
            bb_length=1,
            bb_multiplier=0.0,
            kc_length=1,
            kc_multiplier=1.0,
            use_true_range=True,
        )
    with pytest.raises(ValueError, match="multiplier must be greater than zero"):
        squeeze_momentum(
            highs=[2.0],
            lows=[1.0],
            closes=[1.5],
            bb_length=1,
            bb_multiplier=1.0,
            kc_length=1,
            kc_multiplier=0.0,
            use_true_range=True,
        )
