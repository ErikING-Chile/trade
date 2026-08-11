from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class ExecutionState(StrEnum):
    FLAT = "flat"
    LONG_PENDING = "long_pending"
    LONG_OPEN = "long_open"
    EXIT_PENDING = "exit_pending"
    PAUSED = "paused"
    ERROR = "error"


class ExecutionEvent(StrEnum):
    SIGNAL_ACCEPTED = "signal_accepted"
    ENTRY_CONFIRMED = "entry_confirmed"
    ENTRY_REJECTED = "entry_rejected"
    EXIT_REQUESTED = "exit_requested"
    EXIT_CONFIRMED = "exit_confirmed"
    PAUSE = "pause"
    RESUME = "resume"
    KILL_SWITCH = "kill_switch"
    ERROR = "error"
    RESET = "reset"


@dataclass(frozen=True)
class TransitionResult:
    state: ExecutionState
    accepted: bool
    reason: str


TRANSITIONS: dict[tuple[ExecutionState, ExecutionEvent], ExecutionState] = {
    (ExecutionState.FLAT, ExecutionEvent.SIGNAL_ACCEPTED): ExecutionState.LONG_PENDING,
    (ExecutionState.LONG_PENDING, ExecutionEvent.ENTRY_CONFIRMED): ExecutionState.LONG_OPEN,
    (ExecutionState.LONG_PENDING, ExecutionEvent.ENTRY_REJECTED): ExecutionState.FLAT,
    (ExecutionState.LONG_OPEN, ExecutionEvent.EXIT_REQUESTED): ExecutionState.EXIT_PENDING,
    (ExecutionState.EXIT_PENDING, ExecutionEvent.EXIT_CONFIRMED): ExecutionState.FLAT,
    (ExecutionState.FLAT, ExecutionEvent.PAUSE): ExecutionState.PAUSED,
    (ExecutionState.FLAT, ExecutionEvent.KILL_SWITCH): ExecutionState.PAUSED,
    (ExecutionState.FLAT, ExecutionEvent.ERROR): ExecutionState.ERROR,
    (ExecutionState.PAUSED, ExecutionEvent.RESUME): ExecutionState.FLAT,
    (ExecutionState.ERROR, ExecutionEvent.RESET): ExecutionState.FLAT,
}


def transition(state: ExecutionState, event: ExecutionEvent) -> TransitionResult:
    next_state = TRANSITIONS.get((state, event))
    if next_state is None:
        return TransitionResult(state, False, "invalid transition")
    return TransitionResult(next_state, True, "transition accepted")
