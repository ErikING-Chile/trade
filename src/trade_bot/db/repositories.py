from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from trade_bot.data_ingestion.models import CandleImportSource, HistoricalCandle
from trade_bot.db.models import BotEvent, Candle


@dataclass(frozen=True)
class CandleWriteResult:
    inserted: int = 0
    updated: int = 0

    @property
    def total(self) -> int:
        return self.inserted + self.updated


class CandleRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def insert_historical_candles(
        self,
        candles: Sequence[HistoricalCandle],
    ) -> CandleWriteResult:
        for candle in candles:
            self._session.add(_to_candle_model(candle))
        await self._session.flush()
        return CandleWriteResult(inserted=len(candles))

    async def upsert_historical_candles(
        self,
        candles: Sequence[HistoricalCandle],
    ) -> CandleWriteResult:
        inserted = 0
        updated = 0
        for candle in candles:
            existing = await self._get_existing_candle(candle)
            if existing is None:
                self._session.add(_to_candle_model(candle))
                inserted += 1
            else:
                existing.open = candle.open
                existing.high = candle.high
                existing.low = candle.low
                existing.close = candle.close
                existing.volume = candle.volume
                updated += 1
        await self._session.flush()
        return CandleWriteResult(inserted=inserted, updated=updated)

    async def get_candles(
        self,
        *,
        symbol: str,
        timeframe: str,
        opened_at_start: datetime | None = None,
        opened_at_end: datetime | None = None,
    ) -> list[Candle]:
        statement: Select[tuple[Candle]] = select(Candle).where(
            Candle.symbol == symbol,
            Candle.timeframe == timeframe,
        )
        if opened_at_start is not None:
            statement = statement.where(Candle.opened_at >= opened_at_start)
        if opened_at_end is not None:
            statement = statement.where(Candle.opened_at <= opened_at_end)
        statement = statement.order_by(Candle.opened_at.asc())
        result = await self._session.execute(statement)
        return list(result.scalars().all())

    async def record_ingestion_audit(
        self,
        *,
        source: CandleImportSource,
        result: CandleWriteResult,
    ) -> None:
        self._session.add(
            BotEvent(
                event_type="historical_candle_import",
                severity="info",
                message="Historical candles imported from local data source",
                payload={
                    "source_name": source.name,
                    "source_path": source.path,
                    "source_metadata": source.metadata,
                    "inserted": result.inserted,
                    "updated": result.updated,
                    "total": result.total,
                },
            ),
        )
        await self._session.flush()

    async def _get_existing_candle(self, candle: HistoricalCandle) -> Candle | None:
        result = await self._session.execute(
            select(Candle).where(
                Candle.symbol == candle.symbol,
                Candle.timeframe == candle.timeframe,
                Candle.opened_at == candle.opened_at,
            ),
        )
        return result.scalars().first()


def _to_candle_model(candle: HistoricalCandle) -> Candle:
    return Candle(
        symbol=candle.symbol,
        timeframe=candle.timeframe,
        opened_at=candle.opened_at,
        open=candle.open,
        high=candle.high,
        low=candle.low,
        close=candle.close,
        volume=candle.volume,
    )
