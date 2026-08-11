from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class AuthenticatedReadOnlyItemStatus(StrEnum):
    PASSED = "passed"
    PENDING = "pending"


class AuthenticatedReadOnlyOperationStatus(StrEnum):
    ALLOWED_DESIGN = "allowed_design"
    FORBIDDEN = "forbidden"


@dataclass(frozen=True)
class AuthenticatedReadOnlyOperation:
    key: str
    status: AuthenticatedReadOnlyOperationStatus
    description: str


@dataclass(frozen=True)
class AuthenticatedReadOnlyChecklistItem:
    key: str
    status: AuthenticatedReadOnlyItemStatus
    description: str


@dataclass(frozen=True)
class AuthenticatedReadOnlyApprovalCriterion:
    key: str
    status: AuthenticatedReadOnlyItemStatus
    description: str


@dataclass(frozen=True)
class AuthenticatedReadOnlyGateReport:
    ready: bool
    gate_exists: bool
    report_only: bool
    approval_type: str
    authenticated_read_only_gate_ready: bool
    authenticated_read_only_enabled: bool
    runtime_exchange_enabled: bool
    connectivity_enabled: bool
    credential_values_used: bool
    signing_used: bool
    intended_first_endpoint: AuthenticatedReadOnlyOperation
    non_goals: tuple[AuthenticatedReadOnlyOperation, ...]
    credential_handling_policy: tuple[AuthenticatedReadOnlyChecklistItem, ...]
    signing_policy: tuple[AuthenticatedReadOnlyChecklistItem, ...]
    timeout_rate_limit_policy: tuple[AuthenticatedReadOnlyChecklistItem, ...]
    audit_redaction_policy: tuple[AuthenticatedReadOnlyChecklistItem, ...]
    allowed_fields_policy: tuple[AuthenticatedReadOnlyChecklistItem, ...]
    fail_closed_policy: tuple[AuthenticatedReadOnlyChecklistItem, ...]
    approval_criteria: tuple[AuthenticatedReadOnlyApprovalCriterion, ...]
    required_approval_scopes: tuple[str, ...]
    active_approval_scopes: tuple[str, ...]
    missing_approval_scopes: tuple[str, ...]
    blocked_capabilities: tuple[str, ...]


AUTHENTICATED_READ_ONLY_APPROVAL_TYPE = "authenticated_read_only_design_approval"
REQUIRED_AUTHENTICATED_READ_ONLY_APPROVALS = frozenset(
    {
        "authenticated_endpoint_scope_reviewed",
        "credential_handling_policy_reviewed",
        "signing_and_auth_failure_policy_reviewed",
        "timeout_rate_limit_policy_reviewed",
        "audit_redaction_and_allowed_fields_reviewed",
        "explicit_human_authenticated_read_only_design_approval_recorded",
    }
)

BLOCKED_AUTHENTICATED_READ_ONLY_CAPABILITIES = (
    "authenticated_network_requests",
    "configured_credential_or_secret_use",
    "request_signing_or_auth_header_construction",
    "account_trade_history_or_order_endpoints",
    "exchange_order_placement_or_cancellation",
    "runtime_trading_loop",
    "live_or_real_trading_mode",
)


def evaluate_authenticated_read_only_gate(
    *,
    active_approval_scopes: set[str] | frozenset[str] | None = None,
) -> AuthenticatedReadOnlyGateReport:
    approvals = frozenset(active_approval_scopes or ())
    active_scopes = tuple(sorted(approvals & REQUIRED_AUTHENTICATED_READ_ONLY_APPROVALS))
    missing_scopes = tuple(sorted(REQUIRED_AUTHENTICATED_READ_ONLY_APPROVALS - approvals))
    ready = not missing_scopes

    return AuthenticatedReadOnlyGateReport(
        ready=ready,
        gate_exists=True,
        report_only=True,
        approval_type=AUTHENTICATED_READ_ONLY_APPROVAL_TYPE,
        authenticated_read_only_gate_ready=ready,
        authenticated_read_only_enabled=False,
        runtime_exchange_enabled=False,
        connectivity_enabled=False,
        credential_values_used=False,
        signing_used=False,
        intended_first_endpoint=AuthenticatedReadOnlyOperation(
            key="account_snapshot",
            status=AuthenticatedReadOnlyOperationStatus.ALLOWED_DESIGN,
            description=(
                "The intended first authenticated read-only scope is a minimal account snapshot "
                "or account info design, limited to balances and account-level permissions needed "
                "for future human-reviewed visibility."
            ),
        ),
        non_goals=(
            AuthenticatedReadOnlyOperation(
                key="account_trade_history",
                status=AuthenticatedReadOnlyOperationStatus.FORBIDDEN,
                description="Trade history remains out of scope for this design gate.",
            ),
            AuthenticatedReadOnlyOperation(
                key="place_order",
                status=AuthenticatedReadOnlyOperationStatus.FORBIDDEN,
                description="Order placement remains forbidden and out of scope.",
            ),
            AuthenticatedReadOnlyOperation(
                key="cancel_order",
                status=AuthenticatedReadOnlyOperationStatus.FORBIDDEN,
                description="Order cancellation remains forbidden and out of scope.",
            ),
            AuthenticatedReadOnlyOperation(
                key="runtime_trading_loop",
                status=AuthenticatedReadOnlyOperationStatus.FORBIDDEN,
                description="Runtime trading remains forbidden and out of scope.",
            ),
        ),
        credential_handling_policy=(
            AuthenticatedReadOnlyChecklistItem(
                key="credentials_never_leave_local_process_in_phase_29",
                status=AuthenticatedReadOnlyItemStatus.PASSED,
                description=(
                    "Phase 29 is design-only: configured credential values must not be read for "
                    "request construction, logging, validation over the wire, or any outbound use."
                ),
            ),
            AuthenticatedReadOnlyChecklistItem(
                key="credentials_must_be_redacted_in_all_public_outputs",
                status=AuthenticatedReadOnlyItemStatus.PASSED,
                description=(
                    "Public outputs must not expose keys, secrets, auth headers, signatures, or "
                    "credential-derived values."
                ),
            ),
        ),
        signing_policy=(
            AuthenticatedReadOnlyChecklistItem(
                key="no_signing_implemented",
                status=AuthenticatedReadOnlyItemStatus.PASSED,
                description="No request signing is implemented or exercised in this phase.",
            ),
            AuthenticatedReadOnlyChecklistItem(
                key="future_signing_must_use_separate_reviewed_boundary",
                status=AuthenticatedReadOnlyItemStatus.PENDING,
                description=(
                    "Any future signing path must use a separately reviewed boundary and remain "
                    "disabled until a later phase explicitly allows it."
                ),
            ),
        ),
        timeout_rate_limit_policy=(
            AuthenticatedReadOnlyChecklistItem(
                key="short_bounded_timeout_required",
                status=AuthenticatedReadOnlyItemStatus.PASSED,
                description=(
                    "Any future authenticated read-only request must use a short "
                    "bounded timeout."
                ),
            ),
            AuthenticatedReadOnlyChecklistItem(
                key="conservative_local_rate_limit_required",
                status=AuthenticatedReadOnlyItemStatus.PASSED,
                description=(
                    "Any future authenticated read-only request must use "
                    "conservative local rate limiting."
                ),
            ),
        ),
        audit_redaction_policy=(
            AuthenticatedReadOnlyChecklistItem(
                key="metadata_only_audit",
                status=AuthenticatedReadOnlyItemStatus.PASSED,
                description=(
                    "Future audit records must remain metadata-only: operation, "
                    "outcome class, and timing without raw payloads, signatures, "
                    "headers, or secrets."
                ),
            ),
            AuthenticatedReadOnlyChecklistItem(
                key="public_report_redaction_required",
                status=AuthenticatedReadOnlyItemStatus.PASSED,
                description=(
                    "Public report surfaces must redact secret material, "
                    "credential-like values, raw artifact content, and absolute "
                    "paths."
                ),
            ),
        ),
        allowed_fields_policy=(
            AuthenticatedReadOnlyChecklistItem(
                key="balances_and_permissions_only",
                status=AuthenticatedReadOnlyItemStatus.PASSED,
                description=(
                    "The intended first account response scope is limited to "
                    "sanitized balance and account-permission visibility needed "
                    "for operator review."
                ),
            ),
            AuthenticatedReadOnlyChecklistItem(
                key="exclude_identifiers_and_history_fields",
                status=AuthenticatedReadOnlyItemStatus.PASSED,
                description=(
                    "Future public outputs must exclude raw account identifiers, "
                    "signatures, request parameters, and trade/order history "
                    "fields."
                ),
            ),
        ),
        fail_closed_policy=(
            AuthenticatedReadOnlyChecklistItem(
                key="auth_failures_block_request_flow",
                status=AuthenticatedReadOnlyItemStatus.PASSED,
                description=(
                    "Any future missing credential, auth-material, or signing "
                    "error must fail closed before a request is sent."
                ),
            ),
            AuthenticatedReadOnlyChecklistItem(
                key="unapproved_scope_blocks_request_flow",
                status=AuthenticatedReadOnlyItemStatus.PASSED,
                description=(
                    "Any future authenticated endpoint outside the approved "
                    "allowlist must be blocked."
                ),
            ),
        ),
        approval_criteria=tuple(
            _approval_item(scope, scope in approvals)
            for scope in sorted(REQUIRED_AUTHENTICATED_READ_ONLY_APPROVALS)
        ),
        required_approval_scopes=tuple(sorted(REQUIRED_AUTHENTICATED_READ_ONLY_APPROVALS)),
        active_approval_scopes=active_scopes,
        missing_approval_scopes=missing_scopes,
        blocked_capabilities=BLOCKED_AUTHENTICATED_READ_ONLY_CAPABILITIES,
    )


def authenticated_read_only_gate_report_to_dict(
    report: AuthenticatedReadOnlyGateReport,
) -> dict[str, object]:
    return {
        "ready": report.ready,
        "gate_exists": report.gate_exists,
        "report_only": report.report_only,
        "approval_type": report.approval_type,
        "authenticated_read_only_gate_ready": report.authenticated_read_only_gate_ready,
        "authenticated_read_only_enabled": report.authenticated_read_only_enabled,
        "runtime_exchange_enabled": report.runtime_exchange_enabled,
        "connectivity_enabled": report.connectivity_enabled,
        "credential_values_used": report.credential_values_used,
        "signing_used": report.signing_used,
        "intended_first_endpoint": _operation_to_dict(report.intended_first_endpoint),
        "non_goals": [_operation_to_dict(item) for item in report.non_goals],
        "credential_handling_policy": [
            _item_to_dict(item) for item in report.credential_handling_policy
        ],
        "signing_policy": [_item_to_dict(item) for item in report.signing_policy],
        "timeout_rate_limit_policy": [
            _item_to_dict(item) for item in report.timeout_rate_limit_policy
        ],
        "audit_redaction_policy": [_item_to_dict(item) for item in report.audit_redaction_policy],
        "allowed_fields_policy": [_item_to_dict(item) for item in report.allowed_fields_policy],
        "fail_closed_policy": [_item_to_dict(item) for item in report.fail_closed_policy],
        "approval_criteria": [_approval_to_dict(item) for item in report.approval_criteria],
        "required_approval_scopes": list(report.required_approval_scopes),
        "active_approval_scopes": list(report.active_approval_scopes),
        "missing_approval_scopes": list(report.missing_approval_scopes),
        "blocked_capabilities": list(report.blocked_capabilities),
    }


def _approval_item(key: str, approved: bool) -> AuthenticatedReadOnlyApprovalCriterion:
    descriptions = {
        "authenticated_endpoint_scope_reviewed": (
            "The intended first authenticated read-only endpoint scope is reviewed."
        ),
        "audit_redaction_and_allowed_fields_reviewed": (
            "Audit, redaction, and allowed-field limits are reviewed."
        ),
        "credential_handling_policy_reviewed": (
            "Credential handling and no-secret-on-wire policy are reviewed."
        ),
        "explicit_human_authenticated_read_only_design_approval_recorded": (
            "Explicit human approval for the authenticated read-only design gate is recorded."
        ),
        "signing_and_auth_failure_policy_reviewed": (
            "Signing boundary and auth-failure fail-closed policy are reviewed."
        ),
        "timeout_rate_limit_policy_reviewed": "Timeout and local rate-limit policy are reviewed.",
    }
    return AuthenticatedReadOnlyApprovalCriterion(
        key=key,
        status=(
            AuthenticatedReadOnlyItemStatus.PASSED
            if approved
            else AuthenticatedReadOnlyItemStatus.PENDING
        ),
        description=descriptions[key],
    )


def _operation_to_dict(operation: AuthenticatedReadOnlyOperation) -> dict[str, object]:
    return {
        "key": operation.key,
        "status": operation.status.value,
        "description": operation.description,
    }


def _item_to_dict(item: AuthenticatedReadOnlyChecklistItem) -> dict[str, object]:
    return {
        "key": item.key,
        "status": item.status.value,
        "description": item.description,
    }


def _approval_to_dict(item: AuthenticatedReadOnlyApprovalCriterion) -> dict[str, object]:
    return {
        "key": item.key,
        "status": item.status.value,
        "description": item.description,
    }
