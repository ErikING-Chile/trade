from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from trade_bot.risk.stop_loss import calculate_swing_atr_stop
from trade_bot.strategy.context import evaluate_long_context
from trade_bot.strategy.entry_rules import evaluate_long_entry, evaluate_long_setup
from trade_bot.strategy.exit_rules import evaluate_full_exit, evaluate_momentum_loss
from trade_bot.strategy.models import (
    ExitSignal,
    ExitSignalType,
    MultiTimeframeSnapshot,
    SignalRejection,
    StrategyDecision,
)


@dataclass(frozen=True)
class StrategyEvaluation:
    entry_decision: StrategyDecision
    exit_decision: ExitSignal
    conditions_passed: tuple[str, ...]
    conditions_failed: tuple[str, ...]


def evaluate_btc_long_strategy(
    snapshots: MultiTimeframeSnapshot,
    *,
    current_stop: Decimal | None = None,
    target: Decimal | None = None,
    minimum_risk_reward: Decimal = Decimal("1.8"),
    atr_buffer: Decimal = Decimal("0.25"),
) -> StrategyEvaluation:
    context = evaluate_long_context(snapshots.four_hour)
    setup = evaluate_long_setup(snapshots.one_hour)
    passed = context.conditions_passed + setup.conditions_passed
    failed = context.conditions_failed + setup.conditions_failed

    if failed:
        entry: StrategyDecision = SignalRejection("long context or setup rejected", passed, failed)
    else:
        stop = calculate_swing_atr_stop(snapshots.one_hour, atr_buffer=atr_buffer)
        entry = evaluate_long_entry(
            snapshots.one_hour, stop=stop, minimum_risk_reward=minimum_risk_reward
        )

    if current_stop is not None and target is not None:
        exit_decision = evaluate_full_exit(snapshots.one_hour, stop=current_stop, target=target)
        if exit_decision.signal_type.value == "none":
            exit_decision = evaluate_momentum_loss(snapshots.one_hour, current_stop=current_stop)
    else:
        exit_decision = ExitSignal(ExitSignalType.NONE, "no open long position", (), ())

    return StrategyEvaluation(entry, exit_decision, passed, failed)
