from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlparse

import httpx

from trade_bot.core.config import BINANCE_SPOT_TESTNET_BASE_URL, Settings
from trade_bot.operations.approvals import LocalApprovalRepository
from trade_bot.operations.artifact_reviews import LocalArtifactReviewRepository
from trade_bot.operations.pause import LocalOperationalPauseRepository, OperationalPauseState
from trade_bot.operations.pre_testnet_readiness import evaluate_pre_testnet_readiness_package
from trade_bot.operations.read_only_connectivity_gate import (
    READ_ONLY_CONNECTIVITY_APPROVAL_TYPE,
    evaluate_read_only_connectivity_gate,
)
from trade_bot.operations.run_records import LocalRunRecordRepository
from trade_bot.operations.testnet_readiness import evaluate_testnet_readiness

READ_ONLY_CONNECTIVITY_RUNTIME_PHASE = "phase_28_read_only_testnet_connectivity"
READ_ONLY_CONNECTIVITY_OPERATIONS: dict[str, str] = {
    "ping": "/api/v3/ping",
    "server_time": "/api/v3/time",
    "exchange_info": "/api/v3/exchangeInfo?symbol=BTCUSDT",
}
READ_ONLY_CONNECTIVITY_AUDIT_KIND = "binance_spot_testnet_read_only_connectivity"
READ_ONLY_CONNECTIVITY_EXCHANGE_INFO_SYMBOL = "BTCUSDT"


class ReadOnlyConnectivityAttemptStatus(StrEnum):
    SUCCEEDED = "succeeded"
    BLOCKED = "blocked"
    RATE_LIMITED = "rate_limited"
    TIMEOUT = "timeout"
    NETWORK_ERROR = "network_error"
    HTTP_ERROR = "http_error"


@dataclass(frozen=True)
class ReadOnlyConnectivityAuditRecord:
    audit_id: str
    phase: str
    record_kind: str
    operation: str
    endpoint_host: str
    endpoint_path: str
    execution_mode: str
    status: ReadOnlyConnectivityAttemptStatus
    reason: str
    read_only_runtime_enabled: bool
    read_only_connectivity_gate_ready: bool
    pre_testnet_ready: bool
    runtime_testnet_ready: bool
    operational_pause_active: bool
    runtime_exchange_enabled: bool
    credential_values_used: bool
    timeout_seconds: float
    minimum_interval_seconds: float
    started_at: datetime
    completed_at: datetime
    duration_ms: int
    http_status_code: int | None = None
    response_size_bytes: int | None = None
    response_metadata: dict[str, Any] | None = None


@dataclass(frozen=True)
class ReadOnlyConnectivityAttemptResult:
    operation: str
    endpoint_host: str
    endpoint_path: str
    status: ReadOnlyConnectivityAttemptStatus
    reachable: bool
    runtime_exchange_enabled: bool
    credential_values_used: bool
    audit_record: ReadOnlyConnectivityAuditRecord
    audit_storage: dict[str, object] | None = None


class ReadOnlyConnectivityRuntimeError(RuntimeError):
    def __init__(
        self,
        *,
        message: str,
        audit_record: ReadOnlyConnectivityAuditRecord,
        status_code: int,
        audit_storage: dict[str, object] | None = None,
    ) -> None:
        self.audit_record = audit_record
        self.audit_storage = audit_storage
        self.status_code = status_code
        super().__init__(message)


ConnectivityTransport = Callable[[str, float], Awaitable[httpx.Response]]


class LocalReadOnlyConnectivityAuditRepository:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self._records: list[ReadOnlyConnectivityAuditRecord] = []
        self._degraded = False
        self._degraded_reason: str | None = None
        self._recovery_required = False
        self._recovery_kind: str | None = None
        self._recovery_reason: str | None = None
        self._quarantine_path: str | None = None
        self._fallback_sink_path: str | None = None
        self._storage_blocked = False
        self._load_recovery_marker()
        if self.path is not None and self.path.exists():
            try:
                payload = json.loads(self.path.read_text(encoding="utf-8"))
                self._records = [audit_record_from_dict(item) for item in payload]
            except (OSError, ValueError, TypeError) as exc:
                self._quarantine_unreadable_store(exc)
        self._load_fallback_records()

    def append(self, record: ReadOnlyConnectivityAuditRecord) -> ReadOnlyConnectivityAuditRecord:
        self._records.append(record)
        try:
            self._persist()
        except (OSError, ValueError, TypeError) as exc:
            self._capture_persist_failure(record, exc)
        else:
            self._clear_persist_failure_artifacts()
            self._clear_degraded_state()
        return record

    def list_records(self) -> tuple[ReadOnlyConnectivityAuditRecord, ...]:
        return tuple(self._records)

    def latest_record(self) -> ReadOnlyConnectivityAuditRecord | None:
        if not self._records:
            return None
        return max(self._records, key=lambda record: record.completed_at)

    def storage_status(self) -> dict[str, object] | None:
        if self.path is None:
            return None
        return {
            "storage_path_configured": True,
            "storage_path": str(self.path),
            "degraded": self._degraded,
            "reason": self._degraded_reason,
            "recovery_required": self._recovery_required,
            "recovery_kind": self._recovery_kind,
            "recovery_reason": self._recovery_reason,
            "quarantine_path": self._quarantine_path,
            "fallback_sink_path": self._fallback_sink_path,
            "record_count": len(self._records),
        }

    def _persist(self) -> None:
        if self.path is None:
            return
        if self._storage_blocked:
            msg = "audit store recovery is blocked until the quarantined corrupt file is reviewed"
            raise OSError(msg)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = [audit_record_to_dict(record) for record in self._records]
        self.path.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    def _load_recovery_marker(self) -> None:
        marker_path = self._recovery_marker_path()
        if marker_path is None or not marker_path.exists():
            return
        try:
            payload = json.loads(marker_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError) as exc:
            self._mark_degraded(f"audit store recovery metadata load failed: {exc}")
            return
        recovery_kind = payload.get("recovery_kind")
        recovery_reason = payload.get("recovery_reason")
        quarantine_path = payload.get("quarantine_path")
        fallback_sink_path = payload.get("fallback_sink_path")
        if not isinstance(recovery_reason, str):
            self._mark_degraded("audit store recovery metadata is invalid")
            return
        self._recovery_required = True
        self._recovery_kind = recovery_kind if isinstance(recovery_kind, str) else None
        self._recovery_reason = recovery_reason
        self._quarantine_path = quarantine_path if isinstance(quarantine_path, str) else None
        self._fallback_sink_path = (
            fallback_sink_path if isinstance(fallback_sink_path, str) else None
        )
        self._mark_degraded(recovery_reason)

    def _persist_recovery_marker(self) -> None:
        marker_path = self._recovery_marker_path()
        if marker_path is None or self._recovery_reason is None:
            return
        marker_path.parent.mkdir(parents=True, exist_ok=True)
        marker_path.write_text(
            json.dumps(
                {
                    "recovery_required": self._recovery_required,
                    "recovery_kind": self._recovery_kind,
                    "recovery_reason": self._recovery_reason,
                    "quarantine_path": self._quarantine_path,
                    "fallback_sink_path": self._fallback_sink_path,
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )

    def _recovery_marker_path(self) -> Path | None:
        if self.path is None:
            return None
        return self.path.with_name(f"{self.path.name}.recovery.json")

    def _fallback_sink_file_path(self) -> Path | None:
        if self.path is None:
            return None
        return self.path.with_name(f"{self.path.name}.persist-failures.jsonl")

    def _mark_degraded(self, reason: str) -> None:
        self._degraded = True
        self._degraded_reason = reason

    def _clear_degraded_state(self) -> None:
        if self._recovery_required:
            self._degraded = True
            self._degraded_reason = self._recovery_reason
            return
        self._degraded = False
        self._degraded_reason = None

    def _capture_persist_failure(
        self,
        record: ReadOnlyConnectivityAuditRecord,
        exc: OSError | ValueError | TypeError,
    ) -> None:
        reason = f"audit store persist failed: {exc}"
        self._recovery_required = True
        self._recovery_kind = "persist_failure"
        self._fallback_sink_path = None
        fallback_note = "fallback sink unavailable"
        fallback_path = self._fallback_sink_file_path()
        if fallback_path is not None:
            try:
                fallback_path.parent.mkdir(parents=True, exist_ok=True)
                with fallback_path.open("a", encoding="utf-8") as sink:
                    sink.write(json.dumps(audit_record_to_dict(record), sort_keys=True) + "\n")
                self._fallback_sink_path = str(fallback_path)
                fallback_note = f"record captured in fallback sink {fallback_path}"
            except OSError as sink_exc:
                fallback_note = f"fallback sink write failed: {sink_exc}"
        self._recovery_reason = f"{reason}; {fallback_note}; operator review required"
        self._mark_degraded(reason)
        try:
            self._persist_recovery_marker()
        except OSError:
            pass

    def _clear_persist_failure_artifacts(self) -> None:
        if self._recovery_kind != "persist_failure":
            return
        marker_path = self._recovery_marker_path()
        sink_path = self._fallback_sink_file_path()
        for path in (marker_path, sink_path):
            if path is None or not path.exists():
                continue
            try:
                path.unlink()
            except OSError:
                continue
        self._recovery_required = False
        self._recovery_kind = None
        self._recovery_reason = None
        self._fallback_sink_path = None

    def _load_fallback_records(self) -> None:
        fallback_path = self._fallback_sink_file_path()
        if fallback_path is None or not fallback_path.exists():
            return
        try:
            fallback_records = [
                audit_record_from_dict(json.loads(line))
                for line in fallback_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
        except (OSError, ValueError, TypeError) as exc:
            self._recovery_required = True
            self._recovery_kind = self._recovery_kind or "persist_failure"
            self._fallback_sink_path = str(fallback_path)
            self._recovery_reason = f"audit store fallback sink load failed: {exc}"
            self._mark_degraded(self._recovery_reason)
            return

        known_ids = {record.audit_id for record in self._records}
        for record in fallback_records:
            if record.audit_id not in known_ids:
                self._records.append(record)
                known_ids.add(record.audit_id)
        if fallback_records:
            self._recovery_required = True
            self._recovery_kind = self._recovery_kind or "persist_failure"
            self._fallback_sink_path = str(fallback_path)
            if self._recovery_reason is None:
                self._recovery_reason = (
                    f"audit store persist failed previously; {len(fallback_records)} record(s) "
                    f"remain in fallback sink {fallback_path}; operator review required"
                )
            self._mark_degraded(self._recovery_reason)

    def _quarantine_unreadable_store(self, exc: OSError | ValueError | TypeError) -> None:
        if self.path is None:
            self._mark_degraded(f"audit store load failed: {exc}")
            return
        reason = f"audit store load failed: {exc}"
        quarantine_path = self.path.with_name(
            f"{self.path.name}.corrupt-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ')}.bak"
        )
        try:
            self.path.replace(quarantine_path)
        except OSError as quarantine_exc:
            self._storage_blocked = True
            self._recovery_required = True
            self._recovery_kind = "corrupt_store"
            self._recovery_reason = (
                f"{reason}; corrupt audit file could not be quarantined: {quarantine_exc}"
            )
            self._mark_degraded(self._recovery_reason)
            self._persist_recovery_marker()
            return

        self._recovery_required = True
        self._recovery_kind = "corrupt_store"
        self._quarantine_path = str(quarantine_path)
        self._recovery_reason = (
            f"{reason}; corrupt audit file quarantined to {quarantine_path}; "
            "operator review required"
        )
        self._mark_degraded(self._recovery_reason)
        self._persist_recovery_marker()


async def run_read_only_connectivity_ping(
    settings: Settings,
    *,
    approvals: LocalApprovalRepository,
    artifact_reviews: LocalArtifactReviewRepository,
    runs: LocalRunRecordRepository,
    pause: LocalOperationalPauseRepository,
    audits: LocalReadOnlyConnectivityAuditRepository,
    ping_transport: ConnectivityTransport | None = None,
) -> ReadOnlyConnectivityAttemptResult:
    return await run_read_only_connectivity_operation(
        settings,
        operation="ping",
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        transport=ping_transport,
    )


async def run_read_only_connectivity_server_time(
    settings: Settings,
    *,
    approvals: LocalApprovalRepository,
    artifact_reviews: LocalArtifactReviewRepository,
    runs: LocalRunRecordRepository,
    pause: LocalOperationalPauseRepository,
    audits: LocalReadOnlyConnectivityAuditRepository,
    server_time_transport: ConnectivityTransport | None = None,
) -> ReadOnlyConnectivityAttemptResult:
    return await run_read_only_connectivity_operation(
        settings,
        operation="server_time",
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        transport=server_time_transport,
    )


async def run_read_only_connectivity_exchange_info(
    settings: Settings,
    *,
    approvals: LocalApprovalRepository,
    artifact_reviews: LocalArtifactReviewRepository,
    runs: LocalRunRecordRepository,
    pause: LocalOperationalPauseRepository,
    audits: LocalReadOnlyConnectivityAuditRepository,
    exchange_info_transport: ConnectivityTransport | None = None,
) -> ReadOnlyConnectivityAttemptResult:
    return await run_read_only_connectivity_operation(
        settings,
        operation="exchange_info",
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        transport=exchange_info_transport,
    )


async def run_read_only_connectivity_operation(
    settings: Settings,
    *,
    operation: str,
    approvals: LocalApprovalRepository,
    artifact_reviews: LocalArtifactReviewRepository,
    runs: LocalRunRecordRepository,
    pause: LocalOperationalPauseRepository,
    audits: LocalReadOnlyConnectivityAuditRepository,
    transport: ConnectivityTransport | None = None,
) -> ReadOnlyConnectivityAttemptResult:
    runtime_settings = settings.read_only_connectivity_runtime
    endpoint_path = READ_ONLY_CONNECTIVITY_OPERATIONS.get(operation)
    parsed_base_url = urlparse(BINANCE_SPOT_TESTNET_BASE_URL)
    host = parsed_base_url.netloc.lower()
    if endpoint_path is None:
        endpoint_path = "/unconfigured"
    endpoint_url = BINANCE_SPOT_TESTNET_BASE_URL + endpoint_path
    pause_state = pause.get_state()
    active_testnet_approvals = approvals.active_scopes("testnet_readiness")
    active_pre_testnet_approvals = approvals.active_scopes("pre_testnet_readiness")
    active_connectivity_approvals = approvals.active_scopes(READ_ONLY_CONNECTIVITY_APPROVAL_TYPE)
    approved_artifact_digests = artifact_reviews.approved_digests()
    testnet_report = evaluate_testnet_readiness(
        settings,
        approved_criteria=active_testnet_approvals,
        approved_artifact_digests=approved_artifact_digests,
    )
    pre_testnet_package = evaluate_pre_testnet_readiness_package(
        settings,
        active_approval_scopes=active_pre_testnet_approvals,
        runtime_testnet_approval_scopes=active_testnet_approvals,
        runtime_testnet_artifact_digests=approved_artifact_digests,
        pause_state=pause_state,
        run_records=runs.list_records(),
    )
    connectivity_gate = evaluate_read_only_connectivity_gate(
        active_approval_scopes=active_connectivity_approvals
    )

    blocked_reason = _blocked_reason(
        settings=settings,
        operation=operation,
        host=host,
        pause_state=pause_state,
        pre_testnet_ready=pre_testnet_package.ready,
        runtime_testnet_ready=testnet_report.ready,
        read_only_connectivity_gate_ready=connectivity_gate.ready,
    )
    if blocked_reason is not None:
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                host=host,
                endpoint_path=endpoint_path,
                status=ReadOnlyConnectivityAttemptStatus.BLOCKED,
                reason=blocked_reason,
                pre_testnet_ready=pre_testnet_package.ready,
                runtime_testnet_ready=testnet_report.ready,
                read_only_connectivity_gate_ready=connectivity_gate.ready,
                pause_state=pause_state,
                started_at=datetime.now(UTC),
                completed_at=datetime.now(UTC),
                duration_ms=0,
            )
        )
        raise ReadOnlyConnectivityRuntimeError(
            message=blocked_reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=403,
        )

    if _is_rate_limited(audits.latest_record(), runtime_settings.minimum_interval_seconds):
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                host=host,
                endpoint_path=endpoint_path,
                status=ReadOnlyConnectivityAttemptStatus.RATE_LIMITED,
                reason=(
                    f"Read-only connectivity {operation} is locally rate-limited; wait for the "
                    "minimum interval before retrying"
                ),
                pre_testnet_ready=pre_testnet_package.ready,
                runtime_testnet_ready=testnet_report.ready,
                read_only_connectivity_gate_ready=connectivity_gate.ready,
                pause_state=pause_state,
                started_at=datetime.now(UTC),
                completed_at=datetime.now(UTC),
                duration_ms=0,
            )
        )
        raise ReadOnlyConnectivityRuntimeError(
            message=record.reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=429,
        )

    started_at = datetime.now(UTC)
    transport = transport or _default_connectivity_transport
    try:
        response = await transport(endpoint_url, runtime_settings.timeout_seconds)
    except httpx.TimeoutException as exc:
        completed_at = datetime.now(UTC)
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                host=host,
                endpoint_path=endpoint_path,
                status=ReadOnlyConnectivityAttemptStatus.TIMEOUT,
                reason=f"Read-only connectivity {operation} timed out and failed closed",
                pre_testnet_ready=pre_testnet_package.ready,
                runtime_testnet_ready=testnet_report.ready,
                read_only_connectivity_gate_ready=connectivity_gate.ready,
                pause_state=pause_state,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=_duration_ms(started_at, completed_at),
            )
        )
        raise ReadOnlyConnectivityRuntimeError(
            message=str(exc),
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=504,
        ) from exc
    except httpx.HTTPError as exc:
        completed_at = datetime.now(UTC)
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                host=host,
                endpoint_path=endpoint_path,
                status=ReadOnlyConnectivityAttemptStatus.NETWORK_ERROR,
                reason=f"Read-only connectivity {operation} failed with a network error",
                pre_testnet_ready=pre_testnet_package.ready,
                runtime_testnet_ready=testnet_report.ready,
                read_only_connectivity_gate_ready=connectivity_gate.ready,
                pause_state=pause_state,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=_duration_ms(started_at, completed_at),
            )
        )
        raise ReadOnlyConnectivityRuntimeError(
            message=str(exc),
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=502,
        ) from exc

    completed_at = datetime.now(UTC)
    duration_ms = _duration_ms(started_at, completed_at)
    response_metadata: dict[str, Any] | None = None
    if response.status_code // 100 != 2:
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                host=host,
                endpoint_path=endpoint_path,
                status=ReadOnlyConnectivityAttemptStatus.HTTP_ERROR,
                reason=(
                    f"Read-only connectivity {operation} returned a non-success HTTP status"
                ),
                pre_testnet_ready=pre_testnet_package.ready,
                runtime_testnet_ready=testnet_report.ready,
                read_only_connectivity_gate_ready=connectivity_gate.ready,
                pause_state=pause_state,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=duration_ms,
                http_status_code=response.status_code,
                response_size_bytes=len(response.content),
                response_metadata=response_metadata,
            )
        )
        raise ReadOnlyConnectivityRuntimeError(
            message=record.reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=502,
        )

    try:
        response_metadata = _response_metadata_for_operation(operation, response)
    except ValueError as exc:
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                host=host,
                endpoint_path=endpoint_path,
                status=ReadOnlyConnectivityAttemptStatus.HTTP_ERROR,
                reason=str(exc),
                pre_testnet_ready=pre_testnet_package.ready,
                runtime_testnet_ready=testnet_report.ready,
                read_only_connectivity_gate_ready=connectivity_gate.ready,
                pause_state=pause_state,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=duration_ms,
                http_status_code=response.status_code,
                response_size_bytes=len(response.content),
            )
        )
        raise ReadOnlyConnectivityRuntimeError(
            message=str(exc),
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=502,
        ) from exc

    record = audits.append(
        _build_audit_record(
            settings=settings,
            operation=operation,
            host=host,
            endpoint_path=endpoint_path,
            status=ReadOnlyConnectivityAttemptStatus.SUCCEEDED,
            reason=_success_reason(operation),
            pre_testnet_ready=pre_testnet_package.ready,
            runtime_testnet_ready=testnet_report.ready,
            read_only_connectivity_gate_ready=connectivity_gate.ready,
            pause_state=pause_state,
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=duration_ms,
            http_status_code=response.status_code,
            response_size_bytes=len(response.content),
            response_metadata=response_metadata,
        )
    )
    return ReadOnlyConnectivityAttemptResult(
        operation=operation,
        endpoint_host=host,
        endpoint_path=endpoint_path,
        status=ReadOnlyConnectivityAttemptStatus.SUCCEEDED,
        reachable=True,
        runtime_exchange_enabled=False,
        credential_values_used=False,
        audit_record=record,
        audit_storage=audits.storage_status(),
    )


def audit_record_to_dict(record: ReadOnlyConnectivityAuditRecord) -> dict[str, Any]:
    return {
        "audit_id": record.audit_id,
        "phase": record.phase,
        "record_kind": record.record_kind,
        "operation": record.operation,
        "endpoint_host": record.endpoint_host,
        "endpoint_path": record.endpoint_path,
        "execution_mode": record.execution_mode,
        "status": record.status.value,
        "reason": record.reason,
        "read_only_runtime_enabled": record.read_only_runtime_enabled,
        "read_only_connectivity_gate_ready": record.read_only_connectivity_gate_ready,
        "pre_testnet_ready": record.pre_testnet_ready,
        "runtime_testnet_ready": record.runtime_testnet_ready,
        "operational_pause_active": record.operational_pause_active,
        "runtime_exchange_enabled": record.runtime_exchange_enabled,
        "credential_values_used": record.credential_values_used,
        "timeout_seconds": record.timeout_seconds,
        "minimum_interval_seconds": record.minimum_interval_seconds,
        "started_at": record.started_at.isoformat(),
        "completed_at": record.completed_at.isoformat(),
        "duration_ms": record.duration_ms,
        "http_status_code": record.http_status_code,
        "response_size_bytes": record.response_size_bytes,
        "response_metadata": record.response_metadata,
    }


def audit_record_from_dict(payload: dict[str, Any]) -> ReadOnlyConnectivityAuditRecord:
    return ReadOnlyConnectivityAuditRecord(
        audit_id=str(payload["audit_id"]),
        phase=str(payload["phase"]),
        record_kind=str(payload["record_kind"]),
        operation=str(payload["operation"]),
        endpoint_host=str(payload["endpoint_host"]),
        endpoint_path=str(payload["endpoint_path"]),
        execution_mode=str(payload["execution_mode"]),
        status=ReadOnlyConnectivityAttemptStatus(str(payload["status"])),
        reason=str(payload["reason"]),
        read_only_runtime_enabled=bool(payload["read_only_runtime_enabled"]),
        read_only_connectivity_gate_ready=bool(payload["read_only_connectivity_gate_ready"]),
        pre_testnet_ready=bool(payload["pre_testnet_ready"]),
        runtime_testnet_ready=bool(payload["runtime_testnet_ready"]),
        operational_pause_active=bool(payload["operational_pause_active"]),
        runtime_exchange_enabled=bool(payload["runtime_exchange_enabled"]),
        credential_values_used=bool(payload["credential_values_used"]),
        timeout_seconds=float(payload["timeout_seconds"]),
        minimum_interval_seconds=float(payload["minimum_interval_seconds"]),
        started_at=datetime.fromisoformat(str(payload["started_at"])),
        completed_at=datetime.fromisoformat(str(payload["completed_at"])),
        duration_ms=int(payload["duration_ms"]),
        http_status_code=(
            int(payload["http_status_code"])
            if payload.get("http_status_code") is not None
            else None
        ),
        response_size_bytes=(
            int(payload["response_size_bytes"])
            if payload.get("response_size_bytes") is not None
            else None
        ),
        response_metadata=(
            dict(payload["response_metadata"])
            if isinstance(payload.get("response_metadata"), dict)
            else None
        ),
    )


def read_only_connectivity_attempt_result_to_dict(
    result: ReadOnlyConnectivityAttemptResult,
) -> dict[str, Any]:
    payload = {
        "operation": result.operation,
        "endpoint_host": result.endpoint_host,
        "endpoint_path": result.endpoint_path,
        "status": result.status.value,
        "reachable": result.reachable,
        "runtime_exchange_enabled": result.runtime_exchange_enabled,
        "credential_values_used": result.credential_values_used,
        "audit_record": audit_record_to_dict(result.audit_record),
        "audit_storage": result.audit_storage,
    }
    if result.operation == "exchange_info" and result.audit_record.response_metadata is not None:
        payload["market_metadata"] = result.audit_record.response_metadata
    return payload


async def _default_connectivity_transport(url: str, timeout_seconds: float) -> httpx.Response:
    async with httpx.AsyncClient(timeout=timeout_seconds, follow_redirects=False) as client:
        return await client.get(url)


def _blocked_reason(
    *,
    settings: Settings,
    operation: str,
    host: str,
    pause_state: OperationalPauseState,
    pre_testnet_ready: bool,
    runtime_testnet_ready: bool,
    read_only_connectivity_gate_ready: bool,
) -> str | None:
    if settings.read_only_connectivity_runtime.enabled is False:
        return "Read-only connectivity runtime enablement is disabled"
    if operation not in settings.read_only_connectivity_runtime.available_operations:
        return f"Read-only connectivity {operation} is not in the approved Phase 28 allowlist"
    if settings.execution_mode != "testnet":
        return f"Read-only connectivity {operation} requires EXECUTION_MODE=testnet"
    if (
        host != "testnet.binance.vision"
        or settings.binance_base_url != BINANCE_SPOT_TESTNET_BASE_URL
    ):
        return (
            f"Read-only connectivity {operation} requires the exact bounded Binance spot "
            "testnet base URL"
        )
    if pause_state.paused:
        return "Operational pause is active"
    if not pre_testnet_ready:
        return "Pre-testnet readiness gate is not satisfied"
    if not runtime_testnet_ready:
        return "Runtime testnet readiness gate is not satisfied"
    if not read_only_connectivity_gate_ready:
        return "Read-only connectivity approval gate is not satisfied"
    return None


def _is_rate_limited(
    latest_record: ReadOnlyConnectivityAuditRecord | None,
    minimum_interval_seconds: float,
) -> bool:
    if latest_record is None:
        return False
    threshold = latest_record.completed_at + timedelta(seconds=minimum_interval_seconds)
    return datetime.now(UTC) < threshold


def _build_audit_record(
    *,
    settings: Settings,
    operation: str,
    host: str,
    endpoint_path: str,
    status: ReadOnlyConnectivityAttemptStatus,
    reason: str,
    pre_testnet_ready: bool,
    runtime_testnet_ready: bool,
    read_only_connectivity_gate_ready: bool,
    pause_state: OperationalPauseState,
    started_at: datetime,
    completed_at: datetime,
    duration_ms: int,
    http_status_code: int | None = None,
    response_size_bytes: int | None = None,
    response_metadata: dict[str, Any] | None = None,
) -> ReadOnlyConnectivityAuditRecord:
    return ReadOnlyConnectivityAuditRecord(
        audit_id=f"readonly-{started_at.timestamp():.6f}",
        phase=READ_ONLY_CONNECTIVITY_RUNTIME_PHASE,
        record_kind=READ_ONLY_CONNECTIVITY_AUDIT_KIND,
        operation=operation,
        endpoint_host=host,
        endpoint_path=endpoint_path,
        execution_mode=settings.execution_mode,
        status=status,
        reason=reason,
        read_only_runtime_enabled=settings.read_only_connectivity_runtime.enabled,
        read_only_connectivity_gate_ready=read_only_connectivity_gate_ready,
        pre_testnet_ready=pre_testnet_ready,
        runtime_testnet_ready=runtime_testnet_ready,
        operational_pause_active=pause_state.paused,
        runtime_exchange_enabled=False,
        credential_values_used=False,
        timeout_seconds=settings.read_only_connectivity_runtime.timeout_seconds,
        minimum_interval_seconds=settings.read_only_connectivity_runtime.minimum_interval_seconds,
        started_at=started_at,
        completed_at=completed_at,
        duration_ms=duration_ms,
        http_status_code=http_status_code,
        response_size_bytes=response_size_bytes,
        response_metadata=response_metadata,
    )


def _duration_ms(started_at: datetime, completed_at: datetime) -> int:
    return max(0, int((completed_at - started_at).total_seconds() * 1000))


def _success_reason(operation: str) -> str:
    if operation == "exchange_info":
        return (
            "Unauthenticated Binance spot testnet exchange_info succeeded; the response is "
            "limited to sanitized BTCUSDT symbol metadata and excludes the broader exchange "
            "catalog, credentials, orders, and account endpoints"
        )
    if operation == "server_time":
        return (
            "Unauthenticated Binance spot testnet server_time succeeded; the response is limited "
            "to exchange clock metadata and uses no credentials, orders, or account endpoints"
        )
    return (
        "Unauthenticated Binance spot testnet ping succeeded; ping remains the safer first proof "
        "because it requires no credentials and returns no account or trading data"
    )


def _response_metadata_for_operation(
    operation: str, response: httpx.Response
) -> dict[str, Any] | None:
    if operation == "exchange_info":
        return _exchange_info_response_metadata(response)
    if operation != "server_time":
        return None
    payload = response.json()
    server_time = payload.get("serverTime")
    if not isinstance(server_time, int):
        raise ValueError(
            "Read-only connectivity server_time returned an invalid serverTime payload"
        )
    return {"server_time_epoch_ms": server_time}


def _exchange_info_response_metadata(response: httpx.Response) -> dict[str, Any]:
    payload = response.json()
    symbols = payload.get("symbols")
    if not isinstance(symbols, list) or len(symbols) != 1 or not isinstance(symbols[0], dict):
        raise ValueError(
            "Read-only connectivity exchange_info returned an invalid bounded symbols payload"
        )

    symbol_payload = cast("dict[str, Any]", symbols[0])
    symbol = symbol_payload.get("symbol")
    status = symbol_payload.get("status")
    base_asset = symbol_payload.get("baseAsset")
    quote_asset = symbol_payload.get("quoteAsset")
    base_asset_precision = symbol_payload.get("baseAssetPrecision")
    quote_asset_precision = symbol_payload.get("quoteAssetPrecision")
    filters = symbol_payload.get("filters")

    if (
        symbol != READ_ONLY_CONNECTIVITY_EXCHANGE_INFO_SYMBOL
        or not isinstance(status, str)
        or not isinstance(base_asset, str)
        or not isinstance(quote_asset, str)
        or not isinstance(base_asset_precision, int)
        or not isinstance(quote_asset_precision, int)
        or not isinstance(filters, list)
    ):
        raise ValueError(
            "Read-only connectivity exchange_info returned invalid BTCUSDT symbol metadata"
        )

    price_filter = _find_exchange_info_filter(filters, "PRICE_FILTER")
    lot_size_filter = _find_exchange_info_filter(filters, "LOT_SIZE")
    min_notional_filter = _find_exchange_info_filter(filters, "MIN_NOTIONAL")

    return {
        "symbol": symbol,
        "status": status,
        "base_asset": base_asset,
        "quote_asset": quote_asset,
        "base_asset_precision": base_asset_precision,
        "quote_asset_precision": quote_asset_precision,
        "price_filter": {
            "min_price": _require_filter_string(price_filter, "minPrice"),
            "max_price": _require_filter_string(price_filter, "maxPrice"),
            "tick_size": _require_filter_string(price_filter, "tickSize"),
        },
        "lot_size_filter": {
            "min_qty": _require_filter_string(lot_size_filter, "minQty"),
            "max_qty": _require_filter_string(lot_size_filter, "maxQty"),
            "step_size": _require_filter_string(lot_size_filter, "stepSize"),
        },
        "min_notional_filter": {
            "min_notional": _require_filter_string(min_notional_filter, "minNotional"),
            "apply_to_market": _require_filter_bool(min_notional_filter, "applyToMarket"),
        },
    }


def _find_exchange_info_filter(filters: list[Any], filter_type: str) -> dict[str, Any]:
    for item in filters:
        if isinstance(item, dict) and item.get("filterType") == filter_type:
            return cast("dict[str, Any]", item)
    raise ValueError(
        f"Read-only connectivity exchange_info is missing required {filter_type} metadata"
    )


def _require_filter_string(filter_payload: dict[str, Any], key: str) -> str:
    value = filter_payload.get(key)
    if not isinstance(value, str):
        raise ValueError(
            f"Read-only connectivity exchange_info returned invalid {key} filter metadata"
        )
    return value


def _require_filter_bool(filter_payload: dict[str, Any], key: str) -> bool:
    value = filter_payload.get(key)
    if not isinstance(value, bool):
        raise ValueError(
            f"Read-only connectivity exchange_info returned invalid {key} filter metadata"
        )
    return value
