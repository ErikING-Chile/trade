"""Timeframe mode table — single source of truth for setup/context pairs.

The trading setup timeframe selects a full mode: the context timeframe one
level above, the Binance kline operations for each slot, and the per-slot
warmup/fetch floors. The 1d context (4h setup) carries ``None`` floors, which
signal graceful degradation instead of hard rejection on a young testnet.
"""

from __future__ import annotations

from dataclasses import dataclass

from trade_bot.strategy.models import TimeframeSnapshot


@dataclass(frozen=True)
class TimeframeMode:
    setup_timeframe: str
    context_timeframe: str
    setup_operation: str
    context_operation: str
    setup_warmup_floor: int | None
    context_warmup_floor: int | None
    context_minimum_klines: int | None


TRADING_TIMEFRAME_MODES: dict[str, TimeframeMode] = {
    "5m": TimeframeMode(
        setup_timeframe="5m",
        context_timeframe="1h",
        setup_operation="klines_5m",
        context_operation="klines_1h",
        setup_warmup_floor=250,
        context_warmup_floor=60,
        context_minimum_klines=60,
    ),
    "1h": TimeframeMode(
        setup_timeframe="1h",
        context_timeframe="4h",
        setup_operation="klines_1h",
        context_operation="klines_4h",
        setup_warmup_floor=250,
        context_warmup_floor=60,
        context_minimum_klines=60,
    ),
    "4h": TimeframeMode(
        setup_timeframe="4h",
        context_timeframe="1d",
        setup_operation="klines_4h",
        context_operation="klines_1d",
        setup_warmup_floor=30,
        context_warmup_floor=None,
        context_minimum_klines=None,
    ),
}


def resolve_snapshot_roles(
    four_hour_slot: TimeframeSnapshot,
    one_hour_slot: TimeframeSnapshot,
    mode: TimeframeMode,
) -> tuple[TimeframeSnapshot, TimeframeSnapshot]:
    """Resolve which stored snapshot is the context vs the setup (D5).

    The ``MultiTimeframeSnapshot`` keeps its ``four_hour``/``one_hour`` slot
    names; roles are detected by the snapshot ``timeframe`` against the active
    mode. In 5m mode the context 1h lives in the one_hour slot and the setup
    5m lives in the four_hour slot; in 4h mode the context 1d lives in the
    four_hour slot. Returns ``(context_snapshot, setup_snapshot)``.
    """
    if four_hour_slot.timeframe == mode.context_timeframe:
        return four_hour_slot, one_hour_slot
    return one_hour_slot, four_hour_slot
