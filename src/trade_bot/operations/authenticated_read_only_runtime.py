from __future__ import annotations

import hmac
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from hashlib import sha256
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlencode, urlparse

import httpx

from trade_bot.core.config import BINANCE_SPOT_TESTNET_BASE_URL, Settings
from trade_bot.operations.approvals import LocalApprovalRepository
from trade_bot.operations.artifact_reviews import LocalArtifactReviewRepository
from trade_bot.operations.authenticated_account_shape import (
    AUTHENTICATED_ACCOUNT_SHAPE_SCHEMA_VERSION,
)
from trade_bot.operations.authenticated_read_only_gate import (
    AUTHENTICATED_READ_ONLY_APPROVAL_TYPE,
    evaluate_authenticated_read_only_gate,
)
from trade_bot.operations.authenticated_runtime_preflight import (
    AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVAL_TYPE,
    evaluate_authenticated_runtime_preflight,
)
from trade_bot.operations.authenticated_transport_boundary import (
    AUTHENTICATED_TRANSPORT_APPROVAL_TYPE,
    evaluate_authenticated_transport_boundary,
)
from trade_bot.operations.authenticated_transport_runtime_gate import (
    AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE,
    evaluate_authenticated_transport_runtime_gate,
)
from trade_bot.operations.pause import LocalOperationalPauseRepository, OperationalPauseState
from trade_bot.operations.pre_testnet_readiness import evaluate_pre_testnet_readiness_package
from trade_bot.operations.run_records import LocalRunRecordRepository
from trade_bot.operations.signed_request_time import (
    ServerTimeTransport,
    SignedRequestTimeSyncError,
    resolve_signed_request_timestamp,
)
from trade_bot.operations.testnet_readiness import evaluate_testnet_readiness

AUTHENTICATED_READ_ONLY_RUNTIME_PHASE = "phase_37_authenticated_account_snapshot_hardening"
AUTHENTICATED_READ_ONLY_RUNTIME_AUDIT_KIND = "binance_spot_testnet_authenticated_read_only"
AUTHENTICATED_READ_ONLY_RUNTIME_OPERATIONS: dict[str, str] = {
    "account_snapshot": "/api/v3/account"
}
AUTHENTICATED_ACCOUNT_ASSET_SCOPE = frozenset({"BTC", "USDT"})
AUTHENTICATED_ACCOUNT_ALLOWED_PERMISSION_SCOPE = frozenset({"SPOT"})
AUTHENTICATED_ACCOUNT_REQUIRED_TOP_LEVEL_FIELDS = frozenset(
    {"accountType", "permissions", "balances", "updateTime"}
)
AUTHENTICATED_ACCOUNT_ALLOWED_TOP_LEVEL_FIELDS = (
    AUTHENTICATED_ACCOUNT_REQUIRED_TOP_LEVEL_FIELDS
    | {
        "uid",
        "accountAlias",
        "makerCommission",
        "takerCommission",
        "buyerCommission",
        "sellerCommission",
        "commissionRates",
        "canDeposit",
        "canWithdraw",
        "canTrade",
        "brokered",
        "requireSelfTradePrevention",
        "preventSor",
    }
)
AUTHENTICATED_ACCOUNT_ALLOWED_BALANCE_FIELDS = frozenset({"asset", "free", "locked"})


class AuthenticatedReadOnlyAttemptStatus(StrEnum):
    SUCCEEDED = "succeeded"
    BLOCKED = "blocked"
    RATE_LIMITED = "rate_limited"
    TIMEOUT = "timeout"
    NETWORK_ERROR = "network_error"
    HTTP_ERROR = "http_error"
    AUTH_FAILURE = "auth_failure"
    SIGNING_ERROR = "signing_error"
    MAPPING_ERROR = "mapping_error"


@dataclass(frozen=True)
class AuthenticatedReadOnlyAuditRecord:
    audit_id: str
    phase: str
    record_kind: str
    operation: str
    endpoint_host: str
    endpoint_path: str
    execution_mode: str
    status: AuthenticatedReadOnlyAttemptStatus
    reason: str
    authenticated_read_only_runtime_enabled: bool
    authenticated_read_only_gate_ready: bool
    authenticated_transport_boundary_ready: bool
    authenticated_transport_runtime_gate_ready: bool
    authenticated_runtime_preflight_ready: bool
    pre_testnet_ready: bool
    runtime_testnet_ready: bool
    operational_pause_active: bool
    runtime_exchange_enabled: bool
    credential_values_used: bool
    signing_used: bool
    timeout_seconds: float
    minimum_interval_seconds: float
    recv_window_ms: int
    started_at: datetime
    completed_at: datetime
    duration_ms: int
    http_status_code: int | None = None
    response_size_bytes: int | None = None
    response_metadata: dict[str, Any] | None = None


@dataclass(frozen=True)
class AuthenticatedReadOnlyAttemptResult:
    operation: str
    endpoint_host: str
    endpoint_path: str
    status: AuthenticatedReadOnlyAttemptStatus
    runtime_exchange_enabled: bool
    credential_values_used: bool
    signing_used: bool
    snapshot: dict[str, object]
    audit_record: AuthenticatedReadOnlyAuditRecord
    audit_storage: dict[str, object] | None = None


class AuthenticatedReadOnlyRuntimeError(RuntimeError):
    def __init__(
        self,
        *,
        message: str,
        audit_record: AuthenticatedReadOnlyAuditRecord,
        status_code: int,
        audit_storage: dict[str, object] | None = None,
    ) -> None:
        self.audit_record = audit_record
        self.audit_storage = audit_storage
        self.status_code = status_code
        super().__init__(message)


class AuthenticatedReadOnlySigningError(ValueError):
    def __init__(self, message: str, *, audit_metadata: dict[str, object] | None = None) -> None:
        self.audit_metadata = audit_metadata
        super().__init__(message)


class AuthenticatedAccountSnapshotMappingError(ValueError):
    def __init__(self, message: str, *, metadata: dict[str, object] | None = None) -> None:
        self.metadata = metadata or {}
        super().__init__(message)


AuthenticatedReadOnlyTransport = Callable[
    [str, Mapping[str, str], float], Awaitable[httpx.Response]
]


class LocalAuthenticatedReadOnlyAuditRepository:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self._records: list[AuthenticatedReadOnlyAuditRecord] = []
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
                self._records = [
                    authenticated_audit_record_from_dict(json.loads(line))
                    for line in self.path.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
            except (OSError, ValueError, TypeError) as exc:
                self._quarantine_unreadable_store(exc)
        self._load_fallback_records()

    def append(self, record: AuthenticatedReadOnlyAuditRecord) -> AuthenticatedReadOnlyAuditRecord:
        self._records.append(record)
        try:
            self._persist(record)
        except (OSError, ValueError, TypeError) as exc:
            self._capture_persist_failure(record, exc)
        else:
            self._clear_persist_failure_artifacts()
            self._clear_degraded_state()
        return record

    def list_records(self) -> tuple[AuthenticatedReadOnlyAuditRecord, ...]:
        return tuple(self._records)

    def latest_record(self) -> AuthenticatedReadOnlyAuditRecord | None:
        if not self._records:
            return None
        return max(self._records, key=lambda record: record.completed_at)

    def rate_limit_anchor(self) -> datetime | None:
        latest_record = self.latest_record()
        if latest_record is not None:
            return latest_record.completed_at
        if self._recovery_required or self._degraded:
            return datetime.now(UTC)
        return None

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

    def _persist(self, record: AuthenticatedReadOnlyAuditRecord) -> None:
        if self.path is None:
            return
        if self._storage_blocked:
            msg = "audit store recovery is blocked until the quarantined corrupt file is reviewed"
            raise OSError(msg)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        del record
        payload = "\n".join(
            json.dumps(authenticated_audit_record_to_dict(item), sort_keys=True)
            for item in self._records
        )
        self.path.write_text(f"{payload}\n", encoding="utf-8")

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
        record: AuthenticatedReadOnlyAuditRecord,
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
                    sink.write(
                        json.dumps(authenticated_audit_record_to_dict(record), sort_keys=True)
                    )
                    sink.write("\n")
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
                authenticated_audit_record_from_dict(json.loads(line))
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


async def run_authenticated_account_snapshot(
    settings: Settings,
    *,
    approvals: LocalApprovalRepository,
    artifact_reviews: LocalArtifactReviewRepository,
    runs: LocalRunRecordRepository,
    pause: LocalOperationalPauseRepository,
    audits: LocalAuthenticatedReadOnlyAuditRepository,
    transport: AuthenticatedReadOnlyTransport | None = None,
    server_time_transport: ServerTimeTransport | None = None,
) -> AuthenticatedReadOnlyAttemptResult:
    runtime_settings = settings.authenticated_read_only_runtime
    operation = "account_snapshot"
    endpoint_path = AUTHENTICATED_READ_ONLY_RUNTIME_OPERATIONS[operation]
    host = urlparse(BINANCE_SPOT_TESTNET_BASE_URL).netloc.lower()
    pause_state = pause.get_state()
    approved_artifact_digests = artifact_reviews.approved_digests()
    active_testnet_approvals = approvals.active_scopes("testnet_readiness")
    active_pre_testnet_approvals = approvals.active_scopes("pre_testnet_readiness")
    active_authenticated_read_only_approvals = approvals.active_scopes(
        AUTHENTICATED_READ_ONLY_APPROVAL_TYPE
    )
    active_authenticated_transport_approvals = approvals.active_scopes(
        AUTHENTICATED_TRANSPORT_APPROVAL_TYPE
    )
    active_authenticated_transport_runtime_approvals = approvals.active_scopes(
        AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE
    )
    active_authenticated_runtime_preflight_approvals = approvals.active_scopes(
        AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVAL_TYPE
    )
    runtime_testnet_report = evaluate_testnet_readiness(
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
    authenticated_read_only_gate = evaluate_authenticated_read_only_gate(
        active_approval_scopes=active_authenticated_read_only_approvals
    )
    authenticated_transport_boundary = evaluate_authenticated_transport_boundary(
        active_approval_scopes=active_authenticated_transport_approvals
    )
    authenticated_transport_runtime_gate = evaluate_authenticated_transport_runtime_gate(
        active_approval_scopes=active_authenticated_transport_runtime_approvals,
        authenticated_read_only_gate_ready=authenticated_read_only_gate.ready,
        authenticated_transport_boundary_ready=authenticated_transport_boundary.ready,
    )
    authenticated_runtime_preflight = evaluate_authenticated_runtime_preflight(
        binance_base_url=settings.binance_base_url,
        active_approval_scopes=active_authenticated_runtime_preflight_approvals,
        approved_artifact_review_present=bool(approved_artifact_digests),
        authenticated_transport_runtime_gate_ready=authenticated_transport_runtime_gate.ready,
        authenticated_transport_runtime_gate_approved=(
            "explicit_human_authenticated_transport_runtime_gate_approval_recorded"
            in active_authenticated_transport_runtime_approvals
        ),
        authenticated_transport_boundary_ready=authenticated_transport_boundary.ready,
        authenticated_account_shape_approved=(
            "phase30_account_shape_reviewed" in active_authenticated_transport_runtime_approvals
        ),
    )

    blocked_reason = _blocked_reason(
        settings=settings,
        pause_state=pause_state,
        pre_testnet_ready=pre_testnet_package.ready,
        runtime_testnet_ready=runtime_testnet_report.ready,
        authenticated_read_only_gate_ready=authenticated_read_only_gate.ready,
        authenticated_transport_boundary_ready=authenticated_transport_boundary.ready,
        authenticated_transport_runtime_gate_ready=authenticated_transport_runtime_gate.ready,
        authenticated_runtime_preflight_ready=authenticated_runtime_preflight.ready,
    )
    if blocked_reason is not None:
        started_at = datetime.now(UTC)
        record = audits.append(
            _build_audit_record(
                settings=settings,
                endpoint_host=host,
                endpoint_path=endpoint_path,
                status=AuthenticatedReadOnlyAttemptStatus.BLOCKED,
                reason=blocked_reason,
                authenticated_read_only_gate_ready=authenticated_read_only_gate.ready,
                authenticated_transport_boundary_ready=authenticated_transport_boundary.ready,
                authenticated_transport_runtime_gate_ready=authenticated_transport_runtime_gate.ready,
                authenticated_runtime_preflight_ready=authenticated_runtime_preflight.ready,
                pre_testnet_ready=pre_testnet_package.ready,
                runtime_testnet_ready=runtime_testnet_report.ready,
                pause_state=pause_state,
                started_at=started_at,
                completed_at=started_at,
                duration_ms=0,
                credential_values_used=False,
                signing_used=False,
            )
        )
        raise AuthenticatedReadOnlyRuntimeError(
            message=blocked_reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=403,
        )

    if _is_rate_limited(audits.rate_limit_anchor(), runtime_settings.minimum_interval_seconds):
        started_at = datetime.now(UTC)
        record = audits.append(
            _build_audit_record(
                settings=settings,
                endpoint_host=host,
                endpoint_path=endpoint_path,
                status=AuthenticatedReadOnlyAttemptStatus.RATE_LIMITED,
                reason=(
                    "Authenticated account snapshot is locally rate-limited; wait for the minimum "
                    "interval before retrying"
                ),
                authenticated_read_only_gate_ready=authenticated_read_only_gate.ready,
                authenticated_transport_boundary_ready=authenticated_transport_boundary.ready,
                authenticated_transport_runtime_gate_ready=authenticated_transport_runtime_gate.ready,
                authenticated_runtime_preflight_ready=authenticated_runtime_preflight.ready,
                pre_testnet_ready=pre_testnet_package.ready,
                runtime_testnet_ready=runtime_testnet_report.ready,
                pause_state=pause_state,
                started_at=started_at,
                completed_at=started_at,
                duration_ms=0,
                credential_values_used=False,
                signing_used=False,
            )
        )
        raise AuthenticatedReadOnlyRuntimeError(
            message=record.reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=429,
        )

    started_at = datetime.now(UTC)
    try:
        request_url, headers = await _build_signed_request(
            settings,
            server_time_transport=server_time_transport,
        )
    except AuthenticatedReadOnlySigningError as exc:
        completed_at = datetime.now(UTC)
        record = audits.append(
            _build_audit_record(
                settings=settings,
                endpoint_host=host,
                endpoint_path=endpoint_path,
                status=AuthenticatedReadOnlyAttemptStatus.SIGNING_ERROR,
                reason=str(exc),
                authenticated_read_only_gate_ready=authenticated_read_only_gate.ready,
                authenticated_transport_boundary_ready=authenticated_transport_boundary.ready,
                authenticated_transport_runtime_gate_ready=authenticated_transport_runtime_gate.ready,
                authenticated_runtime_preflight_ready=authenticated_runtime_preflight.ready,
                pre_testnet_ready=pre_testnet_package.ready,
                runtime_testnet_ready=runtime_testnet_report.ready,
                pause_state=pause_state,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=_duration_ms(started_at, completed_at),
                credential_values_used=True,
                signing_used=False,
                response_metadata=exc.audit_metadata,
            )
        )
        raise AuthenticatedReadOnlyRuntimeError(
            message=str(exc),
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=422,
        ) from exc

    transport = transport or _default_authenticated_transport
    try:
        response = await transport(request_url, headers, runtime_settings.timeout_seconds)
    except httpx.TimeoutException as exc:
        completed_at = datetime.now(UTC)
        record = audits.append(
            _build_audit_record(
                settings=settings,
                endpoint_host=host,
                endpoint_path=endpoint_path,
                status=AuthenticatedReadOnlyAttemptStatus.TIMEOUT,
                reason="Authenticated account snapshot timed out and failed closed",
                authenticated_read_only_gate_ready=authenticated_read_only_gate.ready,
                authenticated_transport_boundary_ready=authenticated_transport_boundary.ready,
                authenticated_transport_runtime_gate_ready=authenticated_transport_runtime_gate.ready,
                authenticated_runtime_preflight_ready=authenticated_runtime_preflight.ready,
                pre_testnet_ready=pre_testnet_package.ready,
                runtime_testnet_ready=runtime_testnet_report.ready,
                pause_state=pause_state,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=_duration_ms(started_at, completed_at),
                credential_values_used=True,
                signing_used=True,
            )
        )
        raise AuthenticatedReadOnlyRuntimeError(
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
                endpoint_host=host,
                endpoint_path=endpoint_path,
                status=AuthenticatedReadOnlyAttemptStatus.NETWORK_ERROR,
                reason="Authenticated account snapshot failed with a network error",
                authenticated_read_only_gate_ready=authenticated_read_only_gate.ready,
                authenticated_transport_boundary_ready=authenticated_transport_boundary.ready,
                authenticated_transport_runtime_gate_ready=authenticated_transport_runtime_gate.ready,
                authenticated_runtime_preflight_ready=authenticated_runtime_preflight.ready,
                pre_testnet_ready=pre_testnet_package.ready,
                runtime_testnet_ready=runtime_testnet_report.ready,
                pause_state=pause_state,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=_duration_ms(started_at, completed_at),
                credential_values_used=True,
                signing_used=True,
            )
        )
        raise AuthenticatedReadOnlyRuntimeError(
            message=str(exc),
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=502,
        ) from exc

    completed_at = datetime.now(UTC)
    duration_ms = _duration_ms(started_at, completed_at)
    response_size_bytes = len(response.content)
    response_metadata: dict[str, Any] | None = None
    if response.status_code in {401, 403}:
        response_metadata = _error_metadata(response)
        record = audits.append(
            _build_audit_record(
                settings=settings,
                endpoint_host=host,
                endpoint_path=endpoint_path,
                status=AuthenticatedReadOnlyAttemptStatus.AUTH_FAILURE,
                reason=(
                    "Authenticated account snapshot returned an authentication or signature "
                    "failure and failed closed"
                ),
                authenticated_read_only_gate_ready=authenticated_read_only_gate.ready,
                authenticated_transport_boundary_ready=authenticated_transport_boundary.ready,
                authenticated_transport_runtime_gate_ready=authenticated_transport_runtime_gate.ready,
                authenticated_runtime_preflight_ready=authenticated_runtime_preflight.ready,
                pre_testnet_ready=pre_testnet_package.ready,
                runtime_testnet_ready=runtime_testnet_report.ready,
                pause_state=pause_state,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=duration_ms,
                credential_values_used=True,
                signing_used=True,
                http_status_code=response.status_code,
                response_size_bytes=response_size_bytes,
                response_metadata=response_metadata,
            )
        )
        raise AuthenticatedReadOnlyRuntimeError(
            message=record.reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=502,
        )

    if response.status_code // 100 != 2:
        response_metadata = _error_metadata(response)
        record = audits.append(
            _build_audit_record(
                settings=settings,
                endpoint_host=host,
                endpoint_path=endpoint_path,
                status=AuthenticatedReadOnlyAttemptStatus.HTTP_ERROR,
                reason="Authenticated account snapshot returned a non-success HTTP status",
                authenticated_read_only_gate_ready=authenticated_read_only_gate.ready,
                authenticated_transport_boundary_ready=authenticated_transport_boundary.ready,
                authenticated_transport_runtime_gate_ready=authenticated_transport_runtime_gate.ready,
                authenticated_runtime_preflight_ready=authenticated_runtime_preflight.ready,
                pre_testnet_ready=pre_testnet_package.ready,
                runtime_testnet_ready=runtime_testnet_report.ready,
                pause_state=pause_state,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=duration_ms,
                credential_values_used=True,
                signing_used=True,
                http_status_code=response.status_code,
                response_size_bytes=response_size_bytes,
                response_metadata=response_metadata,
            )
        )
        raise AuthenticatedReadOnlyRuntimeError(
            message=record.reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=502,
        )

    response_digest = sha256(response.content).hexdigest()
    try:
        snapshot = map_account_snapshot_response(
            response.json(),
            completed_at=completed_at,
            audit_id=f"auth-readonly-{started_at.timestamp():.6f}",
            response_digest=response_digest,
        )
    except (TypeError, ValueError, InvalidOperation) as exc:
        error_metadata: dict[str, object] = {"response_digest": response_digest}
        if isinstance(exc, AuthenticatedAccountSnapshotMappingError):
            error_metadata.update(exc.metadata)
        record = audits.append(
            _build_audit_record(
                settings=settings,
                endpoint_host=host,
                endpoint_path=endpoint_path,
                status=AuthenticatedReadOnlyAttemptStatus.MAPPING_ERROR,
                reason=str(exc),
                authenticated_read_only_gate_ready=authenticated_read_only_gate.ready,
                authenticated_transport_boundary_ready=authenticated_transport_boundary.ready,
                authenticated_transport_runtime_gate_ready=authenticated_transport_runtime_gate.ready,
                authenticated_runtime_preflight_ready=authenticated_runtime_preflight.ready,
                pre_testnet_ready=pre_testnet_package.ready,
                runtime_testnet_ready=runtime_testnet_report.ready,
                pause_state=pause_state,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=duration_ms,
                credential_values_used=True,
                signing_used=True,
                http_status_code=response.status_code,
                response_size_bytes=response_size_bytes,
                response_metadata=error_metadata,
            )
        )
        raise AuthenticatedReadOnlyRuntimeError(
            message=str(exc),
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=502,
        ) from exc

    audit_reference = cast(
        "dict[str, Any]",
        cast("dict[str, object]", snapshot["metadata"])["audit_reference"],
    )
    audit_id = audit_reference["request_audit_id"]
    response_metadata = {
        "response_digest": response_digest,
        "account_type": snapshot["account_type"],
        "asset_count": len(cast(list[dict[str, object]], snapshot["balances"])),
        "assets": [
            item["asset"] for item in cast(list[dict[str, object]], snapshot["balances"])
        ],
    }
    record = audits.append(
        _build_audit_record(
            settings=settings,
            endpoint_host=host,
            endpoint_path=endpoint_path,
            status=AuthenticatedReadOnlyAttemptStatus.SUCCEEDED,
            reason=(
                "Authenticated account snapshot succeeded and returned only the Phase 30 "
                "sanitized shape"
            ),
            authenticated_read_only_gate_ready=authenticated_read_only_gate.ready,
            authenticated_transport_boundary_ready=authenticated_transport_boundary.ready,
            authenticated_transport_runtime_gate_ready=authenticated_transport_runtime_gate.ready,
            authenticated_runtime_preflight_ready=authenticated_runtime_preflight.ready,
            pre_testnet_ready=pre_testnet_package.ready,
            runtime_testnet_ready=runtime_testnet_report.ready,
            pause_state=pause_state,
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=duration_ms,
            credential_values_used=True,
            signing_used=True,
            http_status_code=response.status_code,
            response_size_bytes=response_size_bytes,
            response_metadata={**response_metadata, "request_audit_id": audit_id},
        )
    )
    return AuthenticatedReadOnlyAttemptResult(
        operation=operation,
        endpoint_host=host,
        endpoint_path=endpoint_path,
        status=AuthenticatedReadOnlyAttemptStatus.SUCCEEDED,
        runtime_exchange_enabled=False,
        credential_values_used=True,
        signing_used=True,
        snapshot=snapshot,
        audit_record=record,
        audit_storage=audits.storage_status(),
    )


def map_account_snapshot_response(
    payload: object,
    *,
    completed_at: datetime,
    audit_id: str,
    response_digest: str,
) -> dict[str, object]:
    if not isinstance(payload, dict):
        raise AuthenticatedAccountSnapshotMappingError(
            "Authenticated account snapshot returned a non-object payload",
            metadata={"mapping_policy": "top_level_object_required"},
        )
    _validate_account_snapshot_top_level(payload)
    account_type = payload.get("accountType")
    permissions = payload.get("permissions")
    balances = payload.get("balances")
    update_time = payload.get("updateTime")
    if not isinstance(account_type, str) or not account_type:
        raise AuthenticatedAccountSnapshotMappingError(
            "Authenticated account snapshot returned an invalid accountType",
            metadata={"mapping_policy": "account_type_string_required"},
        )
    if not isinstance(permissions, list):
        raise AuthenticatedAccountSnapshotMappingError(
            "Authenticated account snapshot returned invalid permissions",
            metadata={"mapping_policy": "permissions_list_required"},
        )
    if not isinstance(balances, list):
        raise AuthenticatedAccountSnapshotMappingError(
            "Authenticated account snapshot returned invalid balances",
            metadata={"mapping_policy": "balances_list_required"},
        )
    sanitized_permissions = _sanitize_permissions(permissions)
    sanitized_balances = _sanitize_balances(balances)
    as_of = _normalize_as_of(update_time, completed_at)
    return {
        "snapshot_kind": "sanitized_account_snapshot",
        "account_type": account_type,
        "permissions": sanitized_permissions,
        "balances": sanitized_balances,
        "as_of": as_of,
        "metadata": {
            "schema_version": AUTHENTICATED_ACCOUNT_SHAPE_SCHEMA_VERSION,
            "report_only": False,
            "decimal_encoding": "fixed_point_string",
            "asset_scope": ["BTC", "USDT"],
            "zero_balance_assets_included": False,
            "audit_reference": {
                "request_audit_id": audit_id,
                "response_digest": response_digest,
                "transport_enabled": True,
            },
        },
    }


def authenticated_audit_record_to_dict(record: AuthenticatedReadOnlyAuditRecord) -> dict[str, Any]:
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
        "authenticated_read_only_runtime_enabled": record.authenticated_read_only_runtime_enabled,
        "authenticated_read_only_gate_ready": record.authenticated_read_only_gate_ready,
        "authenticated_transport_boundary_ready": record.authenticated_transport_boundary_ready,
        "authenticated_transport_runtime_gate_ready": (
            record.authenticated_transport_runtime_gate_ready
        ),
        "authenticated_runtime_preflight_ready": record.authenticated_runtime_preflight_ready,
        "pre_testnet_ready": record.pre_testnet_ready,
        "runtime_testnet_ready": record.runtime_testnet_ready,
        "operational_pause_active": record.operational_pause_active,
        "runtime_exchange_enabled": record.runtime_exchange_enabled,
        "credential_values_used": record.credential_values_used,
        "signing_used": record.signing_used,
        "timeout_seconds": record.timeout_seconds,
        "minimum_interval_seconds": record.minimum_interval_seconds,
        "recv_window_ms": record.recv_window_ms,
        "started_at": record.started_at.isoformat(),
        "completed_at": record.completed_at.isoformat(),
        "duration_ms": record.duration_ms,
        "http_status_code": record.http_status_code,
        "response_size_bytes": record.response_size_bytes,
        "response_metadata": record.response_metadata,
    }


def authenticated_audit_record_from_dict(
    payload: dict[str, Any],
) -> AuthenticatedReadOnlyAuditRecord:
    return AuthenticatedReadOnlyAuditRecord(
        audit_id=str(payload["audit_id"]),
        phase=str(payload["phase"]),
        record_kind=str(payload["record_kind"]),
        operation=str(payload["operation"]),
        endpoint_host=str(payload["endpoint_host"]),
        endpoint_path=str(payload["endpoint_path"]),
        execution_mode=str(payload["execution_mode"]),
        status=AuthenticatedReadOnlyAttemptStatus(str(payload["status"])),
        reason=str(payload["reason"]),
        authenticated_read_only_runtime_enabled=bool(
            payload["authenticated_read_only_runtime_enabled"]
        ),
        authenticated_read_only_gate_ready=bool(payload["authenticated_read_only_gate_ready"]),
        authenticated_transport_boundary_ready=bool(
            payload["authenticated_transport_boundary_ready"]
        ),
        authenticated_transport_runtime_gate_ready=bool(
            payload["authenticated_transport_runtime_gate_ready"]
        ),
        authenticated_runtime_preflight_ready=bool(payload["authenticated_runtime_preflight_ready"]),
        pre_testnet_ready=bool(payload["pre_testnet_ready"]),
        runtime_testnet_ready=bool(payload["runtime_testnet_ready"]),
        operational_pause_active=bool(payload["operational_pause_active"]),
        runtime_exchange_enabled=bool(payload["runtime_exchange_enabled"]),
        credential_values_used=bool(payload["credential_values_used"]),
        signing_used=bool(payload["signing_used"]),
        timeout_seconds=float(payload["timeout_seconds"]),
        minimum_interval_seconds=float(payload["minimum_interval_seconds"]),
        recv_window_ms=int(payload["recv_window_ms"]),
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


def authenticated_attempt_result_to_dict(
    result: AuthenticatedReadOnlyAttemptResult,
) -> dict[str, Any]:
    return {
        "operation": result.operation,
        "endpoint_host": result.endpoint_host,
        "endpoint_path": result.endpoint_path,
        "status": result.status.value,
        "runtime_exchange_enabled": result.runtime_exchange_enabled,
        "credential_values_used": result.credential_values_used,
        "signing_used": result.signing_used,
        "snapshot": result.snapshot,
        "audit_record": authenticated_audit_record_to_dict(result.audit_record),
        "audit_storage": result.audit_storage,
    }


async def _default_authenticated_transport(
    url: str, headers: Mapping[str, str], timeout_seconds: float
) -> httpx.Response:
    async with httpx.AsyncClient(timeout=timeout_seconds, follow_redirects=False) as client:
        return await client.get(url, headers=dict(headers))


async def _build_signed_request(
    settings: Settings,
    *,
    server_time_transport: ServerTimeTransport | None = None,
) -> tuple[str, dict[str, str]]:
    api_key = settings.binance_api_key
    api_secret = settings.binance_api_secret
    if not api_key or not api_secret:
        raise AuthenticatedReadOnlySigningError(
            "Authenticated account snapshot requires both API key and secret"
        )
    if not api_key.isascii() or not api_secret.isascii():
        raise AuthenticatedReadOnlySigningError(
            "Authenticated account snapshot credentials must be ASCII-only"
        )
    if any(character.isspace() for character in api_key + api_secret):
        raise AuthenticatedReadOnlySigningError(
            "Authenticated account snapshot credentials must not contain whitespace"
        )
    try:
        signed_timestamp = await resolve_signed_request_timestamp(
            timeout_seconds=settings.authenticated_read_only_runtime.timeout_seconds,
            transport=server_time_transport,
        )
    except SignedRequestTimeSyncError as exc:
        raise AuthenticatedReadOnlySigningError(
            str(exc),
            audit_metadata=exc.audit_metadata(),
        ) from exc
    params = (
        ("timestamp", signed_timestamp.timestamp_ms),
        ("recvWindow", str(settings.authenticated_read_only_runtime.recv_window_ms)),
    )
    canonical_query = urlencode(params)
    signature = hmac.new(
        api_secret.encode("utf-8"), canonical_query.encode("utf-8"), sha256
    ).hexdigest()
    return (
        f"{BINANCE_SPOT_TESTNET_BASE_URL}/api/v3/account?{canonical_query}&signature={signature}",
        {"X-MBX-APIKEY": api_key},
    )


def _blocked_reason(
    *,
    settings: Settings,
    pause_state: OperationalPauseState,
    pre_testnet_ready: bool,
    runtime_testnet_ready: bool,
    authenticated_read_only_gate_ready: bool,
    authenticated_transport_boundary_ready: bool,
    authenticated_transport_runtime_gate_ready: bool,
    authenticated_runtime_preflight_ready: bool,
) -> str | None:
    if settings.authenticated_read_only_runtime.enabled is False:
        return "Authenticated read-only runtime enablement is disabled"
    if (
        settings.authenticated_read_only_runtime.available_operations
        != ("account_snapshot",)
    ):
        return "Authenticated read-only runtime allowlist is invalid"
    if settings.execution_mode != "testnet":
        return "Authenticated account snapshot requires EXECUTION_MODE=testnet"
    if settings.binance_base_url != BINANCE_SPOT_TESTNET_BASE_URL:
        return (
            "Authenticated account snapshot requires the exact bounded Binance spot testnet "
            "base URL"
        )
    if pause_state.paused:
        return "Operational pause is active"
    if not pre_testnet_ready:
        return "Pre-testnet readiness gate is not satisfied"
    if not runtime_testnet_ready:
        return "Runtime testnet readiness gate is not satisfied"
    if not authenticated_read_only_gate_ready:
        return "Authenticated read-only approval gate is not satisfied"
    if not authenticated_transport_boundary_ready:
        return "Authenticated transport boundary gate is not satisfied"
    if not authenticated_transport_runtime_gate_ready:
        return "Authenticated transport runtime gate is not satisfied"
    if not authenticated_runtime_preflight_ready:
        return "Authenticated runtime preflight gate is not satisfied"
    return None


def _is_rate_limited(
    latest_completed_at: datetime | None,
    minimum_interval_seconds: float,
) -> bool:
    if latest_completed_at is None:
        return False
    threshold = latest_completed_at + timedelta(seconds=minimum_interval_seconds)
    return datetime.now(UTC) < threshold


def _build_audit_record(
    *,
    settings: Settings,
    endpoint_host: str,
    endpoint_path: str,
    status: AuthenticatedReadOnlyAttemptStatus,
    reason: str,
    authenticated_read_only_gate_ready: bool,
    authenticated_transport_boundary_ready: bool,
    authenticated_transport_runtime_gate_ready: bool,
    authenticated_runtime_preflight_ready: bool,
    pre_testnet_ready: bool,
    runtime_testnet_ready: bool,
    pause_state: OperationalPauseState,
    started_at: datetime,
    completed_at: datetime,
    duration_ms: int,
    credential_values_used: bool,
    signing_used: bool,
    http_status_code: int | None = None,
    response_size_bytes: int | None = None,
    response_metadata: dict[str, Any] | None = None,
) -> AuthenticatedReadOnlyAuditRecord:
    return AuthenticatedReadOnlyAuditRecord(
        audit_id=f"auth-readonly-{started_at.timestamp():.6f}",
        phase=AUTHENTICATED_READ_ONLY_RUNTIME_PHASE,
        record_kind=AUTHENTICATED_READ_ONLY_RUNTIME_AUDIT_KIND,
        operation="account_snapshot",
        endpoint_host=endpoint_host,
        endpoint_path=endpoint_path,
        execution_mode=settings.execution_mode,
        status=status,
        reason=reason,
        authenticated_read_only_runtime_enabled=settings.authenticated_read_only_runtime.enabled,
        authenticated_read_only_gate_ready=authenticated_read_only_gate_ready,
        authenticated_transport_boundary_ready=authenticated_transport_boundary_ready,
        authenticated_transport_runtime_gate_ready=authenticated_transport_runtime_gate_ready,
        authenticated_runtime_preflight_ready=authenticated_runtime_preflight_ready,
        pre_testnet_ready=pre_testnet_ready,
        runtime_testnet_ready=runtime_testnet_ready,
        operational_pause_active=pause_state.paused,
        runtime_exchange_enabled=False,
        credential_values_used=credential_values_used,
        signing_used=signing_used,
        timeout_seconds=settings.authenticated_read_only_runtime.timeout_seconds,
        minimum_interval_seconds=settings.authenticated_read_only_runtime.minimum_interval_seconds,
        recv_window_ms=settings.authenticated_read_only_runtime.recv_window_ms,
        started_at=started_at,
        completed_at=completed_at,
        duration_ms=duration_ms,
        http_status_code=http_status_code,
        response_size_bytes=response_size_bytes,
        response_metadata=response_metadata,
    )


def _sanitize_balances(balances: list[object]) -> list[dict[str, object]]:
    sanitized: list[dict[str, object]] = []
    seen_assets: set[str] = set()
    for index, item in enumerate(balances):
        if not isinstance(item, dict):
            raise AuthenticatedAccountSnapshotMappingError(
                "Authenticated account snapshot returned an invalid balance entry",
                metadata={"mapping_policy": "balance_object_required", "balance_index": index},
            )
        unexpected_fields = sorted(set(item) - AUTHENTICATED_ACCOUNT_ALLOWED_BALANCE_FIELDS)
        if unexpected_fields:
            raise AuthenticatedAccountSnapshotMappingError(
                "Authenticated account snapshot returned unexpected balance fields",
                metadata={
                    "mapping_policy": "balance_field_allowlist",
                    "balance_index": index,
                    "unexpected_balance_fields": unexpected_fields,
                },
            )
        asset = item.get("asset")
        free = item.get("free")
        locked = item.get("locked")
        if not isinstance(asset, str) or not asset:
            raise AuthenticatedAccountSnapshotMappingError(
                "Authenticated account snapshot returned invalid balance fields",
                metadata={
                    "mapping_policy": "balance_asset_string_required",
                    "balance_index": index,
                },
            )
        if asset in seen_assets:
            raise AuthenticatedAccountSnapshotMappingError(
                "Authenticated account snapshot returned duplicate balance assets",
                metadata={
                    "mapping_policy": "unique_balance_assets_required",
                    "duplicate_asset": asset,
                },
            )
        seen_assets.add(asset)
        if not isinstance(free, str) or not isinstance(locked, str):
            raise AuthenticatedAccountSnapshotMappingError(
                "Authenticated account snapshot returned invalid balance fields",
                metadata={
                    "mapping_policy": "balance_decimal_string_required",
                    "balance_index": index,
                    "asset": asset,
                },
            )
        free_decimal = _parse_balance_decimal(free, asset=asset, field_name="free")
        locked_decimal = _parse_balance_decimal(locked, asset=asset, field_name="locked")
        if asset not in AUTHENTICATED_ACCOUNT_ASSET_SCOPE:
            continue
        total = _sum_decimal_strings(free_decimal, locked_decimal, left=free, right=locked)
        if Decimal(total) == Decimal("0"):
            continue
        sanitized.append({"asset": asset, "free": free, "locked": locked, "total": total})
    sanitized.sort(key=lambda item: cast(str, item["asset"]))
    return sanitized


def _sum_decimal_strings(
    left_decimal: Decimal,
    right_decimal: Decimal,
    *,
    left: str,
    right: str,
) -> str:
    scale = max(_decimal_places(left), _decimal_places(right))
    total = left_decimal + right_decimal
    return f"{total:.{scale}f}"


def _decimal_places(value: str) -> int:
    if "." not in value:
        return 0
    return len(value.split(".", 1)[1])


def _normalize_as_of(update_time: object, completed_at: datetime) -> str:
    if isinstance(update_time, bool) or not isinstance(update_time, int) or update_time < 0:
        raise AuthenticatedAccountSnapshotMappingError(
            "Authenticated account snapshot returned an invalid updateTime",
            metadata={"mapping_policy": "update_time_non_negative_int_required"},
        )
    as_of = datetime.fromtimestamp(update_time / 1000, UTC)
    if as_of > completed_at + timedelta(minutes=5):
        raise AuthenticatedAccountSnapshotMappingError(
            "Authenticated account snapshot returned an out-of-range updateTime",
            metadata={
                "mapping_policy": "update_time_not_far_future",
                "future_tolerance_seconds": 300,
            },
        )
    return _utc_iso8601(as_of)


def _utc_iso8601(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _duration_ms(started_at: datetime, completed_at: datetime) -> int:
    return max(0, int((completed_at - started_at).total_seconds() * 1000))


def _error_metadata(response: httpx.Response) -> dict[str, Any] | None:
    try:
        payload = response.json()
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    metadata: dict[str, Any] = {}
    if isinstance(payload.get("code"), int):
        metadata["exchange_code"] = payload["code"]
    if isinstance(payload.get("msg"), str):
        metadata["exchange_message_present"] = True
    return metadata or None


def _validate_account_snapshot_top_level(payload: dict[object, object]) -> None:
    keys = {key for key in payload if isinstance(key, str)}
    missing_fields = sorted(AUTHENTICATED_ACCOUNT_REQUIRED_TOP_LEVEL_FIELDS - keys)
    unexpected_fields = sorted(keys - AUTHENTICATED_ACCOUNT_ALLOWED_TOP_LEVEL_FIELDS)
    non_string_key_count = sum(1 for key in payload if not isinstance(key, str))
    if missing_fields:
        raise AuthenticatedAccountSnapshotMappingError(
            "Authenticated account snapshot omitted required top-level fields",
            metadata={
                "mapping_policy": "required_top_level_fields",
                "missing_top_level_fields": missing_fields,
            },
        )
    if unexpected_fields or non_string_key_count:
        metadata: dict[str, object] = {"mapping_policy": "top_level_field_allowlist"}
        if unexpected_fields:
            metadata["unexpected_top_level_fields"] = unexpected_fields
        if non_string_key_count:
            metadata["non_string_top_level_key_count"] = non_string_key_count
        raise AuthenticatedAccountSnapshotMappingError(
            "Authenticated account snapshot returned unexpected top-level fields",
            metadata=metadata,
        )


def _sanitize_permissions(permissions: list[object]) -> list[str]:
    sanitized: list[str] = []
    seen: set[str] = set()
    invalid_count = 0
    unexpected_values: set[str] = set()
    for item in permissions:
        if not isinstance(item, str) or not item:
            invalid_count += 1
            continue
        if item in seen:
            continue
        seen.add(item)
        if item not in AUTHENTICATED_ACCOUNT_ALLOWED_PERMISSION_SCOPE:
            unexpected_values.add(item)
            continue
        sanitized.append(item)
    if invalid_count:
        raise AuthenticatedAccountSnapshotMappingError(
            "Authenticated account snapshot returned invalid permissions",
            metadata={
                "mapping_policy": "permission_string_list_required",
                "invalid_permission_count": invalid_count,
            },
        )
    if unexpected_values:
        raise AuthenticatedAccountSnapshotMappingError(
            "Authenticated account snapshot returned unsupported permissions",
            metadata={
                "mapping_policy": "permission_allowlist",
                "unexpected_permissions": sorted(unexpected_values),
            },
        )
    if sanitized != ["SPOT"]:
        raise AuthenticatedAccountSnapshotMappingError(
            "Authenticated account snapshot did not include the required SPOT permission",
            metadata={
                "mapping_policy": "spot_permission_required",
                "permission_count": len(sanitized),
            },
        )
    return sanitized


def _parse_balance_decimal(value: str, *, asset: str, field_name: str) -> Decimal:
    if (
        not value
        or value.startswith(("+", "-"))
        or any(marker in value.lower() for marker in ("e", "inf", "nan"))
    ):
        raise AuthenticatedAccountSnapshotMappingError(
            "Authenticated account snapshot returned invalid balance fields",
            metadata={
                "mapping_policy": "fixed_point_decimal_strings_required",
                "asset": asset,
                "balance_field": field_name,
            },
        )
    try:
        decimal_value = Decimal(value)
    except InvalidOperation as exc:
        raise AuthenticatedAccountSnapshotMappingError(
            "Authenticated account snapshot returned invalid balance fields",
            metadata={
                "mapping_policy": "fixed_point_decimal_strings_required",
                "asset": asset,
                "balance_field": field_name,
            },
        ) from exc
    if (
        not decimal_value.is_finite()
        or decimal_value < Decimal("0")
        or format(decimal_value, "f") != value
    ):
        raise AuthenticatedAccountSnapshotMappingError(
            "Authenticated account snapshot returned invalid balance fields",
            metadata={
                "mapping_policy": "non_negative_fixed_point_decimal_required",
                "asset": asset,
                "balance_field": field_name,
            },
        )
    return decimal_value
