from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from trade_bot.core.timeframes import TimeframeMode, resolve_snapshot_roles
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
    mode: TimeframeMode | None = None,
    current_stop: Decimal | None = None,
    target: Decimal | None = None,
    minimum_risk_reward: Decimal = Decimal("1.8"),
    atr_buffer: Decimal = Decimal("0.25"),
) -> StrategyEvaluation:
    # Slots keep storage names; roles resolve by snapshot timeframe (D5). With
    # mode unset the legacy 4h-context/1h-setup roles apply unchanged (TFS-09).
    if mode is None:
        context_snapshot = snapshots.four_hour
        setup_snapshot = snapshots.one_hour
        context_timeframe = "4h"
        setup_timeframe = "1h"
    else:
        context_snapshot, setup_snapshot = resolve_snapshot_roles(
            snapshots.four_hour, snapshots.one_hour, mode
        )
        context_timeframe = mode.context_timeframe
        setup_timeframe = mode.setup_timeframe
    context = evaluate_long_context(
        context_snapshot, expected_timeframe=context_timeframe
    )
    setup = evaluate_long_setup(setup_snapshot, expected_timeframe=setup_timeframe)
    passed = context.conditions_passed + setup.conditions_passed
    failed = context.conditions_failed + setup.conditions_failed

    if failed:
        entry: StrategyDecision = SignalRejection("long context or setup rejected", passed, failed)
    else:
        stop = calculate_swing_atr_stop(setup_snapshot, atr_buffer=atr_buffer)
        entry = evaluate_long_entry(
            setup_snapshot, stop=stop, minimum_risk_reward=minimum_risk_reward
        )

    if current_stop is not None and target is not None:
        exit_decision = evaluate_full_exit(
            setup_snapshot, stop=current_stop, target=target
        )
        if exit_decision.signal_type.value == "none":
            exit_decision = evaluate_momentum_loss(
                setup_snapshot, current_stop=current_stop
            )
    else:
        exit_decision = ExitSignal(ExitSignalType.NONE, "no open long position", (), ())

    return StrategyEvaluation(entry, exit_decision, passed, failed)
