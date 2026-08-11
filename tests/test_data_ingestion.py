from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from trade_bot.data_ingestion.csv_importer import import_historical_candles_from_csv
from trade_bot.data_ingestion.models import CandleImportSource, HistoricalCandle
from trade_bot.data_ingestion.validation import validate_historical_candles
from trade_bot.db.repositories import CandleRepository, CandleWriteResult


def make_candle(opened_at: datetime, close: Decimal = Decimal("101")) -> HistoricalCandle:
    return HistoricalCandle(
        symbol="BTCUSDT",
        timeframe="1h",
        opened_at=opened_at,
        open=Decimal("100"),
        high=Decimal("102"),
        low=Decimal("99"),
        close=close,
        volume=Decimal("1.5"),
    )


def test_validate_historical_candles_accepts_sorted_unique_aware_candles() -> None:
    source = CandleImportSource(name="fixture", path="tests/fixtures/candles.csv")
    candles = (
        make_candle(datetime(2026, 1, 1, 0, tzinfo=UTC)),
        make_candle(datetime(2026, 1, 1, 1, tzinfo=UTC)),
    )

    assert validate_historical_candles(candles, source) == candles


def test_validate_historical_candles_rejects_naive_timestamps() -> None:
    source = CandleImportSource(name="fixture", path="tests/fixtures/candles.csv")

    with pytest.raises(ValueError, match="timezone-aware"):
        validate_historical_candles((make_candle(datetime(2026, 1, 1, 0)),), source)


def test_validate_historical_candles_rejects_duplicates() -> None:
    source = CandleImportSource(name="fixture", path="tests/fixtures/candles.csv")
    opened_at = datetime(2026, 1, 1, 0, tzinfo=UTC)

    with pytest.raises(ValueError, match="unique opened_at"):
        validate_historical_candles((make_candle(opened_at), make_candle(opened_at)), source)


def test_validate_historical_candles_rejects_unsorted_candles() -> None:
    source = CandleImportSource(name="fixture", path="tests/fixtures/candles.csv")

    with pytest.raises(ValueError, match="sorted by opened_at"):
        validate_historical_candles(
            (
                make_candle(datetime(2026, 1, 1, 1, tzinfo=UTC)),
                make_candle(datetime(2026, 1, 1, 0, tzinfo=UTC)),
            ),
            source,
        )


def test_validate_historical_candles_rejects_invalid_ohlcv() -> None:
    source = CandleImportSource(name="fixture", path="tests/fixtures/candles.csv")
    candle = HistoricalCandle(
        symbol="BTCUSDT",
        timeframe="1h",
        opened_at=datetime(2026, 1, 1, 0, tzinfo=UTC),
        open=Decimal("100"),
        high=Decimal("99"),
        low=Decimal("98"),
        close=Decimal("101"),
        volume=Decimal("1"),
    )

    with pytest.raises(ValueError, match="high/low"):
        validate_historical_candles((candle,), source)


@pytest.mark.parametrize("field_name", ["open", "high", "low", "close", "volume"])
@pytest.mark.parametrize("value", [Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")])
def test_validate_historical_candles_rejects_non_finite_ohlcv(
    field_name: str,
    value: Decimal,
) -> None:
    source = CandleImportSource(name="fixture", path="tests/fixtures/candles.csv")
    candle = make_candle(datetime(2026, 1, 1, 0, tzinfo=UTC))
    invalid_candle = HistoricalCandle(
        symbol=candle.symbol,
        timeframe=candle.timeframe,
        opened_at=candle.opened_at,
        open=value if field_name == "open" else candle.open,
        high=value if field_name == "high" else candle.high,
        low=value if field_name == "low" else candle.low,
        close=value if field_name == "close" else candle.close,
        volume=value if field_name == "volume" else candle.volume,
    )

    with pytest.raises(ValueError, match="finite numbers"):
        validate_historical_candles((invalid_candle,), source)


async def test_import_historical_candles_from_csv_uses_local_file_and_records_audit(
    tmp_path: Path,
) -> None:
    csv_path = tmp_path / "candles.csv"
    csv_path.write_text(
        "opened_at,open,high,low,close,volume\n"
        "2026-01-01T00:00:00+00:00,100,102,99,101,1.5\n"
        "2026-01-01T01:00:00Z,101,103,100,102,2\n",
        encoding="utf-8",
    )
    repository = AsyncMock(spec=CandleRepository)
    repository.upsert_historical_candles.return_value = CandleWriteResult(inserted=2)

    result = await import_historical_candles_from_csv(
        csv_path,
        symbol="BTCUSDT",
        timeframe="1h",
        repository=repository,
        source_name="unit_fixture",
        source_metadata={"checksum": "abc"},
    )

    assert result == CandleWriteResult(inserted=2)
    candles = repository.upsert_historical_candles.await_args.args[0]
    assert [candle.opened_at for candle in candles] == [
        datetime(2026, 1, 1, 0, tzinfo=UTC),
        datetime(2026, 1, 1, 1, tzinfo=UTC),
    ]
    repository.record_ingestion_audit.assert_awaited_once()
