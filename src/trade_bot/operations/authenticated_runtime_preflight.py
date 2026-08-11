from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

CANONICAL_TESTNET_BASE_URL = "https://testnet.binance.vision"
AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVAL_TYPE = "authenticated_runtime_preflight_approval"
REQUIRED_AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVALS = frozenset(
    {
        "operator_auth_posture_reviewed",
        "timeout_rate_limit_audit_readiness_reviewed",
        "kill_switch_readiness_reviewed",
    }
)
BLOCKED_AUTHENTICATED_RUNTIME_PREFLIGHT_CAPABILITIES = (
    "authenticated_network_requests",
    "request_signing_execution",
    "auth_header_construction_or_attachment",
    "settings_or_env_secret_consumption",
    "additional_binance_api_calls",
    "account_runtime_execution",
    "order_placement",
    "order_cancellation",
    "runtime_trading_loop",
    "websocket_streaming",
    "live_or_real_trading",
)


class AuthenticatedRuntimePreflightItemStatus(StrEnum):
    PASSED = "passed"
    PENDING = "pending"


@dataclass(frozen=True)
class AuthenticatedRuntimePreflightChecklistItem:
    key: str
    status: AuthenticatedRuntimePreflightItemStatus
    description: str


@dataclass(frozen=True)
class AuthenticatedRuntimePreflightApprovalCriterion:
    key: str
    status: AuthenticatedRuntimePreflightItemStatus
    description: str


@dataclass(frozen=True)
class AuthMaterialInputRule:
    key: str
    decision: str
    description: str


@dataclass(frozen=True)
class AuthMaterialOperatorCheckpoint:
    key: str
    visibility: str
    description: str


@dataclass(frozen=True)
class AuthMaterialFailureExample:
    key: str
    category: str
    accepted_shape: str
    values_persisted: bool
    values_logged: bool
    transport_implemented: bool
    signing_implemented: bool
    auth_headers_constructed: bool
    operator_action: str
    description: str


@dataclass(frozen=True)
class AuthMaterialLifecycleStep:
    key: str
    stage: str
    description: str


@dataclass(frozen=True)
class AuthenticatedRuntimePreflightReport:
    ready: bool
    preflight_exists: bool
    report_only: bool
    approval_type: str
    authenticated_read_only_enabled: bool
    authenticated_connectivity_enabled: bool
    transport_implemented: bool
    signing_implemented: bool
    auth_headers_constructed: bool
    runtime_exchange_enabled: bool
    credential_values_used: bool
    settings_secrets_used: bool
    approved_artifact_review_present: bool
    checklist: tuple[AuthenticatedRuntimePreflightChecklistItem, ...]
    required_approval_scopes: tuple[str, ...]
    active_approval_scopes: tuple[str, ...]
    missing_approval_scopes: tuple[str, ...]
    approval_criteria: tuple[AuthenticatedRuntimePreflightApprovalCriterion, ...]
    blocked_capabilities: tuple[str, ...]
    auth_material_inputs: tuple[AuthMaterialInputRule, ...]
    never_record_or_log: tuple[AuthMaterialInputRule, ...]
    operator_checkpoints: tuple[AuthMaterialOperatorCheckpoint, ...]
    failure_examples: tuple[AuthMaterialFailureExample, ...]
    handling_lifecycle: tuple[AuthMaterialLifecycleStep, ...]
    stop_boundary: str


def evaluate_authenticated_runtime_preflight(
    *,
    binance_base_url: str,
    active_approval_scopes: set[str] | frozenset[str] | None = None,
    approved_artifact_review_present: bool,
    authenticated_transport_runtime_gate_ready: bool,
    authenticated_transport_runtime_gate_approved: bool,
    authenticated_transport_boundary_ready: bool,
    authenticated_account_shape_approved: bool,
) -> AuthenticatedRuntimePreflightReport:
    approvals = frozenset(active_approval_scopes or ())
    active_scopes = tuple(sorted(approvals & REQUIRED_AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVALS))
    missing_scopes = tuple(sorted(REQUIRED_AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVALS - approvals))
    checklist = (
        _checklist_item(
            key="gate_approvals_complete",
            passed=authenticated_transport_runtime_gate_ready,
            description=(
                "The Phase 34 authenticated transport runtime gate approvals must be complete "
                "before any first authenticated read-only runtime step is considered."
            ),
        ),
        _checklist_item(
            key="approved_artifact_review_present",
            passed=approved_artifact_review_present,
            description=(
                "At least one approved digest-bound artifact review must be present so the first "
                "authenticated runtime proposal stays tied to reviewed evidence."
            ),
        ),
        _checklist_item(
            key="sanitized_account_shape_approved",
            passed=authenticated_account_shape_approved,
            description=(
                "The Phase 30 sanitized account snapshot shape must remain the only allowed "
                "future public response shape."
            ),
        ),
        _checklist_item(
            key="transport_boundary_approved",
            passed=authenticated_transport_boundary_ready,
            description=(
                "The Phase 31 authenticated transport boundary must be approved before any "
                "authenticated runtime path is proposed."
            ),
        ),
        _checklist_item(
            key="runtime_gate_approved",
            passed=authenticated_transport_runtime_gate_approved,
            description=(
                "The explicit human approval scope for the Phase 34 runtime gate must be active."
            ),
        ),
        _checklist_item(
            key="canonical_base_confirmed",
            passed=binance_base_url == CANONICAL_TESTNET_BASE_URL,
            description=(
                "The bounded Binance base must remain the exact canonical spot testnet base with "
                "no alternate host, path prefix, query string, fragment, or port."
            ),
        ),
        _checklist_item(
            key="operator_auth_posture_reviewed",
            passed="operator_auth_posture_reviewed" in approvals,
            description=(
                "The operator auth posture for protected actions and future manual auth-material "
                "entry must be reviewed before any authenticated read-only runtime step."
            ),
        ),
        _checklist_item(
            key="timeout_rate_limit_audit_readiness_reviewed",
            passed="timeout_rate_limit_audit_readiness_reviewed" in approvals,
            description=(
                "Timeout, rate-limit, and audit readiness for the first authenticated read-only "
                "runtime step must be explicitly reviewed."
            ),
        ),
        _checklist_item(
            key="kill_switch_readiness_reviewed",
            passed="kill_switch_readiness_reviewed" in approvals,
            description=(
                "Kill-switch triggers, operator escalation, and stop conditions for any future "
                "authenticated path must be reviewed."
            ),
        ),
    )
    ready = all(item.status is AuthenticatedRuntimePreflightItemStatus.PASSED for item in checklist)
    return AuthenticatedRuntimePreflightReport(
        ready=ready,
        preflight_exists=True,
        report_only=True,
        approval_type=AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVAL_TYPE,
        authenticated_read_only_enabled=False,
        authenticated_connectivity_enabled=False,
        transport_implemented=False,
        signing_implemented=False,
        auth_headers_constructed=False,
        runtime_exchange_enabled=False,
        credential_values_used=False,
        settings_secrets_used=False,
        approved_artifact_review_present=approved_artifact_review_present,
        checklist=checklist,
        required_approval_scopes=tuple(sorted(REQUIRED_AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVALS)),
        active_approval_scopes=active_scopes,
        missing_approval_scopes=missing_scopes,
        approval_criteria=tuple(
            _approval_item(scope, scope in approvals)
            for scope in sorted(REQUIRED_AUTHENTICATED_RUNTIME_PREFLIGHT_APPROVALS)
        ),
        blocked_capabilities=BLOCKED_AUTHENTICATED_RUNTIME_PREFLIGHT_CAPABILITIES,
        auth_material_inputs=(
            AuthMaterialInputRule(
                key="manual_in_memory_entry_only",
                decision="required",
                description=(
                    "A future API key and API secret must be supplied only as explicit in-memory "
                    "process inputs under a separately approved runtime phase."
                ),
            ),
            AuthMaterialInputRule(
                key="no_env_or_config_secret_consumption_in_phase_35",
                decision="required",
                description=(
                    "Phase 35 remains rehearsal-only and does not read or consume configured "
                    "secret material from Settings, environment variables, or .env."
                ),
            ),
        ),
        never_record_or_log=(
            AuthMaterialInputRule(
                key="never_persist_raw_material_values",
                decision="forbidden",
                description=(
                    "Raw API key and API secret values must never be persisted to files, audit "
                    "records, status payloads, fixtures, browser storage, or exported artifacts."
                ),
            ),
            AuthMaterialInputRule(
                key="never_echo_auth_headers_or_signatures",
                decision="forbidden",
                description=(
                    "Operator-visible output must never echo auth headers, signature bytes, raw "
                    "credential material, or secret-derived payload fragments."
                ),
            ),
        ),
        operator_checkpoints=(
            AuthMaterialOperatorCheckpoint(
                key="operator_confirms_material_present_without_echo",
                visibility="redacted",
                description=(
                    "The operator may confirm that both required auth-material fields were "
                    "present, but the interface must not echo the values."
                ),
            ),
            AuthMaterialOperatorCheckpoint(
                key="operator_confirms_shape_only",
                visibility="redacted",
                description=(
                    "The operator may see shape-only checkpoints such as non-empty, ASCII-only, "
                    "and whitespace-free, without exposing raw values."
                ),
            ),
            AuthMaterialOperatorCheckpoint(
                key="operator_confirms_disposal",
                visibility="redacted",
                description=(
                    "The operator may confirm that rehearsal material would be cleared from the "
                    "interactive surface after use, without any value disclosure."
                ),
            ),
        ),
        failure_examples=(
            AuthMaterialFailureExample(
                key="missing_material",
                category="presence",
                accepted_shape="two non-empty values required",
                values_persisted=False,
                values_logged=False,
                transport_implemented=False,
                signing_implemented=False,
                auth_headers_constructed=False,
                operator_action="Fail closed and require a fresh explicit operator retry.",
                description=(
                    "Example only: one or both required auth-material inputs are missing, so the "
                    "future runtime path must stop before any signing or request construction."
                ),
            ),
            AuthMaterialFailureExample(
                key="weak_placeholder_like_material",
                category="strength_posture",
                accepted_shape="non-placeholder high-entropy operator-supplied values",
                values_persisted=False,
                values_logged=False,
                transport_implemented=False,
                signing_implemented=False,
                auth_headers_constructed=False,
                operator_action="Reject the weak input and require replacement without echoing it.",
                description=(
                    "Example only: obviously weak, dummy, or placeholder-like material must fail "
                    "closed before any future authenticated runtime step."
                ),
            ),
            AuthMaterialFailureExample(
                key="malformed_material",
                category="shape_validation",
                accepted_shape="ASCII, whitespace-free, bounded manual entry",
                values_persisted=False,
                values_logged=False,
                transport_implemented=False,
                signing_implemented=False,
                auth_headers_constructed=False,
                operator_action="Reject malformed input and keep public output redacted.",
                description=(
                    "Example only: whitespace, malformed, or non-ASCII material must fail closed "
                    "without any value logging or transport fallback."
                ),
            ),
        ),
        handling_lifecycle=(
            AuthMaterialLifecycleStep(
                key="collect",
                stage="operator_entry",
                description=(
                    "Collect the future API key and API secret only through a deliberate protected "
                    "operator action under a separately approved runtime phase."
                ),
            ),
            AuthMaterialLifecycleStep(
                key="validate_shape",
                stage="local_validation",
                description=(
                    "Validate presence and shape only, fail closed on missing, weak, or malformed "
                    "inputs, and do not construct signing or header artifacts."
                ),
            ),
            AuthMaterialLifecycleStep(
                key="bound_use",
                stage="in_memory_only",
                description=(
                    "If a later phase is explicitly approved, use material only inside the narrow "
                    "in-memory signing boundary for the allowed read-only endpoint."
                ),
            ),
            AuthMaterialLifecycleStep(
                key="redacted_reporting",
                stage="operator_visibility",
                description=(
                    "Expose only redacted checkpoints and metadata-only audit markers to the "
                    "operator; never expose values, headers, signatures, or raw payloads."
                ),
            ),
            AuthMaterialLifecycleStep(
                key="dispose",
                stage="end_of_use",
                description=(
                    "Clear the material from the interactive surface and ephemeral memory path as "
                    "soon as the narrow future operation completes or fails."
                ),
            ),
        ),
        stop_boundary=(
            "Phase 35 stops at local preflight and auth-material rehearsal metadata only. Any "
            "next step toward a first authenticated read-only runtime requires fresh explicit "
            "human approval because it would approach authenticated connectivity."
        ),
    )


def authenticated_runtime_preflight_report_to_dict(
    report: AuthenticatedRuntimePreflightReport,
) -> dict[str, object]:
    return {
        "ready": report.ready,
        "preflight_exists": report.preflight_exists,
        "report_only": report.report_only,
        "approval_type": report.approval_type,
        "authenticated_read_only_enabled": report.authenticated_read_only_enabled,
        "authenticated_connectivity_enabled": report.authenticated_connectivity_enabled,
        "transport_implemented": report.transport_implemented,
        "signing_implemented": report.signing_implemented,
        "auth_headers_constructed": report.auth_headers_constructed,
        "runtime_exchange_enabled": report.runtime_exchange_enabled,
        "credential_values_used": report.credential_values_used,
        "settings_secrets_used": report.settings_secrets_used,
        "approved_artifact_review_present": report.approved_artifact_review_present,
        "checklist": [_checklist_to_dict(item) for item in report.checklist],
        "required_approval_scopes": list(report.required_approval_scopes),
        "active_approval_scopes": list(report.active_approval_scopes),
        "missing_approval_scopes": list(report.missing_approval_scopes),
        "approval_criteria": [_approval_to_dict(item) for item in report.approval_criteria],
        "blocked_capabilities": list(report.blocked_capabilities),
        "auth_material_inputs": [_rule_to_dict(item) for item in report.auth_material_inputs],
        "never_record_or_log": [_rule_to_dict(item) for item in report.never_record_or_log],
        "operator_checkpoints": [
            _operator_checkpoint_to_dict(item) for item in report.operator_checkpoints
        ],
        "failure_examples": [_failure_example_to_dict(item) for item in report.failure_examples],
        "handling_lifecycle": [_lifecycle_step_to_dict(item) for item in report.handling_lifecycle],
        "stop_boundary": report.stop_boundary,
    }


def _checklist_item(
    *,
    key: str,
    passed: bool,
    description: str,
) -> AuthenticatedRuntimePreflightChecklistItem:
    return AuthenticatedRuntimePreflightChecklistItem(
        key=key,
        status=(
            AuthenticatedRuntimePreflightItemStatus.PASSED
            if passed
            else AuthenticatedRuntimePreflightItemStatus.PENDING
        ),
        description=description,
    )


def _approval_item(
    key: str,
    approved: bool,
) -> AuthenticatedRuntimePreflightApprovalCriterion:
    descriptions = {
        "kill_switch_readiness_reviewed": (
            "Kill-switch triggers and escalation readiness are reviewed."
        ),
        "operator_auth_posture_reviewed": (
            "Protected operator auth posture and manual auth-material handling are reviewed."
        ),
        "timeout_rate_limit_audit_readiness_reviewed": (
            "Timeout, rate-limit, and audit readiness are reviewed."
        ),
    }
    return AuthenticatedRuntimePreflightApprovalCriterion(
        key=key,
        status=(
            AuthenticatedRuntimePreflightItemStatus.PASSED
            if approved
            else AuthenticatedRuntimePreflightItemStatus.PENDING
        ),
        description=descriptions[key],
    )


def _checklist_to_dict(item: AuthenticatedRuntimePreflightChecklistItem) -> dict[str, str]:
    return {"key": item.key, "status": item.status.value, "description": item.description}


def _approval_to_dict(item: AuthenticatedRuntimePreflightApprovalCriterion) -> dict[str, str]:
    return {"key": item.key, "status": item.status.value, "description": item.description}


def _rule_to_dict(item: AuthMaterialInputRule) -> dict[str, str]:
    return {"key": item.key, "decision": item.decision, "description": item.description}


def _operator_checkpoint_to_dict(item: AuthMaterialOperatorCheckpoint) -> dict[str, str]:
    return {"key": item.key, "visibility": item.visibility, "description": item.description}


def _failure_example_to_dict(item: AuthMaterialFailureExample) -> dict[str, object]:
    return {
        "key": item.key,
        "category": item.category,
        "accepted_shape": item.accepted_shape,
        "values_persisted": item.values_persisted,
        "values_logged": item.values_logged,
        "transport_implemented": item.transport_implemented,
        "signing_implemented": item.signing_implemented,
        "auth_headers_constructed": item.auth_headers_constructed,
        "operator_action": item.operator_action,
        "description": item.description,
    }


def _lifecycle_step_to_dict(item: AuthMaterialLifecycleStep) -> dict[str, str]:
    return {"key": item.key, "stage": item.stage, "description": item.description}
