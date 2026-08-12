"""Tests for the timeframe-selector mode table (T1/T2, TFS-01/04)."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from decimal import Decimal

import pytest

from trade_bot.core.timeframes import (
    TRADING_TIMEFRAME_MODES,
    TimeframeMode,
    resolve_snapshot_roles,
)
from trade_bot.strategy.models import (
    MultiTimeframeSnapshot,
    StructureClassification,
    TimeframeSnapshot,
    TrendClassification,
)


def _snapshot(timeframe: str) -> TimeframeSnapshot:
    return TimeframeSnapshot(
        timeframe=timeframe,
        current_index=0,
        close=Decimal("100000"),
        high=Decimal("101000"),
        low=Decimal("99000"),
        ema_fast=Decimal("100000"),
        ema_mid=Decimal("100000"),
        ema_slow=Decimal("100000"),
        atr=Decimal("100"),
        adx=Decimal("0"),
        plus_di=Decimal("0"),
        minus_di=Decimal("0"),
        structure=StructureClassification.UNKNOWN,
        trend=TrendClassification.UNKNOWN,
        closed=True,
    )


def test_mode_table_defines_all_three_supported_modes() -> None:
    assert set(TRADING_TIMEFRAME_MODES) == {"5m", "1h", "4h"}


def test_5m_mode_maps_to_1h_context_with_250_60_60_floors() -> None:
    mode = TRADING_TIMEFRAME_MODES["5m"]
    assert mode.setup_timeframe == "5m"
    assert mode.context_timeframe == "1h"
    assert mode.setup_operation == "klines_5m"
    assert mode.context_operation == "klines_1h"
    assert mode.setup_warmup_floor == 250
    assert mode.context_warmup_floor == 60
    assert mode.context_minimum_klines == 60


def test_1h_mode_maps_to_4h_context_with_250_60_60_floors() -> None:
    mode = TRADING_TIMEFRAME_MODES["1h"]
    assert mode.setup_timeframe == "1h"
    assert mode.context_timeframe == "4h"
    assert mode.setup_operation == "klines_1h"
    assert mode.context_operation == "klines_4h"
    assert mode.setup_warmup_floor == 250
    assert mode.context_warmup_floor == 60
    assert mode.context_minimum_klines == 60


def test_4h_mode_maps_to_1d_context_with_30_floor_and_degrade_markers() -> None:
    mode = TRADING_TIMEFRAME_MODES["4h"]
    assert mode.setup_timeframe == "4h"
    assert mode.context_timeframe == "1d"
    assert mode.setup_operation == "klines_4h"
    assert mode.context_operation == "klines_1d"
    assert mode.setup_warmup_floor == 30
    assert mode.context_warmup_floor is None
    assert mode.context_minimum_klines is None


def test_mode_entries_are_frozen_dataclass_instances() -> None:
    for mode in TRADING_TIMEFRAME_MODES.values():
        assert isinstance(mode, TimeframeMode)
        with pytest.raises(FrozenInstanceError):
            mode.setup_timeframe = "15m"  # type: ignore[misc]


# --- resolve_snapshot_roles: role detection by snapshot.timeframe (D5) ---


def test_resolve_roles_5m_mode_puts_context_1h_in_one_hour_slot() -> None:
    mode = TRADING_TIMEFRAME_MODES["5m"]
    four_hour = _snapshot("5m")
    one_hour = _snapshot("1h")
    snapshots = MultiTimeframeSnapshot(four_hour=four_hour, one_hour=one_hour)

    context, setup = resolve_snapshot_roles(snapshots.four_hour, snapshots.one_hour, mode)

    assert context is one_hour
    assert context.timeframe == "1h"
    assert setup is four_hour
    assert setup.timeframe == "5m"


def test_resolve_roles_1h_mode_keeps_today_slot_layout() -> None:
    mode = TRADING_TIMEFRAME_MODES["1h"]
    four_hour = _snapshot("4h")
    one_hour = _snapshot("1h")

    context, setup = resolve_snapshot_roles(four_hour, one_hour, mode)

    assert context is four_hour
    assert context.timeframe == "4h"
    assert setup is one_hour
    assert setup.timeframe == "1h"


def test_resolve_roles_4h_mode_puts_context_1d_in_four_hour_slot() -> None:
    mode = TRADING_TIMEFRAME_MODES["4h"]
    four_hour = _snapshot("1d")
    one_hour = _snapshot("4h")

    context, setup = resolve_snapshot_roles(four_hour, one_hour, mode)

    assert context is four_hour
    assert context.timeframe == "1d"
    assert setup is one_hour
    assert setup.timeframe == "4h"