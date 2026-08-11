from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class TradingLimits:
    maximum_daily_loss: Decimal = Decimal("0.015")
    maximum_weekly_loss: Decimal = Decimal("0.03")
    maximum_consecutive_losses: int = 3
    cooldown_bars_after_loss: int = 2


@dataclass(frozen=True)
class LimitState:
    daily_loss_fraction: Decimal = Decimal("0")
    weekly_loss_fraction: Decimal = Decimal("0")
    consecutive_losses: int = 0
    bars_since_last_loss: int | None = None


@dataclass(frozen=True)
class LimitCheck:
    allowed: bool
    conditions_passed: tuple[str, ...]
    conditions_failed: tuple[str, ...]


def check_trading_limits(state: LimitState, limits: TradingLimits) -> LimitCheck:
    passed: list[str] = []
    failed: list[str] = []
    checks = (
        (state.daily_loss_fraction < limits.maximum_daily_loss, "daily loss limit not reached"),
        (state.weekly_loss_fraction < limits.maximum_weekly_loss, "weekly loss limit not reached"),
        (
            state.consecutive_losses < limits.maximum_consecutive_losses,
            "consecutive loss limit not reached",
        ),
        (
            state.bars_since_last_loss is None
            or state.bars_since_last_loss >= limits.cooldown_bars_after_loss,
            "cooldown after loss has elapsed",
        ),
    )
    for condition, label in checks:
        (passed if condition else failed).append(label)
    return LimitCheck(not failed, tuple(passed), tuple(failed))
