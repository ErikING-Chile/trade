from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import uuid4


class WorkflowType(StrEnum):
    OFFLINE_IMPORT = "offline_import"
    OFFLINE_BACKTEST = "offline_backtest"
    PAPER_OPERATION = "paper_operation"
    AUTOPILOT = "autopilot_operation"


class RunStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class RunOutcome(StrEnum):
    SUCCESS = "success"
    FAILURE = "failure"


@dataclass(frozen=True)
class RunRecord:
    run_id: str
    workflow_type: WorkflowType
    status: RunStatus
    config_fingerprint: str
    input_fingerprint: str
    provenance: dict[str, str]
    started_at: datetime
    ended_at: datetime | None = None
    outcome: RunOutcome | None = None
    summary: dict[str, Any] | None = None
    error: str | None = None


def fingerprint_payload(payload: object) -> str:
    encoded = json.dumps(payload, default=str, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


class LocalRunRecordRepository:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self._records: list[RunRecord] = []
        if self.path is not None and self.path.exists():
            self._records = [record_from_dict(item) for item in json.loads(self.path.read_text())]

    def start_run(
        self,
        *,
        workflow_type: WorkflowType,
        config_payload: object,
        input_payload: object,
        provenance: dict[str, str],
    ) -> RunRecord:
        record = RunRecord(
            run_id=str(uuid4()),
            workflow_type=workflow_type,
            status=RunStatus.RUNNING,
            config_fingerprint=fingerprint_payload(config_payload),
            input_fingerprint=fingerprint_payload(input_payload),
            provenance=dict(provenance),
            started_at=datetime.now(UTC),
        )
        self._records.append(record)
        self._persist()
        return record

    def complete_run(self, run_id: str, *, summary: dict[str, Any] | None = None) -> RunRecord:
        return self._finish_run(
            run_id,
            status=RunStatus.SUCCEEDED,
            outcome=RunOutcome.SUCCESS,
            summary=summary or {},
            error=None,
        )

    def fail_run(
        self,
        run_id: str,
        *,
        error: str,
        summary: dict[str, Any] | None = None,
    ) -> RunRecord:
        return self._finish_run(
            run_id,
            status=RunStatus.FAILED,
            outcome=RunOutcome.FAILURE,
            summary=summary or {},
            error=error,
        )

    def list_records(self) -> tuple[RunRecord, ...]:
        return tuple(self._records)

    def list_recent(self, limit: int = 20) -> tuple[RunRecord, ...]:
        ordered = sorted(self._records, key=lambda record: record.started_at, reverse=True)
        return tuple(ordered[:limit])

    def get_record(self, run_id: str) -> RunRecord | None:
        for record in self._records:
            if record.run_id == run_id:
                return record
        return None

    def _finish_run(
        self,
        run_id: str,
        *,
        status: RunStatus,
        outcome: RunOutcome,
        summary: dict[str, Any],
        error: str | None,
    ) -> RunRecord:
        for index, record in enumerate(self._records):
            if record.run_id == run_id:
                updated = replace(
                    record,
                    status=status,
                    outcome=outcome,
                    ended_at=datetime.now(UTC),
                    summary=summary,
                    error=error,
                )
                self._records[index] = updated
                self._persist()
                return updated
        msg = "run record not found"
        raise ValueError(msg)

    def _persist(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = [record_to_dict(record) for record in self._records]
        self.path.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )


def record_to_dict(record: RunRecord) -> dict[str, Any]:
    return {
        "run_id": record.run_id,
        "workflow_type": record.workflow_type.value,
        "status": record.status.value,
        "config_fingerprint": record.config_fingerprint,
        "input_fingerprint": record.input_fingerprint,
        "provenance": record.provenance,
        "started_at": record.started_at.isoformat(),
        "ended_at": record.ended_at.isoformat() if record.ended_at else None,
        "outcome": record.outcome.value if record.outcome else None,
        "summary": record.summary,
        "error": record.error,
    }


def record_from_dict(payload: dict[str, Any]) -> RunRecord:
    outcome = payload.get("outcome")
    ended_at = payload.get("ended_at")
    return RunRecord(
        run_id=str(payload["run_id"]),
        workflow_type=WorkflowType(str(payload["workflow_type"])),
        status=RunStatus(str(payload["status"])),
        config_fingerprint=str(payload["config_fingerprint"]),
        input_fingerprint=str(payload["input_fingerprint"]),
        provenance={str(key): str(value) for key, value in payload["provenance"].items()},
        started_at=datetime.fromisoformat(str(payload["started_at"])),
        ended_at=datetime.fromisoformat(str(ended_at)) if ended_at else None,
        outcome=RunOutcome(str(outcome)) if outcome else None,
        summary=payload.get("summary"),
        error=payload.get("error"),
    )
