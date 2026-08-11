from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

STRATEGY_VERSION = "phase4-btc-long-foundation-v1"


class TrendClassification(StrEnum):
    BULLISH = "bullish"
    BEARISH = "bearish"
    LATERAL = "lateral"
    UNKNOWN = "unknown"


class StructureClassification(StrEnum):
    BULLISH = "bullish"
    BEARISH = "bearish"
    LATERAL = "lateral"
    UNKNOWN = "unknown"


class SignalType(StrEnum):
    LONG_PULLBACK = "long_pullback"
    LONG_BREAKOUT = "long_breakout"


class ExitSignalType(StrEnum):
    NONE = "none"
    WARNING = "warning"
    STOP_ADJUSTMENT = "stop_adjustment"
    FULL_EXIT = "full_exit"


@dataclass(frozen=True)
class ConditionAudit:
    conditions_passed: tuple[str, ...]
    conditions_failed: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not self.conditions_failed


@dataclass(frozen=True)
class TimeframeSnapshot:
    timeframe: str
    current_index: int
    close: Decimal
    high: Decimal
    low: Decimal
    ema_fast: Decimal
    ema_mid: Decimal
    ema_slow: Decimal
    atr: Decimal
    adx: Decimal
    plus_di: Decimal
    minus_di: Decimal
    structure: StructureClassification
    trend: TrendClassification
    break_of_structure: bool = False
    change_of_character: bool = False
    squeeze_active: bool = False
    squeeze_released: bool = False
    momentum: Decimal = Decimal("0")
    previous_momentum: Decimal = Decimal("0")
    nearest_support: Decimal | None = None
    nearest_resistance: Decimal | None = None
    last_swing_low: Decimal | None = None
    last_swing_high: Decimal | None = None
    wyckoff: str = "neutral"
    closed: bool = True

    @property
    def momentum_rising(self) -> bool:
        return self.momentum > self.previous_momentum


@dataclass(frozen=True)
class MultiTimeframeSnapshot:
    four_hour: TimeframeSnapshot
    one_hour: TimeframeSnapshot


@dataclass(frozen=True)
class Signal:
    signal_type: SignalType
    timeframe: str
    entry: Decimal
    stop: Decimal
    target: Decimal
    conditions_passed: tuple[str, ...]
    conditions_failed: tuple[str, ...]
    strategy_version: str = STRATEGY_VERSION

    @property
    def is_valid(self) -> bool:
        return not self.conditions_failed and self.stop < self.entry


@dataclass(frozen=True)
class SignalRejection:
    reason: str
    conditions_passed: tuple[str, ...]
    conditions_failed: tuple[str, ...]
    strategy_version: str = STRATEGY_VERSION


@dataclass(frozen=True)
class ExitSignal:
    signal_type: ExitSignalType
    reason: str
    conditions_passed: tuple[str, ...]
    conditions_failed: tuple[str, ...]
    recommended_stop: Decimal | None = None
    strategy_version: str = STRATEGY_VERSION


StrategyDecision = Signal | SignalRejection
