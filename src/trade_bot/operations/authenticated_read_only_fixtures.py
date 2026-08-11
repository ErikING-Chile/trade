from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from trade_bot.operations.authenticated_account_shape import (
    ALLOWED_ACCOUNT_BALANCE_FIELDS,
    ALLOWED_ACCOUNT_SNAPSHOT_FIELDS,
    AUTHENTICATED_ACCOUNT_SHAPE_SCHEMA_VERSION,
    describe_authenticated_account_shape,
)

AUTHENTICATED_READ_ONLY_FIXTURE_SCHEMA_VERSION = "phase32.authenticated_account_fixture.v1"
RAW_ACCOUNT_FIXTURE_FIELDS = (
    "accountType",
    "permissions",
    "balances",
    "updateTime",
    "makerCommission",
    "accountAlias",
    "uid",
)
RAW_ACCOUNT_BALANCE_FIXTURE_FIELDS = (
    "asset",
    "free",
    "locked",
)


@dataclass(frozen=True)
class AuthenticatedFixtureMappingRule:
    source_path: str
    target_path: str
    transform: str
    included_in_public_response: bool
    description: str


@dataclass(frozen=True)
class AuthenticatedFailurePolicyExample:
    key: str
    category: str
    future_http_status: int
    future_exchange_code: str
    retryable: bool
    transport_invoked: bool
    runtime_handler_implemented: bool
    non_executable: bool
    operator_action: str
    description: str


@dataclass(frozen=True)
class AuthenticatedReadOnlyFixtureReport:
    endpoint_key: str
    fixture_version: str
    sanitized_shape_schema_version: str
    report_only: bool
    authenticated_read_only_enabled: bool
    connectivity_enabled: bool
    transport_implemented: bool
    signing_implemented: bool
    auth_headers_constructed: bool
    runtime_exchange_enabled: bool
    credential_values_used: bool
    settings_secrets_used: bool
    request_fixture: dict[str, object]
    raw_response_fixture: dict[str, object]
    sanitized_response_fixture: dict[str, object]
    raw_fixture_fields: tuple[str, ...]
    raw_balance_fixture_fields: tuple[str, ...]
    sanitized_top_level_fields: tuple[str, ...]
    sanitized_balance_fields: tuple[str, ...]
    mapping_rules: tuple[AuthenticatedFixtureMappingRule, ...]
    failure_policy_examples: tuple[AuthenticatedFailurePolicyExample, ...]
    blocked_capabilities: tuple[str, ...]
    non_goals: tuple[str, ...]


def describe_authenticated_read_only_fixtures() -> AuthenticatedReadOnlyFixtureReport:
    shape_report = describe_authenticated_account_shape()
    sanitized_fixture = dict(shape_report.sample_response)
    sanitized_metadata = dict(cast(dict[str, object], sanitized_fixture["metadata"]))
    sanitized_audit_reference = dict(
        cast(dict[str, object], sanitized_metadata["audit_reference"])
    )
    sanitized_audit_reference["request_audit_id"] = "<fixture_local_audit_id>"
    sanitized_audit_reference["response_digest"] = "<fixture_sha256_digest>"
    sanitized_metadata["audit_reference"] = sanitized_audit_reference
    sanitized_metadata["fixture_source"] = "phase32_local_safe_placeholder"
    sanitized_fixture["metadata"] = sanitized_metadata

    return AuthenticatedReadOnlyFixtureReport(
        endpoint_key="account_snapshot",
        fixture_version=AUTHENTICATED_READ_ONLY_FIXTURE_SCHEMA_VERSION,
        sanitized_shape_schema_version=AUTHENTICATED_ACCOUNT_SHAPE_SCHEMA_VERSION,
        report_only=True,
        authenticated_read_only_enabled=False,
        connectivity_enabled=False,
        transport_implemented=False,
        signing_implemented=False,
        auth_headers_constructed=False,
        runtime_exchange_enabled=False,
        credential_values_used=False,
        settings_secrets_used=False,
        request_fixture={
            "fixture_kind": "future_authenticated_request_design",
            "http_method": "GET",
            "endpoint_path": "/api/v3/account",
            "query_parameters": {
                "timestamp": "<fixture_epoch_ms>",
                "recvWindow": "5000",
            },
            "request_scope": {
                "account_snapshot_shape": "phase30_sanitized_response_only",
                "asset_scope": ["BTC", "USDT"],
                "transport_enabled": False,
                "signing_implemented": False,
                "auth_headers_constructed": False,
                "signature_attached": False,
                "credential_values_used": False,
            },
        },
        raw_response_fixture={
            "accountType": "SPOT",
            "permissions": ["SPOT"],
            "balances": [
                {"asset": "BTC", "free": "0.12500000", "locked": "0.00000000"},
                {"asset": "USDT", "free": "2500.00000000", "locked": "0.00000000"},
                {"asset": "ETH", "free": "0.00000000", "locked": "0.00000000"},
            ],
            "updateTime": "<fixture_epoch_ms>",
            "makerCommission": 15,
            "accountAlias": "<fixture_account_alias>",
            "uid": "<fixture_uid>",
        },
        sanitized_response_fixture=sanitized_fixture,
        raw_fixture_fields=RAW_ACCOUNT_FIXTURE_FIELDS,
        raw_balance_fixture_fields=RAW_ACCOUNT_BALANCE_FIXTURE_FIELDS,
        sanitized_top_level_fields=ALLOWED_ACCOUNT_SNAPSHOT_FIELDS,
        sanitized_balance_fields=ALLOWED_ACCOUNT_BALANCE_FIELDS,
        mapping_rules=(
            AuthenticatedFixtureMappingRule(
                source_path="accountType",
                target_path="account_type",
                transform="copy_string",
                included_in_public_response=True,
                description=(
                    "The raw account type is copied into the sanitized public account type."
                ),
            ),
            AuthenticatedFixtureMappingRule(
                source_path="permissions",
                target_path="permissions",
                transform="copy_string_list",
                included_in_public_response=True,
                description="Spot permissions are preserved as a bounded public list.",
            ),
            AuthenticatedFixtureMappingRule(
                source_path="balances[*]",
                target_path="balances[*]",
                transform="filter_assets_btc_usdt_then_compute_total_then_drop_zero_totals",
                included_in_public_response=True,
                description=(
                    "Raw balances are filtered to BTC and USDT, `total` is computed as free plus "
                    "locked, and zero-total assets are omitted."
                ),
            ),
            AuthenticatedFixtureMappingRule(
                source_path="updateTime",
                target_path="as_of",
                transform="redact_to_utc_iso8601_placeholder",
                included_in_public_response=True,
                description=(
                    "The raw exchange millisecond timestamp is replaced with a redacted "
                    "UTC ISO-8601 placeholder."
                ),
            ),
            AuthenticatedFixtureMappingRule(
                source_path="makerCommission",
                target_path="<excluded>",
                transform="drop_field",
                included_in_public_response=False,
                description="Commission detail is excluded from the sanitized response shape.",
            ),
            AuthenticatedFixtureMappingRule(
                source_path="accountAlias",
                target_path="<excluded>",
                transform="drop_field",
                included_in_public_response=False,
                description=(
                    "Account alias is excluded so public output does not expose account "
                    "identifiers."
                ),
            ),
            AuthenticatedFixtureMappingRule(
                source_path="uid",
                target_path="<excluded>",
                transform="drop_field",
                included_in_public_response=False,
                description=(
                    "Account UID is excluded so public output does not expose account "
                    "identifiers."
                ),
            ),
        ),
        failure_policy_examples=(
            AuthenticatedFailurePolicyExample(
                key="invalid_signature",
                category="auth_validation",
                future_http_status=401,
                future_exchange_code="design_only.invalid_signature",
                retryable=False,
                transport_invoked=False,
                runtime_handler_implemented=False,
                non_executable=True,
                operator_action=(
                    "Review canonical signing inputs and fail closed without automatic retry."
                ),
                description=(
                    "Example only: a future request with invalid signing output must be "
                    "blocked and audited."
                ),
            ),
            AuthenticatedFailurePolicyExample(
                key="timestamp_drift",
                category="timing_policy",
                future_http_status=400,
                future_exchange_code="design_only.timestamp_drift",
                retryable=False,
                transport_invoked=False,
                runtime_handler_implemented=False,
                non_executable=True,
                operator_action=(
                    "Review local timestamp freshness policy before any future retry is "
                    "allowed."
                ),
                description="Example only: stale or future-skewed timestamps must fail closed.",
            ),
            AuthenticatedFailurePolicyExample(
                key="recv_window_expired",
                category="timing_policy",
                future_http_status=400,
                future_exchange_code="design_only.recv_window_expired",
                retryable=False,
                transport_invoked=False,
                runtime_handler_implemented=False,
                non_executable=True,
                operator_action=(
                    "Keep recvWindow bounded and reject expired requests without widening "
                    "the window."
                ),
                description=(
                    "Example only: recvWindow expiry remains a fail-closed timing-policy "
                    "violation."
                ),
            ),
            AuthenticatedFailurePolicyExample(
                key="permission_denied",
                category="authorization_scope",
                future_http_status=403,
                future_exchange_code="design_only.permission_denied",
                retryable=False,
                transport_invoked=False,
                runtime_handler_implemented=False,
                non_executable=True,
                operator_action=(
                    "Do not downgrade scope; require explicit human review of future account "
                    "permissions."
                ),
                description=(
                    "Example only: insufficient endpoint permission stays blocked and "
                    "non-executable."
                ),
            ),
            AuthenticatedFailurePolicyExample(
                key="rate_limited",
                category="service_protection",
                future_http_status=429,
                future_exchange_code="design_only.rate_limited",
                retryable=True,
                transport_invoked=False,
                runtime_handler_implemented=False,
                non_executable=True,
                operator_action=(
                    "Back off conservatively in a future phase; this phase documents the "
                    "policy only."
                ),
                description=(
                    "Example only: rate-limit responses are captured as design metadata, "
                    "not runtime logic."
                ),
            ),
            AuthenticatedFailurePolicyExample(
                key="service_unavailable",
                category="service_protection",
                future_http_status=503,
                future_exchange_code="design_only.service_unavailable",
                retryable=True,
                transport_invoked=False,
                runtime_handler_implemented=False,
                non_executable=True,
                operator_action=(
                    "Future availability failures must remain bounded, audited, and fail "
                    "closed."
                ),
                description=(
                    "Example only: unavailable upstream conditions do not enable fallback "
                    "wire behavior."
                ),
            ),
        ),
        blocked_capabilities=(
            "authenticated_network_requests",
            "request_signing_execution",
            "auth_header_attachment",
            "settings_or_env_secret_reads",
            "account_transport_execution",
            "order_placement",
            "order_cancellation",
            "runtime_trading_loop",
            "live_or_real_trading",
        ),
        non_goals=(
            "authenticated_transport",
            "real_signing",
            "auth_headers_on_wire",
            "configured_secret_use",
            "runtime_failure_handlers",
            "account_or_trading_connectivity",
        ),
    )


def authenticated_read_only_fixture_report_to_dict(
    report: AuthenticatedReadOnlyFixtureReport,
) -> dict[str, object]:
    return {
        "endpoint_key": report.endpoint_key,
        "fixture_version": report.fixture_version,
        "sanitized_shape_schema_version": report.sanitized_shape_schema_version,
        "report_only": report.report_only,
        "authenticated_read_only_enabled": report.authenticated_read_only_enabled,
        "connectivity_enabled": report.connectivity_enabled,
        "transport_implemented": report.transport_implemented,
        "signing_implemented": report.signing_implemented,
        "auth_headers_constructed": report.auth_headers_constructed,
        "runtime_exchange_enabled": report.runtime_exchange_enabled,
        "credential_values_used": report.credential_values_used,
        "settings_secrets_used": report.settings_secrets_used,
        "request_fixture": report.request_fixture,
        "raw_response_fixture": report.raw_response_fixture,
        "sanitized_response_fixture": report.sanitized_response_fixture,
        "raw_fixture_fields": list(report.raw_fixture_fields),
        "raw_balance_fixture_fields": list(report.raw_balance_fixture_fields),
        "sanitized_top_level_fields": list(report.sanitized_top_level_fields),
        "sanitized_balance_fields": list(report.sanitized_balance_fields),
        "mapping_rules": [_mapping_rule_to_dict(item) for item in report.mapping_rules],
        "failure_policy_examples": [
            _failure_policy_example_to_dict(item) for item in report.failure_policy_examples
        ],
        "blocked_capabilities": list(report.blocked_capabilities),
        "non_goals": list(report.non_goals),
    }


def _mapping_rule_to_dict(rule: AuthenticatedFixtureMappingRule) -> dict[str, object]:
    return {
        "source_path": rule.source_path,
        "target_path": rule.target_path,
        "transform": rule.transform,
        "included_in_public_response": rule.included_in_public_response,
        "description": rule.description,
    }


def _failure_policy_example_to_dict(
    example: AuthenticatedFailurePolicyExample,
) -> dict[str, object]:
    return {
        "key": example.key,
        "category": example.category,
        "future_http_status": example.future_http_status,
        "future_exchange_code": example.future_exchange_code,
        "retryable": example.retryable,
        "transport_invoked": example.transport_invoked,
        "runtime_handler_implemented": example.runtime_handler_implemented,
        "non_executable": example.non_executable,
        "operator_action": example.operator_action,
        "description": example.description,
    }
