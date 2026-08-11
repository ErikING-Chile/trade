from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import cast
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import Table, create_engine
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session
from sqlalchemy.sql import Executable

from trade_bot.data_ingestion.models import CandleImportSource, HistoricalCandle
from trade_bot.db.models import BotEvent, Candle
from trade_bot.db.repositories import CandleRepository, CandleWriteResult


def make_candle(close: Decimal = Decimal("101")) -> HistoricalCandle:
    return HistoricalCandle(
        symbol="BTCUSDT",
        timeframe="1h",
        opened_at=datetime(2026, 1, 1, 0, tzinfo=UTC),
        open=Decimal("100"),
        high=Decimal("102"),
        low=Decimal("99"),
        close=close,
        volume=Decimal("1.5"),
    )


def candle_model(
    candle_id: int,
    *,
    symbol: str = "BTCUSDT",
    timeframe: str = "1h",
    opened_at: datetime,
    close: Decimal = Decimal("101"),
) -> Candle:
    return Candle(
        id=candle_id,
        symbol=symbol,
        timeframe=timeframe,
        opened_at=opened_at,
        open=Decimal("100"),
        high=Decimal("102"),
        low=Decimal("99"),
        close=close,
        volume=Decimal("1.5"),
    )


class AsyncExecuteSession:
    def __init__(self, session: Session) -> None:
        self._session = session

    async def execute(self, statement: Executable) -> object:
        return self._session.execute(statement)


@pytest.mark.parametrize("method_name", ["insert_historical_candles", "upsert_historical_candles"])
async def test_candle_repository_flushes_writes(method_name: str) -> None:
    session = Mock()
    session.add = Mock()
    session.flush = AsyncMock()
    session.execute = AsyncMock()
    empty_result = Mock()
    empty_result.scalars.return_value.first.return_value = None
    session.execute.return_value = empty_result
    repository = CandleRepository(session)

    result = await getattr(repository, method_name)((make_candle(),))

    assert result.inserted == 1
    assert result.updated == 0
    assert isinstance(session.add.call_args.args[0], Candle)
    session.flush.assert_awaited_once()


async def test_candle_repository_upsert_updates_existing_candle() -> None:
    existing = Candle(
        symbol="BTCUSDT",
        timeframe="1h",
        opened_at=datetime(2026, 1, 1, 0, tzinfo=UTC),
        open=Decimal("1"),
        high=Decimal("1"),
        low=Decimal("1"),
        close=Decimal("1"),
        volume=Decimal("1"),
    )
    session = Mock()
    session.add = Mock()
    session.flush = AsyncMock()
    result_proxy = Mock()
    result_proxy.scalars.return_value.first.return_value = existing
    session.execute = AsyncMock(return_value=result_proxy)
    repository = CandleRepository(session)

    result = await repository.upsert_historical_candles((make_candle(close=Decimal("105")),))

    assert result == CandleWriteResult(updated=1)
    assert existing.close == Decimal("105")
    session.add.assert_not_called()
    session.flush.assert_awaited_once()


async def test_candle_repository_get_candles_filters_range_and_orders_by_opened_at() -> None:
    before_start = datetime(2026, 1, 1, 0, tzinfo=UTC)
    start = datetime(2026, 1, 1, 1, tzinfo=UTC)
    middle = datetime(2026, 1, 1, 2, tzinfo=UTC)
    end = datetime(2026, 1, 1, 3, tzinfo=UTC)
    after_end = datetime(2026, 1, 1, 4, tzinfo=UTC)
    engine = create_engine("sqlite:///:memory:")
    cast(Table, Candle.__table__).create(engine)

    with Session(engine) as sync_session:
        sync_session.add_all(
            [
                candle_model(1, opened_at=middle),
                candle_model(2, opened_at=end),
                candle_model(3, opened_at=start),
                candle_model(4, opened_at=before_start),
                candle_model(5, opened_at=after_end),
                candle_model(6, symbol="ETHUSDT", opened_at=middle),
                candle_model(7, timeframe="5m", opened_at=middle),
            ],
        )
        sync_session.commit()
        repository = CandleRepository(cast(AsyncSession, AsyncExecuteSession(sync_session)))

        candles = await repository.get_candles(
            symbol="BTCUSDT",
            timeframe="1h",
            opened_at_start=start,
            opened_at_end=end,
        )

    assert [candle.id for candle in candles] == [3, 1, 2]
    assert [candle.opened_at.replace(tzinfo=UTC) for candle in candles] == [start, middle, end]
    assert {candle.symbol for candle in candles} == {"BTCUSDT"}
    assert {candle.timeframe for candle in candles} == {"1h"}


async def test_candle_repository_records_ingestion_audit_event() -> None:
    session = Mock()
    session.add = Mock()
    session.flush = AsyncMock()
    repository = CandleRepository(session)

    await repository.record_ingestion_audit(
        source=CandleImportSource(name="fixture", path="tests/fixtures/candles.csv"),
        result=CandleWriteResult(inserted=2, updated=1),
    )

    event = session.add.call_args.args[0]
    assert isinstance(event, BotEvent)
    assert event.event_type == "historical_candle_import"
    assert event.payload["inserted"] == 2
    assert event.payload["updated"] == 1
    assert event.payload["total"] == 3
    session.flush.assert_awaited_once()
