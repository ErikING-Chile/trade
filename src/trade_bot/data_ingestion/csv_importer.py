from __future__ import annotations

import csv
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from trade_bot.data_ingestion.models import CandleImportSource, HistoricalCandle
from trade_bot.data_ingestion.validation import validate_historical_candles
from trade_bot.db.repositories import CandleRepository, CandleWriteResult

REQUIRED_COLUMNS = {"opened_at", "open", "high", "low", "close", "volume"}


async def import_historical_candles_from_csv(
    path: str | Path,
    *,
    symbol: str,
    timeframe: str,
    repository: CandleRepository,
    source_name: str = "local_csv",
    source_metadata: dict[str, str] | None = None,
) -> CandleWriteResult:
    csv_path = Path(path)
    source = CandleImportSource(
        name=source_name,
        path=str(csv_path),
        metadata=source_metadata or {},
    )
    candles = validate_historical_candles(
        _read_csv_candles(csv_path, symbol=symbol, timeframe=timeframe),
        source,
    )
    result = await repository.upsert_historical_candles(candles)
    await repository.record_ingestion_audit(source=source, result=result)
    return result


def _read_csv_candles(path: Path, *, symbol: str, timeframe: str) -> tuple[HistoricalCandle, ...]:
    with path.open(newline="", encoding="utf-8") as csv_file:
        reader = csv.DictReader(csv_file)
        if reader.fieldnames is None or not REQUIRED_COLUMNS.issubset(reader.fieldnames):
            missing = sorted(REQUIRED_COLUMNS.difference(reader.fieldnames or []))
            msg = f"historical candle CSV is missing required columns: {', '.join(missing)}"
            raise ValueError(msg)
        return tuple(_row_to_candle(row, symbol=symbol, timeframe=timeframe) for row in reader)


def _row_to_candle(row: dict[str, str], *, symbol: str, timeframe: str) -> HistoricalCandle:
    return HistoricalCandle(
        symbol=symbol,
        timeframe=timeframe,
        opened_at=_parse_datetime(row["opened_at"]),
        open=Decimal(row["open"]),
        high=Decimal(row["high"]),
        low=Decimal(row["low"]),
        close=Decimal(row["close"]),
        volume=Decimal(row["volume"]),
    )


def _parse_datetime(value: str) -> datetime:
    normalized = value.replace("Z", "+00:00")
    return datetime.fromisoformat(normalized)
