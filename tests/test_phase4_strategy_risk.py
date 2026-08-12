from __future__ import annotations

from decimal import Decimal

import pytest
from conftest import BASELINE_CONTEXT_TIMEFRAME, BASELINE_SETUP_TIMEFRAME

from trade_bot.execution.state_machine import (
    ExecutionEvent,
    ExecutionState,
    TransitionResult,
    transition,
)
from trade_bot.risk.limits import LimitState, TradingLimits, check_trading_limits
from trade_bot.risk.position_sizing import ExchangeFilters, calculate_position_size
from trade_bot.risk.risk_manager import evaluate_signal_risk
from trade_bot.risk.stop_loss import calculate_swing_atr_stop
from trade_bot.strategy.context import evaluate_long_context
from trade_bot.strategy.entry_rules import (
    evaluate_breakout_trigger,
    evaluate_long_entry,
    evaluate_long_setup,
    evaluate_pullback_trigger,
)
from trade_bot.strategy.exit_rules import (
    evaluate_full_exit,
    evaluate_invalidation,
    evaluate_momentum_loss,
)
from trade_bot.strategy.models import (
    ExitSignalType,
    Signal,
    SignalType,
    StructureClassification,
    TimeframeSnapshot,
    TrendClassification,
)


def d(value: str) -> Decimal:
    return Decimal(value)


def snapshot(**overrides: object) -> TimeframeSnapshot:
    values: dict[str, object] = {
        "timeframe": BASELINE_SETUP_TIMEFRAME,
        "current_index": 100,
        "close": d("100"),
        "high": d("102"),
        "low": d("98"),
        "ema_fast": d("99"),
        "ema_mid": d("95"),
        "ema_slow": d("90"),
        "atr": d("4"),
        "adx": d("25"),
        "plus_di": d("30"),
        "minus_di": d("15"),
        "structure": StructureClassification.BULLISH,
        "trend": TrendClassification.BULLISH,
        "break_of_structure": True,
        "momentum": d("2"),
        "previous_momentum": d("1"),
        "nearest_support": d("99"),
        "nearest_resistance": d("101"),
        "last_swing_low": d("94"),
        "last_swing_high": d("104"),
    }
    values.update(overrides)
    return TimeframeSnapshot(**values)  # type: ignore[arg-type]


def test_4h_context_passes_and_fails_explicit_conditions() -> None:
    passed = evaluate_long_context(snapshot(timeframe=BASELINE_CONTEXT_TIMEFRAME))
    failed = evaluate_long_context(
        snapshot(
            timeframe=BASELINE_CONTEXT_TIMEFRAME,
            closed=False,
            trend=TrendClassification.BEARISH,
            close=d("80"),
            wyckoff="possible_distribution",
        )
    )

    assert passed.passed is True
    assert f"{BASELINE_CONTEXT_TIMEFRAME} candle is closed" in passed.conditions_passed
    assert failed.passed is False
    assert f"snapshot timeframe is {BASELINE_CONTEXT_TIMEFRAME}" in passed.conditions_passed
    assert f"{BASELINE_CONTEXT_TIMEFRAME} candle is closed" in failed.conditions_failed
    assert f"{BASELINE_CONTEXT_TIMEFRAME} Wyckoff does not block longs" in failed.conditions_failed


def test_4h_context_rejects_wrong_timeframe_in_audit() -> None:
    audit = evaluate_long_context(snapshot(timeframe=BASELINE_SETUP_TIMEFRAME))

    assert audit.passed is False
    assert f"snapshot timeframe is {BASELINE_CONTEXT_TIMEFRAME}" in audit.conditions_failed


def test_1h_setup_passes_and_fails_explicit_conditions() -> None:
    passed = evaluate_long_setup(snapshot())
    failed = evaluate_long_setup(
        snapshot(close=d("80"), minus_di=d("35"), momentum=d("0"), previous_momentum=d("1"))
    )

    assert passed.passed is True
    assert f"{BASELINE_SETUP_TIMEFRAME} momentum is improving" in passed.conditions_passed
    assert failed.passed is False
    assert f"snapshot timeframe is {BASELINE_SETUP_TIMEFRAME}" in passed.conditions_passed
    assert f"{BASELINE_SETUP_TIMEFRAME} close is above slow EMA" in failed.conditions_failed
    assert (
        f"{BASELINE_SETUP_TIMEFRAME} directional force supports long setup"
        in failed.conditions_failed
    )


def test_1h_setup_rejects_wrong_timeframe_in_audit() -> None:
    audit = evaluate_long_setup(snapshot(timeframe=BASELINE_CONTEXT_TIMEFRAME))

    assert audit.passed is False
    assert f"snapshot timeframe is {BASELINE_SETUP_TIMEFRAME}" in audit.conditions_failed


# --- Timeframe selector: TFS-05 (T9/T10, D7) ---


def test_1h_context_passes_when_expected_timeframe_is_1h() -> None:
    """TFS-05: the context role check follows the active mode's context TF."""
    passed = evaluate_long_context(snapshot(timeframe="1h"), expected_timeframe="1h")

    assert passed.passed is True
    assert "1h candle is closed" in passed.conditions_passed
    assert "snapshot timeframe is 1h" in passed.conditions_passed
    assert "1h trend is bullish" in passed.conditions_passed


def test_5m_setup_passes_when_expected_timeframe_is_5m() -> None:
    """TFS-05: the setup role check follows the active mode's setup TF."""
    passed = evaluate_long_setup(snapshot(timeframe="5m"), expected_timeframe="5m")

    assert passed.passed is True
    assert "5m candle is closed" in passed.conditions_passed
    assert "snapshot timeframe is 5m" in passed.conditions_passed
    assert "5m momentum is improving" in passed.conditions_passed


def test_4h_setup_passes_when_expected_timeframe_is_4h() -> None:
    """TFS-05: the 4h setup mode labels its checks with the setup TF."""
    passed = evaluate_long_setup(snapshot(timeframe="4h"), expected_timeframe="4h")

    assert passed.passed is True
    assert "4h candle is closed" in passed.conditions_passed
    assert "4h close is above slow EMA" in passed.conditions_passed


def test_pullback_prioritized_audit_and_rejection() -> None:
    signal = evaluate_pullback_trigger(snapshot(nearest_support=d("98")), stop=d("94"))
    rejection = evaluate_pullback_trigger(snapshot(low=d("100"), ema_fast=d("97")), stop=d("101"))

    assert isinstance(signal, Signal)
    assert signal.signal_type == SignalType.LONG_PULLBACK
    assert signal.stop == d("94")
    assert "pullback stop is below entry" in signal.conditions_passed
    assert not isinstance(rejection, Signal)
    assert "pullback stop is below entry" in rejection.conditions_failed


def test_breakout_signal_audit_and_rejection() -> None:
    signal = evaluate_breakout_trigger(snapshot(nearest_resistance=d("99")), stop=d("94"))
    rejection = evaluate_breakout_trigger(snapshot(nearest_resistance=d("101")), stop=d("94"))

    assert isinstance(signal, Signal)
    assert signal.signal_type == SignalType.LONG_BREAKOUT
    assert "breakout closed above nearest resistance" in signal.conditions_passed
    assert not isinstance(rejection, Signal)
    assert "breakout closed above nearest resistance" in rejection.conditions_failed


def test_long_entry_prioritizes_pullback_when_pullback_and_breakout_pass() -> None:
    signal = evaluate_long_entry(
        snapshot(low=d("98"), nearest_support=d("98"), nearest_resistance=d("99")), stop=d("94")
    )

    assert isinstance(signal, Signal)
    assert signal.signal_type == SignalType.LONG_PULLBACK


def test_exit_invalidation_momentum_loss_and_full_exit() -> None:
    invalidation = evaluate_invalidation(snapshot(close=d("93")), stop=d("94"))
    momentum_loss = evaluate_momentum_loss(
        snapshot(momentum=d("0"), previous_momentum=d("1"), plus_di=d("10"), minus_di=d("20")),
        current_stop=d("90"),
    )
    full_exit = evaluate_full_exit(snapshot(close=d("112")), stop=d("94"), target=d("110"))

    assert invalidation.signal_type == ExitSignalType.FULL_EXIT
    assert momentum_loss.signal_type == ExitSignalType.STOP_ADJUSTMENT
    assert momentum_loss.recommended_stop == d("94")
    assert full_exit.signal_type == ExitSignalType.FULL_EXIT
    assert full_exit.reason == "target reached"


def test_position_sizing_rounding_and_min_notional_rejection() -> None:
    filters = ExchangeFilters(
        step_size=d("0.001"), min_qty=d("0.001"), max_qty=d("1"), min_notional=d("10")
    )
    accepted = calculate_position_size(
        equity=d("1000"), risk_per_trade=d("0.005"), entry=d("100"), stop=d("90"), filters=filters
    )
    rejected = calculate_position_size(
        equity=d("100"), risk_per_trade=d("0.005"), entry=d("100"), stop=d("90"),
        filters=ExchangeFilters(d("0.001"), d("0.001"), d("1"), d("100")),
    )

    assert accepted.accepted is True
    assert accepted.quantity == d("0.5")
    assert rejected.accepted is False
    assert rejected.reason == "notional below min_notional"


def test_stop_loss_invalid_cases_and_atr_fallback() -> None:
    stop = calculate_swing_atr_stop(snapshot(last_swing_low=d("102")), atr_buffer=d("0.25"))

    assert stop == d("96")
    with pytest.raises(ValueError, match="ATR must be greater than zero"):
        calculate_swing_atr_stop(snapshot(atr=d("0")), atr_buffer=d("0.25"))
    with pytest.raises(ValueError, match="atr_buffer"):
        calculate_swing_atr_stop(snapshot(), atr_buffer=d("-0.1"))


def test_daily_weekly_consecutive_and_cooldown_limits() -> None:
    limits = TradingLimits()
    assert check_trading_limits(LimitState(bars_since_last_loss=2), limits).allowed is True
    assert check_trading_limits(LimitState(daily_loss_fraction=d("0.015")), limits).allowed is False
    assert check_trading_limits(LimitState(weekly_loss_fraction=d("0.03")), limits).allowed is False
    assert check_trading_limits(LimitState(consecutive_losses=3), limits).allowed is False
    assert check_trading_limits(LimitState(bars_since_last_loss=1), limits).allowed is False


def test_risk_manager_rejects_bad_signal_and_accepts_valid_signal() -> None:
    filters = ExchangeFilters(d("0.001"), d("0.001"), d("1"), d("10"))
    valid = Signal(SignalType.LONG_PULLBACK, "1h", d("100"), d("95"), d("110"), (), ())
    invalid = Signal(SignalType.LONG_PULLBACK, "1h", d("100"), d("100"), d("110"), (), ())

    rejected = evaluate_signal_risk(
        invalid,
        equity=d("1000"),
        risk_per_trade=d("0.005"),
        current_open_positions=0,
        maximum_open_positions=1,
        minimum_risk_reward=d("1.8"),
        filters=filters,
        limit_state=LimitState(),
        limits=TradingLimits(),
    )
    accepted = evaluate_signal_risk(
        valid,
        equity=d("1000"),
        risk_per_trade=d("0.005"),
        current_open_positions=0,
        maximum_open_positions=1,
        minimum_risk_reward=d("1.8"),
        filters=filters,
        limit_state=LimitState(),
        limits=TradingLimits(),
    )

    assert rejected.accepted is False
    assert accepted.accepted is True
    assert accepted.position_size is not None


def test_risk_manager_rejects_insufficient_risk_reward() -> None:
    decision = evaluate_signal_risk(
        Signal(SignalType.LONG_PULLBACK, "1h", d("100"), d("95"), d("108"), (), ()),
        equity=d("1000"),
        risk_per_trade=d("0.005"),
        current_open_positions=0,
        maximum_open_positions=1,
        minimum_risk_reward=d("1.8"),
        filters=ExchangeFilters(d("0.001"), d("0.001"), d("1"), d("10")),
        limit_state=LimitState(),
        limits=TradingLimits(),
    )

    assert decision.accepted is False
    assert "risk reward below minimum" in decision.conditions_failed


def test_risk_manager_rejects_maximum_open_positions() -> None:
    decision = evaluate_signal_risk(
        Signal(SignalType.LONG_PULLBACK, "1h", d("100"), d("95"), d("110"), (), ()),
        equity=d("1000"),
        risk_per_trade=d("0.005"),
        current_open_positions=1,
        maximum_open_positions=1,
        minimum_risk_reward=d("1.8"),
        filters=ExchangeFilters(d("0.001"), d("0.001"), d("1"), d("10")),
        limit_state=LimitState(),
        limits=TradingLimits(),
    )

    assert decision.accepted is False
    assert "maximum open positions reached" in decision.conditions_failed


def test_risk_manager_rejects_composed_limit_failures() -> None:
    decision = evaluate_signal_risk(
        Signal(SignalType.LONG_PULLBACK, "1h", d("100"), d("95"), d("108"), (), ()),
        equity=d("1000"),
        risk_per_trade=d("0.005"),
        current_open_positions=1,
        maximum_open_positions=1,
        minimum_risk_reward=d("1.8"),
        filters=ExchangeFilters(d("0.001"), d("0.001"), d("1"), d("10")),
        limit_state=LimitState(
            daily_loss_fraction=d("0.015"),
            weekly_loss_fraction=d("0.03"),
            consecutive_losses=3,
            bars_since_last_loss=1,
        ),
        limits=TradingLimits(),
    )

    assert decision.accepted is False
    assert "risk reward below minimum" in decision.conditions_failed
    assert "maximum open positions reached" in decision.conditions_failed
    assert "daily loss limit not reached" in decision.conditions_failed
    assert "weekly loss limit not reached" in decision.conditions_failed
    assert "consecutive loss limit not reached" in decision.conditions_failed
    assert "cooldown after loss has elapsed" in decision.conditions_failed


def test_state_machine_valid_invalid_pause_and_kill_switch_transitions() -> None:
    pending = transition(ExecutionState.FLAT, ExecutionEvent.SIGNAL_ACCEPTED)
    invalid = transition(ExecutionState.FLAT, ExecutionEvent.EXIT_CONFIRMED)
    paused = transition(ExecutionState.FLAT, ExecutionEvent.PAUSE)
    killed = transition(ExecutionState.FLAT, ExecutionEvent.KILL_SWITCH)

    assert pending.accepted is True
    assert pending.state == ExecutionState.LONG_PENDING
    assert invalid.accepted is False
    assert invalid.state == ExecutionState.FLAT
    assert paused.state == ExecutionState.PAUSED
    assert killed.state == ExecutionState.PAUSED


def test_state_machine_rejects_lifecycle_events_that_would_discard_active_state() -> None:
    pause_open = transition(ExecutionState.LONG_OPEN, ExecutionEvent.PAUSE)
    kill_open = transition(ExecutionState.LONG_OPEN, ExecutionEvent.KILL_SWITCH)
    error_open = transition(ExecutionState.LONG_OPEN, ExecutionEvent.ERROR)
    pause_error = transition(ExecutionState.ERROR, ExecutionEvent.PAUSE)

    assert pause_open == TransitionResult(ExecutionState.LONG_OPEN, False, "invalid transition")
    assert kill_open == TransitionResult(ExecutionState.LONG_OPEN, False, "invalid transition")
    assert error_open == TransitionResult(ExecutionState.LONG_OPEN, False, "invalid transition")
    assert pause_error == TransitionResult(ExecutionState.ERROR, False, "invalid transition")
