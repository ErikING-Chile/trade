from __future__ import annotations

import hmac
import json
import re
import threading
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from enum import StrEnum
from hashlib import sha256
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx

from trade_bot.core.config import BINANCE_SPOT_TESTNET_BASE_URL, Settings
from trade_bot.operations.allowlist import (
    LocalManualTestnetOrderAllowlistRepository,
)
from trade_bot.operations.approvals import LocalApprovalRepository
from trade_bot.operations.artifact_reviews import LocalArtifactReviewRepository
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
from trade_bot.operations.pre_testnet_readiness import (
    PreTestnetReadinessPackage,
    PreTestnetSectionStatus,
    evaluate_pre_testnet_readiness_package,
)
from trade_bot.operations.run_records import LocalRunRecordRepository
from trade_bot.operations.signed_request_time import (
    ServerTimeTransport,
    SignedRequestTimeSyncError,
    resolve_signed_request_timestamp,
)
from trade_bot.operations.testnet_readiness import evaluate_testnet_readiness

MANUAL_TESTNET_ORDER_RUNTIME_PHASE = "phase_42_controlled_signal_preview_confirmation"
MANUAL_TESTNET_ORDER_AUDIT_KIND = "binance_spot_testnet_manual_order_lifecycle"
MANUAL_TESTNET_ORDER_ENDPOINT_PATH = "/api/v3/order"
MANUAL_TESTNET_OPEN_ORDERS_ENDPOINT_PATH = "/api/v3/openOrders"
MANUAL_TESTNET_ORDER_PROPOSAL_TTL = timedelta(minutes=10)
MANUAL_TESTNET_SIGNAL_PREVIEW_MAX_NOTIONAL = Decimal("25.00")
MANUAL_TESTNET_ALLOWED_SIGNAL_TYPES = frozenset({"long_pullback", "long_breakout"})
MANUAL_TESTNET_ORDER_RECOVERY_OPERATIONS = frozenset(
    {
        "manual_order_status_fetch",
        "manual_open_orders_list",
        "manual_order_cancel",
    }
)
MANUAL_TESTNET_ORDER_ALLOWED_OPERATIONS = (
    "manual_limit_buy_preview",
    "manual_limit_buy_place",
    "manual_order_status_fetch",
    "manual_open_orders_list",
    "manual_order_cancel",
)
MANUAL_TESTNET_ORDER_SYMBOL = "BTCUSDT"
MANUAL_TESTNET_ORDER_SIDE = "BUY"
MANUAL_TESTNET_ORDER_TYPE = "LIMIT"
MANUAL_TESTNET_ORDER_TIME_IN_FORCE = "GTC"
MANUAL_TESTNET_ORDER_MAX_QUANTITY = Decimal("0.01000000")
MANUAL_TESTNET_ORDER_MAX_PRICE = Decimal("1000000.00")
MANUAL_TESTNET_ORDER_MAX_NOTIONAL = Decimal("25.00")
CLIENT_ORDER_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,36}$")
_FILTER_FAILURE_PATTERN = re.compile(r"Filter failure:\s*([A-Z_]+)", re.IGNORECASE)
_SENSITIVE_DIAGNOSTIC_TEXT_PATTERN = re.compile(
    r"(?i)(authorization\s*[:=]|bearer\s+|api[_-]?key|signature|secret|token|password)"
)
_WHITESPACE_PATTERN = re.compile(r"\s+")
_MAX_EXCHANGE_MESSAGE_LENGTH = 160

# Shared serialization point for every local repository read-modify-write in this
# module. Repository instances are created per request (one snapshot per request),
# so cross-instance mutations must be serialized on a single module-level lock.
_MANUAL_TESTNET_ORDER_STORE_LOCK = threading.Lock()

# In-flight rate-limit reservations keyed by operation. A placement that passed
# the local rate-limit check reserves its slot before the exchange round-trip so
# a concurrent request cannot also pass the check. The reservation is released
# once the placement attempt's audit record is durably captured: the main file
# on a successful persist, or the fallback sink after a persist failure (the
# record's completed_at is always >= the reservation time, so the persisted or
# fallback anchor supersedes it). It is retained only when neither capture
# succeeds, keeping placement fail-closed while nothing durable exists.
_MANUAL_TESTNET_ORDER_RATE_LIMIT_RESERVATIONS: dict[str, datetime] = {}


class ManualTestnetOrderAttemptStatus(StrEnum):
    SUCCEEDED = "succeeded"
    BLOCKED = "blocked"
    RATE_LIMITED = "rate_limited"
    TIMEOUT = "timeout"
    NETWORK_ERROR = "network_error"
    HTTP_ERROR = "http_error"
    AUTH_FAILURE = "auth_failure"
    SIGNING_ERROR = "signing_error"


def _status_phrase(operation: str) -> str:
    phrases = {
        "manual_order_status_fetch": "Manual testnet order status fetch",
        "manual_open_orders_list": "Manual testnet open orders listing",
        "manual_order_cancel": "Manual testnet order cancel",
    }
    return phrases.get(operation, "Manual testnet order operation")


@dataclass(frozen=True)
class ManualLimitBuyOrderRequest:
    symbol: str
    side: str
    order_type: str
    quantity: str
    price: str
    client_order_id: str | None = None


@dataclass(frozen=True)
class ManualTestnetOrderLookup:
    order_id: str | None = None
    client_order_id: str | None = None


@dataclass(frozen=True)
class ManualLimitBuySignal:
    signal_type: str
    entry: str
    stop: str
    target: str
    timeframe: str | None = None
    client_order_id: str | None = None


@dataclass(frozen=True)
class ManualLimitBuyProposal:
    proposal_id: str
    preview_digest: str
    signal: ManualLimitBuySignal
    request: ManualLimitBuyOrderRequest
    created_at: datetime
    expires_at: datetime


@dataclass(frozen=True)
class ManualTestnetOrderAuditRecord:
    audit_id: str
    phase: str
    record_kind: str
    operation: str
    endpoint_host: str
    endpoint_path: str
    execution_mode: str
    status: ManualTestnetOrderAttemptStatus
    reason: str
    manual_testnet_order_runtime_enabled: bool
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
    recovery_mode_active: bool = False
    recovery_mode_reason: str | None = None


@dataclass(frozen=True)
class ManualTestnetOrderAttemptResult:
    operation: str
    status: ManualTestnetOrderAttemptStatus
    payload: dict[str, object]
    audit_record: ManualTestnetOrderAuditRecord
    audit_storage: dict[str, object] | None = None


class ManualTestnetOrderRuntimeError(RuntimeError):
    def __init__(
        self,
        *,
        message: str,
        audit_record: ManualTestnetOrderAuditRecord,
        status_code: int,
        audit_storage: dict[str, object] | None = None,
        proposal_storage: dict[str, object] | None = None,
        exchange_diagnostic: dict[str, object] | None = None,
    ) -> None:
        self.audit_record = audit_record
        self.audit_storage = audit_storage
        self.proposal_storage = proposal_storage
        self.exchange_diagnostic = exchange_diagnostic
        self.status_code = status_code
        super().__init__(message)


class ManualTestnetOrderSigningError(ValueError):
    def __init__(
        self,
        message: str,
        *,
        audit_metadata: dict[str, object] | None = None,
        credential_values_used: bool = False,
    ) -> None:
        self.audit_metadata = audit_metadata
        self.credential_values_used = credential_values_used
        super().__init__(message)


class ManualTestnetOrderProposalStoreError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        storage_status: dict[str, object] | None = None,
        status_code: int = 503,
    ) -> None:
        self.storage_status = storage_status
        self.status_code = status_code
        super().__init__(message)


ManualTestnetOrderTransport = Callable[[str, Mapping[str, str], float], Awaitable[httpx.Response]]


class LocalManualTestnetOrderAuditRepository:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self._records: list[ManualTestnetOrderAuditRecord] = []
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
                    manual_testnet_order_audit_record_from_dict(json.loads(line))
                    for line in self.path.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
            except (OSError, ValueError, TypeError) as exc:
                self._quarantine_unreadable_store(exc)
        self._load_fallback_records()

    def append(self, record: ManualTestnetOrderAuditRecord) -> ManualTestnetOrderAuditRecord:
        with _MANUAL_TESTNET_ORDER_STORE_LOCK:
            self._reload_from_disk()
            self._records.append(record)
            try:
                self._persist(record)
            except (OSError, ValueError, TypeError) as exc:
                self._capture_persist_failure(record, exc)
                if self._fallback_sink_path is not None:
                    # The record is durably captured in the fallback sink, so
                    # fresh instances will observe it (or the degraded marker)
                    # as the rate-limit anchor; the reservation is released.
                    _MANUAL_TESTNET_ORDER_RATE_LIMIT_RESERVATIONS.pop(record.operation, None)
            else:
                self._clear_persist_failure_artifacts()
                self._clear_degraded_state()
                _MANUAL_TESTNET_ORDER_RATE_LIMIT_RESERVATIONS.pop(record.operation, None)
        return record

    def _reload_from_disk(self) -> None:
        """Re-read the main audit file and merge with in-memory records.

        The merge keeps records that exist only in memory (e.g. appended after a
        persist failure and captured in the fallback sink) while picking up
        records persisted by concurrent repository instances. Disk records win
        for the same audit_id.
        """
        if self.path is None or not self.path.exists():
            return
        try:
            disk_records = [
                manual_testnet_order_audit_record_from_dict(json.loads(line))
                for line in self.path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
        except (OSError, ValueError, TypeError) as exc:
            disk_records = []
            self._quarantine_unreadable_store(exc)
        known_ids = {record.audit_id for record in disk_records}
        self._records = list(disk_records) + [
            record for record in self._records if record.audit_id not in known_ids
        ]

    def list_records(self) -> tuple[ManualTestnetOrderAuditRecord, ...]:
        return tuple(self._records)

    def latest_record(self) -> ManualTestnetOrderAuditRecord | None:
        if not self._records:
            return None
        return max(self._records, key=lambda record: record.completed_at)

    def rate_limit_anchor(self, operation: str) -> datetime | None:
        matching = [record for record in self._records if record.operation == operation]
        if operation in MANUAL_TESTNET_ORDER_RECOVERY_OPERATIONS:
            matching = [
                record
                for record in matching
                if record.status
                in {
                    ManualTestnetOrderAttemptStatus.SUCCEEDED,
                    ManualTestnetOrderAttemptStatus.BLOCKED,
                    ManualTestnetOrderAttemptStatus.RATE_LIMITED,
                    ManualTestnetOrderAttemptStatus.SIGNING_ERROR,
                }
            ]
        if not matching:
            if self._recovery_required or self._degraded:
                return datetime.now(UTC)
            return None
        return max(matching, key=lambda record: record.completed_at).completed_at

    def claim_rate_limit_slot(
        self,
        operation: str,
        minimum_interval_seconds: float,
    ) -> bool:
        """Atomically check the rate limit and reserve the slot if available.

        The check runs under the store lock against a fresh disk snapshot so a
        concurrent placement that already passed the check (and either persisted
        its audit record or holds an in-flight reservation) is observed. Returns
        True when the caller may proceed; the reservation is released when the
        placement audit record is persisted.
        """
        with _MANUAL_TESTNET_ORDER_STORE_LOCK:
            self._reload_from_disk()
            persisted_anchor = self.rate_limit_anchor(operation)
            reservation = _MANUAL_TESTNET_ORDER_RATE_LIMIT_RESERVATIONS.get(operation)
            effective_anchor = persisted_anchor
            if reservation is not None and (
                persisted_anchor is None or reservation > persisted_anchor
            ):
                effective_anchor = reservation
            if _is_rate_limited(effective_anchor, minimum_interval_seconds):
                return False
            _MANUAL_TESTNET_ORDER_RATE_LIMIT_RESERVATIONS[operation] = datetime.now(UTC)
            return True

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

    def _persist(self, record: ManualTestnetOrderAuditRecord) -> None:
        if self.path is None:
            return
        if self._storage_blocked:
            msg = "audit store recovery is blocked until the quarantined corrupt file is reviewed"
            raise OSError(msg)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        del record
        payload = "\n".join(
            json.dumps(manual_testnet_order_audit_record_to_dict(item), sort_keys=True)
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
        record: ManualTestnetOrderAuditRecord,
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
                        json.dumps(
                            manual_testnet_order_audit_record_to_dict(record),
                            sort_keys=True,
                        )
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
                manual_testnet_order_audit_record_from_dict(json.loads(line))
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


class LocalManualTestnetOrderProposalRepository:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self._records: dict[str, ManualLimitBuyProposal] = {}
        self._degraded = False
        self._degraded_reason: str | None = None
        self._recovery_required = False
        self._recovery_kind: str | None = None
        self._recovery_reason: str | None = None
        self._quarantine_path: str | None = None
        self._storage_blocked = False
        self._load_recovery_marker()
        if self.path is None or not self.path.exists():
            return
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(payload, list):
                msg = "proposal store payload is invalid"
                raise ValueError(msg)
            for item in payload:
                if not isinstance(item, dict):
                    msg = "proposal store payload is invalid"
                    raise ValueError(msg)
                proposal = manual_limit_buy_proposal_from_dict(item)
                self._records[proposal.proposal_id] = proposal
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self._records = {}
            self._quarantine_unreadable_store(exc)
        self._purge_expired(now=datetime.now(UTC), persist=False)

    def create(self, proposal: ManualLimitBuyProposal) -> ManualLimitBuyProposal:
        self._raise_if_unavailable(
            "Manual testnet proposal storage requires operator recovery before "
            "proposal preview can continue"
        )
        with _MANUAL_TESTNET_ORDER_STORE_LOCK:
            self._reload_from_disk()
            previous = self._records.get(proposal.proposal_id)
            self._records[proposal.proposal_id] = proposal
            try:
                self._persist()
            except (OSError, ValueError, TypeError) as exc:
                if previous is None:
                    del self._records[proposal.proposal_id]
                else:
                    self._records[proposal.proposal_id] = previous
                self._capture_persist_failure(exc)
                raise self._proposal_store_error(
                    "Manual testnet proposal storage failed closed during proposal "
                    "preview; operator recovery required"
                ) from exc
            self._clear_recovery_state()
        return proposal

    def consume(
        self,
        proposal_id: str,
        *,
        preview_digest: str,
        now: datetime,
    ) -> ManualLimitBuyProposal | None:
        self._raise_if_unavailable(
            "Manual testnet proposal storage requires operator recovery before "
            "proposal confirmation can continue"
        )
        with _MANUAL_TESTNET_ORDER_STORE_LOCK:
            self._reload_from_disk()
            self._purge_expired(now=now, persist=False)
            proposal = self._records.get(proposal_id)
            if proposal is None:
                return None
            if proposal.preview_digest != preview_digest:
                return None
            del self._records[proposal_id]
            try:
                self._persist()
            except (OSError, ValueError, TypeError) as exc:
                self._records[proposal_id] = proposal
                self._capture_persist_failure(exc)
                raise self._proposal_store_error(
                    "Manual testnet proposal storage failed closed during proposal "
                    "confirmation; operator recovery required"
                ) from exc
            self._clear_recovery_state()
        return proposal

    def _reload_from_disk(self) -> None:
        """Replace the in-memory snapshot with the on-disk proposal state.

        The proposal store has no fallback-sink semantics, so the per-request
        in-memory snapshot is always either a stale copy of disk state or the
        current instance's own authoritative mutations (persisted or rolled
        back). Replacing it under the store lock makes consume/create observe
        mutations persisted by other (per-request) repository instances, so a
        single-use proposal cannot be consumed twice and concurrent previews
        cannot lose proposals.
        """
        if self.path is None:
            return
        if not self.path.exists():
            self._records = {}
            return
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(payload, list):
                msg = "proposal store payload is invalid"
                raise ValueError(msg)
            disk_records: dict[str, ManualLimitBuyProposal] = {}
            for item in payload:
                if not isinstance(item, dict):
                    msg = "proposal store payload is invalid"
                    raise ValueError(msg)
                proposal = manual_limit_buy_proposal_from_dict(item)
                disk_records[proposal.proposal_id] = proposal
        except (OSError, ValueError, TypeError, KeyError) as exc:
            disk_records = {}
            self._quarantine_unreadable_store(exc)
        self._records = disk_records

    def has_active(self, proposal_id: str, *, now: datetime) -> bool:
        self._purge_expired(now=now, persist=False)
        return proposal_id in self._records

    def list_records(self) -> tuple[ManualLimitBuyProposal, ...]:
        return tuple(sorted(self._records.values(), key=lambda item: item.created_at))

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
            "record_count": len(self._records),
        }

    def _purge_expired(self, *, now: datetime, persist: bool) -> None:
        expired = [
            proposal_id
            for proposal_id, proposal in self._records.items()
            if proposal.expires_at <= now
        ]
        for proposal_id in expired:
            del self._records[proposal_id]
        if expired and persist:
            self._persist()

    def _persist(self) -> None:
        if self.path is None:
            return
        if self._storage_blocked:
            msg = (
                "proposal store recovery is blocked until the quarantined corrupt file "
                "is reviewed"
            )
            raise OSError(msg)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = [manual_limit_buy_proposal_to_dict(record) for record in self.list_records()]
        self.path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    def _load_recovery_marker(self) -> None:
        marker_path = self._recovery_marker_path()
        if marker_path is None or not marker_path.exists():
            return
        try:
            payload = json.loads(marker_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError) as exc:
            self._mark_degraded(f"proposal store recovery metadata load failed: {exc}")
            return
        recovery_kind = payload.get("recovery_kind")
        recovery_reason = payload.get("recovery_reason")
        quarantine_path = payload.get("quarantine_path")
        if not isinstance(recovery_reason, str):
            self._mark_degraded("proposal store recovery metadata is invalid")
            return
        self._recovery_required = True
        self._recovery_kind = recovery_kind if isinstance(recovery_kind, str) else None
        self._recovery_reason = recovery_reason
        self._quarantine_path = quarantine_path if isinstance(quarantine_path, str) else None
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

    def _mark_degraded(self, reason: str) -> None:
        self._degraded = True
        self._degraded_reason = reason

    def _clear_recovery_state(self) -> None:
        self._degraded = False
        self._degraded_reason = None
        self._recovery_required = False
        self._recovery_kind = None
        self._recovery_reason = None
        self._quarantine_path = None
        self._storage_blocked = False
        marker_path = self._recovery_marker_path()
        if marker_path is None or not marker_path.exists():
            return
        try:
            marker_path.unlink()
        except OSError:
            pass

    def _capture_persist_failure(self, exc: OSError | ValueError | TypeError) -> None:
        reason = (
            f"proposal store persist failed: {exc}; in-memory change rolled back; "
            "operator review required"
        )
        self._recovery_required = True
        self._recovery_kind = "persist_failure"
        self._recovery_reason = reason
        self._mark_degraded(reason)
        try:
            self._persist_recovery_marker()
        except OSError:
            pass

    def _quarantine_unreadable_store(
        self,
        exc: OSError | ValueError | TypeError | KeyError,
    ) -> None:
        if self.path is None:
            self._mark_degraded(f"proposal store load failed: {exc}")
            return
        reason = f"proposal store load failed: {exc}"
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
                f"{reason}; corrupt proposal file could not be quarantined: {quarantine_exc}"
            )
            self._mark_degraded(self._recovery_reason)
            self._persist_recovery_marker()
            return
        self._recovery_required = True
        self._recovery_kind = "corrupt_store"
        self._quarantine_path = str(quarantine_path)
        self._recovery_reason = (
            f"{reason}; corrupt proposal file quarantined to {quarantine_path}; "
            "operator review required"
        )
        self._mark_degraded(self._recovery_reason)
        self._persist_recovery_marker()

    def _raise_if_unavailable(self, message: str) -> None:
        if not self._degraded and not self._recovery_required and not self._storage_blocked:
            return
        raise self._proposal_store_error(message)

    def _proposal_store_error(self, message: str) -> ManualTestnetOrderProposalStoreError:
        return ManualTestnetOrderProposalStoreError(
            message,
            storage_status=self.storage_status(),
        )


async def preview_manual_limit_buy_order(
    settings: Settings,
    *,
    request: ManualLimitBuyOrderRequest,
    approvals: LocalApprovalRepository,
    artifact_reviews: LocalArtifactReviewRepository,
    runs: LocalRunRecordRepository,
    pause: LocalOperationalPauseRepository,
    audits: LocalManualTestnetOrderAuditRepository,
    operation: str = "manual_limit_buy_preview",
) -> ManualTestnetOrderAttemptResult:
    gate_state = _evaluate_gate_state(
        settings,
        approvals,
        artifact_reviews,
        runs,
        pause,
        operation,
    )
    started_at = datetime.now(UTC)
    blocked_reason = _blocked_reason(
        settings=settings,
        pause_state=gate_state.pause_state,
        **gate_state.flags,
    )
    validation_error = _validate_request(request)
    if blocked_reason is None:
        blocked_reason = validation_error
    if blocked_reason is not None:
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=ManualTestnetOrderAttemptStatus.BLOCKED,
                reason=blocked_reason,
                pause_state=gate_state.pause_state,
                started_at=started_at,
                completed_at=started_at,
                duration_ms=0,
                credential_values_used=False,
                signing_used=False,
                **gate_state.flags,
            )
        )
        raise ManualTestnetOrderRuntimeError(
            message=blocked_reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=(
                422
                if validation_error is not None and blocked_reason == validation_error
                else 403
            ),
        )
    payload = _build_preview_payload(request, started_at)
    record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=ManualTestnetOrderAttemptStatus.SUCCEEDED,
                reason=(
                    "Manual testnet LIMIT BUY signal proposal preview succeeded"
                    if operation == "manual_limit_buy_preview_proposal"
                    else "Manual testnet LIMIT BUY preview succeeded"
                ),
                pause_state=gate_state.pause_state,
                started_at=started_at,
                completed_at=started_at,
            duration_ms=0,
            credential_values_used=False,
            signing_used=False,
            response_metadata={
                "symbol": MANUAL_TESTNET_ORDER_SYMBOL,
                "side": MANUAL_TESTNET_ORDER_SIDE,
                "type": MANUAL_TESTNET_ORDER_TYPE,
            },
            **gate_state.flags,
        )
    )
    return ManualTestnetOrderAttemptResult(
        operation=operation,
        status=ManualTestnetOrderAttemptStatus.SUCCEEDED,
        payload=payload,
        audit_record=record,
        audit_storage=audits.storage_status(),
    )


async def place_manual_limit_buy_order(
    settings: Settings,
    *,
    request: ManualLimitBuyOrderRequest,
    approvals: LocalApprovalRepository,
    artifact_reviews: LocalArtifactReviewRepository,
    runs: LocalRunRecordRepository,
    pause: LocalOperationalPauseRepository,
    audits: LocalManualTestnetOrderAuditRepository,
    proposal_audit_metadata: dict[str, str] | None = None,
    transport: ManualTestnetOrderTransport | None = None,
    server_time_transport: ServerTimeTransport | None = None,
    allowlist: LocalManualTestnetOrderAllowlistRepository | None = None,
    strategy: str | None = None,
) -> ManualTestnetOrderAttemptResult:
    operation = "manual_limit_buy_place"
    gate_state = _evaluate_gate_state(
        settings,
        approvals,
        artifact_reviews,
        runs,
        pause,
        operation,
    )
    started_at = datetime.now(UTC)
    allowlist_active: bool | None = None
    if allowlist is not None:
        allowlist_active = (
            False if strategy is None else allowlist.has_active(strategy, request.symbol)
        )
    blocked_reason = _blocked_reason(
        settings=settings,
        pause_state=gate_state.pause_state,
        allowlist_active=allowlist_active,
        **gate_state.flags,
    )
    validation_error = _validate_request(request)
    if blocked_reason is None:
        blocked_reason = validation_error
    if blocked_reason is not None:
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=ManualTestnetOrderAttemptStatus.BLOCKED,
                reason=blocked_reason,
                pause_state=gate_state.pause_state,
                started_at=started_at,
                completed_at=started_at,
                duration_ms=0,
                credential_values_used=False,
                signing_used=False,
                response_metadata=_merge_audit_metadata(None, proposal_audit_metadata),
                **gate_state.flags,
            )
        )
        raise ManualTestnetOrderRuntimeError(
            message=blocked_reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=(
                422
                if validation_error is not None and blocked_reason == validation_error
                else 403
            ),
        )
    if not audits.claim_rate_limit_slot(
        operation,
        settings.manual_testnet_order_runtime.minimum_interval_seconds,
    ):
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=ManualTestnetOrderAttemptStatus.RATE_LIMITED,
                reason="Manual testnet LIMIT BUY placement is locally rate-limited",
                pause_state=gate_state.pause_state,
                started_at=started_at,
                completed_at=started_at,
                duration_ms=0,
                credential_values_used=False,
                signing_used=False,
                response_metadata=_merge_audit_metadata(None, proposal_audit_metadata),
                **gate_state.flags,
            )
        )
        raise ManualTestnetOrderRuntimeError(
            message=record.reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=429,
        )
    try:
        request_url, headers = await _build_signed_order_request(
            settings,
            request,
            server_time_transport=server_time_transport,
        )
    except ManualTestnetOrderSigningError as exc:
        completed_at = datetime.now(UTC)
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=ManualTestnetOrderAttemptStatus.SIGNING_ERROR,
                reason=str(exc),
                pause_state=gate_state.pause_state,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=_duration_ms(started_at, completed_at),
                credential_values_used=exc.credential_values_used,
                signing_used=False,
                response_metadata=_merge_audit_metadata(
                    exc.audit_metadata,
                    proposal_audit_metadata,
                ),
                **gate_state.flags,
            )
        )
        raise ManualTestnetOrderRuntimeError(
            message=str(exc),
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=422,
        ) from exc
    transport = transport or _default_manual_order_transport
    try:
        response = await transport(
            request_url,
            headers,
            settings.manual_testnet_order_runtime.timeout_seconds,
        )
    except httpx.TimeoutException as exc:
        completed_at = datetime.now(UTC)
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=ManualTestnetOrderAttemptStatus.TIMEOUT,
                reason="Manual testnet LIMIT BUY timed out and failed closed",
                pause_state=gate_state.pause_state,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=_duration_ms(started_at, completed_at),
                credential_values_used=True,
                signing_used=True,
                response_metadata=_merge_audit_metadata(None, proposal_audit_metadata),
                **gate_state.flags,
            )
        )
        raise ManualTestnetOrderRuntimeError(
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
                status=ManualTestnetOrderAttemptStatus.NETWORK_ERROR,
                reason="Manual testnet LIMIT BUY failed with a network error",
                pause_state=gate_state.pause_state,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=_duration_ms(started_at, completed_at),
                credential_values_used=True,
                signing_used=True,
                response_metadata=_merge_audit_metadata(None, proposal_audit_metadata),
                **gate_state.flags,
            )
        )
        raise ManualTestnetOrderRuntimeError(
            message=str(exc),
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=502,
        ) from exc
    completed_at = datetime.now(UTC)
    duration_ms = _duration_ms(started_at, completed_at)
    response_size_bytes = len(response.content)
    if response.status_code in {401, 403}:
        exchange_diagnostic = _extract_exchange_diagnostic(response)
        reason = _http_error_reason(
            fallback="Manual testnet LIMIT BUY returned an authentication or signature failure",
            exchange_diagnostic=exchange_diagnostic,
        )
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=ManualTestnetOrderAttemptStatus.AUTH_FAILURE,
                reason=reason,
                pause_state=gate_state.pause_state,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=duration_ms,
                credential_values_used=True,
                signing_used=True,
                http_status_code=response.status_code,
                response_size_bytes=response_size_bytes,
                response_metadata=_merge_audit_metadata(
                    exchange_diagnostic,
                    proposal_audit_metadata,
                ),
                **gate_state.flags,
            )
        )
        raise ManualTestnetOrderRuntimeError(
            message=record.reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            exchange_diagnostic=exchange_diagnostic,
            status_code=502,
        )
    if response.status_code // 100 != 2:
        exchange_diagnostic = _extract_exchange_diagnostic(response)
        reason = _http_error_reason(
            fallback="Manual testnet LIMIT BUY returned a non-success HTTP status",
            exchange_diagnostic=exchange_diagnostic,
        )
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=ManualTestnetOrderAttemptStatus.HTTP_ERROR,
                reason=reason,
                pause_state=gate_state.pause_state,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=duration_ms,
                credential_values_used=True,
                signing_used=True,
                http_status_code=response.status_code,
                response_size_bytes=response_size_bytes,
                response_metadata=_merge_audit_metadata(
                    exchange_diagnostic,
                    proposal_audit_metadata,
                ),
                **gate_state.flags,
            )
        )
        raise ManualTestnetOrderRuntimeError(
            message=record.reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            exchange_diagnostic=exchange_diagnostic,
            status_code=502,
        )
    payload = _build_place_payload(request, response, completed_at, started_at)
    order_payload = payload.get("order")
    exchange_status = "UNKNOWN"
    if isinstance(order_payload, dict):
        exchange_status = str(order_payload.get("exchange_status", "UNKNOWN"))
    record = audits.append(
        _build_audit_record(
            settings=settings,
            operation=operation,
            status=ManualTestnetOrderAttemptStatus.SUCCEEDED,
            reason="Manual testnet LIMIT BUY placement succeeded",
            pause_state=gate_state.pause_state,
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=duration_ms,
            credential_values_used=True,
            signing_used=True,
                http_status_code=response.status_code,
                response_size_bytes=response_size_bytes,
                response_metadata=_merge_audit_metadata(
                    {
                        "symbol": MANUAL_TESTNET_ORDER_SYMBOL,
                        "side": MANUAL_TESTNET_ORDER_SIDE,
                        "type": MANUAL_TESTNET_ORDER_TYPE,
                        "exchange_status": exchange_status,
                    },
                    proposal_audit_metadata,
                ),
                **gate_state.flags,
            )
        )
    return ManualTestnetOrderAttemptResult(
        operation=operation,
        status=ManualTestnetOrderAttemptStatus.SUCCEEDED,
        payload=payload,
        audit_record=record,
        audit_storage=audits.storage_status(),
    )


async def fetch_manual_order_status(
    settings: Settings,
    *,
    lookup: ManualTestnetOrderLookup,
    approvals: LocalApprovalRepository,
    artifact_reviews: LocalArtifactReviewRepository,
    runs: LocalRunRecordRepository,
    pause: LocalOperationalPauseRepository,
    audits: LocalManualTestnetOrderAuditRepository,
    transport: ManualTestnetOrderTransport | None = None,
    server_time_transport: ServerTimeTransport | None = None,
) -> ManualTestnetOrderAttemptResult:
    operation = "manual_order_status_fetch"
    return await _run_lookup_operation(
        settings,
        operation=operation,
        endpoint_path=MANUAL_TESTNET_ORDER_ENDPOINT_PATH,
        lookup=lookup,
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        transport=transport or _default_manual_order_get_transport,
        server_time_transport=server_time_transport,
        success_reason="Manual testnet order status fetch succeeded",
        auth_failure_fallback=(
            "Manual testnet order status fetch returned an authentication or signature failure"
        ),
        http_failure_fallback=(
            "Manual testnet order status fetch returned a non-success HTTP status"
        ),
        network_failure_reason="Manual testnet order status fetch failed with a network error",
        timeout_failure_reason="Manual testnet order status fetch timed out and failed closed",
        payload_builder=_build_fetch_order_payload,
    )


async def list_manual_open_orders(
    settings: Settings,
    *,
    approvals: LocalApprovalRepository,
    artifact_reviews: LocalArtifactReviewRepository,
    runs: LocalRunRecordRepository,
    pause: LocalOperationalPauseRepository,
    audits: LocalManualTestnetOrderAuditRepository,
    transport: ManualTestnetOrderTransport | None = None,
    server_time_transport: ServerTimeTransport | None = None,
) -> ManualTestnetOrderAttemptResult:
    operation = "manual_open_orders_list"
    gate_state = _evaluate_gate_state(
        settings,
        approvals,
        artifact_reviews,
        runs,
        pause,
        operation,
    )
    started_at = datetime.now(UTC)
    recovery_mode_active = _recovery_mode_active(operation, gate_state.pause_state)
    blocked_reason = _blocked_reason(
        settings=settings,
        pause_state=gate_state.pause_state,
        allow_recovery_during_pause=recovery_mode_active,
        **gate_state.flags,
    )
    if blocked_reason is not None:
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=ManualTestnetOrderAttemptStatus.BLOCKED,
                reason=blocked_reason,
                pause_state=gate_state.pause_state,
                started_at=started_at,
                completed_at=started_at,
                duration_ms=0,
                credential_values_used=False,
                signing_used=False,
                recovery_mode_active=recovery_mode_active,
                **gate_state.flags,
            )
        )
        raise ManualTestnetOrderRuntimeError(
            message=blocked_reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=403,
        )
    if _is_rate_limited(
        audits.rate_limit_anchor(operation),
        settings.manual_testnet_order_runtime.minimum_interval_seconds,
    ):
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=ManualTestnetOrderAttemptStatus.RATE_LIMITED,
                reason="Manual testnet open orders listing is locally rate-limited",
                pause_state=gate_state.pause_state,
                started_at=started_at,
                completed_at=started_at,
                duration_ms=0,
                credential_values_used=False,
                signing_used=False,
                recovery_mode_active=recovery_mode_active,
                **gate_state.flags,
            )
        )
        raise ManualTestnetOrderRuntimeError(
            message=record.reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=429,
        )
    try:
        request_url, headers = await _build_signed_request_url(
            settings,
            endpoint_path=MANUAL_TESTNET_OPEN_ORDERS_ENDPOINT_PATH,
            params=[
                ("symbol", MANUAL_TESTNET_ORDER_SYMBOL),
                ("recvWindow", str(settings.manual_testnet_order_runtime.recv_window_ms)),
                ("timestamp", str(int(datetime.now(UTC).timestamp() * 1000))),
            ],
            server_time_transport=server_time_transport,
        )
    except ManualTestnetOrderSigningError as exc:
        completed_at = datetime.now(UTC)
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=ManualTestnetOrderAttemptStatus.SIGNING_ERROR,
                reason=str(exc),
                pause_state=gate_state.pause_state,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=_duration_ms(started_at, completed_at),
                credential_values_used=True,
                signing_used=False,
                response_metadata=exc.audit_metadata,
                recovery_mode_active=recovery_mode_active,
                **gate_state.flags,
            )
        )
        raise ManualTestnetOrderRuntimeError(
            message=str(exc),
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=422,
        ) from exc
    transport = transport or _default_manual_order_get_transport
    response = await _perform_transport_call(
        settings=settings,
        operation=operation,
        request_url=request_url,
        headers=headers,
        started_at=started_at,
        pause_state=gate_state.pause_state,
        gate_flags=gate_state.flags,
        recovery_mode_active=recovery_mode_active,
        audits=audits,
        transport=transport,
        timeout_failure_reason="Manual testnet open orders listing timed out and failed closed",
        network_failure_reason="Manual testnet open orders listing failed with a network error",
    )
    completed_at = datetime.now(UTC)
    duration_ms = _duration_ms(started_at, completed_at)
    response_size_bytes = len(response.content)
    if response.status_code in {401, 403}:
        exchange_diagnostic = _extract_exchange_diagnostic(response)
        reason = _http_error_reason(
            fallback=(
                "Manual testnet open orders listing returned an authentication or signature failure"
            ),
            exchange_diagnostic=exchange_diagnostic,
        )
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=ManualTestnetOrderAttemptStatus.AUTH_FAILURE,
                reason=reason,
                pause_state=gate_state.pause_state,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=duration_ms,
                credential_values_used=True,
                signing_used=True,
                http_status_code=response.status_code,
                response_size_bytes=response_size_bytes,
                response_metadata=exchange_diagnostic,
                recovery_mode_active=recovery_mode_active,
                **gate_state.flags,
            )
        )
        raise ManualTestnetOrderRuntimeError(
            message=record.reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            exchange_diagnostic=exchange_diagnostic,
            status_code=502,
        )
    if response.status_code // 100 != 2:
        exchange_diagnostic = _extract_exchange_diagnostic(response)
        reason = _http_error_reason(
            fallback="Manual testnet open orders listing returned a non-success HTTP status",
            exchange_diagnostic=exchange_diagnostic,
        )
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=ManualTestnetOrderAttemptStatus.HTTP_ERROR,
                reason=reason,
                pause_state=gate_state.pause_state,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=duration_ms,
                credential_values_used=True,
                signing_used=True,
                http_status_code=response.status_code,
                response_size_bytes=response_size_bytes,
                response_metadata=exchange_diagnostic,
                recovery_mode_active=recovery_mode_active,
                **gate_state.flags,
            )
        )
        raise ManualTestnetOrderRuntimeError(
            message=record.reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            exchange_diagnostic=exchange_diagnostic,
            status_code=502,
        )
    payload = _build_open_orders_payload(response, completed_at, started_at)
    open_orders = payload.get("open_orders")
    open_order_count = len(open_orders) if isinstance(open_orders, list) else 0
    record = audits.append(
        _build_audit_record(
            settings=settings,
            operation=operation,
            status=ManualTestnetOrderAttemptStatus.SUCCEEDED,
            reason="Manual testnet open orders listing succeeded",
            pause_state=gate_state.pause_state,
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=duration_ms,
            credential_values_used=True,
            signing_used=True,
            http_status_code=response.status_code,
            response_size_bytes=response_size_bytes,
            response_metadata={
                "symbol": MANUAL_TESTNET_ORDER_SYMBOL,
                "open_order_count": open_order_count,
            },
            recovery_mode_active=recovery_mode_active,
            **gate_state.flags,
        )
    )
    return ManualTestnetOrderAttemptResult(
        operation=operation,
        status=ManualTestnetOrderAttemptStatus.SUCCEEDED,
        payload=payload,
        audit_record=record,
        audit_storage=audits.storage_status(),
    )


async def cancel_manual_order(
    settings: Settings,
    *,
    lookup: ManualTestnetOrderLookup,
    approvals: LocalApprovalRepository,
    artifact_reviews: LocalArtifactReviewRepository,
    runs: LocalRunRecordRepository,
    pause: LocalOperationalPauseRepository,
    audits: LocalManualTestnetOrderAuditRepository,
    transport: ManualTestnetOrderTransport | None = None,
    server_time_transport: ServerTimeTransport | None = None,
) -> ManualTestnetOrderAttemptResult:
    operation = "manual_order_cancel"
    return await _run_lookup_operation(
        settings,
        operation=operation,
        endpoint_path=MANUAL_TESTNET_ORDER_ENDPOINT_PATH,
        lookup=lookup,
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        transport=transport or _default_manual_order_delete_transport,
        server_time_transport=server_time_transport,
        success_reason="Manual testnet order cancel succeeded",
        auth_failure_fallback=(
            "Manual testnet order cancel returned an authentication or signature failure"
        ),
        http_failure_fallback="Manual testnet order cancel returned a non-success HTTP status",
        network_failure_reason="Manual testnet order cancel failed with a network error",
        timeout_failure_reason="Manual testnet order cancel timed out and failed closed",
        payload_builder=_build_cancel_order_payload,
    )


def plan_manual_limit_buy_signal_preview(
    signal: ManualLimitBuySignal,
    *,
    created_at: datetime | None = None,
) -> tuple[ManualLimitBuyOrderRequest, dict[str, object]]:
    created = created_at or datetime.now(UTC)
    if created.tzinfo is None:
        msg = "created_at must be timezone-aware"
        raise ValueError(msg)
    validation_error = _validate_signal(signal)
    if validation_error is not None:
        raise ValueError(validation_error)
    entry = Decimal(signal.entry)
    price = entry.quantize(Decimal("0.01"), rounding=ROUND_DOWN)
    if price <= Decimal("0"):
        msg = "Manual testnet signal entry must round down to a positive LIMIT price"
        raise ValueError(msg)
    quantity = (MANUAL_TESTNET_SIGNAL_PREVIEW_MAX_NOTIONAL / price).quantize(
        Decimal("0.00000001"), rounding=ROUND_DOWN
    )
    if quantity <= Decimal("0"):
        msg = "Manual testnet signal entry produced a zero-sized preview quantity"
        raise ValueError(msg)
    bounded_quantity = min(quantity, MANUAL_TESTNET_ORDER_MAX_QUANTITY)
    request = ManualLimitBuyOrderRequest(
        symbol=MANUAL_TESTNET_ORDER_SYMBOL,
        side=MANUAL_TESTNET_ORDER_SIDE,
        order_type=MANUAL_TESTNET_ORDER_TYPE,
        quantity=f"{bounded_quantity:.8f}",
        price=f"{price:.2f}",
        client_order_id=signal.client_order_id,
    )
    return request, {
        "signal_type": signal.signal_type,
        "timeframe": signal.timeframe,
        "entry": signal.entry,
        "stop": signal.stop,
        "target": signal.target,
        "risk_reward_ratio": _risk_reward_ratio(signal.entry, signal.stop, signal.target),
        "max_notional": f"{MANUAL_TESTNET_SIGNAL_PREVIEW_MAX_NOTIONAL:.2f}",
        "created_at": _utc_iso8601(created),
    }


async def propose_manual_limit_buy_signal_preview(
    settings: Settings,
    *,
    signal: ManualLimitBuySignal,
    approvals: LocalApprovalRepository,
    artifact_reviews: LocalArtifactReviewRepository,
    runs: LocalRunRecordRepository,
    pause: LocalOperationalPauseRepository,
    audits: LocalManualTestnetOrderAuditRepository,
    proposals: LocalManualTestnetOrderProposalRepository,
    allowlist: LocalManualTestnetOrderAllowlistRepository | None = None,
    transport: ManualTestnetOrderTransport | None = None,
    server_time_transport: ServerTimeTransport | None = None,
) -> dict[str, object]:
    created_at = datetime.now(UTC)
    request, signal_metadata = plan_manual_limit_buy_signal_preview(signal, created_at=created_at)
    preview_result = await preview_manual_limit_buy_order(
        settings,
        request=request,
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        operation="manual_limit_buy_preview_proposal",
    )
    if allowlist is not None and allowlist.has_active(signal.signal_type, request.symbol):
        place_result = await place_manual_limit_buy_order(
            settings,
            request=request,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            allowlist=allowlist,
            strategy=signal.signal_type,
            transport=transport,
            server_time_transport=server_time_transport,
        )
        place_payload = place_result.payload
        return {
            "proposal_kind": "manual_testnet_limit_buy_signal_preview_auto_executed",
            "result_kind": place_payload.get("result_kind"),
            "order": place_payload.get("order"),
            "signal": signal_metadata,
            "preview": preview_result.payload,
            "metadata": {
                "execution_mode": "testnet",
                "runtime_exchange_enabled": False,
                "credential_values_used": True,
                "signing_used": True,
                "automated_placement": True,
                "allowlist_auto_executed": True,
                "strategy": signal.signal_type,
            },
        }
    preview_digest = _proposal_preview_digest(request)
    try:
        proposal = proposals.create(
            ManualLimitBuyProposal(
                proposal_id=_proposal_id(preview_digest, created_at),
                preview_digest=preview_digest,
                signal=signal,
                request=request,
                created_at=created_at,
                expires_at=created_at + MANUAL_TESTNET_ORDER_PROPOSAL_TTL,
            )
        )
    except ManualTestnetOrderProposalStoreError as exc:
        record = audit_manual_testnet_order_local_failure(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            operation="manual_limit_buy_preview_proposal",
            reason=str(exc),
            response_metadata={"preview_digest": preview_digest},
        )
        raise ManualTestnetOrderRuntimeError(
            message=str(exc),
            audit_record=record,
            audit_storage=audits.storage_status(),
            proposal_storage=exc.storage_status,
            status_code=exc.status_code,
        ) from exc
    return {
        "proposal_kind": "manual_testnet_limit_buy_signal_preview_proposal",
        "proposal": {
            "proposal_id": proposal.proposal_id,
            "preview_digest": proposal.preview_digest,
            "created_at": _utc_iso8601(proposal.created_at),
            "expires_at": _utc_iso8601(proposal.expires_at),
            "requires_explicit_confirmation": True,
        },
        "signal": signal_metadata,
        "preview": preview_result.payload,
        "metadata": {
            "execution_mode": "testnet",
            "runtime_exchange_enabled": False,
            "credential_values_used": False,
            "signing_used": False,
            "automated_placement": False,
        },
    }


async def confirm_manual_limit_buy_signal_preview(
    settings: Settings,
    *,
    proposal_id: str,
    request: ManualLimitBuyOrderRequest,
    approvals: LocalApprovalRepository,
    artifact_reviews: LocalArtifactReviewRepository,
    runs: LocalRunRecordRepository,
    pause: LocalOperationalPauseRepository,
    audits: LocalManualTestnetOrderAuditRepository,
    proposals: LocalManualTestnetOrderProposalRepository,
    transport: ManualTestnetOrderTransport | None = None,
    server_time_transport: ServerTimeTransport | None = None,
    allowlist: LocalManualTestnetOrderAllowlistRepository | None = None,
) -> ManualTestnetOrderAttemptResult:
    now = datetime.now(UTC)
    preview_digest = _proposal_preview_digest(request)
    try:
        proposal = proposals.consume(proposal_id, preview_digest=preview_digest, now=now)
    except ManualTestnetOrderProposalStoreError as exc:
        record = audit_manual_testnet_order_local_failure(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            operation="manual_limit_buy_place_confirmation",
            reason=str(exc),
            response_metadata={
                "proposal_id": proposal_id,
                "preview_digest": preview_digest,
            },
        )
        raise ManualTestnetOrderRuntimeError(
            message=str(exc),
            audit_record=record,
            audit_storage=audits.storage_status(),
            proposal_storage=exc.storage_status,
            status_code=exc.status_code,
        ) from exc
    if proposal is None:
        failure_reason = (
            "Manual testnet preview proposal is stale or invalid"
            if not proposals.has_active(proposal_id, now=now)
            else "Manual testnet preview confirmation does not match the active proposal"
        )
        record = audit_manual_testnet_order_local_failure(
            settings,
            approvals=approvals,
            artifact_reviews=artifact_reviews,
            runs=runs,
            pause=pause,
            audits=audits,
            operation="manual_limit_buy_place_confirmation",
            reason=failure_reason,
            response_metadata={
                "proposal_id": proposal_id,
                "preview_digest": preview_digest,
            },
        )
        raise ManualTestnetOrderRuntimeError(
            message=failure_reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=409,
        )
    result = await place_manual_limit_buy_order(
        settings,
        request=request,
        approvals=approvals,
        artifact_reviews=artifact_reviews,
        runs=runs,
        pause=pause,
        audits=audits,
        proposal_audit_metadata=_proposal_audit_metadata(proposal),
        transport=transport,
        server_time_transport=server_time_transport,
    )
    if allowlist is not None:
        try:
            entry = allowlist.approve(
                strategy=proposal.signal.signal_type,
                symbol=request.symbol,
                operator_label="confirmed-preview-placement",
                reason="First confirmed placement grants trusted auto-execute for this pair",
            )
        except OSError as exc:
            failure_reason = (
                "Manual testnet LIMIT BUY placement succeeded, but the trusted allowlist "
                "approval could not be persisted; operator recovery required"
            )
            failure_record = audit_manual_testnet_order_local_failure(
                settings,
                approvals=approvals,
                artifact_reviews=artifact_reviews,
                runs=runs,
                pause=pause,
                audits=audits,
                operation="manual_testnet_order_allowlist_approve",
                reason=failure_reason,
                response_metadata={
                    "placement_audit_id": result.audit_record.audit_id,
                    "placement_status": result.status.value,
                    "strategy": proposal.signal.signal_type,
                    "symbol": request.symbol,
                    "persist_error": str(exc),
                },
            )
            raise ManualTestnetOrderRuntimeError(
                message=failure_reason,
                audit_record=failure_record,
                audit_storage=audits.storage_status(),
                status_code=503,
            ) from exc
        audit_manual_testnet_order_allowlist_mutation(
            settings,
            audits=audits,
            operation="manual_testnet_order_allowlist_approve",
            reason="Manual testnet order allowlist entry approved after confirmed placement",
            response_metadata={
                "strategy": entry.strategy,
                "symbol": entry.symbol,
                "entry_id": entry.entry_id,
                "operator_label": entry.operator_label,
                "status": entry.status.value,
            },
        )
    return result


def audit_manual_testnet_order_auth_failure(
    settings: Settings,
    *,
    audits: LocalManualTestnetOrderAuditRepository,
    operation: str,
    reason: str,
) -> ManualTestnetOrderAuditRecord:
    started_at = datetime.now(UTC)
    return audits.append(
        _build_audit_record(
            settings=settings,
            operation=operation,
            status=ManualTestnetOrderAttemptStatus.AUTH_FAILURE,
            reason=reason,
            authenticated_read_only_gate_ready=False,
            authenticated_transport_boundary_ready=False,
            authenticated_transport_runtime_gate_ready=False,
            authenticated_runtime_preflight_ready=False,
            pre_testnet_ready=False,
            runtime_testnet_ready=False,
            pause_state=OperationalPauseState(),
            started_at=started_at,
            completed_at=started_at,
            duration_ms=0,
            credential_values_used=False,
            signing_used=False,
        )
    )


def audit_manual_testnet_order_local_failure(
    settings: Settings,
    *,
    approvals: LocalApprovalRepository,
    artifact_reviews: LocalArtifactReviewRepository,
    runs: LocalRunRecordRepository,
    pause: LocalOperationalPauseRepository,
    audits: LocalManualTestnetOrderAuditRepository,
    operation: str,
    reason: str,
    response_metadata: dict[str, object] | None = None,
) -> ManualTestnetOrderAuditRecord:
    gate_state = _evaluate_gate_state(settings, approvals, artifact_reviews, runs, pause, operation)
    started_at = datetime.now(UTC)
    return audits.append(
        _build_audit_record(
            settings=settings,
            operation=operation,
            status=ManualTestnetOrderAttemptStatus.BLOCKED,
            reason=reason,
            pause_state=gate_state.pause_state,
            started_at=started_at,
            completed_at=started_at,
            duration_ms=0,
            credential_values_used=False,
            signing_used=False,
            response_metadata=response_metadata,
            **gate_state.flags,
        )
    )


def audit_manual_testnet_order_allowlist_mutation(
    settings: Settings,
    *,
    audits: LocalManualTestnetOrderAuditRepository,
    operation: str,
    reason: str,
    response_metadata: dict[str, object] | None = None,
) -> ManualTestnetOrderAuditRecord:
    started_at = datetime.now(UTC)
    return audits.append(
        _build_audit_record(
            settings=settings,
            operation=operation,
            status=ManualTestnetOrderAttemptStatus.SUCCEEDED,
            reason=reason,
            authenticated_read_only_gate_ready=False,
            authenticated_transport_boundary_ready=False,
            authenticated_transport_runtime_gate_ready=False,
            authenticated_runtime_preflight_ready=False,
            pre_testnet_ready=False,
            runtime_testnet_ready=False,
            pause_state=OperationalPauseState(),
            started_at=started_at,
            completed_at=started_at,
            duration_ms=0,
            credential_values_used=False,
            signing_used=False,
            response_metadata=response_metadata,
        )
    )


def manual_limit_buy_proposal_to_dict(proposal: ManualLimitBuyProposal) -> dict[str, object]:
    return {
        "proposal_id": proposal.proposal_id,
        "preview_digest": proposal.preview_digest,
        "signal": {
            "signal_type": proposal.signal.signal_type,
            "entry": proposal.signal.entry,
            "stop": proposal.signal.stop,
            "target": proposal.signal.target,
            "timeframe": proposal.signal.timeframe,
            "client_order_id": proposal.signal.client_order_id,
        },
        "request": {
            "symbol": proposal.request.symbol,
            "side": proposal.request.side,
            "order_type": proposal.request.order_type,
            "quantity": proposal.request.quantity,
            "price": proposal.request.price,
            "client_order_id": proposal.request.client_order_id,
        },
        "created_at": proposal.created_at.isoformat(),
        "expires_at": proposal.expires_at.isoformat(),
    }


def manual_limit_buy_proposal_from_dict(payload: Mapping[str, object]) -> ManualLimitBuyProposal:
    signal_payload = payload.get("signal")
    request_payload = payload.get("request")
    if not isinstance(signal_payload, Mapping) or not isinstance(request_payload, Mapping):
        msg = "proposal payload is invalid"
        raise ValueError(msg)
    return ManualLimitBuyProposal(
        proposal_id=str(payload["proposal_id"]),
        preview_digest=str(payload["preview_digest"]),
        signal=ManualLimitBuySignal(
            signal_type=str(signal_payload["signal_type"]),
            entry=str(signal_payload["entry"]),
            stop=str(signal_payload["stop"]),
            target=str(signal_payload["target"]),
            timeframe=(
                str(signal_payload["timeframe"])
                if signal_payload.get("timeframe") is not None
                else None
            ),
            client_order_id=(
                str(signal_payload["client_order_id"])
                if signal_payload.get("client_order_id") is not None
                else None
            ),
        ),
        request=ManualLimitBuyOrderRequest(
            symbol=str(request_payload["symbol"]),
            side=str(request_payload["side"]),
            order_type=str(request_payload["order_type"]),
            quantity=str(request_payload["quantity"]),
            price=str(request_payload["price"]),
            client_order_id=(
                str(request_payload["client_order_id"])
                if request_payload.get("client_order_id") is not None
                else None
            ),
        ),
        created_at=datetime.fromisoformat(str(payload["created_at"])),
        expires_at=datetime.fromisoformat(str(payload["expires_at"])),
    )


def manual_testnet_order_audit_record_to_dict(
    record: ManualTestnetOrderAuditRecord,
) -> dict[str, Any]:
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
        "manual_testnet_order_runtime_enabled": record.manual_testnet_order_runtime_enabled,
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
        "recovery_mode_active": record.recovery_mode_active,
        "recovery_mode_reason": record.recovery_mode_reason,
    }


def manual_testnet_order_audit_record_from_dict(
    payload: dict[str, Any],
) -> ManualTestnetOrderAuditRecord:
    return ManualTestnetOrderAuditRecord(
        audit_id=str(payload["audit_id"]),
        phase=str(payload["phase"]),
        record_kind=str(payload["record_kind"]),
        operation=str(payload["operation"]),
        endpoint_host=str(payload["endpoint_host"]),
        endpoint_path=str(payload["endpoint_path"]),
        execution_mode=str(payload["execution_mode"]),
        status=ManualTestnetOrderAttemptStatus(str(payload["status"])),
        reason=str(payload["reason"]),
        manual_testnet_order_runtime_enabled=bool(payload["manual_testnet_order_runtime_enabled"]),
        authenticated_read_only_gate_ready=bool(payload["authenticated_read_only_gate_ready"]),
        authenticated_transport_boundary_ready=bool(payload["authenticated_transport_boundary_ready"]),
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
        recovery_mode_active=bool(payload.get("recovery_mode_active", False)),
        recovery_mode_reason=(
            str(payload["recovery_mode_reason"])
            if payload.get("recovery_mode_reason") is not None
            else None
        ),
    )


def manual_testnet_order_attempt_result_to_dict(
    result: ManualTestnetOrderAttemptResult,
) -> dict[str, Any]:
    return {
        "operation": result.operation,
        "status": result.status.value,
        "payload": result.payload,
        "audit_record": manual_testnet_order_audit_record_to_dict(result.audit_record),
        "audit_storage": result.audit_storage,
    }


@dataclass(frozen=True)
class _GateState:
    pause_state: OperationalPauseState
    flags: dict[str, Any]


def _evaluate_gate_state(
    settings: Settings,
    approvals: LocalApprovalRepository,
    artifact_reviews: LocalArtifactReviewRepository,
    runs: LocalRunRecordRepository,
    pause: LocalOperationalPauseRepository,
    operation: str,
) -> _GateState:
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
    return _GateState(
        pause_state=pause_state,
        flags={
            "authenticated_read_only_gate_ready": authenticated_read_only_gate.ready,
            "authenticated_transport_boundary_ready": authenticated_transport_boundary.ready,
            "authenticated_transport_runtime_gate_ready": (
                authenticated_transport_runtime_gate.ready
            ),
            "authenticated_runtime_preflight_ready": authenticated_runtime_preflight.ready,
            "pre_testnet_ready": _pre_testnet_ready_for_operation(
                operation,
                pause_state,
                pre_testnet_package,
            ),
            "runtime_testnet_ready": runtime_testnet_report.ready,
        },
    )


def _pre_testnet_ready_for_operation(
    operation: str,
    pause_state: OperationalPauseState,
    package: PreTestnetReadinessPackage,
) -> bool:
    if package.ready or not _recovery_mode_active(operation, pause_state):
        return package.ready
    allowed_pause_sections = {
        "pause_rollback_availability",
        "paper_backtest_import_readiness",
    }
    for section in package.sections:
        if section.status is PreTestnetSectionStatus.PASSED:
            continue
        if (
            section.key in allowed_pause_sections
            and section.blockers == ("Operational pause is active",)
        ):
            continue
        return False
    return True


async def _default_manual_order_transport(
    url: str, headers: Mapping[str, str], timeout_seconds: float
) -> httpx.Response:
    async with httpx.AsyncClient(timeout=timeout_seconds, follow_redirects=False) as client:
        return await client.post(url, headers=dict(headers))


async def _default_manual_order_get_transport(
    url: str, headers: Mapping[str, str], timeout_seconds: float
) -> httpx.Response:
    async with httpx.AsyncClient(timeout=timeout_seconds, follow_redirects=False) as client:
        return await client.get(url, headers=dict(headers))


async def _default_manual_order_delete_transport(
    url: str, headers: Mapping[str, str], timeout_seconds: float
) -> httpx.Response:
    async with httpx.AsyncClient(timeout=timeout_seconds, follow_redirects=False) as client:
        return await client.delete(url, headers=dict(headers))


async def _build_signed_order_request(
    settings: Settings,
    request: ManualLimitBuyOrderRequest,
    *,
    server_time_transport: ServerTimeTransport | None = None,
) -> tuple[str, dict[str, str]]:
    return await _build_signed_request_url(
        settings,
        endpoint_path=MANUAL_TESTNET_ORDER_ENDPOINT_PATH,
        params=_place_order_params(settings, request),
        server_time_transport=server_time_transport,
    )


async def _build_signed_request_url(
    settings: Settings,
    *,
    endpoint_path: str,
    params: list[tuple[str, str]],
    server_time_transport: ServerTimeTransport | None = None,
) -> tuple[str, dict[str, str]]:
    api_key = settings.testnet_api_key
    api_secret = settings.testnet_api_secret
    if not api_key or not api_secret:
        raise ManualTestnetOrderSigningError(
            "Manual testnet LIMIT BUY requires both BINANCE_TESTNET_API_KEY and "
            "BINANCE_TESTNET_API_SECRET"
        )
    if not api_key.isascii() or not api_secret.isascii():
        raise ManualTestnetOrderSigningError(
            "Manual testnet LIMIT BUY credentials must be ASCII-only"
        )
    if any(character.isspace() for character in api_key + api_secret):
        raise ManualTestnetOrderSigningError(
            "Manual testnet LIMIT BUY credentials must not contain whitespace"
        )
    try:
        signed_timestamp = await resolve_signed_request_timestamp(
            timeout_seconds=settings.manual_testnet_order_runtime.timeout_seconds,
            transport=server_time_transport,
        )
    except SignedRequestTimeSyncError as exc:
        raise ManualTestnetOrderSigningError(
            str(exc),
            audit_metadata=exc.audit_metadata(),
            credential_values_used=True,
        ) from exc
    normalized_params = [
        (key, signed_timestamp.timestamp_ms if key == "timestamp" else value)
        for key, value in params
    ]
    canonical_query = urlencode(normalized_params)
    signature = hmac.new(
        api_secret.encode("utf-8"), canonical_query.encode("utf-8"), sha256
    ).hexdigest()
    return (
        f"{BINANCE_SPOT_TESTNET_BASE_URL}{endpoint_path}?{canonical_query}&signature={signature}",
        {"X-MBX-APIKEY": api_key},
    )


def _place_order_params(
    settings: Settings,
    request: ManualLimitBuyOrderRequest,
) -> list[tuple[str, str]]:
    params: list[tuple[str, str]] = [
        ("symbol", MANUAL_TESTNET_ORDER_SYMBOL),
        ("side", MANUAL_TESTNET_ORDER_SIDE),
        ("type", MANUAL_TESTNET_ORDER_TYPE),
        ("timeInForce", MANUAL_TESTNET_ORDER_TIME_IN_FORCE),
        ("quantity", request.quantity),
        ("price", request.price),
        ("recvWindow", str(settings.manual_testnet_order_runtime.recv_window_ms)),
        ("timestamp", str(int(datetime.now(UTC).timestamp() * 1000))),
    ]
    if request.client_order_id is not None:
        params.append(("newClientOrderId", request.client_order_id))
    return params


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
    allow_recovery_during_pause: bool = False,
    allowlist_active: bool | None = None,
) -> str | None:
    if settings.testnet_execution.enabled is False:
        return "Testnet execution is disabled by testnet_execution.enabled"
    runtime_settings = settings.manual_testnet_order_runtime
    if runtime_settings.enabled is False:
        return "Manual testnet order runtime enablement is disabled"
    if runtime_settings.available_operations != MANUAL_TESTNET_ORDER_ALLOWED_OPERATIONS:
        return "Manual testnet order runtime allowlist is invalid"
    if settings.execution_mode != "testnet":
        return "Manual testnet LIMIT BUY requires EXECUTION_MODE=testnet"
    if settings.binance_base_url != BINANCE_SPOT_TESTNET_BASE_URL:
        return "Manual testnet LIMIT BUY requires the exact bounded Binance spot testnet base URL"
    if pause_state.paused and not allow_recovery_during_pause:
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
    if allowlist_active is False:
        return (
            "Manual testnet LIMIT BUY for this (strategy, symbol) pair requires "
            "preview and explicit confirmation before first placement"
        )
    return None


def _validate_request(request: ManualLimitBuyOrderRequest) -> str | None:
    if request.symbol != MANUAL_TESTNET_ORDER_SYMBOL:
        return "Manual testnet order symbol must be BTCUSDT"
    if request.side != MANUAL_TESTNET_ORDER_SIDE:
        return "Manual testnet order side must be BUY"
    if request.order_type != MANUAL_TESTNET_ORDER_TYPE:
        return "Manual testnet order type must be LIMIT"
    quantity_error = _validate_decimal_string(
        request.quantity,
        maximum=MANUAL_TESTNET_ORDER_MAX_QUANTITY,
        maximum_scale=8,
        field_name="quantity",
    )
    if quantity_error is not None:
        return quantity_error
    price_error = _validate_decimal_string(
        request.price,
        maximum=MANUAL_TESTNET_ORDER_MAX_PRICE,
        maximum_scale=2,
        field_name="price",
    )
    if price_error is not None:
        return price_error
    if Decimal(request.quantity) * Decimal(request.price) > MANUAL_TESTNET_ORDER_MAX_NOTIONAL:
        return (
            "Manual testnet order notional (quantity x price) must not exceed "
            f"{MANUAL_TESTNET_ORDER_MAX_NOTIONAL} USDT"
        )
    if request.client_order_id is not None and not CLIENT_ORDER_ID_PATTERN.fullmatch(
        request.client_order_id
    ):
        return "Manual testnet order client_order_id is invalid"
    return None


def _validate_signal(signal: ManualLimitBuySignal) -> str | None:
    if signal.signal_type not in MANUAL_TESTNET_ALLOWED_SIGNAL_TYPES:
        return "Manual testnet signal type must be long_pullback or long_breakout"
    entry_error = _validate_decimal_string(
        signal.entry,
        maximum=MANUAL_TESTNET_ORDER_MAX_PRICE,
        maximum_scale=8,
        field_name="signal entry",
    )
    if entry_error is not None:
        return entry_error
    stop_error = _validate_decimal_string(
        signal.stop,
        maximum=MANUAL_TESTNET_ORDER_MAX_PRICE,
        maximum_scale=8,
        field_name="signal stop",
    )
    if stop_error is not None:
        return stop_error
    target_error = _validate_decimal_string(
        signal.target,
        maximum=MANUAL_TESTNET_ORDER_MAX_PRICE,
        maximum_scale=8,
        field_name="signal target",
    )
    if target_error is not None:
        return target_error
    if Decimal(signal.stop) >= Decimal(signal.entry):
        return "Manual testnet long signal stop must be below entry"
    if Decimal(signal.target) <= Decimal(signal.entry):
        return "Manual testnet long signal target must be above entry"
    if signal.client_order_id is not None and not CLIENT_ORDER_ID_PATTERN.fullmatch(
        signal.client_order_id
    ):
        return "Manual testnet order client_order_id is invalid"
    return None


def _validate_lookup(lookup: ManualTestnetOrderLookup) -> str | None:
    has_order_id = lookup.order_id is not None
    has_client_order_id = lookup.client_order_id is not None
    if has_order_id == has_client_order_id:
        return "Manual testnet order lookup requires exactly one of order_id or client_order_id"
    if lookup.order_id is not None and (
        not lookup.order_id.isdecimal() or int(lookup.order_id) <= 0
    ):
        return "Manual testnet order order_id must be a positive integer string"
    if lookup.client_order_id is not None and not CLIENT_ORDER_ID_PATTERN.fullmatch(
        lookup.client_order_id
    ):
        return "Manual testnet order client_order_id is invalid"
    return None


def _validate_decimal_string(
    value: str,
    *,
    maximum: Decimal,
    maximum_scale: int,
    field_name: str,
) -> str | None:
    if (
        not value
        or value.startswith(("+", "-"))
        or any(marker in value.lower() for marker in ("e", "inf", "nan"))
    ):
        return f"Manual testnet order {field_name} must be a positive fixed-point decimal string"
    try:
        decimal_value = Decimal(value)
    except InvalidOperation:
        return f"Manual testnet order {field_name} must be a positive fixed-point decimal string"
    if format(decimal_value, "f") != value or decimal_value <= Decimal("0"):
        return f"Manual testnet order {field_name} must be a positive fixed-point decimal string"
    scale = len(value.split(".", 1)[1]) if "." in value else 0
    if scale > maximum_scale:
        return f"Manual testnet order {field_name} has too many decimal places"
    if decimal_value > maximum:
        return f"Manual testnet order {field_name} exceeds the canary maximum"
    return None


def _build_preview_payload(
    request: ManualLimitBuyOrderRequest,
    created_at: datetime,
) -> dict[str, object]:
    return {
        "preview_kind": "manual_testnet_limit_buy_preview",
        "order": {
            "symbol": MANUAL_TESTNET_ORDER_SYMBOL,
            "side": MANUAL_TESTNET_ORDER_SIDE,
            "type": MANUAL_TESTNET_ORDER_TYPE,
            "time_in_force": MANUAL_TESTNET_ORDER_TIME_IN_FORCE,
            "quantity": request.quantity,
            "price": request.price,
            "notional": _notional(request.quantity, request.price),
            "client_order_id": request.client_order_id,
        },
        "metadata": {
            "execution_mode": "testnet",
            "runtime_exchange_enabled": False,
            "credential_values_used": False,
            "signing_used": False,
            "created_at": _utc_iso8601(created_at),
        },
    }


def _build_place_payload(
    request: ManualLimitBuyOrderRequest,
    response: httpx.Response,
    completed_at: datetime,
    started_at: datetime,
) -> dict[str, object]:
    raw_payload = response.json()
    exchange_order_id: int | None = None
    exchange_status = "UNKNOWN"
    exchange_transact_time: str | None = None
    if isinstance(raw_payload, dict):
        if isinstance(raw_payload.get("orderId"), int):
            exchange_order_id = int(raw_payload["orderId"])
        if isinstance(raw_payload.get("status"), str) and raw_payload["status"]:
            exchange_status = raw_payload["status"]
        if isinstance(raw_payload.get("transactTime"), int) and raw_payload["transactTime"] >= 0:
            exchange_transact_time = _utc_iso8601(
                datetime.fromtimestamp(raw_payload["transactTime"] / 1000, UTC)
            )
    return {
        "result_kind": "manual_testnet_limit_buy_place",
        "order": {
            "symbol": MANUAL_TESTNET_ORDER_SYMBOL,
            "side": MANUAL_TESTNET_ORDER_SIDE,
            "type": MANUAL_TESTNET_ORDER_TYPE,
            "time_in_force": MANUAL_TESTNET_ORDER_TIME_IN_FORCE,
            "quantity": request.quantity,
            "price": request.price,
            "notional": _notional(request.quantity, request.price),
            "client_order_id": request.client_order_id,
            "exchange_order_id": exchange_order_id,
            "exchange_status": exchange_status,
            "exchange_transact_time": exchange_transact_time,
        },
        "metadata": {
            "execution_mode": "testnet",
            "runtime_exchange_enabled": False,
            "credential_values_used": True,
            "signing_used": True,
            "request_audit_id": f"manual-order-{started_at.timestamp():.6f}",
            "completed_at": _utc_iso8601(completed_at),
        },
    }


def _build_fetch_order_payload(
    lookup: ManualTestnetOrderLookup,
    response: httpx.Response,
    completed_at: datetime,
    started_at: datetime,
) -> dict[str, object]:
    order = _extract_order_shape(response, completed_at, started_at, lookup=lookup)
    return {
        "result_kind": "manual_testnet_order_status",
        "order": order,
        "metadata": {
            "execution_mode": "testnet",
            "runtime_exchange_enabled": False,
            "credential_values_used": True,
            "signing_used": True,
            "request_audit_id": f"manual-order-{started_at.timestamp():.6f}",
            "completed_at": _utc_iso8601(completed_at),
        },
    }


def _build_cancel_order_payload(
    lookup: ManualTestnetOrderLookup,
    response: httpx.Response,
    completed_at: datetime,
    started_at: datetime,
) -> dict[str, object]:
    order = _extract_order_shape(response, completed_at, started_at, lookup=lookup)
    return {
        "result_kind": "manual_testnet_order_cancel",
        "order": order,
        "metadata": {
            "execution_mode": "testnet",
            "runtime_exchange_enabled": False,
            "credential_values_used": True,
            "signing_used": True,
            "request_audit_id": f"manual-order-{started_at.timestamp():.6f}",
            "completed_at": _utc_iso8601(completed_at),
        },
    }


def _build_open_orders_payload(
    response: httpx.Response,
    completed_at: datetime,
    started_at: datetime,
) -> dict[str, object]:
    try:
        raw_payload = response.json()
    except ValueError:
        raw_payload = []
    sanitized_orders: list[dict[str, object]] = []
    if isinstance(raw_payload, list):
        for item in raw_payload:
            if not isinstance(item, dict):
                continue
            if item.get("symbol") != MANUAL_TESTNET_ORDER_SYMBOL:
                continue
            sanitized_orders.append(
                _sanitize_order_payload(
                    item,
                    lookup=None,
                    completed_at=completed_at,
                    started_at=started_at,
                )
            )
    return {
        "result_kind": "manual_testnet_open_orders",
        "symbol": MANUAL_TESTNET_ORDER_SYMBOL,
        "open_orders": sanitized_orders,
        "metadata": {
            "execution_mode": "testnet",
            "runtime_exchange_enabled": False,
            "credential_values_used": True,
            "signing_used": True,
            "request_audit_id": f"manual-order-{started_at.timestamp():.6f}",
            "completed_at": _utc_iso8601(completed_at),
            "open_order_count": len(sanitized_orders),
        },
    }


def _extract_order_shape(
    response: httpx.Response,
    completed_at: datetime,
    started_at: datetime,
    *,
    lookup: ManualTestnetOrderLookup,
) -> dict[str, object]:
    try:
        raw_payload = response.json()
    except ValueError:
        raw_payload = {}
    if not isinstance(raw_payload, dict):
        raw_payload = {}
    return _sanitize_order_payload(
        raw_payload,
        lookup=lookup,
        completed_at=completed_at,
        started_at=started_at,
    )


def _sanitize_order_payload(
    raw_payload: Mapping[str, object],
    *,
    lookup: ManualTestnetOrderLookup | None,
    completed_at: datetime,
    started_at: datetime,
) -> dict[str, object]:
    exchange_order_id = raw_payload.get("orderId")
    if not isinstance(exchange_order_id, int):
        exchange_order_id = None
    exchange_client_order_id = raw_payload.get("clientOrderId")
    if not isinstance(exchange_client_order_id, str):
        exchange_client_order_id = lookup.client_order_id if lookup is not None else None
    status = raw_payload.get("status")
    if not isinstance(status, str) or not status:
        status = "UNKNOWN"
    side = raw_payload.get("side")
    if not isinstance(side, str) or not side:
        side = MANUAL_TESTNET_ORDER_SIDE
    order_type = raw_payload.get("type")
    if not isinstance(order_type, str) or not order_type:
        order_type = MANUAL_TESTNET_ORDER_TYPE
    time_in_force = raw_payload.get("timeInForce")
    if not isinstance(time_in_force, str) or not time_in_force:
        time_in_force = MANUAL_TESTNET_ORDER_TIME_IN_FORCE
    return {
        "symbol": MANUAL_TESTNET_ORDER_SYMBOL,
        "exchange_order_id": exchange_order_id,
        "client_order_id": exchange_client_order_id,
        "lookup": {
            "order_id": lookup.order_id if lookup is not None else None,
            "client_order_id": lookup.client_order_id if lookup is not None else None,
        },
        "side": side,
        "type": order_type,
        "time_in_force": time_in_force,
        "price": _bounded_decimal_text(raw_payload.get("price")),
        "orig_quantity": _bounded_decimal_text(raw_payload.get("origQty")),
        "executed_quantity": _bounded_decimal_text(raw_payload.get("executedQty")),
        "cumulative_quote_quantity": _bounded_decimal_text(raw_payload.get("cummulativeQuoteQty")),
        "exchange_status": status,
        "exchange_transact_time": _bounded_exchange_time(raw_payload.get("transactTime")),
        "exchange_update_time": _bounded_exchange_time(raw_payload.get("updateTime")),
        "observed_at": _utc_iso8601(completed_at),
        "request_audit_id": f"manual-order-{started_at.timestamp():.6f}",
    }


def _bounded_decimal_text(value: object) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        decimal_value = Decimal(value)
    except InvalidOperation:
        return None
    return format(decimal_value, "f")


def _bounded_exchange_time(value: object) -> str | None:
    if not isinstance(value, int) or value < 0:
        return None
    return _utc_iso8601(datetime.fromtimestamp(value / 1000, UTC))


async def _run_lookup_operation(
    settings: Settings,
    *,
    operation: str,
    endpoint_path: str,
    lookup: ManualTestnetOrderLookup,
    approvals: LocalApprovalRepository,
    artifact_reviews: LocalArtifactReviewRepository,
    runs: LocalRunRecordRepository,
    pause: LocalOperationalPauseRepository,
    audits: LocalManualTestnetOrderAuditRepository,
    transport: ManualTestnetOrderTransport,
    server_time_transport: ServerTimeTransport | None,
    success_reason: str,
    auth_failure_fallback: str,
    http_failure_fallback: str,
    network_failure_reason: str,
    timeout_failure_reason: str,
    payload_builder: Callable[
        [ManualTestnetOrderLookup, httpx.Response, datetime, datetime], dict[str, object]
    ],
) -> ManualTestnetOrderAttemptResult:
    gate_state = _evaluate_gate_state(
        settings,
        approvals,
        artifact_reviews,
        runs,
        pause,
        operation,
    )
    started_at = datetime.now(UTC)
    recovery_mode_active = _recovery_mode_active(operation, gate_state.pause_state)
    blocked_reason = _blocked_reason(
        settings=settings,
        pause_state=gate_state.pause_state,
        allow_recovery_during_pause=recovery_mode_active,
        **gate_state.flags,
    )
    validation_error = _validate_lookup(lookup)
    if blocked_reason is None:
        blocked_reason = validation_error
    if blocked_reason is not None:
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=ManualTestnetOrderAttemptStatus.BLOCKED,
                reason=blocked_reason,
                pause_state=gate_state.pause_state,
                started_at=started_at,
                completed_at=started_at,
                duration_ms=0,
                credential_values_used=False,
                signing_used=False,
                recovery_mode_active=recovery_mode_active,
                **gate_state.flags,
            )
        )
        raise ManualTestnetOrderRuntimeError(
            message=blocked_reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=(
                422
                if validation_error is not None and blocked_reason == validation_error
                else 403
            ),
        )
    if _is_rate_limited(
        audits.rate_limit_anchor(operation),
        settings.manual_testnet_order_runtime.minimum_interval_seconds,
    ):
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=ManualTestnetOrderAttemptStatus.RATE_LIMITED,
                reason=f"{_status_phrase(operation)} is locally rate-limited",
                pause_state=gate_state.pause_state,
                started_at=started_at,
                completed_at=started_at,
                duration_ms=0,
                credential_values_used=False,
                signing_used=False,
                recovery_mode_active=recovery_mode_active,
                **gate_state.flags,
            )
        )
        raise ManualTestnetOrderRuntimeError(
            message=record.reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=429,
        )
    try:
        request_url, headers = await _build_signed_request_url(
            settings,
            endpoint_path=endpoint_path,
            params=_lookup_params(settings, lookup),
            server_time_transport=server_time_transport,
        )
    except ManualTestnetOrderSigningError as exc:
        completed_at = datetime.now(UTC)
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=ManualTestnetOrderAttemptStatus.SIGNING_ERROR,
                reason=str(exc),
                pause_state=gate_state.pause_state,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=_duration_ms(started_at, completed_at),
                credential_values_used=exc.credential_values_used,
                signing_used=False,
                response_metadata=exc.audit_metadata,
                recovery_mode_active=recovery_mode_active,
                **gate_state.flags,
            )
        )
        raise ManualTestnetOrderRuntimeError(
            message=str(exc),
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=422,
        ) from exc
    response = await _perform_transport_call(
        settings=settings,
        operation=operation,
        request_url=request_url,
        headers=headers,
        started_at=started_at,
        pause_state=gate_state.pause_state,
        gate_flags=gate_state.flags,
        recovery_mode_active=recovery_mode_active,
        audits=audits,
        transport=transport,
        timeout_failure_reason=timeout_failure_reason,
        network_failure_reason=network_failure_reason,
    )
    completed_at = datetime.now(UTC)
    duration_ms = _duration_ms(started_at, completed_at)
    response_size_bytes = len(response.content)
    if response.status_code in {401, 403}:
        exchange_diagnostic = _extract_exchange_diagnostic(response)
        reason = _http_error_reason(
            fallback=auth_failure_fallback,
            exchange_diagnostic=exchange_diagnostic,
        )
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=ManualTestnetOrderAttemptStatus.AUTH_FAILURE,
                reason=reason,
                pause_state=gate_state.pause_state,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=duration_ms,
                credential_values_used=True,
                signing_used=True,
                http_status_code=response.status_code,
                response_size_bytes=response_size_bytes,
                response_metadata=exchange_diagnostic,
                recovery_mode_active=recovery_mode_active,
                **gate_state.flags,
            )
        )
        raise ManualTestnetOrderRuntimeError(
            message=record.reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            exchange_diagnostic=exchange_diagnostic,
            status_code=502,
        )
    if response.status_code // 100 != 2:
        exchange_diagnostic = _extract_exchange_diagnostic(response)
        reason = _http_error_reason(
            fallback=http_failure_fallback,
            exchange_diagnostic=exchange_diagnostic,
        )
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=ManualTestnetOrderAttemptStatus.HTTP_ERROR,
                reason=reason,
                pause_state=gate_state.pause_state,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=duration_ms,
                credential_values_used=True,
                signing_used=True,
                http_status_code=response.status_code,
                response_size_bytes=response_size_bytes,
                response_metadata=exchange_diagnostic,
                recovery_mode_active=recovery_mode_active,
                **gate_state.flags,
            )
        )
        raise ManualTestnetOrderRuntimeError(
            message=record.reason,
            audit_record=record,
            audit_storage=audits.storage_status(),
            exchange_diagnostic=exchange_diagnostic,
            status_code=502,
        )
    payload = payload_builder(lookup, response, completed_at, started_at)
    order_payload = payload.get("order")
    record = audits.append(
        _build_audit_record(
            settings=settings,
            operation=operation,
            status=ManualTestnetOrderAttemptStatus.SUCCEEDED,
            reason=success_reason,
            pause_state=gate_state.pause_state,
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=duration_ms,
            credential_values_used=True,
            signing_used=True,
            http_status_code=response.status_code,
            response_size_bytes=response_size_bytes,
            response_metadata=_lookup_success_metadata(order_payload, lookup),
            recovery_mode_active=recovery_mode_active,
            **gate_state.flags,
        )
    )
    return ManualTestnetOrderAttemptResult(
        operation=operation,
        status=ManualTestnetOrderAttemptStatus.SUCCEEDED,
        payload=payload,
        audit_record=record,
        audit_storage=audits.storage_status(),
    )


async def _perform_transport_call(
    *,
    settings: Settings,
    operation: str,
    request_url: str,
    headers: Mapping[str, str],
    started_at: datetime,
    pause_state: OperationalPauseState,
    gate_flags: Mapping[str, Any],
    recovery_mode_active: bool,
    audits: LocalManualTestnetOrderAuditRepository,
    transport: ManualTestnetOrderTransport,
    timeout_failure_reason: str,
    network_failure_reason: str,
) -> httpx.Response:
    try:
        return await transport(
            request_url,
            headers,
            settings.manual_testnet_order_runtime.timeout_seconds,
        )
    except httpx.TimeoutException as exc:
        completed_at = datetime.now(UTC)
        record = audits.append(
            _build_audit_record(
                settings=settings,
                operation=operation,
                status=ManualTestnetOrderAttemptStatus.TIMEOUT,
                reason=timeout_failure_reason,
                pause_state=pause_state,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=_duration_ms(started_at, completed_at),
                credential_values_used=True,
                signing_used=True,
                recovery_mode_active=recovery_mode_active,
                **gate_flags,
            )
        )
        raise ManualTestnetOrderRuntimeError(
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
                status=ManualTestnetOrderAttemptStatus.NETWORK_ERROR,
                reason=network_failure_reason,
                pause_state=pause_state,
                started_at=started_at,
                completed_at=completed_at,
                duration_ms=_duration_ms(started_at, completed_at),
                credential_values_used=True,
                signing_used=True,
                recovery_mode_active=recovery_mode_active,
                **gate_flags,
            )
        )
        raise ManualTestnetOrderRuntimeError(
            message=str(exc),
            audit_record=record,
            audit_storage=audits.storage_status(),
            status_code=502,
        ) from exc


def _lookup_params(
    settings: Settings,
    lookup: ManualTestnetOrderLookup,
) -> list[tuple[str, str]]:
    params: list[tuple[str, str]] = [
        ("symbol", MANUAL_TESTNET_ORDER_SYMBOL),
        ("recvWindow", str(settings.manual_testnet_order_runtime.recv_window_ms)),
        ("timestamp", str(int(datetime.now(UTC).timestamp() * 1000))),
    ]
    if lookup.order_id is not None:
        params.append(("orderId", lookup.order_id))
    if lookup.client_order_id is not None:
        params.append(("origClientOrderId", lookup.client_order_id))
    return params


def _lookup_success_metadata(
    order_payload: object,
    lookup: ManualTestnetOrderLookup,
) -> dict[str, Any]:
    exchange_status = "UNKNOWN"
    exchange_order_id: int | None = None
    if isinstance(order_payload, dict):
        if isinstance(order_payload.get("exchange_status"), str):
            exchange_status = str(order_payload["exchange_status"])
        if isinstance(order_payload.get("exchange_order_id"), int):
            exchange_order_id = int(order_payload["exchange_order_id"])
    return {
        "symbol": MANUAL_TESTNET_ORDER_SYMBOL,
        "lookup_order_id": lookup.order_id,
        "lookup_client_order_id": lookup.client_order_id,
        "exchange_order_id": exchange_order_id,
        "exchange_status": exchange_status,
    }


def _build_audit_record(
    *,
    settings: Settings,
    operation: str,
    status: ManualTestnetOrderAttemptStatus,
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
    recovery_mode_active: bool = False,
    http_status_code: int | None = None,
    response_size_bytes: int | None = None,
    response_metadata: dict[str, Any] | None = None,
) -> ManualTestnetOrderAuditRecord:
    host = urlparse(BINANCE_SPOT_TESTNET_BASE_URL).netloc.lower()
    return ManualTestnetOrderAuditRecord(
        audit_id=f"manual-order-{started_at.timestamp():.6f}",
        phase=MANUAL_TESTNET_ORDER_RUNTIME_PHASE,
        record_kind=MANUAL_TESTNET_ORDER_AUDIT_KIND,
        operation=operation,
        endpoint_host=host,
        endpoint_path=MANUAL_TESTNET_ORDER_ENDPOINT_PATH,
        execution_mode=settings.execution_mode,
        status=status,
        reason=reason,
        manual_testnet_order_runtime_enabled=settings.manual_testnet_order_runtime.enabled,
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
        timeout_seconds=settings.manual_testnet_order_runtime.timeout_seconds,
        minimum_interval_seconds=settings.manual_testnet_order_runtime.minimum_interval_seconds,
        recv_window_ms=settings.manual_testnet_order_runtime.recv_window_ms,
        started_at=started_at,
        completed_at=completed_at,
        duration_ms=duration_ms,
        http_status_code=http_status_code,
        response_size_bytes=response_size_bytes,
        response_metadata=response_metadata,
        recovery_mode_active=recovery_mode_active,
        recovery_mode_reason=_recovery_mode_reason(recovery_mode_active, pause_state),
    )


def _recovery_mode_active(operation: str, pause_state: OperationalPauseState) -> bool:
    return pause_state.paused and operation in MANUAL_TESTNET_ORDER_RECOVERY_OPERATIONS


def _recovery_mode_reason(
    recovery_mode_active: bool,
    pause_state: OperationalPauseState,
) -> str | None:
    if not recovery_mode_active:
        return None
    if pause_state.reason:
        return f"Operational pause recovery mode: {pause_state.reason}"
    return "Operational pause recovery mode"


def _extract_exchange_diagnostic(response: httpx.Response) -> dict[str, Any] | None:
    try:
        payload = response.json()
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    metadata: dict[str, Any] = {}
    if isinstance(payload.get("code"), int):
        metadata["exchange_code"] = payload["code"]
        metadata["category"] = _classify_exchange_code(payload["code"])
    if isinstance(payload.get("msg"), str):
        bounded_message = _bounded_exchange_message(payload["msg"])
        if bounded_message is not None:
            metadata["bounded_exchange_message"] = bounded_message
        filter_hint = _filter_hint(payload["msg"])
        if filter_hint is not None:
            metadata["filter_hint"] = filter_hint
    return metadata or None


def _classify_exchange_code(exchange_code: int) -> str:
    if exchange_code == -1013:
        return "filter_failure"
    if exchange_code in {-1021, -1022}:
        return "auth_or_signing_failure"
    if exchange_code == -2010:
        return "order_rejected"
    return "exchange_error"


def _bounded_exchange_message(message: str) -> str | None:
    collapsed = _WHITESPACE_PATTERN.sub(" ", message).strip()
    if not collapsed:
        return None
    if _SENSITIVE_DIAGNOSTIC_TEXT_PATTERN.search(collapsed):
        return None
    if len(collapsed) > _MAX_EXCHANGE_MESSAGE_LENGTH:
        return f"{collapsed[:_MAX_EXCHANGE_MESSAGE_LENGTH - 3].rstrip()}..."
    return collapsed


def _filter_hint(message: str) -> str | None:
    match = _FILTER_FAILURE_PATTERN.search(message)
    if match is None:
        return None
    return match.group(1).upper()


def _http_error_reason(
    *,
    fallback: str,
    exchange_diagnostic: Mapping[str, object] | None,
) -> str:
    if not exchange_diagnostic:
        return fallback
    category = exchange_diagnostic.get("category")
    if category == "filter_failure":
        filter_hint = exchange_diagnostic.get("filter_hint")
        if isinstance(filter_hint, str) and filter_hint:
            return f"Manual testnet LIMIT BUY rejected by Binance filter rules ({filter_hint})"
        return "Manual testnet LIMIT BUY rejected by Binance filter rules"
    if category == "auth_or_signing_failure":
        return "Manual testnet LIMIT BUY returned an authentication or signature failure"
    return fallback


def _notional(quantity: str, price: str) -> str:
    return f"{Decimal(quantity) * Decimal(price):.2f}"


def _risk_reward_ratio(entry: str, stop: str, target: str) -> str:
    reward = Decimal(target) - Decimal(entry)
    risk = Decimal(entry) - Decimal(stop)
    if risk <= Decimal("0"):
        return "0.00"
    return f"{(reward / risk):.2f}"


def _proposal_preview_digest(request: ManualLimitBuyOrderRequest) -> str:
    return sha256(
        json.dumps(
            {
                "symbol": request.symbol,
                "side": request.side,
                "type": request.order_type,
                "quantity": request.quantity,
                "price": request.price,
                "client_order_id": request.client_order_id,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def _proposal_id(preview_digest: str, created_at: datetime) -> str:
    return f"mtp-{created_at.strftime('%Y%m%d%H%M%S')}-{preview_digest[:12]}"


def _proposal_audit_metadata(proposal: ManualLimitBuyProposal) -> dict[str, str]:
    return {
        "proposal_id": proposal.proposal_id,
        "preview_digest": proposal.preview_digest,
    }


def _merge_audit_metadata(
    metadata: Mapping[str, Any] | None,
    proposal_metadata: Mapping[str, str] | None,
) -> dict[str, Any] | None:
    merged: dict[str, Any] = {}
    if metadata is not None:
        merged.update(metadata)
    if proposal_metadata is not None:
        merged.update(proposal_metadata)
    return merged or None


def _duration_ms(started_at: datetime, completed_at: datetime) -> int:
    return max(0, int((completed_at - started_at).total_seconds() * 1000))


def _utc_iso8601(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _is_rate_limited(latest_completed_at: datetime | None, minimum_interval_seconds: float) -> bool:
    if latest_completed_at is None:
        return False
    return datetime.now(UTC) < latest_completed_at + timedelta(seconds=minimum_interval_seconds)
