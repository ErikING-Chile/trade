from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from trade_bot.risk.limits import LimitState, TradingLimits, check_trading_limits
from trade_bot.risk.position_sizing import (
    ExchangeFilters,
    PositionSizeResult,
    calculate_position_size,
)
from trade_bot.strategy.models import Signal


@dataclass(frozen=True)
class RiskDecision:
    accepted: bool
    reason: str
    conditions_passed: tuple[str, ...]
    conditions_failed: tuple[str, ...]
    position_size: PositionSizeResult | None = None


def evaluate_signal_risk(
    signal: Signal,
    *,
    equity: Decimal,
    risk_per_trade: Decimal,
    current_open_positions: int,
    maximum_open_positions: int,
    minimum_risk_reward: Decimal,
    filters: ExchangeFilters,
    limit_state: LimitState,
    limits: TradingLimits,
) -> RiskDecision:
    passed: list[str] = []
    failed: list[str] = []
    if not signal.is_valid:
        failed.append("signal is invalid or stop is not below entry")
        return RiskDecision(False, "invalid signal", tuple(passed), tuple(failed))
    passed.append("signal has valid long stop")
    reward = signal.target - signal.entry
    risk = signal.entry - signal.stop
    risk_reward = reward / risk
    if risk_reward < minimum_risk_reward:
        failed.append("risk reward below minimum")
    else:
        passed.append("risk reward meets minimum")
    if current_open_positions >= maximum_open_positions:
        failed.append("maximum open positions reached")
    else:
        passed.append("maximum open positions not reached")
    limit_check = check_trading_limits(limit_state, limits)
    passed.extend(limit_check.conditions_passed)
    failed.extend(limit_check.conditions_failed)
    if failed:
        return RiskDecision(False, "risk checks rejected signal", tuple(passed), tuple(failed))
    size = calculate_position_size(
        equity=equity,
        risk_per_trade=risk_per_trade,
        entry=signal.entry,
        stop=signal.stop,
        filters=filters,
    )
    if not size.accepted:
        return RiskDecision(False, size.reason, tuple(passed), (size.reason,), size)
    passed.append("exchange filters accepted quantity")
    return RiskDecision(True, "accepted", tuple(passed), tuple(failed), size)
