from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class AuthenticatedTransportItemStatus(StrEnum):
    PASSED = "passed"
    PENDING = "pending"


class AuthenticatedTransportPolicyDecision(StrEnum):
    ALLOWED_DESIGN = "allowed_design"
    FORBIDDEN = "forbidden"


@dataclass(frozen=True)
class AuthenticatedTransportPolicyItem:
    key: str
    decision: str
    description: str


@dataclass(frozen=True)
class AuthenticatedTransportChecklistItem:
    key: str
    status: AuthenticatedTransportItemStatus
    description: str


@dataclass(frozen=True)
class AuthenticatedTransportErrorClass:
    key: str
    error_class: str
    description: str
    fail_closed: bool


@dataclass(frozen=True)
class AuthenticatedTransportApprovalCriterion:
    key: str
    status: AuthenticatedTransportItemStatus
    description: str


@dataclass(frozen=True)
class AuthenticatedTransportBoundaryReport:
    ready: bool
    boundary_exists: bool
    report_only: bool
    approval_type: str
    authenticated_transport_boundary_ready: bool
    authenticated_connectivity_enabled: bool
    transport_implemented: bool
    signing_implemented: bool
    auth_headers_constructed: bool
    runtime_exchange_enabled: bool
    credential_values_used: bool
    settings_secrets_used: bool
    request_signing_inputs: tuple[AuthenticatedTransportPolicyItem, ...]
    canonical_signing_string_policy: tuple[AuthenticatedTransportChecklistItem, ...]
    header_construction_policy: tuple[AuthenticatedTransportChecklistItem, ...]
    recv_window_timestamp_policy: tuple[AuthenticatedTransportChecklistItem, ...]
    secret_material_handling_policy: tuple[AuthenticatedTransportChecklistItem, ...]
    error_classes: tuple[AuthenticatedTransportErrorClass, ...]
    fail_closed_constraints: tuple[AuthenticatedTransportChecklistItem, ...]
    non_goals: tuple[AuthenticatedTransportPolicyItem, ...]
    required_approval_scopes: tuple[str, ...]
    active_approval_scopes: tuple[str, ...]
    missing_approval_scopes: tuple[str, ...]
    blocked_capabilities: tuple[str, ...]
    approval_criteria: tuple[AuthenticatedTransportApprovalCriterion, ...]


AUTHENTICATED_TRANSPORT_APPROVAL_TYPE = "authenticated_transport_design_approval"
REQUIRED_AUTHENTICATED_TRANSPORT_APPROVALS = frozenset(
    {
        "request_signing_inputs_reviewed",
        "canonical_signing_string_policy_reviewed",
        "header_construction_policy_reviewed",
        "recv_window_and_timestamp_policy_reviewed",
        "secret_material_handling_policy_reviewed",
        "explicit_human_authenticated_transport_design_approval_recorded",
    }
)

BLOCKED_AUTHENTICATED_TRANSPORT_CAPABILITIES = (
    "authenticated_network_requests",
    "real_message_auth_code_generation",
    "auth_header_construction_or_attachment",
    "settings_or_env_secret_consumption",
    "transport_session_or_client_construction",
    "account_or_order_endpoint_execution",
    "exchange_order_placement_or_cancellation",
    "runtime_trading_loop",
    "live_or_real_trading_mode",
)


def evaluate_authenticated_transport_boundary(
    *,
    active_approval_scopes: set[str] | frozenset[str] | None = None,
) -> AuthenticatedTransportBoundaryReport:
    approvals = frozenset(active_approval_scopes or ())
    active_scopes = tuple(sorted(approvals & REQUIRED_AUTHENTICATED_TRANSPORT_APPROVALS))
    missing_scopes = tuple(sorted(REQUIRED_AUTHENTICATED_TRANSPORT_APPROVALS - approvals))
    ready = not missing_scopes

    return AuthenticatedTransportBoundaryReport(
        ready=ready,
        boundary_exists=True,
        report_only=True,
        approval_type=AUTHENTICATED_TRANSPORT_APPROVAL_TYPE,
        authenticated_transport_boundary_ready=ready,
        authenticated_connectivity_enabled=False,
        transport_implemented=False,
        signing_implemented=False,
        auth_headers_constructed=False,
        runtime_exchange_enabled=False,
        credential_values_used=False,
        settings_secrets_used=False,
        request_signing_inputs=(
            AuthenticatedTransportPolicyItem(
                key="request_method_and_path_only",
                decision=AuthenticatedTransportPolicyDecision.ALLOWED_DESIGN.value,
                description=(
                    "The future signing boundary may accept HTTP method, canonical endpoint path, "
                    "and sanitized query parameter names and values as local inputs only."
                ),
            ),
            AuthenticatedTransportPolicyItem(
                key="timestamp_and_recv_window_as_explicit_inputs",
                decision=AuthenticatedTransportPolicyDecision.ALLOWED_DESIGN.value,
                description=(
                    "Timestamp and recvWindow are future explicit request-signing inputs, but this "
                    "phase only documents them and constructs nothing."
                ),
            ),
            AuthenticatedTransportPolicyItem(
                key="no_secret_or_signed_output_fields",
                decision=AuthenticatedTransportPolicyDecision.FORBIDDEN.value,
                description=(
                    "Public reports must not include secrets, signed output bytes, raw payloads, "
                    "or header values."
                ),
            ),
        ),
        canonical_signing_string_policy=(
            AuthenticatedTransportChecklistItem(
                key="sorted_query_kv_pairs_before_signing",
                status=AuthenticatedTransportItemStatus.PASSED,
                description=(
                    "The future canonical string policy is deterministic: sort query parameters, "
                    "render them as a stable key-value string, then append timestamp and "
                    "recvWindow as reviewed inputs before any later signing phase."
                ),
            ),
            AuthenticatedTransportChecklistItem(
                key="no_body_hashing_or_multipart_scope",
                status=AuthenticatedTransportItemStatus.PASSED,
                description=(
                    "The initial authenticated transport scope excludes request bodies, multipart "
                    "payloads, and any broader canonicalization surface."
                ),
            ),
        ),
        header_construction_policy=(
            AuthenticatedTransportChecklistItem(
                key="header_name_documented_only",
                status=AuthenticatedTransportItemStatus.PASSED,
                description=(
                    "The future credential header name is documented as policy metadata only; no "
                    "header object or wire-ready structure is created in this phase."
                ),
            ),
            AuthenticatedTransportChecklistItem(
                key="no_header_attachment_or_wire_use",
                status=AuthenticatedTransportItemStatus.PASSED,
                description=(
                    "No authenticated headers are attached to any request because no authenticated "
                    "request path exists here."
                ),
            ),
        ),
        recv_window_timestamp_policy=(
            AuthenticatedTransportChecklistItem(
                key="bounded_recv_window_required",
                status=AuthenticatedTransportItemStatus.PASSED,
                description=(
                    "Future authenticated requests must use a small explicit recvWindow with a "
                    "reviewed maximum and no implicit widening."
                ),
            ),
            AuthenticatedTransportChecklistItem(
                key="timestamp_must_be_local_explicit_and_fresh",
                status=AuthenticatedTransportItemStatus.PASSED,
                description=(
                    "Future timestamp handling must require an explicit fresh local value and fail "
                    "closed when missing, stale, or malformed."
                ),
            ),
        ),
        secret_material_handling_policy=(
            AuthenticatedTransportChecklistItem(
                key="no_settings_or_env_secret_reads",
                status=AuthenticatedTransportItemStatus.PASSED,
                description=(
                    "This phase does not read API keys or secrets from Settings, environment "
                    "variables, or .env for signing or header construction."
                ),
            ),
            AuthenticatedTransportChecklistItem(
                key="future_secret_use_must_be_in_memory_only",
                status=AuthenticatedTransportItemStatus.PENDING,
                description=(
                    "Any later approved secret-material path must keep secrets in memory only, "
                    "never return them in reports, and never persist them to audit outputs."
                ),
            ),
        ),
        error_classes=(
            AuthenticatedTransportErrorClass(
                key="missing_credentials",
                error_class="AuthenticatedTransportCredentialsMissingError",
                description=(
                    "Raised when a future authenticated request lacks required key material."
                ),
                fail_closed=True,
            ),
            AuthenticatedTransportErrorClass(
                key="invalid_signing_inputs",
                error_class="AuthenticatedTransportSigningInputError",
                description="Raised when canonical signing inputs are missing or malformed.",
                fail_closed=True,
            ),
            AuthenticatedTransportErrorClass(
                key="timestamp_or_recv_window_invalid",
                error_class="AuthenticatedTransportTimingPolicyError",
                description="Raised when timestamp freshness or recvWindow policy is violated.",
                fail_closed=True,
            ),
            AuthenticatedTransportErrorClass(
                key="unapproved_authenticated_endpoint",
                error_class="AuthenticatedTransportScopeError",
                description=(
                    "Raised when a future authenticated endpoint is outside the reviewed scope."
                ),
                fail_closed=True,
            ),
        ),
        fail_closed_constraints=(
            AuthenticatedTransportChecklistItem(
                key="no_transport_without_explicit_future_phase_enablement",
                status=AuthenticatedTransportItemStatus.PASSED,
                description=(
                    "No authenticated transport may run unless a later phase explicitly introduces "
                    "and enables that runtime path."
                ),
            ),
            AuthenticatedTransportChecklistItem(
                key="no_signing_or_headers_on_partial_state",
                status=AuthenticatedTransportItemStatus.PASSED,
                description=(
                    "Any future missing secret, timestamp, recvWindow, or approval state must stop "
                    "before signing or header construction."
                ),
            ),
            AuthenticatedTransportChecklistItem(
                key="no_fallback_to_unauthenticated_wire_behavior",
                status=AuthenticatedTransportItemStatus.PASSED,
                description=(
                    "A failed authenticated path must not downgrade into a different on-wire "
                    "request "
                    "shape or silently drop auth requirements."
                ),
            ),
        ),
        non_goals=(
            AuthenticatedTransportPolicyItem(
                key="authenticated_connectivity",
                decision=AuthenticatedTransportPolicyDecision.FORBIDDEN.value,
                description="No authenticated network connectivity is implemented in this phase.",
            ),
            AuthenticatedTransportPolicyItem(
                key="real_signing_generation",
                decision=AuthenticatedTransportPolicyDecision.FORBIDDEN.value,
                description=(
                    "No real message-auth-code or other signing implementation is added in this "
                    "phase."
                ),
            ),
            AuthenticatedTransportPolicyItem(
                key="auth_header_construction",
                decision=AuthenticatedTransportPolicyDecision.FORBIDDEN.value,
                description=(
                    "No authenticated header values or ready-to-send header maps are created."
                ),
            ),
            AuthenticatedTransportPolicyItem(
                key="account_order_or_trading_execution",
                decision=AuthenticatedTransportPolicyDecision.FORBIDDEN.value,
                description=(
                    "No account fetches, order operations, cancellations, or trading loop work "
                    "is added."
                ),
            ),
        ),
        required_approval_scopes=tuple(sorted(REQUIRED_AUTHENTICATED_TRANSPORT_APPROVALS)),
        active_approval_scopes=active_scopes,
        missing_approval_scopes=missing_scopes,
        blocked_capabilities=BLOCKED_AUTHENTICATED_TRANSPORT_CAPABILITIES,
        approval_criteria=tuple(
            _approval_item(scope, scope in approvals)
            for scope in sorted(REQUIRED_AUTHENTICATED_TRANSPORT_APPROVALS)
        ),
    )


def authenticated_transport_boundary_report_to_dict(
    report: AuthenticatedTransportBoundaryReport,
) -> dict[str, object]:
    return {
        "ready": report.ready,
        "boundary_exists": report.boundary_exists,
        "report_only": report.report_only,
        "approval_type": report.approval_type,
        "authenticated_transport_boundary_ready": report.authenticated_transport_boundary_ready,
        "authenticated_connectivity_enabled": report.authenticated_connectivity_enabled,
        "transport_implemented": report.transport_implemented,
        "signing_implemented": report.signing_implemented,
        "auth_headers_constructed": report.auth_headers_constructed,
        "runtime_exchange_enabled": report.runtime_exchange_enabled,
        "credential_values_used": report.credential_values_used,
        "settings_secrets_used": report.settings_secrets_used,
        "request_signing_inputs": [_policy_to_dict(item) for item in report.request_signing_inputs],
        "canonical_signing_string_policy": [
            _checklist_to_dict(item) for item in report.canonical_signing_string_policy
        ],
        "header_construction_policy": [
            _checklist_to_dict(item) for item in report.header_construction_policy
        ],
        "recv_window_timestamp_policy": [
            _checklist_to_dict(item) for item in report.recv_window_timestamp_policy
        ],
        "secret_material_handling_policy": [
            _checklist_to_dict(item) for item in report.secret_material_handling_policy
        ],
        "error_classes": [_error_class_to_dict(item) for item in report.error_classes],
        "fail_closed_constraints": [
            _checklist_to_dict(item) for item in report.fail_closed_constraints
        ],
        "non_goals": [_policy_to_dict(item) for item in report.non_goals],
        "required_approval_scopes": list(report.required_approval_scopes),
        "active_approval_scopes": list(report.active_approval_scopes),
        "missing_approval_scopes": list(report.missing_approval_scopes),
        "blocked_capabilities": list(report.blocked_capabilities),
        "approval_criteria": [_approval_to_dict(item) for item in report.approval_criteria],
    }


def _approval_item(key: str, approved: bool) -> AuthenticatedTransportApprovalCriterion:
    descriptions = {
        "canonical_signing_string_policy_reviewed": (
            "The deterministic canonical signing-string policy is reviewed."
        ),
        "explicit_human_authenticated_transport_design_approval_recorded": (
            "Explicit human approval for the authenticated transport/signing boundary is recorded."
        ),
        "header_construction_policy_reviewed": (
            "The header construction policy and no-header-on-wire phase boundary are reviewed."
        ),
        "recv_window_and_timestamp_policy_reviewed": (
            "The recvWindow and timestamp policy is reviewed."
        ),
        "request_signing_inputs_reviewed": (
            "The reviewed request-signing input surface is documented."
        ),
        "secret_material_handling_policy_reviewed": (
            "The secret-material handling and no-secret-output policy is reviewed."
        ),
    }
    return AuthenticatedTransportApprovalCriterion(
        key=key,
        status=(
            AuthenticatedTransportItemStatus.PASSED
            if approved
            else AuthenticatedTransportItemStatus.PENDING
        ),
        description=descriptions[key],
    )


def _policy_to_dict(item: AuthenticatedTransportPolicyItem) -> dict[str, str]:
    return {
        "key": item.key,
        "decision": item.decision,
        "description": item.description,
    }


def _checklist_to_dict(item: AuthenticatedTransportChecklistItem) -> dict[str, str]:
    return {
        "key": item.key,
        "status": item.status.value,
        "description": item.description,
    }


def _error_class_to_dict(item: AuthenticatedTransportErrorClass) -> dict[str, object]:
    return {
        "key": item.key,
        "error_class": item.error_class,
        "description": item.description,
        "fail_closed": item.fail_closed,
    }


def _approval_to_dict(item: AuthenticatedTransportApprovalCriterion) -> dict[str, str]:
    return {
        "key": item.key,
        "status": item.status.value,
        "description": item.description,
    }
