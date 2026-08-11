from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import uuid4


class PauseEventType(StrEnum):
    PAUSED = "paused"
    RESUMED = "resumed"


@dataclass(frozen=True)
class PauseEvent:
    event_id: str
    event_type: PauseEventType
    reason: str
    operator_label: str
    created_at: datetime


@dataclass(frozen=True)
class OperationalPauseState:
    paused: bool = False
    reason: str | None = None
    operator_label: str | None = None
    paused_at: datetime | None = None
    resumed_at: datetime | None = None
    updated_at: datetime | None = None
    history: tuple[PauseEvent, ...] = field(default_factory=tuple)


class LocalOperationalPauseRepository:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self._state = OperationalPauseState()
        if self.path is not None and self.path.exists():
            self._state = pause_state_from_dict(json.loads(self.path.read_text()))

    def get_state(self) -> OperationalPauseState:
        """Read-through: re-read the persisted pause file on every call so state
        written by another repository instance (e.g., the operator pause endpoint)
        is observed by the autopilot loop (RES-001). Falls back to the in-memory
        state when the file is absent or unreadable."""
        if self.path is None or not self.path.exists():
            return self._state
        try:
            return pause_state_from_dict(json.loads(self.path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError, KeyError):
            return self._state

    def pause(self, *, reason: str, operator_label: str) -> OperationalPauseState:
        now = datetime.now(UTC)
        event = PauseEvent(
            event_id=str(uuid4()),
            event_type=PauseEventType.PAUSED,
            reason=reason,
            operator_label=operator_label,
            created_at=now,
        )
        self._state = replace(
            self._state,
            paused=True,
            reason=reason,
            operator_label=operator_label,
            paused_at=now,
            updated_at=now,
            history=(*self._state.history, event),
        )
        self._persist()
        return self._state

    def resume(self, *, reason: str, operator_label: str) -> OperationalPauseState:
        now = datetime.now(UTC)
        event = PauseEvent(
            event_id=str(uuid4()),
            event_type=PauseEventType.RESUMED,
            reason=reason,
            operator_label=operator_label,
            created_at=now,
        )
        self._state = replace(
            self._state,
            paused=False,
            reason=None,
            operator_label=operator_label,
            resumed_at=now,
            updated_at=now,
            history=(*self._state.history, event),
        )
        self._persist()
        return self._state

    def _persist(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(pause_state_to_dict(self._state), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )


def pause_state_to_dict(state: OperationalPauseState) -> dict[str, Any]:
    return {
        "paused": state.paused,
        "reason": state.reason,
        "operator_label": state.operator_label,
        "paused_at": state.paused_at.isoformat() if state.paused_at else None,
        "resumed_at": state.resumed_at.isoformat() if state.resumed_at else None,
        "updated_at": state.updated_at.isoformat() if state.updated_at else None,
        "history": [pause_event_to_dict(event) for event in state.history],
    }


def pause_state_from_dict(payload: dict[str, Any]) -> OperationalPauseState:
    paused_at = payload.get("paused_at")
    resumed_at = payload.get("resumed_at")
    updated_at = payload.get("updated_at")
    return OperationalPauseState(
        paused=bool(payload.get("paused", False)),
        reason=str(payload["reason"]) if payload.get("reason") else None,
        operator_label=str(payload["operator_label"]) if payload.get("operator_label") else None,
        paused_at=datetime.fromisoformat(str(paused_at)) if paused_at else None,
        resumed_at=datetime.fromisoformat(str(resumed_at)) if resumed_at else None,
        updated_at=datetime.fromisoformat(str(updated_at)) if updated_at else None,
        history=tuple(pause_event_from_dict(item) for item in payload.get("history", [])),
    )


def pause_event_to_dict(event: PauseEvent) -> dict[str, Any]:
    return {
        "event_id": event.event_id,
        "event_type": event.event_type.value,
        "reason": event.reason,
        "operator_label": event.operator_label,
        "created_at": event.created_at.isoformat(),
    }


def pause_event_from_dict(payload: dict[str, Any]) -> PauseEvent:
    return PauseEvent(
        event_id=str(payload["event_id"]),
        event_type=PauseEventType(str(payload["event_type"])),
        reason=str(payload["reason"]),
        operator_label=str(payload["operator_label"]),
        created_at=datetime.fromisoformat(str(payload["created_at"])),
    )
