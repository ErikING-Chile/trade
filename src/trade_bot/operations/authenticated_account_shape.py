from __future__ import annotations

from dataclasses import dataclass

AUTHENTICATED_ACCOUNT_SHAPE_SCHEMA_VERSION = "phase30.account_snapshot.v1"
ALLOWED_ACCOUNT_SNAPSHOT_FIELDS = (
    "snapshot_kind",
    "account_type",
    "permissions",
    "balances",
    "as_of",
    "metadata",
)
ALLOWED_ACCOUNT_BALANCE_FIELDS = (
    "asset",
    "free",
    "locked",
    "total",
)
EXCLUDED_RAW_ACCOUNT_FIELDS = (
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
    "updateTime",
)
ACCOUNT_SHAPE_NON_GOALS = (
    "authenticated_network_requests",
    "request_signing",
    "auth_header_construction",
    "raw_exchange_payload_exposure",
    "order_placement",
    "order_cancellation",
    "trade_history",
    "runtime_trading_loop",
    "live_or_real_trading",
)


@dataclass(frozen=True)
class AuthenticatedAccountShapePolicyRule:
    key: str
    decision: str
    description: str


@dataclass(frozen=True)
class AuthenticatedAccountShapeReport:
    endpoint_key: str
    schema_version: str
    report_only: bool
    authenticated_read_only_enabled: bool
    runtime_exchange_enabled: bool
    connectivity_enabled: bool
    credential_values_used: bool
    signing_used: bool
    raw_payload_exposed: bool
    allowed_top_level_fields: tuple[str, ...]
    allowed_balance_fields: tuple[str, ...]
    excluded_raw_fields: tuple[str, ...]
    decimal_handling_policy: tuple[AuthenticatedAccountShapePolicyRule, ...]
    asset_filter_policy: tuple[AuthenticatedAccountShapePolicyRule, ...]
    zero_balance_policy: tuple[AuthenticatedAccountShapePolicyRule, ...]
    timestamp_redaction_policy: tuple[AuthenticatedAccountShapePolicyRule, ...]
    metadata_audit_policy: tuple[AuthenticatedAccountShapePolicyRule, ...]
    non_goals: tuple[str, ...]
    sample_response: dict[str, object]


def describe_authenticated_account_shape() -> AuthenticatedAccountShapeReport:
    return AuthenticatedAccountShapeReport(
        endpoint_key="account_snapshot",
        schema_version=AUTHENTICATED_ACCOUNT_SHAPE_SCHEMA_VERSION,
        report_only=True,
        authenticated_read_only_enabled=False,
        runtime_exchange_enabled=False,
        connectivity_enabled=False,
        credential_values_used=False,
        signing_used=False,
        raw_payload_exposed=False,
        allowed_top_level_fields=ALLOWED_ACCOUNT_SNAPSHOT_FIELDS,
        allowed_balance_fields=ALLOWED_ACCOUNT_BALANCE_FIELDS,
        excluded_raw_fields=EXCLUDED_RAW_ACCOUNT_FIELDS,
        decimal_handling_policy=(
            AuthenticatedAccountShapePolicyRule(
                key="decimal_values_render_as_strings",
                decision="allowed",
                description=(
                    "All money and quantity values render as decimal strings so public outputs "
                    "never depend on binary floating point."
                ),
            ),
            AuthenticatedAccountShapePolicyRule(
                key="balance_decimals_preserve_exchange_precision",
                decision="allowed",
                description=(
                    "`free`, `locked`, and computed `total` keep fixed-point string formatting "
                    "instead of numeric JSON values."
                ),
            ),
        ),
        asset_filter_policy=(
            AuthenticatedAccountShapePolicyRule(
                key="btc_usdt_assets_only",
                decision="allowed",
                description=(
                    "The first sanitized account snapshot is limited to tracked BTC and USDT "
                    "asset balances only."
                ),
            ),
            AuthenticatedAccountShapePolicyRule(
                key="no_broad_account_asset_catalog",
                decision="excluded",
                description=(
                    "Assets outside the BTC/USDT operator scope are excluded from the public "
                    "sanitized response."
                ),
            ),
        ),
        zero_balance_policy=(
            AuthenticatedAccountShapePolicyRule(
                key="omit_zero_total_assets",
                decision="allowed",
                description=(
                    "Assets whose `free + locked` total is zero are omitted from `balances` to "
                    "reduce noise in the first operator-facing response."
                ),
            ),
            AuthenticatedAccountShapePolicyRule(
                key="zero_balance_policy_reported_in_metadata",
                decision="allowed",
                description=(
                    "Response metadata states that zero-total assets are omitted so the public "
                    "shape stays explicit about that filter."
                ),
            ),
        ),
        timestamp_redaction_policy=(
            AuthenticatedAccountShapePolicyRule(
                key="raw_millisecond_timestamp_excluded",
                decision="excluded",
                description=(
                    "Raw exchange millisecond fields such as `updateTime` are not exposed in the "
                    "sanitized response."
                ),
            ),
            AuthenticatedAccountShapePolicyRule(
                key="as_of_uses_redacted_utc_iso8601",
                decision="allowed",
                description=(
                    "The sanitized response uses `as_of` with a normalized UTC ISO-8601 string "
                    "placeholder rather than echoing raw exchange timestamp fields."
                ),
            ),
        ),
        metadata_audit_policy=(
            AuthenticatedAccountShapePolicyRule(
                key="metadata_includes_schema_and_filters",
                decision="allowed",
                description=(
                    "Metadata carries schema version, decimal encoding, asset filter scope, and "
                    "the zero-balance policy applied to the sanitized shape."
                ),
            ),
            AuthenticatedAccountShapePolicyRule(
                key="audit_reference_is_metadata_only",
                decision="allowed",
                description=(
                    "Audit references are future local metadata identifiers only and must not "
                    "include raw request payloads, credential values, or executable transport "
                    "details."
                ),
            ),
        ),
        non_goals=ACCOUNT_SHAPE_NON_GOALS,
        sample_response={
            "snapshot_kind": "sanitized_account_snapshot",
            "account_type": "SPOT",
            "permissions": ["SPOT"],
            "balances": [
                {
                    "asset": "BTC",
                    "free": "0.12500000",
                    "locked": "0.00000000",
                    "total": "0.12500000",
                },
                {
                    "asset": "USDT",
                    "free": "2500.00000000",
                    "locked": "0.00000000",
                    "total": "2500.00000000",
                },
            ],
            "as_of": "<redacted_utc_iso8601>",
            "metadata": {
                "schema_version": AUTHENTICATED_ACCOUNT_SHAPE_SCHEMA_VERSION,
                "report_only": True,
                "decimal_encoding": "fixed_point_string",
                "asset_scope": ["BTC", "USDT"],
                "zero_balance_assets_included": False,
                "audit_reference": {
                    "request_audit_id": "<future_local_audit_id>",
                    "response_digest": "<future_sha256_digest>",
                    "transport_enabled": False,
                },
            },
        },
    )


def authenticated_account_shape_report_to_dict(
    report: AuthenticatedAccountShapeReport,
) -> dict[str, object]:
    return {
        "endpoint_key": report.endpoint_key,
        "schema_version": report.schema_version,
        "report_only": report.report_only,
        "authenticated_read_only_enabled": report.authenticated_read_only_enabled,
        "runtime_exchange_enabled": report.runtime_exchange_enabled,
        "connectivity_enabled": report.connectivity_enabled,
        "credential_values_used": report.credential_values_used,
        "signing_used": report.signing_used,
        "raw_payload_exposed": report.raw_payload_exposed,
        "allowed_top_level_fields": list(report.allowed_top_level_fields),
        "allowed_balance_fields": list(report.allowed_balance_fields),
        "excluded_raw_fields": list(report.excluded_raw_fields),
        "decimal_handling_policy": [
            _policy_to_dict(item) for item in report.decimal_handling_policy
        ],
        "asset_filter_policy": [_policy_to_dict(item) for item in report.asset_filter_policy],
        "zero_balance_policy": [_policy_to_dict(item) for item in report.zero_balance_policy],
        "timestamp_redaction_policy": [
            _policy_to_dict(item) for item in report.timestamp_redaction_policy
        ],
        "metadata_audit_policy": [
            _policy_to_dict(item) for item in report.metadata_audit_policy
        ],
        "non_goals": list(report.non_goals),
        "sample_response": report.sample_response,
    }


def _policy_to_dict(rule: AuthenticatedAccountShapePolicyRule) -> dict[str, str]:
    return {
        "key": rule.key,
        "decision": rule.decision,
        "description": rule.description,
    }
