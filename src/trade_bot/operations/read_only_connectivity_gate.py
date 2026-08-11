from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class ReadOnlyConnectivityItemStatus(StrEnum):
    PASSED = "passed"
    PENDING = "pending"
    BLOCKED = "blocked"


class FutureConnectivityOperationStatus(StrEnum):
    ALLOWED_DESIGN = "allowed_design"
    PENDING_DESIGN = "pending_design"
    FORBIDDEN = "forbidden"


@dataclass(frozen=True)
class FutureConnectivityOperation:
    key: str
    status: FutureConnectivityOperationStatus
    description: str


@dataclass(frozen=True)
class ConnectivityGateChecklistItem:
    key: str
    status: ReadOnlyConnectivityItemStatus
    description: str


@dataclass(frozen=True)
class ReadOnlyConnectivityApprovalCriterion:
    key: str
    status: ReadOnlyConnectivityItemStatus
    description: str


@dataclass(frozen=True)
class ReadOnlyConnectivityGateReport:
    ready: bool
    gate_exists: bool
    report_only: bool
    approval_type: str
    read_only_connectivity_gate_ready: bool
    read_only_connectivity_enabled: bool
    runtime_exchange_enabled: bool
    network_calls_enabled: bool
    credential_values_used: bool
    future_read_only_operations: tuple[FutureConnectivityOperation, ...]
    forbidden_operations: tuple[FutureConnectivityOperation, ...]
    requirements: tuple[ConnectivityGateChecklistItem, ...]
    pause_rollback_interaction: tuple[ConnectivityGateChecklistItem, ...]
    failure_policy_checklist: tuple[ConnectivityGateChecklistItem, ...]
    approval_criteria: tuple[ReadOnlyConnectivityApprovalCriterion, ...]
    required_approval_scopes: tuple[str, ...]
    active_approval_scopes: tuple[str, ...]
    missing_approval_scopes: tuple[str, ...]
    blocked_capabilities: tuple[str, ...]


READ_ONLY_CONNECTIVITY_APPROVAL_TYPE = "read_only_connectivity_approval"
REQUIRED_READ_ONLY_CONNECTIVITY_APPROVALS = frozenset(
    {
        "read_only_operation_scope_reviewed",
        "timeout_rate_limit_audit_policy_reviewed",
        "pause_rollback_interaction_reviewed",
        "failure_policy_reviewed",
        "explicit_human_read_only_connectivity_approval_recorded",
    }
)

BLOCKED_READ_ONLY_CONNECTIVITY_CAPABILITIES = (
    "binance_http_or_websocket_connectivity",
    "credential_value_use_or_logging",
    "exchange_order_placement_or_cancellation",
    "testnet_runtime_trading_loop",
    "strategy_execution_loop",
    "live_or_real_trading_mode",
    "shorts_leverage_margin_futures_withdrawals",
)


def evaluate_read_only_connectivity_gate(
    *,
    active_approval_scopes: set[str] | frozenset[str] | None = None,
) -> ReadOnlyConnectivityGateReport:
    approvals = frozenset(active_approval_scopes or ())
    active_scopes = tuple(sorted(approvals & REQUIRED_READ_ONLY_CONNECTIVITY_APPROVALS))
    missing_scopes = tuple(sorted(REQUIRED_READ_ONLY_CONNECTIVITY_APPROVALS - approvals))
    approval_criteria = tuple(
        _approval_item(scope, scope in approvals)
        for scope in sorted(REQUIRED_READ_ONLY_CONNECTIVITY_APPROVALS)
    )
    ready = not missing_scopes

    return ReadOnlyConnectivityGateReport(
        ready=ready,
        gate_exists=True,
        report_only=True,
        approval_type=READ_ONLY_CONNECTIVITY_APPROVAL_TYPE,
        read_only_connectivity_gate_ready=ready,
        read_only_connectivity_enabled=False,
        runtime_exchange_enabled=False,
        network_calls_enabled=False,
        credential_values_used=False,
        future_read_only_operations=(
            FutureConnectivityOperation(
                key="ping",
                status=FutureConnectivityOperationStatus.ALLOWED_DESIGN,
                description=(
                    "Phase 26 narrows first runtime connectivity proof to unauthenticated "
                    "testnet ping only because it uses no credentials and returns no trading, "
                    "account, or clock data."
                ),
            ),
            FutureConnectivityOperation(
                key="server_time",
                status=FutureConnectivityOperationStatus.ALLOWED_DESIGN,
                description=(
                    "Phase 27 adds unauthenticated testnet server_time as the second bounded "
                    "runtime proof while keeping credentials, orders, and broader exchange "
                    "metadata out of scope."
                ),
            ),
            FutureConnectivityOperation(
                key="exchange_info",
                status=FutureConnectivityOperationStatus.ALLOWED_DESIGN,
                description=(
                    "Phase 28 allows only bounded BTCUSDT exchange_info metadata, sanitized "
                    "to a minimal symbol planning subset instead of the broader exchange "
                    "catalog."
                ),
            ),
            FutureConnectivityOperation(
                key="account_snapshot",
                status=FutureConnectivityOperationStatus.PENDING_DESIGN,
                description=(
                    "Account snapshot remains pending because it would require credential "
                    "handling policy before any implementation."
                ),
            ),
        ),
        forbidden_operations=(
            FutureConnectivityOperation(
                key="place_order",
                status=FutureConnectivityOperationStatus.FORBIDDEN,
                description="Order placement remains forbidden and out of scope for this gate.",
            ),
            FutureConnectivityOperation(
                key="cancel_order",
                status=FutureConnectivityOperationStatus.FORBIDDEN,
                description="Order cancellation remains forbidden and out of scope for this gate.",
            ),
            FutureConnectivityOperation(
                key="trading_loop",
                status=FutureConnectivityOperationStatus.FORBIDDEN,
                description=(
                    "Runtime trading and strategy execution loops remain forbidden and "
                    "out of scope."
                ),
            ),
            FutureConnectivityOperation(
                key="live_or_margin_capabilities",
                status=FutureConnectivityOperationStatus.FORBIDDEN,
                description=(
                    "Live trading, shorts, leverage, margin, futures, and withdrawals "
                    "remain forbidden."
                ),
            ),
        ),
        requirements=(
            ConnectivityGateChecklistItem(
                key="timeout_policy",
                status=ReadOnlyConnectivityItemStatus.PASSED,
                description=(
                    "Future requests must define short bounded timeouts before any "
                    "network code exists."
                ),
            ),
            ConnectivityGateChecklistItem(
                key="rate_limit_policy",
                status=ReadOnlyConnectivityItemStatus.PASSED,
                description=(
                    "Future requests must define conservative local rate limits before "
                    "any network code exists."
                ),
            ),
            ConnectivityGateChecklistItem(
                key="audit_policy",
                status=ReadOnlyConnectivityItemStatus.PASSED,
                description=(
                    "Future requests must audit operation name, outcome class, and timing "
                    "without secrets, headers, executable URLs, or raw payloads."
                ),
            ),
            ConnectivityGateChecklistItem(
                key="credential_policy",
                status=ReadOnlyConnectivityItemStatus.BLOCKED,
                description=(
                    "Credential values must not be used, logged, or validated over the "
                    "network in this phase."
                ),
            ),
        ),
        pause_rollback_interaction=(
            ConnectivityGateChecklistItem(
                key="pause_blocks_future_connectivity",
                status=ReadOnlyConnectivityItemStatus.PASSED,
                description=(
                    "An active operational pause must block any later connectivity "
                    "execution path."
                ),
            ),
            ConnectivityGateChecklistItem(
                key="rollback_remains_manual",
                status=ReadOnlyConnectivityItemStatus.PASSED,
                description=(
                    "Rollback remains manual and report-only; no connectivity rollback "
                    "action is automated."
                ),
            ),
        ),
        failure_policy_checklist=(
            ConnectivityGateChecklistItem(
                key="fail_closed_on_timeout",
                status=ReadOnlyConnectivityItemStatus.PASSED,
                description=(
                    "Future timeout failures must fail closed and must not retry into "
                    "rate-limit pressure."
                ),
            ),
            ConnectivityGateChecklistItem(
                key="fail_closed_on_auth_material_error",
                status=ReadOnlyConnectivityItemStatus.PASSED,
                description=(
                    "Future auth-material or credential-shape failures must fail closed "
                    "without exposing secret material."
                ),
            ),
            ConnectivityGateChecklistItem(
                key="fail_closed_on_unapproved_operation",
                status=ReadOnlyConnectivityItemStatus.PASSED,
                description=(
                    "Any operation outside the approved read-only allowlist must be "
                    "blocked before a request can be built."
                ),
            ),
        ),
        approval_criteria=approval_criteria,
        required_approval_scopes=tuple(sorted(REQUIRED_READ_ONLY_CONNECTIVITY_APPROVALS)),
        active_approval_scopes=active_scopes,
        missing_approval_scopes=missing_scopes,
        blocked_capabilities=BLOCKED_READ_ONLY_CONNECTIVITY_CAPABILITIES,
    )


def read_only_connectivity_gate_report_to_dict(
    report: ReadOnlyConnectivityGateReport,
) -> dict[str, object]:
    return {
        "ready": report.ready,
        "gate_exists": report.gate_exists,
        "report_only": report.report_only,
        "approval_type": report.approval_type,
        "read_only_connectivity_gate_ready": report.read_only_connectivity_gate_ready,
        "read_only_connectivity_enabled": report.read_only_connectivity_enabled,
        "runtime_exchange_enabled": report.runtime_exchange_enabled,
        "network_calls_enabled": report.network_calls_enabled,
        "credential_values_used": report.credential_values_used,
        "future_read_only_operations": [
            _operation_to_dict(operation) for operation in report.future_read_only_operations
        ],
        "forbidden_operations": [
            _operation_to_dict(operation) for operation in report.forbidden_operations
        ],
        "requirements": [_checklist_item_to_dict(item) for item in report.requirements],
        "pause_rollback_interaction": [
            _checklist_item_to_dict(item) for item in report.pause_rollback_interaction
        ],
        "failure_policy_checklist": [
            _checklist_item_to_dict(item) for item in report.failure_policy_checklist
        ],
        "approval_criteria": [
            {
                "key": item.key,
                "status": item.status.value,
                "description": item.description,
            }
            for item in report.approval_criteria
        ],
        "required_approval_scopes": list(report.required_approval_scopes),
        "active_approval_scopes": list(report.active_approval_scopes),
        "missing_approval_scopes": list(report.missing_approval_scopes),
        "blocked_capabilities": list(report.blocked_capabilities),
    }


def _approval_item(
    key: str,
    approved: bool,
) -> ReadOnlyConnectivityApprovalCriterion:
    descriptions = {
        "explicit_human_read_only_connectivity_approval_recorded": (
            "Explicit human approval for the read-only connectivity design gate is recorded."
        ),
        "failure_policy_reviewed": (
            "Failure policy checklist is reviewed before any future read-only "
            "connectivity implementation."
        ),
        "pause_rollback_interaction_reviewed": (
            "Pause and rollback interaction is reviewed before any future read-only "
            "connectivity implementation."
        ),
        "read_only_operation_scope_reviewed": (
            "Allowed future read-only operations and forbidden trading operations are reviewed."
        ),
        "timeout_rate_limit_audit_policy_reviewed": (
            "Timeout, rate-limit, and sanitized audit requirements are reviewed."
        ),
    }
    return ReadOnlyConnectivityApprovalCriterion(
        key=key,
        status=(
            ReadOnlyConnectivityItemStatus.PASSED
            if approved
            else ReadOnlyConnectivityItemStatus.PENDING
        ),
        description=descriptions[key],
    )


def _operation_to_dict(operation: FutureConnectivityOperation) -> dict[str, object]:
    return {
        "key": operation.key,
        "status": operation.status.value,
        "description": operation.description,
    }


def _checklist_item_to_dict(item: ConnectivityGateChecklistItem) -> dict[str, object]:
    return {
        "key": item.key,
        "status": item.status.value,
        "description": item.description,
    }
