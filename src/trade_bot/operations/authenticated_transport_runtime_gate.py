from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class AuthenticatedTransportRuntimeItemStatus(StrEnum):
    PASSED = "passed"
    PENDING = "pending"


class AuthenticatedTransportRuntimeDecision(StrEnum):
    REQUIRED = "required"
    FORBIDDEN = "forbidden"


@dataclass(frozen=True)
class AuthenticatedTransportRuntimeChecklistItem:
    key: str
    status: AuthenticatedTransportRuntimeItemStatus
    description: str


@dataclass(frozen=True)
class AuthenticatedTransportRuntimePolicyItem:
    key: str
    decision: str
    description: str


@dataclass(frozen=True)
class AuthenticatedTransportRuntimeApprovalCriterion:
    key: str
    status: AuthenticatedTransportRuntimeItemStatus
    description: str
    why_it_matters: str
    evidence_expected: str


@dataclass(frozen=True)
class AuthenticatedTransportRuntimeApprovalWorkflow:
    approval_type: str
    approvals_endpoint: str
    create_endpoint: str
    revoke_endpoint_template: str
    operator_console_path: str
    mutation_auth_required: bool
    total_scope_count: int
    active_scope_count: int
    missing_scope_count: int
    next_missing_scope: str | None
    report_only_runtime_effect: str
    separation_rule: str
    steps: tuple[AuthenticatedTransportRuntimeApprovalCriterion, ...]


@dataclass(frozen=True)
class AuthenticatedTransportRuntimeGateReport:
    ready: bool
    gate_exists: bool
    report_only: bool
    approval_type: str
    design_ready: bool
    runtime_enabled: bool
    authenticated_transport_enabled: bool
    authenticated_connectivity_enabled: bool
    transport_implemented: bool
    signing_implemented: bool
    auth_headers_constructed: bool
    runtime_exchange_enabled: bool
    credential_values_used: bool
    settings_secrets_used: bool
    artifact_review_required: bool
    prerequisite_gates: tuple[AuthenticatedTransportRuntimeChecklistItem, ...]
    required_artifact_and_account_reviews: tuple[AuthenticatedTransportRuntimeChecklistItem, ...]
    credential_custody_prerequisites: tuple[AuthenticatedTransportRuntimeChecklistItem, ...]
    signing_and_time_sync_prerequisites: tuple[AuthenticatedTransportRuntimeChecklistItem, ...]
    timeout_and_rate_limit_prerequisites: tuple[AuthenticatedTransportRuntimeChecklistItem, ...]
    audit_prerequisites: tuple[AuthenticatedTransportRuntimeChecklistItem, ...]
    kill_switch_conditions: tuple[AuthenticatedTransportRuntimePolicyItem, ...]
    non_goals: tuple[AuthenticatedTransportRuntimePolicyItem, ...]
    required_approval_scopes: tuple[str, ...]
    active_approval_scopes: tuple[str, ...]
    missing_approval_scopes: tuple[str, ...]
    blocked_capabilities: tuple[str, ...]
    approval_criteria: tuple[AuthenticatedTransportRuntimeApprovalCriterion, ...]
    approval_workflow: AuthenticatedTransportRuntimeApprovalWorkflow


AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE = "authenticated_transport_runtime_gate_approval"
REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS = frozenset(
    {
        "phase29_authenticated_read_only_gate_reviewed",
        "phase30_account_shape_reviewed",
        "phase31_transport_boundary_reviewed",
        "phase32_local_fixture_reviewed",
        "credential_custody_plan_reviewed",
        "signing_and_time_sync_plan_reviewed",
        "timeout_rate_limit_and_retry_plan_reviewed",
        "audit_redaction_and_kill_switch_plan_reviewed",
        "explicit_human_authenticated_transport_runtime_gate_approval_recorded",
    }
)

BLOCKED_AUTHENTICATED_TRANSPORT_RUNTIME_CAPABILITIES = (
    "authenticated_network_requests",
    "request_signing_execution",
    "auth_header_construction_or_attachment",
    "settings_or_env_secret_consumption",
    "authenticated_account_endpoint_execution",
    "order_placement",
    "order_cancellation",
    "runtime_trading_loop",
    "websocket_streaming",
    "live_or_real_trading",
)


def evaluate_authenticated_transport_runtime_gate(
    *,
    active_approval_scopes: set[str] | frozenset[str] | None = None,
    authenticated_read_only_gate_ready: bool = False,
    authenticated_transport_boundary_ready: bool = False,
) -> AuthenticatedTransportRuntimeGateReport:
    approvals = frozenset(active_approval_scopes or ())
    active_scopes = tuple(sorted(approvals & REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS))
    missing_scopes = tuple(sorted(REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS - approvals))
    design_ready = (
        authenticated_read_only_gate_ready
        and authenticated_transport_boundary_ready
        and not missing_scopes
    )

    approval_criteria = tuple(
        _approval_item(scope, scope in approvals)
        for scope in sorted(REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS)
    )
    return AuthenticatedTransportRuntimeGateReport(
        ready=design_ready,
        gate_exists=True,
        report_only=True,
        approval_type=AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE,
        design_ready=design_ready,
        runtime_enabled=False,
        authenticated_transport_enabled=False,
        authenticated_connectivity_enabled=False,
        transport_implemented=False,
        signing_implemented=False,
        auth_headers_constructed=False,
        runtime_exchange_enabled=False,
        credential_values_used=False,
        settings_secrets_used=False,
        artifact_review_required=True,
        prerequisite_gates=(
            AuthenticatedTransportRuntimeChecklistItem(
                key="phase29_authenticated_read_only_gate_ready",
                status=(
                    AuthenticatedTransportRuntimeItemStatus.PASSED
                    if authenticated_read_only_gate_ready
                    else AuthenticatedTransportRuntimeItemStatus.PENDING
                ),
                description=(
                    "The Phase 29 authenticated read-only account design gate must be approved "
                    "before any authenticated runtime step is considered."
                ),
            ),
            AuthenticatedTransportRuntimeChecklistItem(
                key="phase31_authenticated_transport_boundary_ready",
                status=(
                    AuthenticatedTransportRuntimeItemStatus.PASSED
                    if authenticated_transport_boundary_ready
                    else AuthenticatedTransportRuntimeItemStatus.PENDING
                ),
                description=(
                    "The Phase 31 authenticated transport/signing boundary must be approved "
                    "before any authenticated runtime step is considered."
                ),
            ),
        ),
        required_artifact_and_account_reviews=(
            AuthenticatedTransportRuntimeChecklistItem(
                key="phase30_sanitized_account_shape_review_required",
                status=_approval_status("phase30_account_shape_reviewed", approvals),
                description=(
                    "The Phase 30 sanitized account snapshot shape must be reviewed as the only "
                    "allowed future public response shape."
                ),
            ),
            AuthenticatedTransportRuntimeChecklistItem(
                key="phase32_local_fixture_review_required",
                status=_approval_status("phase32_local_fixture_reviewed", approvals),
                description=(
                    "The Phase 32 local request/response fixtures and failure-policy examples "
                    "must be reviewed before runtime is considered."
                ),
            ),
            AuthenticatedTransportRuntimeChecklistItem(
                key="artifact_digest_binding_required",
                status=AuthenticatedTransportRuntimeItemStatus.PASSED,
                description=(
                    "Any future authenticated transport runtime step must require digest-bound "
                    "artifact review evidence instead of free-text approval claims."
                ),
            ),
        ),
        credential_custody_prerequisites=(
            AuthenticatedTransportRuntimeChecklistItem(
                key="credential_custody_plan_reviewed",
                status=_approval_status("credential_custody_plan_reviewed", approvals),
                description=(
                    "Credential custody must be reviewed with in-memory-only handling, no public "
                    "output exposure, no file persistence, and no browser/operator-console echo."
                ),
            ),
            AuthenticatedTransportRuntimeChecklistItem(
                key="separation_from_settings_runtime_use",
                status=AuthenticatedTransportRuntimeItemStatus.PASSED,
                description=(
                    "This phase still forbids reading configured API key/secret values for any "
                    "runtime authenticated transport behavior."
                ),
            ),
        ),
        signing_and_time_sync_prerequisites=(
            AuthenticatedTransportRuntimeChecklistItem(
                key="phase31_transport_boundary_review_required",
                status=_approval_status("phase31_transport_boundary_reviewed", approvals),
                description=(
                    "The reviewed signing-input and header-construction boundary from Phase 31 "
                    "must remain the only future allowed signing surface."
                ),
            ),
            AuthenticatedTransportRuntimeChecklistItem(
                key="signing_and_time_sync_plan_reviewed",
                status=_approval_status("signing_and_time_sync_plan_reviewed", approvals),
                description=(
                    "A future timestamp freshness, server-time alignment, recvWindow, and "
                    "signature-failure plan must be explicitly reviewed before runtime exists."
                ),
            ),
        ),
        timeout_and_rate_limit_prerequisites=(
            AuthenticatedTransportRuntimeChecklistItem(
                key="timeout_rate_limit_and_retry_plan_reviewed",
                status=_approval_status("timeout_rate_limit_and_retry_plan_reviewed", approvals),
                description=(
                    "Authenticated transport requires reviewed bounded timeouts, conservative "
                    "rate limiting, and no unsafe automatic retry widening."
                ),
            ),
        ),
        audit_prerequisites=(
            AuthenticatedTransportRuntimeChecklistItem(
                key="audit_redaction_and_kill_switch_plan_reviewed",
                status=_approval_status("audit_redaction_and_kill_switch_plan_reviewed", approvals),
                description=(
                    "Audit output, redaction rules, operator escalation, and kill-switch "
                    "conditions must be reviewed before runtime is considered."
                ),
            ),
            AuthenticatedTransportRuntimeChecklistItem(
                key="metadata_only_public_reporting_required",
                status=AuthenticatedTransportRuntimeItemStatus.PASSED,
                description=(
                    "Public reporting must remain metadata-only and must not expose credential "
                    "values, auth headers, signatures, raw payloads, or absolute paths."
                ),
            ),
        ),
        kill_switch_conditions=(
            AuthenticatedTransportRuntimePolicyItem(
                key="timestamp_drift_or_time_sync_loss",
                decision=AuthenticatedTransportRuntimeDecision.REQUIRED.value,
                description=(
                    "Any future authenticated runtime path must stop immediately on timestamp "
                    "drift, missing time-sync evidence, or recvWindow freshness violations."
                ),
            ),
            AuthenticatedTransportRuntimePolicyItem(
                key="credential_custody_uncertainty",
                decision=AuthenticatedTransportRuntimeDecision.REQUIRED.value,
                description=(
                    "Any sign of secret leakage, persistence, misrouting, or unclear custody "
                    "ownership must trigger an operator kill switch."
                ),
            ),
            AuthenticatedTransportRuntimePolicyItem(
                key="audit_redaction_failure",
                decision=AuthenticatedTransportRuntimeDecision.REQUIRED.value,
                description=(
                    "Any public-output or audit redaction failure must stop future authenticated "
                    "runtime behavior immediately."
                ),
            ),
            AuthenticatedTransportRuntimePolicyItem(
                key="unexpected_authenticated_scope_expansion",
                decision=AuthenticatedTransportRuntimeDecision.REQUIRED.value,
                description=(
                    "Any future attempt to expand beyond the reviewed account snapshot scope "
                    "must fail closed and require new human review."
                ),
            ),
        ),
        non_goals=(
            AuthenticatedTransportRuntimePolicyItem(
                key="authenticated_transport_implementation",
                decision=AuthenticatedTransportRuntimeDecision.FORBIDDEN.value,
                description="No authenticated transport implementation is added in this phase.",
            ),
            AuthenticatedTransportRuntimePolicyItem(
                key="real_signing_with_configured_secrets",
                decision=AuthenticatedTransportRuntimeDecision.FORBIDDEN.value,
                description=(
                    "No signing implementation using Settings, environment, or .env secrets is "
                    "added in this phase."
                ),
            ),
            AuthenticatedTransportRuntimePolicyItem(
                key="auth_headers_on_the_wire",
                decision=AuthenticatedTransportRuntimeDecision.FORBIDDEN.value,
                description="No authenticated headers are constructed or attached on the wire.",
            ),
            AuthenticatedTransportRuntimePolicyItem(
                key="account_orders_or_trading_runtime",
                decision=AuthenticatedTransportRuntimeDecision.FORBIDDEN.value,
                description=(
                    "No authenticated account runtime, order placement, order cancellation, or "
                    "trading loop capability is added."
                ),
            ),
        ),
        required_approval_scopes=tuple(sorted(REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS)),
        active_approval_scopes=active_scopes,
        missing_approval_scopes=missing_scopes,
        blocked_capabilities=BLOCKED_AUTHENTICATED_TRANSPORT_RUNTIME_CAPABILITIES,
        approval_criteria=approval_criteria,
        approval_workflow=AuthenticatedTransportRuntimeApprovalWorkflow(
            approval_type=AUTHENTICATED_TRANSPORT_RUNTIME_APPROVAL_TYPE,
            approvals_endpoint="/api/v1/operator/approvals",
            create_endpoint="/api/v1/operator/approvals",
            revoke_endpoint_template="/api/v1/operator/approvals/{approval_id}/revoke",
            operator_console_path="/operator",
            mutation_auth_required=True,
            total_scope_count=len(REQUIRED_AUTHENTICATED_TRANSPORT_RUNTIME_APPROVALS),
            active_scope_count=len(active_scopes),
            missing_scope_count=len(missing_scopes),
            next_missing_scope=missing_scopes[0] if missing_scopes else None,
            report_only_runtime_effect=(
                "Recording or revoking these approvals changes report-only gate visibility "
                "only. It never enables authenticated transport, signing, auth headers, "
                "or exchange runtime."
            ),
            separation_rule=(
                "Only approvals recorded under authenticated_transport_runtime_gate_approval "
                "count here; pre_testnet_readiness, testnet_readiness, "
                "read_only_connectivity_approval, authenticated_read_only_design_approval, "
                "and authenticated_transport_design_approval remain separate."
            ),
            steps=approval_criteria,
        ),
    )


def authenticated_transport_runtime_gate_report_to_dict(
    report: AuthenticatedTransportRuntimeGateReport,
) -> dict[str, object]:
    return {
        "ready": report.ready,
        "gate_exists": report.gate_exists,
        "report_only": report.report_only,
        "approval_type": report.approval_type,
        "design_ready": report.design_ready,
        "runtime_enabled": report.runtime_enabled,
        "authenticated_transport_enabled": report.authenticated_transport_enabled,
        "authenticated_connectivity_enabled": report.authenticated_connectivity_enabled,
        "transport_implemented": report.transport_implemented,
        "signing_implemented": report.signing_implemented,
        "auth_headers_constructed": report.auth_headers_constructed,
        "runtime_exchange_enabled": report.runtime_exchange_enabled,
        "credential_values_used": report.credential_values_used,
        "settings_secrets_used": report.settings_secrets_used,
        "artifact_review_required": report.artifact_review_required,
        "prerequisite_gates": [_item_to_dict(item) for item in report.prerequisite_gates],
        "required_artifact_and_account_reviews": [
            _item_to_dict(item) for item in report.required_artifact_and_account_reviews
        ],
        "credential_custody_prerequisites": [
            _item_to_dict(item) for item in report.credential_custody_prerequisites
        ],
        "signing_and_time_sync_prerequisites": [
            _item_to_dict(item) for item in report.signing_and_time_sync_prerequisites
        ],
        "timeout_and_rate_limit_prerequisites": [
            _item_to_dict(item) for item in report.timeout_and_rate_limit_prerequisites
        ],
        "audit_prerequisites": [_item_to_dict(item) for item in report.audit_prerequisites],
        "kill_switch_conditions": [
            _policy_to_dict(item) for item in report.kill_switch_conditions
        ],
        "non_goals": [_policy_to_dict(item) for item in report.non_goals],
        "required_approval_scopes": list(report.required_approval_scopes),
        "active_approval_scopes": list(report.active_approval_scopes),
        "missing_approval_scopes": list(report.missing_approval_scopes),
        "blocked_capabilities": list(report.blocked_capabilities),
        "approval_criteria": [_approval_to_dict(item) for item in report.approval_criteria],
        "approval_workflow": _approval_workflow_to_dict(report.approval_workflow),
    }


def _approval_status(
    key: str,
    approvals: frozenset[str],
) -> AuthenticatedTransportRuntimeItemStatus:
    return (
        AuthenticatedTransportRuntimeItemStatus.PASSED
        if key in approvals
        else AuthenticatedTransportRuntimeItemStatus.PENDING
    )


def _approval_item(
    key: str,
    approved: bool,
) -> AuthenticatedTransportRuntimeApprovalCriterion:
    metadata = {
        "audit_redaction_and_kill_switch_plan_reviewed": {
            "description": (
                "Audit redaction rules, operator escalation, and kill-switch conditions are "
                "reviewed."
            ),
            "why_it_matters": (
                "Any future authenticated runtime path must fail closed on reporting leaks or "
                "operator uncertainty before credentials or account data are exposed."
            ),
            "evidence_expected": (
                "Reviewed audit fields, redaction expectations, escalation ownership, and the "
                "conditions that would force an authenticated runtime kill switch."
            ),
        },
        "credential_custody_plan_reviewed": {
            "description": "Credential custody prerequisites and handling boundaries are reviewed.",
            "why_it_matters": (
                "Future authenticated work is unsafe unless the operator understands who owns "
                "credential material, where it may exist in memory, and what persistence is "
                "forbidden."
            ),
            "evidence_expected": (
                "Reviewed custody notes covering in-memory-only handling, no browser echo, no "
                "file persistence, and explicit operator responsibility for secret handling."
            ),
        },
        "explicit_human_authenticated_transport_runtime_gate_approval_recorded": {
            "description": (
                "Explicit human approval for the final authenticated transport runtime gate is "
                "recorded."
            ),
            "why_it_matters": (
                "A final human checkpoint is required so later phases cannot treat earlier "
                "partial reviews as permission to implement authenticated transport."
            ),
            "evidence_expected": (
                "A deliberate operator decision that the full report-only checklist was reviewed, "
                "understood, and remains non-executable in this phase."
            ),
        },
        "phase29_authenticated_read_only_gate_reviewed": {
            "description": "The Phase 29 authenticated read-only gate outcome is reviewed.",
            "why_it_matters": (
                "Authenticated transport cannot be considered until the narrower authenticated "
                "read-only scope, policy, and failure boundaries are already understood."
            ),
            "evidence_expected": (
                "Reviewed Phase 29 gate output showing intended account-snapshot-only scope, "
                "redaction policy, and disabled connectivity flags."
            ),
        },
        "phase30_account_shape_reviewed": {
            "description": "The Phase 30 sanitized account shape is reviewed.",
            "why_it_matters": (
                "Future authenticated responses must stay bounded to the reviewed public shape so "
                "raw account payload fields do not leak into operator-visible outputs."
            ),
            "evidence_expected": (
                "Reviewed the Phase 30 schema fields, excluded raw fields, BTC/USDT asset scope, "
                "and fixed-point/redacted output expectations."
            ),
        },
        "phase31_transport_boundary_reviewed": {
            "description": "The Phase 31 authenticated transport boundary is reviewed.",
            "why_it_matters": (
                "Any future signing or header work must remain inside the reviewed boundary and "
                "must not expand into ad hoc secret handling or request execution paths."
            ),
            "evidence_expected": (
                "Reviewed Phase 31 canonical signing-input policy, timestamp/recvWindow rules, "
                "header policy, and fail-closed constraints."
            ),
        },
        "phase32_local_fixture_reviewed": {
            "description": (
                "The Phase 32 local authenticated fixtures and failure-policy examples are "
                "reviewed."
            ),
            "why_it_matters": (
                "Fixture and failure examples define what later authenticated behavior is allowed "
                "to look like and what error classes must stay visible to operators."
            ),
            "evidence_expected": (
                "Reviewed the local request/response fixtures, safe placeholders, mapping rules, "
                "and non-executable failure-policy examples."
            ),
        },
        "signing_and_time_sync_plan_reviewed": {
            "description": "Future signing and time-sync prerequisites are reviewed.",
            "why_it_matters": (
                "Timestamp drift, recvWindow freshness, and signing failures are safety-critical; "
                "they must be understood before any authenticated request path exists."
            ),
            "evidence_expected": (
                "Reviewed the planned timestamp freshness checks, server-time alignment approach, "
                "recvWindow limits, and signature-failure handling expectations."
            ),
        },
        "timeout_rate_limit_and_retry_plan_reviewed": {
            "description": "Future timeout, rate-limit, and retry constraints are reviewed.",
            "why_it_matters": (
                "Authenticated endpoints can amplify risk through retries or long waits, so the "
                "operator must review bounded timeout and rate-limit behavior in advance."
            ),
            "evidence_expected": (
                "Reviewed short timeout expectations, conservative rate limits, and the rule that "
                "failures must not widen retries or create hidden request bursts."
            ),
        },
    }
    item = metadata[key]
    return AuthenticatedTransportRuntimeApprovalCriterion(
        key=key,
        status=(
            AuthenticatedTransportRuntimeItemStatus.PASSED
            if approved
            else AuthenticatedTransportRuntimeItemStatus.PENDING
        ),
        description=item["description"],
        why_it_matters=item["why_it_matters"],
        evidence_expected=item["evidence_expected"],
    )


def _item_to_dict(item: AuthenticatedTransportRuntimeChecklistItem) -> dict[str, str]:
    return {
        "key": item.key,
        "status": item.status.value,
        "description": item.description,
    }


def _policy_to_dict(item: AuthenticatedTransportRuntimePolicyItem) -> dict[str, str]:
    return {
        "key": item.key,
        "decision": item.decision,
        "description": item.description,
    }


def _approval_to_dict(item: AuthenticatedTransportRuntimeApprovalCriterion) -> dict[str, str]:
    return {
        "key": item.key,
        "status": item.status.value,
        "description": item.description,
        "why_it_matters": item.why_it_matters,
        "evidence_expected": item.evidence_expected,
    }


def _approval_workflow_to_dict(
    workflow: AuthenticatedTransportRuntimeApprovalWorkflow,
) -> dict[str, object]:
    return {
        "approval_type": workflow.approval_type,
        "approvals_endpoint": workflow.approvals_endpoint,
        "create_endpoint": workflow.create_endpoint,
        "revoke_endpoint_template": workflow.revoke_endpoint_template,
        "operator_console_path": workflow.operator_console_path,
        "mutation_auth_required": workflow.mutation_auth_required,
        "total_scope_count": workflow.total_scope_count,
        "active_scope_count": workflow.active_scope_count,
        "missing_scope_count": workflow.missing_scope_count,
        "next_missing_scope": workflow.next_missing_scope,
        "report_only_runtime_effect": workflow.report_only_runtime_effect,
        "separation_rule": workflow.separation_rule,
        "steps": [_approval_to_dict(item) for item in workflow.steps],
    }
