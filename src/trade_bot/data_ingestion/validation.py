from __future__ import annotations

from collections.abc import Iterable

from trade_bot.data_ingestion.models import CandleImportSource, HistoricalCandle


def validate_historical_candles(
    candles: Iterable[HistoricalCandle],
    source: CandleImportSource,
) -> tuple[HistoricalCandle, ...]:
    validated = tuple(candles)
    if not validated:
        msg = "at least one historical candle is required"
        raise ValueError(msg)
    if not source.name or not source.path:
        msg = "import source name and path are required"
        raise ValueError(msg)

    previous_opened_at = None
    seen_opened_at = set()
    for candle in validated:
        if not candle.symbol or not candle.timeframe:
            msg = "symbol and timeframe are required"
            raise ValueError(msg)
        if candle.opened_at.tzinfo is None or candle.opened_at.utcoffset() is None:
            msg = "opened_at must be timezone-aware"
            raise ValueError(msg)
        if candle.opened_at in seen_opened_at:
            msg = "historical candles must have unique opened_at values"
            raise ValueError(msg)
        if previous_opened_at is not None and candle.opened_at <= previous_opened_at:
            msg = "historical candles must be sorted by opened_at"
            raise ValueError(msg)
        if not all(
            value.is_finite()
            for value in (candle.open, candle.high, candle.low, candle.close, candle.volume)
        ):
            msg = "OHLCV values must be finite numbers"
            raise ValueError(msg)
        if min(candle.open, candle.high, candle.low, candle.close) <= 0:
            msg = "OHLC prices must be greater than zero"
            raise ValueError(msg)
        if candle.high < max(candle.open, candle.close) or candle.low > min(
            candle.open,
            candle.close,
        ):
            msg = "high/low must contain open and close"
            raise ValueError(msg)
        if candle.volume < 0:
            msg = "volume must be greater than or equal to zero"
            raise ValueError(msg)

        seen_opened_at.add(candle.opened_at)
        previous_opened_at = candle.opened_at
    return validated
